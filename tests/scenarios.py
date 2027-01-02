"""Szenarien für das laufende Programm (siehe appdriver.py)."""
import io
import json
import os
import threading
import time

from gi.repository import GLib, Gtk

import beatgrid
import busy
import netsync
import discogsdialog
import fieldsources
import inventory
import syncdialog
import trackbrowser
from models import Cue


def _saved(app):
    with open(app.path("data/back2back/library.json"), encoding="utf-8") as file:
        return {t["id"]: t for t in json.load(file)["tracks"]}


def _settings(app):
    with open(app.path("data/back2back/library.json"), encoding="utf-8") as file:
        return json.load(file)["settings"]


def _until_apply(window):
    """Vorschau fertig und etwas zu übernehmen."""
    return lambda: window._apply_button.get_sensitive()


def sync_rekordbox(app):
    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))
    window = yield lambda: app.window("SyncWindow")
    assert "3 von 3 Tracks zugeordnet" in window._summary.get_text(), window._summary.get_text()
    yield _until_apply(window)
    data = window._rows["data"]
    assert "Genre: 3" in data._count.get_tooltip_text() and data.get_count() != "0", data.get_count()

    # Mehrere Optionen rasch hintereinander: Es zählt die letzte, bis dahin ist „Anwenden“ gesperrt.
    window._options["added"].set_active(False)                     # hiermit beginnt die Rechnung …
    assert window._preview.running and not window._apply_button.get_sensitive()
    window._options["playlists"].set_active(True)                  # … das hier kommt mittendrin
    yield _until_apply(window)
    assert window._rows["playlists"].get_count() == "1" and window._rows["added"].get_count() == ""
    data.set_active(False)                                          # ohne Track-Daten bleiben die Playlists
    yield _until_apply(window)
    assert {c.kind for c in window._changes} <= {"id"} and data.get_count() == ""
    data.set_active(True)
    yield _until_apply(window)

    window._apply(None)
    yield lambda: app.library[1].genre == "Techno"
    yield lambda: _saved(app)[1]["genre"] == "Techno"
    assert app.library[2].rating == 5, app.library[2].rating       # hier schon bewertet, Quelle: 3

    app.function("start_sync")("rekordbox", path=app.path("rekordbox.xml"))     # zweites Mal: nichts zu tun
    window = yield lambda: app.window("SyncWindow")
    assert not window.can_apply(), window._effects.get_text()
    assert "Nichts zu übernehmen" in window._effects.get_text()


def sync_itunes_unclear(app):
    """Einträge von einem anderen Album: Erst die Auswahl in der Vorschau ordnet sie zu, je Track nur einen."""
    app.function("start_sync")("itunes", path=app.path("itunes.xml"))
    window = yield lambda: app.window("SyncWindow")
    assert len(window.result.ambiguous) == 2 and not window.can_apply(), window._summary.get_text()
    window._drops[11].set_selected(1)
    yield _until_apply(window)
    window._drops[12].set_selected(1)
    assert window._drops[11].get_selected() == 0 and list(window._chosen) == [12]
    yield _until_apply(window)
    assert "unklar: 1" in "\n".join(window._change_lines), window._change_lines
    assert window._rows["playlists"].get_count() == "1"
    window._apply(None)
    yield lambda: app.library[1].genre == "Dub" and app.library[1].itunes_id == "P2"

    app.function("start_sync")("itunes", path=app.path("itunes.xml"))          # die Wahl ist gemerkt
    window = yield lambda: app.window("SyncWindow")
    assert not window.result.ambiguous and [e[0].rid for e in window.result.extras] == [11]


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


def table_columns(app):
    """Gespeicherte Tabelle ohne die neuen Spalten; Zurücksetzen; ▥ ▼ folgt dem Deck sofort."""
    browser = app.objects("TrackBrowser")[0]
    state = browser.table_state()
    assert state["order"][:3] == ["position", "prepared", "title"] and state["order"].index("genre") < 9, state["order"]
    assert "artist" in state["hidden"] and "prepared" not in state["hidden"] and state["widths"]["title"] == 111
    browser.reset_columns()
    state = browser.table_state()
    assert state["order"] == [c[0] for c in trackbrowser.TRACK_COLUMNS]
    assert set(state["hidden"]) == set(trackbrowser.HIDDEN_BY_DEFAULT) and state["expand"] == ["title"]
    assert state["widths"] == {c[0]: c[2] for c in trackbrowser.TRACK_COLUMNS}, state["widths"]
    assert state["sorts"][0] == {"column": "bpm", "descending": True}, state["sorts"]
    browser._unsort_button.emit("clicked")
    assert browser.table_state()["sorts"][0] == {"column": "position", "descending": False}, browser.table_state()["sorts"]

    def actions(menu):                                              # jeder Menüeintrag hat eine Aktion
        for i in range(menu.get_n_items()):
            action = menu.get_item_attribute_value(i, "action", None)
            if action is not None:
                yield action.get_string()
            for link in ("section", "submenu"):
                if (below := menu.get_item_link(i, link)) is not None:
                    yield from actions(below)
    found = list(actions(browser._build_menu(True, browser._tag_menus[True])))
    assert "tracks.deck_b" in found and "tracks.organize" in found
    for name in found:
        assert browser._track_actions.has_action(name.split(".")[1]), name

    track = app.library[1]
    app.function("on_deck_requested")(None, [track], 0)
    deck = yield lambda: next((d for d in app.objects("Deck") if d.track is track), None)
    assert track.prepared == 1
    deck.clear_grid()
    assert track.prepared == 0


def import_folder(app):
    """Ohne Rückfrage übernehmen: Regeln nach Unterordner, Übernommenes landet danach im Papierkorb."""
    exists = lambda name: os.path.exists(app.path(name))
    app.library[3].path, app.library[3].title, app.library[3].artist = "", "platte", ""     # ohne Datei, mit Vinyl
    app.function("take_purchases")(ask=False)
    yield lambda: len(app.library) == 5 and not exists("rein/Neu")
    assert app.library[3].path.startswith(app.path("basis")) and os.path.exists(app.library[3].path)
    bought = {t.title: t.copies[0] for t in app.library.values() if t.id > 3}
    assert (bought["kauf"].merchant, bought["lose"].merchant) == ("Beatport", ""), bought
    assert exists("rein/Beatport") and not exists("rein/Beatport/kauf.wav") and exists("rein/Alt/nicht.wav")
    assert len(os.listdir(app.path("data/Trash/files"))) == 3
    yield lambda: not app.library[3].origin and json.load(open(app.path("data/back2back/import-ordner.json")))["seen"] == []

    app.function("open_preferences")(tab="purchases")
    window = yield lambda: app.window("PreferencesWindow")
    assert list(window._rule_rows) == ["Alt", "Beatport", "Vinyl"], window._rule_rows
    choice, merchant = window._rule_rows["Alt"]
    assert choice.get_selected() == 5 and not merchant.get_visible()
    choice.set_selected(1)
    assert window._import_rules == {"alt": "shop:Alt"}
    window._rule_rows["Beatport"][0].set_selected(0)
    window._rule_rows["Beatport"][0].set_selected(1)                # wieder wie von selbst: keine Regel nötig
    assert window._import_rules == {"alt": "shop:Alt"}


def discogs_positions(app):
    """Titellisten abrufen (nachgestellt), einen unklaren Titel wählen, übernehmen."""
    lists = {"101": [("A1", "Track 1"), ("B1", "Something Else")], "102": [("A", "Track 2 (Dub)"), ("B", "Track 2 (Live)")]}
    asked = []

    def opener(request, timeout):
        asked.append(request.full_url.rsplit("/", 1)[1])
        return io.BytesIO(json.dumps({"tracklist": [{"position": p, "type_": "track", "title": t, "duration": ""}
                                                    for p, t in lists[asked[-1]]]}).encode())
    app.function("open_positions")()
    window = yield lambda: app.window("PositionsWindow")
    assert not window._fetch_button.get_sensitive() and "zuerst" in window._info.get_text()
    window.close()
    for number in (1, 2):
        app.library[number].copies[1].discogs_id = str(100 + number)
    app.function("open_positions")()
    window = yield lambda: app.window("PositionsWindow")
    assert "2 Platten" in window._info.get_text(), window._info.get_text()
    assert not window._fetch_button.get_sensitive()                 # erst mit Schlüssel
    window._token.set_text("geheim")
    assert window._fetch_button.get_sensitive()
    window._opener = opener
    window._fetch(None)
    yield lambda: hasattr(window, "_apply_button")
    assert asked == ["101", "102"] and len(window._result.sure) == len(window._result.unclear) == 1, window._result
    window._drops[0].set_selected(1)
    window._apply(None)
    yield lambda: _saved(app)[1]["copies"][1].get("position") == "A1"
    assert _saved(app)[2]["copies"][1]["position"] == "A" and "position" not in _saved(app)[2]["copies"][0]
    track = app.library[1]
    assert track.copy_position == track.number == ""                # das erste Exemplar ist die Datei
    track.copies.reverse()
    track.update_summary()
    assert track.copy_position == "A1"
    assert os.path.exists(app.path("data/back2back/discogs-titel.json"))


def discogs_link(app):
    """Ausgabe von Hand festlegen: Master-Links gelten nicht, die Positionen werden auf Wunsch geleert."""
    track = app.library[1]
    copy = track.copies[1]
    copy.discogs_id, copy.position = "101", "A1"
    unit = next(u for u in inventory.build_units([track]) if u.format == "vinyl")
    app.function("on_inventory_discogs")([unit], False)
    window = yield lambda: app.window("DiscogsLinkDialog")
    save = window.get_default_widget()
    assert save.get_sensitive() and not window._clear.get_visible()
    window._entry.set_text("https://www.discogs.com/master/7-X")
    assert not save.get_sensitive() and "Master" in window._hint.get_label()
    window._entry.set_text("https://www.discogs.com/release/202-X")
    assert save.get_sensitive() and window._clear.get_visible()
    save.emit("clicked")
    yield lambda: _saved(app)[1]["copies"][1].get("discogs_id") == "202"
    saved = _saved(app)[1]["copies"][1]
    assert saved["discogs_fixed"] is True and "position" not in saved, saved


def inventory_keeps_rows(app):
    """Cover und Bearbeiten fassen die Tabelle nicht an: Zeilen, Auswahl und Fokus bleiben; nur Geändertes wandert."""
    from gi.repository import Gdk, GLib
    from models import Copy
    for i, track in app.library.items():
        track.album, track.album_artist, track.copies = f"Platte {i}", "Band", [Copy(format="vinyl")]
        track.update_summary()
    source_list, view = app.objects("SourceList")[0], app.objects("InventoryView")[0]
    source_list.select_source("inventory")
    yield lambda: view.get_mapped() and view._store.get_n_items() == len(app.library)
    rows, spliced = list(view._store), []
    view._store.connect("items-changed", lambda *change: spliced.append(change[1:]))
    view.selection.select_item(1, True)
    unit = view.selected_units()[0]
    pixels = GLib.Bytes.new(bytes(range(192)))
    image = Gdk.MemoryTexture.new(8, 8, Gdk.MemoryFormat.R8G8B8, pixels, 24).save_to_png_bytes().get_data()
    app.function("set_inventory_cover")([unit], image)
    assert unit.copies[0].cover and not spliced
    unit.copies[0].label = "Neues Label"
    app.function("units_touched")([unit])
    assert not spliced and list(view._store) == rows
    shown = [item.get_child().get_text() for (item, key) in view._bound if key == "label" and item.get_position() == 1]
    assert shown == ["Neues Label"], shown
    unit.tracks[0].album = "Zuletzt"                            # sortiert sich ans Ende
    app.function("units_touched")([unit])
    assert [u.title for u in view.visible_units()][-1] == "Zuletzt" and spliced and spliced[0][0] == 1, spliced
    assert [u.copies[0] is unit.copies[0] for u in view.selected_units()] == [True]


def cover_for_several(app):
    """Mehrere Tracks markiert: Der Platz für das Cover ist da; das Bild gilt für genau diese Tracks."""
    from gi.repository import Gdk, GLib
    pixels = GLib.Bytes.new(bytes(range(192)))
    image = Gdk.MemoryTexture.new(8, 8, Gdk.MemoryFormat.R8G8B8, pixels, 24).save_to_png_bytes().get_data()
    first, second, other = (app.library[i] for i in (1, 2, 3))

    def opened():
        app.function("edit_tracks")([first, second])
        return (yield lambda: app.window("TrackEditor"))
    window = yield from opened()
    assert window._no_cover.get_mapped() and "Kein Cover" in window._no_cover.get_label()
    window._cover_chosen(image)
    assert window._cover.get_mapped() and not window._no_cover.get_visible() and not window._cover_only.get_visible()
    assert window._cover_hint.get_label() == "gilt für die 2 markierten Tracks"
    window._on_ok()
    yield lambda: _saved(app)[1].get("cover") and _saved(app)[2].get("cover")
    assert first.cover == second.cover and first.cover_path() and not other.cover
    yield lambda: app.window("TrackEditor") is None
    second.cover = ""
    window = yield from opened()                                # nur einer hat eines
    assert "Verschiedene Cover" in window._no_cover.get_label() and window._cover_remove.get_visible()
    window._remove_cover()
    window._on_ok()
    yield lambda: not _saved(app)[1].get("cover")


def edit_mixed_comment(app):
    """Nur einer der markierten Tracks hat einen Kommentar: „(mehrere Werte)“, und er bleibt beim Speichern stehen."""
    first, second = app.library[1], app.library[2]
    first.comment, second.comment = "Nur hier", ""
    app.function("edit_tracks")([first, second])
    window = yield lambda: app.window("TrackEditor")
    field = window._form.widget("comment")
    yield lambda: field.placeholder.get_mapped()
    assert field.placeholder.get_label() == "(mehrere Werte)" and field.get_text() == ""
    assert "comment" not in window._form.collect()[0]
    field.set_text("Neu")
    assert not field.placeholder.get_visible() and window._form.collect()[0]["comment"] == "Neu"
    field.set_text("")
    assert field.placeholder.get_visible()
    window._on_ok()
    yield lambda: app.window("TrackEditor") is None
    assert (first.comment, second.comment) == ("Nur hier", "")

    first.genre, second.genre, first.year, second.year = "House", "Techno", "1999", "2001"      # leeren bei allen
    first.bpm, album = 121.0, first.album
    app.function("edit_tracks")([first, second])
    window = yield lambda: app.window("TrackEditor")
    form = window._form
    for name in ("comment", "genre", "year", "bpm", "album"):
        form.clear_switches[name].toggle()
    field, genre = form.widget("comment"), form.widget("genre")
    assert field.placeholder.get_label() == genre.get_placeholder_text() == "(wird geleert)"
    form.clear_switches["album"].toggle()                           # zurückgenommen
    assert form.widget("album").get_placeholder_text() == "(mehrere Werte)"
    genre.set_text("Dub")                                           # Getipptes gilt
    assert not form.clear_switches["genre"].cleared and genre.get_icon_name(Gtk.EntryIconPosition.SECONDARY) is None
    assert form.collect() == ({"comment": "", "genre": "Dub", "year": "", "bpm": 0.0}, True), form.collect()
    assert (first.comment, first.year) == ("Nur hier", "1999")      # erst beim Sichern
    window._on_ok()
    yield lambda: app.window("TrackEditor") is None
    assert [(t.comment, t.genre, t.year, t.bpm) for t in (first, second)] == [("", "Dub", "", 0.0)] * 2
    assert first.album == album


