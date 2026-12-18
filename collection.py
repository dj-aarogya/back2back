"""Sammelliste: Exemplare zusammentragen (wie ein Warenkorb), dann gemeinsam abgeben oder
bearbeiten.

Exemplare haben keine eigene Kennung. Ein Eintrag merkt sich deshalb Track (uid, gleich auf
allen Geräten), Format und Anzahl, dazu optional einen Verkaufswert je Exemplar. Erst beim
Auslösen werden die ersten passenden Exemplare im Besitz genommen (resolve).

Gespeichert in der Einstellung SETTING als Liste von dicts {"uid", "format", "count", "value"}.
Mit SHARED_SETTING teilt der Netzwerk-Abgleich die Liste mit den anderen Geräten (netsync).
"""
from models import split_amount

SETTING = "collection_list"
SHARED_SETTING = "collection_shared"      # Experteneinstellung: im Netzwerk teilen


def entries(settings):
    """Die gültigen Einträge der Sammelliste (Kopie)."""
    out = []
    for raw in settings.get(SETTING) or []:
        if not isinstance(raw, dict) or not raw.get("uid") or not raw.get("format"):
            continue
        try:
            count = max(int(raw.get("count") or 1), 1)
        except (TypeError, ValueError):
            count = 1
        value = raw.get("value")
        value = float(value) if isinstance(value, (int, float)) and value >= 0 else None
        out.append({"uid": raw["uid"], "format": raw["format"], "count": count, "value": value})
    return out


def owned(track, fmt):
    """Die Exemplare im Besitz eines Formats (in ihrer Reihenfolge)."""
    return track.copies_matching(fmt, "owned")


def find(items, uid, fmt):
    return next((e for e in items if e["uid"] == uid and e["format"] == fmt), None)


def add(items, track, fmt):
    """Ein Exemplar mehr (höchstens so viele, wie im Besitz sind). True, wenn sich etwas änderte."""
    available = len(owned(track, fmt))
    entry = find(items, track.uid, fmt)
    if entry is None:
        if not available:
            return False
        items.append({"uid": track.uid, "format": fmt, "count": 1, "value": None})
        return True
    if entry["count"] >= available:
        return False
    entry["count"] += 1
    return True


def prune(items, by_uid):
    """Einträge ohne Track oder ohne Exemplar im Besitz fallen weg, Anzahlen werden auf das
    Vorhandene begrenzt. Gibt die bereinigte Liste zurück."""
    out = []
    for entry in items:
        track = by_uid.get(entry["uid"])
        available = len(owned(track, entry["format"])) if track is not None else 0
        if available:
            out.append(dict(entry, count=min(entry["count"], available)))
    return out


def resolve(items, by_uid):
    """[(Eintrag, Track, [Exemplare])] mit den ersten count Exemplaren im Besitz."""
    out = []
    for entry in items:
        track = by_uid.get(entry["uid"])
        if track is None:
            continue
        copies = owned(track, entry["format"])[:entry["count"]]
        if copies:
            out.append((entry, track, copies))
    return out


def copy_count(items):
    return sum(e["count"] for e in items)


def total_value(items):
    """Summe der eingetragenen Verkaufswerte (je Exemplar mal Anzahl)."""
    return sum(e["value"] * e["count"] for e in items if e["value"] is not None)


def dispose_plan(resolved, status, date, rest=None, note=""):
    """[(Exemplar, Werte für Copy.apply)] zum Abgeben. Zeilen mit eigenem Verkaufswert behalten
    ihn (je Exemplar); rest (Betrag oder None) wird beim Verkauf auf die Exemplare ohne Wert
    aufgeteilt."""
    without = [c for entry, _t, copies in resolved if entry["value"] is None for c in copies]
    shares = dict(zip(map(id, without), split_amount(rest, len(without)))) \
        if rest is not None and status == "sold" else {}
    out = []
    for entry, _track, copies in resolved:
        for copy in copies:
            change = {"status": status, "date_gone": date}
            if status == "sold":
                amount = entry["value"] if entry["value"] is not None else shares.get(id(copy))
                if amount is not None:
                    change["sale_value"] = amount
            if note:
                change["note"] = f"{copy.note}; {note}" if copy.note else note
            out.append((copy, change))
    return out
