"""Szenarien für das laufende Programm (siehe appdriver.py)."""
import json
import os
import time

import busy
import discogsdialog
import syncdialog


def _saved(app):
    with open(app.path("data/back2back/library.json"), encoding="utf-8") as file:
        return {t["id"]: t for t in json.load(file)["tracks"]}


def _until_apply(window):
    """Vorschau fertig und etwas zu übernehmen."""
    return lambda: window._apply_button.get_sensitive()


def sync_rekordbox(app):
    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))
    window = yield lambda: app.window("SyncWindow")
    assert "Zugeordnet: 3 Tracks" in window._summary.get_text(), window._summary.get_text()
    yield _until_apply(window)
    assert "Genre 3" in window._effects.get_text(), window._effects.get_text()

    # Mehrere Optionen rasch hintereinander: Es zählt die letzte, bis dahin ist „Anwenden“ gesperrt.
    window._options["added"].set_active(False)                     # hiermit beginnt die Rechnung …
    assert window._preview.running and not window._apply_button.get_sensitive()
    window._options["playlists"].set_active(True)                  # … das hier kommt mittendrin
    yield _until_apply(window)
    assert "Playlists: neu 1" in window._effects.get_text(), window._effects.get_text()

    window._apply(None)
    yield lambda: app.library[1].genre == "Techno"
    yield lambda: _saved(app)[1]["genre"] == "Techno"
    assert app.library[2].rating == 5, app.library[2].rating       # hier schon bewertet, Quelle: 3

    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))     # zweites Mal: nichts zu tun
    window = yield lambda: app.window("SyncWindow")
    assert not window.can_apply(), window._effects.get_text()
    assert "Nichts zu übernehmen" in window._effects.get_text()


def sync_kept_values(app):
    """Von Hand Geändertes bleibt und lässt sich einzeln übernehmen, ohne neu zu rechnen."""
    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))
    window = yield lambda: app.window("SyncWindow")
    window._apply(None)
    yield lambda: app.library[2].rating == 3 and app.window("SyncWindow") is None
    app.library[2].rating = 5
    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))
    window = yield lambda: app.window("SyncWindow")
    assert window.has_kept(), window._effects.get_text()
    key = window._kept[0].key
    check = window._kept_list.get_row_at_index(1).get_child()
    check.set_active(True)
    assert not window._preview.running and window._taken == {key}
    window._apply(None)
    yield lambda: app.library[2].rating == 3


def close_while_calculating(app):
    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))
    window = yield lambda: app.window("SyncWindow")
    window._options["added"].set_active(False)
    window.close()
    yield lambda: not window._preview.running
    yield lambda: app.window("SyncWindow") is None


def broken_file(app):
    with open(app.path("kaputt.xml"), "w", encoding="utf-8") as file:
        file.write("<nix")
    told = []
    syncdialog.start(app.window("ApplicationWindow"), "rekordbox", app.library, lambda *text: told.append(text), None,
                     settings={}, path=app.path("kaputt.xml"))
    yield lambda: told
    assert told[0][0] == "Datei nicht lesbar" and app.window("SyncWindow") is None, told


def sync_discogs(app):
    applied = []
    discogsdialog.start(app.window("ApplicationWindow"), app.library, lambda *text: applied.append(text),
                        lambda source, changes, nodes, options: applied.append((source, len(changes))),
                        {}, lambda: None, None, path=app.path("discogs.csv"))
    window = yield lambda: app.window("DiscogsWindow")
    assert "Zugeordnet: 1" in window._summary.get_text(), window._summary.get_text()
    yield _until_apply(window)
    window._apply(None)
    assert applied and applied[0][0] == "discogs", applied


def sync_traktor_both_ways(app):
    app.function("open_traktor_both")(app.path("collection.nml"))
    window = yield lambda: app.window("MixxxWindow")
    assert "Zugeordnet: 2 Tracks" in window._summary.get_text(), window._summary.get_text()
    yield _until_apply(window)
    fields = window._opts._fields["rating"]
    fields.set_active(False)
    assert not window._apply_button.get_sensitive()
    yield lambda: not window._preview.running
    assert "Bewertung" not in window._effects.get_text(), window._effects.get_text()
    fields.set_active(True)
    yield _until_apply(window)
    assert "Bewertung" in window._effects.get_text(), window._effects.get_text()
    window._apply(None)
    yield lambda: app.library[1].rating == 4                        # hier leer, in Traktor vier Sterne
    with open(app.path("collection.nml"), encoding="utf-8") as file:
        assert 'RANKING="255"' in file.read()                       # und umgekehrt


def sync_network(app):
    os.makedirs(app.path("netz"))
    app.function("start_net")()
    window = yield lambda: app.window("NetWindow")
    yield _until_apply(window)
    assert "Tracks ins Netzwerk: 3 neu" in window._effects.get_label(), window._effects.get_label()
    window._prefer.set_selected(1)
    assert not window._apply_button.get_sensitive()
    yield _until_apply(window)
    window._apply(None)
    yield lambda: os.path.isdir(app.path("netz")) and any(n.endswith(".json") for n in os.listdir(app.path("netz")))


def read_tags(app):
    app.function("read_tags")(everything=True)
    window = yield lambda: app.window("SyncWindow")
    assert "Tags von 2 Datei(en) gelesen" in window._summary.get_text(), window._summary.get_text()


def decks(app):
    """Zwei Decks, schmale Leiste, Sync, Stumm; dabei läuft eine lange Arbeit."""
    mix = app.objects("MixView")[0]
    bars = [strip.player for strip in mix.strips]
    for bar, track in zip(bars, (1, 2)):
        bar.play_track(app.library[track], 0.0)
    yield lambda: all(bar.position() > 0.3 for bar in bars)

    mix.set_minimized(True)
    yield lambda: mix.mini.get_mapped()
    yield lambda: "Track 1" in mix.mini.decks[0].title.get_text()
    sync = mix.mini.decks[1].sync
    yield lambda: sync.get_sensitive()
    sync.emit("clicked")
    yield lambda: mix.sync == 1 and sync.get_active() and mix.strips[1].sync.get_active()

    mix._mute.set_active(True)
    assert all(bar.muted for bar in bars) and mix.mini.volume.get_icon_name() == "audio-volume-muted-symbolic"
    mix._volume.set_value(55)                                       # lauter/leiser: wieder hörbar
    assert not any(bar.muted for bar in bars) and not mix._mute.get_visible()

    results = []
    busy.run("Test", lambda progress, cancelled: _wait_for(cancelled), lambda result, error: results.append(result))
    panel = yield lambda: busy._host["stack"].get_first_child()
    before = [bar.position() for bar in bars]
    assert not busy._host["blocked"].get_can_target()
    yield lambda: all(bar.position() > start + 0.3 for bar, start in zip(bars, before))
    panel._on_cancel()
    yield lambda: results == ["Ende"]
    assert busy._host["blocked"].get_can_target()

    mix.set_two(False)
    assert not mix.mini.decks[1].get_visible() and not sync.get_visible()
    mix.set_minimized(False)
    yield lambda: mix.strips[0].get_mapped() and not mix.mini.get_mapped()


def _wait_for(cancelled):
    while not cancelled():
        time.sleep(0.02)
    return "Ende"
