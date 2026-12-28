"""Cover von Hand hinzufügen: Datei wählen, Bild hereinziehen (Browser, Dateimanager) oder aus der Zwischenablage.

Alle Wege liefern die Bilddaten an on_data(Bytes); was nicht geht, meldet on_error(Text)."""
import os
import threading
import urllib.request

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk

SUFFIXES = ("png", "jpg", "jpeg", "webp", "gif", "bmp", "tif", "tiff")
MAX_BYTES = 30_000_000
HELP = "Tipp: Im Browser Rechtsklick auf das Bild → „Bild kopieren“, dann hier mit Strg+V einfügen."
DROP_HINT = "Oder ein Bild hierher ziehen oder mit Strg+V einfügen"


def texture_of(data):
    """Gdk.Texture oder None, wenn die Daten kein lesbares Bild sind."""
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(data)) if data else None
    except GLib.Error:
        return None


def _deliver(data, on_data, on_error, text="Das ist kein lesbares Bild."):
    if texture_of(data) is None:
        on_error(f"{text}\n{HELP}")
    else:
        on_data(data)


def is_image(path):
    return os.path.splitext(path)[1][1:].lower() in SUFFIXES


def read_file(path, on_data, on_error):
    try:
        if os.path.getsize(path) > MAX_BYTES:
            on_error("Die Datei ist zu groß für ein Cover.")
            return
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as err:
        on_error(str(err))
        return
    _deliver(data, on_data, on_error)


def _download(address, on_data, on_error):
    """Browser geben oft nur die Adresse des Bildes weiter."""
    def work():
        try:
            request = urllib.request.Request(address, headers={"User-Agent": "Back2Back"})
            with urllib.request.urlopen(request, timeout=20) as answer:
                data = answer.read(MAX_BYTES + 1)
            result = (data if len(data) <= MAX_BYTES else b"", "Unter der Adresse liegt kein lesbares Bild.")
        except (OSError, ValueError) as err:
            result = b"", f"Das Bild ließ sich nicht laden ({err})."
        GLib.idle_add(lambda: _deliver(result[0], on_data, on_error, result[1]) and False,
                      priority=GLib.PRIORITY_DEFAULT)
    threading.Thread(target=work, daemon=True).start()


def read_value(value, on_data, on_error):
    """value: Gdk.Texture oder Gdk.FileList (aus Drag & Drop oder Zwischenablage)."""
    if isinstance(value, Gdk.Texture):
        on_data(value.save_to_png_bytes().get_data())
        return
    files = value.get_files() if isinstance(value, Gdk.FileList) else []
    if not files:
        on_error(f"Hier ist kein Bild dabei.\n{HELP}")
    elif files[0].get_path():
        read_file(files[0].get_path(), on_data, on_error)
    elif files[0].get_uri().startswith(("https://", "http://")):
        _download(files[0].get_uri(), on_data, on_error)
    else:
        on_error(f"Das Bild ließ sich nicht laden.\n{HELP}")


# ---------- Datei wählen ----------
def choose(parent, on_data, on_error):
    dialog = Gtk.FileDialog(title="Cover wählen")
    images = Gtk.FileFilter(name="Bilder")
    for suffix in SUFFIXES:
        images.add_suffix(suffix)
    filters = Gio.ListStore(item_type=Gtk.FileFilter)
    filters.append(images)
    dialog.set_filters(filters)
    dialog.set_default_filter(images)

    def done(dlg, result):
        try:
            gfile = dlg.open_finish(result)
        except GLib.Error:                                      # abgebrochen
            return
        if gfile.get_path():
            read_file(gfile.get_path(), on_data, on_error)
    dialog.open(parent, None, done)


# ---------- Zwischenablage ----------
def _clipboard_types(widget):
    formats = widget.get_clipboard().get_formats().union_deserialize_gtypes()
    return [kind for kind in (Gdk.Texture, Gdk.FileList) if formats.contain_gtype(kind)]


def can_paste(widget):
    return bool(_clipboard_types(widget))


def paste(widget, on_data, on_error):
    kinds = _clipboard_types(widget)
    if not kinds:
        on_error(f"In der Zwischenablage ist kein Bild.\n{HELP}")
        return

    def done(clipboard, result):
        try:
            value = clipboard.read_value_finish(result)
        except GLib.Error as err:
            on_error(f"Das Einfügen ging nicht: {err.message}")
            return
        read_value(value, on_data, on_error)
    widget.get_clipboard().read_value_async(kinds[0], GLib.PRIORITY_DEFAULT, None, done)


def add_paste_key(widget, key, callback):
    """Strg+V (key, siehe shortcuts.primary) im Widget ruft callback(). In einem Textfeld fügt es weiter
    Text ein, wenn in der Zwischenablage welcher ist."""
    def pressed(_widget, _args):
        if not can_paste(widget):
            return False
        focus = widget.get_root().get_focus() if widget.get_root() is not None else None
        if isinstance(focus, (Gtk.Text, Gtk.TextView)) and widget.get_clipboard().get_formats() \
                .union_deserialize_gtypes().contain_gtype(GObject.TYPE_STRING):
            return False
        callback()
        return True
    controller = Gtk.ShortcutController(propagation_phase=Gtk.PropagationPhase.CAPTURE)
    controller.add_shortcut(Gtk.Shortcut(trigger=Gtk.ShortcutTrigger.parse_string(key),
                                         action=Gtk.CallbackAction.new(pressed)))
    widget.add_controller(controller)


# ---------- Hereinziehen ----------
def add_drop(widget, on_drop, on_motion=None):
    """on_drop(value, x, y) nach dem Loslassen (value siehe read_value); on_motion(x, y) davor."""
    drop = Gtk.DropTarget(actions=Gdk.DragAction.COPY)
    drop.set_gtypes([Gdk.Texture, Gdk.FileList])

    def dropped(_target, value, x, y):
        GLib.idle_add(lambda: on_drop(value, x, y) and False, priority=GLib.PRIORITY_DEFAULT)  # nach dem Drop
        return True
    drop.connect("drop", dropped)
    if on_motion is not None:
        def moved(_target, x, y):
            on_motion(x, y)
            return Gdk.DragAction.COPY
        drop.connect("motion", moved)
    widget.add_controller(drop)
