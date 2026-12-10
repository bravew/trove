"""Kokoro backend against a fake sherpa-onnx and placeholder assets; no model, runtime or network."""
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy  # noqa: F401  (load before patch.dict, which would otherwise unload it again)

from playbreak import kokoro
from playbreak.config import ConfigError
from playbreak.kokoro import SPEAKERS, Kokoro


class RuntimeReportTests(unittest.TestCase):
    def test_only_supported_installed_runtimes_are_ready(self):
        def installed(version):
            def lookup(name):
                if version is None:
                    raise kokoro.metadata.PackageNotFoundError(name)
                return version
            return patch.object(kokoro.metadata, "version", side_effect=lookup)
        for version, ready in [("1.13.8", True), ("1.12.15", True), ("2.0.4", False), ("1.12.14", False), (None, False)]:
            with self.subTest(version=version), installed(version):
                self.assertIs(kokoro.runtime_ready(), ready)

ASSETS = ["model.int8.onnx", "tokens.txt", "lexicon-us-en.txt", "lexicon-zh.txt", "phone-zh.fst",
          "date-zh.fst", "number-zh.fst", "espeak-ng-data/phontab", "espeak-ng-data/phonindex",
          "espeak-ng-data/phondata", "espeak-ng-data/intonations"]
VOICES_BYTES = 53_790_720


def fake_sherpa(version="1.13.8", speakers=103, samples=(0.0, 0.5, -2.0), valid=True, error=None):
    calls = SimpleNamespace(configs=[], generated=[])

    class Config(SimpleNamespace):
        def validate(self):
            return valid

    class Engine:
        num_speakers = speakers

        def __init__(self, config):
            if error:
                raise RuntimeError(error)
            calls.configs.append(config)

        def generate(self, text, sid, speed):
            calls.generated.append((text, sid, speed))
            return SimpleNamespace(samples=list(samples), sample_rate=24000)

    module = SimpleNamespace(version=version, OfflineTts=Engine, OfflineTtsConfig=Config,
                             OfflineTtsModelConfig=SimpleNamespace, OfflineTtsKokoroModelConfig=SimpleNamespace)
    return module, calls


class KokoroTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.model = self.root / "local model"
        (self.model / "espeak-ng-data").mkdir(parents=True)
        for name in ASSETS:
            (self.model / name).write_bytes(b"x")
        with (self.model / "voices.bin").open("wb") as fh:
            fh.truncate(VOICES_BYTES)  # sparse: only the size is checked
        self.out = self.root / "speech.wav"

    def engine(self, **kwargs):
        module, calls = fake_sherpa(**kwargs)
        patcher = patch.dict(sys.modules, {"sherpa_onnx": module})
        patcher.start()
        self.addCleanup(patcher.stop)
        return Kokoro(self.model, "cpu"), calls

    def test_writes_clipped_mono_wav_with_cpu_provider(self):
        engine, calls = self.engine()
        engine.write("Great dig by Nguyen, 25 to 23.", {}, self.out)
        with wave.open(str(self.out)) as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()),
                             (1, 2, 24000, 3))
            self.assertEqual(wav.readframes(3)[4:], (-32767).to_bytes(2, "little", signed=True))
        config = calls.configs[0]
        self.assertEqual((config.model.provider, config.rule_fsts), ("cpu", ""))
        self.assertEqual(config.model.kokoro.model, str(self.model / "model.int8.onnx"))
        self.assertEqual(calls.generated[0][1:], (SPEAKERS["af_maple"], 1.0))

    def test_chinese_uses_rules_and_engines_are_reused(self):
        engine, calls = self.engine()
        for text in ("漂亮的扣球！", "比分25比23", "Nice block."):
            engine.write(text, {}, self.out)
        self.assertEqual(len(calls.configs), 2)
        self.assertIn("number-zh.fst", calls.configs[0].rule_fsts)
        self.assertEqual([sid for _, sid, _ in calls.generated], [3, 3, 0])

    def test_role_selects_speaker_and_speed(self):
        engine, calls = self.engine()
        engine.write("Point.", {"kokoro_voice": "zm_100", "kokoro_speed": 1.2, "rate": "+16%"}, self.out)
        engine.write("Point.", {"kokoro_voice": 58}, self.out)
        self.assertEqual([c[1:] for c in calls.generated], [(102, 1.2), (58, 1.0)])

    def test_speaker_table_matches_release_ranges(self):
        self.assertEqual(len(SPEAKERS), 103)
        self.assertEqual([SPEAKERS[n] for n in ("bf_vale", "zf_001", "zf_099", "zm_009", "zm_100")],
                         [2, 3, 57, 58, 102])

    def test_bad_input_leaves_existing_output_alone(self):
        engine, calls = self.engine()
        self.out.write_bytes(b"old")
        for text, role in (("  ", {}), ("ナイス", {}), ("Hi", {"kokoro_voice": "zm_001"}),
                           ("Hi", {"kokoro_voice": 103}), ("Hi", {"kokoro_voice": True}),
                           ("Hi", {"kokoro_speed": "+16%"}), ("Hi", {"kokoro_speed": 3})):
            with self.subTest(text=text, role=role), self.assertRaises(ConfigError):
                engine.write(text, role, self.out)
        self.assertEqual((self.out.read_bytes(), calls.generated), (b"old", []))

    def test_silent_or_non_finite_audio_is_an_error(self):
        for samples in ((), (0.0, 0.0), (float("nan"),)):
            with self.subTest(samples=samples):
                engine, _ = self.engine(samples=samples)
                with self.assertRaisesRegex(ConfigError, "no usable audio"):
                    engine.write("Point.", {}, self.out)
                self.assertFalse(self.out.exists())

    def test_load_failures_are_config_errors(self):
        for kwargs, message in (({"error": "bad onnx"}, "bad onnx"), ({"valid": False}, "rejected"),
                                ({"speakers": 53}, "53 speakers")):
            with self.subTest(message=message):
                engine, _ = self.engine(**kwargs)
                with self.assertRaisesRegex(ConfigError, message):
                    engine.write("Point.", {}, self.out)

    def test_gpu_devices_are_rejected_without_fallback(self):
        for device in ("cuda", "metal", "auto"):
            with self.subTest(device=device), self.assertRaisesRegex(ConfigError, "CPU only"):
                Kokoro(self.model, device)

    def test_missing_runtime_or_unsupported_version(self):
        with patch.dict(sys.modules, {"sherpa_onnx": None}), self.assertRaisesRegex(ConfigError, "<2"):
            Kokoro(self.model, "cpu")
        for version in ("2.0.4", "1.12.14", ""):
            with self.subTest(version=version), self.assertRaisesRegex(ConfigError, "found"):
                self.engine(version=version)

    def test_incomplete_or_wrong_release_assets(self):
        (self.model / "voices.bin").write_bytes(b"v1.0")
        with self.assertRaisesRegex(ConfigError, "v1.1 release"):
            Kokoro(self.model, "cpu")
        (self.model / "espeak-ng-data" / "phontab").unlink()
        with self.assertRaisesRegex(ConfigError, "espeak-ng-data/phontab"):
            Kokoro(self.model, "cpu")
        with self.assertRaisesRegex(ConfigError, "folder not found"):
            Kokoro(self.root / "absent", "cpu")


if __name__ == "__main__":
    unittest.main()
