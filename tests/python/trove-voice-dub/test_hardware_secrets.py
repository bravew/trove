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
