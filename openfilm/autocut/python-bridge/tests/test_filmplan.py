"""Plan building on synthetic footage.

Run from the repository root:
PYTHONPATH=openfilm/autocut/python-bridge uv run --frozen --project skills/media/trove-auto-cut/scripts \
    python -m unittest discover -s openfilm/autocut/python-bridge/tests
"""
from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from roughcut import color_math
from roughcut.common import Job, RoughCutError, write_json
from roughcut.timeline import empty_timeline
from trove_openfilm import audio, filmplan, media

REPO = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(REPO / "tests/python/trove-auto-cut"))

from fixture_builder import build_fixture

CLOCK_OFFSET = 1.041711  # what a camcorder's first .MTS timestamp looks like


def ffmpeg(*args: str) -> bytes:
    done = subprocess.run(["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args], capture_output=True, check=True)
    return done.stdout


def make_mts(path: Path) -> None:
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=10",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=10",
           "-c:v", "libx264", "-preset", "ultrafast", "-g", "12", "-pix_fmt", "yuv420p", "-c:a", "ac3",
           "-output_ts_offset", str(CLOCK_OFFSET), "-f", "mpegts", str(path))


def frame(path: Path, seconds: float) -> bytes:
    """The frame shown ``seconds`` into a file, found by timestamp.

    Not with ``-ss``: on a raw .MTS that seeks to a later keyframe and returns the wrong picture.
    """
    return ffmpeg("-i", str(path), "-vf", f"trim=start={seconds}", "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-")


def make_project(root: Path) -> SimpleNamespace:
    """An OpenFilm project holding the shared fixture job, with one clip as camera .MTS."""
    built = build_fixture(root)
    media_root = built["media_root"]
    make_mts(media_root / "00000.MTS")
    media = copy.deepcopy(built["media_doc"])
    next(entry for entry in media["files"] if entry["id"] == "m_25")["path"] = "00000.MTS"
    job = Job(built["job_dir"])
    write_json(job.job_file, {"schema": 1, "media_root": str(media_root)})
    write_json(job.media_file, media)
    write_json(job.timeline_file, built["timeline"])
    return SimpleNamespace(root=root.resolve(), job=job, media_root=media_root, timeline=built["timeline"])


class FilmPlanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.project = make_project(Path(cls.tmp.name))
        cls.before = cls.originals()
        cls.plan = filmplan.build_plan(cls.project.job, cls.project.root)

    @classmethod
    def originals(cls) -> dict[str, str]:
        return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in cls.project.media_root.iterdir()}

    def clips(self, role: str) -> list[dict]:
        return self.clips_of(self.plan, role)

    @staticmethod
    def clips_of(plan: dict, role: str) -> list[dict]:
        return [clip for track in plan["tracks"] if track["role"] == role for clip in track["clips"]]

    def test_every_picture_is_placed_at_its_time(self) -> None:
        items = {item["id"]: item for item in self.project.timeline["tracks"][0]["items"] if item["type"] != "title"}
        clips = {clip["id"]: clip for clip in self.clips("main")}
        self.assertEqual(clips.keys(), items.keys())
        rate = 30000 / 1001
        # A dissolve is centred on the cut: the incoming clip's head covers the first half and
        # its main piece starts after the second, while the outgoing clip runs on to cover it.
        dissolves = {item["id"]: item["transition"]["frames"] for item in items.values()
                     if (item.get("transition") or {}).get("kind") == "dissolve"}
        def after(item_id: str) -> int:
            length = dissolves.get(item_id, 0)
            return length - length // 2
        order = list(items)
        for index, (item_id, item) in enumerate(items.items()):
            clip = clips[item_id]
            tail = after(order[index + 1]) if index + 1 < len(order) and order[index + 1] in dissolves else 0
            self.assertAlmostEqual(clip["at"], (item["at"] + after(item_id)) / rate, places=3)
            self.assertAlmostEqual(clip["time"][1] - clip["time"][0], (item["frames"] - after(item_id) + tail) / rate, places=3)
            self.assertTrue((self.project.root / clip["src"]).is_file(), clip["src"])

    def test_mts_copy_shows_the_same_frames_at_the_same_seconds(self) -> None:
        clip = next(clip for clip in self.clips("main") if clip["id"] == "s002")
        self.assertTrue(clip["src"].endswith(".mp4"))
        self.assertEqual(clip["time"][0], 2.0)
        copied = self.project.root / clip["src"]
        for seconds in (0.0, clip["time"][0], 5.0, 9.0):
            # The picture is stream-copied, so an aligned frame is identical and a shifted one is not.
            self.assertEqual(frame(copied, seconds), frame(self.project.media_root / "00000.MTS", seconds), seconds)
        self.assertNotEqual(frame(copied, 2.0), frame(copied, 2.04))

    def test_originals_are_untouched_and_a_second_build_adds_nothing(self) -> None:
        assets = self.project.root / "assets/trove-autocut"
        files = {path: path.stat().st_mtime_ns for path in assets.rglob("*")}
        again = filmplan.build_plan(self.project.job, self.project.root)
        self.assertEqual(again, self.plan)
        self.assertEqual({path: path.stat().st_mtime_ns for path in assets.rglob("*")}, files)
        self.assertEqual(self.originals(), self.before)

    def test_overlays_sit_above_the_main_track(self) -> None:
        roles = [track["role"] for track in self.plan["tracks"]]
        self.assertLess(roles.index("overlay"), roles.index("main"))
        self.assertEqual([clip["id"] for clip in self.clips("overlay")], ["b001", "b002"])

    def test_broll_is_silent(self) -> None:
        volumes = [clip["volume"] for clip in self.clips("overlay") if "volume" in clip]
        self.assertTrue(volumes)
        self.assertEqual(set(volumes), {0})

    def test_camera_sound_is_lowered_where_the_music_leads(self) -> None:
        def build_audio(tracks: list[dict], ctx: SimpleNamespace) -> dict:
            ctx.camera_curve = audio._CameraCurve(np.full(20_000, 0.125), [])
            return {}

        with mock.patch("trove_openfilm.audio.build_audio", build_audio):
            plan = filmplan.build_plan(self.project.job, self.project.root)
        lowered = {clip["id"]: next((override["volume"] for override in clip.get("overrides", []) if "volume" in override), None)
                   for track in plan["tracks"] if track["role"] == "main" for clip in track["clips"]}
        self.assertEqual(lowered["s001"], [[1.0, 0.125], [4.003, 0.125]])
        # Clips that also cross-fade their own sound keep both curves multiplied together.
        self.assertTrue(all(0 <= gain <= 0.125 for clip_id, points in lowered.items() if points and clip_id != "s001"
                            for _, gain in points))

    def test_titles_are_topmost_and_include_main_track_cards(self) -> None:
        given = []

        def build_titles(items: list[dict], ctx: SimpleNamespace) -> list[dict]:
            given.extend(item["id"] for item in items)
            return [{"id": item["id"], "src": "title.html", "at": float(item["at"] / ctx.rate), "time": [0, 1]} for item in items]

        def build_main_track(items: list[dict], ctx: SimpleNamespace) -> dict:
            return {"main": filmplan.straight(items, ctx), "heads": [{"id": "s003-h", "src": "a.mp4", "at": 5.0, "time": [0, 1]}]}

        with mock.patch.dict(sys.modules, {
            "trove_openfilm.titles": SimpleNamespace(build_titles=build_titles),
            "trove_openfilm.picture": SimpleNamespace(build_main_track=build_main_track),
        }):
            plan = filmplan.build_plan(self.project.job, self.project.root)
        self.assertEqual(given, ["t001"])
        self.assertEqual([track["role"] for track in plan["tracks"]][:4], ["titles", "overlay", "heads", "main"])

    def test_a_failing_builder_falls_back_and_says_so(self) -> None:
        def broken(items: list[dict], ctx: SimpleNamespace) -> dict:
            ctx.keyframe_dict["half--scale"] = "0% { scale: 1 }"
            raise ValueError("no picture today")

        with mock.patch.dict(sys.modules, {"trove_openfilm.picture": SimpleNamespace(build_main_track=broken)}):
            plan = filmplan.build_plan(self.project.job, self.project.root)
        self.assertEqual(plan["keyframes"], {})
        self.assertIn("picture: no picture today", plan["notes"])
        self.assertIn("Straight cuts only: no dissolves, photo moves or colour grading.", plan["notes"])
        self.assertEqual(self.clips_of(plan, "heads"), [])
        self.assertEqual([clip["id"] for clip in self.clips_of(plan, "main")],
                         [clip["id"] for clip in self.clips("main")])

    def test_every_track_carries_the_revision(self) -> None:
        for track in self.plan["tracks"]:
            self.assertEqual(track["attrs"], {"data-autocut-revision": "3", "data-trove-role": track["role"]})

    def test_command_writes_the_plan_and_prints_where(self) -> None:
        done = subprocess.run([sys.executable, "-m", "trove_openfilm.build", "--job", str(self.project.job.directory),
                               "--project", str(self.project.root)], capture_output=True, text=True, check=True)
        path = Path(json.loads(done.stdout)["path"])
        self.assertEqual(path, self.project.job.directory / "openfilm/plan.json")
        self.assertEqual(json.loads(path.read_text()), json.loads(json.dumps(self.plan)))


class ProjectPlanTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.job = Job(self.root / 'job')
        self.job.directory.mkdir()
        write_json(self.job.job_file, {'schema': 1, 'media_root': str(self.root)})
        (self.root / 'shot.mp4').touch()
        write_json(self.job.media_file, {'schema': 1, 'files': [
            {'id': 'm', 'kind': 'video', 'path': 'shot.mp4', 'rate': '30/1', 'duration': '6/1'},
        ]})
        self.timeline = empty_timeline('30/1', [320, 180])
        self.items = self.timeline['tracks'][0]['items']
        self.shot = {'id': 'shot', 'media': 'm', 'type': 'clip', 'at': 0, 'frames': 90, 'in': '0/1'}

    def context(self) -> SimpleNamespace:
        write_json(self.job.timeline_file, self.timeline)
        ctx = filmplan.context(self.job, self.root)
        ctx.make_playable = lambda entry, item: entry['path']
        return ctx

    def test_refuse_to_hide_original_media_from_ingest(self) -> None:
        assets = self.root / 'assets/trove-autocut'
        assets.mkdir(parents=True)
        (assets / 'original.mov').touch()
        with self.assertRaisesRegex(RoughCutError, 'trove-autocut'):
            self.context()
        self.assertFalse((assets / '.trove-openfilm-output').exists())

    def test_percent_escaped_names_get_url_safe_copies(self) -> None:
        source = self.root / 'take%23one.jpg'
        source.write_bytes(b'original')
        relative = media.make_playable({'path': source.name}, {'type': 'photo'}, self.context())
        self.assertNotIn('%', relative)
        self.assertEqual((self.root / relative).read_bytes(), b'original')

    def test_adjacent_map_and_picture_share_ntsc_boundaries(self) -> None:
        self.timeline['rate'] = '30000/1001'
        self.items.extend([{**self.shot, 'id': 'route', 'type': 'map', 'frames': 3},
                           {**self.shot, 'at': 3, 'frames': 2},
                           {**self.shot, 'at': 5, 'id': 'back', 'type': 'map', 'frames': 3}])
        clips = FilmPlanTest.clips_of(filmplan.assemble(self.context()), 'main')
        self.assertEqual([c['id'] for c in clips], ['route', 'shot', 'back'])
        for left, right in pairwise(clips):
            self.assertAlmostEqual(left['at'] + left['time'][1] - left['time'][0], right['at'])

    def test_overlay_title_sets_duration_even_without_pictures(self) -> None:
        title = {'id': 't', 'type': 'title', 'text': 'Fin', 'at': 90, 'frames': 30}
        self.timeline['tracks'].append({'id': 'V2', 'kind': 'video', 'role': 'overlay', 'items': [title]})
        self.assertEqual(filmplan.assemble(self.context())['durationSeconds'], 4)
        self.items.append(self.shot)
        self.assertEqual(filmplan.assemble(self.context())['durationSeconds'], 4)

    def test_subtitles_keep_identity_across_insertions_repeated_shots_and_moves(self) -> None:
        self.items.extend([self.shot, {**self.shot, 'id': 'replay', 'at': 90}])
        path = self.job.directory / 'subtitles.json'
        line = {'media': 'm', 'in': '1/1', 'out': '2/1', 'text': 'Later'}
        write_json(path, {'schema': 1, 'lines': [line]})
        clips = FilmPlanTest.clips_of(filmplan.assemble(self.context()), 'titles')
        self.assertEqual([c['at'] for c in clips], [1, 4])
        ids = [c['id'] for c in clips]
        self.assertNotEqual(*ids)
        self.items[1]['at'] = 120
        earlier = {**line, 'in': '0/1', 'out': '1/1', 'text': 'Earlier'}
        write_json(path, {'schema': 1, 'lines': [earlier, line]})
        updated = FilmPlanTest.clips_of(filmplan.assemble(self.context()), 'titles')
        self.assertEqual([c['id'] for c in updated if c['overrides'][0]['text'] == 'Later'], ids)
        self.assertEqual(len({c['id'] for c in updated}), 4)
        write_json(path, {'schema': 1, 'show': False, 'lines': [line]})
        self.assertFalse(FilmPlanTest.clips_of(filmplan.assemble(self.context()), 'titles'))

    def test_duplicate_clip_ids_across_tracks_are_rejected(self) -> None:
        self.items.append(self.shot)
        duplicate = {'id': 'shot', 'at': 0, 'time': [0, 1], 'src': 'song.mp3'}
        with (
            mock.patch.object(audio, 'build_audio', return_value={'music': [duplicate]}),
            self.assertRaisesRegex(RoughCutError, 'shot'),
        ):
            filmplan.assemble(self.context())


