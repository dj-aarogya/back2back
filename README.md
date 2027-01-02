# Back2Back

Back2Back wurde zur Verwaltung einer Musik-Mediathek für DJs entwickelt. Die Mediathek 
enthält Audiodateien und physische Tonträger (Vinyl, CD, Tape). Die Daten verschiedener 
Musik- und DJ-Programme können hier zusammengeführt bzw. direkt im Programm analysiert 
und verwaltet werden. Der direkte Abgleich zu Traktor oder Mixxx sowie die Möglichkeit
des Exports auf USB-Stick für Pioneer-DJ-Player machen die Daten für die Performance
verfügbar.

> Status: Beta. Läuft unter Linux, Windows und macOS (Intel, ab 10.15). Vor Updates bitte die Mediathek sichern
> (siehe [Daten](#daten)).

## Funktionen

**Mediathek**
- Tracks importieren: Dateien oder Ordner, auch per Drag & Drop aufs Fenster.
- Tracks ohne Datei anlegen, etwa für Platten, die noch nicht digitalisiert sind.
- Exemplare je Track: Format (Vinyl, File, CD, Tape) und Status (Im Besitz,
  Gesucht, Verkauft, Verschenkt, Verloren, Andere). Pro Exemplar lassen sich Kauf- und
  Abgangsdatum, Preis und Verkaufswert speichern. Im Mehrfach-Editor ändert der Reiter
  „Exemplare“ die Exemplare eines Formats und Status in allen markierten Tracks.
  Felder mit „(mehrere Werte)“ bleiben unverändert; das Symbol rechts im Feld leert sie beim Sichern bei allen.
  Rechtsklick → „Exemplar hinzufügen“ gibt allen markierten Tracks ein Exemplar in einem
  Format (z. B. das Vinyl zum Download); Label, Kat.-Nr. und Kaufdaten kommen vom Vorhandenen.
- Inventar: alle Album-Exemplare als Tabelle (eine Zeile je Album und Pressung, über alle
  Tracks des Albums zusammengefasst). Filter nach Format und Status, Suche, sortierbare und
  ein-/ausblendbare Spalten mit Summen für Kaufpreise und Verkaufswerte. Markierte Zeilen
  bearbeiten, abgeben (ein Gesamtbetrag wird auf die Exemplare ohne eigenen Verkaufswert
  aufgeteilt), ihnen ein weiteres Exemplar geben (z. B. das Vinyl zum Download), Etiketten
  für genau diese Exemplare drucken oder ihre Tracks in der Mediathek zeigen. Ein „*“ in einer Zelle heißt: die Einträge an den Tracks
  unterscheiden sich. Rechtsklick auf Tracks → „Im Inventar zeigen“ markiert ihre Exemplare.
- Standorte: unter „Inventar“ steht je Standort eine Liste – z.B.: Stapel, Kisten, Regale, Koffer,
  Taschen … – plus „Ohne Standort“. Rechtsklick → „Neuer Standort …“, Umbenennen, Entfernen.
  Zeilen aus dem Inventar auf einen Standort ziehen oder über „Standort ▸“ zuordnen. Wer
  Exemplare abgibt, leert ihren Standort; ein Stapel zum Verkaufen ist danach leer. Die Liste
  der Standorte teilt der Netzwerk-Abgleich mit den anderen Geräten.
- Sidebar mit automatischen Listen, unter anderem:
  - je Format nach Kaufdatum; Tonträger ohne stehen unter „Ohne Kaufdatum“, bei Dateien zählt ersatzweise das
    Hinzufügedatum,
  - je Format „Nicht digitalisiert“,
  - „Abgegeben“ nach Jahr,
  - die „Wunschliste“ für gesuchte Tracks,
  - „Favoriten“ nach Genre,
  - „Tags“ mit einer Liste je Tag (Rechtsklick: Tag in der ganzen Mediathek umbenennen,
    zusammenführen oder entfernen).

  Mediathek, Formate und Favoriten lassen sich auch anders unterteilen: nach Datum, Genre, Erscheinungsjahr, Bewertung
  oder Farbe, auf Wunsch nach mehreren zugleich; Listen mit mehr als 99 Tracks (im Expertenmodus einstellbar) teilen sich auf: Genres nach den
  weiteren Genres ihrer Tracks, alles andere nach Jahren und Monaten (Rechtsklick → „Unterteilen nach“ oder Einstellungen → Anzeige).

  Einzelne Quellen der Seitenleiste lassen sich in den Einstellungen oder per Rechtsklick ausblenden, ebenso
  einzelne Genres, Jahre, Farben, Bewertungen und Tags. Rechtsklick → „Einträge auswählen …“ zeigt alle mit Häkchen.
- Filterspalten über der Tabelle, frei wählbar per Rechtsklick: Genre, Label, Album,
  Artist, Tonart (gleiche Tonart in jeder Schreibweise zusammengefasst, nach Quintenzirkel),
  BPM-Bereiche, Jahrzehnt, Jahr, Bewertung und Farbe.
- **≈ Passend** (Umschalt+P): zeigt nur Tracks, die zum laufenden Deck passen – Tonart
  harmonisch verträglich (gleich, ±1 im Camelot-Rad, Parallel-Tonart) und Tempo im Bereich
  (±6 %), mit Pitch und ohne Keylock mit der klingenden Tonart. Laufen beide Decks, bleibt der
  Bezug beim bisherigen, bis es stoppt. Rechtsklick: Tempo-Bereich, halbes/doppeltes Tempo,
  Tonart streng oder egal. Die Track-Tabelle hat frei wählbare
  Spalten, darunter ISRC, Jahr, Tonart, BPM, Bewertung, Farbe, Kommentar und Tags. Vorn zeigen ▥ und ▼, ob
  ein Track schon ein Beatgrid und Cues hat (Klick auf den Spaltenkopf: Unbearbeitete zuerst). Rechtsklick auf
  die Spaltenköpfe wählt Spalten; „Zurücksetzen“ stellt Reihenfolge und Breiten wieder her.
- Eigene Tags je Track, über das Kontextmenü oder den Editor. Die „My Tags“ aus
  Rekordbox (`/* Tag1 / Tag2 */` im Kommentar) werden beim Import und Abgleich
  übernommen und beim Export wieder in den Kommentar geschrieben.
- Metadaten der Dateien (ID3, MP4, FLAC, …) werden gelesen und geschrieben, Cover inklusive.
- Track-Editor: Strg+I, F2 oder Rechtsklick → Eigenschaften. Die Pfeile unten links (Alt+↑/↓) sichern und wechseln
  zum vorigen oder nächsten Track der Liste. Beim Tippen von Künstler, Album, Genre, Tag, Label, Händler oder Standort
  erscheinen passende Einträge anderer Tracks, auch bei Tippfehlern (↓ und Eingabe übernehmen). Ein Datum geht als
  5.11.22, 11/2022, Nov 2022 oder „gestern“.
- Cover: Im Basis-Pfad liegen sie als `cover.png` neben den Dateien (auch Navidrome zeigt sie), alle anderen in
  einer eigenen Ablage; andere Musikordner bleiben unverändert. Auf Wunsch kommt ein
  Cover der Ablage als `cover.png` in den Albumordner (Häkchen in den Eigenschaften oder Rechtsklick im Inventar). Im Inventar kann jede Platte, CD oder Kassette
  ein eigenes Bild bekommen: aus dem Browser oder Dateimanager auf die Zeile ziehen, kopieren und mit Strg+V einfügen
  oder per Rechtsklick wählen. Im Track-Editor geht das genauso.

**Analyse und Deck**
- Wellenform, BPM, Beatgrid und Tonart.
- Bis zu 8 Hot Cues und 8 Memory Cues. „M“ setzt einen Memory Cue; läuft gerade ein Loop,
  wird der Loop als Memory Cue gesichert (nochmal „M“ entfernt ihn). Eine freie Hot-Cue-Taste
  sichert einen laufenden Loop ebenso.
- „Q“ in der Deck-Leiste (Taste Q) schaltet das Einrasten auf den Beat für beide Decks: Cues
  und Loops landen auf dem nächsten Beat, ein frisch geladener Track steht am ersten Cue.
- Deck-Leiste unten zum Vorhören, mit Übersicht und zoombarem Ausschnitt der Wellenform
  (Mausrad oder +/−). „Details“ klappt Beatgrid, Loops und Cues zum Bearbeiten auf.
- Rechtsklick → Eigenschaften → „Raster und Cues“: mit Metronom vorhören, Memory Cues, Hot Cues und Loops
  setzen, benennen und löschen, Raster, Cues und Loops gemeinsam verschieben. Leertaste, C, M, 1–8 und die Sprungtasten
  gelten dort wie im Deck; Vorhören hält laufende Decks an. Bekommt ein Track eine andere Audiodatei, fragt Back2Back, ob du das gleich prüfen willst; sonst steht
  er unter „Abgleich → Dateien → Raster prüfen“. Passt es bei mehreren ohnehin: markieren, Rechtsklick → „Raster als
  geprüft markieren“.
- Liegt die Analyse daneben: im Deck „Rückgängig“ (Strg+Z) für Raster, Tempo und Tonart, später und für mehrere Tracks
  Rechtsklick → „Analyse → Analyse rückgängig machen“ (bis zum Beenden des Programms). Cues und Loops bleiben.
- Doppelklick auf einen Track lädt ihn in Deck A, läuft es, in Deck B. Ob er gleich spielt, steht unter
  Einstellungen → Deck.
- Der Pfeil rechts in der Deck-Leiste (Umschalt+D) minimiert die Decks zu einer schmalen Zeile, damit die
  Tabelle mehr Platz hat (mit Play, Cue, Sync und Crossfader); Tempo und Loops gelten weiter. Umschalt+X wechselt zwischen einem und zwei Decks.
- Zwei Decks (A und B) mit Crossfader, um Übergänge vorzubereiten: Rechtsklick
  → „In Deck laden → Deck B“, Umschalt+B oder Track auf die Spur eines Decks ziehen. Aktiv (für Tastenkürzel und Details) ist das zuletzt
  bediente Deck, X wechselt es. Leertaste und C steuern das aktive Deck; unabhängig davon gilt
  R/F für Cue/Play von Deck A und T/G für Deck B (wie zwei CDJs: Cue über Play).
- Pitch-Fader je Deck (±8 oder ±16 %), Tempo kann auch als % oder BPM eingegeben werden (bis ±50 %, der
  Fader steht dann am Anschlag), Schieben/Bremsen mit den Dreieck-Tasten ◀/▶. Mit Keylock (Key-Taste
  je Deck, markiert = an, Umschalt+K) bleibt die Tonhöhe gleich; ohne Keylock ändert sie sich mit wie
  am Plattenspieler. Die Key-Taste zeigt die Tonart des Tracks, ohne Keylock die klingende
  (verschoben in Orange, z. B. „Bbm“ statt „Am“ bei +6 %).
- Sync (Taste zwischen ◀ und ▶ oder S): Das Deck richtet sich am Beatgrid aus und übernimmt das Tempo des anderen
  Decks (bei Bedarf doppelt oder halb so schnell); beide Pitch-Fader steuern dann das gemeinsame
  Tempo. Bei einem dynamischen Beatgrid (schwankendes Tempo) folgt es dem Tempo an der jeweiligen
  Stelle; die BPM-Anzeige zeigt das Tempo an der Abspielposition. 
  Play, Cue und Sprünge setzen im Takt ein, auf dem Beat, der beim Drücken am nächsten liegt; kleine
  Abweichungen gleicht es selbst aus. 
  Mit ◀/▶ lässt sich der Versatz von Hand korrigieren, er bleibt dann. Hält das andere Deck an, geht
  Sync aus.
- Beat- und Takt-Sprünge gehen beim Abspielen um genau so viele Beats vor oder zurück und bleiben im
  Takt; angehalten springen sie auf den nächsten bzw. vorigen Beat.
- Klick auf die Zeit im Deck wechselt zwischen gespielter Zeit und Restzeit.
- Wie schnell Play, Cue und Tempo hörbar greifen, lässt sich in den Experteneinstellungen
  unter Einstellungen → Audio → Latenz wählen (Niedrig/Normal/Hoch, je Gerät) auswählen.
- Während langer Arbeiten (Import, Abgleich) sind Mediathek und Menüs gesperrt, die Decks bleiben bedienbar. Die Analyse
  mehrerer Tracks läuft im Hintergrund weiter: Nichts ist gesperrt, Ergebnisse erscheinen nach und nach.
- Stürzt Back2Back ab oder hängt die Oberfläche länger als 10 Sekunden, steht nach dem nächsten Start neben der
  Mediathek (`library.json`) eine `absturz-alt.txt`; bitte bei einer Fehlermeldung mitschicken.
  Unter Linux steht mit installiertem `gdb` nach 20 s Hänger auch die Stelle in GTK darin.
- Auf alter Intel-Grafik (bis etwa 2014, z. B. HD 4000) zeichnet Back2Back unter Linux ohne den Grafiktreiber, weil
  der dort abstürzte. Mit `GSK_RENDERER=ngl python3 main.py` lässt sich das umgehen.
- Wie gut die Tempo-Analyse bei der eigenen Musik trifft, zeigt `python3 tools/tempocheck.py`: Es rechnet 200 Tracks neu
  und vergleicht sie mit den Rastern aus Rekordbox (`rekordbox.xml`). Es liest nur und nennt nur Zahlen.
- Setzt der Ton auf langsamen Rechnern aus: Back2Back aus dem Terminal mit `BACK2BACK_STALLS=1` starten,
  dann meldet es jeden Halt über 40 ms mit Uhrzeit und Stelle im Programm.

**Import-Ordner**
- Ein Ordner für alles Neue (Einstellungen → Import-Ordner). Die Namen seiner Unterordner bestimmen, was
  aus den Dateien wird:

  | Unterordner | wird zu |
  |---|---|
  | `Beatport`, `Bandcamp`, `Tidal` | File, gekauft bei diesem Händler |
  | `Vinyl`, `CD`, `Tape` | Aufnahme von diesem Tonträger |
  | andere, oder direkt im Import-Ordner | File ohne Händler |

  Für jeden Unterordner lässt sich dort etwas anderes wählen: ein anderer Händler, ein Tonträger oder
  „nicht übernehmen“.
- „Datei → Import-Ordner übernehmen …“ (oder automatisch beim Start) übernimmt neue Dateien und entpackt dabei
  ZIP-Archive. Gesuchte Tracks werden automatisch als gekauft markiert, erkannt
  an der ISRC oder an Interpret und Titel.
- Aufnahmen werden die Quelldatei des passenden Tracks ohne Datei mit diesem Tonträger (gleicher Interpret
  und Titel, etwa aus „Vinyl → Nicht digitalisiert“). Passt keiner, entsteht ein neuer Track ohne Kaufdatum.
  Hat ein passender Track schon eine Datei oder ist die Zuordnung unklar, wird die Aufnahme übersprungen; die
  Tracks stehen unter „Abgleich → Aufnahmen → Unklar zugeordnet“. Die Datei lässt sich dann im Trackeditor
  von Hand zuweisen.
- Aufnahmen sollten vorher mit Tags versehen sein (z. B. mit MusicBrainz Picard; mindestens Interpret und
  Titel): Der Dateiname wird nicht ausgewertet.
- Auf Wunsch kommen übernommene Dateien danach in den Papierkorb. Das geht nur mit Basis-Pfad und nur, wenn dort
  eine gleiche Kopie liegt; Übersprungenes und schon Vorhandenes bleibt liegen. Endgültig gelöscht wird nichts.

**Abgleich**
- **Quellen**: je Attribut (Bewertung, Tonart, Label …) eine Hauptquelle wählen, ganze Gruppen auf einmal
  oder einzeln, bei Exemplaren getrennt nach Tonträgern und Dateien. Die Hauptquelle überschreibt, die anderen füllen nur Lücken. Von Hand
  Geändertes bleibt, bis die Hauptquelle ihren Wert selbst ändert; die Vorschau zeigt solche Abweichungen.
- **Rekordbox, iTunes**: Playlists und Track-Daten übernehmen. Playlists unter „Abgleich“ werden eigene, wenn du sie (oder
  ganze Ordner) auf „Playlists“ ziehst oder per Rechtsklick „Playlists mit Ordnern übernehmen“ wählst.
- Zuordnung bei Rekordbox, Traktor und iTunes: nach Pfad, gemerkter Kennung, Album, Titel, Artist und Dauer. Je Track gilt
  ein Eintrag; liegt etwa neben der `.aiff` noch eine `.mp3`, ändert der übrige Eintrag nichts. Bei unklaren Fällen
  (anderes Album, andere Dauer, mehrere passende Tracks) wählst du in der Vorschau den Track.
- Label und Katalognummer kommen beim Lesen der Dateien aus ihren eigenen Tags (ID3 `TPUB` und `TXXX:CATALOGNUMBER`,
  FLAC und Ogg `LABEL` und `CATALOGNUMBER`), wie auch Navidrome sie liest. Freifelder `LABEL` und `ALBUMARTIST`, wie
  Audacity sie in MP3, AIFF und WAV schreibt, gelten, wenn das eigentliche Tag fehlt.
- Wer das Label in der Gruppierung oder die Katalognummer in der ersten Kommentarzeile pflegt, kann beides unter
  Einstellungen → Mediathek einschalten (Experteneinstellung). Das gilt für Import, Datei-Tags und alle Abgleiche.
- **Traktor**: liest die `collection.nml` (Windows und Mac) und übernimmt
  Playlists, Track-Daten, BPM, Tonart, Beatgrid, Hot Cues und Loops.
  Auf Wunsch (Schalter „Zu Traktor schicken“ im Fenster) auch in beide Richtungen: BPM/Beatgrid, Tonart,
  Bewertung, Farbe, Cues und Playlists (in Traktor im Ordner „Back2Back“).
  Traktor muss dabei geschlossen sein. „Beim Start ohne Fenster“ gilt dann ebenfalls für beide Richtungen.
- **Mixxx**: Abgleich in beide Richtungen, für Playlists, Crates, Cues und
  Bewertungen. Wie Traktor muss Mixxx dabei geschlossen sein.
- Die Fenster zeigen links, was geholt, und rechts, was geschickt wird, je mit Anzahl und Schalter. Was wegen eines
  ausgeschalteten Schalters liegen bleibt, geht bei Mixxx, Traktor (beide Richtungen) und Navidrome nicht verloren und ist beim nächsten Mal wieder dabei.
- **Tidal**:
  - Lieblingstracks und eigene Playlists importieren.
  - Unbekannte Tracks auf die Wunschliste setzen.
  - Playlists nach Tidal schreiben.
- **Navidrome**: ausgewählte Listen über die Server-API als Playlists anlegen,
  aktualisieren und wieder löschen; eigene Playlists von dort übernehmen;
  Favoriten und Bewertungen in beide Richtungen abgleichen; zeigt, welche Tracks
  in Navidrome fehlen. Auf Wunsch automatisch beim Start und nach Änderungen.
- **Discogs**: Export der eigenen Sammlung (CSV) übernehmen. Label, Katalognummer, Erscheinungsdatum, Zustand,
  Standort (Ordner der Sammlung) und Notiz gehen an die passenden Tonträger im Inventar, mit Vorschau. Platten,
  die nur in Discogs oder nur hier stehen, werden aufgelistet; der Status ändert sich nicht.
  Danach lassen sich zu diesen Platten die Positionen der Titel (A1, B2 …) von Discogs holen (braucht dessen
  kostenlosen persönlichen Schlüssel): Sie stehen am Exemplar, in der Spalte „Nr.“ und auf Track-Etiketten;
  die Track-Nr. der Datei bleibt. Rechtsklick im Inventar öffnet die Platte auf Discogs; passt die
  Zuordnung nicht, lässt sie sich im Inventar ändern („Discogs-Ausgabe zuordnen …“) und bleibt dann beim Abgleich.
  Von Hand geht es dort auch („Positionen eintragen …“); ohne Eintrag gilt die Track-Nr.
- **Netzwerk**: Mediathek, Einstellungen und Audiodateien zwischen zwei
  Rechnern im Netzwerk abgleichen; Audiodateien auf Wunsch nur in eine Richtung. Geräte ohne Basis-Pfad spielen die Dateien direkt aus dem Netzwerk. Was im
  Audio-Ordner dort nach dem Umbenennen oder Löschen übrig ist, lässt sich danach in den Ordner „entfernt“ verschieben.
  Was im Audio-Ordner liegt, steht dort in `back2back-dateien.json`, so muss der Vergleich nicht jedes Mal alles durchsehen;
  „Gründlich prüfen“ tut es trotzdem, von selbst alle 30 Tage.
  Zeichen, die Windows-Freigaben in Namen ablehnen (`" : | ? * < > \`), werden dort durch ähnliche ersetzt; auf den Geräten
  behalten die Dateien ihre Namen.
  Reicht der Platz nicht oder liegt der Audio-Ordner auf der eigenen Platte (Freigabe nicht verbunden?), warnt das Fenster vorher.
- **Datei-Tags neu einlesen**: später geänderte Tags (z. B. aus Picard) übernehmen, für ausgewählte Tracks oder
  alle geänderten Dateien; nach den Regeln unter „Quellen“ und mit Vorschau. In die Dateien wird nichts geschrieben.
- **Fehlende Dateien suchen**: automatisch verschobene Audiodateien im Basispfad wiederfinden; bei
  gleichen Dateinamen entscheiden die Ordner darüber.

**Export**
- **USB-Stick (Pioneer)**: Pioneer-Datenbank und Analysedateien samt
  Wellenformen, Cues und Beatgrid schreiben.
- **Playlists (M3U)**: ausgewählte Listen als M3U-Dateien in einen Ordner, z. B. für
  Navidrome, Jellyfin oder VLC (Pfade relativ, absolut oder mit ersetztem Anfang).
- **Playlists (iTunes-XML)**: ausgewählte Listen samt Ordnern in eine Datei im Format von iTunes, auf Wunsch
  automatisch beim Beenden. Gedacht für Mixxx, dessen eigene Playlists keine Ordner kennen: dort Rechtsklick auf
  „iTunes“ → „Bibliothek auswählen …“ und die Datei „Back2Back iTunes.xml“ wählen. Die Listen sind in Mixxx nur lesbar, und
  es liest die Datei einmal je Programmstart. BPM, Beatgrids und Cues überträgt weiter der Abgleich mit Mixxx (das
  Format kennt nur gerundete BPM, darum fehlen sie).
- **Etiketten drucken** mit wählbaren Spalten, Vorlagen und Album-Etiketten je Exemplar.
  Zu lange Texte werden mit automatisch gekürzt.

**Einrichtung und Einstellungen**
- Beim ersten Start übernimmt ein Assistent zuvor exportierte Einstellungen aus einer Datei (direkt oder mit
  Prüfen) oder fragt in drei Schritten: Medium, Mediathek-Ordner und Tonart; genutzte Programme mit Dateien,
  Auto-Abgleich und Vorrang; zuletzt eine Liste, was bereit ist, mit Knöpfen für Anmeldung und ersten
  Abgleich. Ungenutzte Programme verschwinden aus
  Menüs und Einstellungen; unter Einstellungen → Anzeige → Experteneinstellungen lassen sie
  sich einzeln wieder einblenden, dort kann der Assistent auch erneut gestartet werden.
- Einstellungen exportieren und importieren (Einstellungen → Sicherungen): eine Datei, zum Beispiel für einen
  anderen Rechner oder eine Neuinstallation. Beim Schreiben und beim Übernehmen lässt sich wählen, was dabei ist
  (Anzeige, Tabellen, Abgleich, Decks, Kürzel, Ordner …). Passwörter, Anmeldungen und der Discogs-Schlüssel stehen
  nie darin; Ordner, die es auf dem Rechner nicht gibt, bleiben weg. Der Stand davor wird gesichert.
- „Dateien und Ordner“: alle Pfade (Datenbanken von Mixxx, Rekordbox, Traktor, iTunes,
  Import-Ordner, Netzwerk) auf einer Seite, mit Status und Suche am üblichen Ort.
- Wellenform in drei Bändern (Standard), einfarbig blau, orange oder grau, oder mit drei
  eigenen Farben.
- Tooltips ausführlich, kurz (nur Name und Tastenkürzel) oder aus.
- Die Menüs zeigen ihre Tastenkürzel (z. B. Strg+O importieren, Strg+N neuer
  Track). Ändern lassen sie sich unter Einstellungen → Tastenkürzel (Experteneinstellung).

## Installation

### Windows
Das ZIP gibt es unter [Releases](https://github.com/dj-aarogya/back2back/releases)
(Vorabversionen) oder als Artefakt des Workflows „Windows-Build“. Entpacken und
`Back2Back.exe` starten, eine Installation ist nicht nötig. Details stehen in
`LIESMICH.txt` im ZIP.

### Linux
Fertige Pakete gibt es unter [Releases](https://github.com/dj-aarogya/back2back/releases)
oder als Artefakt des Workflows „Linux-Build“:

- **Flatpak** (jede Distribution mit Flatpak): `flatpak install --user Back2Back-….flatpak`,
  die GNOME-Laufzeit lädt Flatpak dabei von Flathub nach.
- **.deb** (Debian 12+, Ubuntu 24.04+, Linux Mint 22+): `sudo apt install ./back2back_…_all.deb`

Beide nutzen dieselbe Mediathek wie das direkt gestartete Programm
(`~/.local/share/back2back/`).

Direkt aus dem Quellcode: Voraussetzungen sind Python ≥ 3.10, GTK 4, PyGObject, GStreamer (base, good, bad),
pycairo, NumPy und Mutagen.

Debian/Ubuntu:
```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-gstreamer-1.0 gstreamer1.0-plugins-good gstreamer1.0-plugins-bad python3-numpy python3-mutagen
```
Starten:
```bash
python3 main.py
```
Im Anwendungsmenü (mit Icon in Menü, Dock und Taskleiste) einmal eintragen:
```bash
sh packaging/linux/install.sh
```
Das legt nur Starter und Icon für den eigenen Benutzer an, das Programm läuft
weiter aus diesem Ordner. `sh packaging/linux/install.sh --remove` nimmt den
Eintrag wieder heraus.

### macOS
Vorabversionen für Macs mit Intel-Prozessor (ab macOS 10.15 Catalina) als `.dmg` unter
[Releases](https://github.com/dj-aarogya/back2back/releases) bzw. als Artefakt des Workflows
„macOS-Build“; auf Apple Silicon läuft sie über Rosetta 2. DMG öffnen und Back2Back in
„Programme“ ziehen. Die App ist nicht signiert: beim ersten Start Rechtsklick → „Öffnen“.
Tastenkürzel nutzen dort ⌘ statt Strg.

Selbst bauen (Intel oder Apple Silicon, ab macOS 10.15): im Terminal im Ordner des Quellcodes
```bash
bash packaging/macos/build-local.sh
```
Das lädt beim ersten Mal Miniforge und die Pakete von conda-forge nach `~/back2back-build`
(1–2 GB), baut `Back2Back.app`, startet den Selbsttest und legt eine DMG in `dist/` ab.

## Daten
Mediathek und Einstellungen liegen in `library.json`:
- Linux und macOS: `~/.local/share/back2back/` (im Finder versteckt: ⌘⇧. zeigt ihn)
- Windows: `%LOCALAPPDATA%\back2back\`

Ein persönlicher Discogs-Schlüssel steht dort bei den Einstellungen im Klartext.
Im selben Ordner liegen auch die Tidal- und Navidrome-Anmeldung (bei Navidrome
nur ein Token, nicht das Passwort), die Liste der schon
übernommenen Käufe und unter `cover/` die eigenen Cover. Für ein Backup reicht es, diesen Ordner zu kopieren.

## Navidrome einrichten
In den Einstellungen unter „Abgleich → Navidrome“ (auch über „Einstellungen …“ im
Abgleichsfenster), Server-Adresse (z. B. `http://192.168.1.20:4533`), Benutzer
und Passwort eintragen und „Verbindung prüfen“. Die Tracks werden über Artist, Titel, Dauer und Album zugeordnet.
Genauer geht es über den Dateipfad:

1. Einmal abgleichen oder die Verbindung prüfen, damit Navidrome den Spieler „back2back [Back2Back]“ kennt.
2. In Navidrome unter „Players“ bei diesem Spieler „Report Real Path“
   einschalten (der Benutzer muss Admin sein oder der Server
   `EnableReportRealPaths` erlauben).
3. Das genügt: Back2Back vergleicht das Ende der Pfade (Ordner und Dateiname),
   wo die Musik auf dem Server liegt, muss man nicht angeben.

Auf dieser Seite und im Abgleich-Fenster legst du für jede Richtung fest, ob Playlists sowie Favoriten und
Bewertungen übertragen werden; der automatische Abgleich hält sich daran. Bei Favoriten und Bewertungen
gilt: eine Änderung auf nur einer Seite geht hinüber; haben beide geändert, gilt
die Hauptquelle (Einstellungen → Quellen). Der letzte Stand liegt in `navidrome-abgleich.json` im Datenordner.

## Tidal einrichten
Für den Tidal-Abgleich brauchst du eine eigene App auf
[developer.tidal.com](https://developer.tidal.com):
1. Lege dort eine App an.
2. Trage als Redirect-URI `http://localhost:8765/callback` ein.
3. Gib die Scopes `collection.read`, `playlists.read`, `playlists.write` und
   `user.read` frei.
4. Trage die Client-ID in Back2Back unter Einstellungen → Tidal ein.

Einkäufe aus dem Tidal-Store liest die Tidal-API nicht aus. Die Downloads
übernimmst du deshalb über den Import-Ordner (Unterordner `Tidal`).

## Entwicklung
- Einstieg: `main.py`. Die Module sind nach Bereichen getrennt, z. B.
  `trackbrowser.py`, `sourcelist.py`, `mixxxsync.py`, `tidal.py`,
  `pioneerexport.py`.
- Windows-Build: `.github/workflows/windows-build.yml` (MSYS2 + PyInstaller,
  Spec in `packaging/windows/`).
- Linux-Build: `.github/workflows/linux-build.yml` (.deb und Flatpak, `packaging/linux/`).
- macOS-Build: `.github/workflows/macos-build.yml` (conda-forge + PyInstaller,
  `packaging/macos/`).
- Ein Tag `v…` (z. B. `v0.2.0-beta.1`) baut alle drei und legt ein gemeinsames
  Vorab-Release mit dem Text aus `packaging/RELEASE.md` an.
- Selbsttest: `main.py --smoke-test <ordner>`.
- Fehlersuche: `B2B_TRACE=1 python3 main.py` schreibt auf die Fehlerausgabe, wann und wodurch die Wiedergabe startet oder anhält, samt Tasten und Fokuswechseln.
- Tests: `xvfb-run -a python3 -m unittest` im Projektordner (mit Bildschirm ohne `xvfb-run -a`). Ein Teil prüft die Regeln, `tests/test_app.py` bedient das laufende Programm mit einer Test-Mediathek. Auf GitHub laufen sie bei jedem Push.

## Lizenz
Back2Back ist freie Software unter der **GNU General Public License, Version 3 oder
später** (GPL-3.0-or-later). Den vollständigen Text enthält [`LICENSE`](LICENSE).

Copyright © dj-aarogya und Mitwirkende.

Das Windows-ZIP enthält zusätzlich Bibliotheken anderer Projekte (u. a. GTK,
GStreamer, Python, NumPy, Mutagen) unter ihren eigenen Lizenzen. Deren Texte
liegen im ZIP im Ordner `Lizenzen`.

## Marken
AlphaTheta, Pioneer DJ, Rekordbox, Traktor, TIDAL, Beatport, Bandcamp, Discogs, Mixxx und iTunes
sind Marken ihrer jeweiligen Inhaber. Back2Back ist ein unabhängiges Projekt und steht in
keiner Verbindung zu diesen Unternehmen oder Projekten. Die Namen beschreiben hier
nur die Kompatibilität.

This application uses Discogs’ API but is not affiliated with, sponsored or endorsed by Discogs.
‘Discogs’ is a trademark of Zink Media, LLC.
