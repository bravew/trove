"""Offline Windows speech through the installed System.Speech (SAPI desktop) voices.

Nothing is downloaded and no network is used. Windows PowerShell 5.1 is located under
%SystemRoot% (never from PATH or project config) because PowerShell 7 does not bundle
System.Speech. The PowerShell source below is constant: narration, voice name and output
path travel in a UTF-8 JSON file whose location is passed in an environment variable.

Optional role keys (voice.roles.<role>):
    windows_voice   installed voice name, e.g. "Microsoft Zira Desktop"; must speak the
                    project language. Default: first installed voice for that language.
    windows_rate    integer -10..10 (default 0)
    windows_volume  integer 0..100 (default 100)
The Edge keys (voice, rate, pitch, volume) and say_* keys are ignored.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

from .config import ConfigError

_REQUEST_ENV = "PLAYBREAK_SPEECH_REQUEST"

# Keep these scripts free of double quotes so Windows command-line quoting cannot alter them.
# Output uses raw UTF-8 streams: the console code page would mangle non-ASCII names.
_TEMPLATE = """$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
try {
  Add-Type -AssemblyName System.Speech
  $synth = New-Object System.Speech.Synthesis.SpeechSynthesizer
  try {
@BODY@
  } finally { $synth.Dispose() }
} catch {
  $bytes = [Text.Encoding]::UTF8.GetBytes($_.Exception.Message)
  [Console]::OpenStandardError().Write($bytes, 0, $bytes.Length)
  exit 1
}
"""

_LIST = _TEMPLATE.replace("@BODY@", """\
    $voices = @(foreach ($v in $synth.GetInstalledVoices()) {
      if ($v.Enabled) { @{ name = $v.VoiceInfo.Name; culture = $v.VoiceInfo.Culture.Name } }
    })
    $bytes = [Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $voices -Compress))
    [Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)""")

_SPEAK = _TEMPLATE.replace("@BODY@", f"""\
    $request = [IO.File]::ReadAllText($env:{_REQUEST_ENV}, [Text.Encoding]::UTF8) | ConvertFrom-Json
    $synth.SelectVoice($request.voice)
    $synth.Rate = $request.rate
    $synth.Volume = $request.volume
    $synth.SetOutputToWaveFile($request.output)
    $synth.Speak($request.text)""")


def _powershell() -> str:
    if sys.platform != "win32":
        raise ConfigError("Windows speech requires native Windows (not WSL, Cygwin, macOS or Linux); "
                          "use another voice provider here")
    root = os.environ.get("SystemRoot", "")
    exe = Path(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    if not root or not exe.is_absolute() or not exe.is_file():
        raise ConfigError("Windows PowerShell 5.1 not found under %SystemRoot%; "
                          "use voice.provider: file with your own audio")
    return str(exe)


def _run(exe: str, script: str, request: Path | None = None) -> str:
    # An inherited PowerShell 7 PSModulePath stops Windows PowerShell from loading its own modules.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    if request is not None:
        env[_REQUEST_ENV] = str(request)
    try:
        proc = subprocess.run([exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                              env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=300)
    except subprocess.TimeoutExpired as exc:
        raise ConfigError("Windows speech timed out after 300s") from exc
    except OSError as exc:
        raise ConfigError(f"could not start Windows PowerShell: {exc}") from exc
    if proc.returncode:
        detail = proc.stderr.decode("utf-8", "replace").strip()[-700:]
        raise ConfigError(f"Windows speech failed: {detail or f'PowerShell exit code {proc.returncode}'}")
    return proc.stdout.decode("utf-8-sig", "replace")


def _installed(exe: str) -> list[dict]:
    raw = _run(exe, _LIST)
    try:
        voices = json.loads(raw)
        return [{"name": str(v["name"]), "culture": str(v["culture"])} for v in voices]
    except (ValueError, TypeError, KeyError) as exc:
        raise ConfigError(f"could not read the Windows voice list: {raw.strip()[:300]!r}") from exc


def _speaks(culture: str, language: str) -> bool:
    culture = culture.lower()
    if culture.split("-")[0] != language.split("-")[0]:
        return False
    # Hong Kong and Macau voices speak Cantonese, so they are not interchangeable with Mandarin.
    cantonese = ("zh-hk", "zh-mo")
    return (culture in cantonese) == (language in cantonese)


def _select(voices: list[dict], language: str, wanted: str | None) -> str:
    lang = language.strip().replace("_", "-").lower()
    matches = [v for v in voices if _speaks(v["culture"], lang)]
    installed = ", ".join(f"{v['name']} ({v['culture']})" for v in voices) or "none"
    if wanted:
        for voice in matches:
            if voice["name"].casefold() == wanted.casefold():
                return voice["name"]
        raise ConfigError(f"windows_voice {wanted!r} is not an installed voice for language {language!r}. "
                          f"Installed: {installed}")
    if not matches:
        raise ConfigError(f"no Windows desktop voice for language {language!r}. Installed: {installed}. "
                          "Install a SAPI desktop voice for it (voices added in Windows Settings are not "
                          "always visible to System.Speech), or use voice.provider: file")
    preferred = "zh-tw" if lang == "zh-hant" else {"en": "en-us", "zh": "zh-cn"}.get(lang.split("-")[0])
    best = min(matches, key=lambda v: (v["culture"].lower() != lang, v["culture"].lower() != preferred,
                                       v["culture"].lower(), v["name"].lower()))
    return best["name"]


def _level(role: dict, key: str, default: int, low: int, high: int) -> int:
    value = role.get(key, default)
    if type(value) is not int or not low <= value <= high:
        raise ConfigError(f"{key} must be an integer from {low} to {high}, got {value!r}")
    return value


def write(text: str, role: dict, path: Path, language: str) -> None:
    """Synthesize `text` to a WAV file at `path`; `path` is untouched if synthesis fails."""
    if not text.strip():
        raise ConfigError("Windows speech needs non-empty narration text")
    wanted = role.get("windows_voice")
    if wanted is not None and not isinstance(wanted, str):
        raise ConfigError(f"windows_voice must be an installed voice name, got {wanted!r}")
    rate = _level(role, "windows_rate", 0, -10, 10)
    volume = _level(role, "windows_volume", 100, 0, 100)
    exe = _powershell()
    voice = _select(_installed(exe), language, wanted)
    dest = Path(path).resolve()
    try:
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            output, request = Path(tmp, "speech.wav"), Path(tmp, "request.json")
            request.write_text(json.dumps({"text": text, "voice": voice, "rate": rate, "volume": volume,
                                           "output": str(output)}, ensure_ascii=False), encoding="utf-8")
            _run(exe, _SPEAK, request)
            with wave.open(str(output), "rb") as wav:
                if not wav.getnframes():
                    raise ConfigError(f"Windows voice {voice!r} produced no audio")
            output.replace(dest)
    except (OSError, EOFError, wave.Error) as exc:
        raise ConfigError(f"Windows speech did not produce a usable WAV at {dest}: {exc}") from exc