def edit_copies(app):
    """Reiter „Exemplare“: Das markierte Exemplar steht gleich daneben; Eingaben überstehen den Wechsel."""
    from models import Copy
    track = app.library[1]
    track.copies = [Copy(format="vinyl", label="Eins"), Copy(format="file")]
    track.update_summary()
    app.function("edit_tracks")([track])
    window = yield lambda: app.window("TrackEditor")
    field = lambda name: window._copy_form.widget(name)
    window._form.focus("title")
    window._notebook.set_current_page(1)
    assert window._selected_index() == 0
    rows = lambda: window._list.get_row_at_index
    assert field("label").get_text() == "Eins"
    field("position").set_text("A1")
    window._list.select_row(rows()(1))
    assert field("label").get_text() == "" and window._copies[0].position == "A1"
    field("date_purchased").set_text("31.2.22")                 # ungültig: bleibt bei diesem Exemplar
    window._list.select_row(rows()(0))
    assert window._selected_index() == 1 and field("date_purchased").has_css_class("error")
    window._on_ok()
    assert app.window("TrackEditor") is window and window._notebook.get_current_page() == 1
    field("date_purchased").set_text("")
    window._duplicate_copy()
    window._add_copy()
    assert len(window._copies) == 4 and window._selected_index() == 3
    window._remove_copy()
    window._move_copy(-1)
    field("label").set_text("Zwei")
    assert window._collect()["copies"][1].label == "Zwei"
    field("label").set_text("")                                 # wieder zurückgenommen
    window._on_ok()
    yield lambda: len(_saved(app)[1]["copies"]) == 3
    assert [c.format for c in track.copies] == ["vinyl", "file", "file"]
    assert track.copies[0].position == "A1" and not track.copies[1].label


def number_edit_is_light(app):
    """Eine neue Track-Nr. baut weder Seitenleiste noch Tabelle neu auf; hängt die Reihenfolge daran, doch."""
    browser, track = app.objects("TrackBrowser")[0], app.library[1]
    yield lambda: browser.track_store.get_n_items() == 3
    spliced = []
    browser.track_store.connect("items-changed", lambda *change: spliced.append(change[1:]))

    def edit(number):
        app.function("edit_tracks")([track])
        window = yield lambda: app.window("TrackEditor")
        window._form.widget("number").set_text(number)
        window._on_ok()
        yield lambda: _saved(app)[1]["number"] == number and app.window("TrackEditor") is None
    yield from edit("7")
    assert not spliced and track.copy_position == "7"
    column = next(c for c, attr in browser._column_attrs.items() if attr == "copy_position")
    browser.view.sort_by_column(column, 0)
    spliced.clear()
    yield from edit("8")
    assert spliced


def cover_to_folder(app):
    """Ein Cover der Ablage auf Wunsch als cover.png in den Ordner der Audiodatei, aus Eigenschaften und Inventar."""
    import covers
    from gi.repository import Gdk, GLib
    from models import Copy
    pixels = GLib.Bytes.new(bytes(range(192)))
    image = Gdk.MemoryTexture.new(8, 8, Gdk.MemoryFormat.R8G8B8, pixels, 24).save_to_png_bytes().get_data()
    track = app.library[1]
    folder = app.path("album")
    os.makedirs(folder)
    track.path = os.path.join(folder, "a.wav")
    track.cover = covers.store(image)
    target = os.path.join(folder, "cover.png")
    app.function("edit_tracks")([track])
    window = yield lambda: app.window("TrackEditor")
    assert window._cover_folder.get_visible() and not window._cover_folder.get_active()
    window._cover_folder.set_active(True)
    window._on_ok()
    assert os.path.exists(target) and track.cover
    yield lambda: app.window("TrackEditor") is None
    os.remove(target)
    track.copies = [Copy(format="vinyl", cover=track.cover)]
    track.cover = ""
    unit = next(u for u in inventory.build_units(app.library.values()) if track in u.tracks)
    app.function("copy_cover_to_folders")(unit)
    assert os.path.exists(target)


def enter_positions(app):
    """Positionen einer Platte: leeres Feld zeigt die Track-Nr., Eingabetaste geht weiter, gesichert wird am Exemplar."""
    from models import Copy
    first, second = app.library[1], app.library[2]
    for number, track in enumerate((first, second), 3):
        track.album, track.album_artist, track.number = "Platte", "Band", str(number)
        track.copies = [Copy(format="file"), Copy(format="vinyl")]
        track.update_summary()
    unit = next(u for u in inventory.build_units([second, first]) if u.format == "vinyl")
    app.function("on_inventory_positions")([unit])
    window = yield lambda: app.window("PositionsDialog")
    (one, a), (two, b) = window._rows
    assert one is first.copies[1] and two is second.copies[1] and a.get_placeholder_text() == "wie Track-Nr.: 3"
    assert a.get_delegate().has_focus() or window.get_focus() is a.get_delegate()
    a.set_text(" A1 ")
    a.emit("activate")
    assert window.get_focus() is b.get_delegate()
    b.emit("activate")
    save = window.get_default_widget()
    assert window.get_focus() is save
    save.emit("clicked")
    yield lambda: _saved(app)[1]["copies"][1].get("position") == "A1"
    assert "position" not in _saved(app)[2]["copies"][1] and _saved(app)[1]["number"] == "3"
    assert (first.label_position(), second.label_position()) == ("A1", "4")


def sync_traktor_both_ways(app):
    app.function("open_traktor_both")(app.path("collection.nml"))
    window = yield lambda: app.window("MixxxWindow")
    assert "2 Tracks auf beiden Seiten" in window._summary.get_text(), window._summary.get_text()
    yield _until_apply(window)
    options = window._opts
    assert (options._pull.get_count(), options._push.get_count()) == ("1", "2")     # Bewertung; BPM, Bewertung
    yield lambda: window.get_height() > 100                         # das Fenster ist gezeichnet
    low = window.get_height()
    assert not options.expert_box.get_mapped()
    window._expert._sections[0][0].set_expanded(True)               # Experteneinstellungen auf und wieder zu
    yield lambda: options.expert_box.get_mapped() and window.get_height() > low + 50
    fields = options._fields["rating"]
    fields.set_active(False)
    assert not window._apply_button.get_sensitive()
    yield lambda: not window._preview.running
    assert options._pull.get_count() == "0", options._pull.get_count()
    assert "abweichend" in window._expert._sections[0][1].get_text()
    fields.set_active(True)
    yield _until_apply(window)
    window._expert._sections[0][0].set_expanded(False)
    yield lambda: window.get_height() < low + 20
    options._push.set_active(False)                                 # nur holen: collection.nml bleibt
    yield _until_apply(window)
    assert options._push.get_count() == "2" and len(window._plan.held) == 3
    options._push.set_active(True)
    yield _until_apply(window)
    assert not window._plan.held
    height = window.get_height()
    rows = (options._push, options._pull, options._create, options._import_playlists, options._playlists)
    for row in rows:                                                # viel zu melden: nichts springt, nichts ist verdeckt
        row.set_active(False)
        yield lambda: not window._preview.running
        assert window.get_height() == height and window._needed() <= height, (height, window._needed())
    for row in rows:
        row.set_active(True)
    yield _until_apply(window)
    window._apply(None)
    yield lambda: app.library[1].rating == 4                        # hier leer, in Traktor vier Sterne
    with open(app.path("collection.nml"), encoding="utf-8") as file:
        assert 'RANKING="255"' in file.read()                       # und umgekehrt


def auto_traktor_both(app):
    """Beim Start ohne Fenster in beide Richtungen, auch wenn die collection.nml nicht neuer ist; danach ist nichts
    mehr zu tun. Mixxx kommt vorher dran, beide Ergebnisse bleiben."""
    def nml():
        with open(app.path("collection.nml"), encoding="utf-8") as file:
            return file.read()
    yield lambda: app.library[1].rating == 4 and 'RANKING="255"' in nml()
    assert not app.objects("MixxxWindow") and not app.objects("SyncWindow")
    yield lambda: os.path.exists(app.path("data/back2back/traktor-abgleich.json"))
    assert os.path.exists(app.path("data/back2back/mixxx-abgleich.json"))
    assert os.listdir(app.path("data/back2back/backups/traktor"))
    assert app.library[2].rating == 5 and _saved(app)[1]["rating"] == 4
    before = nml()
    yield lambda: not busy.running()
    app.function("auto_traktor")(app.path("collection.nml"), window=True)
    assert busy.running()
    yield lambda: not busy.running()
    assert nml() == before and not any(w.get_mapped() for w in app.objects("MixxxWindow"))
    app.library[2].rating = 1                                        # nur hier geändert
    app.function("check_xml")("traktor")
    yield lambda: 'RANKING="51"' in nml()


def mixxx_settings(app):
    """Einstellungen → Mixxx: Die Auswahl steht auch ohne automatischen Abgleich da und wird gesichert; was nur für
    synchronisierte Playlists gilt, erscheint mit ihnen."""
    app.function("open_preferences")(tab="mixxx")
    window = yield lambda: app.window("PreferencesWindow")
    options = window._mixxx_opts
    yield lambda: options.get_mapped()
    assert window._mixxx_auto.get_selected() == 0 and options._choose.get_sensitive()
    assert not options.expert_box.get_visible()
    options._prefer.set_selected(1)                             # weicht ab: zu sehen
    assert options.expert_box.get_visible()
    options._playlists.set_active(False)
    assert not options._prefer.get_sensitive() and not options._choose.get_sensitive()
    options._pull.set_active(False)
    options._create.set_active(False)
    window._startup_rows["mixxx"].set_selected(1)               # dieselbe Auswahl auf „Beim Start“
    window._on_ok()
    yield lambda: (_settings(app).get("sync_mixxx") or {}).get("create") is False
    saved = _settings(app)
    assert saved["mixxx_autosync"] == "ask" and saved["sync_mixxx"]["prefer_playlists"] == "theirs"
    assert saved["sync_mixxx"]["playlists_export"] is False
    assert saved["sync_mixxx"]["data_pull"] is False and saved["sync_mixxx"]["data_push"] is True


def expert_settings(app):
    """Experteneinstellungen: Was vom Standard abweicht, ist auch ohne Schalter da und bleibt beim Zurückstellen
    stehen, bis man umschaltet."""
    app.function("open_preferences")(tab="rekordbox")
    window = yield lambda: app.window("PreferencesWindow")
    spin, expert = window._mp3_ms, window._expert
    row, standard = spin.get_parent(), spin.get_value()
    yield lambda: window._rb_xml.get_mapped()
    assert not expert.active and not row.get_visible() and row in expert.hidden()
    expert.switch.set_active(True)
    assert row.get_visible() and row not in expert.hidden()
    spin.set_value(standard + 5)
    assert row.get_tooltip_text() is None
    expert.switch.set_active(False)
    assert row.get_visible() and expert.MARK in row.get_tooltip_text()
    spin.set_value(standard)                                    # verschwindet nicht unter der Maus
    assert row.get_visible() and row.get_tooltip_text() is None
    expert.switch.set_active(True)
    expert.switch.set_active(False)
    assert not row.get_visible()
    spin.set_value(standard + 5)
    window._on_ok()
    yield lambda: _settings(app).get("mp3_offset_ms") == standard + 5 and app.window("PreferencesWindow") is None
    app.function("open_preferences")(tab="rekordbox")
    window = yield lambda: app.window("PreferencesWindow")
    yield lambda: window._mp3_ms.get_mapped()
    window._query = "zeitkorrektur"                             # die Suche nennt sie dann nicht „Experte“
    assert window._match(window._rows["rekordbox"]) == "page"


def group_lists(app):
    """„Unterteilen nach“: per Rechtsklick und in den Einstellungen; Warnung, wenn angehakte Listen wegfallen."""
    from sourcelist import SourceList
    asked, answer = [], [0]

    def choose(dialog, _parent, _cancel, done):
        asked.append(dialog.get_detail())
        done(type("Answer", (), {"choose_finish": lambda _self, _result: answer[0]})(), None)
    Gtk.AlertDialog.choose = choose
    lists, settings = app.objects("SourceList")[0], app.objects("InventoryView")[0]._settings
    assert isinstance(lists, SourceList)

    def titles(key):
        store = lists.sources[key].children
        return [store.get_item(i).title for i in range(store.get_n_items())]
    first, second = list(app.library.values())[:2]
    first.genre, first.favorite, second.favorite = "House", True, True
    app.function("library_changed")()
    assert titles("favorites") == ["Datum", "Genre"], titles("favorites")       # wie vor der Einstellung

    def toggle(key, kind):
        lists._ctx_item = lists.sources[key]
        lists._group_actions[kind].activate(None)
    toggle("favorites", "date")
    assert titles("favorites") == ["House", "Ohne Genre"] and not asked
    toggle("favorites", "genre")                                # ohne Unterteilung bleibt die Source stehen
    assert titles("favorites") == [] and lists.sources["favorites"] in lists.visible_sources()
    toggle("favorites", "genre")
    settings["mixxx_marks"] = {"Favoriten\x1fHouse": True}
    toggle("favorites", "rating")
    assert len(asked) == 1 and "Mixxx" in asked[0] and titles("favorites") == ["House", "Ohne Genre"], asked
    answer[0] = 1
    toggle("favorites", "rating")
    assert titles("favorites") == ["Genre", "Bewertung"]
    yield lambda: _settings(app).get("source_groups", {}).get("favorites") == ["genre", "rating", "split"]

    app.function("open_preferences")(tab="display")
    window = yield lambda: app.window("PreferencesWindow")
    assert not window._changed_values(), window._changed_values()
    window._group_checks["library"]["date"].set_active(False)
    window._group_checks["library"]["rating"].set_active(True)
    assert not window._groups_note.get_visible()
    settings["mixxx_marks"]["Favoriten\x1fGenre\x1fHouse"] = True
    window._group_checks["favorites"]["rating"].set_active(False)
    assert "Mixxx" in window._groups_note.get_label() and window._groups_note.get_visible()
    settings["itunes_export_marks"] = {"Favoriten\x1fGenre\x1fHouse": True}
    window._on_group_toggled(None)
    assert "Mixxx, iTunes-XML" in window._groups_note.get_label(), window._groups_note.get_label()
    window._on_take()
    assert titles("library")[-1] == "Ohne Bewertung" and titles("favorites") == ["House", "Ohne Genre"], titles("library")
    assert not window._groups_note.get_visible()

    from models import Track
    for i in range(100, 112):                                   # Höchstlänge: ab elf Tracks teilt sich das Genre
        app.library[i] = Track(i, title=f"Track {i}", favorite=True, genre="House; Dub" if i < 105 else "House")
    window._split_length.set_value(10)
    window._on_take()
    yield lambda: _settings(app).get("split_length") == 10
    house = next(c for c in lists.sources["favorites"].children if c.title == "House")
    assert [c.title for c in house.children] == ["Dub", "Nur House"]
    window.close()


