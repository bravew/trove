"""Portrait coaching planner, takes, captions, names and mix on the synthetic supplied-take job."""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import yaml

from playbreak import coaching, fixture, media, mix, voice
from playbreak.config import ConfigError, Project
from playbreak.portrait import Event, sample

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
    voice.generate(Project(BASE))


def tearDownModule() -> None:
    _TEMP.cleanup()


def segment(spec: dict, sid: str) -> dict:
    return next(s for s in spec["segments"] if s["id"] == sid)


def squash(texts) -> str:
    return "".join("".join(t.split()) for t in texts)


def pcm(path: Path) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype="<f4").reshape(-1, 2)


class Job(unittest.TestCase):
    """Each test works on its own copy of the voiced job, which also moves every file path."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "moved"
        shutil.copytree(BASE, self.root)

    def project(self, change=None, *, speak: bool = False) -> Project:
        if change:  # Each change starts from the fixture's own project file.
            path = self.root / "project.yaml"
            spec = yaml.safe_load((BASE / "project.yaml").read_text(encoding="utf-8"))
            change(spec)
            path.write_text(yaml.safe_dump(spec, sort_keys=False, allow_unicode=True), encoding="utf-8")
        proj = Project(self.root)
        if speak:
            voice.generate(proj)
        return proj

    def plan(self, proj: Project | None = None, **kwargs) -> coaching.Plan:
        proj = proj or self.project()
        return coaching.plan(proj, media.probe(str(proj.source)).fps, **kwargs)

    def fails(self, pattern: str, change=None, *, speak: bool = False) -> None:
        with self.assertRaisesRegex(ConfigError, pattern):
            self.plan(self.project(change, speak=speak))


class BudgetTest(Job):
    def test_broadcast_duration_follows_all_segments_without_padding_or_dropping(self):
        def programme(spec):
            spec["output"].update(layout="horizontal", presentation="broadcast", size="1920x1080")
            spec["portrait"].pop("frames")
            next(s for s in spec["segments"] if not s.get("beat"))["optional"] = True
            spec["segments"][-1]["duration"] += 3.0
        proj = self.project(programme)
        plan = self.plan(proj)
        self.assertEqual(proj.portrait.frames, 0)
        self.assertEqual(len(plan.segments), len(proj.spec["segments"]))
        self.assertEqual(plan.dropped, [])
        self.assertEqual(plan.timing["held_frames"], 0)
        self.assertEqual(plan.timing["frames"], round(sum(s.dur for s in plan.segments) * 30))
        self.assertEqual(plan.timing["samples"], sample(plan.timing["frames"], proj.portrait.fps))

    def test_supplied_takes_fit_exact_frames_samples_and_close(self):
        proj = self.project()
        plan = self.plan(proj)
        report = json.loads(json.dumps(plan.report()))
        self.assertEqual((report["timing"]["frames"], report["timing"]["samples"]), (1800, 2_880_000))
        self.assertEqual(sum(round(s.dur * 30) for s in plan.segments), 1800)
        self.assertEqual({c["timing"] for c in report["timing"]["clips"]}, {"supplied"})
        self.assertEqual([c["beat"] for c in report["checklist"]], ["team", "player", "drill", "cue"])
        self.assertEqual({c["kind"] for c in report["checklist"]}, {"recommendation"})
        self.assertEqual((report["checklist"][2]["reps"], report["checklist"][2]["target"]), (10, 8))
        self.assertEqual(report["observation"]["kind"], "observation")
        self.assertEqual(report["names"]["spoken_mentions"], 1)
        self.assertTrue(report["names"]["human_review"])
        self.assertEqual(report["dropped"], [])
        wav = self.root / "qa" / "premix.wav"
        mix.premix(proj, plan.segments, 60.0, wav)
        audio = pcm(wav)
        self.assertEqual(audio.shape, (2_880_000, 2))
        for row in report["timing"]["clips"]:
            self.assertGreater(np.abs(audio[row["start_sample"]:row["end_sample"]]).max(), 0.01, row["id"])

    def test_script_captions_and_srt_hold_the_same_words(self):
        plan = self.plan()
        script = squash(row["text"] for row in plan.script)
        self.assertEqual(squash(c.text for c in plan.captions), script)
        blocks = plan.srt().strip().split("\n\n")
        self.assertEqual(squash(b.split("\n", 2)[2] for b in blocks), script)
        self.assertEqual(squash(w for c in plan.captions for _, _, w in c.words), script)
        self.assertEqual(sum("Sam" in c.text for c in plan.captions), 1)
        for before, after in zip(plan.captions, plan.captions[1:]):
            self.assertLessEqual(before.end, after.start)
        for cue in plan.captions:
            self.assertTrue(0 <= cue.start < cue.end <= 1800)
            start, end, word = cue.words[0]
            self.assertEqual(cue.active(start), word)
            self.assertEqual(cue.active(cue.start - 1), "")
        self.assertRegex(blocks[0], r"^1\n00:00:00,\d{3} --> 00:00:0\d,\d{3}\n")

    def test_missing_word_timing_gives_phrase_captions(self):
        def drop(spec):
            for entry in spec["voice"]["files"].values():
                del entry["words"]

        plan = self.plan(self.project(drop, speak=True))
        self.assertEqual({c["timing"] for c in plan.timing["clips"]}, {"estimated"})
        self.assertTrue(all(c.words == () and c.active(c.start) == "" for c in plan.captions))
        self.assertEqual(squash(c.text for c in plan.captions), squash(r["text"] for r in plan.script))

    def test_supplied_words_must_spell_the_script(self):
        path = self.root / "speech" / "success.json"
        words = json.loads(path.read_text(encoding="utf-8"))
        words[0]["w"] = "Jo"
        path.write_text(json.dumps(words), encoding="utf-8")
        voice.generate(self.project())
        self.fails("do not spell the script")

    def test_overlong_required_speech_reports_the_deficit(self):
        def shorten(spec):
            segment(spec, "team")["duration"] = 2
            segment(spec, "cue")["duration"] = 10

        self.fails(r"'team' by \d+\.\d\ds; deficit .*Shorten the script", shorten)

    def test_required_segments_over_budget_report_the_deficit(self):
        self.fails(r"deficit 60 frames \(2\.00s\)\. Shorten", lambda s: s["portrait"].update(frames=1740))

    def test_overlapping_speech_is_rejected(self):
        def add(spec):
            spec["voice"]["files"]["success.1"] = dict(spec["voice"]["files"]["success"])
            segment(spec, "success")["duration"] = 4
            segment(spec, "outcome")["duration"] = 2.5
            segment(spec, "slow")["duration"] = 8.5
            segment(spec, "success")["calls"] = [{"text": segment(spec, "success")["vo"]["text"], "at": 1}]

        self.fails("'success' and 'success.1' overlap", add, speak=True)

    def test_optional_segments_follow_priority_and_holds_keep_the_duration(self):
        def change(spec):
            spec["portrait"]["frames"] = 1650
            segment(spec, "slow").update(optional=True, priority=1)
            segment(spec, "detail").update(optional=True, priority=2)

        # The only mention sits in the higher-priority optional segment, which is kept.
        plan = self.plan(self.project(change))
        self.assertEqual([d["id"] for d in plan.dropped], ["slow"])
        self.assertEqual(plan.dropped[0]["over_frames"], 150)
        self.assertIn("detail", [s.id for s in plan.segments])
        self.assertNotIn("Slow it down", " ".join(c.text for c in plan.captions) + plan.srt())
        self.assertNotIn("slow", [r["segment"] for r in plan.script])
        self.assertEqual((plan.timing["held_frames"], plan.timing["segments"][-1]["end"]), (120, 1650))
        self.assertEqual(round(plan.segments[-1].dur * 30), 300)

    def test_unfilled_budget_needs_a_declared_hold(self):
        self.fails("add 30 frames", lambda s: s["portrait"].update(frames=1830))

        def hold(spec):
            spec["portrait"]["frames"] = 1830
            segment(spec, "freeze")["hold"] = True

        plan = self.plan(self.project(hold))
        self.assertEqual((plan.timing["held_frames"], plan.timing["segments"][-1]["end"]), (30, 1830))

    def test_fractional_rate_uses_absolute_boundaries(self):
        def change(spec):
            spec["output"]["fps"] = "30000/1001"
            spec["portrait"]["frames"] = 1798

        proj = self.project(change)
        plan = self.plan(proj)
        fps = Fraction(30000, 1001)
        rows = plan.timing["segments"]
        self.assertEqual(rows[-1]["end"], 1798)
        for row in rows:
            self.assertEqual((row["start_sample"], row["end_sample"]), (sample(row["start"], fps), sample(row["end"], fps)))
        self.assertEqual([r["end"] for r in rows[:-1]], [r["start"] for r in rows[1:]])
        wav = self.root / "qa" / "premix.wav"
        mix.premix(proj, plan.segments, sample(1798, fps) / 48000, wav)
        self.assertEqual(len(pcm(wav)), sample(1798, fps))


class StaleTakeTest(Job):
    def test_moved_job_is_current(self):
        self.assertEqual(self.plan().timing["held_frames"], 0)

    def test_changed_script_is_stale(self):
        self.fails("missing or stale", lambda s: segment(s, "team")["vo"].update(text="Call sooner."))

    def test_changed_role_setting_is_stale(self):
        self.fails("missing or stale", lambda s: s["voice"].update(roles={"analyst": {"rate": "+1%"}}))

    def test_changed_supplied_audio_is_stale(self):
        shutil.copyfile(self.root / "speech" / "cue.wav", self.root / "speech" / "team.wav")
        self.fails("'team' missing or stale")

    def test_replaced_generated_audio_is_stale(self):
        shutil.copyfile(self.root / "vo" / "cue.mp3", self.root / "vo" / "team.mp3")
        self.fails("'team' missing or stale")
        # A preview may still be planned, without trusting the replaced take's timing.
        preview = self.plan(need_voice=False)
        self.assertEqual({c["id"]: c["timing"] for c in preview.timing["clips"]}["team"], "estimated")
        voice.generate(self.project())
        self.plan()


class NameTest(Job):
    def event(self, actor: str | None = "a", review: str = "confirmed") -> dict[str, Event]:
        spec = self.project().spec
        ids = {s["event"] for s in spec["segments"]}
        return {i: Event(i, "p", 1, (0, 10), 1, "seen", actor, review, "result", "") for i in ids}

    def rejects(self, pattern: str, change) -> None:
        proj = self.project(change)
        with self.assertRaisesRegex(ConfigError, pattern):
            coaching.validate_names(proj, self.event())

    def test_forbidden_alias_in_narration_labels_and_strings(self):
        other = "other than the focus"
        self.rejects(other, lambda s: segment(s, "slow")["vo"].update(text="Jo moves late."))
        self.rejects(other, lambda s: segment(s, "slow")["vo"].update(text="ＪＯ's late."))
        self.rejects(other, lambda s: segment(s, "team").update(instruction="Cover for jo."))
        self.rejects(other, lambda s: s.update(strings={"analysis": "JO STUDY"}))
        self.fails(other, lambda s: segment(s, "player").update(instruction="Watch Jo."))

    def test_alias_boundaries_and_localized_names(self):
        proj = self.project(lambda s: segment(s, "team").update(instruction="Join early and enjoy it."))
        coaching.validate_names(proj, self.event())

        def localized(spec):
            spec["portrait"]["names"] = {"a": ["小林"], "b": ["Mary Jane", "王伟"]}
            segment(spec, "team")["instruction"] = "王伟补位"

        self.rejects("other than the focus", localized)

        def hyphenated(spec):
            localized(spec)
            segment(spec, "team")["instruction"] = "Help Mary-Jane."

        self.rejects("other than the focus", hyphenated)

    def test_spoken_mentions_are_limited_and_captions_do_not_count(self):
        coaching.validate_names(self.project(), self.event())
        self.assertEqual(self.plan().names["spoken_mentions"], 1)
        self.rejects("2 times; portrait.mentions allows 1",
                     lambda s: segment(s, "player")["vo"].update(text="Sam, get set."))

    def test_named_observation_needs_a_confirmed_matching_actor(self):
        proj = self.project()
        for actor, review in (("b", "confirmed"), (None, "uncertain"), ("a", "uncertain")):
            with self.assertRaisesRegex(ConfigError, "not a confirmed action"):
                coaching.validate_names(proj, self.event(actor, review))
        with self.assertRaisesRegex(ConfigError, "unknown reviewed event"):
            coaching.validate_names(proj, {})


class VoiceAndMixTest(Job):
    def test_reporter_style_is_a_portrait_default_under_user_choices(self):
        proj = self.project()
        self.assertEqual(voice.role_settings(proj, "analyst")["say_rate"], 205)
        custom = self.project(lambda s: s["voice"].update(roles={"analyst": {"say_rate": 150}}))
        self.assertEqual(voice.role_settings(custom, "analyst")["say_rate"], 150)
        self.assertEqual(voice.role_settings(custom, "analyst")["rate"], "+18%")
        landscape = SimpleNamespace(portrait=None, voice={"roles": {"analyst": {"rate": "+10%"}}})
        self.assertEqual(voice.role_settings(landscape, "analyst"), {"rate": "+10%"})

    def test_mastering_defaults_follow_the_profile(self):
        portrait = mix.audio_settings(self.project())
        self.assertEqual((portrait["target_lufs"], portrait["true_peak"], portrait["aac_headroom"]), (-14, -1, 1))
        custom = self.project(lambda s: s["audio"].update(target_lufs=-15))
        self.assertEqual(mix.audio_settings(custom)["target_lufs"], -15)
        theme = {"audio": {"target_lufs": -16, "true_peak": -1.5}}
        landscape = mix.audio_settings(SimpleNamespace(theme=theme, spec={}))
        self.assertEqual((landscape["target_lufs"], landscape["true_peak"], landscape["aac_headroom"]), (-16, -1.5, 0))

    def test_mastered_file_meets_loudness_peak_and_duration(self):
        proj = self.project()
        plan = self.plan(proj)
        video = self.root / "build" / "video-silent.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=s=72x128:r=30", "-frames:v",
                        "1800", "-c:v", "libx264", "-preset", "ultrafast", str(video)], check=True)
        out = mix.mix(proj, plan.segments)
        levels = mix.loudness("ffmpeg", out, -14, -1)
        self.assertAlmostEqual(float(levels["input_i"]), -14, delta=1)
        self.assertLessEqual(float(levels["input_tp"]), -1)
        self.assertEqual(len(pcm(out)), 2_880_000)

    def test_silent_diagnostic_has_no_speech_and_digital_silence(self):
        def silence(spec):
            spec["delivery"] = {"narration": False}
            for seg in spec["segments"]:
                del seg["vo"]

        proj = self.project(silence)
        plan = self.plan(proj)
        self.assertEqual((plan.captions, plan.script, plan.srt()), ([], [], ""))
        wav = self.root / "qa" / "premix.wav"
        mix.premix(proj, plan.segments, 60.0, wav)
        audio = pcm(wav)
        self.assertEqual(audio.shape, (2_880_000, 2))
        self.assertFalse(np.any(audio))


if __name__ == "__main__":
    unittest.main()