class HdrTest(unittest.TestCase):
    def test_hdr_footage_becomes_rec709_like_troves_own_film(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            job = Job(root / "autocut")
            job.directory.mkdir()
            write_json(job.job_file, {"schema": 1, "media_root": str(root)})
            # 75 % HLG grey is HDR reference white; left alone it would show as a dull 0.75.
            ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=25:d=1", "-vf",
                   "format=yuv420p10le,geq=lum=721:cb=512:cr=512,setparams=color_primaries=bt2020:color_trc=arib-std-b67:colorspace=bt2020nc",
                   "-c:v", "libx265", "-x265-params", "log-level=none:colorprim=bt2020:transfer=arib-std-b67:colormatrix=bt2020nc",
                   "-tag:v", "hvc1", str(root / "phone.mov"))
            assets = root / "assets/trove-autocut"
            assets.mkdir(parents=True)
            ctx = SimpleNamespace(job=job, project_root=root, asset_dir=assets, assets_written=[], probes={},
                                  rel_to_film=lambda path: Path(path).relative_to(root).as_posix())
            src = root / media.make_playable({"path": "phone.mov", "kind": "video"}, {"type": "clip"}, ctx)
            shown = media.probe(src)[0]
            self.assertEqual((shown["codec_name"], shown["pix_fmt"], shown["color_transfer"]), ("h264", "yuv420p", "bt709"))
            expected = 255 * float(color_math.hlg_to_rec709(np.full((1, 3), 0.75))[0, 1])
            self.assertAlmostEqual(np.frombuffer(frame(src, 0.4), np.uint8).mean(), expected, delta=4)


class TrackTest(unittest.TestCase):
    @staticmethod
    def clip(clip_id: str, at: float, length: float) -> dict:
        return {"id": clip_id, "at": at, "time": [0, length]}

    def test_overlapping_overlays_get_their_own_track(self) -> None:
        tracks: list[dict] = []
        filmplan.add_tracks(tracks, "B-roll", "overlay", [self.clip("a", 0, 4), self.clip("b", 2, 4), self.clip("c", 4, 1)])
        self.assertEqual([[clip["id"] for clip in track["clips"]] for track in tracks], [["a", "c"], ["b"]])

    def test_overlapping_main_clips_are_refused(self) -> None:
        with self.assertRaises(RoughCutError):
            filmplan.add_tracks([], "V1", "main", [self.clip("a", 0, 4), self.clip("b", 2, 4)])


if __name__ == "__main__":
    unittest.main()