def hide_lists(app):
    """Listen und Sources ausblenden, per Rechtsklick und im Modus „Einträge auswählen“; Exporte sehen weiter alles."""
    from gi.repository import Gdk, Gtk
    from dnd import popup_at
    lists, tracks = app.objects("SourceList")[0], list(app.library.values())
    for track, genre in zip(tracks, ("House", "Pop; House", "Techno")):
        track.genre, track.tags = genre, "Warm-up"
    lists.emit("groups-requested", "library", ["genre", "split"])
    library, tags = lists.sources["library"], lists.sources["tags"]

    def shown(item=library):
        return [i.title for i in (item.children if item.shown is None else item.shown)]

    def act(item, action):
        lists._ctx_item = item
        lists.activate_action("src." + action, None)

    def find(title, parent=library):
        return next(i for i in parent.children if i.title == title)

    def bound(item):
        return next((li.get_child() for li in lists._bound if li.get_item().get_item() is item), None)

    def check(item):
        return bound(item).get_child().get_first_child()
    assert shown() == ["House", "Pop", "Techno"] and lists._menu_for(find("Pop")) == "list"
    lists.selection.set_selected(lists._find_row(find("Pop"))[0])
    act(find("Pop"), "hide-list")
    assert shown() == ["House", "Techno"] and lists.selected_item() is library      # die Zeile ist weg: eine Ebene höher
    assert [i.title for i in library.children] == ["House", "Pop", "Techno"]        # so lesen es Abgleich und Export
    assert bound(library).get_tooltip_text() == "1 Eintrag ausgeblendet"
    yield lambda: _settings(app).get("hidden_lists") == {"library": ["genre\x1fpop"]}

    act(library, "choose")                                      # Modus: alles da, mit Häkchen
    done = next(b for b in app.objects("Button") if b.get_label() == "Fertig" and b.has_css_class("suggested-action"))
    assert lists.editing and done.get_visible() and shown() == ["House", "Pop", "Techno"]
    yield lambda: bound(find("Pop")) is not None and bound(tags) is not None
    assert not check(library).get_visible() and check(find("Pop")).get_visible()
    assert not check(find("Pop")).get_active() and check(find("House")).get_active()
    check(find("Pop")).set_active(True)
    check(find("House")).set_active(False)
    check(tags).set_active(False)
    assert shown() == ["House", "Pop", "Techno"] and tags in lists.visible_sources()    # verschwindet erst am Ende
    app.function("library_changed")()                           # Neuaufbau mittendrin
    assert lists.editing and shown() == ["House", "Pop", "Techno"]
    yield lambda: bound(find("House")) is not None and not check(find("House")).get_active()
    done.emit("clicked")
    assert shown() == ["Pop", "Techno"] and tags not in lists.visible_sources() and not done.get_visible()
    yield lambda: not check(find("Pop")).get_visible()
    yield lambda: _settings(app).get("hidden_sources") == ["tags"]
    assert _settings(app)["hidden_lists"] == {"library": ["genre\x1fhouse"]}

    def parts(widget):
        child = widget.get_first_child()
        while child is not None:
            yield child
            yield from parts(child)
            child = child.get_next_sibling()
    menu, rect = lists._popovers["library"], Gdk.Rectangle()
    rect.x, rect.y, rect.width, rect.height = 60, 20, 1, 1
    popup_at(menu, rect)
    yield menu.get_mapped
    low = yield menu.get_height
    next(w for w in parts(menu) if w.get_css_name() == "modelbutton").activate()     # „Unterteilen nach“
    yield lambda: menu.get_height() > 1.5 * low and menu.get_height() >= menu.measure(Gtk.Orientation.VERTICAL, -1)[1]
    menu.popdown()

    lists.emit("groups-requested", "library", ["genre", "rating", "split"])     # mehrere: gilt im Ordner „Genre“ weiter
    genre = find("Genre")
    assert shown() == ["Genre", "Bewertung"] and shown(genre) == ["Pop", "Techno"], shown()
    assert lists._menu_for(genre) == "derived"
    act(library, "choose")
    assert lists._menu_for(genre) == lists._menu_for(library) == "checks" and lists._menu_for(lists.sources["vinyl"]) == "checks"
    assert lists._menu_for(lists.sources["playlists"]) == "done"
    act(genre, "check-none")
    assert lists._on_key(None, Gdk.KEY_Escape, 0, Gdk.ModifierType(0)) and not lists.editing
    assert shown(genre) == [] and shown(find("Bewertung")) != []
    act(library, "choose")
    act(library, "check-all")
    act(library, "done")
    assert shown(genre) == ["House", "Pop", "Techno"]
    yield lambda: not _settings(app).get("hidden_lists")


def sidebar_aligned(app):
    """Die Namen der Einträge stehen bündig unter dem ihrer Source, mit und ohne Dreieck, in jedem Thema."""
    from gi.repository import Gdk, Graphene, Gtk
    lists, tracks = app.objects("SourceList")[0], list(app.library.values())
    for track, genre in zip(tracks, ("House; Dub", "House", "Techno")):
        track.genre = genre
    app.objects("InventoryView")[0]._settings["split_length"] = 10
    from models import Track
    for i in range(100, 112):
        app.library[i] = Track(i, title=f"Track {i}", genre="House; Dub" if i % 2 else "House")
    lists.emit("groups-requested", "library", ["genre", "split"])
    library = lists.sources["library"]
    house, techno = (next(i for i in library.children if i.title == t) for t in ("House", "Techno"))
    assert house.children is not None and techno.children is None
    provider = Gtk.CssProvider()
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_THEME)

    def left(item):
        expander = next((li.get_child() for li in lists._bound if li.get_item().get_item() is item), None)
        label = lists._parts(expander)[1] if expander is not None else None
        return None if label is None else label.compute_point(lists, Graphene.Point())[1].x
    for css in ("", "treeexpander > expander { margin: 0 9px; padding: 3px; min-width: 24px; } treeexpander > indent { min-width: 5px; }",
                "treeexpander > expander { -gtk-icon-size: 10px; min-width: 0; } treeexpander { border-spacing: 1px; }"):
        provider.load_from_data(css.encode())
        until = time.monotonic() + 0.4
        yield lambda: time.monotonic() > until and None not in (left(library), left(house), left(techno))
        assert left(library) == left(house) == left(techno), (css, left(library), left(house), left(techno))
        lists._find_row(house)[1].set_expanded(True)
        dub = house.children.get_item(0)
        yield lambda: left(dub) is not None
        assert left(dub) == left(house) + 16, (css, left(dub), left(house))


def take_over_playlists(app):
    """Playlists aus dem Abgleich samt Ordnern übernehmen: per Rechtsklick und durch Ziehen."""
    from types import SimpleNamespace as Fake
    from gi.repository import Gdk
    lists = app.objects("SourceList")[0]
    playlists, root = lists.sources["playlists"], lists.import_folder("rekordbox", create=True)

    def playlist(title, *ids):
        return {"type": "playlist", "title": title, "track_ids": list(ids)}
    lists.sync_tree(root, [{"type": "folder", "title": "Clubs", "children": [playlist("Freitag", 1, 2), playlist("Leer")]},
                           {"type": "folder", "title": "Nichts drin", "children": []}, playlist("Warm-up", 3)])
    lists.set_sync_lists("rekordbox", {"missing": [1]})

    def tree(item):
        return [(i.title, i.track_ids if i.kind == "playlist" else tree(i)) for i in item.children]

    def find(title, parent):
        return next(i for i in parent.children if i.title == title)
    clubs, missing = find("Clubs", root), root.children.get_item(0)
    assert [lists._menu_for(i) for i in (root, clubs, find("Nichts drin", root), missing)] == \
        ["tree-root", "tree", "derived", "derived"]
    lists._ctx_item = root
    for _ in range(2):                                          # zweimal: nichts wird überschrieben
        lists.activate_action("src.copy-tree", None)
    content = [("Clubs", [("Freitag", [1, 2])]), ("Warm-up", [3])]
    assert tree(playlists) == [("Rekordbox", content), ("Rekordbox (2)", content)], tree(playlists)
    assert lists.selected_item().title == "Rekordbox (2)" and lists.selected_item().renamable
    own = find("Rekordbox", playlists)
    find("Warm-up", own).track_ids.append(1)                    # eine eigene Kopie: der Abgleich bleibt, wie er ist
    assert find("Warm-up", root).track_ids == [3]

    def drag(item, target, y):
        """Ziehen und Ablegen wie mit der Maus (ohne sie): y von 0 bis 100 in der Zeile des Ziels."""
        def row(i):
            return Fake(get_item=lambda: Fake(get_item=lambda: i))
        actions = []
        if lists._on_drag_prepare(Fake(set_actions=actions.append), 0, 0, row(item)) is None:
            return None
        zone = Fake(get_widget=lambda: Fake(get_height=lambda: 100))
        done = lists._on_drop(zone, item, 0, y, row(target))
        lists._on_drag_end(None, None, False)
        return done and actions[0]
    first, second = own, find("Rekordbox (2)", playlists)
    assert drag(clubs, second, 10) == Gdk.DragAction.COPY        # davor, samt Inhalt
    assert drag(find("Warm-up", root), find("Clubs", playlists), 50) == Gdk.DragAction.COPY     # hinein
    assert drag(missing, playlists, 50) == Gdk.DragAction.COPY
    assert [i.title for i in playlists.children] == ["Rekordbox", "Clubs", "Rekordbox (2)", "Abgleich – Rekordbox – Fehlt in Rekordbox"]
    assert tree(find("Clubs", playlists)) == [("Freitag", [1, 2]), ("Warm-up", [3])]
    assert drag(find("Nichts drin", root), playlists, 50) is None and not drag(clubs, root, 50)
    assert drag(first, second, 90) == Gdk.DragAction.MOVE        # eigene werden weiter verschoben
    assert [i.title for i in playlists.children][:3] == ["Clubs", "Rekordbox (2)", "Rekordbox"]
    assert [i.title for i in root.children] == ["Fehlt in Rekordbox", "Clubs", "Nichts drin", "Warm-up"]

    def saved():
        with open(app.path("data/back2back/library.json"), encoding="utf-8") as file:
            return json.load(file)["playlists"]
    yield lambda: len(saved()) == 4


def labels_ask_first(app):
    """Etiketten ohne Markierung: erst fragen; im Inventar gilt die Tabelle dort."""
    from models import Copy
    asked, answer = [], [0]

    def choose(dialog, _parent, _cancel, done):
        asked.append(dialog.get_detail())
        done(type("Answer", (), {"choose_finish": lambda _self, _result: answer[0]})(), None)
    Gtk.AlertDialog.choose = choose
    browser, view = app.objects("TrackBrowser")[0], app.objects("InventoryView")[0]
    labels, count = app.function("open_labels"), len(app.library)
    yield lambda: browser.selection.get_n_items() == count
    browser.selection.unselect_all()
    labels()
    assert len(asked) == 1 and f"({count} Tracks)" in asked[0] and app.window("LabelPrintWindow") is None, asked
    answer[0] = 1
    labels()
    window = yield lambda: app.window("LabelPrintWindow")
    assert len(window.tracks) == count
    window.close()
    yield lambda: app.window("LabelPrintWindow") is None
    browser.selection.select_item(1, True)
    labels()                                                    # markiert: ohne Frage
    window = yield lambda: app.window("LabelPrintWindow")
    assert len(asked) == 2 and len(window.tracks) == 1
    window.close()
    yield lambda: app.window("LabelPrintWindow") is None

    for i, track in app.library.items():
        track.album, track.album_artist, track.copies = f"Platte {i}", "Band", [Copy(format="vinyl")]
        track.update_summary()
    app.objects("SourceList")[0].select_source("inventory")
    yield lambda: view.get_mapped() and view._store.get_n_items() == count
    view.selection.unselect_all()
    answer[0] = 0
    labels()
    assert len(asked) == 3 and f"({count} Exemplare)" in asked[2] and app.window("LabelPrintWindow") is None, asked


def settings_apply(app):
    """„Übernehmen“ sichert, das Fenster bleibt offen; danach Zurückgestelltes wird ebenfalls gesichert, und
    „Abbrechen“ verwirft nur, was seitdem dazukam."""
    app.function("open_preferences")(tab="sources")
    window = yield lambda: app.window("PreferencesWindow")
    todo, take = [window], None
    while take is None:
        widget = todo.pop()
        take = widget if isinstance(widget, Gtk.Button) and widget.get_label() == "Übernehmen" else None
        child = widget.get_first_child()
        while child is not None:
            todo.append(child)
            child = child.get_next_sibling()
    sources, manager = window._sources_box, window._manager
    standard, direction = window._text_scale.get_selected(), window._tk_both
    table = dict(sources._table)
    field = next(f for f, s in table.items() if s != "itunes")
    window._text_scale.set_selected(3)
    sources._table[field] = "itunes"
    window._tk_send.direction.set_active(True)
    window._nd_password.set_text("geheim")
    manager.set_keys("stop", ["F9"])
    take.emit("clicked")
    yield lambda: _settings(app).get("text_scale") == 110
    saved = _settings(app)
    assert window.get_visible() and not window._changed_values() and not window._shortcuts_changed()
    assert not direction and saved["traktor_both"] is True and saved["navidrome_auth"] and "geheim" not in str(saved)
    assert window._settings["import_rules"] is not window._import_rules
    changed = {k: saved.get(k) for k in fieldsources.dump(sources._table, sources._ignore)}
    window._text_scale.set_selected(standard)
    sources._table.update(table)
    window._tk_switch.set_active(False)
    take.emit("clicked")
    yield lambda: _settings(app).get("text_scale") == 100
    saved = _settings(app)
    assert saved["traktor_both"] is False
    assert {k: saved.get(k) for k in changed} != changed
    window._text_scale.set_selected(3)                          # nicht übernommen
    manager.set_keys("stop", ["F8"])
    window.close()
    yield lambda: app.window("PreferencesWindow") is None
    assert window._settings["text_scale"] == 100 and manager.keys_of("stop") == ["F9"]


