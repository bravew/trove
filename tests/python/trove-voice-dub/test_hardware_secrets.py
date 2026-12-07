"""Tests for hardware detection and secure secret management."""

from __future__ import annotations

import os
from pathlib import Path

from voicedub.hardware import detect_hardware, recommend_tier
from voicedub.secrets import delete_key, key_status, mask_secret, set_key


def test_detect_hardware_and_recommend() -> None:
    hw = detect_hardware()
    assert hw["os"]
    assert hw["ffmpeg"] is not None
    assert hw["ffprobe"] is not None
    assert isinstance(hw["backends"], dict)

    rec = recommend_tier(hw)
    assert rec["tier"] in ("tier1-apple-silicon", "tier1-cuda", "tier0-keyless")
    assert rec["time_stretch"] in ("rubberband", "atempo")


def test_mask_secret_never_leaks_full_value() -> None:
    assert mask_secret(None) == ""
    assert mask_secret("abc") == "****"
    assert mask_secret("hf_1234567890abcd") == "****abcd"


def test_key_status_masks_and_warns_on_world_readable_env(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("HF_TOKEN", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text("HF_TOKEN=hf_super_secret_token_9876\n", encoding="utf-8")
    os.chmod(env_file, 0o644)

    try:
        st = key_status(tmp_path, check_store=False)
        hf_entry = next(k for k in st["keys"] if k["name"] == "HF_TOKEN")
        assert hf_entry["configured"] is True
        assert hf_entry["masked"] == "****9876"
        assert "super_secret" not in str(st)
        assert any("chmod 600" in w for w in st["warnings"])
    finally:
        monkeypatch.delenv("HF_TOKEN", raising=False)


def test_set_and_delete_key_refuse_non_tty(monkeypatch) -> None:
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert set_key("HF_TOKEN") == 2
    assert delete_key("HF_TOKEN") == 2


def test_dotenv_handles_bom_utf16_and_inline_comments(tmp_path: Path) -> None:
    from voicedub.secrets import _parse_dotenv

    bom = tmp_path / "bom.env"
    bom.write_bytes("HF_TOKEN=hf_bom1234\n".encode("utf-8-sig"))
    assert _parse_dotenv(bom) == {"HF_TOKEN": "hf_bom1234"}

    utf16 = tmp_path / "utf16.env"  # what PowerShell 5.1 `>` writes
    utf16.write_bytes("HF_TOKEN=hf_wide5678\r\n".encode("utf-16"))
    assert _parse_dotenv(utf16) == {"HF_TOKEN": "hf_wide5678"}

    comments = tmp_path / "comments.env"
    comments.write_text(
        'OPENAI_API_KEY=sk-abc # personal key\nHF_TOKEN="hf_x#y" # quoted\nGEMINI_API_KEY=g#1\n',
        encoding="utf-8",
    )
    assert _parse_dotenv(comments) == {
        "OPENAI_API_KEY": "sk-abc",
        "HF_TOKEN": "hf_x#y",
        "GEMINI_API_KEY": "g#1",
    }


def test_credential_store_and_version_probe_timeouts_degrade_to_none(monkeypatch) -> None:
    import subprocess

    from voicedub import hardware, secrets

    def hang(cmd, **kwargs):
        raise subprocess.TimeoutExpired(cmd, kwargs.get("timeout", 5))

    monkeypatch.setattr(subprocess, "run", hang)
    for system in ("Darwin", "Linux"):
        monkeypatch.setattr(secrets.platform, "system", lambda system=system: system)
        assert secrets._read_credential_store("HF_TOKEN") is None
    assert hardware._run_version(["nvidia-smi"]) is None
    assert hardware._ffmpeg_has_filter("ffmpeg", "rubberband") is False


def test_ml_workers_never_inherit_managed_api_keys(monkeypatch) -> None:
    from voicedub.runners import worker_env
    from voicedub.secrets import SECRET_NAMES

    for name in SECRET_NAMES:
        monkeypatch.setenv(name, "secret-value")
    monkeypatch.setenv("VIRTUAL_ENV", "/some/venv")
    monkeypatch.setenv("VOICEDUB_KEEP_ME", "1")
    env = worker_env()
    assert not set(SECRET_NAMES) & set(env)
    assert "VIRTUAL_ENV" not in env
    assert env["VOICEDUB_KEEP_ME"] == "1"


def test_ml_workers_never_inherit_the_callers_python_path(monkeypatch) -> None:
    # An empty PYTHONPATH entry is the current directory: from inside the
    # voicedub package it shadowed stdlib `secrets` in the mlx-audio worker.
    from voicedub.runners import worker_env

    monkeypatch.setenv("PYTHONPATH", ":/some/other/project")
    monkeypatch.setenv("PYTHONSTARTUP", "/home/me/.pythonrc")
    monkeypatch.setenv("PYTHONUSERBASE", "/home/me/.local")
    env = worker_env()
    assert "PYTHONPATH" not in env
    assert "PYTHONSTARTUP" not in env
    assert "PYTHONUSERBASE" not in env


def test_pyannote_worker_is_pinned_below_4() -> None:
    from voicedub.runners import ML_BACKEND_SPECS

    assert ML_BACKEND_SPECS["pyannote"] == ["pyannote.audio>=3.3.0,<4"]
