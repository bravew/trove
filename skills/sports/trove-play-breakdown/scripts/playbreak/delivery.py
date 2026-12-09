"""Preflight the default narrated, fitted-trail delivery before expensive work."""
from __future__ import annotations

from .config import ConfigError, Project
from .mix import audio_settings, voice_gain
from .timeline import clips_of, job_id
from .track import Track


def validate(proj: Project) -> None:
    """Explicit diagnostic overrides live in project.yaml, never in harness memory."""
    settings = proj.spec.get("delivery", {})
    if not isinstance(settings, dict):
        raise ConfigError("delivery must be a mapping")
    for key in ("narration", "fitted_trails"):
        if key in settings and not isinstance(settings[key], bool):
            raise ConfigError(f"delivery.{key} must be true or false")
    specs = proj.spec.get("segments") or []
    if not isinstance(specs, list) or any(not isinstance(spec, dict) for spec in specs):
        raise ConfigError("segments must be a list of mappings")
    if not specs:
        raise ConfigError("project needs segments; init creates a draft, not a finished breakdown")
    if settings.get("narration", True):
        clips = [clips_of(spec, str(spec.get("id") or f"seg{i:02d}"))
                 for i, spec in enumerate(specs, 1)]
        if not any(clips):
            raise ConfigError("default delivery needs narration: author live calls and analyst vo, then run voice; "
                              "set delivery.narration: false only for a user-requested silent diagnostic")
        cfg = audio_settings(proj)
        audible = []
        for i, (spec, spoken) in enumerate(zip(specs, clips), 1):
            sid = str(spec.get("id") or f"seg{i:02d}")
            calls = spec.get("calls") or []
            gains = [voice_gain(cfg, spec.get("vo") if clip.id == sid else calls[int(clip.id.rsplit(".", 1)[1]) - 1], clip.id)
                     for clip in spoken]
            heard = any(gain > 0 for gain in gains)
            audible.append(heard)
            if spec.get("type", "breakdown") in ("live", "breakdown") and not heard:
                raise ConfigError(f"segment '{sid}': add audible narration with positive effective gain in calls or vo")
        if not any(audible):
            raise ConfigError("default delivery needs audible narration with positive effective gain; "
                              "check audio.vo_gain and clip gain, or set delivery.narration: false for a diagnostic")
    if not settings.get("fitted_trails", True):
        return
    tracks: dict[str, Track] = {}
    for spec in specs:
        diagram = spec.get("diagram") or {}
        if not isinstance(diagram, dict):
            raise ConfigError("diagram must be a mapping")
        overlays = list(spec.get("overlays") or []) + list(diagram.get("overlays") or [])
        for op in overlays:
            if not isinstance(op, dict):
                raise ConfigError("overlays must contain mappings")
            kind = op.get("type")
            if kind not in ("ball", "trail"):
                continue
            target = op.get("target", op.get("track", op.get("position", op.get("pos"))))
            name = target.get("track") if isinstance(target, dict) else target
            path = None
            if isinstance(name, str):
                name = job_id(name)
                path = proj.path("tracks", f"{name}.json")
                if name not in tracks and path.is_file():
                    tracks[name] = Track(path, proj.path("tracks", f"{name}.fit.json"))
            track = tracks.get(name) if path else None
            if track and track.kind == "player":
                continue  # Player movement is not a ballistic flight; ball rules do not apply.
            if kind == "ball" or op.get("head", False):
                raise ConfigError("default ball tracking uses type: trail with head: false, not a moving dot; "
                                  "set delivery.fitted_trails: false only for a user-requested raw diagnostic")
            if op.get("tail", True) is False:
                raise ConfigError("a trail with tail: false draws no path; keep the trail enabled")
            if path is None:
                raise ConfigError("a trail needs a named ball track in target")
            track = track or Track(path)  # raises the standard missing-track error
            if not track.fits:
                raise ConfigError(f"trail '{name}' needs fitted flights: run playbreak track JOB fit --id {name} "
                                  "--contacts FRAME ... after inspecting every contact; raw jitter is not a fitted trail")