def traktor_settings(app):
    """Einstellungen → Traktor: Richtung und dazu passende Optionen; ohne Änderung bleibt beides ungespeichert."""
    def opened():
        app.function("open_preferences")(tab="traktor")
        return (yield lambda: app.window("PreferencesWindow"))
    window = yield from opened()
    options = window._tk_opts
    yield lambda: window._tk["added"].get_mapped()
    assert not options.get_mapped()
    window._on_ok()
    yield lambda: app.window("PreferencesWindow") is None and "sync_traktor" in _settings(app)
    assert "sync_traktor_both" not in _settings(app) and "traktor_both" not in _settings(app)
    window = yield from opened()
    options = window._tk_opts
    window._tk_send.direction.set_active(True)
    yield lambda: options.get_mapped() and not window._tk["added"].get_mapped()
    assert options._import_playlists.get_mapped() and not options.expert_box.get_mapped()
    window._tk_switch.set_active(False)                         # nur holen und wieder zurück
    yield lambda: window._tk["added"].get_mapped() and not options.get_mapped()
    assert not window._tk_both and not window._tk_send.direction.get_active()
    window._tk_send.direction.set_active(True)
    yield lambda: options.get_mapped()
    assert window._tk_both and window._tk_switch.get_active()
    window._expert.switch.set_active(True)
    yield lambda: options.expert_box.get_mapped()
    options._playlists.set_active(False)                        # nur aus Traktor importieren
    window._on_ok()
    yield lambda: _settings(app).get("traktor_both") is True
    saved = _settings(app)["sync_traktor_both"]
    assert saved["playlists_import"] and not saved["playlists_export"], saved


def sync_network(app):
    os.makedirs(app.path("netz"))
    app.function("start_net")()
    window = yield lambda: app.window("NetWindow")
    yield _until_apply(window)
    assert window._tracks["→"].get_count() == "3" and "3 neu" in window._tracks["→"]._note.get_label()
    window._prefer.set_selected(1)
    assert not window._apply_button.get_sensitive()
    yield _until_apply(window)
    window._apply(None)
    yield lambda: os.path.isdir(app.path("netz")) and any(n.endswith(".json") for n in os.listdir(app.path("netz")))


def sync_from_settings(app):
    """Fehlt der Ordner, führt der Abgleich über die Einstellungen und geht nach dem Sichern weiter."""
    from unittest import mock
    from gi.repository import Gtk
    shown, seen = [], []

    def prefs():
        window = next((w for w in app.objects("PreferencesWindow") if w.get_mapped() and w not in seen), None)
        if window is not None:
            seen.append(window)
        return window
    app.function("open_preferences")(tab="network")             # einfach so geöffnet: kein Hinweis, nichts startet
    window = yield prefs
    assert not hasattr(window, "_hint")
    window._on_ok()
    with mock.patch.object(Gtk.AlertDialog, "choose", lambda dialog, *_a: shown.append(dialog.get_message())), \
            mock.patch.object(Gtk.AlertDialog, "show", lambda dialog, *_a: shown.append(dialog.get_message())):
        app.function("start_net")()
        window = yield prefs
        assert "Wähle den Austauschordner" in window._hint.get_text() and window._hint.get_mapped()
        window.close()                                          # abgebrochen
        app.function("start_net")()
        window = yield prefs
        window._net_folder.set_text(app.path("fehlt"))
        window._on_ok()                                         # nicht erreichbar: sagen, nicht wieder hierher
        assert shown == ["Im Netzwerk abgleichen"] and not app.window("NetWindow"), shown
        app.function("start_net")()
        window = yield prefs
        assert "nicht erreichbar" in window._hint.get_text()
        os.makedirs(app.path("netz"))
        window._net_folder.set_text(app.path("netz"))
        window._on_take()                                       # „Übernehmen“: das Fenster bleibt, noch kein Abgleich
        t0 = time.time()
        yield lambda: time.time() - t0 > 0.3
        assert not app.objects("NetWindow")
        window._on_ok()
        net = yield lambda: app.window("NetWindow")
        net.close()
        yield lambda: not net.get_mapped()
        app.function("start_tidal")()
        window = yield prefs
        assert "Client-ID" in window._hint.get_text() and window._hint.get_mapped()
        window._on_ok()                                         # ohne Client-ID: nichts weiter
        app.function("take_purchases")()
        window = yield prefs
        assert "Import-Ordner" in window._hint.get_text() and window._hint.get_mapped()
        window.close()
    assert len(shown) == 1, shown


def sync_network_not_mounted(app):
    """Nach einem Abgleich ist der Austauschordner leer (Freigabe nicht verbunden): fragen, nichts löschen."""
    from unittest import mock
    from gi.repository import Gtk
    app.function("start_net")()
    window = yield lambda: app.window("NetWindow")
    yield _until_apply(window)
    yield lambda: "demselben Laufwerk" in window._room_hint.get_text()
    yield lambda: window._up.get_count() == "2" and window._down.get_count() == "0"
    window._up.set_active(False)                                # nichts hochladen: dort bleibt es, wie es ist
    yield lambda: window._down.get_count() == "0" and window._up.get_count() == ""
    window._up.set_active(True)
    yield lambda: window._up.get_count() == "2"
    window._apply(None)
    yield lambda: os.path.exists(app.path("netz/Music/ton1.wav")) and not window._running       # „Music“: Unterordner dort
    window.close()
    os.rename(app.path("netz"), app.path("netz-echt"))
    os.makedirs(app.path("netz"))
    asked = []
    with mock.patch.object(Gtk.AlertDialog, "choose", lambda dialog, *_a: asked.append(dialog.get_message())):
        app.function("start_net")()
    assert asked == ["Kein gemeinsamer Stand im Austauschordner"] and not busy.running(), asked
    assert len(app.library) == 3 and not os.listdir(app.path("netz"))
    app.function("start_net")(fresh=True)                       # „Neu anfangen“
    window = yield lambda: next((w for w in app.objects("NetWindow") if w is not window and w.get_mapped()), None)
    yield _until_apply(window)
    assert window._tracks["→"].get_count() == "3" and "3 neu" in window._tracks["→"]._note.get_label()
    yield lambda: window._room_hint.get_visible()
    window._show_room("", [netsync.Shortage("/netz", 10, 5)])
    with mock.patch.object(Gtk.AlertDialog, "choose", lambda dialog, *_a: asked.append(dialog.get_message())):
        window._apply_button.emit("clicked")
    assert "Platz reicht nicht" in asked[-1] and not window._running and not os.listdir(app.path("netz"))


def sync_network_list(app):
    """Der zweite Abgleich glaubt der Dateiliste; Umschalten vergleicht nicht neu; gründlich geprüft wird auf Knopfdruck
    und nach 30 Tagen nebenbei."""
    from unittest import mock
    calls, compare = [], netsync.compare_audio

    def counted(*args, **how):
        calls.append(how.get("thorough"))
        return compare(*args, **how)

    def reopen(old=None):
        app.function("start_net")()
        return lambda: next((w for w in app.objects("NetWindow") if w is not old and w.get_mapped()), None)
    with mock.patch.object(netsync, "compare_audio", counted):
        window = yield reopen()
        yield lambda: window._up.get_count() == "2"
        assert "Alle Audiodateien" in window._checking.get_label(), window._checking.get_label()
        window._up.set_active(False)
        assert window._up.get_count() == "" and window._down.get_count() == "0"
        window._up.set_active(True)
        assert window._up.get_count() == "2" and calls == [False], calls
        window._apply(None)
        yield lambda: window._done
        assert calls == [False] and os.path.exists(app.path("netz/Musik/ton1.wav")), calls     # kein zweiter Durchgang
        window.close()
        os.remove(app.path("netz/Musik/ton1.wav"))              # von Hand
        window = yield reopen(window)
        yield lambda: window._up.get_count() == "0"
        assert "Mit der Dateiliste" in window._checking.get_label(), window._checking.get_label()
        window._thorough.emit("clicked")
        yield lambda: window._up.get_count() == "1"
        assert calls == [False, False, True] and window._apply_button.get_sensitive(), calls
        window.close()
        path = app.path("netz/Musik/" + netsync.LIST_FILE)
        netsync.write_json(path, dict(netsync.read_json(path), checked="2026-01-01T00:00:00"))
        window = yield reopen(window)
        yield lambda: len(calls) == 5 and "Alle Audiodateien" in window._checking.get_label()
        assert calls[3:] == [False, True] and netsync.read_json(path)["checked"] > "2026-02", calls
        window._apply(None)
        yield lambda: window._done and os.path.exists(app.path("netz/Musik/ton1.wav"))


def sync_network_slow(app):
    """Eine langsame Freigabe hält die Oberfläche nicht an, und ein Fehler beim Schreiben gibt das Fenster wieder frei."""
    from unittest import mock
    from gi.repository import GLib
    app.function("start_net")()
    window = yield lambda: app.window("NetWindow")
    yield _until_apply(window)
    ticks, write, plan, lock = [], netsync.write_json, netsync.audio_plan, app.path("netz/" + netsync.LOCK_FILE)
    timer = GLib.timeout_add(20, lambda: ticks.append(time.monotonic()) or True)

    def slow(work):
        def run(*args):
            time.sleep(0.6)
            return work(*args)
        return run
    with mock.patch.object(netsync, "write_json", slow(write)), mock.patch.object(netsync, "audio_plan", slow(plan)):
        window._apply(None)
        assert window._running and not window._cancel_button.get_sensitive()
        yield lambda: not window._running and os.path.exists(app.path("netz/Musik/ton1.wav"))
    GLib.source_remove(timer)
    longest = max(b - a for a, b in zip(ticks, ticks[1:]))
    assert len(ticks) > 40 and longest < 0.5, (len(ticks), longest)
    assert not os.path.exists(lock) and window._cancel_button.get_sensitive()
    window.close()
    app.library[1].title = "Neu"
    app.function("start_net")()
    window = yield lambda: next((w for w in app.objects("NetWindow") if w is not window and w.get_mapped()), None)
    yield _until_apply(window)

    def broken(path, data):
        if path.endswith(netsync.STATE_FILE):
            raise OSError("Freigabe weg")
        write(path, data)
    with mock.patch.object(netsync, "write_json", broken):
        window._apply(None)
        yield lambda: not window._running and not window.get_mapped()
    yield lambda: not os.path.exists(lock)


def sync_network_orphans(app):
    """Nach dem Abgleich bietet das Fenster Dateien im Netzwerk an, die kein Track benutzt, und räumt sie weg."""
    old = app.path("netz/Musik/Alt/alt.wav")
    os.makedirs(os.path.dirname(old))
    with open(old, "w", encoding="utf-8") as file:
        file.write("alt")
    app.function("start_net")()
    window = yield lambda: app.window("NetWindow")
    yield _until_apply(window)
    assert not window._orphan_box.get_visible()                 # erst nach dem Abgleich
    window._apply(None)
    yield lambda: window._orphan_box.get_visible()
    assert window._orphans == [old] and os.path.exists(app.path("netz/Musik/ton1.wav")), window._orphans
    window.close()
    app.function("start_net")()                                 # nichts mehr zu tun: ebenfalls anbieten
    window = yield lambda: next((w for w in app.objects("NetWindow") if w is not window and w.get_mapped()), None)
    yield lambda: window._orphan_box.get_visible()
    window._orphan_button.emit("clicked")
    yield lambda: "1 Datei(en) verschoben" in window._audio_label.get_label()
    assert not os.path.exists(old) and not window._orphan_box.get_visible() and not window._running
    assert os.path.exists(app.path("netz/Musik/ton1.wav"))


def sync_tidal(app):
    """Beide Karten: Anzahl je Zeile, ausgeschaltete Richtungen, und was davon ankommt."""
    import checktree
    import tidal
    import tidaldialog
    lists = app.objects("SourceList")[0]
    lists.sync_tree(lists.sources["playlists"], [{"type": "playlist", "title": "Warm-up", "track_ids": [1, 2]}])
    tracks = {"a": tidal.TidalTrack("a", "Track 1", "Artist 1"), "b": tidal.TidalTrack("b", "Unbekannt", "Wer")}
    data = {"lists": [("l1", "Abend", ["a", "b"]), ("l2", "Nacht", ["a"])], "tracks": tracks}
    got, tree = [], checktree.CheckTree([lists.sources["playlists"]], None, default=lambda _s: False)
    window = tidaldialog.TidalWindow(app.window("ApplicationWindow"), data, list(app.library.values()), {},
                                     lambda *choice: got.append(choice), tree)
    window.present()
    yield lambda: window.get_height() > 100
    height = window.get_height()
    assert (window._pull.get_count(), window._wishlist.get_count(), window._push.get_count()) == ("2", "1", "0")
    window._checks["l1"].set_active(False)
    assert (window._pull.get_count(), window._wishlist.get_count()) == ("1", "0")
    window._pull.set_active(False)                              # nichts ausgewählt und nichts zu holen
    assert not window._apply_button.get_sensitive() and not window._wishlist.get_sensitive()
    tree.set(tree.children(tree.sources[0])[0], True)
    window._refresh()
    assert window._push.get_count() == "1" and window._apply_button.get_sensitive()
    t0 = time.time()
    yield lambda: time.time() - t0 > 0.3
    assert window.get_height() == height, (window.get_height(), height)
    window._apply_button.emit("clicked")
    assert got == [({"l2"}, True, False, True)], got
    app.function("apply_tidal")(data, None, {"l1"}, False, True, False)
    folder = lists.import_folder("tidal")
    assert [p.title for p in folder.children] == ["Abend"]
    app.function("apply_tidal")(data, None, set(), False, False, False)        # aus: „Abgleich → Tidal“ bleibt
    assert lists.import_folder("tidal") is folder and len(folder.children) == 1


def sync_navidrome(app):
    """Die Schalter gehen in den Abgleich, werden gemerkt und folgen den Einstellungen."""
    from unittest import mock
    import navidromeapi as na
    app.function("open_navidrome")()
    window = yield lambda: app.window("NavidromeWindow")
    yield lambda: window.get_height() > 100
    window._rows["playlists"].set_active(False)
    window._rows["ratings_pull"].set_active(False)
    assert not window._choose.get_sensitive() and window._apply_button.get_sensitive()
    asked = []

    def run(_client, _entries, _tracks, owned, base, options, _progress):
        asked.append(options)
        return {"owned": owned, "report": None, "missing": [], "ambiguous": [], "real": True, "songs": 3, "matched": 3,
                "duplicates": 0, "examples": [], "imported": {"lists": [("Dort", [1])], "unknown": 0},
                "ratings": {"here": {}, "stars": 1, "rated": 0, "base": base, "failed": []}}
    with mock.patch.object(na, "run", run):
        window._apply_button.emit("clicked")
        assert not window._rows["import"].get_sensitive()
        yield lambda: not window._running
    assert not asked[0]["playlists"] and not asked[0]["ratings_pull"] and asked[0]["ratings_push"], asked
    assert window._effects.get_text().startswith("3 Tracks zugeordnet"), window._effects.get_text()
    yield lambda: not busy.running()
    app.function("open_preferences")(tab="navidrome", parent=window, after=window.settings_changed)
    prefs = yield lambda: app.window("PreferencesWindow")
    assert not prefs._nd_rows["playlists"].get_active()
    prefs._nd_rows["playlists"].set_active(True)
    prefs._tidal_rows["tidal_push"].set_active(False)
    prefs._on_ok()
    yield lambda: window._rows["playlists"].get_active()
    window.close()
    yield lambda: _settings(app).get("navidrome_playlists") is True
    assert _settings(app)["tidal_push"] is False and _settings(app)["tidal_pull"] is True
    assert _settings(app)["navidrome_ratings_pull"] is False and _settings(app)["navidrome_ratings"] is True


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
    assert mix.mini.volume.has_css_class("b2b-muted")
    assert all(bar.muted for bar in bars) and mix.mini.volume.get_icon_name() == "audio-volume-muted-symbolic"
    mix._volume.set_value(55)                                       # lauter/leiser: wieder hörbar
    assert not any(bar.muted for bar in bars) and not mix._mute.get_visible()
    assert not mix.mini.volume.has_css_class("b2b-muted")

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


