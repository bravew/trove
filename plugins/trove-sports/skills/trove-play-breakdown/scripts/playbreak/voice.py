"""Generate independent commentary clips and source-of-timing metadata."""
from __future__ import annotations

import asyncio
import difflib
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import tempfile
from importlib import import_module
from pathlib import Path

import aiohttp
import numpy as np
from edge_tts import Communicate
from edge_tts.exceptions import EdgeTTSException

from . import captions, voice_models, windows_voice
from .config import ConfigError, Project, speaks
from .kokoro import Kokoro
from .mlx_voice import CustomVoice
from .media import need
from .timeline import Clip, _fake_words, clip_paths, clips_of, norm_word

PROVIDERS = ("edge", "offline", "say", "sapi", "mlx", "kokoro", "file")
# A brisk reporter read for portrait shorts. MLX uses `instruct` for sports-reporter energy and pace;
# supplied files keep theirs.
REPORTER = {"rate": "+18%", "pitch": "+2Hz", "say_rate": 205, "windows_rate": 2, "kokoro_speed": 1.12}
MLX_REPORTER_INSTRUCT = {
    "en": ("Excited, fast-paced sports reporter, American English. Crisp lively play-by-play with rising pitch, "
           "quick crisp phrasing, energetic emphasis and very short pauses."),
    "zh": "充满活力的体育解说员，语速紧凑干脆，重点突出，停顿简短自然。",
    "es": "Reportero deportivo enérgico y ágil, con énfasis vivo, articulación clara y pausas muy breves.",
    "fr": "Journaliste sportif énergique et rythmé, phrasé vif, emphase claire et pauses très courtes.",
    "ja": "活気がありテンポの良いスポーツ実況アナウンサー。歯切れ良くメリハリをつけ、間を短く。",
}
_WHISPER_PREFERENCE = ("medium", "small", "base", "large-v3", "large-v2", "tiny")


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


def _apply_tempo(source: Path, dest: Path, tempo: float) -> None:
    if not math.isfinite(tempo) or not 0.85 <= tempo <= 1.25:
        raise ConfigError("voice tempo must be between 0.85 and 1.25")
    _run([need("ffmpeg"), "-v", "error", "-y", "-i", str(source), "-map", "0:a:0",
          "-af", f"atempo={tempo:.4f}", "-c:a", "libmp3lame", "-q:a", "2", str(dest)])


def apply_pronounce(text: str, mapping: dict[str, str] | None) -> str:
    """Substitute phonetic hints for TTS synthesis only, leaving captions and SRT spelled as authored."""
    if not mapping:
        return text
    out = text
    for term in sorted(mapping, key=len, reverse=True):
        spoken = str(mapping[term]).strip()
        if not term or not spoken:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(str(term))}(?!\w)", re.IGNORECASE)
        out = pattern.sub(spoken, out)
    return out


def _pronounce_map(proj: Project, role: dict) -> dict[str, str]:
    merged: dict[str, str] = {}
    for layer in (proj.voice.get("pronounce"), role.get("pronounce")):
        if isinstance(layer, dict):
            for k, v in layer.items():
                if isinstance(k, str) and isinstance(v, str) and k.strip() and v.strip():
                    merged[k.strip()] = v.strip()
    return merged


