Beta-Version von Back2Back. Vor dem ersten Start einer neuen Version bitte die Mediathek
sichern (`~/.local/share/back2back/` bzw. unter Windows `%LOCALAPPDATA%\back2back\`).

**Neu in Beta 6**

Abgleich:
- Neue Fenster für alle Programme: links, was geholt wird, rechts, was geschickt wird, je Zeile mit Anzahl und Schalter.
  Selten Gebrauchtes steckt in den Experteneinstellungen. Die Einstellungsseiten sehen genauso aus.
- Navidrome: Favoriten, Bewertungen und Playlists lassen sich je Richtung ein- und ausschalten.
- Fehlt beim Abgleich im Netzwerk oder mit Tidal noch Ordner oder Anmeldung, geht es nach dem Sichern der Einstellungen
  gleich weiter.
- Playlists aus dem Abgleich samt Ordnern als eigene übernehmen: auf „Playlists“ ziehen oder per Rechtsklick.
- Playlists samt Ordnern als iTunes-XML exportieren, zum Beispiel für Mixxx, auf Wunsch automatisch beim Beenden.

Netzwerk-Abgleich:
- Deutlich schneller: Was im Netzwerk liegt, steht dort in einer Dateiliste. „Gründlich prüfen“ sieht trotzdem alles
  durch. Das Fenster bleibt dabei bedienbar.
- Dateien mit Zeichen wie `"`, `:`, `|` oder `?` im Namen lassen sich auf Windows-Freigaben kopieren.
- Warnt, wenn der Platz nicht reicht oder die Freigabe nicht verbunden ist. Audiodateien auf Wunsch nur in eine Richtung.

Decks:
- Keylock hält die Schläge genau im Takt: Zwei Decks im Sync laufen nicht mehr hörbar auseinander.
- Sync läuft auch mit dynamischen Beatgrids ruhig, und Loops springen dabei nicht mehr.

Mediathek:
- Die Analyse mehrerer Tracks läuft im Hintergrund, ohne etwas zu sperren.
- Mediathek, Formate und Favoriten lassen sich nach Datum, Genre, Erscheinungsjahr, Bewertung oder Farbe unterteilen
  (Rechtsklick → „Unterteilen nach“). Lange Listen teilen sich von selbst auf.
- Einzelne Genres, Jahre, Farben, Bewertungen und Tags ausblenden: Rechtsklick → „Einträge auswählen …“. Die
  Seitenleiste ist übersichtlicher gestaltet.
- Mehrere Tracks bearbeiten: Unterschiedliche Werte sind überall gekennzeichnet und lassen sich mit einem Klick leeren.

Bitte beachten:
- Beim Netzwerk-Abgleich bitte alle Geräte auf Beta 6 bringen. Ältere Versionen finden Dateien mit ersetzten Zeichen im
  Namen nicht und tragen nichts in die Dateiliste ein. Der erste Abgleich sieht noch einmal alles durch.
- Die Listen in der Seitenleiste sind teils anders unterteilt. Wer automatische Listen (etwa Favoriten nach Jahr) abgleicht
  oder exportiert, sieht am besten einmal unter „Auswählen …“ nach, ob die Häkchen noch stimmen.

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
