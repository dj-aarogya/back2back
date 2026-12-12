"""Einzelne Künstler aus Artist-Angaben und Titeln ableiten (reine Textlogik, ohne GTK).

Zwei Stufen, damit möglichst keine falschen Künstler in die Datenbank kommen:

* sicher (Standard beim Import): "feat.", "ft.", "featuring", "vs", "pres." im Artist, dazu
  "(feat. X)" und "(X Remix)" im Titel.
* erweitert (Menü „Künstler aus Artist ableiten“): zusätzlich "&", "and", "x", "+", " / " und
  Komma. Namen aus der Ausnahmeliste (Simon & Garfunkel usw.) bleiben dabei ganz.

Beim Import werden die mehrdeutigen Trenner nur aufgespalten, wenn jeder Teil in der Mediathek
schon als Künstler vorkommt ("bekannt").
"""
import re

# Bandnamen mit mehrdeutigem Trenner, die nie zerlegt werden (ohne Beachtung der Schreibweise)
DEFAULT_EXCEPTIONS = (
    "Simon & Garfunkel", "Hall & Oates", "Earth, Wind & Fire", "Above & Beyond",
    "Brooks & Dunn", "Years & Years", "Mumford & Sons", "Crosby, Stills & Nash",
    "Crosby, Stills, Nash & Young", "Matt & Kim", "Sly & the Family Stone",
    "Bob Marley & The Wailers", "Ike & Tina Turner", "Belle & Sebastian",
    "Florence + the Machine", "Echo & the Bunnymen", "Katrina & the Waves",
    "Martha & the Vandellas", "Gladys Knight & the Pips", "Mashrou' Leila",
    "Hootie & the Blowfish", "Prince & the Revolution", "Tom Tom Club",
)

# Sammel-Interpreten, die nie als einzelner Künstler gelten
VARIOUS = {"various artists", "various", "va", "v.a.", "v/a", "diverse", "verschiedene",
           "verschiedene interpreten", "verschiedene künstler", "sampler", "unknown artist"}

# Wörter in Remix-Klammern, die keinen Namen bilden ("Extended Remix", "Club Remix" ...)
STOPWORDS = {
    "original", "extended", "club", "radio", "edit", "dub", "vip", "instrumental", "album",
    "single", "short", "long", "main", "acoustic", "live", "remastered", "remaster", "version",
    "vocal", "a", "cappella", "acapella", "mix", "new", "official", "the", "club", "full",
    "ultimate", "special", "deluxe", "bonus", "alternate", "alternative", "late", "night",
    "re", "bootleg", "rework", "remix", "reprise", "uk", "us", "12", "7", "10", "inch",
    "mono", "stereo", "unreleased", "final", "first", "second", "third", "part",
}

_FEAT = r"(?:feat|ft|featuring)\b\.?"
# sichere Trenner im Artist (immer von Leerzeichen umgeben)
_SAFE_SPLIT = re.compile(
    r"\s*[\(\[]\s*" + _FEAT + r"\s+|\s+" + _FEAT + r"\s+|\s+(?:vs|pres)\b\.?\s+|\s+presents\s+",
    re.IGNORECASE)
# mehrdeutige Trenner
_AMBIGUOUS_SPLIT = re.compile(r"\s+&\s+|\s+and\s+|\s+x\s+|\s+\+\s+|\s+/\s+|\s*,\s+|\s*;\s*",
                              re.IGNORECASE)

_TITLE_FEAT = re.compile(r"[\(\[]\s*" + _FEAT + r"\s+([^\)\]]+?)\s*[\)\]]"
                         r"|\s" + _FEAT + r"\s+([^\(\)\[\]]+?)\s*$", re.IGNORECASE)
_TITLE_REMIX = re.compile(r"[\(\[]\s*([^\(\)\[\]]+?)\s+(?:remix|rework|bootleg)\s*[\)\]]",
                          re.IGNORECASE)


def _clean(name):
    return name.strip().strip("()[]").strip(" ,;")


