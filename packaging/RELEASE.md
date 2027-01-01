Beta-Version von Back2Back. Vor dem ersten Start einer neuen Version bitte die Mediathek
sichern (`~/.local/share/back2back/` bzw. unter Windows `%LOCALAPPDATA%\back2back\`).

**Neu in Beta 5**

Stabiler:
- Der Ton läuft beim Speichern, beim Abgleich und beim Bearbeiten von Tracks durch. Keylock schaltet ohne Pause um,
  Sprünge mit nur einem Deck sind schneller.
- Hänger beim Springen, nach einem Trackwechsel und beim Abgleich mit Mixxx und Traktor behoben.
- Abstürze auf alter Intel-Grafik (z. B. HD 4000) unter Linux behoben.
- Bearbeitetes wird sofort gesichert. Nach einem Absturz oder Hänger liegt eine `absturz-alt.txt` neben der Mediathek;
  bitte bei einer Fehlermeldung mitschicken.

Klang:
- Gehaltene Töne und Akkorde klingen sauber. Bisher leierten sie leicht, auch bei Originaltempo.

Decks:
- Decks lassen sich zu einer schmalen Zeile minimieren (Umschalt+D), Umschalt+X wechselt zwischen einem und zwei Decks.
- Doppelklick lädt in das freie Deck; ob der Track gleich spielt, steht unter Einstellungen → Deck. Abspielen auf einem
  leeren Deck startet nichts mehr.
- Das Mausrad zoomt die Wellenform. „Takt 1 hier“ (Umschalt+G) legt den Taktanfang an die Abspielposition.
- Rekordbox-Beatgrids mit Tempowechsel springen nicht mehr.
- Die Analyse erkennt das Tempo deutlich zuverlässiger; halbes oder zwei Drittel des Tempos kommt kaum noch heraus.

Tracks und Inventar:
- Track-Editor: neuer Reiter „Raster und Cues“ mit Vorhören und Metronom, Blättern zum nächsten Track, Vorschläge beim
  Tippen, freie Datumseingabe. Eine Analyse lässt sich rückgängig machen.
- Cover hereinziehen oder einfügen, auch je Exemplar. Außerhalb des Basis-Pfads schreibt Back2Back eine `cover.png` nur noch auf Wunsch.
- Ein Import-Ordner für alles Neue; seine Unterordner bestimmen Händler oder Tonträger.

Abgleich und Einstellungen:
- Quellen: je Attribut eine Hauptquelle wählen, auch die Datei-Tags.
- Discogs-Sammlung aus dem CSV-Export übernehmen, auf Wunsch mit Titelpositionen (A1, B2 …).
- Unklare Zuordnungen lassen sich in der Vorschau direkt klären.
- Einstellungen exportieren und importieren, auch im Einrichtungs-Assistenten.
- Label und Katalognummer werden aus den dafür vorgesehenen Datei-Tags gelesen.
- „Beim Start“ ist für alle Programme gleich einstellbar. Traktor gleicht auf Wunsch auch ohne Fenster in beide Richtungen ab.
- Raster, Cues und Loops aus Rekordbox liegen jetzt bei allen MP3s richtig, nicht nur bei denen von LAME.

Bitte beachten:
- Einmal neu mit Rekordbox abgleichen und erst danach USB-Sticks neu exportieren: Bei MP3s, die nicht von LAME stammen,
  lagen Raster und Cues bisher bis zu 51 ms zu früh.
- Die Katalognummer aus dem Kommentar und das Label aus der Gruppierung übernimmt Back2Back nur noch, wenn du es unter
  Einstellungen → Mediathek einschaltest (Experteneinstellung).
- Die Track-Tabelle hat eine neue Grundeinstellung für Reihenfolge und Breite der Spalten.

**Windows 10/11 (64 Bit):** `Back2Back-windows-….zip` entpacken und `Back2Back.exe` starten.
Bei Problemen `Back2Back-Debug.exe` starten – das Konsolenfenster zeigt Fehlermeldungen.

**Linux, Flatpak** (jede Distribution): `flatpak install --user Back2Back-….flatpak`
(die GNOME-Laufzeit kommt von Flathub).

**Linux, .deb** (Debian 12+, Ubuntu 24.04+, Linux Mint 22+):
`sudo apt install ./back2back_…_all.deb`

**macOS** (Intel ab 10.15 Catalina; Apple Silicon über Rosetta 2): `Back2Back-macos-….dmg`
öffnen, Back2Back in „Programme“ ziehen. Die App ist nicht signiert: beim ersten Start
Rechtsklick → „Öffnen“.

Fehler und Wünsche gerne als Issue.