def _entries(model):
    """{Aktion: Beschriftung} eines Menüs mit seinen Abschnitten."""
    found = {}
    for i in range(model.get_n_items()):
        for name in ("section", "submenu"):
            link = model.get_item_link(i, name)
            if link is not None:
                found.update(_entries(link))
        action = model.get_item_attribute_value(i, "action", None)
        if action is not None:
            found[action.get_string()] = model.get_item_attribute_value(i, "label", None).get_string()
    return found


def menus(app):
    """Menüleiste: Jeder Eintrag hat eine Aktion; während einer Arbeit sind sie gesperrt."""
    window = app.window("ApplicationWindow")
    entries = _entries(app.objects("PopoverMenuBar")[0].get_menu_model())
    actions = next(c.cell_contents for c in app.function("on_block").__closure__
                   if type(c.cell_contents).__name__ == "SimpleActionGroup")
    assert {a.split(".", 1)[1] for a in entries} <= set(actions.list_actions())
    assert [t for t in entries.values() if "Traktor" in t] == ["Mit Traktor abgleichen …"], entries
    done = []
    busy.run("Test", lambda progress, cancelled: _wait_for(cancelled), lambda result, error: done.append(result))
    panel = yield lambda: busy._host["stack"].get_first_child()
    assert not actions.lookup_action("import_files").get_enabled()
    panel._on_cancel()
    yield lambda: done
    window.activate_action("menu.preferences", None)
    yield lambda: app.window("PreferencesWindow")


def traktor_direction(app):
    """Ein Menüeintrag; die Richtung wechselt im Fenster und wird gemerkt. Das Fenster bleibt dabei stehen."""
    from gi.repository import Gtk
    main = app.window("ApplicationWindow")
    main.activate_action("menu.sync_traktor", None)
    sync = yield lambda: app.window("SyncWindow")
    yield lambda: sync.get_height() > 100
    shown = lambda: [w for w in Gtk.Window.list_toplevels() if w.get_mapped() and w is not main]
    sizes = [(sync.get_width(), sync.get_height())]
    pages = []
    for both in (True, False, True):
        content, before = sync._content, _rows_of(sync)
        _direction(sync).set_active(both)
        if pages:
            assert sync._content in (pages[0], sync) and not busy.running()     # schon gelesen: sofort da
        else:
            assert "Lese" in content._summary.get_text() and not content._apply_button.get_sensitive()
            assert before == [False] * 3 and _rows_of(sync) == [True] * 3       # schon zu sehen, bevor gelesen ist
        while sync._content is content:                             # durchgehend genau dieses eine Fenster
            assert shown() == [sync], shown()
            yield lambda: True
        assert type(sync._content).__name__ == ("MixxxWindow" if both else "SyncWindow")
        pages += [sync._content] if both and not pages else []
        t0 = time.time()
        yield lambda: time.time() - t0 > 0.5
        assert shown() == [sync] and _direction(sync).get_active() is both and _rows_of(sync) == [both] * 3
        assert sync._content._apply_button.get_sensitive() and "Lese" not in sync._content._summary.get_text()
        sizes.append((sync.get_width(), sync.get_height()))
    assert len(set(sizes)) == 1, sizes
    assert len(app.objects("MixxxWindow")) <= 2, app.objects("MixxxWindow")
    content = sync._content
    content._opts._push.set_active(False)                           # der Inhalt rechnet auch hier weiter
    yield lambda: not content._preview.running and content._plan.held
    content._opts._push.set_active(True)
    _direction(sync).set_active(False)
    nml = app.path("collection.nml")
    os.utime(nml, (time.time() + 10, time.time() + 10))             # inzwischen geändert: neu lesen
    _direction(sync).set_active(True)
    yield lambda: sync._content.both_ways and sync._content is not content
    sync._content.close()
    yield lambda: not shown()
    main.activate_action("menu.sync_traktor", None)
    both = yield lambda: app.window("MixxxWindow")
    _direction(both).set_active(False)                              # mitten im Wechsel geschlossen
    both.close()
    yield lambda: not busy.running()
    assert not shown()


def _rows_of(window):
    """Sind die Zeilen der Karte „Zu … schicken“ bedienbar gezeigt?"""
    content = window._content
    if content.both_ways:
        rows = content._opts._push, content._opts._create, content._opts._playlists
    else:
        rows = []
        part = content._direction.get_first_child().get_next_sibling()
        while part is not None:
            rows.append(part)
            part = part.get_next_sibling()
    return [row.get_sensitive() for row in rows]


def _direction(window):
    from gi.repository import Gtk
    if hasattr(window._content, "direction"):
        return window._content.direction
    pending = [window.get_child()]
    while pending:
        widget = pending.pop(0)
        if isinstance(getattr(widget, "direction", None), Gtk.Switch):
            return widget.direction
        child = widget.get_first_child()
        while child is not None:
            pending.append(child)
            child = child.get_next_sibling()
    raise AssertionError("keine Auswahl der Richtung")


def cover_views(app):
    """Cover in beiden Deck-Ansichten und im Inventar."""
    mix = app.objects("MixView")[0]
    mix.strips[0].player.play_track(app.library[1], 0.0)
    yield lambda: all(c._texture is not None for c in mix.strips[0].covers)
    assert len(mix.strips[0].covers) == 2 and all(c._texture is None for c in mix.strips[1].covers)
    view = app.objects("InventoryView")[0]
    view.get_parent().set_visible_child(view)
    app.function("refresh_inventory")()
    yield lambda: any(type(c).__name__ == "CoverStrip" and c._texture is not None and hasattr(c, "_inv_list_item")
                      for c in app.objects("CoverStrip"))


def cover_store(app):
    """Cover wählen: ohne Basis-Pfad in die eigene Ablage fürs Album, im Inventar je Platte, im Basis-Pfad cover.png."""
    import coverinput
    import covers

    def picture(name):
        with open(app.path(name), "rb") as file:
            return file.read()
    track, mate = app.library[1], app.library[2]
    before = set(os.listdir(app.folder))
    mate.album, mate.artist = track.album, track.artist
    app.function("library_changed")()

    def edit():
        app.function("edit_tracks")([track])
        return lambda: app.window("TrackEditor")

    window = yield edit()
    assert not window._cover_only.get_visible() and not window._cover_remove.get_visible()
    window._cover_chosen(picture("rot.png"))
    assert "Albums" in window._cover_hint.get_label(), window._cover_hint.get_label()
    window._on_ok()
    yield lambda: track.cover and mate.cover == track.cover and app.window("TrackEditor") is None
    red = track.cover
    yield lambda: any(c._texture is not None for c in app.objects("CoverStrip") if c.get_mapped())

    window = yield edit()
    window._cover_chosen(picture("blau.png"))
    window._cover_only.set_active(True)
    window._on_ok()
    yield lambda: track.cover not in ("", red) and mate.cover == red
    window = yield edit()
    window._remove_cover()
    window._on_ok()
    yield lambda: track.cover == "" and mate.cover == red

    view = app.objects("InventoryView")[0]                          # die Schallplatte von Track 3 (ohne Datei)
    view.get_parent().set_visible_child(view)
    app.function("refresh_inventory")()
    yield lambda: view.visible_units()
    vinyl = next(u for u in view.visible_units() if u.tracks[0].id == 3 and u.format == "vinyl")
    inventory_cover = app.function("on_inventory_cover")
    window = app.window("ApplicationWindow")
    copy = app.library[3].copies[1]
    from gi.repository import Gdk, Gio, GLib
    files = lambda *names: Gdk.FileList.new_from_list([Gio.File.new_for_path(app.path(n)) for n in names])
    window.get_clipboard().set_content(Gdk.ContentProvider.new_for_bytes(     # kopiertes Bild
        "image/png", GLib.Bytes.new(picture("rot.png"))))
    yield lambda: coverinput.can_paste(view)
    inventory_cover([vinyl], "paste")
    yield lambda: copy.cover
    pasted = copy.cover
    app.function("on_inventory_drop")(vinyl, files("blau.png"))               # Datei auf die Zeile gezogen
    assert copy.cover not in ("", pasted) and copy.format == "vinyl" and not app.library[3].copies[0].cover
    assert app.library[3].cover_path() == covers.stored_path(copy.cover)
    yield lambda: any(c._texture is not None and c._sources[0][1].endswith(copy.cover)
                      for c in app.objects("CoverStrip") if c._sources)
    inventory_cover([vinyl], "remove")
    assert not copy.cover
    assert set(os.listdir(app.folder)) == before, "in den Musikordner geschrieben"

    view._settings.update(copy_on_import=True, library_folder=app.folder, reorganize=False)   # jetzt verwaltet
    window = yield edit()
    window._paste_cover()                                           # noch immer rot.png
    yield lambda: window._new_cover
    assert "cover.png" in window._cover_hint.get_label()
    window._on_ok()
    yield lambda: os.path.exists(app.path("cover.png")) and track.cover == "" and mate.cover == red
    assert track.cover_path() == app.path("cover.png")


def sync_over_tempo_change(app):
    """Sync folgt einem Track von 142 auf 150 BPM (Raster aus Rekordbox), ohne dazwischen auszuschlagen."""
    import externalsync
    mix = app.objects("MixView")[0]
    seam = round(0.1 + 16 * 60 / 142.0, 3) + 0.003
    app.library[1].grid = externalsync.grid_from_tempos([(0.1, 142.0, 1), (seam, 150.0, 1)], 20.0)
    app.library[2].grid = {"bpm": 142.0, "offset": 0.1, "downbeat": 0}
    master, follower = (strip.player for strip in mix.strips)
    master.play_track(app.library[1], 3.0)
    follower.play_track(app.library[2], 3.0)
    yield lambda: master.position() > 3.3 and follower.position() > 3.3
    mix.set_sync(1, True)
    yield lambda: master.position() > 4.5
    seen = []
    yield lambda: seen.append(mix.strips[1].percent) or master.position() > seam + 3
    assert mix.sync == 1 and min(seen) > -0.5 and max(seen) < 150 / 142 * 100 - 100 + 0.5, (min(seen), max(seen))
    assert abs(seen[-1] - (150 / 142 * 100 - 100)) < 0.1, seen[-1]


def _wheels(widget):
    from gi.repository import Gtk
    return [c for c in widget.observe_controllers() if isinstance(c, Gtk.EventControllerScroll)]


def downbeat_here(app):
    """„Takt 1 hier“ legt Beat und Taktanfang genau an die Abspielposition, auch mit Einrasten und ohne Raster."""
    strip, track = app.objects("MixView")[0].strips[0], app.library[1]
    deck, times = strip.deck, [3.13]
    strip.player.load_track(track)
    yield lambda: strip.player.track is track
    deck.time = lambda: times[0]
    for grid, bpm in (({"bpm": 120.0, "offset": 0.1, "downbeat": 0}, 120.0), (None, 99.0)):
        for snap in (True, False):
            track.grid, deck.snap = grid and dict(grid), snap
            deck.downbeat_here(99.0)
            time_n, index = beatgrid.nearest_beat(track.grid, 3.13)
            assert abs(time_n - 3.13) < 0.001 and beatgrid.bar_position(track.grid, index) == 0, track.grid
            assert track.grid["bpm"] == bpm
            deck.undo()
            assert track.grid == grid, track.grid


def cue_before_start(app):
    """Der nächste Beat liegt vor dem Anfang der Datei: Der Cue kommt auf den Anfang und lässt sich vorhören."""
    strip, track = app.objects("MixView")[0].strips[0], app.library[1]
    deck = strip.deck
    assert Cue.from_dict({"start": -0.08}).start == 0.0         # so gespeichert von einer älteren Version
    strip.player.load_track(track)
    yield lambda: strip.player.track is track and strip.player.mode != "loading"
    deck.snap = True
    for grid in ({"bpm": 120.0, "offset": -0.08, "downbeat": 0},
                 {"bpm": 120.0, "offset": -0.08, "downbeat": 0, "beats": [-0.08 + i / 2 for i in range(20)]}):
        track.grid, track.cues = grid, []
        deck._cue_point = None                                  # nur mit der Cue-Taste gemerkt
        deck.cue_press()
        assert deck._cue_point == 0.0, deck._cue_point
        assert deck.add_memory_cue().start == 0.0
        deck.cue_press()
        yield lambda: deck.previewing and strip.player.mode == "playing" and strip.player.position() > 0.1
        deck.cue_release()
        yield lambda: strip.player.mode != "playing" and strip.player.position() < 0.01


def grid_page_keys(app):
    """Reiter „Raster und Cues“: Vorhören hält laufende Decks an, die Tasten des Decks, „Takt 1 hier“ nur am Raster."""
    track = app.library[1]
    track.grid, track.cues = {"bpm": 120.0, "offset": 0.1, "downbeat": 0}, [Cue(start=2.1), Cue(slot=0, start=0.1)]
    decks = [strip.player for strip in app.objects("MixView")[0].strips]
    decks[0].play_track(track)
    yield lambda: decks[0].position() > 0.3
    app.objects("TrackBrowser")[0].emit("edit-requested", [track])
    window = yield lambda: app.window("TrackEditor")
    page = window._grid_page
    window._notebook.set_current_page(2)
    yield lambda: page.get_mapped() and page._listen.get_sensitive()
    page.press("play_pause", "space")                               # die Taste hält zuerst nur das Deck an
    assert decks[0].mode == "paused" and page._wanted_at is None and page._status.get_text()
    page.press("play_pause", "space")
    yield lambda: page._player.mode == "playing"
    page.press("play_pause", "space")
    assert page._player.mode == "stopped"
    decks[0].toggle()
    page._listen.emit("clicked")                                    # der Knopf: beides
    assert decks[0].mode == "paused"
    yield lambda: page._player.mode == "playing"
    page._on_listen()

    page._go(1.0)
    page.cue_press()                                                # neuer Cue-Punkt, bleibt stehen
    page.cue_release()
    assert page._player.mode != "playing" and page.time() == 1.1 and len(page.cues) == 2, page.time()
    page.cue_press()                                                # gehalten: vorhören
    yield lambda: page._player.mode == "playing" and page.time() > 1.4
    page.cue_release()
    assert page._player.mode == "stopped" and page.time() == 1.1
    page.cue_press()
    page.press("play_pause", "space")                               # dazu Play: läuft weiter
    page.cue_release()
    yield lambda: page._player.mode == "playing" and page.time() > 1.4
    page.cue_press()                                                # beim Vorhören: zurück zum Cue
    page.cue_release()
    assert page._player.mode == "stopped" and page.time() == 1.1

    page._go(1.0)
    page.press("memory_next", "period")
    assert page.time() == 2.1
    page.press("bar_back", "x")
    page.press("beat_forward", "x")
    assert abs(page.time() - 0.6) < 0.001, page.time()
    for expected in (2, 1, 2):                                      # setzen, löschen, setzen
        page.press("memory_add", "m")
        assert sum(c.slot < 0 for c in page.cues) == expected, page.cues
    page._kind.set_selected(4)                                      # ein Loop an derselben Stelle: beides bleibt
    for expected in (3, 2):
        page._memory.emit("clicked")
        assert sum(c.slot < 0 for c in page.cues) == expected, page.cues
    page._kind.set_selected(0)
    page.press("hot_cue", "3")
    page.press("hot_cue_delete", "<Shift>1")
    assert sorted((c.slot, c.start) for c in page.cues) == [(-1, 0.6), (-1, 2.1), (2, 0.6)], page.cues

    page._go(3.33)
    page.press("downbeat", "<Shift>g")
    time_n, index = beatgrid.nearest_beat(page.grid, 3.33)
    assert abs(time_n - 3.33) < 0.001 and beatgrid.bar_position(page.grid, index) == 0, page.grid
    assert sorted(c.start for c in page.cues) == [0.6, 0.6, 2.1] and not page.analyzed
    window._on_ok()
    yield lambda: app.window("TrackEditor") is None
    assert abs(beatgrid.nearest_beat(track.grid, 3.33)[0] - 3.33) < 0.001, track.grid


