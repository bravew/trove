"""End-to-end portrait coaching delivery: 60s CPU export, motion preview, QA and defect injection."""
from __future__ import annotations

import copy
import io
import json
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path

import numpy as np
import yaml

from playbreak import cli, fixture, media, mix, qa, render, shorts, voice
from playbreak.config import ConfigError, Project
from playbreak.views import ANALYSIS, FOOTAGE

BASE: Path
_TEMP: tempfile.TemporaryDirectory


def setUpModule() -> None:
    global BASE, _TEMP
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise unittest.SkipTest("FFmpeg and ffprobe are required")
    _TEMP = tempfile.TemporaryDirectory()
    BASE = Path(_TEMP.name) / "base"
    try:
        fixture.create(BASE)
    except ConfigError as exc:
        _TEMP.cleanup()
        raise unittest.SkipTest(f"no local speech engine: {exc}") from exc


def tearDownModule() -> None:
    _TEMP.cleanup()


def run_cli(*args: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(list(args))
    return code, out.getvalue(), err.getvalue()


def compact_job(dst: Path, *, venue_audio: bool = False) -> Path:
    """Copy the fixture and trim to a fast 5-segment (360-frame, 12s) 720x1280 portrait job."""
    shutil.copytree(BASE, dst)
    spec = yaml.safe_load((dst / "project.yaml").read_text(encoding="utf-8"))
    keep = {"outcome", "team", "player", "drill", "cue"}
    segs = [copy.deepcopy(s) for s in spec["segments"] if s["id"] in keep]
    # Include moving footage in outcome + player, animated drill, and held checklist close.
    segs[0].update(duration=3, src_start={"frame": 180}, speed=1)    # outcome (board, moving)
    segs[1].update(duration=2, freeze={"frame": 216})                # team (board)
    segs[2].update(duration=2, src_start={"frame": 190}, speed=0.5)  # player (detail, moving)
    segs[2].pop("freeze", None)
    segs[3].update(duration=2)                                       # drill (animated)
    segs[4].update(duration=3)                                       # cue (checklist, >= 3s)
    spec["output"].update(size="720x1280", quality="draft")
    spec["portrait"]["frames"] = 360
    # Slice each wav to the chosen prefix of words from the fixture speech files so audio and words stay exact.
    for seg in segs:
        sid = seg["id"]
        if sid == "outcome":
            continue  # Already fits inside 3s.
        words_path = dst / spec["voice"]["files"][sid]["words"]
        wav_path = dst / spec["voice"]["files"][sid]["audio"]
        raw_words = json.loads(words_path.read_text(encoding="utf-8"))
        chosen = raw_words[:3 if sid == "player" else 2]
        seg["vo"] = {"text": " ".join(w["w"] for w in chosen), "at": 0.2}
        end_s = chosen[-1]["t"] + chosen[-1]["d"] + 0.08
        trimmed = wav_path.with_name(f"{sid}_short.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(wav_path),
                        "-t", f"{end_s:.6f}", "-c:a", "pcm_s16le", str(trimmed)], check=True)
        trimmed.replace(wav_path)
        words_path.write_text(json.dumps(chosen, indent=2) + "\n", encoding="utf-8")
    spec["segments"] = segs
    if venue_audio:
        # Attach a distinct non-voice stereo tone bed to source.mp4 and refresh evidence sha256.
        src = dst / "source.mp4"
        with_audio = dst / "source_audio.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src),
                        "-f", "lavfi", "-i", "anoisesrc=d=11:c=pink:r=48000:a=0.18:seed=7",
                        "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
                        "-b:a", "128k", "-ar", "48000", "-ac", "2", "-shortest", str(with_audio)], check=True)
        with_audio.replace(src)
        ev_path = dst / "evidence.json"
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
        ev["source"]["sha256"] = voice.sha256(src)
        ev_path.write_text(json.dumps(ev, indent=2) + "\n", encoding="utf-8")
        spec["audio"] = {"whoosh": 0, "room_tone": 0, "live_bed": 0.35, "replay_bed": 0.35}
    (dst / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return dst


def failed_names(report: dict) -> set[str]:
    return {c["name"] for c in report["checks"] if not c["pass"]}


class SkewedPane:
    """Wraps a real Composer and skews one pane by +1 output frame to test skew detection."""

    def __init__(self, composer, frames, src, pane: str):
        self.composer, self.frames, self.src, self.pane = composer, frames, src, pane

    def draw(self, frame, native, size):
        good = np.asarray(self.composer.draw(frame, native, size)).copy()
        other = self.frames[min(len(self.frames) - 1, frame.index + 1)]
        shifted = np.asarray(self.composer.draw(other, self.src.frame(other.source), size))
        s = size[0] / 1080
        if self.pane == "upper":
            y = round(FOOTAGE[3] * s)
            good[:y] = shifted[:y]
        else:
            y = round(ANALYSIS[1] * s)
            good[y:] = shifted[y:]
        from PIL import Image
        return Image.fromarray(good)


class PortraitReleaseTest(unittest.TestCase):
    """Full 60-second CPU-only offline export (1080x1920, 30 fps, 1800 frames, 2,880,000 samples/ch)."""

    def test_full_minute_end_to_end_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "minute"
            shutil.copytree(BASE, root)

            code, out, err = run_cli("check", str(root))
            self.assertEqual(code, 0, err)
            self.assertTrue((root / "qa/preflight.json").is_file())

            code, out, err = run_cli("voice", str(root))
            self.assertEqual(code, 0, err)

            code, out, err = run_cli("preview", str(root))
            self.assertEqual(code, 0, err)
            for name in ("preview.jpg", "preview-reels.jpg", "preview-linkedin.jpg"):
                self.assertTrue((root / "build" / name).is_file(), name)

            code, out, err = run_cli("preview", str(root), "--motion", "--quality", "draft")
            self.assertEqual(code, 0, err)
            self.assertTrue((root / "build/preview.mp4").is_file())

            code, out, err = run_cli("build", str(root))
            self.assertEqual(code, 0, err)

            final = root / "build/final.mp4"
            srt = root / "build/final.srt"
            silent = root / "build/video-silent.mp4"
            self.assertTrue(final.is_file())
            self.assertTrue(srt.is_file())
            self.assertTrue(silent.is_file())

            manifest = json.loads((root / "build/manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["intermediate"]["role"], "intermediate")
            self.assertEqual(manifest["intermediate"]["path"], "build/video-silent.mp4")
            entry = manifest["final"]
            self.assertEqual(entry["status"], "complete")
            self.assertEqual(entry["kind"], "narrated final")
            self.assertEqual(entry["path"], "build/final.mp4")
            self.assertEqual(entry["intermediate"], "build/video-silent.mp4")
            self.assertEqual((entry["width"], entry["height"], entry["frames"]), (1080, 1920, 1800))
            self.assertEqual(entry["video_codec"], "h264")
            self.assertEqual(entry["audio"], {"codec": "aac", "sample_rate": 48000, "channels": 2})
            self.assertEqual(entry["captions"]["srt"], "build/final.srt")
            self.assertGreater(entry["captions"]["burned"], 0)
            self.assertEqual(entry["captions"]["embedded"], [])
            self.assertEqual(entry["review"], {"script": "approved", "visual": "pending",
                                               "listening": "pending", "device": "pending", "independent": "pending"})

            report = json.loads((root / "qa/report.json").read_text(encoding="utf-8"))
            self.assertTrue(report["numeric_pass"], [c for c in report["checks"] if not c["pass"]])
            self.assertEqual(report["video"]["frame_count"], 1800)
            self.assertEqual(report["audio"]["samples_per_channel"], 2_880_000)
            self.assertEqual(report["audio"]["reference"], "aligned_voice")
            self.assertAlmostEqual(report["audio"]["lufs"], -14.0, delta=2.0)
            self.assertLessEqual(report["audio"]["true_peak_dbtp"], -1.0)
            self.assertEqual(report["sync"]["skew_failures"], [])
            self.assertGreater(report["sync"]["motion_checks"]["upper"], 0)
            self.assertGreater(report["sync"]["motion_checks"]["lower"], 0)
            self.assertEqual(report["layout"]["unresolved"], 0)
            self.assertTrue(report["preview"]["ok"])
            self.assertEqual(set(report["masked_sheets"]), {"reels", "linkedin"})
            for sheet in (report["contact_sheet"], *report["masked_sheets"].values()):
                self.assertTrue(Path(sheet).is_file(), sheet)
            self.assertEqual([c["beat"] for c in report["coaching"]["checklist"]], ["team", "player", "drill", "cue"])
            self.assertEqual(report["review"], {"visual": "pending", "listening": "pending",
                                                "device": "pending", "independent": "pending"})

            # Independent check on the decoded MP4: animated drill moves, RGB patches stay accurate, checklist visible.
            frames = qa._decode_frames(final, [0, 1450, 1480, 1799], (1080, 1920), "none")
            moved = int((np.abs(frames[1480][990:1440].astype(int) - frames[1450][990:1440].astype(int)).max(axis=2) > 40).sum())
            self.assertGreater(moved, 500, "animated drill marker must move across frames")
            self.assertGreater(frames[1799][1000:1520].std(), 20.0, "closing checklist must render visibly")
            self.assertLessEqual(report["color"]["pixel_errors"].get("green", 0.0), 6.0)
            self.assertLessEqual(report["color"]["pixel_errors"].get("red", 0.0), 6.0)
            self.assertLessEqual(report["color"]["pixel_errors"].get("blue", 0.0), 6.0)

            # Failed rerun must preserve the prior valid export as .stale and mark failure in manifest.
            spec_path = root / "project.yaml"
            spec = yaml.safe_load(spec_path.read_text(encoding="utf-8"))
            spec["portrait"]["approved"] = False
            spec_path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
            code, _, err = run_cli("build", str(root))
            self.assertEqual(code, 1)
            self.assertIn("portrait.approved", err)
            self.assertFalse(final.exists())
            self.assertTrue((root / "build/final.stale.mp4").is_file())
            self.assertTrue((root / "build/final.stale.srt").is_file())
            failed = json.loads((root / "build/manifest.json").read_text(encoding="utf-8"))["final"]
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["stale"], ["build/final.stale.mp4", "build/final.stale.srt"])


class PortraitDefectTests(unittest.TestCase):
    """Every required defect must fail QA, while valid policies pass."""

    @classmethod
    def setUpClass(cls) -> None:
        cls._class_tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._class_tmp.cleanup)
        cls.built = compact_job(Path(cls._class_tmp.name) / "built")
        code, _, err = run_cli("build", str(cls.built))
        if code != 0:
            raise AssertionError(f"compact_job build failed: {err}")

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / "job"
        shutil.copytree(self.built, self.root)
        self.proj = Project(self.root)
        self.bundle = shorts.review(self.proj)
        self.short = shorts.prepare(self.proj, self.bundle, need_voice=True)

    def test_defect_one_frame_pane_skew(self) -> None:
        src = media.FrameSource(str(self.proj.source))
        self.addCleanup(src.close)
        for pane in ("lower", "upper"):
            with self.subTest(pane=pane):
                skewed_video = self.root / f"build/skew_{pane}.mp4"
                skewed_final = self.root / f"build/skew_{pane}_final.mp4"
                render.render(self.proj, self.short.plan.segments, size=(720, 1280), fps=30,
                              encoder="libx264", hwaccel="none", quality="draft", output=skewed_video,
                              plan=self.short.frames, pane=SkewedPane(self.short.composer, self.short.frames, src, pane))
                mix.mix(self.proj, self.short.plan.segments, video=skewed_video, output=skewed_final)
                skewed_final.with_suffix(".srt").write_text(self.short.plan.srt(), encoding="utf-8")
                report = qa.verify_portrait(self.short, skewed_final, size=(720, 1280), hwaccel="none")
                self.assertFalse(report["numeric_pass"])
                self.assertIn("pane_sync", failed_names(report))

    def test_defect_missing_voice_with_audible_venue_sound(self) -> None:
        multi_root = compact_job(Path(self.tmp.name) / "multi", venue_audio=True)
        code, _, err = run_cli("build", str(multi_root))
        self.assertEqual(code, 0, err)
        good_report = json.loads((multi_root / "qa/report.json").read_text(encoding="utf-8"))
        self.assertTrue(good_report["numeric_pass"])
        self.assertEqual(good_report["audio"]["reference"], "intended_mix")

        # Build a defective MP4 with audible venue sound mastered to -14 LUFS but NO voice.
        proj = Project(multi_root)
        short = shorts.prepare(proj, shorts.review(proj), need_voice=True)
        venue_only = multi_root / "build/venue_only.mp4"
        silent_segs = [replace(s, clips=[]) for s in short.plan.segments]
        mix.mix(proj, silent_segs, video=multi_root / "build/video-silent.mp4", output=venue_only)
        venue_only.with_suffix(".srt").write_text(short.plan.srt(), encoding="utf-8")
        bad_report = qa.verify_portrait(short, venue_only, size=(720, 1280), hwaccel="none")
        self.assertFalse(bad_report["numeric_pass"])
        self.assertIn("audio_mix_match", failed_names(bad_report))

    def test_defect_muted_channel(self) -> None:
        muted = self.root / "build/muted_right.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.root / "build/final.mp4"),
                        "-c:v", "copy", "-af", "pan=stereo|c0=c0|c1=0*c1",
                        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", str(muted)], check=True)
        muted.with_suffix(".srt").write_text(self.short.plan.srt(), encoding="utf-8")
        report = qa.verify_portrait(self.short, muted, size=(720, 1280), hwaccel="none")
        self.assertFalse(report["numeric_pass"])
        self.assertTrue({"stereo_channels", "active_speech", "audio_mix_match"} <= failed_names(report))

    def test_defect_bad_colour_conversion_and_metadata(self) -> None:
        # 1. Misconverted pixels (BT.601 matrix) while still claiming BT.709 metadata.
        bad_pixels = self.root / "build/bad_601.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.root / "build/final.mp4"),
                        "-vf", "scale=in_color_matrix=bt709:in_range=tv,format=rgb24,"
                               "scale=out_color_matrix=bt601:out_range=tv,format=yuv420p,"
                               "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                        "-c:v", "libx264", "-crf", "16", "-color_range", "tv", "-colorspace", "bt709",
                        "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "copy", str(bad_pixels)], check=True)
        bad_pixels.with_suffix(".srt").write_text(self.short.plan.srt(), encoding="utf-8")
        report = qa.verify_portrait(self.short, bad_pixels, size=(720, 1280), hwaccel="none")
        self.assertFalse(report["numeric_pass"])
        self.assertIn("color_pixels", failed_names(report))

        # 2. Bad colour metadata (BT.601 / smpte170m instead of BT.709).
        bad_meta = self.root / "build/bad_meta.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.root / "build/final.mp4"),
                        "-vf", "setparams=range=limited:color_primaries=smpte170m:color_trc=smpte170m:colorspace=smpte170m",
                        "-c:v", "libx264", "-crf", "16", "-c:a", "copy", str(bad_meta)], check=True)
        bad_meta.with_suffix(".srt").write_text(self.short.plan.srt(), encoding="utf-8")
        meta_report = qa.verify_portrait(self.short, bad_meta, size=(720, 1280), hwaccel="none")
        self.assertFalse(meta_report["numeric_pass"])
        self.assertIn("color_metadata", failed_names(meta_report))

    def test_defect_obscured_label_both_preflight_and_post_render(self) -> None:
        # Post-render: paint an opaque rectangle over the analysis header title box.
        obscured = self.root / "build/obscured.mp4"
        s = 720 / 1080
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(self.root / "build/final.mp4"),
                        "-vf", f"drawbox=x={round(60*s)}:y={round(885*s)}:w={round(450*s)}:h={round(80*s)}:color=red:t=fill,"
                               "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p,"
                               "setparams=range=limited:color_primaries=bt709:color_trc=bt709:colorspace=bt709",
                        "-c:v", "libx264", "-crf", "16", "-color_range", "tv", "-colorspace", "bt709",
                        "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "copy", str(obscured)], check=True)
        obscured.with_suffix(".srt").write_text(self.short.plan.srt(), encoding="utf-8")
        report = qa.verify_portrait(self.short, obscured, size=(720, 1280), hwaccel="none")
        self.assertFalse(report["numeric_pass"])
        self.assertIn("label_visibility", failed_names(report))

        # Pre-render: custom mask blocks the header -> check and build abort.
        mask = {"version": 2, "platforms": {"reels": {"safe": [0.05, 0.079, 0.88, 0.80],
                                                       "blocked": [[0.0, 0.46, 1.0, 0.52]]},
                                            "linkedin": {"safe": [0.04, 0.05, 0.96, 0.85], "blocked": []}}}
        (self.root / "bad_masks.yaml").write_text(yaml.safe_dump(mask), encoding="utf-8")
        spec = yaml.safe_load((self.root / "project.yaml").read_text(encoding="utf-8"))
        spec["portrait"]["masks"] = "bad_masks.yaml"
        (self.root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
        code, _, err = run_cli("check", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("unresolved layout", err)

    def test_defect_invalid_plan_stale_render_and_rejection_rename(self) -> None:
        # Landscape-only key rejected in preflight.
        bad = compact_job(Path(self.tmp.name) / "landscape_field")
        spec = yaml.safe_load((bad / "project.yaml").read_text(encoding="utf-8"))
        spec["segments"][0]["overlays"] = [{"type": "label", "text": "x"}]
        (bad / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
        code, _, err = run_cli("check", str(bad))
        self.assertEqual(code, 1)
        self.assertIn("landscape field", err)

        # Missing required speech aborts render and motion preview.
        no_vo = compact_job(Path(self.tmp.name) / "no_vo")
        for cmd in (("render", str(no_vo)), ("preview", str(no_vo), "--motion")):
            code, _, err = run_cli(*cmd)
            self.assertEqual(code, 1)
            self.assertIn("missing or stale", err)

        # Unresolved required source aborts check.
        no_src = compact_job(Path(self.tmp.name) / "no_src")
        (no_src / "source.mp4").unlink()
        code, _, err = run_cli("check", str(no_src))
        self.assertEqual(code, 1)

        # Stale silent render cannot be mixed after plan changes.
        spec = yaml.safe_load((self.root / "project.yaml").read_text(encoding="utf-8"))
        spec["segments"][-1]["instruction"] = "Call early and stay set."
        (self.root / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
        code, _, err = run_cli("mix", str(self.root))
        self.assertEqual(code, 1)
        self.assertIn("older plan", err)

        # QA rejection renames final + srt to .rejected and marks manifest status=rejected.
        bad_final = self.root / "build/final.stale.mp4"
        self.assertTrue(bad_final.is_file())
        # Restore valid project, record manifest for a muted final, then settle.
        valid = compact_job(Path(self.tmp.name) / "reject_me")
        self.assertEqual(run_cli("build", str(valid))[0], 0)
        final = valid / "build/final.mp4"
        muted = valid / "build/tmp_muted.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(final), "-c:v", "copy",
                        "-af", "pan=stereo|c0=c0|c1=0*c1", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
                        str(muted)], check=True)
        muted.replace(final)
        m = json.loads((valid / "build/manifest.json").read_text(encoding="utf-8"))
        m["final"]["sha256"] = voice.sha256(final)
        (valid / "build/manifest.json").write_text(json.dumps(m, indent=2) + "\n", encoding="utf-8")
        code, _, _ = run_cli("qa", str(valid))
        self.assertEqual(code, 1)
        self.assertFalse(final.exists())
        self.assertTrue((valid / "build/final.rejected.mp4").is_file())
        self.assertTrue((valid / "build/final.rejected.srt").is_file())
        after = json.loads((valid / "build/manifest.json").read_text(encoding="utf-8"))["final"]
        self.assertEqual(after["status"], "rejected")

    def test_valid_silent_ending_and_configurable_mastering_pass(self) -> None:
        held = compact_job(Path(self.tmp.name) / "silent_ending")
        spec = yaml.safe_load((held / "project.yaml").read_text(encoding="utf-8"))
        # Add 3 extra silent seconds onto the closing checklist hold and test custom mastering targets.
        spec["portrait"]["frames"] = 450
        spec["segments"][-1]["hold"] = True
        spec["audio"] = {"whoosh": 0, "room_tone": 0, "target_lufs": -16, "true_peak": -1.5}
        (held / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
        code, _, err = run_cli("build", str(held))
        self.assertEqual(code, 0, err)
        report = json.loads((held / "qa/report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["numeric_pass"], [c for c in report["checks"] if not c["pass"]])
        self.assertTrue(report["audio"]["silent_windows"], "trailing hold should be evaluated as silent windows")
        self.assertAlmostEqual(report["audio"]["lufs"], -16.0, delta=2.0)
        self.assertLessEqual(report["audio"]["true_peak_dbtp"], -1.5)

    def test_explicit_silent_diagnostic_passes_under_own_policy(self) -> None:
        diag = compact_job(Path(self.tmp.name) / "silent_diag")
        spec = yaml.safe_load((diag / "project.yaml").read_text(encoding="utf-8"))
        spec["delivery"] = {"narration": False}
        spec["portrait"]["approved"] = False  # Silent diagnostic needs no script approval.
        for seg in spec["segments"]:
            seg.pop("vo", None)
        (diag / "project.yaml").write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")

        # A silent diagnostic cannot claim build/final.mp4 or build/video-silent.mp4.
        for bad_out in ("build/final.mp4", "build/video-silent.mp4"):
            code, _, _ = run_cli("build", str(diag), "--output", bad_out)
            self.assertEqual(code, 1)

        code, _, err = run_cli("build", str(diag))
        self.assertEqual(code, 0, err)
        self.assertFalse((diag / "build/final.mp4").exists())
        self.assertTrue((diag / "build/diagnostic-silent.mp4").is_file())
        manifest = json.loads((diag / "build/manifest.json").read_text(encoding="utf-8"))["final"]
        self.assertEqual(manifest["status"], "diagnostic")
        self.assertEqual(manifest["kind"], "silent diagnostic")
        self.assertEqual(manifest["captions"], {"burned": 0, "srt": None, "embedded": []})
        report = json.loads((diag / "qa/report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["numeric_pass"], [c for c in report["checks"] if not c["pass"]])
        self.assertEqual(report["audio"]["policy"], "silent_diagnostic")

    def test_nonfinite_helpers_reject_nan_and_inf(self) -> None:
        a = np.array([1.0, float("nan"), 0.5], dtype=np.float32)
        b = np.array([1.0, 0.2, 0.5], dtype=np.float32)
        self.assertIsNone(qa._corr(a, b))
        self.assertIsNone(qa._corr(np.zeros(10, np.float32), np.zeros(10, np.float32)))
        self.assertIsNone(qa._number("-inf"))
        self.assertIsNone(qa._number("nan"))


if __name__ == "__main__":
    unittest.main()
