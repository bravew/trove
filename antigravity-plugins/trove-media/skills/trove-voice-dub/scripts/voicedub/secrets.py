"""Secure API key / token management using OS credential stores and .env checks."""

from __future__ import annotations

import os
import platform
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any


CREDENTIAL_SERVICE = "voicedub"
SECRET_NAMES: tuple[str, ...] = (
    "HF_TOKEN",
    "GEMINI_API_KEY",
    "ELEVENLABS_API_KEY",
    "OPENAI_API_KEY",
)


def mask_secret(value: str | None) -> str:
    """Return a masked representation showing at most the last 4 characters."""
    if not value:
        return ""
    if len(value) <= 4:
        return "****"
    return f"****{value[-4:]}"


def _windows_secret_path(name: str) -> Path:
    appdata = os.environ.get("APPDATA") or str(Path.home())
    return Path(appdata) / CREDENTIAL_SERVICE / f"{name}.dpapi"


def _read_credential_store(name: str) -> str | None:
    system = platform.system()
    if system == "Darwin":
        try:
            proc = subprocess.run(
                ["security", "find-generic-password", "-s", CREDENTIAL_SERVICE, "-a", name, "-w"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=5,
            )
            if proc.returncode == 0:
                val = proc.stdout.strip()
                return val or None
        except (OSError, subprocess.SubprocessError):
            return None
    elif system == "Windows":
        file = _windows_secret_path(name)
        if not file.exists():
            return None
        script = (
            "$s = Get-Content -Raw -LiteralPath $env:VOICEDUB_SECRET_FILE | ConvertTo-SecureString; "
            "$b = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($s); "
            "try { [Runtime.InteropServices.Marshal]::PtrToStringBSTR($b) } "
            "finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($b) }"
        )
        try:
            proc = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", script],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                env={**os.environ, "VOICEDUB_SECRET_FILE": str(file)},
                timeout=10,
            )
            if proc.returncode == 0:
                val = proc.stdout.strip()
                return val or None
        except (OSError, subprocess.SubprocessError):
            return None
    else:
        try:
            proc = subprocess.run(
                ["secret-tool", "lookup", "service", CREDENTIAL_SERVICE, "account", name],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=5,
            )
            if proc.returncode == 0:
                val = proc.stdout.strip()
                return val or None
        except (OSError, subprocess.SubprocessError):
            return None
    return None


def _read_dotenv_text(env_path: Path) -> str:
    """Decode a .env file, honoring the BOMs Windows editors and PowerShell write."""
    raw = env_path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8-sig", errors="replace")


def _parse_dotenv(env_path: Path) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not env_path.is_file():
        return parsed
    for raw_line in _read_dotenv_text(env_path).splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and val[0] in ('"', "'") and val[0] in val[1:]:
            # Quoted value: keep everything inside the quotes, drop any trailing comment.
            val = val[1 : val.index(val[0], 1)]
        else:
            # Unquoted value: ` #` starts an inline comment, as in shell and python-dotenv.
            hash_at = val.find(" #")
            if hash_at != -1:
                val = val[:hash_at].rstrip()
        if key:
            parsed[key] = val
    return parsed


