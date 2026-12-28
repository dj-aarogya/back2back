"""Eingabehilfen im Track-Editor: Datum lesen, Vorschläge aus vorhandenen Einträgen."""
import datetime
import unittest

import suggest
from autolists import read_date
from models import Copy, Track

TODAY = datetime.date(2026, 3, 14)


class Dates(unittest.TestCase):
    def read(self, text):
        return read_date(text, TODAY)

    def test_readable(self):
        for text, date in {
                "2022": "2022", "2022-11": "2022-11", "2022-11-5": "2022-11-05", "20221105": "2022-11-05",
                "5.11.2022": "2022-11-05", "05.11.22": "2022-11-05", "5. 11. 2022": "2022-11-05",
                "5/11/2022": "2022-11-05", "5-11-2022": "2022-11-05", "2022/11/05": "2022-11-05",
                "2022.11.05": "2022-11-05", "11/2022": "2022-11", "11.2022": "2022-11", " Nov 2022 ": "2022-11",
                "Nov. 22": "2022-11", "5. November 2022": "2022-11-05", "5.Nov.2022": "2022-11-05",
                "MÄRZ 1998": "1998-03", "2022 Nov 5": "2022-11-05", "3.4.98": "1998-04-03", "98": "1998", "22": "2022",
                "27": "2027", "28": "1928", "'98": "1998", "2003-00-00": "2003", "2003-05-00": "2003-05",
                "heute": "2026-03-14", "Gestern": "2026-03-13", "vorgestern": "2026-03-12",
                "14.3.": "2026-03-14", "15.3.": "2025-03-15", "29.2.2024": "2024-02-29"}.items():
            self.assertEqual(self.read(text), date, text)

    def test_unreadable(self):
        for text in ("", "abc", "31.2.2022", "13/2022", "5.13.2022", "22-11-05", "5", "2022-11-05-01", "0.5.2022",
                     "11/22", "5 Nov", "Nov", "1.2.3.2022", "20221399", "Nov Dez 2022", "202"):
            self.assertIsNone(self.read(text), text)


class Suggestions(unittest.TestCase):
    def setUp(self):
        self.tracks = [
            Track(1, artist="Björk", album="Post", genre="Techno; Dub", copies=[Copy(label="Klockworks")]),
            Track(2, artist="Marcel Dettmann", artists="Marcel Dettmann; Ben Klock", genre="Dub Techno",
                  copies=[Copy(label="Ostgut Ton"), Copy(label="Ostgut Ton", merchant="Hard Wax")]),
            Track(3, artist="Ben Klock", album_artist="Björk", genre="Dub", copies=[Copy(label="Ostgut Ton")])]
        suggest.use(lambda: self.tracks)
        self.addCleanup(suggest.use, lambda: ())

    def find(self, name, typed):
        return [text for text, _count in suggest.Index(suggest.values(name)).find(typed)]

    def test_values(self):
        self.assertEqual(suggest.values("label"), {"Klockworks": 1, "Ostgut Ton": 2})
        self.assertEqual(suggest.values("genre"), {"Techno": 1, "Dub": 2, "Dub Techno": 1})
        self.assertEqual(suggest.values("album"), {"Post": 1})

    def test_find(self):
        self.assertEqual(self.find("artist", "bjo"), ["Björk"])
        self.assertEqual(self.find("artist", "klock"), ["Ben Klock"])                  # auch am Wortanfang
        self.assertEqual(self.find("genre", "dub"), ["Dub", "Dub Techno"])
        self.assertEqual(self.find("genre", "Techno"), ["Techno", "Dub Techno"])
        self.assertEqual(self.find("artist", "Marcel Detman"), ["Marcel Dettmann"])    # Tippfehler
        self.assertEqual(self.find("label", "ostgutton"), ["Ostgut Ton"])
        self.assertEqual(self.find("artist", "Björk"), [])                             # steht schon richtig da
        self.assertEqual(self.find("artist", "björk"), ["Björk"])                      # andere Schreibweise
        self.assertEqual(self.find("artist", "  "), [])


if __name__ == "__main__":
    unittest.main()
