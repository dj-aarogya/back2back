"""Analyse zurücknehmen: Raster, Tempo und Tonart (ohne Fenster)."""
import unittest

import analysisundo
import beatgrid
from deck import Deck
from models import Cue, Track


class Player:
    rate, loop = 1.0, None

    def __init__(self, track):
        self.track = track

    def position(self):
        return 0.0


def analyzed(bpm):
    return beatgrid.make_constant(bpm, 0.1)


class Undo(unittest.TestCase):
    def setUp(self):
        analysisundo._records.clear()
        self.track = Track(1, title="T", bpm=123.0, musical_key="Am", cues=[Cue(start=1.0)])
        self.deck = Deck(Player(self.track))

    def test_deck_step(self):
        self.deck.set_analysis(analyzed(61.5), "C")
        self.assertEqual((self.track.bpm, self.track.musical_key), (61.5, "C"))
        self.deck.undo()
        self.assertEqual((self.track.grid, self.track.bpm, self.track.musical_key), (None, 123.0, "Am"))
        self.deck.redo()
        self.assertEqual((self.track.grid["bpm"], self.track.bpm, self.track.musical_key), (61.5, 61.5, "C"))

    def test_other_steps_leave_the_key(self):
        self.deck.set_analysis(analyzed(120))
        self.deck.nudge(0.01)
        self.track.musical_key = "Dm"                    # im Editor geändert
        self.deck.undo()
        self.assertEqual(self.track.musical_key, "Dm")

    def test_later(self):
        self.track.grid, self.track.bpm = analyzed(120), 120.0
        self.deck.set_analysis(analyzed(60), "C")
        self.deck.set_analysis(analyzed(180))            # gleich noch einmal: zählt als eine
        self.track.cues.append(Cue(start=2.0))
        self.assertTrue(analysisundo.undo(self.track))
        self.assertEqual((self.track.grid["bpm"], self.track.bpm, self.track.musical_key), (120.0, 120.0, "Am"))
        self.assertEqual(len(self.track.cues), 2)
        self.assertFalse(analysisundo.undo(self.track))

    def test_corrected_between_analyses(self):
        self.deck.set_analysis(analyzed(60))
        self.deck.set_bpm(120)                           # von Hand berichtigt
        self.deck.set_analysis(analyzed(90))
        analysisundo.undo(self.track)
        self.assertEqual(self.track.grid["bpm"], 120.0)

    def test_key_set_by_hand_stays(self):
        self.deck.set_analysis(key="C")
        self.track.musical_key = "Dm"
        self.assertFalse(analysisundo.can_undo(self.track))
        self.deck.set_analysis(analyzed(120))
        self.assertTrue(analysisundo.undo(self.track))
        self.assertEqual(self.track.musical_key, "Dm")


if __name__ == "__main__":
    unittest.main()
