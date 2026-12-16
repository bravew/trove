#!/usr/bin/env python3
"""Generate instrumental background music WAV tracks using MusicGen Stereo Small.

Run with a Python environment that has torch, transformers, scipy, and numpy installed
(with automatic MPS -> CPU fallback on Apple Silicon).
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import numpy as np
import scipy.io.wavfile as wavfile

STYLE_PRESETS = {
    "teen-pop": (
        "Upbeat aesthetic modern pop instrumental for a teen baking vlog, "
        "catchy bright synth plucks, groovy clean electric guitar riffs, "
        "snappy punchy pop drums, warm bouncy bassline, "
        "sunny cheerful energetic 118 BPM vibe, studio mixed, no vocals"
    ),
    "cozy-jazz": (
        "Warm upbeat acoustic jazz trio for a cozy kitchen cooking show, "
        "brushed snare drums, walking upright bass, playful nylon guitar and warm Rhodes chords, "
        "112 BPM, organic documentary studio mix, instrumental only, no vocals"
    ),
    "lofi-kitchen": (
        "Relaxed warm lo-fi chillhop beat for a relaxing baking tutorial, "
        "mellow electric piano chords, crisp finger snaps, warm vinyl bassline, "
        "94 BPM, clean studio mix, instrumental only, no vocals"
    ),
}


def run_generation(
    model_id: str,
    prompt: str,
    tokens: int,
    seed: int,
    guidance: float,
    device: str,
) -> tuple[np.ndarray, int]:
    """Generate stereo BGM waveform array from a text prompt."""
    import torch
    from transformers import AutoProcessor, MusicgenForConditionalGeneration

    processor = AutoProcessor.from_pretrained(model_id)
    model = MusicgenForConditionalGeneration.from_pretrained(
        model_id, torch_dtype=torch.float32
    ).to(device)
    model.eval()

    inputs = processor(text=[prompt], padding=True, return_tensors="pt").to(device)

    torch.manual_seed(seed)
    with torch.no_grad():
        audio_values = model.generate(
            **inputs,
            do_sample=True,
            max_new_tokens=tokens,
            guidance_scale=guidance,
        )

    sr = int(model.config.audio_encoder.sampling_rate)
    audio_np = audio_values[0].detach().cpu().numpy().T  # (samples, 2)
    return audio_np, sr


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Generate instrumental kitchen BGM WAV with MusicGen."
    )
    parser.add_argument("--out", required=True, help="Output stereo WAV file path")
    parser.add_argument(
        "--style",
        choices=sorted(STYLE_PRESETS.keys()),
        default="teen-pop",
        help="Built-in mood preset when --prompt is omitted (default teen-pop)",
    )
    parser.add_argument("--prompt", help="Custom MusicGen text prompt (overrides --style)")
    parser.add_argument(
        "--tokens",
        type=int,
        default=1500,
        help="Max new tokens (~50/s, default 1500 ≈ 30s loopable clip)",
    )
    parser.add_argument("--seed", type=int, default=42, help="Random seed (default 42)")
    parser.add_argument(
        "--guidance",
        type=float,
        default=3.2,
        help="Classifier-free guidance scale (default 3.2)",
    )
    parser.add_argument(
        "--model",
        default="facebook/musicgen-stereo-small",
        help="HuggingFace model ID (default facebook/musicgen-stereo-small)",
    )
    args = parser.parse_args()

    prompt = args.prompt.strip() if args.prompt else STYLE_PRESETS[args.style]
    out_path = Path(args.out).expanduser().resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    import torch

    device = "mps" if torch.backends.mps.is_available() else "cpu"
    print(f"Generating MusicGen ({args.style}) on {device} (tokens={args.tokens}, seed={args.seed})...")
    t0 = time.time()

    try:
        audio_np, sr = run_generation(
            args.model, prompt, args.tokens, args.seed, args.guidance, device
        )
        if not np.isfinite(audio_np).all():
            raise RuntimeError("Non-finite samples produced on MPS")
    except Exception as exc:
        if device != "cpu":
            print(f"[warn] MPS failed ({exc}); retrying on CPU...")
            audio_np, sr = run_generation(
                args.model, prompt, args.tokens, args.seed, args.guidance, "cpu"
            )
        else:
            raise

    peak = float(np.max(np.abs(audio_np)))
    if peak > 0:
        audio_np = audio_np * (0.92 / peak)

    pcm16 = np.clip(audio_np * 32767.0, -32768, 32767).astype(np.int16)
    wavfile.write(str(out_path), rate=sr, data=pcm16)

    dur = pcm16.shape[0] / sr
    print(f"Saved {dur:.2f}s stereo WAV ({sr} Hz) in {time.time() - t0:.1f}s -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