def grid_page(app):
    """Andere Audiodatei: Hinweis, Liste „Raster prüfen“, im Reiter gemeinsam verschieben und anhören."""
    from gi.repository import Gtk
    asked, choose = [], []
    Gtk.AlertDialog.choose = lambda dialog, _p, _c, done: asked.append(dialog.get_message()) or choose.append(done)
    browser = app.objects("TrackBrowser")[0]
    track = app.library[1]
    track.cues = [Cue(slot=0, start=0.1), Cue(kind="loop", start=4.1, end=6.1), Cue(slot=1, start=0.02)]
    deck = app.objects("MixView")[0].strips[0].player
    deck.load_track(track)
    lists = lambda: app.objects("SourceList")[0]

    def waiting():
        folder = lists().import_folder("files")
        return lists().sync_lists(folder).get("check", []) if folder is not None else []

    def edit():
        browser.emit("edit-requested", [track])
        return lambda: app.window("TrackEditor")

    def enter(window, path):
        next(w for f, w, _i in window._form._fields if f.name == "path").set_text(app.path(path))

    window = yield edit()
    enter(window, "gleich.wav")                                     # dieselbe Aufnahme: keine Frage
    window._on_ok()
    yield lambda: app.window("TrackEditor") is None and track.path.endswith("gleich.wav")
    assert not asked and not waiting() and deck._loaded_path == track.path

    window = yield edit()
    enter(window, "neu.wav")
    window._on_ok()                                                 # „Später“
    yield lambda: waiting() == [1]
    assert asked == ["Raster und Cues prüfen?"], asked

    window = yield edit()                                           # öffnet gleich den Reiter
    page = window._grid_page
    yield lambda: page.get_mapped() and page._listen.get_sensitive()
    assert page._notice.get_visible() and not page.checked and not page.changes()
    window.close()                                                  # abgebrochen: steht weiter an
    yield lambda: app.window("TrackEditor") is None
    assert waiting() == [1] and page._closed

    window = yield edit()
    page = window._grid_page
    yield lambda: page.get_mapped() and page._listen.get_sensitive()
    page._go(3.0)
    page._on_listen()
    yield lambda: page._player.mode == "playing" and page.time() > 3.3
    folder, before = page._folder, page.time()
    for button in page._shift_buttons[3:4] * 25:                    # 25-mal +10 ms, läuft weiter
        button.emit("clicked")
    yield lambda: page._files >= 2 and page.time() > before + 0.5
    assert abs(beatgrid.nearest_beat(page.grid, 0.35)[0] - 0.35) < 0.0011, page.grid
    assert [c.start for c in page.cues] == [0.35, 4.35, 0.27], page.cues
    page._shift(-0.05)                                              # vor den Anfang und zurück: nichts geht verloren
    assert page.cues[2].start == 0.0
    page._shift(0.25)
    assert track.cues[0].start == 0.1 and page.cues[2].start == 0.27
    page._on_listen()
    assert page._player.mode == "stopped"

    assert page._tempo.get_text() == "120,00 BPM" and page._loop_hint.get_visible(), page._tempo.get_text()
    page._base_grid["bpm"] = 60.0
    page._on_analyze()                                              # findet dieselbe Stelle; Cues bleiben
    yield lambda: page.analyzed
    assert page._tempo.get_text().startswith("120,"), page._tempo.get_text()
    for view in (page._detail, app.objects("MixView")[0].strips[0].view):       # Mausrad ohne Strg
        size = view.window
        for dy, compare in ((-1.0, size.__gt__), (1.0, lambda now, size=size: abs(now - size) < 0.01)):
            _wheels(view)[0].emit("scroll", 0.0, dy)
            assert compare(view.window), (size, view.window)
    assert abs(page.grid["bpm"] - 120) < 0.1 and abs(beatgrid.nearest_beat(page.grid, 5.35)[0] - 5.35) < 0.012, page.grid
    assert page.cues[0].start == 0.35
    window._save_and_open()
    yield lambda: app.window("TrackEditor") is None and not waiting()
    assert not os.path.exists(folder) and page._player._channel is None
    assert track.cues[0].start == 0.35 and track.cues[1].end == 6.35 and len(asked) == 1
    yield lambda: deck.track is track and deck._loaded_path.endswith("neu.wav")
    yield lambda: [c["start"] for c in _saved(app)[1].get("cues", [])][:1] == [0.35]   # erst später gesichert

    window = yield edit()                                           # im Reiter geprüft, dann gesichert: keine Frage
    enter(window, "gleich.wav")
    page = window._grid_page
    page.set_path(app.path("gleich.wav"))
    page._checked.set_active(True)
    window._on_ok()
    yield lambda: track.path.endswith("gleich.wav")
    assert len(asked) == 1 and not waiting()


def undo_analysis(app):
    """Analyse im Deck und für mehrere Tracks zurücknehmen."""
    browser, strip = app.objects("TrackBrowser")[0], app.objects("MixView")[0].strips[0]
    panel = next(p for p in app.objects("DeckPanel") if p.deck is strip.deck)
    one, two = app.library[1], app.library[2]
    one.grid, one.bpm, two.musical_key = None, 117.0, ""
    strip.player.load_track(one)
    panel._analyze(dynamic=False)
    yield lambda: one.grid is not None and one.musical_key
    strip.deck.undo()
    assert one.grid is None and one.bpm == 117.0 and not one.musical_key, (one.grid, one.bpm, one.musical_key)
    strip.deck.redo()
    assert one.grid is not None and one.musical_key

    browser.emit("analysis-requested", [two])
    yield lambda: two.musical_key
    assert two.grid == {"bpm": 120.0, "offset": 0.1}
    strip.player.load_track(two)                                    # das Deck hat Track 1 vergessen
    browser.emit("analysis-undo-requested", [one, two])
    assert one.grid is None and one.bpm == 117.0 and not one.musical_key and not two.musical_key
    yield lambda: not _saved(app)[1].get("grid") and not _saved(app)[2].get("musical_key")


def background_analysis(app):
    """Die Analyse mehrerer Tracks sperrt nichts; Ergebnisse warten auf offene Fenster, neue Pfade und Gelöschtes zählen."""
    import bulkanalysis
    import threading
    browser, bar = app.objects("TrackBrowser")[0], app.objects("AnalysisBar")[0]
    tracks = [app.library[i] for i in (1, 2, 4, 5)]
    one, two, four, five = tracks
    for track in tracks:
        track.grid, track.musical_key = None, ""
    gate, started, analyze = threading.Semaphore(0), [], bulkanalysis.analyze

    def slow(path):
        started.append(path)
        gate.acquire()
        return analyze(path)
    bulkanalysis.analyze = slow
    browser.emit("analysis-requested", [one, two])
    browser.emit("analysis-requested", [two, four, five])           # kommt dazu, two nur einmal
    yield lambda: started and bar.get_mapped()
    assert bar._total == 4 and not busy.running() and browser.get_can_target()
    assert "1 von 4: Track 1" in bar._text.get_label(), bar._text.get_label()
    browser.emit("edit-requested", [one])
    editor = yield lambda: app.window("TrackEditor")
    gate.release()
    yield lambda: len(started) == 2 and len(bar._ready) == 1
    until = time.monotonic() + 0.7
    yield lambda: time.monotonic() > until
    assert one.grid is None                                         # der Editor rechnet mit dem alten Stand
    editor.close()
    yield lambda: one.grid is not None and one.musical_key and two.grid is None

    new = app.path("umbenannt.wav")                                 # two wird gerade gerechnet und zieht dabei um
    os.rename(two.path, new)
    two.path = new
    gate.release()
    yield lambda: len(started) == 3 and started[-1] == four.path
    app.library.pop(four.id)
    gate.release()
    yield lambda: len(started) == 4 and started[-1] == five.path
    five.grid = {"bpm": 99.0, "offset": 0.0}                        # inzwischen von Hand
    gate.release()
    yield lambda: started[-1] == new and len(started) == 5
    gate.release()
    yield lambda: not bar.running
    assert two.grid is not None and four.grid is None and five.grid["bpm"] == 99.0 and five.musical_key
    assert "3 Track(s) ergänzt" in bar._text.get_label(), bar._text.get_label()
    assert not bar._failed, bar._failed
    yield lambda: _saved(app)[1].get("grid") and _saved(app)[2].get("grid")

    for track in (one, two):
        track.grid = None
    browser.emit("analysis-requested", [one, two])
    yield lambda: len(started) == 6
    bar._button.emit("clicked")                                     # Abbrechen: der laufende wird noch fertig
    gate.release()
    yield lambda: not bar.running
    assert one.grid is not None and two.grid is None and "abgebrochen" in bar._text.get_label()
    assert "Abgebrochen nach 1 von 2" in bar._report[1], bar._report
    bar._button.emit("clicked")
    assert not bar.get_visible()


def found_file_differs(app):
    """„Fehlende Dateien suchen“: Ist die gefundene Datei anders lang, steht der Track unter „Raster prüfen“."""
    lists = app.objects("SourceList")[0]
    folder = yield lambda: lists.import_folder("files")
    assert lists.sync_lists(folder) == {"lost": [3]}, lists.sync_lists(folder)
    app.function("search")(app.path("woanders"), [3])
    yield lambda: lists.import_folder("files") and lists.sync_lists(lists.import_folder("files")) == {"check": [3]}
    assert app.library[3].duration == 12 and app.library[3].path.endswith("woanders/ton3.wav")
    browser = app.objects("TrackBrowser")[0]
    browser.selection.select_all()
    browser._popup_menu(50, 50)
    assert browser._grid_checked_action.get_enabled()
    browser.view.activate_action("tracks.grid-checked", None)
    yield lambda: lists.import_folder("files") is None
    browser._popup_menu(50, 50)
    assert not browser._grid_checked_action.get_enabled()


def file_moved_by_hand(app):
    """Von Hand den neuen Ort derselben Datei eingetragen: Raster und Cues stehen nicht zur Prüfung an."""
    track = app.library[1]
    assert track.grid or track.cues
    new = app.path("umgezogen/" + os.path.basename(track.path))
    os.makedirs(os.path.dirname(new))
    os.rename(track.path, new)
    app.function("edit_tracks")([track])
    window = yield lambda: app.window("TrackEditor")
    window._form.widget("path").set_text(new)
    window._on_ok()
    assert track.path == new and app.function("grid_checks")() == []
    yield lambda: True


def _wait_for(cancelled):
    while not cancelled():
        time.sleep(0.02)
    return "Ende"


def auto_mixxx(app):
    """Erster Abgleich mit Mixxx beim Start: Das Lesen der Dateien dauert, das Fenster lebt und zeigt es,
    auch wenn die Festplatte beim Speichern der Mediathek auf sich warten lässt."""
    import storage
    beats, waits, replace = [time.monotonic()], [], os.replace

    def slow_disk(source, target):
        if str(target).endswith("library.json"):
            waits.append(threading.current_thread() is threading.main_thread())
            time.sleep(1.2)
        replace(source, target)
    storage.os.replace = slow_disk
    GLib.timeout_add(20, lambda: beats.append(time.monotonic()) or True)
    import mixxxdb
    quick, done = mixxxdb.audio_info, []

    def slow(path):
        time.sleep(1.5)                                 # im Hintergrund, sonst käme die Bedingung unten nie dran
        done.append(path)
        return quick(path)
    mixxxdb.audio_info = slow
    yield lambda: not done and any("Lese Audiodateien" in p._text.get_label() and p.get_mapped()
                                   for p in app.objects("ProgressPanel"))
    yield lambda: len(mixxxdb.read(app.path("mixxxdb.sqlite")).tracks) == 2
    yield lambda: app.library[1].rating == 4 and _saved(app)[1].get("rating") == 4
    yield lambda: os.path.exists(app.path("data/back2back/mixxx-abgleich.json"))
    os.replace = replace
    assert waits and not any(waits), waits           # nie im Hauptthread
    assert max(after - before for before, after in zip(beats[1:], beats[2:])) < 1.0


def auto_mixxx_window(app):
    """Beim Start „mit Fenster“: Die Vorschau kommt; ist nichts abzugleichen, bleibt sie weg."""
    import mixxxdb
    window = yield lambda: app.window("MixxxWindow")
    yield window.get_mapped
    assert app.library[1].rating == 0 and window.has_changes()
    window._apply_button.emit("clicked")
    yield lambda: os.path.exists(app.path("data/back2back/mixxx-abgleich.json"))
    yield lambda: not app.objects("ProgressPanel") or not any(p.get_mapped() for p in app.objects("ProgressPanel"))
    read, count = mixxxdb.read, []
    mixxxdb.read = lambda path: count.append(path) or read(path)
    app.function("auto_mixxx")(window=True)
    yield lambda: count and not any(p.get_mapped() for p in app.objects("ProgressPanel"))
    until = time.monotonic() + 0.7
    yield lambda: time.monotonic() > until
    assert not [w for w in app.objects("MixxxWindow") if w is not window and w.get_mapped()]


