"""Private worker: read mono f32le 16 kHz on stdin, emit sample ranges on stdout."""

from __future__ import annotations

import hashlib
import json
import sys
from importlib.metadata import distribution

import torch
from silero_vad import get_speech_timestamps, load_silero_vad


def detect() -> None:
    # uv.lock authenticates the wheel; recheck the installed JIT before loading.
    package = distribution("silero-vad")
    if package.version != "6.3" or torch.__version__.split("+")[0] != "2.11.0":
        raise RuntimeError("unrecognized VAD environment")
    model_path = next(p for p in package.files or () if str(p) == "silero_vad/data/silero_vad.jit")
    digest = hashlib.sha256(model_path.read_binary()).digest()
    if digest.hex() != "07b3e9d41c520f59db3ca3f38fb944eb87e641bc3108ba14254f062b3fd9b24a":
        raise RuntimeError("Silero VAD weight checksum mismatch")
    torch.set_num_threads(1)
    model = load_silero_vad(onnx=False)
    if sys.argv[1:] == ["--check"]:
        print(json.dumps({"silero": package.version, "torch": torch.__version__, "sha256": digest.hex()}))
        return
    samples = torch.frombuffer(bytearray(sys.stdin.buffer.read()), dtype=torch.float32)
    speech = get_speech_timestamps(samples, model, sampling_rate=16000, return_seconds=False)
    print(json.dumps([[int(row["start"]), int(row["end"])] for row in speech]))


if __name__ == "__main__":
    detect()
