"""How stage.render picks its H.264 encoder. Offline, with drawn frames. Needs no GPU.

A libx264 option set stands in for the hardware encoder wherever a test needs one that works.
"""

import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
import warnings
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[3] / "skills/media/trove-cinetic-studio/scripts"
sys.path.insert(0, str(SCRIPTS))
import picture_encoder
import stage

W, H, FPS = 320, 180, 30
CPU = ("-c:v", "libx264", "-threads", "4", "-preset", "fast", "-crf", "15")
STAND_IN = ("-c:v", "libx264", "-preset", "ultrafast", "-crf", "12", "-bf", "0")


def choose(encoder="auto", crf=15):
    return picture_encoder.options(encoder, W, H, FPS, crf, 4)


def machine(faults, names=picture_encoder.OTHER):
    """A computer where each named encoder gives this fault. "" means that it works."""
    return mock.patch.multiple(
        picture_encoder,
        HARDWARE=names,
        _built=lambda: set(faults),
        _fault=lambda test, *_: faults[test[1]],
    )


@contextmanager
def stand_in(options=STAND_IN):
    """A computer whose only hardware encoder is really libx264 with other settings."""
    with mock.patch.multiple(
        picture_encoder,
        HARDWARE=("h264_nvenc",),
        _built=lambda: {"h264_nvenc"},
        _variants=lambda *_: [options],
    ):
        yield


def scene(t, i):
    """A moving block above ten bars that spell the frame number in binary."""
    image = np.full((H, W, 3), (30, 40, 60), "u1")
    image[40:90, (5 * i) % 250 : (5 * i) % 250 + 60] = (235, 200, 40)
    for bit in range(10):
        image[-40:, bit * 32 : (bit + 1) * 32] = 235 if i >> bit & 1 else 16
    return image


def numbers(movie):
    raw = subprocess.check_output(
        ["ffmpeg", "-v", "error", "-i", str(movie), "-fps_mode", "passthrough"]
        + ["-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"]
    )
    frames = np.frombuffer(raw, "u1").reshape(-1, H, W)
    return [sum(1 << b for b in range(10) if f[-20, b * 32 + 16] > 125) for f in frames]


def video(movie):
    fields = "codec_name,pix_fmt,field_order,color_range,color_space,color_transfer,color_primaries"
    report = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=" + fields]
        + ["-of", "json", str(movie)]
    )
    return json.loads(report)["streams"][0]