def unused_parts(app):
    """Ungenutzte Programmteile: nicht auf „Beim Start“, „Dateien und Ordner“ und bei den Tastenkürzeln, und beim Start
    geschieht nichts mit ihnen. Unter „Quellen“ bleiben sie wählbar."""
    def texts(window, page):
        found = []

        def walk(widget):
            if widget.get_visible():
                if isinstance(widget, Gtk.Label):
                    found.append(widget.get_text())
                child = widget.get_first_child()
                while child is not None:
                    walk(child)
                    child = child.get_next_sibling()
        walk(window._stack.get_child_by_name(page))
        return found
    app.function("open_preferences")(tab="startup")
    window = yield lambda: app.window("PreferencesWindow")
    window._expert.switch.set_active(True)
    assert not [t for t in texts(window, "startup") if any(n in t for n in ("Mixxx", "Rekordbox", "Navidrome"))]
    assert "Traktor" in texts(window, "startup") and "Import-Ordner" in texts(window, "startup")
    assert "rekordbox.xml" not in texts(window, "paths") and "collection.nml" in texts(window, "paths")
    names = texts(window, "shortcuts")
    assert "Mit Traktor abgleichen" in names and "Neuer Track" in names
    assert not {"Mit Mixxx abgleichen", "Etiketten drucken"} & set(names), names
    window._part_checks["mixxx"].set_active(True)               # gilt sofort auf allen Seiten
    window._part_checks["traktor"].set_active(False)
    assert "Mixxx" in texts(window, "startup") and "Traktor" not in texts(window, "startup")
    names = texts(window, "shortcuts")
    assert "Mit Mixxx abgleichen" in names and "Mit Traktor abgleichen" not in names
    until = time.monotonic() + 1.5
    yield lambda: time.monotonic() > until                       # so lange bräuchte der Abgleich höchstens
    assert app.library[1].rating == 0 and not os.path.exists(app.path("data/back2back/mixxx-abgleich.json"))


def mixxx_store_choice(app):
    """Nichts abzugleichen, aber Optionen geändert: Sie lassen sich trotzdem speichern."""
    import mixxxdb

    def opened():
        app.function("start_mixxx")()
        window = yield lambda: app.window("MixxxWindow")
        yield window.get_mapped
        return window
    mixxxdb.is_running = lambda: False
    window = yield from opened()                                # alles abwählen: dann gibt es nichts zu tun
    button = window._apply_button
    assert button.get_label() == "Abgleichen" and button.get_sensitive()
    window._opts._create.set_active(False)
    window._opts._playlists.set_active(False)
    yield lambda: button.get_label() == "Auswahl speichern" and button.get_sensitive()
    button.emit("clicked")
    yield lambda: app.window("MixxxWindow") is None
    yield lambda: _settings(app).get("sync_mixxx", {}).get("playlists_export") is False

    window = yield from opened()                                # unverändert: gesperrt, zurückgestellt auch
    button, playlists = window._apply_button, window._opts._playlists
    assert button.get_label() == "Abgleichen" and not button.get_sensitive() and not playlists.get_active()
    playlists.set_active(True)
    yield button.get_sensitive
    playlists.set_active(False)
    yield lambda: not button.get_sensitive() and button.get_label() == "Abgleichen" and not window._preview.running
    playlists.set_active(True)
    mixxxdb.is_running = lambda: True                           # Mixxx läuft: speichern geht auch dann
    window._refresh()
    yield lambda: button.get_label() == "Auswahl speichern" and button.get_sensitive()
    button.emit("clicked")
    yield lambda: _settings(app)["sync_mixxx"]["playlists_export"] is True
    assert len(mixxxdb.read(app.path("mixxxdb.sqlite")).tracks) == 0


def edit_is_saved(app):
    """Exemplare mehrerer Tracks geändert: gesichert, auch wenn die Oberfläche gleich danach hängt."""
    browser = app.objects("TrackBrowser")[0]
    browser.emit("edit-requested", [app.library[1], app.library[2]])
    window = yield lambda: app.window("TrackEditor")
    entry = next(widget for field, widget, _old in window._copy_form._fields if field.name == "merchant")
    entry.set_text("Laden")
    window._on_ok()
    deadline = time.monotonic() + 0.9                   # vor dem geplanten Speichern (1 s), ohne Hauptschleife
    while time.monotonic() < deadline and any(
            c.get("merchant") != "Laden" for i in (1, 2) for c in _saved(app)[i]["copies"]):
        time.sleep(0.02)
    assert all(c.get("merchant") == "Laden" for i in (1, 2) for c in _saved(app)[i]["copies"]), _saved(app)[1]
    yield lambda: True


def step_through_tracks(app):
    """Im Editor zum nächsten Track der Liste: gesichert, derselbe Reiter, dasselbe Feld; dazu die Vorschläge."""
    browser = app.objects("TrackBrowser")[0]
    yield lambda: browser.selection.get_n_items() == 3
    shown = [browser.selection.get_item(i) for i in range(3)]
    browser.selection.select_item(0, True)
    app.function("edit_selected")()
    window = yield lambda: app.window("TrackEditor")

    def entry(name):
        return next(w for f, w, _i in window._form._fields if f.name == name)

    assert not window._previous.get_sensitive() and window._place.get_label() == "1 von 3"
    entry("album").grab_focus()
    yield lambda: window._form.focused() == "album"
    popup = entry("album")._b2b_suggest
    entry("album").set_text("Album")
    yield lambda: popup._popover is not None and popup._popover.get_mapped()
    from gi.repository import Gdk
    assert window._form.focused() == "album"                        # die Liste nimmt den Cursor nicht weg
    popup._on_key(None, Gdk.KEY_Down, 0, 0)
    chosen = popup._list.get_selected_row().text
    assert popup._on_key(None, Gdk.KEY_Return, 0, 0) and popup._popover is None
    assert entry("album").get_text() == chosen and chosen.startswith("Album "), chosen
    entry("date_added").set_text("5.11.22")
    window._next.emit("clicked")
    assert shown[0].album == chosen and shown[0].date_added == "2022-11-05"
    assert app.window("TrackEditor") is window and window.tracks == [shown[1]], window.tracks
    yield lambda: browser._selected_tracks() == [shown[1]] and window._form.focused() == "album"
    entry("date_added").set_text("31.2.22")                         # ungültig: bleibt hier
    window._next.emit("clicked")
    assert window.tracks == [shown[1]] and entry("date_added").has_css_class("error")
    entry("date_added").set_text("")
    window._notebook.set_current_page(1)
    window._copy_form.widget("merchant").set_text("Laden")
    window._next.emit("clicked")
    assert shown[1].copies[0].merchant == "Laden" and shown[1].date_added == ""
    assert window._notebook.get_current_page() == 1 and not window._next.get_sensitive()
    window._step(1)                                                 # am Ende: nichts
    window._previous.emit("clicked")
    entry("title").set_text("Verworfen")
    window.close()
    yield lambda: app.window("TrackEditor") is None
    assert shown[1].title != "Verworfen"
    yield lambda: _saved(app)[shown[0].id]["date_added"] == "2022-11-05"


def cue_lists_grow(app):
    """Details offen: Die Cue-Listen wachsen mit ihren Cues, statt in einer Zeile zu scrollen; in sich scrollen
    dürfen sie erst, wenn die Tabelle daneben sonst zu klein würde."""
    mix, track = app.objects("MixView")[0], app.library[1]
    app.function("on_deck_requested")(None, [track], 0)
    deck = yield lambda: next((d for d in app.objects("Deck") if d.track is track), None)
    deck.player.toggle()
    mix._details.set_active(True)
    panel, browser = mix.editors.get_visible_child(), app.objects("TrackBrowser")[0]
    yield lambda: panel.get_mapped() and panel.get_height() > 100
    app.window("ApplicationWindow").set_default_size(1200, 1000)
    yield lambda: app.window("ApplicationWindow").get_width() > 1100
    memory = panel._cue_scrolls[0]
    heights = [memory.get_height()]
    for slot in range(8):
        deck.player.seek(1.0 + slot)
        deck.add_cue(slot=slot)
        deck.add_cue(hot=False)
        until = time.monotonic() + 0.25
        yield lambda: time.monotonic() > until
        bar = memory.get_vadjustment()
        assert browser.get_mapped() or bar.get_upper() <= bar.get_page_size(), (slot, heights)
        heights.append(memory.get_height())
    assert heights == sorted(heights) and heights[-1] > 3 * heights[0], heights
    for cue in list(track.cues[2:]):
        deck.delete_cue(cue)
    yield lambda: memory.get_height() < heights[-1] / 2 or memory.get_height() == heights[1]


def sources_page(app):
    """Einstellungen → Quellen → Exemplare: je Gruppe eine Quelle für Tonträger und eine für Dateien. Danach der
    Dateidialog im Track-Editor: Er beginnt bei der eingetragenen Datei."""
    app.function("open_preferences")(tab="sources")
    page = yield lambda: next(iter(app.objects("SourcesPage")), None)
    page.tabs["copies"].set_active(True)

    def group(field):
        return next(g for g in page._groups if field in g["fields"])

    def choose(chosen, source):
        chosen["drop"].set_selected(chosen["sources"].index(source))

    vinyl, files = group("physical.label"), group("file.label")
    assert not vinyl["expander"].get_expanded() and "discogs" not in files["sources"], files["sources"]
    choose(vinyl, "discogs")
    assert all(page._table[f"physical.{n}"] == "discogs" for n in ("label", "catalog_number", "date_released"))
    assert page._table["file.label"] == "ours" and page._table["physical.merchant"] == "ours"
    drop, known = page._choices["physical.label"]                   # einzeln anders: gemischt
    drop.set_selected(known.index("itunes"))
    assert page._state(vinyl) is None and vinyl["drop"].get_selected() == len(vinyl["sources"])
    choose(vinyl, "ours")
    assert set(page._table.values()) == {"ours"}, page._table
    page.get_root().close()

    from gi.repository import Gtk
    asked = []
    Gtk.FileDialog.open = lambda dialog, *_a: asked.append(dialog)
    track = app.library[1]
    app.function("edit_tracks")([track])
    window = yield lambda: app.window("TrackEditor")
    entry = next(w for f, w, _i in window._form._fields if f.name == "path")
    for path in (track.path, app.path("weg/fehlt.wav"), ""):
        entry.set_text(path)
        window._form._on_browse(None, entry)
    assert asked[0].get_initial_folder().get_path() == app.folder        # GTK merkt sich Ordner und Namen getrennt
    assert asked[0].get_initial_name() == os.path.basename(track.path)
    assert asked[1].get_initial_folder().get_path() == app.folder and asked[2].get_initial_folder() is None
    window.close()
    yield lambda: app.window("TrackEditor") is None


