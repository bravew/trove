import copy
import math
import shutil
import tempfile
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path

import cv2
import numpy as np
import yaml

from playbreak import coaching, evidence, fixture, layout, media, views
from playbreak.config import DATA, ConfigError, Project, read_yaml
from playbreak.portrait import Observation
from playbreak.schedule import schedule

LANGUAGES = ("en", "es", "fr", "ja", "zh")
# Near the 80-character limit (40 without spaces) that the planner accepts.
LONG = {"en": "Call the short ball early, hold your lane and recover to base before the next hit.",
        "es": "Avisa pronto del balón corto, mantén tu carril y vuelve a la base antes del golpe.",
        "fr": "Annonce tôt le ballon court, garde ton couloir et reviens avant la frappe suivante.",
        "ja": "短いボールは早めに声を出し、自分のレーンを守り、次の打球の前に定位置へ戻る。",
        "zh": "短球要尽早喊出来，守住自己的通道，并在下一次击球之前回到基本站位准备好。"}


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
class AnalysisViews(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.jobs = {}
        for sport, xyz in (("volleyball", True), ("basketball", True), ("volleyball", False)):
            root = Path(tmp.name) / f"{sport}-{xyz}"
            root.mkdir()
            tracks = {k: [] for k in ("ball", "players", "subjects", *(("flight",) if xyz else ()))}
            source = root / "source.mp4"
            fixture._source(source, sport, xyz, tracks)
            fixture._evidence(root, source, tracks)
            spec = dict(source=source.name, sport=sport, output=dict(profile="portrait-coach", size="1080x1920"),
                        portrait=dict(version=1, frames=1800, evidence="evidence.json", focus="a",
                                      names={"a": ["Sam"], "b": ["Jo"]}),
                        segments=fixture._storyboard())
            (root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))
            cls.jobs[sport, xyz] = root, spec

    def composer(self, sport: str = "volleyball", xyz: bool = True, edit=None) -> views.Composer:
        root, spec = self.jobs[sport, xyz]
        spec = copy.deepcopy(spec)
        if edit:
            edit(spec)
        (root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True))
        proj = Project(root)
        source = media.probe(str(proj.source))
        bundle = evidence.load(proj)
        plan = coaching.plan(proj, source.fps, need_voice=False)
        frames = schedule(proj.portrait, plan.segments, source, tuple(bundle.events.values()))
        return views.Composer(proj, bundle, frames, (source.width, source.height), plan.captions)

    def shot(self, composer: views.Composer, segment: str, source: int) -> np.ndarray:
        frame = next(f for f in composer.plan if f.segment.id == segment and f.source == source)
        return np.array(composer.draw(frame, np.zeros((360, 640, 3), np.uint8), (1080, 1920)))

    def names(self, composer: views.Composer) -> list[str]:
        return [item.name for item in composer.sheet.items]

    def test_board_positions_match_fixture(self) -> None:
        for sport, length, width in (("volleyball", 18, 9), ("basketball", 28, 15)):
            c = self.composer(sport)
            for segment, source in (("slow", 213), ("slow", 216), ("slow", 219), ("outcome", 264)):
                image = self.shot(c, segment, source)
                frame = next(f for f in c.plan if f.segment.id == segment and f.source == source)
                scale, ox, oy = c._board_at(frame, c.shots[frame.index])

                def to(x: float, y: float) -> tuple[int, int]:
                    return round(x * scale + ox), round(y * scale + oy)

                # The transform agrees with the painted court wherever its corners are on the canvas.
                surface = {tuple(c.pal["board"]), tuple(c.pal["zone"])}
                for x, y in ((0.5, 0.5), (length - 0.5, 0.5), (0.5, width - 0.5), (length - 0.5, width - 0.5)):
                    X, Y = to(x, y)
                    if 10 < X < 1070 and 1000 < Y < 1910:
                        self.assertIn(tuple(int(v) for v in image[Y, X]), surface, (sport, source, x, y))
                for ident, color in (("a", c.pal["focus"]), ("b", c.colors["secondary"])):
                    # Independent of the renderer: fixture pixels to court metres.
                    px, py = fixture._subject(source, ident)
                    u, v = (px - 78) / 484, (py + 24 - 88) / 220
                    X, Y = to(u * length, v * width)
                    patch = image[Y - 3:Y + 4, X - 3:X + 4]
                    share = (patch == color).all(axis=2).mean()
                    self.assertGreater(share, 0.5, (sport, source, ident))

    def test_camera_matches_opencv(self) -> None:
        corners = [(x, y, z) for x in (0, 18) for y in (0, 9) for z in (0, 4)]
        for angle, eye in (("angled", (-2.16, -22.5, 11.16)), ("side", (9, -30.6, 3.96))):
            camera = views.Camera(18, 9, angle, corners, (100, 1020, 900, 1440))
            forward = np.array((9, 4.5, 0)) - eye
            forward /= np.linalg.norm(forward)
            right = np.cross(forward, (0, 0, 1))
            right /= np.linalg.norm(right)
            rotation = np.array((right, np.cross(forward, right), forward))
            vector, _ = cv2.Rodrigues(rotation)
            matrix = np.array(((camera.scale, 0, camera.offset[0]), (0, camera.scale, camera.offset[1]), (0, 0, 1)))
            points = np.array([*corners, (9, 4.5, 2.43), (19.5, -1, 0)], float)
            expected, _ = cv2.projectPoints(points, vector, -rotation @ np.array(eye, float), matrix, None)
            actual = [camera.point(*p) for p in points]
            np.testing.assert_allclose(actual, expected[:, 0], atol=1e-6)
            self.assertLess(camera.point(9, 4.5, 2)[1], camera.point(9, 4.5, 0)[1])  # Up is up.
            self.assertGreater(camera.point(0, 0)[1], camera.point(0, 9)[1])  # Near sideline is lower.

    def test_apex_is_per_flight(self) -> None:
        # z = 2 + 12t - 4.905t^2 peaks at 12 / 9.81 s.
        flight = [Observation(k, (k / 60, 1.0, 2 + 12 * k / 60 - 4.905 * (k / 60) ** 2), "estimate") for k in range(140)]
        top = views.apex(flight)
        self.assertAlmostEqual(top.frame / 60, 12 / 9.81, delta=1 / 120)
        self.assertAlmostEqual(top.point[2], 2 + 144 / 19.62, delta=0.001)
        self.assertIsNone(views.apex(flight[:60]))  # Still rising when evidence ends.
        self.assertIsNone(views.apex(flight[90:]))
        c = self.composer()
        first, second = (views.apex(views.airborne(c.evidence.path("flight", f), f)) for f in (90, 190))
        self.assertTrue(72 < first.frame < 123 < second.frame < 216)  # The bounce at 123 is not declared.

    def test_flight_marks_only_the_past(self) -> None:
        for sport in ("volleyball", "basketball"):
            c = self.composer(sport)
            self.shot(c, "success", 80)
            self.assertNotIn("apex", self.names(c))
            self.assertIn("tag", self.names(c))  # The estimate label.
            self.shot(c, "success", 118)
            self.assertIn("apex", self.names(c))

    def test_occlusion_hides_player_ball_and_actor(self) -> None:
        c = self.composer()
        image = self.shot(c, "cut", 474)
        names = self.names(c)
        self.assertIn("missing", names)
        self.assertFalse([n for n in names if n.startswith("contact:")])
        self.assertNotIn("legend:diamond", names)
        self.assertFalse((image[990:1440] == c.colors["secondary"]).all(axis=2).any())
        self.assertNotIn("Jo", [row for t in c.sheet._text for row in t["rows"]])

    def test_detail_identity(self) -> None:
        c = self.composer()
        for source in (213, 216, 219):  # Before, during and after the contact.
            self.shot(c, "detail", source)
            self.assertIn("leader:name", self.names(c))
            self.assertTrue(c.sheet.contacts)
            leader = next(i for i in c.sheet.items if i.name == "leader:name")
            self.assertFalse(any(layout.crosses(leader.line, box) for box in c.sheet.contacts))

        def unresolved(spec: dict) -> None:
            spec["segments"][3].update(event="hidden-touch", src_start={"frame": 460})
        c = self.composer(edit=unresolved)
        frame = next(f for f in c.plan if f.segment.id == "detail")
        self.shot(c, "detail", frame.source)
        self.assertIn("missing", self.names(c))
        self.assertFalse({"name", "leader:name"} & set(self.names(c)))

        def other(spec: dict) -> None:
            spec["segments"][3].update(event="second-contact", src_start={"frame": 250})
            spec["segments"][3]["pane"] = {"view": "detail"}
        c = self.composer(edit=other)
        self.shot(c, "detail", 264)
        rows = [row for t in c.sheet._text for row in t["rows"]]
        self.assertFalse([row for row in rows if "Jo" in row])  # A reviewed actor, but not an approved name.

    def test_missing_depth(self) -> None:
        c = self.composer(xyz=False)
        self.assertEqual(c.shots[0].view, "board")
        self.shot(c, "success", 72)
        self.assertIn("tag", self.names(c))
        self.assertEqual([f["segment"] for f in c.report()["fallbacks"]], ["success"])
        with self.assertRaisesRegex(ConfigError, "no flight evidence"):
            self.composer(xyz=False, edit=lambda spec: spec["portrait"].update(fallback="error"))

        def broadcast(spec: dict) -> None:
            spec["output"].update(layout="horizontal", presentation="broadcast", size="1920x1080")
            spec["segments"][0].update(presentation="analysis")
            spec["segments"][1].update(presentation="footage")

        c = self.composer(xyz=False, edit=broadcast)
        image = np.asarray(c.draw(next(f for f in c.plan if f.segment.id == "success"), np.zeros((360, 640, 3), np.uint8), (960, 540)))
        self.assertIn("tag", self.names(c))
        self.assertEqual([f["segment"] for f in c.report()["fallbacks"]], ["success"])
        self.assertGreater(image[80:220, 60:420].std(), 8.0)  # The degraded board is visible.
        self.assertEqual(c.report()["problems"], [])

    def test_every_language_fits_both_masks(self) -> None:
        keys = {lang: set(read_yaml(DATA / "strings" / f"{lang}.yaml")["ui"]) for lang in LANGUAGES}
        for lang in LANGUAGES:
            self.assertEqual(keys[lang], keys["en"])

            def localize(spec: dict) -> None:
                spec["language"] = lang
                for seg in spec["segments"]:
                    if "instruction" in seg:
                        seg["instruction"] = LONG[lang][:40 if lang in ("ja", "zh") else 80].strip()
            for sport in ("volleyball", "basketball"):
                c = self.composer(sport, edit=localize)
                self.assertEqual([m.name for m in c.masks], ["reels", "linkedin"])
                self.assertEqual(c.preflight((720, 1280)), [], (lang, sport))

    def test_measured_scale_is_size_independent(self) -> None:
        c = self.composer()
        frame, blank = c.plan[1500], np.zeros((360, 640, 3), np.uint8)
        boxes = []
        for size in ((720, 1280), (1080, 1920)):
            c.draw(frame, blank, size)
            boxes.append([i.box for i in c.sheet.items])
        np.testing.assert_allclose(*boxes, atol=12)

    def test_state_distinguishes_slow_motion_and_earlier(self) -> None:
        c = self.composer()
        states = {c._state(f) for f in c.plan if f.segment.id == "slow"}
        self.assertEqual(states, {c.ui("slomo")})  # Repeated native frames are not a hold.
        self.assertEqual({c._state(f) for f in c.plan if f.segment.id == "freeze"}, {c.ui("freeze")})
        c = self.composer(edit=lambda spec: spec["segments"][0].update(earlier=True))
        self.assertEqual(c._state(c.plan[0]), c.ui("earlier"))

    def test_spacing_needs_both_players(self) -> None:
        c = self.composer(edit=lambda spec: spec["segments"][5]["pane"].update(spacing=["a", "b"]))
        self.shot(c, "cut", 450)
        self.assertIn("spacing", self.names(c))
        self.shot(c, "cut", 474)
        self.assertNotIn("spacing", self.names(c))

    def test_custom_mask_is_enforced(self) -> None:
        root, _ = self.jobs["volleyball", True]
        mask = read_yaml(DATA / "masks.yaml")
        mask["version"] = 7
        mask["platforms"]["reels"]["blocked"] = [[0, 0.46, 1, 0.5]]
        (root / "masks.yaml").write_text(yaml.safe_dump(mask))
        c = self.composer(edit=lambda spec: spec["portrait"].update(masks="masks.yaml"))
        problems = c.preflight((720, 1280))
        self.assertEqual(c.report()["masks"], {"reels": 7, "linkedin": 7})
        self.assertIn(("outside safe area", "title", "reels"), {(p["problem"], p["item"], p["other"]) for p in problems})

    def test_broadcast_portrait_features_fit_both_masks(self) -> None:
        def enrich(spec: dict) -> None:
            spec["portrait"].update(jerseys={"a": "23", "b": "25"}, teams={"a": "home", "b": "away"}, badge="SAM  #23")
            spec["segments"][1]["footage_zoom"] = 1.5
            spec["segments"][1]["pane"].update(
                phases=[{"at": 180, "label": "ATTACK", "note": "Live rally"},
                        {"at": 260, "label": "RESULT", "note": "Point decided"}],
                target_zone=[10.0, 4.5, 1.2],
            )
            spec["segments"][3]["pane"].update(callout="TWO HANDS", zoom_end=2.5)
            spec["segments"][6]["pane"].update(partner_route=[[6.0, 4.0], [7.5, 2.5]])
            spec["segments"][8]["pane"].update(
                coach=[11.0, 4.5],
                tosses=[{"to": [9.5, 3.0], "label": "SHORT"}, {"to": [4.0, 6.0], "label": "DEEP"}],
                steps=["1 TURN", "2 RUN", "3 STOP", "4 TWO HANDS"],
                partner={"start": [5.5, 6.5], "to": [7.2, 4.8], "label": "PARTNER COVERS", "call": "MINE!"},
            )
            spec["segments"][9]["pane"]["minimap"] = True

        c = self.composer("volleyball", edit=enrich)
        self.assertEqual(c.preflight((720, 1280)), [])
        self.shot(c, "outcome", 264)
        self.assertIn("title", self.names(c))
        self.assertIn("clock", self.names(c))
        self.shot(c, "detail", 216)
        self.assertIn("callout", self.names(c))
        # Checklist with minimap renders visibly in the lower decorative band without breaking masks.
        cue_img = self.shot(c, "cue", 335)
        self.assertGreater(cue_img[1554:1876].std(), 15.0)
        # Badge is also subject to the focus-only name allowlist.
        with self.assertRaisesRegex(ConfigError, "other than the focus"):
            bad = self.composer("volleyball", edit=lambda s: s["portrait"].update(badge="Jo #99"))
            coaching.validate_names(bad.proj, bad.evidence.events)

    def test_horizontal_layout_places_panes_side_by_side(self) -> None:
        def wide(spec: dict) -> None:
            spec["output"].update(layout="horizontal", size="1920x1080")
            spec["portrait"].update(jerseys={"a": "23", "b": "25"}, badge="SAM  #23")
            spec["segments"][9]["pane"]["minimap"] = True

        c = self.composer("volleyball", edit=wide)
        self.assertEqual(c.L, views.HORIZONTAL_LAYOUT)
        self.assertEqual(c.masks, ())
        # Every view keeps its labels on the 16:9 canvas and away from protected contacts.
        self.assertEqual(c.preflight((1280, 720)), [])
        for segment, source in (("outcome", 264), ("slow", 216), ("detail", 216), ("cue", 335)):
            frame = next(f for f in c.plan if f.segment.id == segment and f.source == source)
            image = np.array(c.draw(frame, np.full((360, 640, 3), 90, np.uint8), (1920, 1080)))
            self.assertEqual(image.shape, (1080, 1920, 3), segment)
            # The footage occupies the left 2/3; the analysis column on the right is drawn, not footage grey.
            self.assertLess(np.abs(image[200:500, 300:900].astype(int) - 90).mean(), 40, segment)
            self.assertGreater(image[60:1020, 1300:1900].std(), 8.0, segment)
            # A board zoomed on the action never spills its court surface over the footage.
            footage = image[:720, :1280].reshape(-1, 3)
            for surface in (c.pal["board"], c.pal["zone"]):
                self.assertEqual(int((footage == np.array(surface)).all(axis=1).sum()), 0, (segment, surface))
            for item in c.sheet.items:
                x0, y0, x1, y1 = item.box
                self.assertTrue(-1 <= x0 and x1 <= 1921 and -1 <= y0 and y1 <= 1081, (segment, item.name, item.box))

    def test_broadcast_switches_at_segment_edges(self) -> None:
        def edit(spec: dict) -> None:
            spec["output"].update(layout="horizontal", presentation="broadcast", size="1920x1080")
            spec["segments"][0].update(type="live", chapter="The rally at full speed")
            spec["segments"][1].update(chapter="Where the ball landed")
            spec["segments"][2].update(presentation="split")
            spec["segments"][4].update(presentation="analysis")  # An explicit close-up plus inset.
            spec["segments"][6].update(presentation="footage")  # An explicit native board replay.

        c = self.composer(edit=edit)
        starts = {f.segment.id: f for f in c.plan if not f.local}
        expected = {"success": "footage", "outcome": "analysis", "slow": "split", "detail": "footage",
                    "freeze": "analysis", "cut": "analysis", "team": "footage", "player": "footage",
                    "drill": "analysis", "cue": "analysis"}
        self.assertEqual({key: c.layout_at(f).presentation for key, f in starts.items()}, expected)
        for f in list(starts.values())[1:]:
            before = c.plan[f.index - 1]
            self.assertEqual(c.layout_at(before).presentation, expected[before.segment.id])
            self.assertEqual(c.layout_at(f).presentation, expected[f.segment.id])
        native = np.full((360, 640, 3), 90, np.uint8)
        outcome_chapter = next(f for f in c.plan if f.segment.id == "outcome" and f.local >= 15)
        # Seek out of sequence, as QA and preview do. Crops and the chapter clock follow the frame.
        for f, chapter in ((starts["drill"], False), (c.plan[75], False), (c.plan[20], True),
                           (outcome_chapter, True), (starts["slow"], False), (starts["detail"], False),
                           (c.plan[20], True)):
            image = np.asarray(c.draw(f, native, (960, 540)))
            self.assertEqual(image.shape, (540, 960, 3))
            self.assertIs(c.L, c.layout_at(f))
            self.assertEqual("chapter" in self.names(c), chapter)
            if chapter:
                self.assertTrue({"clock", "caption"} <= set(self.names(c)))
                self.assertNotIn("replay_tag", self.names(c))
                if f.segment.id == "success":
                    self.assertIn("title", self.names(c))
                    self.assertEqual(c.L.footage, (0, 0, 1920, 1080))
                    self.assertEqual(c.L.analysis, (0, 0, 0, 0))
                    self.assertEqual(tuple(image[260, 940]), (90, 90, 90))
                else:
                    self.assertNotIn("title", self.names(c))
                    self.assertTrue(layout.inside(next(i for i in c.sheet.items if i.name == "chapter").box,
                                                  c.layout_at(f).header))
            if f.segment.id == "detail":
                self.assertIn("replay_tag", self.names(c))
        # Keep the last row covered when downscaled preview dimensions round differently.
        for h in (359, 361):
            image = np.asarray(c.draw(starts["success"], native, (640, h)))
            self.assertEqual(image.shape, (h, 640, 3))
            self.assertNotEqual(tuple(image[-1, -1]), c.pal["pane"])

    def test_broadcast_inset_is_native_and_analysis_stays_in_its_pane(self) -> None:
        native = np.empty((360, 640, 3), np.uint8)
        native[..., 0] = np.arange(640) % 255
        native[..., 1] = (np.arange(360) % 255)[:, None]
        native[..., 2] = 241
        for w, h in ((1440, 1080), (1920, 1080), (2560, 1080)):
            with self.subTest(size=(w, h)):
                def edit(spec: dict) -> None:
                    spec["output"].update(layout="horizontal", presentation="broadcast", size=f"{w}x{h}")
                    spec["segments"][2]["pane"].update(push=True, phases=[dict(at=180, label="Second touch",
                                                                               note="Cover the open lane.")])
                    spec["segments"][2]["footage_zoom"] = 1.3

                c = self.composer(edit=edit)
                size = (w // 2, h // 2)
                for segment, at in (("success", 118), ("slow", 216), ("drill", 335), ("cue", 335)):
                    f = next(f for f in c.plan if f.segment.id == segment and f.source == at and f.local >= 24)
                    L = c.layout_at(f)
                    image = np.asarray(c.draw(f, native, size))
                    s = size[0] / L.width
                    x0, y0, x1, y1 = (round(v * s) for v in L.footage)
                    crop = c._crop(f, L.footage)
                    self.assertTrue(0.63 < (L.analysis[2] - L.analysis[0]) / L.width < 0.72)
                    self.assertFalse(layout.overlap(L.footage, L.analysis))
                    self.assertTrue(all(layout.inside(i.box, (0, 0, L.width, L.height)) for i in c.sheet.items))
                    # Compare the entire inset to the direct crop, with no chart or card pixels in it.
                    roi = native[crop.top:crop.top + crop.height, crop.left:crop.left + crop.width]
                    mode = cv2.INTER_AREA if crop.width > x1 - x0 else cv2.INTER_CUBIC
                    expected = cv2.cvtColor(cv2.resize(roi, (x1 - x0, y1 - y0), interpolation=mode), cv2.COLOR_BGR2RGB)
                    np.testing.assert_array_equal(image[y0:y1, x0:x1], expected)
                    ax0, ay0, ax1, ay1 = (round(v * s) for v in L.analysis)
                    board = image[ay0:ay1, ax0:ax1]
                    self.assertGreater(board.std(), 8.0, segment)
                    for surface in (c.pal["board"], c.pal["zone"]):
                        matches = (image == surface).all(axis=2)
                        matches[ay0:ay1, ax0:ax1] = False
                        self.assertFalse(matches.any(), (segment, surface))
                    if segment == "slow":
                        self.assertIn("explanation", self.names(c))
                    for label in c.sheet.items:
                        if label.name in ("title", "explanation"):
                            self.assertTrue(layout.inside(label.box, L.header), label)
                        if label.name == "caption":
                            self.assertGreaterEqual(label.box[1], L.analysis[3])
                            self.assertLessEqual(label.box[2], L.analysis[2])
                self.assertEqual(c.report()["problems"], [])

    def test_layouts_adapt_to_aspect_ratio(self) -> None:
        # Same aspect, any resolution: the default layouts exactly.
        self.assertEqual(views.layout_for("portrait", 2160, 3840), views.PORTRAIT_LAYOUT)
        self.assertEqual(views.layout_for("horizontal", 3840, 2160), views.HORIZONTAL_LAYOUT)
        for kind, (w, h) in (("portrait", (1080, 1350)), ("portrait", (1080, 1080)), ("portrait", (1170, 2532)),
                             ("horizontal", (1440, 1080)), ("horizontal", (2560, 1080))):
            with self.subTest(kind=kind, size=(w, h)):
                L = views.layout_for(kind, w, h)
                self.assertEqual((L.kind, L.height), (kind, round(L.width * h / w)))
                # Panes tile the design canvas without overlapping; title bands keep their height.
                self.assertLessEqual(L.footage[3], L.strip[1])
                self.assertLessEqual(L.strip[3], L.header[1] + 1e-6)
                self.assertAlmostEqual(L.strip[3] - L.strip[1], views.PORTRAIT_LAYOUT.strip[3] - views.PORTRAIT_LAYOUT.strip[1]
                                       if kind == "portrait" else 64)
                self.assertAlmostEqual(L.analysis[3], L.height)
                if kind == "portrait":
                    self.assertGreaterEqual(L.analysis[1], L.header[3] - 1e-6)
                    self.assertGreaterEqual(L.analysis[3] - L.analysis[1], views.MIN_ANALYSIS)
                else:
                    self.assertAlmostEqual(L.header[3], L.height)
                    self.assertGreaterEqual(L.strip[1] - L.footage[3], views.MIN_CAPTION_BAND)

        def enrich(spec: dict) -> None:
            spec["portrait"].update(jerseys={"a": "23", "b": "25"}, badge="SAM  #23")
            spec["segments"][9]["pane"]["minimap"] = True

        # The tightest shapes render every view with no placement problem. The audit works in
        # design units, so a small render size measures the same layout faster.
        for kind, (w, h) in (("portrait", (1080, 1350)), ("portrait", (1080, 1080)), ("horizontal", (2560, 1080))):
            def edit(spec: dict, kind=kind, w=w, h=h) -> None:
                enrich(spec)
                spec["output"].update(layout=kind, size=f"{w}x{h}")

            with self.subTest(kind=kind, size=(w, h), render=True):
                c = self.composer("volleyball", edit=edit)
                small = (round(w / 3 / 2) * 2, round(h / 3 / 2) * 2)
                self.assertEqual(c.preflight(small), [], (kind, w, h))
                for segment, source in (("outcome", 264), ("detail", 216), ("cue", 335)):
                    frame = next(f for f in c.plan if f.segment.id == segment and f.source == source)
                    image = np.array(c.draw(frame, np.full((360, 640, 3), 90, np.uint8), small))
                    self.assertEqual(image.shape, (small[1], small[0], 3))

    def test_sizes_outside_the_aspect_range_are_rejected(self) -> None:
        root, spec = self.jobs["volleyball", True]
        for layout_kind, size in (("portrait", "1920x1080"), ("portrait", "1080x2700"), ("portrait", "1081x1920"),
                                  ("horizontal", "1080x1080"), ("horizontal", "3000x1080"), ("portrait", "200x400")):
            edited = copy.deepcopy(spec)
            edited["output"].update(layout=layout_kind, size=size)
            (root / "project.yaml").write_text(yaml.safe_dump(edited, sort_keys=False))
            with self.subTest(size=size), self.assertRaisesRegex(ConfigError, "aspect ratio"):
                Project(root)
        (root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))

    def test_horizontal_layout_rejects_portrait_sizes(self) -> None:
        root, spec = self.jobs["volleyball", True]
        spec = copy.deepcopy(spec)
        spec["output"].update(layout="horizontal", size="1080x1920")
        (root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False))
        with self.assertRaisesRegex(ConfigError, "1920x1080"):
            Project(root)

    def test_detail_contact_clips_to_analysis_pane(self) -> None:
        clipped = views.Composer._clip_pane((120, 955, 260, 1040), views.ANALYSIS)
        self.assertEqual(clipped, (120, views.ANALYSIS[1], 260, 1040))
        self.assertIsNone(views.Composer._clip_pane((120, 820, 260, 960), views.ANALYSIS))


