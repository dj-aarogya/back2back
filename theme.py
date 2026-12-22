"""Erscheinungsbild: hell, dunkel oder wie das System (Einstellung „theme“).

GTK folgt unter Linux meist selbst der Systemeinstellung (Desktop-Portal), unter Windows nicht.
Für „system“ wird darum die Einstellung des Betriebssystems gelesen und, solange sie gilt,
regelmäßig nachgeschaut, damit ein Wechsel in Windows auch im laufenden Programm ankommt.
"""
import os
import re
import sys

import gi
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk

THEMES = [("system", "Wie das System"), ("light", "Hell"), ("dark", "Dunkel")]
THEME_KEYS = [key for key, _ in THEMES]
DEFAULT = "system"
POLL_S = 5                                  # wie oft „system“ die Einstellung erneut liest

_state = {"choice": DEFAULT, "timer": 0, "portal": None, "forced": False, "theme_name": None}
_DARK_SUFFIX = re.compile(r"[-_ ]?dark(?=$|[-_ ])", re.IGNORECASE)


def light_variant(name):
    """Helle Variante eines Themennamens („Adwaita-dark“ -> „Adwaita“, „Mint-Y-Dark-Aqua“ ->
    „Mint-Y-Aqua“); None, wenn der Name nicht dunkel ist."""
    if not name or "dark" not in name.casefold():
        return None
    return _DARK_SUFFIX.sub("", name).strip("-_ ") or "Adwaita"


def env_forced():
    """GTK_THEME (z. B. „Adwaita:dark“) legt das Theme fest; dagegen kommt das Programm nicht an."""
    return bool(os.environ.get("GTK_THEME"))


def _windows_dark():
    """Windows 10/11: „Standard-App-Modus“ (AppsUseLightTheme = 0 heißt dunkel)."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return None


def _portal_dark():
    """Linux: Desktop-Portal org.freedesktop.appearance color-scheme (1 = dunkel bevorzugt)."""
    try:
        if _state["portal"] is None:
            _state["portal"] = Gio.DBusProxy.new_for_bus_sync(
                Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES, None,
                "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
                "org.freedesktop.portal.Settings", None)
        reply = _state["portal"].call_sync(
            "ReadOne", GLib.Variant("(ss)", ("org.freedesktop.appearance", "color-scheme")),
            Gio.DBusCallFlags.NONE, 500, None)
        value = reply.unpack()[0]
        return {1: True, 2: False}.get(value)
    except Exception:                           # kein Portal, keine Session, alte Version …
        return None


def _gnome_dark():
    """Linux ohne Portal: GNOME/Cinnamon-Einstellungen (color-scheme bzw. Themenname)."""
    source = Gio.SettingsSchemaSource.get_default()
    for schema_id, key in (("org.gnome.desktop.interface", "color-scheme"),
                           ("org.cinnamon.desktop.interface", "gtk-theme"),
                           ("org.gnome.desktop.interface", "gtk-theme")):
        schema = source.lookup(schema_id, True) if source else None
        if schema is None or not schema.has_key(key):
            continue
        value = Gio.Settings.new(schema_id).get_string(key).casefold()
        if key == "color-scheme":
            if value in ("prefer-dark", "prefer-light"):
                return value == "prefer-dark"
        elif value:
            return "dark" in value
    return None


def system_prefers_dark():
    """True/False laut Betriebssystem, None wenn unbekannt."""
    if sys.platform == "win32":
        return _windows_dark()
    dark = _portal_dark()
    return dark if dark is not None else _gnome_dark()


def _set_dark(dark):
    settings = Gtk.Settings.get_default()
    if settings is None:
        return
    _state["forced"] = True
    # Ist ein dunkles Theme eingestellt (z. B. „Adwaita-dark“), hilft „hell bevorzugen“ nicht:
    # dann dessen helle Variante nehmen und das ursprüngliche Theme für später merken.
    if _state["theme_name"] is None:
        _state["theme_name"] = settings.props.gtk_theme_name or ""
    original = _state["theme_name"]
    wanted = (light_variant(original) if not dark else None) or original
    if wanted and settings.props.gtk_theme_name != wanted:
        settings.props.gtk_theme_name = wanted
    if settings.find_property("gtk-interface-color-scheme") is not None:     # GTK >= 4.20
        scheme = Gtk.InterfaceColorScheme.DARK if dark else Gtk.InterfaceColorScheme.LIGHT
        if settings.props.gtk_interface_color_scheme != scheme:
            settings.props.gtk_interface_color_scheme = scheme
    if settings.props.gtk_application_prefer_dark_theme != dark:
        settings.props.gtk_application_prefer_dark_theme = dark


def _poll():
    dark = system_prefers_dark()
    if dark is not None:
        _set_dark(dark)
    return GLib.SOURCE_CONTINUE


TEXT_SCALES = (80, 90, 100, 110, 125, 150, 175, 200)      # Prozent
_scale = {"base": None, "factor": 1.0}


def set_text_scale(percent):
    """Schriftgröße der ganzen Oberfläche in Prozent (100 = wie vom System vorgegeben). Wirkt
    sofort: Texte, Tabellenzeilen, Knöpfe und Menüs wachsen mit."""
    settings = Gtk.Settings.get_default()
    if settings is None:
        return
    try:
        factor = min(max(float(percent or 100), 50), 300) / 100
    except (TypeError, ValueError):
        factor = 1.0
    if _scale["base"] is None:
        base = settings.props.gtk_xft_dpi
        _scale["base"] = base if base and base > 0 else 96 * 1024
    _scale["factor"] = factor
    settings.props.gtk_xft_dpi = int(round(_scale["base"] * factor))


def text_scale():
    """Aktueller Faktor (1.0 = 100 %) für selbst gezeichnete Schrift (Wellenform, Deck)."""
    return _scale["factor"]


def apply(choice):
    """Erscheinungsbild setzen: "system", "light" oder "dark"."""
    choice = choice if choice in THEME_KEYS else DEFAULT
    _state["choice"] = choice
    if _state["timer"]:
        GLib.source_remove(_state["timer"])
        _state["timer"] = 0
    if choice == "system":
        dark = system_prefers_dark()
        if dark is not None:
            _set_dark(dark)
            _state["timer"] = GLib.timeout_add_seconds(POLL_S, _poll)
        elif _state["forced"]:                  # unbekannt: GTK-Vorgabe wiederherstellen
            _set_dark(False)
    else:
        _set_dark(choice == "dark")
