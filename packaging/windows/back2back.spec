# PyInstaller-Bauplan für Windows (MSYS2/UCRT64), siehe .github/workflows/windows-build.yml.
# Ergebnis: dist/Back2Back/ mit Back2Back.exe (ohne Konsole) und Back2Back-Debug.exe (mit Konsole,
# zeigt Fehlermeldungen) samt GTK, GStreamer und Python.
import os

ROOT = os.path.abspath(os.path.join(SPECPATH, "..", ".."))

a = Analysis(
    [os.path.join(ROOT, "main.py")],
    pathex=[ROOT],
    hiddenimports=["mutagen", "numpy"],
    datas=[(os.path.join(ROOT, "icons"), "icons")],          # Programm-Icon für die Fenster
    hooksconfig={
        "gi": {
            "icons": ["Adwaita"],
            "themes": ["Adwaita"],
            "languages": ["de"],
            "module-versions": {"Gtk": "4.0", "Gdk": "4.0", "Gst": "1.0", "GdkPixbuf": "2.0"},
        },
        "gstreamer": {
            # nur, was Wiedergabe und Analyse brauchen (Audio), sonst wird das Paket riesig
            # ohne "fdkaac": dessen Lizenz verträgt sich nicht mit der GPL (AAC dekodieren faad und mediafoundation)
            "include_plugins": [
                "coreelements", "playback", "typefindfunctions", "app", "audioconvert",
                "audioresample", "volume", "autodetect", "directsound", "wasapi", "wavparse",
                "audioparsers", "id3demux", "apetag", "isomp4", "flac", "mpg123", "aiff",
                "faad", "mediafoundation", "ogg", "vorbis", "opus", "icydemux",
                "pbtypes", "audiomixer", "audiofx", "audiotestsrc",
            ],
        },
    },
    excludes=["tkinter", "test", "unittest"],
)
pyz = PYZ(a.pure)

common = dict(exclude_binaries=True, debug=False, strip=False, upx=False,
              icon=os.path.join(ROOT, "icons", "back2back.ico"))       # Icon der EXE im Explorer
exe = EXE(pyz, a.scripts, [], name="Back2Back", console=False, **common)
exe_debug = EXE(pyz, a.scripts, [], name="Back2Back-Debug", console=True, **common)

coll = COLLECT(exe, exe_debug, a.binaries, a.datas, strip=False, upx=False, name="Back2Back")
