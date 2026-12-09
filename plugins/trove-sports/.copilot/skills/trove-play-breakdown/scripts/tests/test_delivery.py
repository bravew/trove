"""Reject incomplete default exports before synthesis or a long render."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

from playbreak.cli import main
from playbreak.config import ConfigError, Project
from playbreak.render import Renderer
from playbreak.timeline import build, clips_of


class DeliveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.spec = {
            "source": "match.mp4", "sport": "volleyball",
            "segments": [
                {"id": "live", "type": "live", "duration": 6,
                 "calls": [{"at": 0.2, "role": "pbp", "text": "The rally is on."}]},
                {"id": "contact", "type": "breakdown", "freeze": 4,
                 "vo": {"role": "analyst", "text": "Watch the final contact."}},
            ],
        }

    def write_project(self) -> None:
        (self.root / "project.yaml").write_text(yaml.safe_dump(self.spec), encoding="utf-8")

    def rejected_before_voice(self, message: str) -> None:
        self.write_project()
        errors = io.StringIO()
        with patch("playbreak.cli.voice.generate", side_effect=ConfigError("TTS called before delivery validation")) as voice:
            with redirect_stderr(errors):
                code = main(["build", str(self.root)])
        self.assertEqual(code, 1)
        self.assertIn(message, errors.getvalue())
        voice.assert_not_called()

    def test_silent_default_project_cannot_build_as_finished_breakdown(self) -> None:
        for seg in self.spec["segments"]:
            seg.pop("calls", None)
            seg.pop("vo", None)
        self.rejected_before_voice("narration")

    def test_each_live_and_analysis_segment_needs_commentary(self) -> None:
        self.spec["segments"][1].pop("vo")
        self.rejected_before_voice("contact")
        self.spec["segments"][1].pop("type")  # timeline defaults omitted type to breakdown
        self.rejected_before_voice("contact")

    def test_muted_global_narration_is_rejected_in_project_and_theme(self) -> None:
        self.spec["audio"] = {"vo_gain": 0}
        self.rejected_before_voice("audible narration")
        self.spec.pop("audio")
        self.spec["theme_overrides"] = {"audio": {"vo_gain": 0}}
        self.rejected_before_voice("audible narration")

    def test_gain_that_rounds_to_zero_in_the_mixer_is_not_audible(self) -> None:
        self.spec["audio"] = {"vo_gain": 0.0001}
        self.spec["segments"][0]["calls"][0]["gain"] = 0.001
        self.spec["segments"][1]["vo"]["gain"] = 0.001
        self.rejected_before_voice("audible narration")

    def test_each_required_segment_needs_a_positive_effective_gain_clip(self) -> None:
        self.spec["segments"][1]["vo"]["gain"] = 0
        self.rejected_before_voice("contact")
        self.spec["segments"][1]["vo"]["gain"] = 1
        self.spec["segments"][0]["calls"][0]["gain"] = 0
        self.rejected_before_voice("live")
        self.spec["segments"][0]["calls"].append(
            {"at": 3, "role": "pbp", "text": "A second call.", "gain": 0.5})
        self.spec["audio"] = {"vo_gain": 0.25}
        self.write_project()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 0)

    def test_muted_narration_is_allowed_for_an_explicit_diagnostic(self) -> None:
        self.spec["delivery"] = {"narration": False}
        self.spec["audio"] = {"vo_gain": 0}
        self.write_project()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 0)

    def test_player_trail_heads_do_not_require_disabling_ball_safeguards(self) -> None:
        (self.root / "tracks").mkdir()
        (self.root / "tracks/player.json").write_text(
            '{"kind":"player","points":{"0":[0,0],"1":[10,5]}}', encoding="utf-8")
        self.spec["segments"][1]["overlays"] = [
            {"type": "trail", "target": "player", "head": False},
            {"type": "trail", "target": "player", "head": True},
        ]
        self.write_project()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 0)

    def test_raw_ball_trail_cannot_build_without_fitting(self) -> None:
        (self.root / "tracks").mkdir()
        (self.root / "tracks/ball.json").write_text(
            '{"kind":"ball","points":{"0":[0,0],"1":[10,5]}}', encoding="utf-8")
        self.spec["segments"][1]["overlays"] = [{"type": "trail", "target": "ball"}]
        self.rejected_before_voice("fit")

    def test_moving_dot_is_not_the_default_ball_trail(self) -> None:
        self.spec["segments"][1]["overlays"] = [{"type": "ball", "target": "ball"}]
        self.rejected_before_voice("type: trail")

    def test_fitted_narrated_project_passes_without_contacting_tts(self) -> None:
        (self.root / "tracks").mkdir()
        (self.root / "tracks/ball.json").write_text(
            '{"kind":"ball","points":{"0":[0,0],"1":[10,5]}}', encoding="utf-8")
        (self.root / "tracks/ball.fit.json").write_text(json.dumps({"flights": [
            {"from": 0, "to": 1, "x": [0, 10], "y": [0, 5]}]}), encoding="utf-8")
        for key in ("target", "track", "position", "pos"):
            self.spec["segments"][1]["overlays"] = [{"type": "trail", key: {"track": "ball"}, "head": False}]
            self.write_project()
            with patch("playbreak.cli.voice.generate") as voice, redirect_stdout(io.StringIO()):
                self.assertEqual(main(["check", str(self.root)]), 0)
            voice.assert_not_called()

    def test_hidden_or_diagram_dot_cannot_bypass_default(self) -> None:
        self.spec["segments"][1]["overlays"] = [{"type": "trail", "target": "ball", "tail": False}]
        self.rejected_before_voice("tail: false")
        self.spec["segments"][1].pop("overlays")
        self.spec["segments"][1]["diagram"] = {"overlays": [{"type": "ball", "target": "ball"}]}
        self.rejected_before_voice("type: trail")

    def test_player_trails_do_not_require_ballistic_fits(self) -> None:
        (self.root / "tracks").mkdir()
        (self.root / "tracks/player.json").write_text(
            '{"kind":"player","points":{"0":[0,0],"1":[10,5]}}', encoding="utf-8")
        self.spec["segments"][1]["overlays"] = [{"type": "trail", "track": "player"}]
        self.write_project()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 0)

    def test_malformed_segments_and_overlays_report_configuration_errors(self) -> None:
        self.spec["segments"][1]["overlays"] = ["ring"]
        self.rejected_before_voice("overlays must contain mappings")
        self.spec["segments"] = ["not a segment"]
        self.rejected_before_voice("segments must be a list of mappings")

    def test_explicit_raw_silent_diagnostic_can_pass(self) -> None:
        self.spec["delivery"] = {"narration": False, "fitted_trails": False}
        for seg in self.spec["segments"]:
            seg.pop("calls", None)
            seg.pop("vo", None)
        self.spec["segments"][1]["overlays"] = [{"type": "ball", "target": "ball"}]
        self.write_project()
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 0)

    def test_mix_and_qa_cannot_bypass_narration_requirement(self) -> None:
        for seg in self.spec["segments"]:
            seg.pop("calls", None)
            seg.pop("vo", None)
        self.write_project()
        for command in ("render", "mix", "qa"):
            errors = io.StringIO()
            with redirect_stderr(errors):
                self.assertEqual(main([command, str(self.root)]), 1)
            self.assertIn("narration", errors.getvalue())

    def test_delivery_flags_must_be_yaml_booleans(self) -> None:
        self.spec["delivery"] = {"narration": "false"}
        self.rejected_before_voice("must be true or false")

    def test_init_keeps_the_whole_clip_but_marks_it_as_draft(self) -> None:
        with patch("playbreak.cli.media.probe", return_value=SimpleNamespace(duration=24)):
            with redirect_stdout(io.StringIO()):
                self.assertEqual(main(["init", str(self.root), "--source", "match.mp4"]), 0)
        proj = Project(self.root)
        self.assertEqual(proj.spec["segments"][1]["duration"], 24)
        self.assertTrue(proj.spec["delivery"]["narration"])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 1)

    def test_full_round_example_resolves_every_voice_and_overlay_cue(self) -> None:
        example = Path(__file__).resolve().parents[2] / "references/examples/volleyball-rally.yaml"
        self.spec = yaml.safe_load(example.read_text(encoding="utf-8"))
        self.write_project()
        proj = Project(self.root)
        segments = build(proj, 60, need_voice=False)
        renderer = Renderer.__new__(Renderer)
        renderer.proj = proj
        for seg in segments:
            renderer._overlays(seg)  # validate all @word/source cues against the authored narration
            if seg.type in ("live", "breakdown"):
                self.assertTrue(clips_of(seg.spec, seg.id))
        ids = [seg.id for seg in segments]
        self.assertLess(ids.index("early_flight"), ids.index("dig"))
        self.assertLess(ids.index("contact"), ids.index("result"))
        contact = next(seg for seg in segments if seg.id == "contact")
        self.assertIn("THIRD", contact.spec["chapter"]["title"])
        self.assertEqual(contact.src_at(0), 32.4)
        self.assertEqual(next(seg for seg in segments if seg.id == "live").src_at(36), 36)
        names = {op["target"] for seg in self.spec["segments"]
                 for op in seg.get("overlays", []) if op["type"] == "trail"}
        for name in names:
            proj.path("tracks", f"{name}.json").write_text(
                '{"kind":"ball","points":{"0":[0,0],"1":[10,5]}}', encoding="utf-8")
            proj.path("tracks", f"{name}.fit.json").write_text(json.dumps({"flights": [
                {"from": 0, "to": 1, "x": [0, 10], "y": [0, 5]}]}), encoding="utf-8")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(main(["check", str(self.root)]), 0)


if __name__ == "__main__":
    unittest.main()