def _whisper_snapshot(configured: str | None = None) -> Path | None:
    """Find an already-downloaded local faster-whisper snapshot without touching the network."""
    if configured:
        try:
            path = Path(configured).expanduser()
            return path if (path / "model.bin").is_file() else None
        except OSError:
            return None
    roots: list[Path] = []
    for env_key in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        val = os.environ.get(env_key)
        if val:
            roots.append(Path(val).expanduser())
    if os.environ.get("HF_HOME"):
        roots.append(Path(os.environ["HF_HOME"]).expanduser() / "hub")
    roots.append(Path.home() / ".cache" / "huggingface" / "hub")
    # Also scan mounted external volumes that hold a shared Hugging Face cache beside local models.
    try:
        saved_mlx = voice_models.registered("mlx")
    except (OSError, ConfigError):
        saved_mlx = None
    if saved_mlx is not None:
        for parent in saved_mlx.parents:
            if parent.name == "hub":
                roots.append(parent)
                break
    seen: set[Path] = set()
    candidates: list[tuple[int, Path]] = []
    for root in roots:
        if root in seen:
            continue
        seen.add(root)
        try:
            if not root.is_dir():
                continue
            model_dirs = list(root.glob("models--Systran--faster-whisper-*"))
        except OSError:
            continue
        for model_dir in model_dirs:
            try:
                snap_root = model_dir / "snapshots"
                snaps = sorted(snap_root.glob("*")) if snap_root.is_dir() else []
                valid = [s for s in snaps if (s / "model.bin").is_file()]
            except OSError:
                continue
            if not valid:
                continue
            name = model_dir.name.lower()
            rank = next((i for i, tag in enumerate(_WHISPER_PREFERENCE) if tag in name), len(_WHISPER_PREFERENCE))
            candidates.append((rank, valid[-1]))
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def _align_words_to_script(text: str, asr_words: list[tuple[str, float, float]], duration: float,
                           pronounce: dict[str, str] | None = None, report: dict | None = None) -> list[dict] | None:
    """Map ASR word timestamps back onto exact authored script words; return None on poor match.

    When `report` is given, its "accuracy" is set to how closely the ASR heard the script (0..1)."""
    raw_tokens = [tok for tok in text.split() if norm_word(tok)]
    if not raw_tokens or not asr_words:
        return None
    asr_clean = [(norm_word(w), max(0.0, float(a)), min(duration, float(b)))
                 for w, a, b in asr_words if norm_word(w) and float(b) > float(a)]
    if not asr_clean:
        return None
    # Expand hyphenated/multi-word phonetic hints into sub-words linked back to their parent script token.
    sub_keys: list[str] = []
    sub_owner: list[int] = []
    for idx, tok in enumerate(raw_tokens):
        spoken = apply_pronounce(tok, pronounce)
        parts = [norm_word(p) for p in re.split(r"[\s\-/—–]+", spoken) if norm_word(p)]
        if not parts:
            parts = [norm_word(tok)]
        for part in parts:
            sub_keys.append(part)
            sub_owner.append(idx)
    asr_keys = [w for w, _, _ in asr_clean]
    char_ratio = difflib.SequenceMatcher(None, "".join(sub_keys), "".join(asr_keys), autojunk=False).ratio()
    matcher = difflib.SequenceMatcher(None, sub_keys, asr_keys, autojunk=False)
    if report is not None:
        report["accuracy"] = max(matcher.ratio(), char_ratio)
    if max(matcher.ratio(), char_ratio) < 0.72:
        return None
    sub_mapped: list[tuple[float, float] | None] = [None] * len(sub_keys)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for di in range(i2 - i1):
                _, a, b = asr_clean[j1 + di]
                sub_mapped[i1 + di] = (a, b)
        elif tag == "replace" and i2 > i1 and j2 > j1:
            span_a = asr_clean[j1][1]
            span_b = asr_clean[j2 - 1][2]
            weights = [max(1, len(sub_keys[k])) for k in range(i1, i2)]
            total_w = sum(weights)
            cursor = span_a
            for k, wt in zip(range(i1, i2), weights):
                step = (span_b - span_a) * wt / total_w
                sub_mapped[k] = (cursor, cursor + step)
                cursor += step
    # Merge sub-word spans back to parent script tokens.
    mapped: list[tuple[float, float] | None] = [None] * len(raw_tokens)
    for owner, span in zip(sub_owner, sub_mapped):
        if span is None:
            continue
        cur = mapped[owner]
        mapped[owner] = span if cur is None else (min(cur[0], span[0]), max(cur[1], span[1]))
    # Interpolate any unmatched script words cleanly between neighbouring anchors.
    anchored = [i for i, span in enumerate(mapped) if span is not None]
    if not anchored:
        return None
    for i in range(len(mapped)):
        if mapped[i] is not None:
            continue
        prev = max((k for k in anchored if k < i), default=None)
        nxt = min((k for k in anchored if k > i), default=None)
        t0 = mapped[prev][1] if prev is not None else 0.0
        t1 = mapped[nxt][0] if nxt is not None else duration
        run_a = (prev + 1) if prev is not None else 0
        run_b = nxt if nxt is not None else len(mapped)
        step = max(0.01, (t1 - t0) / max(1, run_b - run_a))
        idx = i - run_a
        mapped[i] = (t0 + idx * step, min(duration, t0 + (idx + 1) * step))
    words: list[dict] = []
    last = 0.0
    for tok, span in zip(raw_tokens, mapped):
        assert span is not None
        a = max(last, min(duration, span[0]))
        b = max(a + 0.01, min(duration, span[1]))
        if a >= duration:
            a = max(last, duration - 0.01)
            b = duration
        words.append({"w": tok, "t": round(a, 4), "d": round(max(0.005, b - a), 4)})
        last = a
    return words if captions.align(text, words) is not None else None


