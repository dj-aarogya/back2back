"""Zeichnen ohne Grafiktreiber auf alter Intel-Grafik."""
import os
import tempfile
import unittest

import renderer


class Renderer(unittest.TestCase):
    def choose(self, *cards, platform="linux", **environ):
        with tempfile.TemporaryDirectory() as root:
            for number, (vendor, device) in enumerate(cards):
                folder = os.path.join(root, f"card{number}", "device")
                os.makedirs(folder)
                for name, value in (("vendor", vendor), ("device", device)):
                    with open(os.path.join(folder, name), "w", encoding="ascii") as file:
                        file.write(f"0x{value:04x}\n")
            os.makedirs(os.path.join(root, "card0-HDMI-A-1", "device"))
            renderer.choose(environ, root, platform)
        return environ.get("GSK_RENDERER")

    def test_old_intel(self):
        for device in (0x0166, 0x0162, 0x0116, 0x0a16, 0x0412):         # HD 4000, 3000, 4400, 4600
            self.assertEqual(self.choose((0x8086, device)), "cairo", hex(device))
        self.assertEqual(self.choose((0x10de, 0x1c03), (0x8086, 0x0166)), "cairo")

    def test_others_keep_their_driver(self):
        for card in ((0x8086, 0x5916), (0x8086, 0x1616), (0x8086, 0x9a49), (0x1002, 0x0166), (0x10de, 0x1c03)):
            self.assertIsNone(self.choose(card), card)
        self.assertIsNone(self.choose())
        self.assertIsNone(self.choose((0x8086, 0x0166), platform="win32"))

    def test_own_choice_wins(self):
        self.assertEqual(self.choose((0x8086, 0x0166), GSK_RENDERER="ngl"), "ngl")


if __name__ == "__main__":
    unittest.main()
