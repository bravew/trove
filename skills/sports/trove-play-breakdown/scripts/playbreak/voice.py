"""Generate independent commentary clips and source-of-timing metadata."""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

import aiohttp
from edge_tts import Communicate
from edge_tts.exceptions import EdgeTTSException

from .config import ConfigError, Project
from .media import need
from .timeline import _fake_words, clip_paths, clips_of

PROVIDERS = ("edge", "say", "file")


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


def generate(proj: Project, provider: str | None = None, force: bool = False) -> list[Path]:
    provider = provider or proj.voice.get("provider", "edge")
    if provider not in PROVIDERS:
        raise ConfigError(f"unknown voice provider {provider!r}; choose {', '.join(PROVIDERS)}")
    jobs = [clip for i, spec in enumerate(proj.spec.get("segments") or [], 1)
            for clip in clips_of(spec, str(spec.get("id") or f"seg{i:02d}"))]
    if len({clip.id for clip in jobs}) != len(jobs):
        raise ConfigError("duplicate voice clip id: check segment ids and call ids")
    outputs = []
    for clip in jobs:
        role = (proj.voice.get("roles") or {}).get(clip.role, {})
        audio, words_path = _external(proj, clip.id) if provider == "file" else (None, None)
        stamp = _fingerprint({"version": 1, "provider": provider, "role": clip.role, "settings": role,
                              "text": clip.text}, audio, words_path)
        dest, meta = clip_paths(proj, clip.id)
        if not force and dest.is_file() and dest.stat().st_size and meta.is_file():
            try:
                if json.loads(meta.read_text(encoding="utf-8")).get("fingerprint") == stamp:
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
                    raise ConfigError(f"Edge could not synthesize '{clip.id}': {exc}; retry or use --provider say|file") from exc
            elif provider == "say":
                _say(clip.text, role, root, mp3)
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
                    "duration": duration, "speech_end": speech_end, "words": words, "fingerprint": stamp}
            sidecar = root / "speech.json"
            sidecar.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            mp3.replace(dest)
            sidecar.replace(meta)
        outputs.append(dest)
    return outputs
