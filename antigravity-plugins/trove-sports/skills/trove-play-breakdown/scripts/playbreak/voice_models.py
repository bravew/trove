"""Opt-in voice model downloads into a folder the user chose, and a registry so later jobs reuse it.

`playbreak voice` only reads the registry; downloads happen in `playbreak models voice` and only
with --yes. Every file is checked against a pinned checksum before the folder is put in place.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tarfile
import urllib.request
from pathlib import Path, PurePosixPath
from urllib.parse import quote

from . import kokoro, mlx_voice
from .config import ConfigError

CATALOG = {
    "kokoro": {"folder": "kokoro-int8-multi-lang-v1_1", "bytes": 147_052_523, "space": 3,
               "about": "Kokoro v1.1 int8, CPU, English and Chinese",
               "url": "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
                      "kokoro-int8-multi-lang-v1_1.tar.bz2",
               "sha256": "259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c"},
    "mlx": {"folder": "Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit", "bytes": 3_080_138_901, "space": 1.05,
            "about": "Qwen3-TTS CustomVoice 8-bit, Apple Silicon Metal",
            "repo": "mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit",
            "revision": "41d3337e8b7f2843a75841595fc14e4b9a7a4b96"},
}
_CHECKS = {"kokoro": lambda path: kokoro.check_folder(path), "mlx": lambda path: mlx_voice.check_folder(path)}
_HUB = "https://huggingface.co"


def human_size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB"


def registry_path() -> Path:
    """Per-user, outside any job or skill install, so every session on this computer shares it."""
    if os.environ.get("PLAYBREAK_CONFIG"):
        return Path(os.environ["PLAYBREAK_CONFIG"]).expanduser()
    base = os.environ.get("APPDATA") if sys.platform == "win32" else os.environ.get("XDG_CONFIG_HOME")
    return Path(base or "~/.config").expanduser() / "playbreak" / "voice-models.json"


def _read() -> dict:
    path = registry_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except ValueError as exc:
        raise ConfigError(f"{path} is not valid JSON; fix or delete it") from exc
    return data if isinstance(data, dict) else {}


def registered(provider: str) -> Path | None:
    value = _read().get(provider)
    return Path(value) if isinstance(value, str) and value else None


def register(provider: str, folder: Path) -> None:
    path, data = registry_path(), _read()
    data[provider] = str(folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def status() -> dict:
    """Registered folder per provider and whether it is complete right now."""
    result = {}
    for provider in CATALOG:
        folder = registered(provider)
        result[provider] = {"folder": str(folder) if folder else None,
                            "ready": bool(folder and _complete(provider, folder))}
    return result


def _complete(provider: str, folder: Path) -> bool:
    try:
        _CHECKS[provider](folder)
        return True
    except ConfigError:
        return False


def _open(url: str):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "playbreak"}), timeout=60)


def _digest(kind: str, size: int):
    digest = hashlib.sha256() if kind == "sha256" else hashlib.sha1()
    if kind == "git":  # Hub blob ids of small files are git object hashes
        digest.update(b"blob %d\0" % size)
    return digest


def _verified(path: Path, size: int, kind: str, expected: str) -> bool:
    if not path.is_file() or path.stat().st_size != size:
        return False
    digest = _digest(kind, size)
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest() == expected


def _download(url: str, path: Path, size: int, kind: str, expected: str, label: str) -> None:
    if _verified(path, size, kind, expected):
        return  # an earlier interrupted run already finished this file
    part = path.with_name(path.name + ".part")
    part.parent.mkdir(parents=True, exist_ok=True)
    digest, done, shown = _digest(kind, size), 0, -1
    try:
        with _open(url) as response, part.open("wb") as fh:
            while chunk := response.read(1 << 20):
                fh.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                tenth = done * 10 // max(size, 1)
                if size > 50_000_000 and tenth != shown:
                    shown = tenth
                    print(f"  {label}: {human_size(done)} of {human_size(size)}", file=sys.stderr, flush=True)
    except OSError as exc:  # URLError and HTTPError are OSErrors
        raise ConfigError(f"download of {label} failed: {exc}. Rerun the same command to continue") from exc
    if done != size or digest.hexdigest() != expected:
        part.unlink(missing_ok=True)
        raise ConfigError(f"{label} did not match its pinned checksum; nothing was installed")
    part.replace(path)


def _fetch_kokoro(entry: dict, staging: Path, free: int) -> Path:
    if not hasattr(tarfile, "data_filter"):
        raise ConfigError("safe archive extraction needs Python 3.11.4 or newer")
    archive = staging / "model.tar.bz2"
    _download(entry["url"], archive, entry["bytes"], "sha256", entry["sha256"], entry["folder"])
    unpacked = staging / "unpacked"
    shutil.rmtree(unpacked, ignore_errors=True)
    with tarfile.open(archive, "r:bz2") as tar:
        need = sum(member.size for member in tar.getmembers())
        if need > free:
            raise ConfigError(f"unpacking needs {human_size(need)} but only {human_size(free)} is free")
        tar.extractall(unpacked, filter="data")
    tops = list(unpacked.iterdir())
    return tops[0] if len(tops) == 1 and tops[0].is_dir() else unpacked


def _fetch_mlx(entry: dict, staging: Path) -> Path:
    repo, revision = entry["repo"], entry["revision"]
    listing = f"{_HUB}/api/models/{repo}/revision/{revision}?blobs=true"
    try:
        with _open(listing) as response:
            siblings = json.load(response).get("siblings") or []
    except (OSError, ValueError) as exc:
        raise ConfigError(f"could not list {repo} files: {exc}") from exc
    for item in siblings:
        name = str(item.get("rfilename", ""))
        parts = PurePosixPath(name).parts
        if not parts or name.startswith("/") or ".." in parts or "\\" in name:
            raise ConfigError(f"refusing unsafe file name {name!r} in {repo}")
        if name == ".gitattributes":
            continue
        lfs = item.get("lfs") or {}
        kind, expected, size = (("sha256", lfs["sha256"], int(lfs["size"])) if lfs.get("sha256")
                                else ("git", item.get("blobId"), int(item.get("size", -1))))
        if not expected or size < 0:
            raise ConfigError(f"{repo} listing has no checksum for {name}")
        _download(f"{_HUB}/{repo}/resolve/{revision}/{quote(name)}", staging.joinpath(*parts),
                  size, kind, expected, name)
    return staging


def prepare(provider: str, directory: Path, confirmed: bool) -> Path | None:
    """Reuse or download `provider`'s model under `directory`; returns None when only planning."""
    entry = CATALOG[provider]
    root = Path(directory).expanduser().resolve()
    dest = root / entry["folder"]
    for candidate in (root, dest):
        if candidate.is_dir() and _complete(provider, candidate):
            register(provider, candidate)
            print(f"Reusing the {provider} model in {candidate}; registered in {registry_path()}")
            return candidate
    if dest.exists():
        raise ConfigError(f"{dest} exists but is not a complete {provider} model; "
                          "choose another folder or remove it yourself")
    parent = root if root.is_dir() else root.parent
    if not parent.is_dir():
        raise ConfigError(f"{parent} does not exist; is the drive connected?")
    free = shutil.disk_usage(parent).free
    need = int(entry["bytes"] * entry["space"])
    source = entry.get("url") or f"{_HUB}/{entry['repo']} at {entry['revision'][:12]}"
    print(f"Model:       {entry['about']}\nDownload:    {human_size(entry['bytes'])} from {source}\n"
          f"Save to:     {dest}\nFree space:  {human_size(free)} (needs about {human_size(need)})\n"
          f"Registry:    {registry_path()}")
    if need > free:
        raise ConfigError(f"not enough free space in {parent}; choose a folder on another drive")
    if not confirmed:
        print("Nothing was downloaded. Ask the user to approve this size and folder, "
              "then rerun with --yes.")
        return None
    staging = root / f".{entry['folder']}.partial"  # same drive, so the final move is a rename
    staging.mkdir(parents=True, exist_ok=True)
    folder = _fetch_kokoro(entry, staging, free) if provider == "kokoro" else _fetch_mlx(entry, staging)
    _CHECKS[provider](folder)
    folder.rename(dest)
    shutil.rmtree(staging, ignore_errors=True)
    register(provider, dest)
    print(f"Saved the {provider} model to {dest}; registered in {registry_path()}")
    return dest