class _LocalAligner:
    """Optional offline faster-whisper word aligner for local TTS takes."""

    def __init__(self, model_dir: Path) -> None:
        os.environ["HF_HUB_OFFLINE"] = "1"
        cls = import_module("faster_whisper").WhisperModel
        self.model = cls(str(model_dir), device="cpu", compute_type="int8", local_files_only=True)

    def align(self, audio_path: Path, text: str, language: str, duration: float,
              pronounce: dict[str, str] | None = None, report: dict | None = None) -> list[dict] | None:
        raw = subprocess.run([need("ffmpeg"), "-v", "error", "-i", str(audio_path), "-ac", "1",
                              "-ar", "16000", "-f", "f32le", "-"], check=True, capture_output=True).stdout
        pcm = np.frombuffer(raw, dtype="<f4")
        if not pcm.size:
            return None
        lang = language.lower().replace("_", "-").split("-")[0]
        segments, _ = self.model.transcribe(pcm, language=lang, word_timestamps=True, initial_prompt=text[:200])
        asr_words = [(w.word.strip(), float(w.start), float(w.end))
                     for seg in segments for w in (seg.words or []) if w.word and w.word.strip()]
        return _align_words_to_script(text, asr_words, duration, pronounce, report)


def _open_aligner(proj: Project) -> _LocalAligner | None:
    cfg = proj.voice.get("align", "auto")
    if cfg is False:
        return None
    snap = _whisper_snapshot(proj.voice.get("align_model"))
    if snap is None:
        if cfg is True:
            raise ConfigError("voice.align is true, but no local faster-whisper model was found (set voice.align_model)")
        return None
    try:
        return _LocalAligner(snap)
    except (ImportError, OSError) as exc:
        if cfg is True:
            raise ConfigError(f"voice.align requires faster-whisper ({exc})") from exc
        return None


MAX_TAKES = 12


def _take_metrics(audio: Path, words: list[dict] | None, accuracy: float, duration: float) -> dict:
    """What a listener hears in one take: script accuracy, dead air between words, pace, loudness."""
    raw = subprocess.run([need("ffmpeg"), "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000",
                          "-f", "f32le", "-"], check=True, capture_output=True).stdout
    pcm = np.frombuffer(raw, dtype="<f4")
    frames = pcm[:len(pcm) // 400 * 400].reshape(-1, 400) if pcm.size >= 400 else pcm.reshape(1, -1)
    rms = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1)) if frames.size else np.zeros(1)
    voiced = rms[rms > 0.01]
    loud = float(20 * np.log10(np.mean(voiced))) if voiced.size else -90.0
    gaps = [b["t"] - (a["t"] + a["d"]) for a, b in zip(words or [], (words or [])[1:])]
    end = min(duration, max(w["t"] + w["d"] for w in words)) if words else duration
    return {"aligned": bool(words), "accuracy": round(accuracy, 4), "speech_end": round(end, 3),
            "excess_gap": round(sum(max(0.0, g - 0.3) for g in gaps), 3), "rms_db": round(loud, 2)}


