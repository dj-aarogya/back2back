Beta-Version von Back2Back. Vor dem ersten Start einer neuen Version bitte die Mediathek
sichern (`~/.local/share/back2back/` bzw. unter Windows `%LOCALAPPDATA%\back2back\`).

**Neu in Beta 4**
- Wichtige Korrektur: In Beta 3 blieb die Wiedergabe stehen, sobald in ein einzeln laufendes Deck
  ein zweiter Track geladen wurde.

**Neu in Beta 3**
- Latenz oder Ausgabegerät bei laufender Wiedergabe wechseln: Decks bleiben nicht mehr stehen,
  das Programm hängt mit Sync nicht mehr. Eine kurze Pause beim Umschalten ist normal.
- Sprung, Cue oder Play direkt nach einer Tempoänderung (Pitch, Sync) oder in einer Schleife konnte
  das Programm einfrieren – behoben.
- Kommt ein Deck einmal nicht in Gang, lädt es sich von selbst an derselben Stelle neu.
- macOS: Fehlermeldung zu „GioUnix“ beim Start behoben.

**Seit Beta 2**
- Windows: Die Tonausgabe funktioniert, und Tracks halten am Ende an.
- Beatjump, Sync auf den nächsten Beat, Restzeit-Anzeige.
- Das Inventar öffnet bei großen Mediatheken schneller; Spalten lassen sich auch unter Windows
  verschieben.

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
