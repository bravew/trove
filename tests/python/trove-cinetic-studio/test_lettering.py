"""A space keeps its place in a line, so every letter after it is drawn as itself.

The words are set in the small sans font that Pillow carries, so no font file is needed.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import ImageFont

SCRIPTS = Path(__file__).resolve().parents[3] / "skills/media/trove-cinetic-studio/scripts"
sys.path.insert(0, str(SCRIPTS))
try:
    import skia
except ModuleNotFoundError:
    raise
except ImportError as reason:
    # The package is here, but on Linux it also needs the system's libEGL and libGL.
    raise unittest.SkipTest(f"skia-python does not load: {reason}") from reason
import lettering

# This font has 1000 units to the em, so 1000 px keeps every measurement in font units.
EM = 1000


class MacFont(skia.Font):
    """skia.Font as it behaves on a Mac, where a space has no path instead of an empty one."""

    def getPath(self, glyph):
        path = super().getPath(glyph)
        return None if path is None or path.isEmpty() else path

    def getPaths(self, glyphs):
        return [path for path in map(self.getPath, glyphs) if path is not None]


class Spaces(unittest.TestCase):
    Font = skia.Font

    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="lettering ")
        self.addCleanup(temporary.cleanup)
        self.pillow = ImageFont.load_default(EM)
        # A new file for every test, because lettering remembers the fonts it has opened.
        self.file = Path(temporary.name) / "sans.ttf"
        self.file.write_bytes(self.pillow.font_bytes)
        font = mock.patch.object(skia, "Font", self.Font)
        font.start()
        self.addCleanup(font.stop)

    def place(self, text, x=0):
        return lettering.shape(self.file, text).place(EM, x, 0)

    def test_every_letter_is_drawn_as_itself(self):
        line = self.place("to the Moon")
        self.assertEqual([piece.text for piece in line.clusters], list("totheMoon"))
        for piece in line.clusters:
            with self.subTest(letter=piece.text, index=piece.start):
                self.assertEqual(piece.path, self.place(piece.text, piece.left).path)

    def test_the_width_counts_every_space(self):
        text = " to the Moon "
        # Pillow measures this font without kerning.
        line = lettering.shape(self.file, text, features={"kern": False})
        self.assertAlmostEqual(line.width(EM), self.pillow.getlength(text), places=2)


class SpacesOnAMac(Spaces):
    """The same checks on any computer, so they catch the Mac's behavior on Linux too."""

    Font = MacFont


if __name__ == "__main__":
    unittest.main()