def choose_take(takes: list[dict]) -> int:
    """Index of the take to keep: aligned first, then accurate, gap-free, brisk and energetic."""
    end0 = min(t["speech_end"] for t in takes) or 1.0
    loud = max(t["rms_db"] for t in takes)
    for t in takes:
        t["score"] = round(100 * t["accuracy"] - 60 * t["excess_gap"] - 25 * (t["speech_end"] / end0 - 1)
                           + 1.5 * (t["rms_db"] - loud), 3)
    pool = [i for i, t in enumerate(takes) if t["aligned"]] or list(range(len(takes)))
    best = max(pool, key=lambda i: (takes[i]["score"], -i))
    takes[best]["chosen"] = True
    return best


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


def sha256(path: Path) -> str:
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
        if (self.provider == "mlx" and getattr(self.proj, "portrait", None) is not None
                and self.proj.voice.get("style", "reporter") != "neutral"):
            lang = self.proj.language.lower().replace("_", "-").split("-")[0]
            role = {**role}
            if "instruct" not in role:
                role["instruct"] = MLX_REPORTER_INSTRUCT.get(lang, MLX_REPORTER_INSTRUCT["en"])
            if "trim_silence" not in role:
                role["trim_silence"] = True
        pronounce = _pronounce_map(self.proj, role)
        audio, words = _external(self.proj, clip.id) if self.provider == "file" else (None, None)
        extra = {**self.extra, **({"pronounce": pronounce} if pronounce else {})}
        stamp = _fingerprint({"version": 1, "provider": self.provider, "role": clip.role, "settings": role,
                              "text": clip.text, **extra}, audio, words)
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
    if data.get("fingerprint") != takes.resolve(clip)[3] or data.get("audio_sha256") != sha256(dest):
        raise stale
    return data