class Choice(unittest.TestCase):
    def test_each_platform_tries_its_own_encoders(self):
        for platform, expected in (
            ("darwin", ("h264_videotoolbox",)),
            ("win32", ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf")),
        ):
            spec = importlib.util.spec_from_file_location("fresh", SCRIPTS / "picture_encoder.py")
            fresh = importlib.util.module_from_spec(spec)
            with mock.patch.object(sys, "platform", platform):
                spec.loader.exec_module(fresh)
            self.assertEqual(fresh.HARDWARE, expected)

    def test_the_first_encoder_that_works_wins(self):
        with machine({"h264_nvenc": "no driver", "h264_qsv": "", "h264_amf": "", "h264_mf": ""}):
            self.assertEqual(choose()[:2], ("-c:v", "h264_qsv"))

    def test_an_intel_mac_gets_a_bitrate(self):
        def fault(test, *_):
            return "needs Apple silicon" if "-q:v" in test else ""

        with machine({"h264_videotoolbox": ""}, picture_encoder.MAC):
            with mock.patch.object(picture_encoder, "_fault", fault):
                self.assertIn("-b:v", choose("h264_videotoolbox"))
            self.assertIn("-q:v", choose("h264_videotoolbox"))

    def test_auto_falls_back_with_every_reason(self):
        with machine({"h264_nvenc": "no driver", "h264_qsv": "no device", "h264_amf": "no DLL"}):
            with self.assertWarns(UserWarning) as caught:
                self.assertEqual(choose(), CPU)
        for part in ("h264_nvenc: no driver", "h264_qsv: no device", "h264_amf: no DLL"):
            self.assertIn(part, str(caught.warning))
        self.assertIn("h264_mf: not in this FFmpeg build", str(caught.warning))

    def test_large_films_default_to_balanced_hevc(self):
        works = {name: "" for name in picture_encoder.HEVC_OTHER}
        with machine(works, picture_encoder.HEVC_OTHER):
            with mock.patch.object(picture_encoder, "HEVC", picture_encoder.HEVC_OTHER):
                chosen = picture_encoder.options("auto", 3840, 2160, 30, 15, 4)
        self.assertEqual(chosen[:2], ("-c:v", "hevc_nvenc"))
        self.assertEqual(chosen[chosen.index("-b:v") + 1], "20M")
        self.assertEqual(chosen[chosen.index("-tag:v") + 1], "hvc1")
        self.assertIn("hevc_metadata=", chosen[-1])

    def test_the_default_is_balanced_h264_and_a_chosen_crf_is_constant_quality(self):
        with machine({"h264_nvenc": ""}):
            default = choose()
            chosen = choose(crf=18)
            named = choose("h264_nvenc")
            compact = picture_encoder.options("h264_nvenc", 1920, 1080, 30, 15, 4, profile="compact")
        self.assertEqual(default[default.index("-b:v") + 1], "2M")
        self.assertNotIn("-cq", default)
        self.assertEqual(chosen[chosen.index("-cq") + 1], "18")
        self.assertEqual(named[named.index("-cq") + 1], "15")
        self.assertEqual(compact[compact.index("-b:v") + 1], "9M")

    def test_1080p_and_a_chosen_crf_stay_h264(self):
        with machine({"h264_nvenc": ""}):
            for width, height, crf in ((1920, 1080, 15), (1080, 1920, 15), (3840, 2160, 18)):
                chosen = picture_encoder.options("auto", width, height, 30, crf, 4)
                self.assertEqual(chosen[1], "h264_nvenc", (width, height, crf))

    def test_a_large_film_without_hevc_warns_and_uses_h264(self):
        with machine({"h264_nvenc": ""}), mock.patch.object(picture_encoder, "HEVC", ("hevc_nvenc",)):
            with self.assertWarnsRegex(UserWarning, "larger files"):
                chosen = picture_encoder.options("auto", 3840, 2160, 30, 15, 4)
        self.assertEqual(chosen[1], "h264_nvenc")

    def test_a_named_encoder_never_falls_back(self):
        with machine({"h264_nvenc": "no driver", "h264_qsv": ""}):
            with self.assertRaisesRegex(RuntimeError, "h264_nvenc: no driver"):
                choose("h264_nvenc")
            self.assertEqual(choose("h264_qsv")[1], "h264_qsv")
        with self.assertRaises(ValueError):
            choose("h265")

    def test_libx264_keeps_upstream_settings_and_skips_the_test(self):
        with mock.patch.object(picture_encoder, "_built", side_effect=AssertionError):
            self.assertEqual(choose("libx264"), CPU)
            # crf 0 asks for a lossless picture, so auto stays on libx264 as well.
            self.assertEqual(choose("auto", 0), (*CPU[:-1], "0"))

    def test_low_quality_requests_are_not_mistaken_for_a_broken_encoder(self):
        tested = []
        with machine({"h264_nvenc": ""}):
            with mock.patch.object(
                picture_encoder, "_fault", lambda test, *_: tested.append(test) or ""
            ):
                chosen = choose(crf=40)
        self.assertEqual(tested, picture_encoder._variants("h264_nvenc", W, H, FPS, 15))
        self.assertEqual([chosen], picture_encoder._variants("h264_nvenc", W, H, FPS, 40))

    def test_quality_follows_crf_within_each_encoders_range(self):
        for name, flag, low, high, better in (
            ("h264_videotoolbox", "-q:v", 1, 100, 1),
            ("h264_nvenc", "-cq", 1, 51, -1),
            ("h264_qsv", "-global_quality", 1, 51, -1),
            ("h264_amf", "-qp_i", 1, 51, -1),
            ("h264_mf", "-quality", 1, 100, 1),
        ):
            levels = []
            for crf in (1, 8, 15, 23, 30, 51):
                options = picture_encoder._variants(name, W, H, FPS, crf)[0]
                levels.append(int(options[options.index(flag) + 1]))
            with self.subTest(name):
                self.assertTrue(all(low <= x <= high for x in levels), levels)
                self.assertEqual(levels, sorted(levels, reverse=better > 0))
                self.assertGreater(len(set(levels)), 3)


class TestEncode(unittest.TestCase):
    def fault(self, *options):
        return picture_encoder._fault(("-c:v", "libx264", *options), W, H, FPS)

    def test_accepts_an_intact_picture(self):
        self.assertEqual(self.fault("-crf", "15"), "")

    def test_rejects_damaged_lost_and_resized_frames(self):
        self.assertIn("damaged", self.fault("-qp", "51"))
        self.assertIn("lost", self.fault("-r", "15"))
        self.assertIn("resized", self.fault("-s", "160x90"))

    def test_reports_what_ffmpeg_said(self):
        self.assertRegex(self.fault("-nope", "1"), r"^[^\[].*nope")

    def test_a_failed_encode_is_a_fault_even_when_its_first_line_is_blank(self):
        # An empty answer would mean that the encoder works.
        for said, reason in (
            (b"\n[h264_nvenc @ 0x1] No capable devices found\n", "No capable devices found"),
            (b"[h264_nvenc @ 0x1] \nOut of memory\n", "Out of memory"),
            (b"\n", "no message"),
        ):
            failed = subprocess.CompletedProcess("ffmpeg", 1, b"", said)
            run = mock.patch.object(picture_encoder.sp, "run", return_value=failed)
            with self.subTest(said), run:
                self.assertEqual(self.fault("-metadata", f"case={said}"), reason)

    def test_a_hung_driver_is_a_fault(self):
        hang = subprocess.TimeoutExpired("ffmpeg", 60)
        with mock.patch.object(picture_encoder.sp, "run", side_effect=hang):
            self.assertIn("60 seconds", self.fault("-crf", "16"))


class Render(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="picture encoder ")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def render(self, name, frames=63, **options):
        movie = self.folder / name
        report = stage.render(scene, movie, frames / FPS, width=W, height=H, fps=FPS, **options)
        return movie, report

    def test_the_default_render_is_exact_on_this_computer(self):
        with warnings.catch_warnings():
            # A computer without a hardware encoder warns here and uses libx264.
            warnings.simplefilter("ignore", UserWarning)
            movie, _ = self.render("default.mp4")
        self.assertEqual(numbers(movie), list(range(63)))
        self.assertEqual(
            video(movie),
            {
                "codec_name": "h264",
                "pix_fmt": "yuv420p",
                "field_order": "progressive",
                "color_range": "tv",
                "color_space": "bt709",
                "color_transfer": "bt709",
                "color_primaries": "bt709",
            },
        )

    def test_resumed_parts_never_mix_encoders(self):
        saved = {"cache": self.folder / "parts", "inputs": __file__, "chunk": 30}
        with stand_in():
            first, report = self.render("first.mp4", **saved)
            self.assertEqual([how for *_, how in report], ["rendered"] * 3)
            again, report = self.render("again.mp4", **saved)
            self.assertEqual([how for *_, how in report], ["reused"] * 3)
        # The driver stops working between two runs that both ask for "auto".
        with machine({}), self.assertWarns(UserWarning):
            cpu, report = self.render("cpu.mp4", **saved)
        self.assertEqual([how for *_, how in report], ["rendered"] * 3)
        _, report = self.render("named.mp4", encoder="libx264", **saved)
        self.assertEqual([how for *_, how in report], ["reused"] * 3)
        self.assertEqual(first.read_bytes(), again.read_bytes())
        self.assertNotEqual(first.read_bytes(), cpu.read_bytes())
        for movie in (first, cpu):
            self.assertEqual(numbers(movie), list(range(63)))

    def test_joining_refuses_a_part_from_another_encoder(self):
        saved = {"cache": self.folder / "parts", "inputs": __file__, "chunk": 30}
        with stand_in():
            self.render("first.mp4", **saved)
            old = next((self.folder / "parts").glob("*/30-60-*.mp4"))
            other, _ = self.render("other.mp4", encoder="libx264", start=30, stop=60)
            digest = hashlib.sha256(other.read_bytes()).hexdigest()
            other.rename(old.with_name(f"30-60-{digest}.mp4"))
            old.unlink()
            with self.assertRaisesRegex(RuntimeError, "different video headers"):
                self.render("mixed.mp4", **saved)
        self.assertFalse((self.folder / "mixed.mp4").exists())


if __name__ == "__main__":
    unittest.main()
