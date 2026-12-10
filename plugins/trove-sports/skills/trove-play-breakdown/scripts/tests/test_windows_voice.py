"""Offline Windows speech: language-safe voice choice and injection-free PowerShell calls."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from playbreak import windows_voice
from playbreak.config import ConfigError

VOICES = [
    {"name": "Microsoft Hazel Desktop", "culture": "en-GB"},
    {"name": "Microsoft Zira Desktop", "culture": "en-US"},
    {"name": "Microsoft Tracy Desktop", "culture": "zh-HK"},
    {"name": "Microsoft Hanhan Desktop", "culture": "zh-TW"},
    {"name": "Microsoft Huihui Desktop", "culture": "zh-CN"},
]
EXE = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


class FakePowerShell:
    """Stands in for subprocess.run: lists voices, then records and fulfils a synth request."""

    def __init__(self, voices=VOICES, frames=100, returncode=0, stderr=b""):
        self.voices, self.frames, self.returncode, self.stderr = voices, frames, returncode, stderr
        self.calls, self.request = [], None

    def __call__(self, cmd, **kwargs):
        self.calls.append((cmd, kwargs))
        request = kwargs["env"].get("PLAYBREAK_SPEECH_REQUEST")
        stdout = b""
        if request is None:
            stdout = json.dumps(self.voices, ensure_ascii=False).encode("utf-8")
        else:
            self.request = json.loads(Path(request).read_text(encoding="utf-8"))
            with wave.open(self.request["output"], "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(16000)
                wav.writeframes(b"\0\0" * self.frames)
        code = self.returncode if request else 0
        return subprocess.CompletedProcess(cmd, code, stdout, self.stderr)


class WindowsVoiceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "clips with spaces é 解説"
        self.root.mkdir()
        self.dest = self.root / "speech.wav"

    def synth(self, fake, text="Great block.", role=None, language="en") -> None:
        with patch.object(windows_voice, "_powershell", return_value=EXE), \
                patch.object(windows_voice.subprocess, "run", fake):
            windows_voice.write(text, role or {}, self.dest, language)

    def test_user_values_travel_as_utf8_data_not_script(self) -> None:
        text = "\"; Remove-Item C:\\ -Recurse; $(whoami) ' 好球 — élan <speak>"
        fake = FakePowerShell()
        with patch.dict(os.environ, {"PSModulePath": r"C:\pwsh7\Modules"}):
            self.synth(fake, text, {"windows_rate": 3, "windows_volume": 80})
        self.assertEqual(fake.request["text"], text)
        self.assertEqual((fake.request["voice"], fake.request["rate"], fake.request["volume"]),
                         ("Microsoft Zira Desktop", 3, 80))
        for cmd, kwargs in fake.calls:
            self.assertEqual(cmd[:-1], [EXE, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command"])
            self.assertIn(cmd[-1], (windows_voice._LIST, windows_voice._SPEAK))
            self.assertNotIn('"', cmd[-1])
            self.assertFalse(kwargs.get("shell"))
            self.assertNotIn("PSMODULEPATH", {key.upper() for key in kwargs["env"]})
        self.assertGreater(self.dest.stat().st_size, 44)
        self.assertEqual(list(self.root.iterdir()), [self.dest])

    def test_voice_follows_language_and_role(self) -> None:
        cases = [
            ("en", None, "Microsoft Zira Desktop"),
            ("en_GB", None, "Microsoft Hazel Desktop"),
            ("en-AU", None, "Microsoft Zira Desktop"),
            ("en", "microsoft hazel desktop", "Microsoft Hazel Desktop"),
            ("zh", None, "Microsoft Huihui Desktop"),
            ("zh-Hant", None, "Microsoft Hanhan Desktop"),
            ("zh-HK", None, "Microsoft Tracy Desktop"),
            ("zh-Hant-HK", None, "Microsoft Tracy Desktop"),
        ]
        for language, wanted, expected in cases:
            with self.subTest(language=language, wanted=wanted):
                self.assertEqual(windows_voice._select(VOICES, language, wanted), expected)

    def test_wrong_or_missing_voice_is_refused(self) -> None:
        cases = [
            (VOICES, "ja", {}, "no Windows desktop voice for language 'ja'"),
            ([], "en", {}, "Installed: none"),
            (VOICES, "zh", {"windows_voice": "Microsoft Zira Desktop"}, "not an installed voice"),
            (VOICES, "en", {"windows_voice": "Nobody"}, "not an installed voice"),
            ([VOICES[2]], "zh", {}, "no Windows desktop voice"),
        ]
        for voices, language, role, message in cases:
            with self.subTest(language=language, role=role):
                fake = FakePowerShell(voices)
                with self.assertRaisesRegex(ConfigError, message):
                    self.synth(fake, role=role, language=language)
                self.assertIsNone(fake.request)
                self.assertFalse(self.dest.exists())

    def test_bad_input_fails_before_powershell_starts(self) -> None:
        for text, role in [("  ", {}), ("Hi", {"windows_rate": 11}), ("Hi", {"windows_rate": "+16%"}),
                           ("Hi", {"windows_volume": True}), ("Hi", {"windows_voice": 4})]:
            with self.subTest(text=text, role=role):
                fake = FakePowerShell()
                with self.assertRaises(ConfigError):
                    self.synth(fake, text, role)
                self.assertEqual(fake.calls, [])

    def test_failed_synthesis_keeps_the_previous_file(self) -> None:
        self.dest.write_bytes(b"previous")
        for fake, message in [(FakePowerShell(returncode=1, stderr="échec".encode()), "échec"),
                              (FakePowerShell(frames=0), "produced no audio")]:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ConfigError, message):
                    self.synth(fake)
                self.assertEqual(self.dest.read_bytes(), b"previous")
                self.assertEqual(list(self.root.iterdir()), [self.dest])

    def test_process_errors_become_config_errors(self) -> None:
        for error in (OSError("blocked by policy"), subprocess.TimeoutExpired(EXE, 300)):
            with self.subTest(error=error):
                with patch.object(windows_voice, "_powershell", return_value=EXE), \
                        patch.object(windows_voice.subprocess, "run", side_effect=error), \
                        self.assertRaises(ConfigError):
                    windows_voice.write("Hi", {}, self.dest, "en")

    def test_other_platforms_are_unsupported(self) -> None:
        for platform in ("darwin", "linux", "cygwin"):
            with self.subTest(platform=platform), patch.object(windows_voice.sys, "platform", platform), \
                    self.assertRaisesRegex(ConfigError, "native Windows"):
                windows_voice._powershell()

    def test_powershell_comes_from_system_root_only(self) -> None:
        exe = self.root / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        with patch.object(windows_voice.sys, "platform", "win32"):
            with patch.dict(os.environ, {"SystemRoot": str(self.root)}):
                with self.assertRaisesRegex(ConfigError, "not found"):
                    windows_voice._powershell()
                exe.parent.mkdir(parents=True)
                exe.touch()
                self.assertEqual(windows_voice._powershell(), str(exe))
            with patch.dict(os.environ, {"SystemRoot": ""}), self.assertRaises(ConfigError):
                windows_voice._powershell()


@unittest.skipUnless(sys.platform == "win32", "needs native Windows speech")
class NativeWindowsVoiceTests(unittest.TestCase):
    def test_installed_english_voice_writes_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "native speech é.wav"
            try:
                windows_voice.write("Great block at the net.", {}, dest, "en")
            except ConfigError as exc:
                if "no Windows desktop voice" in str(exc):
                    self.skipTest(str(exc))
                raise
            with wave.open(str(dest), "rb") as wav:
                self.assertGreater(wav.getnframes(), 0)
                self.assertTrue(any(wav.readframes(wav.getnframes())))


if __name__ == "__main__":
    unittest.main()
