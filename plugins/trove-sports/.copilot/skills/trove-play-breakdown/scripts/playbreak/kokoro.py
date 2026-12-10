"""Offline English/Chinese speech with a local Kokoro v1.1 int8 model through sherpa-onnx (CPU).

Nothing is downloaded or installed. The model folder is the unpacked
kokoro-int8-multi-lang-v1_1 release. The runtime is sherpa-onnx >=1.12.15,<2: 2.0 removed
espeak-ng and skips words that are not in the lexicon, which drops player names.

Optional role keys (voice.roles.<role>):
    kokoro_voice   speaker name or id 0..102: af_maple, af_sol, bf_vale (English women),
                   zf_NNN and zm_NNN (Chinese women and men).
                   Default: zf_001 for text with Chinese characters, otherwise af_maple.
    kokoro_speed   0.5..2.0 (default 1.0)
The Edge keys (voice, rate, pitch, volume) and say_* keys are ignored.
"""
from __future__ import annotations

import importlib
import math
import os
import re
import tempfile
import unicodedata
import wave
from importlib import metadata
from pathlib import Path

from .config import ConfigError

_MODEL = "model.int8.onnx"
_VOICES = "voices.bin"
_TOKENS = "tokens.txt"
_LEXICONS = ("lexicon-us-en.txt", "lexicon-zh.txt")
_RULES = ("phone-zh.fst", "date-zh.fst", "number-zh.fst")
_ESPEAK = "espeak-ng-data"
_ESPEAK_FILES = ("phontab", "phonindex", "phondata", "intonations")
_SPEAKER_COUNT = 103
_VOICES_BYTES = _SPEAKER_COUNT * 510 * 256 * 4  # one float32 style table per speaker

# Speaker ids follow the upstream export order: three English voices, then the numbered
# Chinese voices that exist, women before men.
_ZF = """1 2 3 4 5 6 7 8 17 18 19 21 22 23 24 26 27 28 32 36 38 39 40 42 43 44 46 47 48 49 51 59 60
67 70 71 72 73 74 75 76 77 78 79 83 84 85 86 87 88 90 92 93 94 99"""
_ZM = """9 10 11 12 13 14 15 16 20 25 29 30 31 33 34 35 37 41 45 50 52 53 54 55 56 57 58 61 62 63 64 65
66 68 69 80 81 82 89 91 95 96 97 98 100"""
SPEAKERS = {name: sid for sid, name in enumerate(
    ["af_maple", "af_sol", "bf_vale"]
    + [f"zf_{int(n):03d}" for n in _ZF.split()]
    + [f"zm_{int(n):03d}" for n in _ZM.split()])}

_CHINESE = re.compile("[一-鿿]")
_HINT = "see references/offline-voice.md"


def _supported(version: str) -> bool:
    found = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    return bool(found) and (1, 12, 15) <= tuple(map(int, found.groups())) < (2, 0, 0)


def runtime_ready() -> bool:
    """Whether a supported sherpa-onnx is installed, read from package metadata without importing it."""
    try:
        return _supported(metadata.version("sherpa-onnx"))
    except metadata.PackageNotFoundError:
        return False


def _runtime():
    try:
        sherpa = importlib.import_module("sherpa_onnx")
    except (ImportError, OSError) as exc:
        raise ConfigError(f"kokoro needs the local sherpa-onnx runtime (sherpa-onnx>=1.12.15,<2): {exc}; "
                          f"{_HINT}. Nothing was installed") from exc
    version = str(getattr(sherpa, "version", ""))
    if not _supported(version):
        raise ConfigError(f"kokoro needs sherpa-onnx>=1.12.15,<2, found {version or 'an unknown version'}; {_HINT}")
    return sherpa


def check_folder(model: Path) -> None:
    if not model.is_dir():
        raise ConfigError(f"Kokoro model folder not found: {model}. No download was attempted")
    if "," in str(model):
        raise ConfigError(f"sherpa-onnx cannot load from a path containing a comma: {model}")
    needed = [_MODEL, _VOICES, _TOKENS, *_LEXICONS, *_RULES, *(f"{_ESPEAK}/{name}" for name in _ESPEAK_FILES)]
    missing = [name for name in needed if not (model / name).is_file() or not (model / name).stat().st_size]
    if missing:
        raise ConfigError(f"{model} is not a complete kokoro-int8-multi-lang-v1_1 folder; missing or empty: "
                          f"{', '.join(missing)}. No download was attempted")
    size = (model / _VOICES).stat().st_size
    if size != _VOICES_BYTES:
        raise ConfigError(f"{model / _VOICES} is {size} bytes, expected {_VOICES_BYTES}: "
                          "use the kokoro v1.1 release (103 speakers), not v1.0 or v0.19, and check the unpack")


