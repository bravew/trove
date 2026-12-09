"""Preflight the default narrated, fitted-trail delivery before expensive work."""
from __future__ import annotations

from .config import ConfigError, Project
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
        for i, (spec, spoken) in enumerate(zip(specs, clips), 1):
            if spec.get("type", "breakdown") in ("live", "breakdown") and not spoken:
                raise ConfigError(f"segment '{spec.get('id', f'seg{i:02d}')}': add narration with calls or vo")
    if not settings.get("fitted_trails", True):
        return
    checked = set()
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
            if kind == "ball" or op.get("head", False):
                raise ConfigError("default ball tracking uses type: trail with head: false, not a moving dot; "
                                  "set delivery.fitted_trails: false only for a user-requested raw diagnostic")
            if op.get("tail", True) is False:
                raise ConfigError("a trail with tail: false draws no path; keep the trail enabled")
            target = op.get("target", op.get("track", op.get("position", op.get("pos"))))
            name = target.get("track") if isinstance(target, dict) else target
            if not isinstance(name, str):
                raise ConfigError("a trail needs a named ball track in target")
            name = job_id(name)
            if name in checked:
                continue
            fit = proj.path("tracks", f"{name}.fit.json")
            track = Track(proj.path("tracks", f"{name}.json"), fit)
            if track.kind == "player":
                checked.add(name)
                continue  # Player movement is not a ballistic flight.
            if not track.fits:
                raise ConfigError(f"trail '{name}' needs fitted flights: run playbreak track JOB fit --id {name} "
                                  "--contacts FRAME ... after inspecting every contact; raw jitter is not a fitted trail")
            checked.add(name)
