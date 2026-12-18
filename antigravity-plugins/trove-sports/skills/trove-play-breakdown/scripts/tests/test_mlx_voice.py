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

    def test_instruct_seed_temperature_and_trim_silence(self) -> None:
        self.speak([0.0] * 2400 + [0.4, -0.4] * 120 + [0.0] * 2400)
        engine = mlx_voice.CustomVoice(self.model, 'metal')
        generate = self.tts.load_model.return_value.generate_custom_voice
        role = {'speaker': 'Ryan', 'instruct': 'Fast sports reporter', 'temperature': 0.72, 'seed': 42,
                'max_tokens': 320, 'trim_silence': True}
        out = self.model / 'trimmed.wav'
        engine.write('Watch Yifei!', role, out, 'en')
        self.mx.random.seed.assert_called_once_with(42)
        generate.assert_called_with(text='Watch Yifei!', speaker='Ryan', language='English',
                                    instruct='Fast sports reporter', temperature=0.72, max_tokens=320)
        with wave.open(str(out), 'rb') as wav:
            self.assertLess(wav.getnframes(), 5040)
            self.assertGreater(wav.getnframes(), 240)

    def test_pronounce_and_local_whisper_alignment_map_to_script(self) -> None:
        from playbreak import voice
        self.assertEqual(voice.apply_pronounce('Watch Yifei set the ball.', {'Yifei': 'Yee-fay'}),
                         'Watch Yee-fay set the ball.')
        script = 'Watch Yifei and back-left cover!'
        asr = [('Watch', 0.10, 0.35), ('Yee', 0.36, 0.52), ('fay', 0.53, 0.70),
               ('and', 0.72, 0.85), ('back', 0.86, 1.05), ('left', 1.06, 1.25), ('cover', 1.26, 1.55)]
        aligned = voice._align_words_to_script(script, asr, 1.70, {'Yifei': 'Yee-fay'})
        self.assertIsNotNone(aligned)
        self.assertEqual([w['w'] for w in aligned], ['Watch', 'Yifei', 'and', 'back-left', 'cover!'])
        self.assertAlmostEqual(aligned[1]['t'], 0.36, places=2)
        self.assertIsNone(voice._align_words_to_script(script, [('completely', 0.1, 0.5), ('different', 0.6, 1.0)], 1.2))
