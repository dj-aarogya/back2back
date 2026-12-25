# PyInstaller-Bauplan für macOS (conda-forge), siehe .github/workflows/macos-build.yml.
# Ergebnis: dist/Back2Back.app samt GTK, GStreamer und Python; läuft ab macOS 10.15 (Intel)
# bzw. 11 (Apple Silicon), weil conda-forge seine Bibliotheken für diese Versionen baut.
import os
import sys

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
# conda-forge schreibt in die GObject-Typinformationen nur den Namen der Bibliothek
# („libgio-2.0.0.dylib“), Homebrew den vollen Pfad. PyInstaller sucht solche Namen unter macOS
# nur über DYLD_LIBRARY_PATH und in /usr/lib; deshalb zuerst im lib-Ordner der Umgebung suchen.
CONDA_LIB = os.path.join(sys.prefix, "lib")
import PyInstaller.utils.hooks.gi as _gi_hooks          # noqa: E402

_find_system_library = _gi_hooks.findSystemLibrary


def _find_in_env_first(name):
    path = os.path.join(CONDA_LIB, name)
    return path if not os.path.isabs(name) and os.path.isfile(path) else _find_system_library(name)


_gi_hooks.findSystemLibrary = _find_in_env_first


def _adwaita_icons():
    """Adwaita-Icons für den eigenen icons-Ordner (den Back2Back beim Start als Suchpfad anhängt).
    Nicht über den GTK-Hook nach share/icons: die symbolischen Links darin (Mauszeiger) bringen
    PyInstaller beim Einsortieren ins .app-Paket durcheinander. Mauszeiger braucht macOS nicht."""
    base = os.path.join(sys.prefix, "share", "icons", "Adwaita")
    out = []
    for folder, _dirs, files in os.walk(base):
        rel = os.path.relpath(folder, base)
        if rel.split(os.sep)[0] == "cursors":
            continue
        for name in files:
            path = os.path.join(folder, name)
            if not os.path.islink(path):
                out.append((path, os.path.normpath(os.path.join("icons", "Adwaita", rel))))
    return out


def _platform_typelibs():
    """GioUnix und GLibUnix: Seit GLib 2.86 lädt GObject-Introspection sie von selbst zu Gio und GLib
    dazu. PyInstaller kennt sie nicht; ohne sie gibt es beim Start eine Fehlermeldung."""
    binaries, datas, imports = [], [], []
    for name in ("GLibUnix", "GioUnix"):
        info = _gi_hooks.GiModuleInfo(name, "2.0")
        if info.available:                     # ältere GLib-Ausgaben haben sie nicht
            found = info.collect_typelib_data()
            binaries += found[0]
            datas += found[1]
            imports += found[2]
    return binaries, datas, imports


APP_ID = "com.wellenwandler.Back2Back"
VERSION = os.environ.get("B2B_VERSION", "0.0")

_unix_binaries, _unix_datas, _unix_imports = _platform_typelibs()

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT, CONDA_LIB],          # auch für die Suche über DYLD_LIBRARY_PATH (ctypes)
    hiddenimports=["mutagen", "numpy"] + _unix_imports,
    binaries=_unix_binaries,
    datas=[(os.path.join(ROOT, "icons"), "icons")] + _adwaita_icons() + _unix_datas,
    hooksconfig={
        "gi": {
            "icons": [],                       # Adwaita kommt über _adwaita_icons() in icons/
            "themes": ["Adwaita"],
            "languages": ["de"],
            "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "Gst": "1.0", "GdkPixbuf": "2.0"},
        },
        "gstreamer": {
            # nur, was Wiedergabe und Analyse brauchen (Audio); osxaudio für die Ausgabe,
            # libav und applemedia für AAC/m4a
            "include_plugins": [
                "coreelements", "playback", "typefindfunctions", "app", "audioconvert",
                "audioresample", "volume", "autodetect", "osxaudio", "wavparse",
                "audioparsers", "id3demux", "apetag", "isomp4", "flac", "mpg123", "aiff",
                "libav", "applemedia", "ogg", "vorbis", "opus", "icydemux",
                "pbtypes", "audiomixer", "audiofx", "audiotestsrc",
            ],
        },
    },
    excludes=["tkinter", "test", "unittest"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], name="Back2Back", console=False, exclude_binaries=True,
          debug=False, strip=False, upx=False, argv_emulation=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="Back2Back")
app = BUNDLE(
    coll,
    name="Back2Back.app",
    icon=os.path.join(ROOT, "icons", "back2back.icns"),
    bundle_identifier=APP_ID,
    version=VERSION,
    info_plist={
        "CFBundleName": "Back2Back",
        "CFBundleDisplayName": "Back2Back",
        "CFBundleShortVersionString": VERSION,
        "LSMinimumSystemVersion": "10.15",
        "NSHighResolutionCapable": True,
        "LSApplicationCategoryType": "public.app-category.music",
        "NSHumanReadableCopyright": "GPL-3.0-or-later",
    },
)