def settings_file(app):
    """Einstellungen → Sicherungen: exportieren (mit noch nicht gesicherten Änderungen), eine geänderte Datei
    importieren (gilt sofort, auch Spalten, Kürzel und Decks) und mit der Datei von vorher zurückgehen."""
    import json
    from gi.repository import Gio, Gtk
    import settingsfile
    preferences, chooser = app.function("open_preferences"), app.path("wahl.json")
    file = Gio.File.new_for_path(chooser)
    Gtk.FileDialog.save = lambda dialog, _parent, _cancel, done: done(dialog, None)
    Gtk.FileDialog.save_finish = Gtk.FileDialog.open_finish = lambda _dialog, _result: file
    Gtk.FileDialog.open = Gtk.FileDialog.save

    def button(window, text):
        found, todo = None, [window]
        while todo:
            widget = todo.pop()
            if isinstance(widget, Gtk.Button) and widget.get_label() == text:
                found = widget
            child = widget.get_first_child()
            while child is not None:
                todo.append(child)
                child = child.get_next_sibling()
        return found

    def bring():
        """Datei in den offenen Einstellungen importieren; wartet auf die neu geöffneten Einstellungen."""
        window = app.window("PreferencesWindow")
        button(window, "Importieren …").emit("clicked")
        chooser_window = yield lambda: app.window("SettingsFileWindow")
        chooser_window.ok.emit("clicked")
        return (yield lambda: next((w for w in app.objects("PreferencesWindow")
                                    if w is not window and w.get_visible() and w._notice), None))

    preferences(tab="backups")
    window = yield lambda: app.window("PreferencesWindow")
    settings = window._settings
    unknown = {k: v for k, v in window._values().items()
               if k in settingsfile.CHECKS and v is not None and not settingsfile.CHECKS[k](v)}
    assert not unknown, unknown                                 # jeder Wert des Fensters passt zu seiner Prüfung
    assert not window._changed_values(), window._changed_values()
    window._text_scale.set_selected(3)                          # 110 %, nicht gesichert
    button(window, "Exportieren …").emit("clicked")
    (yield lambda: app.window("SettingsFileWindow")).ok.emit("clicked")
    yield lambda: os.path.exists(chooser)
    with open(chooser, encoding="utf-8") as fh:
        text = fh.read()
    data = json.loads(text)
    assert data["settings"]["display"]["text_scale"] == 110 and "geheim" not in text
    assert settings.get("text_scale", 100) == 100

    browser, units, mix = (next(iter(app.objects(c))) for c in ("TrackBrowser", "InventoryView", "MixView"))
    app.function("remember_window_state")()
    names = [n for n in settings["table"]["order"] if n not in ("position", "bpm")]
    table = dict(settings["table"], hidden=["genre"], order=["position", "bpm", *names])
    order = ["artist", "cover", "album"]
    data["settings"]["tables"].update(table=table, inventory_view={
        "format": "all", "status": "owned", "columns": ["artist", "album"], "order": order,
        "widths": {"artist": 333}, "sort": ["artist", True], "expand": True})
    data["settings"]["shortcuts"]["shortcuts"] = {"stop": ["F9"]}
    data["settings"]["deck"].update(two_decks=not mix.two, deck_remaining=True)
    data["settings"]["services"]["navidrome_url"] = "https://b"
    data["settings"]["paths"]["mixxx_db"] = "/gibt/es/nicht"
    with open(chooser, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    columns, two = browser.table_state()["order"], mix.two
    window = yield from bring()
    assert settings["text_scale"] == 110 and window._text_scale.get_selected() == 3
    assert "mixxx_db" not in settings and "navidrome_auth" not in settings and settings["discogs_token"] == "geheim"
    shown = browser.table_state()
    assert shown["hidden"] == ["genre"] and shown["order"] == table["order"], shown
    view = settings["inventory_view"]
    assert view["order"][:3] == order and view["widths"]["artist"] == 333 and view["sort"] == ["artist", True], view
    assert sorted(view["columns"]) == ["album", "artist"], view
    assert mix.two is not two and mix.strips[0].remaining
    assert window._manager.keys_of("stop") == ["F9"]

    kept = window._notice.split(": ", 1)[1]                     # zurück zum Stand davor
    file = Gio.File.new_for_path(kept)
    window = yield from bring()
    assert settings.get("text_scale", 100) == 100 and browser.table_state()["order"] == columns
    assert mix.two is two and not mix.strips[0].remaining and window._manager.keys_of("stop") != ["F9"]
    window.close()
    yield lambda: app.window("PreferencesWindow") is None


def setup_assistant(app):
    """Einrichtungs-Assistent: Datei übernehmen (fertig oder erst prüfen), dann die Seiten mit Vorrang und Liste."""
    import json
    from gi.repository import Gio, Gtk
    import fieldsources
    import settingsfile
    start, chooser = app.function("open_setup"), app.path("wahl.json")
    Gtk.FileDialog.open = lambda dialog, _parent, _cancel, done: done(dialog, None)
    Gtk.FileDialog.open_finish = lambda _dialog, _result: Gio.File.new_for_path(chooser)

    start()
    window = yield lambda: app.window("SetupWindow")
    settings = window._settings
    assert not window._bar.get_visible()
    with open(chooser, "w", encoding="utf-8") as fh:
        fh.write("{}")
    window.choices["file"].emit("clicked")
    assert "keine Einstellungsdatei" in window._error.get_label()           # und der Assistent bleibt offen
    settingsfile.write(chooser, {"text_scale": 110, "used_parts": ["traktor", "itunes"], "key_format": "camelot"},
                       ["display"])
    window.choices["file"].emit("clicked")
    (yield lambda: app.window("SettingsFileWindow")).ok.emit("clicked")
    yield lambda: app.window("SetupWindow") is None                         # übernommen und fertig
    assert settings["text_scale"] == 110 and settings["used_parts"] == ["traktor", "itunes"] and settings["setup_done"]

    with open(chooser, encoding="utf-8") as fh:
        data = json.load(fh)
    data["settings"]["display"].update(used_parts=["rekordbox", "traktor", "itunes"], hidden_sources=["cassette"])
    with open(chooser, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    start()
    window = yield lambda: app.window("SetupWindow")
    window.choices["file"].emit("clicked")
    (yield lambda: app.window("SettingsFileWindow")).review.emit("clicked")
    yield lambda: window._stack.get_visible_child_name() == "medium"        # übernommen, Seiten zum Prüfen
    window._next.emit("clicked")
    assert window._step.get_label() == "Schritt 2 von 3"
    assert window.parts() == ["rekordbox", "traktor", "itunes"] and window._source_box.get_visible()
    assert window._details["traktor"].get_visible() and not window._details["mixxx"].get_visible()
    window._source_drop.set_selected(window._source_keys.index("traktor"))
    window._parts["traktor"].set_active(False)                              # abgewählt: kein Vorrang mehr
    assert window._source != "traktor" and "traktor" not in window._source_keys
    window._parts["traktor"].set_active(True)
    assert window._source == "traktor"
    entry = next(e for part, _k, e, _f in window._path_entries if part == "traktor")
    entry.set_text(app.path("wahl.json"))
    window.source_link.emit("clicked")                                      # Direktlink: sichert und öffnet „Quellen“
    preferences = yield lambda: app.window("PreferencesWindow")
    assert preferences._stack.get_visible_child_name() == "sources"
    page = next(iter(app.objects("SourcesPage")))
    assert page._table["title"] == page._table["dj"] == "traktor", page._table
    drop, known = page._choices["title"]
    drop.set_selected(known.index("itunes"))
    preferences._on_ok()
    yield lambda: app.window("PreferencesWindow") is None
    assert window._source is None and window._source_drop.get_selected() == 0           # jetzt je Feld verschieden
    window._next.emit("clicked")
    tasks = {part: (state, label) for part, _t, state, label, _a in window.tasks()}
    assert tasks["traktor"] == ("bereit", "Abgleichen …") and tasks["itunes"][1] == "Wählen …", tasks
    window._next.emit("clicked")
    yield lambda: app.window("SetupWindow") is None
    table = fieldsources.load(settings)[0]
    assert table["title"] == "itunes" and table["genre"] == "traktor"
    assert settings["hidden_sources"] == ["cassette"] and settings["default_format"] == "cd"        # Medium blieb
    assert settings["traktor_auto"] == "auto" and settings["traktor_nml"] == app.path("wahl.json")

    start()
    window = yield lambda: app.window("SetupWindow")
    window._go(1)
    window._media["vinyl"].set_active(True)
    window._go(1)
    window._go(1)
    window._next.emit("clicked")
    yield lambda: app.window("SetupWindow") is None
    assert settings["hidden_sources"] == ["cd", "cassette"] and settings["default_format"] == "vinyl"


def edit_cues(app):
    """Cues und Loops im Reiter „Raster und Cues“ setzen, umbenennen, versetzen und löschen (Beats: 0,1 + n · 0,5 s)."""
    from models import Cue
    track = app.library[1]
    track.cues = [Cue(slot=0, start=0.1), Cue(slot=-1, start=8.1)]
    deck = app.objects("MixView")[0].strips[0].player
    deck.load_track(track)

    def edit():
        app.function("edit_tracks")([track], show_grid=True)
        return lambda: app.window("TrackEditor")

    window = yield edit()
    page = window._grid_page
    yield lambda: page.get_mapped() and page._listen.get_sensitive()
    assert not page.changes() and not page._reset.get_sensitive()
    page._snap.set_active(True)
    page._go(4.2)
    page._pads[1].emit("clicked")                                   # Hot Cue B auf dem Beat
    page._pads[0].emit("clicked")                                   # A ist belegt: hinspringen
    assert page.time() == 0.1, page.time()
    page._go(6.1)
    page._kind.set_selected(6)                                      # Loop, 4 Beats
    page._memory.emit("clicked")
    page._memory.emit("clicked")                                    # noch einmal: wieder weg
    assert len(page.cues) == 3, page.cues
    page._memory.emit("clicked")
    assert [(c.kind, c.slot, c.start, c.end) for c in page.cues[2:]] == [
        ("cue", 1, 4.1, None), ("loop", -1, 6.1, 8.1)], page.cues
    page._go(19.0)
    page._memory.emit("clicked")                                    # reicht über das Ende
    assert len(page.cues) == 4 and "Ende" in page._status.get_text()
    page._rename(page._items[2], "Drop")
    page._shift(0.01)                                               # wandert mit, auch der neue
    assert [c.start for c in page.cues] == [0.11, 8.11, 4.11, 6.11] and page.cues[2].name == "Drop"
    page._shift(0.0)
    page._go(2.1)
    page._move(page._items[1])
    page._delete(page._items[0])
    assert len(page._cue_rows) == 3 and [c.start for c in track.cues] == [0.1, 8.1]
    window._on_ok()
    yield lambda: app.window("TrackEditor") is None
    assert [(c.slot, c.start, c.name) for c in track.cues] == [(-1, 2.1, ""), (1, 4.1, "Drop"), (-1, 6.1, "")], track.cues
    yield lambda: len(_saved(app)[1].get("cues", [])) == 3

    window = yield edit()                                           # Zurücksetzen holt Gelöschtes wieder
    page = window._grid_page
    yield lambda: page.get_mapped() and page._listen.get_sensitive()
    page._delete(page._items[0])
    assert len(page.changes()["cues"]) == 2
    page._on_reset()
    assert not page.changes() and len(page._cue_rows) == 3
    window.close()
    yield lambda: app.window("TrackEditor") is None


def cue_while_playing(app):
    """Cue-Taste im Lauf bei nur einem Deck, während ein Puffer zum Mischer unterwegs ist: Der Sprung
    und das Wiederanlaufen der Ausgabe warteten gegenseitig aufeinander, das Programm stand."""
    from gi.repository import Gst
    deck = app.objects("MixView")[0].strips[0]
    deck.player.play_track(app.library[1])
    yield lambda: deck.player.position() > 0.2

    def on_its_way(_pad, _info):
        time.sleep(0.012)
        return Gst.PadProbeReturn.OK

    deck.player._channel._mixpad.add_probe(Gst.PadProbeType.BUFFER, on_its_way)
    for _ in range(25):
        deck.player.toggle()
        deck.player.seek(1.0)
        assert deck.player.mode == "paused"
        deck.player.toggle()
        yield lambda: deck.player.position() > 1.05


def slow_drawing(app):
    """Jedes Bild dauert länger als der Bildschirm bis zum nächsten: Der Schutz des Tons (smooth.setup) kommt trotzdem."""
    import sys
    import smooth
    yield lambda: abs(sys.getswitchinterval() - smooth.SWITCH) < 1e-5


def _slow_ticks():
    import mixview
    tick = mixview.MixView._tick
    mixview.MixView._tick = lambda self: time.sleep(0.04) or tick(self)


slow_drawing.before = _slow_ticks


def deck_settings_wait(app):
    """Keylock während der Wiedergabe: Die ganze Mediathek wird erst gespeichert, wenn nichts mehr spielt."""
    import json
    file = app.path("data/back2back/library.json")

    def saved():
        with open(file, encoding="utf-8") as text:
            return (json.load(text)["settings"].get("deck_tempo") or [{}])[0].get("keylock")

    strip = app.objects("MixView")[0].strips[0]
    strip.player.play_track(app.library[1])
    yield lambda: strip.player.position() > 0.3
    until = time.monotonic() + 3                    # was beim Laden noch gespeichert wird
    yield lambda: time.monotonic() > until
    strip.keylock.set_active(False)
    until = time.monotonic() + 5
    yield lambda: time.monotonic() > until
    assert strip.player.mode == "playing" and saved() is not False
    strip.player.toggle()
    yield lambda: saved() is False


def empty_deck(app):
    """Abspielen ohne geladenen Track startet nichts, auch wenn in der Tabelle einer markiert ist."""
    view = app.objects("MixView")[0]
    app.objects("TrackBrowser")[0].selection.select_item(0, True)
    for strip in view.strips:
        strip.deck.play_pause()
    until = time.monotonic() + 1
    yield lambda: time.monotonic() > until
    assert all(strip.player.track is None and strip.player.mode != "playing" for strip in view.strips)
    view.strips[0].player.play_track(app.library[1])
    yield lambda: view.strips[0].player.position() > 0.2
    view.strips[0].deck.play_pause()
    assert view.strips[0].player.mode == "paused"


def itunes_export(app):
    """Playlists mit Ordnern als iTunes-XML: im Fenster, danach von selbst beim Beenden."""
    import plistlib
    import itunesexport
    from gi.repository import Gtk
    told = []
    Gtk.AlertDialog.show = lambda dialog, _parent: told.append(dialog.get_detail())
    yield lambda: told == ["Laufwerk fehlt"]                        # Fehler vom letzten Beenden, einmal gemeldet
    yield lambda: "itunes_export_error" not in _settings(app)
    target = os.path.join(app.path(""), itunesexport.FILENAME)
    app.window("ApplicationWindow").activate_action("menu.export_itunes", None)
    window = yield lambda: app.window("ItunesExportWindow")
    assert not window._start.get_sensitive()                        # noch kein Ordner
    for item in window.sources:
        window._tree.checked.update(window._tree.children(item))
    window.set_folder(app.path(""))
    window._auto.set_active(True)
    window._start.emit("clicked")
    yield lambda: "geschrieben" in window._status.get_label()

    def names():
        with open(target, "rb") as file:
            return [t["Name"] for t in plistlib.load(file)["Tracks"].values()]
    assert names(), window._status.get_label()
    window.close()
    settings, finish = app.objects("InventoryView")[0]._settings, app.function("finish_itunes")
    track = app.library[1]
    track.title = "Neuer Name"
    app.function("library_changed")()
    yield lambda: _settings(app).get("itunes_export_auto") is True
    assert "Neuer Name" not in names()                              # erst beim Beenden
    finish()
    assert "Neuer Name" in names() and settings["itunes_export_clean"] is True
    os.remove(target)
    finish()
    assert "Neuer Name" in names()                                  # fehlt die Datei, entsteht sie neu

    settings["itunes_export_folder"] = app.path("weg")              # Laufwerk fehlt: Hinweis beim nächsten Start
    settings.pop("itunes_export_clean")
    finish()
    assert settings["itunes_export_error"] and "itunes_export_clean" not in settings


def column_menus(app):
    """Spalten- und Filtermenü passen auf den Bildschirm: Zu hohe Popover schließt GTK sofort wieder."""
    import theme
    browser, inventory_view = app.objects("TrackBrowser")[0], app.objects("InventoryView")[0]

    def stays_open(popover, open_it):
        open_it()
        yield popover.get_mapped
        until = time.monotonic() + 0.5
        yield lambda: time.monotonic() > until
        assert popover.get_mapped(), "Menü ging gleich wieder zu"
        popover.popdown()
        yield lambda: not popover.get_mapped()

    app.window("ApplicationWindow").set_default_size(1200, 700)
    for scale in (100, 160):
        theme.set_text_scale(scale)
        yield from stays_open(browser._popovers["columns"], lambda: browser._popup_column_menu(40, 30))
        yield from stays_open(browser._filter_popover, lambda: browser._popup_filter_menu(40, 30))
    theme.set_text_scale(100)
    source_list = app.objects("SourceList")[0]
    source_list.selection.set_selected(next(i for i in range(source_list.selection.get_n_items())
                                            if source_list.selection.get_item(i).get_item().key == "inventory"))
    yield inventory_view.get_mapped
    yield from stays_open(inventory_view._column_popover, lambda: inventory_view.popup_column_menu(40, 30))


def tempo_popover_keeps_shortcuts(app):
    """Das Tempo-Fenster am Deck öffnet ohne Fokus im Textfeld (GTK setzt ihn sonst ins erste)."""
    from gi.repository import Gtk
    window, strip = app.window("ApplicationWindow"), app.objects("MixView")[0].strips[0]
    strip._tempo.popup()
    popover = strip._percent_spin.get_ancestor(Gtk.Popover)
    yield popover.get_mapped
    yield lambda: not isinstance(window.get_focus(), Gtk.Editable)
    until = time.monotonic() + 0.3
    yield lambda: time.monotonic() > until
    assert popover.get_mapped() and not isinstance(window.get_focus(), Gtk.Editable)
    popover.popdown()


def bpm_buttons_keep_shortcuts(app):
    """„+“ am BPM-Feld lässt den Fokus, wo er war (sonst schweigen die Tastenkürzel); das Textfeld selbst nimmt ihn."""
    from gi.repository import Gtk
    from deckcontrols import focus_for_typing_only
    spin, other = Gtk.SpinButton.new_with_range(20.0, 400.0, 0.01), Gtk.Button(label="x")
    focus_for_typing_only(spin)
    box = Gtk.Box()
    box.append(other)
    box.append(spin)
    window = Gtk.Window(child=box)
    window.present()
    yield lambda: spin.get_width() > 0
    click = next(c for c in spin.observe_controllers() if isinstance(c, Gtk.GestureClick)
                 and c.get_propagation_phase() == Gtk.PropagationPhase.CAPTURE and c.get_button() == 0)
    text = spin.get_delegate()

    def press(child):
        _ok, bounds = child.compute_bounds(spin)
        click.emit("pressed", 1, bounds.origin.x + bounds.size.width / 2, bounds.origin.y + bounds.size.height / 2)
        spin.grab_focus()                                       # macht GTK bei jedem Klick
    other.grab_focus()
    press(spin.get_last_child())
    yield lambda: window.get_focus() is other
    press(text)
    until = time.monotonic() + 0.3
    yield lambda: time.monotonic() > until
    assert window.get_focus() is text
    text.emit("activate")
    yield lambda: window.get_focus() is not text
    window.destroy()
