import copy
from dataclasses import replace
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

from playbreak import coaching, delivery, evidence, fixture, media, mix, views
from playbreak.config import ConfigError, Project
from playbreak.schedule import schedule
from playbreak.show import STINGER_SECONDS

LOGO = (255, 0, 255)


def card(sid: str, presentation: str, start: int, chapter: str = "") -> dict:
    spec = dict(id=sid, type="breakdown", presentation=presentation, pane=dict(view="detail"),
                src_start=dict(frame=start), speed=0.5, duration=2.5)
    if chapter:
        spec["chapter"] = chapter
    return spec


def magenta(image: np.ndarray, box: tuple[int, int, int, int] | None = None) -> int:
    x0, y0, x1, y1 = box or (0, 0, image.shape[1], image.shape[0])
    roi = image[y0:y1, x0:x1].astype(int)
    return int(((roi[..., 0] > 200) & (roi[..., 1] < 60) & (roi[..., 2] > 200)).sum())


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class ProgrammeCards(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        root = Path(tmp.name)
        tracks = {k: [] for k in ("ball", "players", "subjects", "flight")}
        source = root / "source.mp4"
        fixture._source(source, "volleyball", True, tracks)
        fixture._evidence(root, source, tracks)
        logo = np.zeros((64, 64, 4), np.uint8)
        logo[8:56, 8:56] = (*LOGO, 255)  # Opaque magenta square on a transparent field.
        Image.fromarray(logo, "RGBA").save(root / "logo.png")
        segments = fixture._storyboard()
        segments = [card("intro", "title", 0, "Rally breakdown"), card("squad", "roster", 30),
                    *segments, card("outro", "close", 60, "Keep working")]
        cls.root = root
        cls.spec = dict(
            source=source.name, sport="volleyball",
            output=dict(profile="portrait-coach", layout="horizontal", presentation="broadcast", size="1920x1080"),
            portrait=dict(version=1, evidence="evidence.json", focus="a", names={"a": ["Sam"], "b": ["Jo"]}),
            teams=dict(home=dict(name="Harbour Hawks", color="#1F6FD1", logo="logo.png",
                                 roster=[dict(number="4", subject="a"), dict(number="7", position="L")]),
                       away=dict(name="Valley Storm", color="#C0392B")),
            event=dict(name="Spring Cup", venue="North Gym"),
            segments=segments)

    def project(self, edit=None) -> Project:
        spec = copy.deepcopy(self.spec)
        if edit:
            edit(spec)
        (self.root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True))
        return Project(self.root)

    def composer(self, edit=None) -> views.Composer:
        proj = self.project(edit)
        source = media.probe(str(proj.source))
        bundle = evidence.load(proj)
        plan = coaching.plan(proj, source.fps, need_voice=False)
        settings = replace(proj.portrait, frames=plan.timing["frames"])
        frames = schedule(settings, plan.segments, source, tuple(bundle.events.values()))
        return views.Composer(proj, bundle, frames, (source.width, source.height), plan.captions)

    def draw(self, c: views.Composer, frame) -> np.ndarray:
        return np.array(c.draw(frame, np.full((360, 640, 3), 90, np.uint8), (1920, 1080)))

    def test_cards_show_the_logo_and_stingers_cover_each_cut(self) -> None:
        c = self.composer()
        spans = c.show.spans
        by_id = {f.segment.id: f.segment.index for f in c.plan}
        fps = float(c.plan[0].fps)
        title = c.plan[spans[by_id["intro"]][1] - c.show.stinger_frames - 2]
        self.assertEqual(c.layout_at(title).presentation, "title")
        self.assertGreater(magenta(self.draw(c, title), (660, 140, 1260, 700)), 5000, "settled title logo")
        # Mid-chapter: no stinger. At the cut: the logo rides the band over the picture's centre.
        squad = spans[by_id["squad"]]
        middle = c.plan[(squad[0] + squad[1]) // 2]
        self.assertIsNone(c.show.stinger_phase(middle))
        cut = c.plan[squad[0]]
        self.assertLess(abs(c.show.stinger_phase(cut)), 1 / c.show.stinger_frames)
        self.assertGreater(magenta(self.draw(c, cut), (760, 330, 1160, 740)), 20000)
        self.assertIsNone(c.show.stinger_phase(c.plan[0]), "the programme opens without a wipe")
        self.assertEqual(c.show.stinger_frames, round(STINGER_SECONDS * fps))
        # Footage chapters carry the team bug, with the logo, at the top left.
        footage = next(f for f in c.plan if c.layout_at(f).presentation == "footage"
                       and c.show.stinger_phase(f) is None)
        self.assertGreater(magenta(self.draw(c, footage), (40, 30, 110, 84)), 200)
        # The end card closes on black.
        last = self.draw(c, c.plan[-1])
        self.assertLess(float(last.mean()), 12)

    def test_roster_names_only_the_focus_player(self) -> None:
        c = self.composer()
        members = c.show.programme.team("home").roster
        self.assertEqual([(m.number, m.subject) for m in members], [("4", "a"), ("7", None)])
        self.assertEqual(c.name("a"), "Sam")
        self.assertEqual(c.name("b"), "")

        def named(spec: dict) -> None:
            spec["teams"]["home"]["roster"][1]["name"] = "Jo"
        with self.assertRaisesRegex(ConfigError, "only the focus player is named"):
            delivery.storyboard(self.project(named))

    def test_programme_fields_are_validated_before_rendering(self) -> None:
        def no_roster(spec: dict) -> None:
            del spec["teams"]["home"]["roster"]

        def missing_logo(spec: dict) -> None:
            spec["teams"]["home"]["logo"] = "missing.png"

        def close_first(spec: dict) -> None:
            spec["segments"].insert(1, card("early", "close", 0))

        def stray(spec: dict) -> None:
            spec["event"]["city"] = "Somewhere"

        def split_mode(spec: dict) -> None:
            spec["output"].pop("presentation")
            spec["output"]["layout"] = "portrait"
            spec["output"]["size"] = "1080x1920"
            spec["portrait"]["frames"] = 1800
        for edit, message in ((no_roster, "needs teams.home.roster"), (missing_logo, "existing"),
                              (close_first, "close card may only end"), (stray, "event.city"),
                              (split_mode, "needs broadcast mode")):
            with self.subTest(edit.__name__), self.assertRaisesRegex(ConfigError, message):
                delivery.storyboard(self.project(edit))
        delivery.storyboard(self.project())

    def test_broadcast_chapters_get_a_whoosh_and_shorts_stay_silent(self) -> None:
        self.assertEqual(mix.audio_settings(self.project())["whoosh"], mix.BROADCAST_WHOOSH)

        def short(spec: dict) -> None:
            spec["output"] = dict(profile="portrait-coach", size="1080x1920")
            spec["portrait"]["frames"] = 1800
        self.assertEqual(mix.audio_settings(self.project(short))["whoosh"], 0)


if __name__ == "__main__":
    unittest.main()
