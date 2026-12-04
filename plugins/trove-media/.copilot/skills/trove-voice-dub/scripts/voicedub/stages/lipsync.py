"""v0.3 Lip-Sync plug-in interface and provider registry."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol


class LipSyncProvider(Protocol):
    """Contract for optional v0.3 lip-sync back-ends (LatentSync, MuseTalk, Sync.so)."""

    name: str

    def is_available(self) -> bool:
        """Return True if dependencies/weights/keys for this provider are ready."""
        ...

    def sync(
        self,
        *,
        video_path: Path,
        audio_path: Path,
        timeline_path: Path,
        out_video: Path,
        **options: Any,
    ) -> Path:
        """Render lip-synced video frames matching `audio_path` and return `out_video`."""
        ...


_REGISTRY: dict[str, LipSyncProvider] = {}


def register_provider(provider: LipSyncProvider) -> None:
    """Register a lip-sync provider plugin by name."""
    _REGISTRY[provider.name] = provider


def get_provider(name: str) -> LipSyncProvider | None:
    """Lookup a registered lip-sync provider by name."""
    return _REGISTRY.get(name)


def list_providers() -> list[dict[str, Any]]:
    """List registered lip-sync providers and availability."""
    return [
        {"name": name, "available": prov.is_available()}
        for name, prov in sorted(_REGISTRY.items())
    ]


def run_lipsync(
    *,
    project_dir: str | Path,
    provider: str | None = None,
) -> dict[str, Any]:
    """Dispatch lip-sync plugin or report v0.3 plug-in status."""
    proj = Path(project_dir)
    if not provider:
        return {
            "status": "not_configured",
            "message": (
                "VoiceDub v0.1 focuses on audio dubbing & timing alignment. "
                "Lip-sync is exposed via the LipSyncProvider plug-in hook (planned providers: LatentSync, MuseTalk, Sync.so in v0.3)."
            ),
            "providers": list_providers(),
        }

    prov = get_provider(provider)
    if prov is None:
        raise KeyError(
            f"Lip-sync provider '{provider}' is not registered. Registered providers: {[p['name'] for p in list_providers()]}"
        )
    if not prov.is_available():
        raise RuntimeError(f"Lip-sync provider '{provider}' is registered but its runtime is unavailable.")

    dub_cfg = (proj / "dub.json").read_text(encoding="utf-8")
    import json

    cfg = json.loads(dub_cfg)
    out_video = proj / "video-lipsync.mp4"
    result_path = prov.sync(
        video_path=Path(cfg["source_media"]),
        audio_path=proj / "audio" / "dialogue-dub.wav",
        timeline_path=proj / "timeline.json",
        out_video=out_video,
    )
    return {"status": "completed", "provider": provider, "out_video": str(result_path)}
