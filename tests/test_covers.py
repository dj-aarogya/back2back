"""Ablage der Cover (covers.py): speichern, Reihenfolge der Anzeige, Netzwerk-Abgleich."""
import http.server
import io
import os
import tempfile
import threading
import time
import unittest
import unittest.mock

import cairo

import coverinput
import covers
import importer
import inventory
import netsync
import storage
from gi.repository import Gdk, Gio, GLib
from models import Copy, Track


def png(size, red=1.0):
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, size, size)
    context = cairo.Context(surface)
    context.set_source_rgb(red, 0, 0)
    context.paint()
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue()


class Covers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        covers.set_store(self.path("ablage"))
        self.addCleanup(covers.set_store, "")
        self.addCleanup(covers.forget)

    def path(self, *names):
        return os.path.join(self.folder, *names)

    def file(self, data, *names):
        os.makedirs(os.path.dirname(self.path(*names)), exist_ok=True)
        with open(self.path(*names), "wb") as file:
            file.write(data)
        return self.path(*names)

    def test_store(self):
        small = png(50)
        name = covers.store(small)
        self.assertEqual((covers.store(small), os.listdir(covers.store_folder())), (name, [name]))
        big = covers.store(png(2500))
        self.assertTrue(big.endswith(".jpg"))
        texture = covers.load_texture(covers.stored_path(big))
        self.assertEqual((texture.get_width(), texture.get_height()), (covers.STORE_SIZE,) * 2)
        for broken in (b"", b"nix"):
            with self.assertRaises(OSError):
                covers.store(broken)
        self.assertEqual(len(os.listdir(covers.store_folder())), 2)
        self.assertEqual([covers.stored_path(n) for n in ("", "../" + name, "x.png")], [""] * 3)

    def test_input(self):
        """Dateien und Adressen aus dem Browser; was kein Bild ist, meldet einen Fehler."""
        got, errors, loop = [], [], GLib.MainLoop()
        page = self.file(b"<html>", "seite.html")

        class Answer(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(png(30) if self.path == "/bild" else b"<html>")

            def log_message(self, *_args):
                pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Answer)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        address = f"http://127.0.0.1:{server.server_port}"
        with unittest.mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1"}):
            for uri in (self.file(png(40), "b.png"), page, address + "/bild", address + "/seite"):
                file = Gio.File.new_for_uri(uri) if uri.startswith("http") else Gio.File.new_for_path(uri)
                before = len(got) + len(errors)
                coverinput.read_value(Gdk.FileList.new_from_list([file]), got.append, errors.append)
                stop = time.monotonic() + 10
                while len(got) + len(errors) == before and time.monotonic() < stop:
                    loop.get_context().iteration(False)
        self.assertEqual((got, len(errors)), ([png(40), png(30)], 2))

    def test_order(self):
        """Eigenes Bild, cover.png im Ordner, Bild eines Exemplars; im Inventar zuerst das der Platte."""
        own, lp, cd = (covers.store(png(20, red)) for red in (0.1, 0.2, 0.3))
        beside = self.file(png(20), "musik", "cover.png")
        track = Track(1, album="A", path=self.path("musik", "a.mp3"), cover=own, copies=[
            Copy(format="cd", status="sold", cover=cd), Copy(format="vinyl", cover=lp), Copy(format="file")])
        self.assertEqual(track.cover_path(), covers.stored_path(own))
        units = {u.format: covers.unit_sources(u)[0][1] for u in inventory.build_units([track])}
        self.assertEqual(units, {"cd": covers.stored_path(cd), "vinyl": covers.stored_path(lp),
                                 "file": covers.stored_path(own)})
        track.cover = "0" * 40 + ".jpg"                                 # Datei fehlt
        self.assertEqual(track.cover_path(), beside)
        track.path = ""
        self.assertEqual(track.cover_path(), covers.stored_path(lp))
        track.copies = []
        self.assertEqual(track.cover_path(), "")

    def test_saved_with_the_library(self):
        copy = Copy(format="vinyl", cover="x")
        self.assertEqual(Copy.from_dict(copy.to_dict()), copy)
        self.assertNotIn("cover", Copy().to_dict())
        self.assertIn("cover", storage.TRACK_FIELDS)

    def test_album_mates(self):
        tracks = [Track(i, album="Untitled", artist=a, path=f"/m/{f}/{i}.mp3")
                  for i, (a, f) in enumerate((("X", "1"), ("X", "2"), ("Y", "1"), ("Z", "3")))]
        self.assertEqual([t.id for t in covers.album_mates(tracks[0], tracks)], [1, 2])
        self.assertEqual(covers.album_mates(Track(9, title="T"), [Track(8, title="T")]), [])

    def test_organize_shares_the_cover(self):
        """Beim Kopieren in den Basis-Pfad wird das eigene Bild zur cover.png; ein abweichendes bleibt."""
        red, dark = covers.store(png(20)), covers.store(png(20, 0.2))
        tracks = [Track(i, artist="A", album="B", title=f"T{i}", number=str(i), cover=cover,
                        path=self.file(b"%d" % i, "downloads", f"{i}.mp3"))
                  for i, cover in ((1, red), (2, red), (3, dark))]
        self.assertEqual(importer.organize_tracks(tracks, self.path("basis"), copy_outside=True)[1], 3)
        self.assertEqual([t.cover for t in tracks], ["", "", dark])
        self.assertEqual(tracks[0].cover_path(), os.path.join(os.path.dirname(tracks[0].path), "cover.png"))
        self.assertEqual(sorted(os.listdir(self.path("downloads"))), ["1.mp3", "2.mp3", "3.mp3"])

    def test_network(self):
        """Fehlende Bilder gehen in beide Richtungen; fremde Namen werden nicht angefasst."""
        here = covers.store(png(20))
        there = "a" * 40 + ".png"
        self.file(b"bild", "netz", "cover", there)
        track = Track(1, uid="u", cover=here, copies=[Copy(format="vinyl", cover=there), Copy(cover="../../x.png")])
        records = {"u": netsync.track_record(track, "")}
        jobs = netsync.cover_plan(records, covers.store_folder(), self.path("netz"))
        self.assertEqual(sorted((os.path.basename(j.target), j.upload) for j in jobs), sorted([(here, True), (there, False)]))
        self.assertEqual(netsync.copy_audio(jobs).problems, [])
        self.assertEqual(sorted(os.listdir(covers.store_folder())), sorted([here, there]))
        self.assertEqual(sorted(os.listdir(self.path("netz", "cover"))), sorted([here, there]))
        self.assertEqual(netsync.cover_plan(records, covers.store_folder(), self.path("netz")), [])

    def test_older_network_state(self):
        """Ein Stand ohne Cover (ältere Version) leert das eigene Bild nicht."""
        track = Track(1, uid="u", cover="x")
        new = netsync.track_record(track, "")
        old = {k: v for k, v in new.items() if k != "cover"}
        plan = netsync.plan({"tracks": {"u": new}}, {"tracks": {"u": old}}, {"tracks": {"u": old}})
        self.assertEqual((plan.pull, plan.push), ({}, {"u": {"cover": "x"}}))


if __name__ == "__main__":
    unittest.main()
