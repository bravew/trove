"""Generate independent commentary clips and source-of-timing metadata."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import platform
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import aiohttp
from edge_tts import Communicate
from edge_tts.exceptions import EdgeTTSException

from . import voice_models, windows_voice
from .config import ConfigError, Project, speaks
from .kokoro import Kokoro
from .mlx_voice import CustomVoice
from .media import need
from .timeline import Clip, _fake_words, clip_paths, clips_of

PROVIDERS = ("edge", "offline", "say", "sapi", "mlx", "kokoro", "file")
# A brisk reporter read for portrait shorts. MLX has no rate control and keeps its speaker's pace;
# supplied files keep theirs.
REPORTER = {"rate": "+18%", "pitch": "+2Hz", "say_rate": 205, "windows_rate": 2, "kokoro_speed": 1.12}


def role_settings(proj: Project, name: str) -> dict:
    """Configured role, with the portrait reporter style under any theme or project choice."""
    role = (proj.voice.get("roles") or {}).get(name, {})
    if getattr(proj, "portrait", None) is None:
        return role
    style = proj.voice.get("style", "reporter")
    if style not in ("reporter", "neutral"):
        raise ConfigError("voice.style must be reporter or neutral")
    if style == "neutral":
        return role
    authored = set()
    for layer in (proj.theme.get("voice"), proj.spec.get("voice")):
        authored |= set(((layer or {}).get("roles") or {}).get(name) or {})
    return {**role, **{k: v for k, v in REPORTER.items() if k not in authored}}


def resolve_provider(provider: str) -> str:
    if provider == "offline":
        backend = {"Darwin": "say", "Windows": "sapi"}.get(platform.system())
        if not backend:
            raise ConfigError("No native offline voice on this OS. Use --provider kokoro with a local model, "
                              "or --provider file with supplied narration. See references/offline-voice.md")
        return backend
    if provider not in PROVIDERS:
        raise ConfigError(f"unknown voice provider {provider!r}; choose {', '.join(PROVIDERS)}")
    return provider


def _model_dir(proj: Project, provider: str) -> Path:
    name = proj.voice.get("model_dir")
    if name is None:
        saved = voice_models.registered(provider)
        if saved is None:
            raise ConfigError(f"no local {provider} model on this computer. Ask the user whether to download it "
                              f"and to which folder, then run `playbreak models voice {provider} --dir FOLDER`; "
                              "see references/offline-voice.md")
        if not saved.is_dir():
            raise ConfigError(f"the registered {provider} model folder {saved} is not available; is its drive "
                              f"connected? Or run `playbreak models voice {provider} --dir FOLDER` again")
        path = saved.resolve()
    else:
        if not isinstance(name, str) or not name.strip():
            raise ConfigError("voice.model_dir must be a local folder path; see references/offline-voice.md")
        path = proj.path(Path(name).expanduser()).resolve()
        if not path.is_dir():
            raise ConfigError(f"local voice model folder not found: {path}. No download was attempted")
    if path == proj.root or path in proj.root.parents:
        # The model fingerprint would include the job's own narration and change after every run.
        raise ConfigError(f"the voice model folder {path} contains this job; keep models in a separate folder")
    return path


def _model_stamp(model: Path) -> dict:
    # Keep the cache sensitive to changed weights/assets without reading gigabytes per clip.
    files = {}
    for path in sorted(model.rglob('*')):
        if '.cache' not in path.relative_to(model).parts and path.is_file():
            st = path.stat()
            files[path.relative_to(model).as_posix()] = (st.st_size, st.st_mtime_ns)
    return {"path": str(model), "files_hash": hashlib.sha256(json.dumps(files).encode()).hexdigest()}


def _run(cmd: list[str]) -> str:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode:
        raise ConfigError(f"{cmd[0]}: {proc.stderr.strip()[-700:] or 'audio command failed'}")
    return proc.stdout


def _duration(path: Path) -> float:
    raw = _run([need("ffprobe"), "-v", "error", "-select_streams", "a:0", "-show_entries",
                "stream=codec_type:format=duration", "-of", "json", str(path)])
    data = json.loads(raw)
    duration = float(data.get("format", {}).get("duration", 0))
    if not data.get("streams") or not math.isfinite(duration) or duration <= 0:
        raise ConfigError(f"{path}: no readable audio")
    return duration


async def _edge(text: str, role: dict, path: Path) -> list[dict]:
    speaker = Communicate(text, role.get("voice", "en-US-EmmaMultilingualNeural"),
                          rate=role.get("rate", "+0%"), pitch=role.get("pitch", "+0Hz"),
                          volume=role.get("volume", "+0%"), boundary="WordBoundary")
    audio, words = bytearray(), []
    async for event in speaker.stream():
        if event["type"] == "audio":
            audio.extend(event["data"])
        elif event["type"] == "WordBoundary":
            words.append({"w": event["text"], "t": event["offset"] / 1e7, "d": event["duration"] / 1e7})
    if not audio or not words:
        raise ConfigError("Edge returned no audio or word boundaries")
    path.write_bytes(audio)
    return words


def _convert(source: Path, dest: Path) -> None:
    _run([need("ffmpeg"), "-v", "error", "-y", "-i", str(source), "-map", "0:a:0",
          "-c:a", "libmp3lame", "-q:a", "2", str(dest)])


def _mac_voices(language: str) -> list[str]:
    listing = _run([need('say'), '-v', '?'])
    lang = language.replace('-', '_').lower()
    rows = [(name.strip(), locale.lower()) for name, locale in re.findall(
        r'^(.+?)\s+([a-z]{2,3}_[A-Za-z_]+)\s+#', listing, re.M)]
    matching = [(name, locale) for name, locale in rows if speaks(locale, language)]
    if not matching:
        raise ConfigError(f'No installed macOS voice for {language!r}; inspect `say -v "?"` or supply audio files')
    preferred = {'en': 'en_us', 'zh': 'zh_cn'}.get(lang, lang)
    return [n for n, loc in sorted(matching, key=lambda item: item[1] != preferred)]


def _pick_mac_voice(voices: list[str], wanted: str | None) -> str:
    """The configured voice, else a natural preset, from voices already filtered by language."""
    for name in (wanted, "Samantha", "Tingting", "Eddy"):
        if name:
            for voice in voices:
                if voice == name or voice.startswith(name + " ("):
                    return voice
    return voices[0]


def _say(text: str, role: dict, root: Path, dest: Path) -> None:
    say = shutil.which("say")
    if not say:
        raise ConfigError("the say provider requires macOS; use voice.provider: file for offline audio elsewhere")
    transcript, aiff = root / "speech.txt", root / "speech.aiff"
    transcript.write_text(text, encoding="utf-8")
    cmd = [say, "-f", str(transcript), "-o", str(aiff)]
    if role.get("say_voice"):
        cmd += ["-v", str(role["say_voice"])]
    if role.get("say_rate"):
        cmd += ["-r", str(role["say_rate"])]
    _run(cmd)
    _convert(aiff, dest)


def _read_words(path: Path, duration: float) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    words = data.get("words") if isinstance(data, dict) else data
    if not isinstance(words, list) or not words:
        raise ConfigError(f"{path}: expected a non-empty list of {{w, t, d}} word timings")
    result, last = [], 0.0
    for word in words:
        if not isinstance(word, dict) or not isinstance(word.get("w"), str) or not word["w"].strip():
            raise ConfigError(f"{path}: invalid word entry {word!r}")
        t, d = float(word["t"]), float(word["d"])
        if not (math.isfinite(t) and math.isfinite(d) and t >= last and d >= 0 and t + d <= duration + 0.08):
            raise ConfigError(f"{path}: unsorted or out-of-range timing {word!r} (audio {duration:.2f}s)")
        result.append({"w": word["w"], "t": t, "d": d})
        last = t
    return result


def _external(proj: Project, clip_id: str) -> tuple[Path, Path | None]:
    entry = (proj.voice.get("files") or {}).get(clip_id)
    if isinstance(entry, str):
        entry = {"audio": entry}
    if not isinstance(entry, dict) or not entry.get("audio"):
        raise ConfigError(f"file provider: set voice.files.{clip_id} to an audio path or {{audio, words}}")
    audio = proj.path(Path(entry["audio"]).expanduser()).resolve()
    words = proj.path(Path(entry["words"]).expanduser()).resolve() if entry.get("words") else None
    for file in (audio, words):
        if file is not None and not file.is_file():
            raise ConfigError(f"external voice input not found: {file}")
    return audio, words


def _fingerprint(stamp: dict, source: Path | None, words: Path | None) -> str:
    digest = hashlib.sha256(json.dumps(stamp, sort_keys=True).encode())
    for path in (source, words):
        if path is not None:
            with path.open("rb") as fh:
                digest.update(hashlib.file_digest(fh, "sha256").digest())
    return digest.hexdigest()


def _sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


class _Takes:
    """Resolve the inputs and fingerprint of a take for one requested provider."""

    def __init__(self, proj: Project, requested: str) -> None:
        self.proj, self.requested = proj, requested
        self.provider = provider = resolve_provider(requested)
        if provider == "kokoro" and proj.language.replace("_", "-").split("-")[0].lower() not in ("en", "zh"):
            raise ConfigError(f"this Kokoro model speaks English and Chinese only, not {proj.language!r}; "
                              "use --provider offline, mlx or file")
        self.model = _model_dir(proj, provider) if provider in ("mlx", "kokoro") else None
        self.device = proj.voice.get("device", "metal" if provider == "mlx" else "cpu")
        self.extra = {"language": proj.language} if provider in ("sapi", "mlx", "kokoro") else {}
        if self.model is not None:
            self.extra.update({"model": _model_stamp(self.model), "device": self.device})
        self._native: list[str] | None = None

    def resolve(self, clip: Clip) -> tuple[dict, Path | None, Path | None, str]:
        """(role settings, supplied audio, supplied words, fingerprint)."""
        role = role_settings(self.proj, clip.role)
        if self.requested == "offline" and self.provider == "say":
            # A fresh Mac may not have the language preset installed.
            self._native = self._native or _mac_voices(self.proj.language)
            role = {**role, "say_voice": _pick_mac_voice(self._native, role.get("say_voice"))}
        audio, words = _external(self.proj, clip.id) if self.provider == "file" else (None, None)
        stamp = _fingerprint({"version": 1, "provider": self.provider, "role": clip.role, "settings": role,
                              "text": clip.text, **self.extra}, audio, words)
        return role, audio, words, stamp


def take(proj: Project, clip: Clip, cache: dict | None = None) -> dict:
    """The sidecar of a take that still matches its script, settings, inputs and audio bytes.

    Fingerprints use file contents, not paths, so a supplied-file job stays valid when moved.
    """
    dest, meta = clip_paths(proj, clip.id)
    stale = ConfigError(f"voice clip '{clip.id}' missing or stale: run `playbreak voice` again")
    if not dest.is_file() or not meta.is_file():
        raise stale
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
        requested = data.get("requested") or data["provider"]
    except (ValueError, KeyError, AttributeError) as exc:
        raise stale from exc
    if data.get("text") != clip.text or data.get("role") != clip.role:
        raise stale
    cache = {} if cache is None else cache
    takes = cache.get(requested) or cache.setdefault(requested, _Takes(proj, requested))
    if data.get("fingerprint") != takes.resolve(clip)[3] or data.get("audio_sha256") != _sha256(dest):
        raise stale
    return data


def generate(proj: Project, provider: str | None = None, force: bool = False) -> list[Path]:
    takes = _Takes(proj, provider or proj.voice.get("provider", "edge"))
    provider, model, device = takes.provider, takes.model, takes.device
    engine = None
    jobs = [clip for i, spec in enumerate(proj.spec.get("segments") or [], 1)
            for clip in clips_of(spec, str(spec.get("id") or f"seg{i:02d}"))]
    if len({clip.id for clip in jobs}) != len(jobs):
        raise ConfigError("duplicate voice clip id: check segment ids and call ids")
    outputs = []
    for clip in jobs:
        role, audio, words_path, stamp = takes.resolve(clip)
        dest, meta = clip_paths(proj, clip.id)
        if not force and dest.is_file() and dest.stat().st_size and meta.is_file():
            try:
                saved = json.loads(meta.read_text(encoding="utf-8"))
                # Portrait plans also verify the audio bytes; refresh sidecars that cannot be verified.
                if saved.get("fingerprint") == stamp and (getattr(proj, "portrait", None) is None
                                                          or saved.get("audio_sha256") == _sha256(dest)):
                    outputs.append(dest)
                    continue
            except (ValueError, AttributeError):
                pass  # Regenerate incomplete or obsolete metadata.
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            root = Path(tmp)
            mp3 = root / "speech.mp3"
            words = []
            if provider == "edge":
                try:
                    words = asyncio.run(_edge(clip.text, role, mp3))
                except (aiohttp.ClientError, EdgeTTSException, OSError, TimeoutError) as exc:
                    raise ConfigError(f"Edge could not synthesize '{clip.id}': {exc}; retry or use --provider offline, kokoro or file") from exc
            elif provider == "say":
                _say(clip.text, role, root, mp3)
            elif provider in ("sapi", "mlx", "kokoro"):
                wav = root / "speech.wav"
                if provider == "sapi":
                    windows_voice.write(clip.text, role, wav, proj.language)
                elif provider == "mlx":
                    engine = engine or CustomVoice(model, device)
                    engine.write(clip.text, role, wav, proj.language)
                else:
                    engine = engine or Kokoro(model, device)
                    engine.write(clip.text, role, wav)
                _convert(wav, mp3)
            else:
                if audio in (dest, meta) or words_path in (dest, meta):
                    raise ConfigError(f"file provider input for '{clip.id}' must be separate from generated vo/ files")
                _convert(audio, mp3)
            duration = _duration(mp3)
            if words_path is not None:
                words = _read_words(words_path, duration)
            timing = "edge" if provider == "edge" else "provided" if words_path else "estimated"
            if not words:
                words = _fake_words(clip.text, duration)
            speech_end = min(duration, max(w["t"] + w["d"] for w in words)) if words else duration
            data = {"provider": provider, "role": clip.role, "text": clip.text, "timing": timing,
                    "duration": duration, "speech_end": speech_end, "words": words, "fingerprint": stamp,
                    "requested": takes.requested, "audio_sha256": _sha256(mp3)}
            sidecar = root / "speech.json"
            sidecar.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            mp3.replace(dest)
            sidecar.replace(meta)
        outputs.append(dest)
    return outputs
