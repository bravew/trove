"""Local Qwen CustomVoice presets on Apple Silicon. No hub IDs or reference recordings."""
from __future__ import annotations

import json
import os
import platform
import wave
from importlib import import_module
from pathlib import Path

import numpy as np

from .config import ConfigError


LANGUAGES = {'en': 'English', 'zh': 'Chinese', 'ja': 'Japanese', 'ko': 'Korean', 'fr': 'French',
             'de': 'German', 'es': 'Spanish', 'it': 'Italian', 'pt': 'Portuguese', 'ru': 'Russian'}


def supported_host() -> bool:
    return platform.system() == 'Darwin' and platform.machine().lower() == 'arm64'


def check_folder(model: Path) -> None:
    config = model / 'config.json'
    if (not config.is_file() or not (model / 'speech_tokenizer/config.json').is_file()
            or not any(model.glob('*.safetensors')) or not any(model.glob('speech_tokenizer/*.safetensors'))):
        raise ConfigError(f'{model} is not a complete local Qwen CustomVoice snapshot '
                          '(weights plus speech_tokenizer/). No download was attempted')
    try:
        info = json.loads(config.read_text(encoding='utf-8'))
    except ValueError as exc:
        raise ConfigError(f'{config} is not valid JSON') from exc
    if info.get('model_type') != 'qwen3_tts' or info.get('tts_model_type') != 'custom_voice':
        raise ConfigError('mlx needs Qwen3-TTS CustomVoice MLX weights, not Base or VoiceDesign')


class CustomVoice:
    def __init__(self, model: Path, device: str) -> None:
        if not supported_host() or device != 'metal':
            raise ConfigError('mlx requires native Apple Silicon Python and Metal; use kokoro on CPU instead')
        check_folder(model)
        os.environ['HF_HUB_OFFLINE'] = '1'  # read at import: the loader must never fetch missing files
        try:
            mx = import_module('mlx.core')
            if not mx.metal.is_available() or mx.default_device() != mx.gpu:
                raise ConfigError('mlx needs an available Metal GPU; use kokoro on CPU instead')
            self.model = import_module('mlx_audio.tts.utils').load_model(str(model))
        except (ImportError, OSError) as exc:
            raise ConfigError(f'Cannot load local MLX voice runtime: {exc}. See references/offline-voice.md') from exc

    def write(self, text: str, role: dict, path: Path, language: str) -> None:
        lang = LANGUAGES.get(language.lower().replace('_', '-').split('-')[0])
        if not lang:
            raise ConfigError(f'Unsupported Qwen speech language {language!r}; choose a supported project language')
        speaker = role.get('speaker', 'Vivian' if lang == 'Chinese' else 'Ryan')
        chunks = self.model.generate_custom_voice(text=text, speaker=speaker, language=lang)
        frames = []
        sample_rate = 0
        for chunk in chunks:
            pcm = np.asarray(chunk.audio, dtype=np.float32).reshape(-1)
            if not pcm.size or not np.isfinite(pcm).all() or chunk.sample_rate <= 0:
                raise ConfigError('MLX returned invalid speech samples')
            if sample_rate and chunk.sample_rate != sample_rate:
                raise ConfigError('MLX returned inconsistent sample rates')
            sample_rate = chunk.sample_rate
            frames.append((np.clip(pcm, -1, 1) * 32767).astype('<i2'))
        if not any(np.any(frame) for frame in frames):
            raise ConfigError('MLX returned no audible samples')
        with wave.open(str(path), 'wb') as wav:
            wav.setparams((1, 2, sample_rate, 0, 'NONE', 'not compressed'))
            for frame in frames:
                wav.writeframes(frame.tobytes())
