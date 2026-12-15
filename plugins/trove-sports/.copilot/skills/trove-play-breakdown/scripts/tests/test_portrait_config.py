import json
import tempfile
import unittest
from pathlib import Path

import yaml

from playbreak.config import ConfigError, Project
from playbreak.delivery import storyboard, validate
from playbreak.probe import parse_size


class PortraitConfig(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.output = dict(profile='portrait-coach', size='1080x1920', fps=30)
        self.options = dict(version=1, frames=1800, platforms=['reels', 'linkedin'], evidence='bundle.json',
                            focus='a', names={'a': ['Sam', '山姆'], 'b': ['Jo']}, mentions=1, fallback='board')

    def project(self, **spec: object) -> Project:
        (self.root / 'project.yaml').write_text(yaml.safe_dump({'source': 'game.mp4', **spec}))
        return Project(self.root)

    def test_legacy(self) -> None:
        p = self.project()
        self.assertIsNone(p.portrait)
        self.assertEqual(p.theme['name'], 'broadcast-pro')
        self.assertEqual(parse_size('1080p'), (1920, 1080))
        with self.assertRaises(ConfigError):
            parse_size('720x1280')

    def test_sizes(self) -> None:
        for size in ('720x1280', '1080x1920'):
            p = self.project(output=dict(self.output, size=size), portrait=self.options)
            self.assertEqual(p.theme['name'], 'broadcast-pro')
            self.assertEqual(p.portrait.frames, 1800)
            self.assertEqual(p.portrait.fps, 30)
            self.assertEqual(p.portrait.names['a'][1], '山姆')

    def test_footage_trail_option(self) -> None:
        self.assertEqual(self.project(output=self.output, portrait=self.options).portrait.footage_trail, 'fade')
        (self.root / 'project.yaml').write_text(yaml.safe_dump({'source': 'game.mp4', 'output': self.output})
                                                + yaml.safe_dump({'portrait': self.options}).replace(
                                                    'portrait:\n', 'portrait:\n  footage_trail: off\n', 1))
        self.assertEqual(Project(self.root).portrait.footage_trail, 'off')  # Bare YAML `off` is false.
        with self.assertRaisesRegex(ConfigError, 'footage_trail'):
            self.project(output=self.output, portrait=dict(self.options, footage_trail='glow'))

    def test_broadcast_programme_is_horizontal_and_can_omit_frame_budget(self) -> None:
        options = {k: v for k, v in self.options.items() if k != 'frames'}
        output = dict(self.output, layout='horizontal', presentation='broadcast', size='2560x1440')
        p = self.project(output=output, portrait=options)
        self.assertEqual((p.portrait.presentation, p.portrait.frames), ('broadcast', 0))
        with self.assertRaisesRegex(ConfigError, 'presentation'):
            self.project(output=dict(self.output, presentation='broadcast'), portrait=options)
        with self.assertRaisesRegex(ConfigError, 'frames'):
            self.project(output=self.output, portrait=options)
        with self.assertRaisesRegex(ConfigError, 'broadcast duration'):
            self.project(output=dict(output, duration=90), portrait=options)

    def test_close_and_diagnostic(self) -> None:
        shots = [dict(id=b, beat=b, instruction='Call the seam', pane=dict(view='board'))
                 for b in ('outcome', 'team', 'player', 'drill', 'cue')]
        shots[-2].update(reps=10, target=8, pane=dict(view='drill', route=[[0, 1], [3, 4]]))
        shots[-1]['pane']['view'] = 'checklist'
        p = self.project(output=self.output, portrait=self.options, segments=shots)
        storyboard(p)
        p.spec['segments'][-2]['target'] = 11
        with self.assertRaisesRegex(ConfigError, 'target'):
            storyboard(p)
        p.spec['segments'].pop()
        with self.assertRaisesRegex(ConfigError, 'finish'):
            storyboard(p)
        p = self.project(output=self.output, portrait=self.options, segments=shots[:1], delivery={'narration': False})
        storyboard(p)
        p.spec['segments'][0]['vo'] = 'Needs speech'
        with self.assertRaisesRegex(ConfigError, 'vo'):
            storyboard(p)

    def test_impossible_exact_duration(self) -> None:
        output = dict(self.output, fps='30000/1001', duration=60)
        with self.assertRaisesRegex(ConfigError, 'output.duration.*1798 or 1799'):
            self.project(output=output, portrait=self.options)

    def test_field_paths(self) -> None:
        for key, value in [('version', True), ('version', 2), ('frames', 0), ('frames', 60.1),
                           ('platforms', []), ('platforms', ['reels', 'web']), ('fallback', 'guess'),
                           ('names', {'a': 'Sam'}), ('mentions', -1), ('approved', 1), ('evidence', '../x.json')]:
            with self.subTest(key=key), self.assertRaisesRegex(ConfigError, 'portrait.' + key):
                self.project(output=self.output, portrait={**self.options, key: value})
        for key, value in [('size', '4k'), ('size', '1080p'), ('fps', '.nan'), ('profile', 'portrait'),
                           ('codec', 'hevc'), ('encoder', 'libx265')]:
            with self.subTest(key=key), self.assertRaisesRegex(ConfigError, 'output.' + key):
                self.project(output={**self.output, key: value}, portrait=self.options)
        with self.assertRaisesRegex(ConfigError, 'output.profile'):
            self.project(portrait=self.options)
        with self.assertRaisesRegex(ConfigError, 'segments.*event'):
            self.project(output=self.output, portrait=self.options, segments=[{'event': 1}])
        with self.assertRaisesRegex(ConfigError, 'segments.*beat'):
            self.project(output=self.output, portrait=self.options, segments=[{'beat': 'unknown'}])

    def test_published_portrait_examples_and_candidate_packet(self) -> None:
        examples = Path(__file__).resolve().parents[2] / 'references/examples'
        for name, sport in (('portrait-coaching.yaml', 'volleyball'),
                            ('portrait-coaching-no-xyz.yaml', 'basketball')):
            with self.subTest(example=name):
                raw = (examples / name).read_text(encoding='utf-8')
                (self.root / 'project.yaml').write_text(raw, encoding='utf-8')
                proj = Project(self.root)
                self.assertEqual(proj.spec['sport'], sport)
                self.assertIsNotNone(proj.portrait)
                self.assertFalse(proj.portrait.approved)
                self.assertEqual(proj.portrait.frames, 1800)
                self.assertEqual(proj.portrait.platforms, ('reels', 'linkedin'))
                validate(proj)
        packet = json.loads((examples / 'candidate-packet.json').read_text(encoding='utf-8'))
        self.assertIn('permission', packet['permission_required'].lower())
        self.assertTrue(packet['candidates'])
        self.assertTrue(all(c['state'] == 'candidate' and c['actor'] is None for c in packet['candidates']))
        self.assertTrue(any(c.get('abstention_reason') and c['local_verification']['decision'] == 'uncertain'
                            and c['local_verification']['reviewed_actor'] is None for c in packet['candidates']))
