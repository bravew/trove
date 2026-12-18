"""Overlay and mix defaults that keep the ball, labels and narration clear."""
import unittest
from types import SimpleNamespace

from PIL import Image

from playbreak.config import DATA, read_yaml
from playbreak.enhance import Window
from playbreak.mix import audio_settings
from playbreak.render import Draw, Renderer, _legible

BALL = (400, 300)


def overlay(op, kind="ball"):
    """Draw one tracked overlay and return the alpha left on the ball itself."""
    renderer = Renderer.__new__(Renderer)
    renderer.proj = SimpleNamespace(color=lambda _: (255, 196, 32))
    renderer.style = {}
    renderer.src = SimpleNamespace(fps=60)
    renderer.tracks = {"t": SimpleNamespace(kind=kind, at=lambda _: BALL, paths=lambda *_: [])}
    image = Image.new("RGBA", (800, 600))
    draw = Draw(image, 1)
    seg = SimpleNamespace(type="breakdown", dur=5, id="s")
    renderer._overlay(image, draw, draw, seg, 2, 0, 5, {"target": "t", **op}, Window.of(960, 540, 1), 100)
    return image.getpixel(BALL)[3]


class OverlayTests(unittest.TestCase):
    def test_ring_on_a_ball_is_open_unless_asked(self):
        ring = {"type": "ring", "radius": 40, "radii": [40, 40]}
        self.assertEqual(overlay(ring), 0)
        self.assertGreater(overlay({**ring, "fill": True}), 0)

    def test_ring_on_a_player_keeps_its_fill_unless_disabled(self):
        ring = {"type": "ring", "radius": 40}
        self.assertGreater(overlay(ring, "player"), 0)
        self.assertEqual(overlay({**ring, "fill": False}, "player"), 0)

    def test_trail_leaves_the_ball_uncovered(self):
        self.assertEqual(overlay({"type": "trail"}), 0)
        self.assertGreater(overlay({"type": "trail", "head": True}), 0)
        self.assertGreater(overlay({"type": "ball"}), 0)

    def test_dark_team_colour_falls_back_on_a_dark_board(self):
        board, text = (8, 20, 48), (255, 255, 255)
        self.assertEqual(_legible((10, 10, 10), board, text), text)
        self.assertEqual(_legible((214, 38, 56), board, text), (214, 38, 56))


class AudioDefaultTests(unittest.TestCase):
    def test_only_live_play_carries_venue_sound(self):
        theme = read_yaml(DATA / "themes" / "broadcast-pro.yaml")
        for source in ({}, theme):
            levels = audio_settings(SimpleNamespace(theme=source, spec={}))
            self.assertEqual((levels["replay_bed"], levels["room_tone"]), (0, 0))
            self.assertGreater(levels["live_bed"], 0)


if __name__ == "__main__":
    unittest.main()
