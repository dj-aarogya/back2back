# PyInstaller-Bauplan für macOS (conda-forge), siehe .github/workflows/macos-build.yml.
# Ergebnis: dist/Back2Back.app samt GTK, GStreamer und Python; läuft ab macOS 10.15 (Intel)
# bzw. 11 (Apple Silicon), weil conda-forge seine Bibliotheken für diese Versionen baut.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
APP_ID = "com.wellenwandler.Back2Back"
VERSION = os.environ.get("B2B_VERSION", "0.0")

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    hiddenimports=["mutagen", "numpy"],
    datas=[(os.path.join(ROOT, "icons"), "icons")],
    hooksconfig={
        "gi": {
            "icons": ["Adwaita"],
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