def _speaker(role: dict, text: str) -> int:
    wanted = role.get("kokoro_voice")
    if wanted is None:
        wanted = "zf_001" if _CHINESE.search(text) else "af_maple"
    if type(wanted) is int and 0 <= wanted < _SPEAKER_COUNT:
        return wanted
    if isinstance(wanted, str) and wanted in SPEAKERS:
        return SPEAKERS[wanted]
    raise ConfigError(f"unknown kokoro_voice {wanted!r}: use af_maple, af_sol, bf_vale, an existing "
                      f"zf_NNN/zm_NNN name, or an id from 0 to {_SPEAKER_COUNT - 1}")


def _speed(role: dict) -> float:
    value = role.get("kokoro_speed", 1.0)
    if type(value) not in (int, float) or not 0.5 <= value <= 2.0:
        raise ConfigError(f"kokoro_speed must be a number from 0.5 to 2.0, got {value!r}")
    return float(value)


class Kokoro:
    def __init__(self, model: Path, device: str) -> None:
        if device != "cpu":
            raise ConfigError(f"kokoro runs on CPU only, got device {device!r}: set voice.device: cpu. "
                              "The standard sherpa-onnx wheel has no GPU support and would fall back "
                              "to CPU without an error")
        self.model = Path(model).expanduser().resolve()
        check_folder(self.model)
        self._sherpa = _runtime()
        self._engines: dict[bool, object] = {}

    def _engine(self, chinese: bool):
        """One engine per language: the Chinese number and date rules would rewrite English digits."""
        if chinese not in self._engines:
            sherpa, root = self._sherpa, self.model
            try:
                config = sherpa.OfflineTtsConfig(
                    model=sherpa.OfflineTtsModelConfig(
                        kokoro=sherpa.OfflineTtsKokoroModelConfig(
                            model=str(root / _MODEL), voices=str(root / _VOICES), tokens=str(root / _TOKENS),
                            lexicon=",".join(str(root / name) for name in _LEXICONS),
                            data_dir=str(root / _ESPEAK)),
                        provider="cpu", num_threads=min(4, os.cpu_count() or 1)),
                    rule_fsts=",".join(str(root / name) for name in _RULES) if chinese else "")
                if not config.validate():
                    raise ConfigError(f"sherpa-onnx rejected the Kokoro model in {root}; see its log above")
                engine = sherpa.OfflineTts(config)
                if engine.num_speakers != _SPEAKER_COUNT:
                    raise ConfigError(f"{root} has {engine.num_speakers} speakers, expected {_SPEAKER_COUNT} "
                                      "(kokoro v1.1)")
            except (RuntimeError, ValueError, TypeError) as exc:
                if isinstance(exc, ConfigError):
                    raise
                raise ConfigError(f"could not load Kokoro from {root}: {exc}") from exc
            self._engines[chinese] = engine
        return self._engines[chinese]

    def write(self, text: str, role: dict, path: Path) -> None:
        """Synthesize `text` to a 16-bit mono WAV at `path`; `path` is untouched if synthesis fails."""
        if not text.strip():
            raise ConfigError("kokoro needs non-empty narration text")
        foreign = sorted({c for c in text if c.isalpha() and not unicodedata.name(c, "").startswith(
            ("LATIN", "CJK", "FULLWIDTH LATIN", "IDEOGRAPHIC"))})
        if foreign:
            raise ConfigError(f"this Kokoro model speaks English and Chinese only; cannot read {''.join(foreign[:10])!r}")
        sid, speed = _speaker(role, text), _speed(role)
        engine = self._engine(bool(_CHINESE.search(text)))

        np = importlib.import_module("numpy")
        try:
            audio = engine.generate(text, sid=sid, speed=speed)
            samples = np.asarray(audio.samples, dtype=np.float32).reshape(-1)
            rate = int(audio.sample_rate)
        except (RuntimeError, ValueError, TypeError) as exc:
            raise ConfigError(f"Kokoro synthesis failed: {exc}") from exc
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        if rate <= 0 or not math.isfinite(peak) or peak == 0.0:
            raise ConfigError("Kokoro returned no usable audio for this text")
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2")

        dest = Path(path).resolve()
        try:
            with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
                output = Path(tmp, "speech.wav")
                with wave.open(str(output), "wb") as wav:
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(rate)
                    wav.writeframes(pcm.tobytes())
                output.replace(dest)
        except OSError as exc:
            raise ConfigError(f"could not write Kokoro audio to {dest}: {exc}") from exc
