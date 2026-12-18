"""Isolated per-backend `uv run` ML worker execution for VoiceDub."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from .secrets import SECRET_NAMES


ISOLATED_PYTHON_VERSION = "3.12"

ML_BACKEND_SPECS: dict[str, list[str]] = {
    "demucs": ["demucs>=4.0.1", "soundfile>=0.12.1"],
    "mlx-whisper": ["mlx-whisper>=0.4.0"],
    "mlx-audio": ["mlx-audio>=0.1.0", "soundfile>=0.12.1"],
    "faster-whisper": ["faster-whisper>=1.1.0"],
    # pyannote.audio 4 renamed `use_auth_token` and changed the pipeline output;
    # the worker code targets the 3.x API.
    "pyannote": ["pyannote.audio>=3.3.0,<4"],
    "qwen-tts": ["qwen-tts>=0.1.0", "soundfile>=0.12.1"],
    "f5-tts": ["f5-tts>=1.0.0"],
    "audio-analysis": ["numpy>=1.26.0", "soundfile>=0.12.1"],
}


# Decode child output as UTF-8 on every OS. Without this, Windows decodes with
# the ANSI code page and a CJK path or metadata tag raises UnicodeDecodeError.
TEXT_IO: dict[str, Any] = {"text": True, "encoding": "utf-8", "errors": "replace"}

# PYTHONPATH must not reach a worker: an empty entry (a leading or trailing
# `:`) means "the current directory", so a worker started from inside the
# voicedub package imports voicedub/secrets.py in place of the stdlib module
# and breaks huggingface_hub. PYTHONSTARTUP and PYTHONUSERBASE likewise inject
# the caller's code and packages into an environment meant to be clean.
_ENV_DROP = frozenset(
    (
        "VIRTUAL_ENV",
        "CONDA_PREFIX",
        "PYTHONHOME",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONUSERBASE",
        *SECRET_NAMES,
    )
)


def worker_env() -> dict[str, str]:
    """Return the environment for a third-party ML subprocess.

    Drops the managed API keys (a worker that needs one gets it through its
    payload) and any active virtualenv, so `uv --with` builds a clean one.
    """
    env = {k: v for k, v in os.environ.items() if k not in _ENV_DROP}
    # Avoid numba OpenMP/TBB threading errors on macOS arm64 during word-timestamp DTW
    if platform.system() == "Darwin":
        env["NUMBA_THREADING_LAYER"] = "workqueue"
    else:
        env.setdefault("NUMBA_THREADING_LAYER", "workqueue")
    return env


def uv_path() -> str | None:
    """Return path to `uv` binary on PATH if available."""
    return shutil.which("uv")


def uv_available() -> bool:
    """Return True if `uv` is available on PATH."""
    return uv_path() is not None


def run_isolated_python(
    backend: str,
    script_code: str,
    *,
    payload: dict[str, Any],
    timeout: int | None = None,
    python_version: str = ISOLATED_PYTHON_VERSION,
) -> dict[str, Any]:
    """Run `script_code` inside an isolated `uv run --python 3.12 --with ...` worker.

    Passes `payload` as JSON via a temp input file (argv[1]) and reads the worker's
    JSON result from a temp output file (argv[2]). Keeping one worker invocation per
    stage ensures models are loaded once while avoiding cross-backend dep conflicts.
    """
    if backend not in ML_BACKEND_SPECS:
        raise ValueError(f"Unknown isolated ML backend '{backend}'.")
    uv_bin = uv_path()
    if not uv_bin:
        raise RuntimeError(f"'uv' is required to run isolated backend '{backend}'.")

    packages = ML_BACKEND_SPECS[backend]
    with tempfile.TemporaryDirectory(prefix=f"voicedub-{backend}-") as tmpdir:
        tmp = Path(tmpdir)
        in_json = tmp / "input.json"
        out_json = tmp / "output.json"
        worker_py = tmp / "worker.py"

        in_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        worker_py.write_text(script_code, encoding="utf-8")

        cmd = [uv_bin, "run", "--no-project", "--python", python_version]
        for pkg in packages:
            cmd.extend(["--with", pkg])
        cmd.extend(["python", str(worker_py), str(in_json), str(out_json)])

        proc = subprocess.run(
            cmd,
            capture_output=True,
            check=False,
            env=worker_env(),
            **TEXT_IO,
            timeout=timeout,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout or "").strip()
            raise RuntimeError(
                f"Isolated '{backend}' worker failed (rc={proc.returncode}): {detail[-1200:]}"
            )
        if not out_json.exists():
            raise RuntimeError(
                f"Isolated '{backend}' worker exited 0 but did not write output JSON."
            )
        return json.loads(out_json.read_text(encoding="utf-8"))
