"""Offline routing, actual engine provenance, and narration cache behavior."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from playbreak import voice
from playbreak.config import ConfigError, Project


class OfflineVoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()  # macOS temp paths are symlinks
        self.model = self.root / 'local model'
        self.model.mkdir()
        (self.model / 'model.int8.onnx').write_bytes(b'fixture')
        self.spec = {'source': 'source.mp4', 'language': 'en',
                     'segments': [{'id': 'a', 'vo': 'First line.'}, {'id': 'b', 'vo': 'Second line.'}]}

    def project(self, settings: dict) -> Project:
        self.spec['voice'] = settings
        (self.root / 'project.yaml').write_text(yaml.safe_dump(self.spec), encoding='utf-8')
        return Project(self.root)

    def test_offline_uses_native_backend_of_executing_process(self) -> None:
        for host, backend in [('Windows', 'sapi'), ('Darwin', 'say')]:
            with self.subTest(host=host), patch('platform.system', return_value=host):
                self.assertEqual(voice.resolve_provider('offline'), backend)
        with patch('platform.system', return_value='Linux'), self.assertRaisesRegex(ConfigError, 'kokoro'):
            voice.resolve_provider('offline')

    def test_missing_say_voice_falls_back_in_preference_order(self) -> None:
        listing = ('Albert              en_US    # Hello!\n'
                   'Daniel (English (UK)) en_GB    # Hello!\n'
                   'Eddy (English (US)) en_US    # Hello!\n'
                   'Eddy (Chinese (China mainland)) zh_CN    # hi\n'
                   'Samantha            en_US    # Hello!\n'
                   'Tingting            zh_CN    # hi\n')
        for language, wanted, expected in [('en', 'Alex', 'Samantha'), ('en', 'Daniel', 'Daniel (English (UK))'),
                                           ('zh', 'Alex', 'Tingting'), ('zh', None, 'Tingting')]:
            with self.subTest(language=language, wanted=wanted), patch('playbreak.voice.need', return_value='say'), \
                    patch('playbreak.voice._run', return_value=listing):
                self.assertEqual(voice._pick_mac_voice(voice._mac_voices(language), wanted), expected)

    def test_cantonese_and_mandarin_voices_are_not_interchangeable(self) -> None:
        listing = ('Sinji               zh_HK    # hi\n'
                   'Meijia              zh_TW    # hi\n'
                   'Tingting            zh_CN    # hi\n')
        for language, expected in [('zh-HK', ['Sinji']), ('zh-Hant-HK', ['Sinji']), ('zh_MO', ['Sinji']), ('en', None),
                                   ('zh', ['Tingting', 'Meijia']), ('zh-Hant', ['Tingting', 'Meijia'])]:
            with self.subTest(language=language), patch('playbreak.voice.need', return_value='say'), \
                    patch('playbreak.voice._run', return_value=listing):
                if expected is None:
                    self.assertRaises(ConfigError, voice._mac_voices, language)
                else:
                    self.assertEqual(sorted(voice._mac_voices(language)), sorted(expected))
                    self.assertEqual(voice._pick_mac_voice(voice._mac_voices(language), 'Tingting'), expected[0])

    def test_model_folder_must_not_contain_the_job(self) -> None:
        for folder in ('.', '..'):
            with self.subTest(folder=folder):
                proj = self.project({'provider': 'kokoro', 'model_dir': folder})
                with patch('playbreak.voice.Kokoro') as ctor, self.assertRaisesRegex(ConfigError, 'job'):
                    voice.generate(proj)
                ctor.assert_not_called()

    def test_model_provider_never_calls_edge_and_reuses_one_engine(self) -> None:
        proj = self.project({'provider': 'kokoro', 'model_dir': 'local model'})
        with (patch('playbreak.voice.Kokoro') as ctor, patch('playbreak.voice._edge') as edge,
              patch('playbreak.voice._convert', side_effect=lambda src, dst: dst.write_bytes(b'mp3')),
              patch('playbreak.voice._duration', return_value=1.0)):
            paths = voice.generate(proj)
            ctor.assert_called_once_with(self.model, 'cpu')
            self.assertEqual(ctor.return_value.write.call_count, 2)
            self.assertEqual(voice.generate(proj), paths)
            self.assertEqual(ctor.call_count, 1, 'cache hits should not load the model')
            data = json.loads(paths[0].with_suffix('.json').read_text())
            self.assertEqual((data['provider'], data['timing']), ('kokoro', 'estimated'))
            (self.model / 'model.int8.onnx').write_bytes(b'new fixture')
            voice.generate(proj)
            self.assertEqual(ctor.call_count, 2)
            self.assertEqual(ctor.return_value.write.call_count, 4)
            edge.assert_not_called()

    def test_kokoro_rejects_languages_it_cannot_speak(self) -> None:
        self.spec['language'] = 'fr'
        proj = self.project({'provider': 'kokoro', 'model_dir': 'local model'})
        with patch('playbreak.voice.Kokoro') as ctor, self.assertRaisesRegex(ConfigError, 'English and Chinese'):
            voice.generate(proj)
        ctor.assert_not_called()

    def test_remote_model_id_is_not_downloaded(self) -> None:
        proj = self.project({'provider': 'mlx', 'model_dir': 'org/model'})
        with self.assertRaisesRegex(ConfigError, 'local'):
            voice.generate(proj)

    def test_mlx_rejected_on_windows_before_import(self) -> None:
        proj = self.project({'provider': 'mlx', 'model_dir': 'local model'})
        with patch('platform.system', return_value='Windows'), self.assertRaisesRegex(ConfigError, 'Apple Silicon'):
            voice.generate(proj)