class Layout(unittest.TestCase):
    def test_negative_fixture_fails(self) -> None:
        masks = layout.load_masks(("reels", "linkedin"))
        item = layout.Item
        bad = [item("low", (100, 1560, 400, 1620)), item("rail", (800, 1200, 1000, 1260)),
               item("hands", (300, 1100, 500, 1150)), item("twin", (480, 1120, 600, 1180)),
               item("leader:tip", (100, 1300, 700, 1300), True, ((100, 1300), (700, 1300))),
               item("crossed", (350, 1280, 450, 1320))]
        found = {(p["problem"], p["item"], p["other"]) for p in layout.audit(bad, [(290, 1090, 340, 1130)], masks)}
        self.assertLessEqual({("outside safe area", "low", "reels"), ("outside safe area", "rail", "reels"),
                              ("covers contact", "hands", ""), ("labels collide", "hands", "twin"),
                              ("labels collide", "leader:tip", "crossed")}, found)
        self.assertNotIn(("outside safe area", "low", "linkedin"), found)
        self.assertEqual(layout.audit([item("fine", (100, 1000, 400, 1050))], [], masks), [])

    def test_labels_move_then_simplify_then_flag(self) -> None:
        sheet = layout.Sheet(np.zeros((1920, 1080, 3), np.uint8), {})
        sheet.contacts = [(100, 100, 300, 200)]
        moved = sheet.note("moved", "Text", [(120, 120), (120, 300)], 40, 200, (255, 255, 255))
        self.assertEqual(moved[1], 300)
        short = sheet.note("short", "A much longer label", [(310, 120)], 40, 600, (255, 255, 255))
        self.assertLess(short[0], 400)
        sheet.items.append(layout.Item("wall", (500, 400, 520, 500)))
        simpler = sheet.note("simpler", "A much longer label", [(400, 420)], 40, 600, (255, 255, 255), simpler=("A",))
        self.assertLess(simpler[2], 500)
        sheet.note("stuck", "Text", [(120, 120)], 40, 200, (255, 255, 255))
        self.assertIn("stuck", {p["item"] for p in layout.audit(sheet.items, sheet.contacts, ())
                                if p["problem"] == "covers contact"})

    def test_masks_are_validated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "m.yaml"
            for safe in ([0.1, 0.1, 0.05, 0.9], [0, 0, 2, 1], None):
                path.write_text(yaml.safe_dump(dict(version=1, platforms=dict(reels=dict(safe=safe)))))
                with self.assertRaises(ConfigError):
                    layout.load_masks(("reels",), path)


class Aim(unittest.TestCase):
    def test_fixed_until_action_leaves_then_smooth(self) -> None:
        still = views.aim([[(300 + k % 5, 180)] for k in range(60)], (100, 100), (320, 180), 10)
        self.assertEqual(len(set(still)), 1)
        path = views.aim([[(k * 10, 180)] for k in range(60)], (100, 100), (320, 180), 10)
        steps = [b[0] - a[0] for a, b in zip(path, path[1:])]
        self.assertLessEqual(max(map(abs, steps)), 10.01)
        self.assertEqual(views.aim([[], []], (100, 100), (320, 180), 10), [(320, 180)] * 2)
        self.assertTrue(math.isfinite(views.aim([[(0, 0)], [], [(500, 0)]], (100, 100), (0, 0), 10)[1][0]))


if __name__ == "__main__":
    unittest.main()
