"""Preflight the default narrated, fitted-trail delivery before expensive work."""
from __future__ import annotations

import math

from .config import CLOSING, ConfigError, Project
from .mix import audio_settings, voice_gain
from .timeline import clips_of, job_id
from .track import Track

# Landscape fields the stacked view never draws. Accepting them would lose content silently.
_LANDSCAPE_ONLY = ("overlays", "diagram", "transition", "view", "zoom", "enhance")


def storyboard(proj: Project) -> None:
    """Validate portrait-specific editorial structure before requesting speech."""
    specs = proj.spec['segments']
    beats = [s.get('beat') for s in specs]
    if proj.portrait.narration:
        if tuple(beats[-4:]) != CLOSING or any(b in CLOSING for b in beats[:-4]):
            raise ConfigError('segments: finish with beat team, player, drill, cue in that order')
        if beats.count('outcome') != 1:
            raise ConfigError('segments: mark one required beat: outcome before the close')
    seen = set()
    for i, seg in enumerate(specs):
        key = f'segments[{i}]'
        sid = seg.get('id')
        if not isinstance(sid, str) or not sid or sid in seen:
            raise ConfigError(f'{key}.id must be a unique string')
        seen.add(job_id(sid))
        if seg.get('type', 'breakdown') not in ('live', 'breakdown', 'footage'):
            raise ConfigError(f'{key}.type must show native footage')
        unused = [name for name in _LANDSCAPE_ONLY if name in seg]
        if unused:
            raise ConfigError(f'{key}.{unused[0]} is a landscape field; portrait-coach uses pane and crop')
        if ('freeze' in seg and any(k in seg for k in ('time', 'src_start', 'speed'))
                or 'time' in seg and any(k in seg for k in ('src_start', 'speed'))):
            raise ConfigError(f'{key}.time: choose freeze, time, or src_start with speed')
        pane = seg.get('pane')
        if not isinstance(pane, dict) or pane.get('view') not in ('board', 'flight', 'detail', 'drill', 'checklist'):
            raise ConfigError(f'{key}.pane.view must be board, flight, detail, drill or checklist')
        if 'subject' in pane and not isinstance(pane['subject'], str):
            raise ConfigError(f'{key}.pane.subject must be an ID')
        route = pane.get('route')
        if route is not None or pane['view'] == 'drill':
            if (not isinstance(route, list) or len(route) < 2 or not all(
                    isinstance(pt, list) and len(pt) == 2 and all(type(x) in (float, int) and math.isfinite(x) for x in pt)
                    for pt in route)):
                raise ConfigError(f'{key}.pane.route needs two or more [length, width] points in metres')
        if pane.get('angle', 'angled') not in ('angled', 'side'):
            raise ConfigError(f'{key}.pane.angle must be angled or side')
        if 'zoom' in pane and (type(pane['zoom']) not in (int, float) or not 1 <= pane['zoom'] <= 6):
            raise ConfigError(f'{key}.pane.zoom must be 1..6')
        spacing = pane.get('spacing')
        if spacing is not None and (not isinstance(spacing, list) or len(spacing) != 2
                                    or not all(isinstance(v, str) and v for v in spacing) or spacing[0] == spacing[1]):
            raise ConfigError(f'{key}.pane.spacing needs two different player IDs')
        crop = seg.get('crop')
        if crop is not None and (not isinstance(crop, list) or len(crop) != 2
                                 or not all(type(v) in (int, float) and math.isfinite(v) for v in crop)):
            raise ConfigError(f'{key}.crop must be the [x, y] native pixel centre of the footage pane')
        if not isinstance(seg.get('earlier', False), bool):
            raise ConfigError(f'{key}.earlier must be true or false')
        beat = seg.get('beat')
        if beat and seg.get('optional'):
            raise ConfigError(f'{key}.optional cannot remove a required beat')
        if beat in CLOSING:
            if not isinstance(seg.get('instruction'), str) or not seg['instruction'].strip():
                raise ConfigError(f'{key}.instruction must summarize the recommendation')
            if beat == 'drill' and (pane['view'] != 'drill' or type(seg.get('reps')) is not int
                                    or type(seg.get('target')) is not int or not 0 < seg['target'] <= seg['reps']):
                raise ConfigError(f'{key}.target must be 1..reps with pane.view: drill')
            if beat == 'cue' and pane['view'] != 'checklist':
                raise ConfigError(f'{key}.pane.view must be checklist for the final cue')
        if not proj.portrait.narration and clips_of(seg, sid):
            raise ConfigError(f'{key}.vo: remove speech for a silent diagnostic')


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
    if proj.portrait:
        storyboard(proj)
        cfg = audio_settings(proj)
        for i, spec in enumerate(specs):
            calls = spec.get("calls") or []
            for clip in clips_of(spec, spec["id"]):
                entry = spec.get("vo") if clip.id == spec["id"] else calls[int(clip.id.rsplit(".", 1)[1]) - 1]
                if not voice_gain(cfg, entry, clip.id):
                    raise ConfigError(f"segments[{i}]: voice clip '{clip.id}' has no audible gain")
        return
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
