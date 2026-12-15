import copy
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from playbreak import evidence
from playbreak.config import ConfigError, Project
from playbreak.fixture import create
from playbreak.media import MediaInfo


def event(ident: str, t: float, actor: str | None = None, review: str = "confirmed", order: int = 1,
          **over: object) -> dict:
    return dict(id=ident, possession=ident, order=order, window=[max(0, t - 5), t + 5], t=t, actor=actor,
                evidence="Visible contact", review=review, consequence="Ball crosses", uncertainty="", **over)


def rows(frames: range, x: float, y: float, ident: str | None = None) -> list[dict]:
    return [dict(t=t, x=x + t, y=y, **({"id": ident} if ident else {})) for t in frames]


class Job(unittest.TestCase):
    """A 100-frame, 30 fps job. Media probing is stubbed; the source hash is real."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.outer = Path(tmp.name).resolve()
        self.root = self.outer / "job"
        self.root.mkdir()
        (self.root / "game.mp4").write_bytes(b"synthetic source")
        info = MediaInfo("game.mp4", 640, 360, 30.0, 100, 100 / 30, False)
        patcher = patch.object(evidence, "probe", return_value=info)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manifest = dict(
            version=1, provenance="synthetic",
            source=dict(sha256=hashlib.sha256(b"synthetic source").hexdigest(), width=640, height=360,
                        fps="30", frames=100),
            time=dict(unit="frames", origin=0),
            court=dict(unit="m", axes=["length", "width"], origin=[0, 0], orientation=[1, 1]),
            tracks={}, events=[])
        self.segments: list[dict] = []

    def load(self, **tracks: list | str) -> evidence.Bundle:
        for name, data in tracks.items():
            file = f"{name}.csv" if isinstance(data, str) else f"{name}.json"
            (self.root / file).write_text(data if isinstance(data, str) else json.dumps(data))
            self.manifest["tracks"].setdefault(name, file)
        (self.root / "evidence.json").write_text(json.dumps(self.manifest))
        return evidence.load(self.project())

    def project(self, manifest: str | None = "evidence.json") -> Project:
        portrait = dict(version=1, frames=300, **({"evidence": manifest} if manifest else {}))
        spec = dict(source="game.mp4", sport="volleyball", portrait=portrait, segments=self.segments,
                    output=dict(profile="portrait-coach", size="720x1280", fps=30))
        (self.root / "project.yaml").write_text(yaml.safe_dump(spec))
        return Project(self.root)

    def invalid(self, message: str, **tracks: list | str) -> None:
        with self.assertRaisesRegex(evidence.EvidenceError, message):
            self.load(**tracks)


class Geometry(Job):
    def test_axis_reversal_and_units(self) -> None:
        self.manifest["court"] = dict(unit="cm", axes=["width", "length"], origin=[900, 1800], orientation=[-1, -1])
        bundle = self.load(players=[dict(t=0, id="a", x=700, y=1500)],
                           flight=[dict(t=0, x=700, y=1500, z=250)])
        self.assertEqual(bundle.point("players", 0, "a"), (3.0, 2.0))  # (length, width)
        self.assertEqual(bundle.point("flight", 0), (3.0, 2.0, 2.5))

    def test_out_of_court_player_is_kept(self) -> None:
        bundle = self.load(players=[dict(t=0, id="a", x=-2.5, y=11)])
        self.assertEqual(bundle.point("players", 0, "a"), (-2.5, 11.0))

    def test_offset_timebase(self) -> None:
        self.manifest["time"] = dict(unit="seconds", origin=12.5)
        self.manifest["events"] = [dict(event("e", 0), t=13.5, window=[13.2, 14.0])]
        self.manifest["cuts"] = [14.5]
        bundle = self.load(ball=[dict(t=12.5, x=1, y=2), dict(t=13.5, x=3, y=4)])
        self.assertEqual([o.frame for o in bundle.path("ball", 30)], [30])
        self.assertEqual(bundle.events["e"].frame, 30)
        self.assertEqual(bundle.events["e"].window, (21, 45))
        self.assertEqual(bundle.cuts, (60,))
        self.assertEqual(bundle.report()["cuts"], [60])

    def test_drift_and_range(self) -> None:
        self.manifest["time"]["unit"] = "seconds"
        self.invalid("timebase drift", ball=[dict(t=1.015, x=1, y=2)])
        self.invalid("outside the 100-frame source", ball=[dict(t=9, x=1, y=2)])
        self.manifest["time"]["unit"] = "frames"
        self.invalid("timebase drift", ball=[dict(t=1.5, x=1, y=2)])


class Continuity(Job):
    def test_short_dropout_is_not_bridged(self) -> None:
        self.manifest["gaps"] = [dict(track="ball", start=4, end=6)]
        bundle = self.load(ball=rows(range(0, 4), 0, 5) + rows(range(6, 10), 0, 5))
        self.assertIsNone(bundle.point("ball", 4))
        self.assertEqual([o.frame for o in bundle.path("ball", 2)], [0, 1, 2, 3])
        self.assertEqual(bundle.path("ball", 7)[0].frame, 6)

    def test_sparse_interpolation_stops_at_dropouts_contacts_and_cuts(self) -> None:
        self.manifest.update(events=[event("touch", 22)], cuts=[42], bounces=[62])
        frames = (0, 4, 8, 20, 24, 40, 44, 60, 64, 80, 89)
        bundle = self.load(ball=[dict(t=t, x=t, y=1) for t in frames])
        self.assertEqual(bundle.point("ball", 2), (2.0, 1.0))
        for frame in (10, 22, 42, 62, 85):  # Implicit long gap, contact, cut, bounce, >8 frames.
            with self.subTest(frame=frame):
                self.assertIsNone(bundle.point("ball", frame))

    def test_null_csv_rows_break_one_subject_only(self) -> None:
        bundle = self.load(subjects="t,id,x,y\n0,a,1,1\n0,b,2,2\n1,a,,\n1,b,3,3\n2,a,3,1\n2,b,4,4\n")
        self.assertIsNone(bundle.point("subjects", 1, "a"))
        self.assertEqual(len(bundle.path("subjects", 0, "a")), 1)
        self.assertEqual(len(bundle.path("subjects", 0, "b")), 3)

    def test_players_move_through_contacts(self) -> None:
        self.manifest["events"] = [event("touch", 10, "a")]
        bundle = self.load(players=[dict(t=t, id="a", x=t, y=1) for t in (8, 12)])
        self.assertEqual(bundle.point("players", 10, "a"), (10.0, 1.0))

    def test_overlapping_subject_times(self) -> None:
        both = rows(range(3), 10, 10, "a") + rows(range(3), 50, 10, "b")
        bundle = self.load(subjects=both)
        self.assertEqual(bundle.players, ("a", "b"))
        self.assertEqual(bundle.point("subjects", 1, "b"), (51.0, 10.0))
        self.invalid("duplicate time at frame 0 for subject 'a'", subjects=both + both[:1])
        self.invalid("duplicate time at frame 1", ball=rows(range(3), 0, 1) + [dict(t=1, x=9, y=9)])


class Calibration(Job):
    def test_broken_calibration_suppresses_court_only(self) -> None:
        self.manifest["calibration"] = [
            dict(start=0, end=20, quality="good", matrix=[[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                 invalid=[dict(start=8, end=10)]),
            dict(start=20, end=40, quality="good", matrix=[[1, 0, 0], [2, 0, 0], [0, 0, 1]]),
            dict(start=40, end=50, quality="poor")]
        court = [dict(t=t, id="a", x=1, y=1) for t in range(60)]
        bundle = self.load(players=court, ball=rows(range(60), 0, 1))
        for frame, usable in ((7, True), (8, False), (10, True), (25, False), (45, False), (55, False)):
            with self.subTest(frame=frame):
                self.assertEqual(bundle.point("players", frame, "a") is not None, usable)
                self.assertIsNotNone(bundle.point("ball", frame))
        report = bundle.report()
        self.assertRegex(report["invalid"][0], r"calibration\[1\]\.matrix")
        self.assertEqual(report["tracks"]["players"]["suppressed"]["uncalibrated"], 42)

    def test_malformed_calibration_structure(self) -> None:
        self.manifest["calibration"] = [dict(start=0, end=20, quality="good"), dict(start=10, end=30, quality="good")]
        self.invalid("overlap", ball=rows(range(2), 0, 1))


class Uncertainty(Job):
    def test_unsupported_estimates(self) -> None:
        self.manifest["gaps"] = [dict(track="ball", start=2, end=4)]
        ball = rows(range(6), 0, 1) + [dict(t=6, x=None, y=None)]
        flight = [dict(t=t, x=1, y=1, z=2) for t in range(8)]
        bundle = self.load(ball=ball, flight=flight)
        for frame in (2, 3, 6):
            self.assertIsNone(bundle.point("flight", frame))
        self.assertEqual({o.quality for o in bundle.path("flight", 0)}, {"estimate"})
        self.assertEqual(bundle.report()["tracks"]["flight"]["suppressed"]["unsupported"], 3)
        self.assertIn("cannot establish exact clearance", " ".join(bundle.report()["limits"]))
        for quality in ("raw", "proposed", "measured"):
            self.invalid("unsupported quality", flight=[dict(flight[0], quality=quality)])
        self.invalid("below the floor", flight=[dict(t=0, x=1, y=1, z=-1)])

    def test_ambiguous_save_ignores_the_closest_player(self) -> None:
        # "a" is beside the ball and "b" is farther away; a model proposed "a".
        ball = [dict(t=10, x=100, y=100)]
        subjects = [dict(t=10, id="a", x=101, y=100), dict(t=10, id="b", x=130, y=100)]
        secret = dict(event("save", 10, "a", "candidate"), evidence="a is nearest", consequence="a saves it",
                      uncertainty="probably a")
        reviewed = dict(event("seen", 10, "b"), possession="second")
        unknown = event("unknown", 10)
        self.manifest["events"] = [secret, reviewed, unknown]
        bundle = self.load(ball=ball, subjects=subjects)
        save = bundle.events["save"]
        self.assertIsNone(save.actor)
        self.assertEqual((save.evidence, save.consequence, save.uncertainty),
                         tuple(evidence.NEUTRAL[k] for k in ("evidence", "consequence", "uncertainty")))
        self.assertEqual(bundle.events["seen"].actor, "b")
        self.assertIsNone(bundle.events["unknown"].actor)
        text = json.dumps(bundle.report()["events"])
        for claim in ("a is nearest", "a saves it", "probably a"):
            self.assertNotIn(claim, text)

    def test_ledger_and_segment_references(self) -> None:
        good = event("e", 10, "a")
        ball = rows(range(2), 0, 1)
        for message, row in (("missing review", {k: v for k, v in good.items() if k != "review"}),
                             ("review", dict(good, review="auto")), ("inside the source window", dict(good, t=40)),
                             ("touch order", dict(good, order=0)), ("tracked subject", dict(good, actor="z"))):
            with self.subTest(message=message):
                self.manifest["events"] = [row]
                self.invalid(message, ball=ball, subjects=rows(range(2), 0, 1, "a"))
        self.manifest["events"] = [good, dict(event("no", 20, review="rejected"))]
        for ref, message in (("missing", "not in the evidence ledger"), ("no", "rejected")):
            self.segments = [{"event": ref}]
            self.invalid(message, ball=ball)
        self.segments = [{"event": "e"}]
        self.load(ball=ball)


class Validation(Job):
    def test_no_manifest_and_missing_optional(self) -> None:
        bundle = evidence.load(self.project(None))
        self.assertEqual((bundle.events, bundle.players, bundle.path("ball", 0)), ({}, (), ()))
        self.assertIsNone(bundle.point("ball", 0))
        self.assertEqual(bundle.cuts, ())
        self.assertEqual(bundle.report()["status"], "absent")
        report = self.load(ball=rows(range(2), 0, 1)).report()
        self.assertEqual(report["status"], "loaded")
        self.assertEqual(report["missing"], ["subjects", "players", "flight"])
        self.assertIn("No usable depth", " ".join(report["limits"]))
        json.dumps(report, allow_nan=False)

    def test_bad_records_are_all_reported(self) -> None:
        (self.root / "ball.json").write_text(
            '[{"t":0,"x":NaN,"y":1},{"t":1,"x":1},{"t":2,"x":"3","y":1},{"t":3,"x":900,"y":1}]')
        self.manifest["tracks"]["ball"] = "ball.json"
        with self.assertRaises(evidence.EvidenceError) as caught:
            self.load()
        self.assertEqual(caught.exception.report()["status"], "invalid")
        for message, error in zip(("nonfinite", "malformed", "expected a number", "outside the 640x360"),
                                  caught.exception.errors, strict=True):
            self.assertIn(message, error)

    def test_bad_csv(self) -> None:
        for text, message in (("t,x\n0,1\n", "header"), ("t,x,y\n0,1\n", "number of fields"),
                              ("t,x,y\n0,inf,1\n", "nonfinite"), ("t,x,y\n0,abc,1\n", "expected a number"),
                              ("t,x,y\n0,1,\n", "expected a number"), ("t,x,y\n", "no samples")):
            with self.subTest(text=text):
                self.manifest["tracks"] = {}
                self.invalid(message, ball=text)

    def test_source_and_manifest_requirements(self) -> None:
        original = copy.deepcopy(self.manifest)
        for key, value in (("sha256", "0" * 64), ("width", 1280), ("fps", "60"), ("frames", 99)):
            with self.subTest(key=key):
                self.manifest = copy.deepcopy(original)
                self.manifest["source"][key] = value
                self.invalid(f"does not match the project video: {key}", ball=rows(range(2), 0, 1))
        for key in ("source", "time", "provenance", "court"):
            with self.subTest(missing=key):
                self.manifest = copy.deepcopy(original)
                del self.manifest[key]
                self.invalid(key, players=rows(range(2), 0, 1, "a"))
        for key, value, message in (("court", dict(original["court"], unit=["m"]), "court.unit"),
                                    ("gaps", [dict(track=["ball"], start=0, end=1)], "track"),
                                    ("cuts", [1e308], "outside")):
            with self.subTest(hostile=key):
                self.manifest = dict(copy.deepcopy(original), **{key: value})
                if key == "cuts":
                    self.manifest["time"] = dict(unit="seconds", origin=0)
                self.invalid(message, players=rows(range(1), 0, 1, "a"))
        self.manifest = dict(copy.deepcopy(original), gap=[])
        self.invalid("unknown key gap")

    def test_declared_paths_stay_inside_the_job(self) -> None:
        secret = self.outer / "secret.json"
        secret.write_text("[]")
        (self.root / "link.json").symlink_to(secret)
        (self.root / "away").symlink_to(self.outer)
        for name in ("link.json", "away/secret.json", "../secret.json", str(secret), "C:\\secret.json",
                     "page.html", "absent.json"):
            with self.subTest(name=name):
                self.manifest["tracks"] = {"ball": name}
                self.invalid("tracks.ball")
        (self.root / "real.json").write_text(json.dumps(rows(range(2), 0, 1)))
        (self.root / "inside.json").symlink_to(self.root / "real.json")
        self.manifest["tracks"] = {"ball": "inside.json"}
        self.assertIsNotNone(self.load().point("ball", 0))
        (self.root / "evidence.json").unlink()
        with self.assertRaisesRegex(ConfigError, "cannot be read"):
            evidence.load(self.project())
        (self.root / "evidence.json").symlink_to(secret)
        with self.assertRaisesRegex(ConfigError, "outside"):
            evidence.load(self.project())

    def test_tracks_resolve_beside_a_nested_manifest(self) -> None:
        nested = self.root / "data"
        nested.mkdir()
        (nested / "ball.json").write_text(json.dumps(rows(range(2), 0, 1)))
        self.manifest["tracks"] = {"ball": "ball.json"}
        (nested / "evidence.json").write_text(json.dumps(self.manifest))
        self.assertIsNotNone(evidence.load(self.project("data/evidence.json")).point("ball", 0))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe") and (
    (sys.platform == "darwin" and shutil.which("say")) or shutil.which("espeak-ng") or shutil.which("espeak")),
    "needs ffmpeg, ffprobe, and local say or espeak")
class SyntheticRally(unittest.TestCase):
    def test_fixture(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            create(Path(tmp))
            bundle = evidence.load(Project(tmp))
        self.assertEqual(bundle.players, ("a", "b"))
        self.assertEqual(bundle.cuts, (360,))
        self.assertEqual({k: e.actor for k, e in bundle.events.items()},
                         {"good-touch": "b", "first-contact": "a", "second-contact": "b",
                          "result": None, "hidden-touch": None})
        self.assertEqual(bundle.events["hidden-touch"].consequence, evidence.NEUTRAL["consequence"])
        for track, subject in (("ball", ""), ("flight", ""), ("players", "b"), ("subjects", "b")):
            self.assertIsNone(bundle.point(track, 470, subject))
            self.assertIsNotNone(bundle.point(track, 486, subject))
        self.assertIsNotNone(bundle.point("players", 470, "a"))
        self.assertEqual((bundle.path("ball", 215)[-1].frame, bundle.path("ball", 216)[0].frame), (215, 216))
        self.assertEqual(bundle.path("subjects", 359, "a")[-1].frame, 359)
        span = bundle.path("flight", 240)  # Uninterrupted flight between two contacts, with its apex.
        self.assertEqual((span[0].frame, span[-1].frame), (216, 263))
        self.assertGreater(max(o.point[2] for o in span), max(span[0].point[2], span[-1].point[2]))


if __name__ == "__main__":
    unittest.main()


class Homography(Job):
    """Optional per-frame court-to-image transform for footage overlays."""

    def h(self, t: int, scale: float = 2.0, **over: float) -> dict:
        row = dict(t=t, h11=scale, h12=0, h13=10 * scale, h21=0, h22=scale, h23=0, h31=0, h32=0, h33=scale)
        return {**row, **over}

    def test_normalised_and_never_missing(self) -> None:
        bundle = self.load(ball=rows(range(3), 0, 1), homography=[self.h(0), self.h(1)])
        self.assertEqual(bundle.point("homography", 0), (1.0, 0.0, 10.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0))
        self.assertNotIn("homography", self.load(ball=rows(range(3), 0, 1)).report()["missing"])

    def test_singular_or_non_finite_matrix_is_rejected(self) -> None:
        self.invalid("homography is not a finite invertible", homography=[self.h(0, h22=0)])
        self.invalid("homography", homography="t,h11,h12,h13,h21,h22,h23,h31,h32,h33\n0,1,0,0,0,1,0,0,0,nan\n")

    def test_withheld_with_unusable_calibration(self) -> None:
        self.manifest["calibration"] = [dict(start=0, end=10, quality="good"), dict(start=10, end=20, quality="poor")]
        bundle = self.load(homography=[self.h(t) for t in range(20)])
        self.assertIsNotNone(bundle.point("homography", 5))
        self.assertIsNone(bundle.point("homography", 15))