def _env_file_warnings(env_path: Path) -> list[str]:
    warnings: list[str] = []
    if not env_path.is_file():
        return warnings
    parent = env_path.parent
    try:
        in_repo = subprocess.run(
            ["git", "-C", str(parent), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=5,
        )
        if in_repo.returncode == 0:
            ignored = subprocess.run(
                ["git", "-C", str(parent), "check-ignore", "-q", str(env_path)],
                capture_output=True,
                check=False,
                timeout=5,
            )
            if ignored.returncode != 0:
                warnings.append(
                    f"{env_path} is inside a git repository and is NOT ignored. Add '.env' to .gitignore before committing."
                )
    except (OSError, subprocess.SubprocessError):
        pass

    if platform.system() != "Windows":
        mode = stat.S_IMODE(env_path.stat().st_mode)
        if mode & 0o077:
            warnings.append(f'{env_path} is readable by other users. Run: chmod 600 "{env_path}"')
    return warnings


def load_env(project_dir: str | Path | None = None, *, check_store: bool = True) -> dict[str, str]:
    """Populate os.environ from process env, PROJECT/.env, and OS credential store.

    Returns a mapping of secret name -> source ('env', path string, or 'credential-store').
    Precedence: existing process env > PROJECT/.env > OS credential store.
    """
    sources: dict[str, str] = {}
    for name in SECRET_NAMES:
        if os.environ.get(name):
            sources[name] = "env"

    if project_dir is not None:
        env_path = Path(project_dir) / ".env"
        if env_path.is_file():
            for k, v in _parse_dotenv(env_path).items():
                if k in SECRET_NAMES and k not in sources and v:
                    os.environ[k] = v
                    sources[k] = str(env_path)

    if check_store:
        for name in SECRET_NAMES:
            if name not in sources:
                val = _read_credential_store(name)
                if val:
                    os.environ[name] = val
                    sources[name] = "credential-store"

    return sources


def key_status(project_dir: str | Path | None = None, *, check_store: bool = True) -> dict[str, Any]:
    """Return masked status of managed API keys/tokens (safe for agents)."""
    sources = load_env(project_dir, check_store=check_store)
    keys: list[dict[str, Any]] = []
    warnings: list[str] = []
    seen_env_paths: set[Path] = set()

    for name in SECRET_NAMES:
        val = os.environ.get(name)
        src = sources.get(name)
        keys.append(
            {
                "name": name,
                "configured": bool(val),
                "source": src,
                "masked": mask_secret(val),
            }
        )
        if src and src not in ("env", "credential-store"):
            p = Path(src)
            if p not in seen_env_paths:
                seen_env_paths.add(p)
                warnings.extend(_env_file_warnings(p))

    return {"keys": keys, "warnings": warnings}


def _require_terminal() -> bool:
    if sys.stdin.isatty():
        return True
    print(
        "This command prompts for a secret and must run in your own terminal, not through an agent.\n"
        "Open a terminal and run it there; input is hidden.",
        file=sys.stderr,
    )
    return False


def set_key(name: str) -> int:
    """Interactively store a secret in the OS credential store (TTY required)."""
    if name not in SECRET_NAMES:
        print(f"Unknown key '{name}'. Allowed: {', '.join(SECRET_NAMES)}", file=sys.stderr)
        return 1
    if not _require_terminal():
        return 2

    print(f"Paste the key for {name}. Input is hidden.")
    system = platform.system()
    if system == "Darwin":
        res = subprocess.run(
            ["security", "add-generic-password", "-U", "-s", CREDENTIAL_SERVICE, "-a", name, "-w"],
            check=False,
        )
        rc = res.returncode
    elif system == "Windows":
        file = _windows_secret_path(name)
        file.parent.mkdir(parents=True, exist_ok=True)
        script = (
            '$s = Read-Host -AsSecureString -Prompt "Key"; '
            "if ($s.Length -eq 0) { exit 3 }; "
            "ConvertFrom-SecureString $s | Set-Content -NoNewline -LiteralPath $env:VOICEDUB_SECRET_FILE"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", script],
            env={**os.environ, "VOICEDUB_SECRET_FILE": str(file)},
            check=False,
        )
        rc = res.returncode
    else:
        try:
            res = subprocess.run(
                [
                    "secret-tool",
                    "store",
                    f"--label={CREDENTIAL_SERVICE} {name}",
                    "service",
                    CREDENTIAL_SERVICE,
                    "account",
                    name,
                ],
                check=False,
            )
            rc = res.returncode
        except (OSError, subprocess.SubprocessError):
            print(
                "secret-tool not found. Install libsecret-tools or export the key in your shell profile.",
                file=sys.stderr,
            )
            return 1

    if rc != 0:
        print(f"Could not store {name}.", file=sys.stderr)
        return 1
    print(f"Stored {name}. Verify with: voicedub key status")
    return 0


def delete_key(name: str) -> int:
    """Delete a secret from the OS credential store (TTY required)."""
    if name not in SECRET_NAMES:
        print(f"Unknown key '{name}'. Allowed: {', '.join(SECRET_NAMES)}", file=sys.stderr)
        return 1
    if not _require_terminal():
        return 2

    system = platform.system()
    if system == "Darwin":
        res = subprocess.run(
            ["security", "delete-generic-password", "-s", CREDENTIAL_SERVICE, "-a", name],
            capture_output=True,
            check=False,
        )
        ok = res.returncode == 0
    elif system == "Windows":
        file = _windows_secret_path(name)
        try:
            file.unlink()
            ok = True
        except FileNotFoundError:
            ok = False
        except OSError as exc:
            print(f"Could not delete {name}: {exc}", file=sys.stderr)
            return 1
    else:
        try:
            res = subprocess.run(
                ["secret-tool", "clear", "service", CREDENTIAL_SERVICE, "account", name],
                capture_output=True,
                check=False,
            )
            ok = res.returncode == 0
        except (OSError, subprocess.SubprocessError):
            ok = False

    print(f"Deleted {name}." if ok else f"No stored entry found for {name}.")
    return 0
