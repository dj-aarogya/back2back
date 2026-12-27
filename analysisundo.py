"""Analyse rückgängig machen: der Stand von Raster, Tempo und Tonart vor der letzten Analyse je Track.

Gilt bis zum Beenden des Programms, auch wenn das Deck inzwischen einen anderen Track geladen hat (das
Rückgängig im Deck gilt nur, solange der Track geladen ist). Cues und Loops ändert die Analyse nicht.
"""
import copy
from collections import namedtuple

State = namedtuple("State", "grid bpm key")

_records = {}                       # Track-id -> (Stand davor, Stand danach)


def state(track):
    return State(copy.deepcopy(track.grid), track.bpm, track.musical_key or "")


def remember(track, before):
    """Nach einer Analyse aufrufen; before: state(track) von vorher. Analysen direkt nacheinander zählen
    als eine: Rückgängig führt zum Stand vor der ersten."""
    after = state(track)
    if after == before:
        return
    known = _records.get(track.id)
    _records[track.id] = (known[0] if known is not None and known[1] == before else before, after)


def _key_is_ours(track, before, after):
    """Stammt die Tonart noch von der Analyse (nicht seither von Hand geändert)?"""
    return after.key != before.key and (track.musical_key or "") == after.key


def can_undo(track):
    record = _records.get(track.id)
    if record is None:
        return False
    before, after = record
    return track.grid != before.grid and after.grid != before.grid or _key_is_ours(track, before, after)


def undo(track):
    """Stand vor der Analyse wiederherstellen; False, wenn es nichts zurückzunehmen gibt."""
    if not can_undo(track):
        return False
    before, after = _records.pop(track.id)
    if after.grid != before.grid:
        track.grid, track.bpm = before.grid, before.bpm
    if _key_is_ours(track, before, after):
        track.musical_key = before.key
    track.update_summary()
    return True
