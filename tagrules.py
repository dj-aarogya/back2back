"""Zwei Gewohnheiten beim Taggen, die nicht jeder teilt (Einstellungen → Mediathek; beide normalerweise aus):
die erste Kommentarzeile als Katalognummer und die Gruppierung (Grouping) als Label.

Gilt überall, wo Angaben hereinkommen: beim Import, bei den Datei-Tags, iTunes, Rekordbox und Traktor. Eigene
Felder für Label und Katalognummer (Rekordbox: Label; Traktor und Datei-Tags: beide) zählen immer und gehen vor.
"""
CATALOG_SETTING = "comment_catalog"
LABEL_SETTING = "grouping_label"
_on = {CATALOG_SETTING: False, LABEL_SETTING: False}


def use(settings):
    """Die Einstellungen übernehmen (beim Start und nach jeder Änderung)."""
    for key in _on:
        _on[key] = bool(settings.get(key, False))


def state():
    """Woran die Datei-Tags erkennen, dass sie auch unveränderte Dateien neu lesen müssen. label_tags: Seit dieser
    Fassung kommen Label und Katalognummer auch aus ihren eigenen Tags."""
    return {**_on, "label_tags": True}


def catalog_number(comment):
    """Die erste nicht leere Zeile des Kommentars, wenn sie als Katalognummer gilt, sonst ""."""
    if not _on[CATALOG_SETTING]:
        return ""
    return next((line.strip() for line in (comment or "").splitlines() if line.strip()), "")


def label(grouping):
    return (grouping or "").strip() if _on[LABEL_SETTING] else ""
