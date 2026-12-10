"""MLX CustomVoice against fake mlx modules: local loading, WAV output and failure paths."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from playbreak import mlx_voice
from playbreak.config import ConfigError


class MlxVoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.model = Path(tmp.name)
        (self.model / 'speech_tokenizer').mkdir()
        (self.model / 'speech_tokenizer/config.json').write_text('{}')
        (self.model / 'model.safetensors').write_bytes(b'w')
        (self.model / 'speech_tokenizer/model.safetensors').write_bytes(b'w')
        self.configure('custom_voice')
        self.mx = MagicMock()
        self.mx.metal.is_available.return_value = True
        self.mx.default_device.return_value = self.mx.gpu
        self.tts = MagicMock()
        self.speak([0.5, -0.5])
        self.hub_offline_at_import = []
        for patcher in (patch.dict(os.environ, {}), patch.object(mlx_voice, 'supported_host', return_value=True),
                        patch.object(mlx_voice, 'import_module', side_effect=self.fake_import)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop('HF_HUB_OFFLINE', None)

    def fake_import(self, name: str):
        self.hub_offline_at_import.append(os.environ.get('HF_HUB_OFFLINE'))
        return self.mx if name == 'mlx.core' else self.tts

    def configure(self, tts_model_type: str) -> None:
        (self.model / 'config.json').write_text(
            json.dumps({'model_type': 'qwen3_tts', 'tts_model_type': tts_model_type}))

    def speak(self, samples: list[float]) -> None:
        self.tts.load_model.return_value.generate_custom_voice.return_value = [
            SimpleNamespace(audio=samples, sample_rate=24000)]

    def test_loads_local_snapshot_with_hub_downloads_disabled(self) -> None:
        mlx_voice.CustomVoice(self.model, 'metal')
        self.tts.load_model.assert_called_once_with(str(self.model))
        self.assertEqual(set(self.hub_offline_at_import), {'1'})

    def test_writes_wav_with_language_preset_speaker(self) -> None:
        engine = mlx_voice.CustomVoice(self.model, 'metal')
        generate = self.tts.load_model.return_value.generate_custom_voice
        for language, expected in [('en', ('English', 'Ryan')), ('zh-CN', ('Chinese', 'Vivian'))]:
            engine.write('text', {}, self.model / 'out.wav', language)
            generate.assert_called_with(text='text', language=expected[0], speaker=expected[1])
        with wave.open(str(self.model / 'out.wav'), 'rb') as wav:
            self.assertEqual((wav.getnchannels(), wav.getframerate(), wav.getnframes()), (1, 24000, 2))

    def test_silent_output_is_an_error(self) -> None:
        self.speak([0.0, 0.0])
        engine = mlx_voice.CustomVoice(self.model, 'metal')
        with self.assertRaisesRegex(ConfigError, 'audible'):
            engine.write('text', {}, self.model / 'out.wav', 'en')
        self.assertFalse((self.model / 'out.wav').exists())

    def test_wrong_model_type_and_missing_gpu_are_rejected(self) -> None:
        self.mx.metal.is_available.return_value = False
        with self.assertRaisesRegex(ConfigError, 'Metal GPU'):
            mlx_voice.CustomVoice(self.model, 'metal')
        self.configure('base')
        with self.assertRaisesRegex(ConfigError, 'CustomVoice'):
            mlx_voice.CustomVoice(self.model, 'metal')
        self.tts.load_model.assert_not_called()
