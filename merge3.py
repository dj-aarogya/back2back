"""Abgleich in beide Richtungen: Vergleich mit dem Stand des letzten Abgleichs (3-Wege-Vergleich).

Für jedes Feld gibt es drei Werte: unseren (Back2Back), den der Gegenseite (Mixxx, ein anderes
Gerät …) und den gemeinsamen Stand nach dem letzten Abgleich (base). Daraus folgt, wer etwas
geändert hat:
    unserer == base, Gegenseite anders   -> Gegenseite hat geändert: übernehmen ("pull")
    Gegenseite == base, unserer anders   -> wir haben geändert: hinüberschreiben ("push")
    beide anders als base (und verschieden) -> Konflikt; es gewinnt die Seite `prefer`
Ohne base (erster Abgleich) füllt jede Seite die Lücken der anderen; sind beide gefüllt und
verschieden, gilt es als Konflikt.

Ohne GTK, damit es sich leicht testen lässt.
"""

MISSING = object()          # Feld war beim letzten Abgleich nicht bekannt
PULL, PUSH = "pull", "push"


def is_empty(value):
    return value is None or value == "" or value == 0 or value == [] or value == ()


def decide(base, ours, theirs, eq=None, prefer="ours"):
    """(Aktion, Konflikt?) für ein Feld. Aktion: None (nichts zu tun), PULL oder PUSH.

    eq(a, b): Gleichheit (z. B. mit Toleranz); Standard ==. prefer: "ours" oder "theirs"."""
    eq = eq or (lambda a, b: a == b)
    if eq(ours, theirs):
        return None, False
    winner = PUSH if prefer == "ours" else PULL
    if base is MISSING:
        if is_empty(ours):
            return PULL, False
        if is_empty(theirs):
            return PUSH, False
        return winner, True
    ours_changed = not eq(ours, base)
    theirs_changed = not eq(theirs, base)
    if theirs_changed and not ours_changed:
        return PULL, False
    if ours_changed and not theirs_changed:
        return PUSH, False
    return winner, True