def _dedupe(names):
    result, seen = [], set()
    for name in names:
        name = _clean(name)
        if name and name.casefold() not in seen and name.casefold() not in VARIOUS:
            seen.add(name.casefold())
            result.append(name)
    return result


def _protect(text, exceptions):
    """Ersetzt Namen der Ausnahmeliste durch Platzhalter; gibt (Text, Rückübersetzung) zurück."""
    table = {}
    for i, name in enumerate(sorted(exceptions, key=len, reverse=True)):
        pattern = re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.IGNORECASE)

        def hide(match, i=i):
            token = f"\x00{i}\x00"
            table[token] = match.group(0)
            return token
        text = pattern.sub(hide, text)
    return text, table


def _restore(text, table):
    for token, original in table.items():
        text = text.replace(token, original)
    return text


def split_credit(text, ambiguous=False, known=(), exceptions=DEFAULT_EXCEPTIONS):
    """"A feat. B & C" -> ["A", "B & C"] (sicher) bzw. ["A", "B", "C"] (ambiguous=True).

    ambiguous: False (nur sichere Trenner), True (auch &, and, x, +, " / ", Komma) oder
    "bekannt": mehrdeutige Trenner nur, wenn jeder Teil in `known` (Namen ohne Beachtung der
    Schreibweise) vorkommt."""
    text = (text or "").strip()
    if not text:
        return []
    hidden, table = _protect(text, exceptions)
    known_names = {k.casefold() for k in known}
    result = []
    for piece in _SAFE_SPLIT.split(hidden):
        parts = [piece]
        if ambiguous:
            candidates = [_restore(p, table) for p in _AMBIGUOUS_SPLIT.split(piece)]
            if len(candidates) > 1:
                if ambiguous is True or all(_clean(c).casefold() in known_names
                                            for c in candidates):
                    parts = candidates
        result.extend(_restore(p, table) for p in parts)
    return _dedupe(result)


def _remix_name(raw):
    """Aus "Tarkno Dub" den Namen "Tarkno" machen; nur Füllwörter oder Jahre -> ""."""
    words = raw.split()
    while words and (words[-1].casefold().strip(".'\"") in STOPWORDS
                     or words[-1].strip("'\"").isdigit()):
        words.pop()
    return " ".join(words)


def artists_from_title(title, ambiguous=False, known=(), exceptions=DEFAULT_EXCEPTIONS):
    """Künstler aus "(feat. X)" und "(X Remix)" im Titel."""
    names = []
    for match in _TITLE_FEAT.finditer(title or ""):
        names.extend(split_credit(match.group(1) or match.group(2), ambiguous, known, exceptions))
    for match in _TITLE_REMIX.finditer(title or ""):
        name = _remix_name(match.group(1))
        if name:
            names.extend(split_credit(name, ambiguous, known, exceptions))
    return names


def derive_artists(artist, title="", album_artist="", compilation=False, ambiguous=False,
                   known=(), exceptions=DEFAULT_EXCEPTIONS):
    """Liste der einzelnen Künstler: Artist, Album-Interpret (außer bei Compilations und
    Sammel-Interpreten), dann die aus dem Titel. Ohne Artist leer."""
    names = split_credit(artist, ambiguous, known, exceptions)
    if names and album_artist and not compilation:
        names += split_credit(album_artist, ambiguous, known, exceptions)
    if names:
        names += artists_from_title(title, ambiguous, known, exceptions)
    return _dedupe(names)


def exceptions_from(settings):
    """Standard-Ausnahmen plus die eigenen aus den Einstellungen ("artist_exceptions": Liste)."""
    extra = settings.get("artist_exceptions", [])
    return tuple(DEFAULT_EXCEPTIONS) + tuple(str(x) for x in extra if str(x).strip())


def known_artists(tracks):
    """Alle bisher als einzelne Künstler vorkommenden Namen der Tracks (für den Modus "bekannt").
    Gezählt werden die Einträge der Künstlerliste und ungeteilte Artist-Angaben."""
    names = set()
    for track in tracks:
        listed = track.artist_list()
        names.update(listed)
        if not listed and track.artist and not _AMBIGUOUS_SPLIT.search(track.artist):
            names.add(track.artist)
    return names