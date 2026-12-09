"""Scoring, commentary and bundle-agnostic rendering regressions."""
from __future__ import annotations

import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import yaml
from PIL import Image

from gamecast import assets, ledger, script
from gamecast.cli import render_size
from gamecast.graphics import BroadcastRenderer, _readable
from gamecast.match import load_match
from gamecast.rules import load_rules
from gamecast.rundown import build_rundown


class Job(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.source = self.root / "match.mp4"
        self.source.touch()
        self.raw = {"source": "match.mp4", "sport": "volleyball", "language": "en", "title": "Final",
                    "teams": {"host": {"name": "Hawks", "short": "HWK", "roster": [{"number": 7, "name": "Roy"}]},
                              "guest": {"name": "Bears", "short": "BER", "roster": []}},
                    "generated_media": {"enabled": True, "max_images": 2, "max_video_credits": 200}}
        self.save()

    def save(self):
        (self.root / "match.yaml").write_text(yaml.safe_dump(self.raw), encoding="utf-8")
        self.match = load_match(self.root)
        self.rules = load_rules(self.match.sport)

    def score(self, rows):
        return ledger.derive(self.match, self.rules, rows, 1000)


class ScoringTests(Job):
    def test_volleyball_win_by_two_then_deciding_set(self):
        rows = []
        n = 0
        for period, (winner, target, lead) in enumerate((
                ("host", 25, 23), ("host", 25, 23), ("guest", 25, 23), ("guest", 25, 23),
                ("host", 16, 14)), 1):
            # Reach a tied score, then the winner earns two consecutive points.
            for side in [s for _ in range(lead) for s in ("host", "guest")] + [winner] * (target - lead):
                n += 1
                rows.append({"id": f"e{n}", "type": "point", "src": [n * 2, n * 2 + 1],
                             "peak": n * 2 + 0.5, "team": side, "set": period, "confirmed": True})
        score = self.score(rows)
        self.assertEqual(score.conflicts, [])
        self.assertEqual(score.final.sets, {"host": 3, "guest": 2})
        self.assertEqual(score.final.score, {"host": 16, "guest": 14})
        self.assertEqual(score.decided, "host")
        self.assertTrue(score.events[-1].match_point)
        self.assertEqual(len(score.period_scores), 5)

    def test_basketball_values_and_periods(self):
        self.raw["sport"] = "basketball"
        self.raw["final_score"] = {"host": 5, "guest": 1}
        self.save()
        rows = [{"id": "three", "src": [0, 2], "peak": 1, "type": "three_pointer", "team": "host", "period": 1,
                 "confirmed": True},
                {"id": "free", "src": [3, 5], "peak": 4, "type": "free_throw", "team": "guest", "period": 2,
                 "confirmed": True},
                {"id": "two", "src": [6, 8], "peak": 7, "type": "two_pointer", "team": "host", "period": 4,
                 "confirmed": True}]
        score = self.score(rows)
        self.assertEqual(score.final.score, {"host": 5, "guest": 1})
        self.assertEqual([p["period"] for p in score.period_scores], [1, 2, 4])
        self.assertEqual([(p["host"], p["guest"]) for p in score.period_scores], [(3, 0), (0, 1), (2, 0)])
        self.assertEqual(score.conflicts, [])

    def test_bad_score_and_missing_player_are_rejected(self):
        rows = [{"id": "e1", "type": "kill", "team": "host", "player": 77,
                 "src": [1, 4], "peak": 3, "score": {"host": 2, "guest": 0}, "confirmed": True}]
        with self.assertRaisesRegex(Exception, "roster"):
            self.score(rows)
        rows[0]["player"] = 7
        rows[0]["id_confidence"] = "provided"
        self.assertIn("ledger says 2-0", self.score(rows).conflicts[0])

    def test_invalid_point_overrides_are_rejected(self):
        row = {"id": "e1", "type": "point", "team": "host", "src": [2, 4], "peak": 3, "confirmed": True}
        for bad in (-2, 0.5, True, 3):
            with self.subTest(points=bad), self.assertRaisesRegex(Exception, "points|awards"):
                self.score([{**row, "points": bad}])
        self.raw["sport"] = "basketball"
        self.save()
        with self.assertRaisesRegex(Exception, "awards 2"):
            self.score([{**row, "type": "two_pointer", "points": 3}])

    def test_unfinished_volleyball_shows_points_not_sets(self):
        rows = [{"id": "e1", "type": "point", "team": "host", "src": [2, 4], "peak": 3, "confirmed": True}]
        tally = self.score(rows)
        rundown = build_rundown(self.match, self.rules, tally, duration=10)
        final = next(s for s in rundown["segments"] if s["id"] == "final")
        self.assertEqual(final["result"], {"host": 1, "guest": 0})
        self.assertEqual(final["title"], "SCORE AT END OF FOOTAGE")
        live = next(s for s in rundown["segments"] if s["id"] == "e1")
        self.assertEqual(live["board"][0][1]["score"], {"host": 0, "guest": 0})
        self.assertEqual(live["board"][1][1]["score"], {"host": 1, "guest": 0})

    def test_partial_gap_does_not_claim_unseen_events(self):
        rows = [{"type": "gap", "score": {"host": 16, "guest": 17}, "set": 2},
                {"id": "e1", "type": "point", "team": "host", "src": [2, 4], "peak": 3, "confirmed": True}]
        tally = self.score(rows)
        self.assertTrue(tally.partial)
        self.assertEqual(tally.final.score, {"host": 17, "guest": 17})
        self.assertEqual(ledger.stats(tally)[("host", "")]["points"], 1)
        self.assertEqual(tally.conflicts, [])


class ScriptTests(Job):
    def setUp(self):
        super().setUp()
        rows = [{"id": "e1", "type": "kill", "team": "host", "player": 7, "id_confidence": "provided",
                 "src": [1, 8], "peak": 4, "confirmed": True},
                {"id": "e2", "type": "ace", "team": "guest", "src": [9, 16], "peak": 12, "confirmed": True}]
        self.tally = self.score(rows)
        self.rundown = build_rundown(self.match, self.rules, self.tally, duration=20)
        self.ctx = script.Context(self.match, self.tally, self.rundown, self.rules, "en")

    def issues(self, rows):
        turns = [script.Turn(i + 1, **row) for i, row in enumerate(rows)]
        lines, problems = script.schedule(self.match, turns, self.ctx)
        return [str(x) for x in problems + script.lint(self.ctx, lines)]

    def test_detects_early_outcome(self):
        issues = self.issues([{"at": "e1", "host": "lead", "energy": "peak", "text": "Roy scores!", "src": 2}])
        self.assertTrue(any("before it is on screen" in i for i in issues), issues)

    def test_detects_overlap_and_unverified_name(self):
        issues = self.issues([{"at": "e1", "host": "lead", "energy": "normal", "text": "Look at Roy."},
                              {"at": "e1", "host": "color", "energy": "normal", "text": "Jordan passes.", "time": 0.4}])
        self.assertTrue(any("overlaps" in i for i in issues), issues)
        self.assertTrue(any("Jordan" in i for i in issues), issues)

    def test_detects_wrong_score_and_unknown_jersey(self):
        issues = self.issues([{"at": "e1", "host": "lead", "energy": "normal",
                               "text": "{host#99} makes it 9-0.", "src": 5}])
        self.assertTrue(any("no #99" in i for i in issues), issues)
        self.assertTrue(any("score 9-0" in i for i in issues), issues)

    def test_line_too_long_and_wrong_player_event(self):
        issues = self.issues([{"at": "e2", "host": "lead", "energy": "peak",
                               "text": "Roy " + "plays on and on " * 30, "src": 14}])
        self.assertTrue(any("too long" in i for i in issues), issues)
        self.assertTrue(any("does not identify" in i for i in issues), issues)

    def test_short_verified_line_passes(self):
        issues = self.issues([{"at": "e1", "host": "lead", "energy": "peak", "text": "{host#7} scores!", "src": 4}])
        self.assertEqual([i for i in issues if i.startswith("error")], [])


class AssetTests(Job):
    def test_request_is_at_most_once_and_within_both_budgets(self):
        first = assets.request(self.match, "intro_background", video=True, credits=100)
        self.assertEqual(first["max_credits"], 100)
        with self.assertRaisesRegex(Exception, "already requested"):
            assets.request(self.match, "intro_background", video=True)
        with self.assertRaisesRegex(Exception, "100 left"):
            assets.request(self.match, "transition_background", video=True, credits=101)
        assets.request(self.match, "final_background")
        assets.request(self.match, "lineup_background")
        with self.assertRaisesRegex(Exception, "image budget"):
            assets.request(self.match, "recap_background")

    def test_import_requires_review_then_fallback_works_without_it(self):
        image = self.root / "picture.png"
        Image.new("RGB", (120, 80), "#446688").save(image)
        assets.request(self.match, "final_background")
        assets.add(self.match, "final_background", image, source="gflow")
        self.assertEqual(assets.usable(self.match), {})
        assets.approve(self.match, "final_background")
        self.assertEqual(assets.usable(self.match)["final_background"]["kind"], "image")


class SizeTests(unittest.TestCase):
    def test_source_size_keeps_the_recording_resolution(self):
        with mock.patch("gamecast.cli.media.probe", return_value=SimpleNamespace(width=3840, height=2160)):
            self.assertEqual(render_size(SimpleNamespace(source=Path("match.mp4")), "source"), (3840, 2160))
        self.assertEqual(render_size(None, "720p"), (1280, 720))


class GraphicsTests(unittest.TestCase):
    def test_replay_records_speed_and_roster_fills_the_lineup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "match.mp4").touch()
            roster = [{"number": n, "name": f"P{n}"} for n in (1, 3, 6, 7, 8, 9, 11, 14, 23, 24, 25, 30)]
            raw = {"source": "match.mp4", "sport": "volleyball", "language": "en",
                   "teams": {"host": {"name": "Hawks", "roster": roster}, "guest": {"name": "Bears"}},
                   "generated_media": {"enabled": False}}
            (root / "match.yaml").write_text(yaml.safe_dump(raw), encoding="utf-8")
            match = load_match(root)
            rules = load_rules(match.sport)
            tally = ledger.derive(match, rules, [{"id": "e1", "type": "kill", "team": "host", "player": 23,
                                                  "id_confidence": "provided", "src": [1, 8], "peak": 4,
                                                  "highlight": 3, "confirmed": True}], 20)
            rundown = build_rundown(match, rules, tally, duration=20)
            lineup = next(s for s in rundown["segments"] if s["id"] == "lineup")
            self.assertEqual(lineup["duration"], 8.0)
            self.assertEqual(len(lineup["players"]["host"]), 12)
            replay = next(s for s in rundown["segments"] if s["id"] == "e1.replay")
            self.assertEqual(replay["speed"], 0.4)

    def test_replay_hud_shows_progress_and_speed(self):
        class Recorder:
            def __init__(self):
                self.rects = []
            def rect(self, *args, **kwargs):
                self.rects.append(args[0])
        renderer = BroadcastRenderer.__new__(BroadcastRenderer)
        renderer.proj = SimpleNamespace(theme={"replay": {"progress": True, "speed_label": True}},
                                        strings={"slow_motion": "SLOW MOTION"})
        renderer.palette = {"muted": (90, 90, 90), "highlight": (255, 201, 97), "text": (255, 255, 255)}
        renderer.size = (1920, 1080)
        renderer.s = 1
        writes = []
        renderer._write = lambda d, p, text, size, width, **kw: writes.append((p, text))
        seg = SimpleNamespace(dur=8.0, spec={"speed": 0.4})
        recorder = Recorder()
        renderer._replay_hud(recorder, seg, 4.0)
        self.assertGreaterEqual(len(recorder.rects), 3)
        self.assertTrue(any("SLOW MOTION 0.4" in text for _, text in writes), writes)

    def test_live_broadcast_theme_uses_a_slow_soft_replay_wipe(self):
        theme = yaml.safe_load((Path(__file__).parents[1] / "gamecast/data/themes/live-broadcast.yaml").read_text())
        for name in ("replay_in", "replay_out"):
            self.assertEqual(theme["transitions"][name]["type"], "stinger")
            self.assertGreaterEqual(theme["transitions"][name]["duration"], 1.0)
        self.assertEqual(theme["audio"]["transition_sound"], "swell")
        self.assertTrue(theme["replay"]["progress"])

    def test_logo_wipe_covers_entire_frame_at_cut(self):
        class Minimal:
            root = Path("/tmp")
            def path(self, x):
                return self.root / x
        r = BroadcastRenderer.__new__(BroadcastRenderer)
        r.size = (960, 540)
        r.s = 0.5
        r.proj = Minimal()
        r.palette = {"primary": (10, 26, 56), "accent": (214, 38, 56), "text": (255, 255, 255)}
        r.style = {}
        r.fonts = {}
        r.cast = {"teams": {"host": {"short": "HOME", "color": "#D62638"},
                             "guest": {"short": "AWAY", "color": "#2288EE"}}}
        r._images = {}
        r._clips = {}
        frame = Image.new("RGBA", r.size, (20, 220, 20, 255))
        r._paint_transition(frame, 1, 0.0, {"type": "logo", "duration": 0.8, "mark": "host"})
        for point in ((0, 0), (959, 0), (0, 539), (959, 539)):
            self.assertNotEqual(frame.getpixel(point)[:3], (20, 220, 20))
        self.assertEqual(frame.getpixel((480, 270))[3], 255)