def generate(proj: Project, provider: str | None = None, force: bool = False) -> list[Path]:
    takes = _Takes(proj, provider or proj.voice.get("provider", "edge"))
    provider, model, device = takes.provider, takes.model, takes.device
    engine = None
    aligner = None
    aligner_checked = False
    jobs = [clip for i, spec in enumerate(proj.spec.get("segments") or [], 1)
            for clip in clips_of(spec, str(spec.get("id") or f"seg{i:02d}"))]
    if len({clip.id for clip in jobs}) != len(jobs):
        raise ConfigError("duplicate voice clip id: check segment ids and call ids")
    outputs = []
    for clip in jobs:
        role, audio, words_path, stamp = takes.resolve(clip)
        pronounce = _pronounce_map(proj, role)
        spoken_text = apply_pronounce(clip.text, pronounce)
        tempo = float(role["tempo"]) if role.get("tempo") is not None else None
        dest, meta = clip_paths(proj, clip.id)
        count = role.get("takes", 1)
        if type(count) is not int or not 1 <= count <= MAX_TAKES:
            raise ConfigError(f"voice role '{clip.role}'.takes must be an integer 1..{MAX_TAKES}")
        if not force and dest.is_file() and dest.stat().st_size and meta.is_file():
            try:
                saved = json.loads(meta.read_text(encoding="utf-8"))
                # Portrait plans also verify the audio bytes; refresh sidecars that cannot be verified.
                if saved.get("fingerprint") == stamp and (getattr(proj, "portrait", None) is None
                                                          or saved.get("audio_sha256") == sha256(dest)):
                    outputs.append(dest)
                    continue
            except (ValueError, AttributeError):
                pass  # Regenerate incomplete or obsolete metadata.
        with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
            root = Path(tmp)
            mp3 = root / "speech.mp3"
            words = []
            picked: list[dict] | None = None
            scored: list[dict] = []
            if provider == "edge":
                try:
                    words = asyncio.run(_edge(spoken_text, role, mp3))
                    if pronounce and words and captions.align(clip.text, words) is None:
                        words = _align_words_to_script(clip.text, [(w["w"], w["t"], w["t"] + w["d"]) for w in words],
                                                       _duration(mp3), pronounce) or []
                except (aiohttp.ClientError, EdgeTTSException, OSError, TimeoutError) as exc:
                    raise ConfigError(f"Edge could not synthesize '{clip.id}': {exc}; retry or use --provider offline, kokoro or file") from exc
            elif provider == "say":
                _say(spoken_text, role, root, mp3)
                if tempo is not None and abs(tempo - 1.0) > 1e-4:
                    sped = root / "speech_tempo.mp3"
                    _apply_tempo(mp3, sped, tempo)
                    sped.replace(mp3)
            elif provider in ("sapi", "mlx", "kokoro"):
                wav = root / "speech.wav"
                if provider == "sapi":
                    windows_voice.write(spoken_text, role, wav, proj.language)
                elif provider == "mlx" and count > 1:
                    if not aligner_checked:
                        aligner = _open_aligner(proj)
                        aligner_checked = True
                    if aligner is None:
                        raise ConfigError("voice takes > 1 rate each take with local faster-whisper; "
                                          "set voice.align_model or use takes: 1")
                    engine = engine or CustomVoice(model, device)
                    base = int(role.get("seed", 7))
                    found = []
                    for k in range(count):
                        seed = base + 101 * k
                        take_wav, take_mp3 = root / f"take{k}.wav", root / f"take{k}.mp3"
                        engine.write(spoken_text, {**role, "seed": seed}, take_wav, proj.language)
                        if tempo is not None and abs(tempo - 1.0) > 1e-4:
                            _apply_tempo(take_wav, take_mp3, tempo)
                        else:
                            _convert(take_wav, take_mp3)
                        length = _duration(take_mp3)
                        heard = {"accuracy": 0.0}
                        got = aligner.align(take_mp3, clip.text, proj.language, length, pronounce, heard)
                        scored.append({"seed": seed, **_take_metrics(take_mp3, got, heard["accuracy"], length)})
                        found.append((take_mp3, got))
                    best = choose_take(scored)
                    found[best][0].replace(mp3)
                    picked = found[best][1]
                elif provider == "mlx":
                    engine = engine or CustomVoice(model, device)
                    engine.write(spoken_text, role, wav, proj.language)
                else:
                    engine = engine or Kokoro(model, device)
                    engine.write(spoken_text, role, wav)
                if scored:
                    pass  # The chosen take is already in place.
                elif tempo is not None and abs(tempo - 1.0) > 1e-4:
                    _apply_tempo(wav, mp3, tempo)
                else:
                    _convert(wav, mp3)
            else:
                if audio in (dest, meta) or words_path in (dest, meta):
                    raise ConfigError(f"file provider input for '{clip.id}' must be separate from generated vo/ files")
                _convert(audio, mp3)
            duration = _duration(mp3)
            timing = "edge" if provider == "edge" else "provided" if words_path else "estimated"
            if words_path is not None:
                words = _read_words(words_path, duration)
            elif picked:
                words, timing = picked, "aligned"
            elif provider in ("say", "sapi", "mlx", "kokoro") and not scored:
                if not aligner_checked:
                    aligner = _open_aligner(proj)
                    aligner_checked = True
                if aligner is not None:
                    aligned = aligner.align(mp3, clip.text, proj.language, duration, pronounce)
                    if aligned:
                        words = aligned
                        timing = "aligned"
            if not words:
                words = _fake_words(clip.text, duration)
                if timing == "edge":
                    timing = "estimated"
            speech_end = min(duration, max(w["t"] + w["d"] for w in words)) if words else duration
            data = {"provider": provider, "role": clip.role, "text": clip.text, "timing": timing,
                    "duration": duration, "speech_end": speech_end, "words": words, "fingerprint": stamp,
                    "requested": takes.requested, "audio_sha256": sha256(mp3)}
            if scored:
                data["takes"] = scored
            sidecar = root / "speech.json"
            sidecar.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            mp3.replace(dest)
            sidecar.replace(meta)
        outputs.append(dest)
    return outputs
