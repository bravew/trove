"""Export ``timeline.json`` to OpenTimelineIO (.otio) and Premiere XML.

OpenTimelineIO 0.18.1 writes ``.otio``; ``otio-fcp-adapter`` 1.0.0 writes the
Premiere-compatible FCP XML.  Anything a format cannot carry is listed in a
loss report written beside the export.

Two quirks of the XML adapter are handled here:

* it writes disabled tracks as ordinary tracks, so disabled tracks are left
  out of the XML and listed in the loss report;
* a clip next to a dissolve whose source rate differs from the timeline rate
  gets a wrong source in-point, so those clips are expressed in timeline-rate
  units for the XML only (within half a timeline frame of the true value).
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any, Optional

from .common import (
    RoughCutError,
    frac_str,
    parse_fraction,
    parse_rate,
    parse_timecode,
    utc_now,
    write_json,
)
from .timeline import SCHEMA_VERSION, media_index

OTIO_TARGETS = ("otio", "resolve")
XML_TARGETS = ("premiere", "xml")


def _otio():
    try:
        import opentimelineio as otio
        from opentimelineio import opentime as ot
    except ImportError as exc:  # pragma: no cover - dependency is locked
        raise RoughCutError(
            "opentimelineio is not installed. Run 'uv sync --project \"${CLAUDE_SKILL_DIR}/scripts\"'."
        ) from exc
    return otio, ot


def normalize_target(target: str) -> str:
    """Map a CLI target to the format this module writes: 'otio' or 'xml'."""
    if target in OTIO_TARGETS:
        return "otio"
    if target in XML_TARGETS:
        return "xml"
    raise RoughCutError(f"export_otio cannot write {target!r}; it writes otio, resolve or premiere")


def _source_timecode_offset(media_entry: dict) -> Fraction:
    tc = media_entry.get("timecode")
    if not tc:
        return Fraction(0)
    tc_rate = parse_rate(tc["rate"])
    return Fraction(parse_timecode(tc["value"], tc_rate)) / tc_rate


def _media_abs_path(media_entry: dict, media_root: Path) -> str:
    path = Path(media_entry["path"])
    if not path.is_absolute():
        path = media_root / path
    return str(path.resolve())


def _transition_frames(item: dict) -> int:
    transition = item.get("transition")
    if not isinstance(transition, dict) or transition.get("kind") != "dissolve":
        return 0
    return int(transition.get("frames", 0))


def _item_metadata(item: dict) -> dict:
    keys = (
        "id", "type", "scene", "place", "why", "notes", "status", "locked",
        "beat", "transition", "treatment", "move", "focus", "layout", "text", "style",
        "title", "camera",
    )
    payload = {key: item[key] for key in keys if key in item and item[key] is not None}
    return {"roughcut": payload}


def _add_rt(ot, seconds: Fraction, rate: Fraction):
    return ot.RationalTime(float(seconds * rate), float(rate))


CAMERA_SOUND = "camera-sound"


def camera_sound_track(timeline: dict, media_by_id: dict[str, dict]) -> Optional[dict]:
    """The main shots' own sound as an audio track, which an editor does not add by itself.

    B-roll covers the picture only, so it has no sound here.  Each piece keeps
    the name of its shot.  Cuts are hard: neither format carries our fades.
    """
    pieces = []
    for track in timeline.get("tracks", []):
        if track.get("role") != "main":
            continue
        for item in track.get("items", []):
            entry = media_by_id.get(item.get("media") or "", {})
            if item["type"] == "clip" and entry.get("has_audio"):
                pieces.append({key: value for key, value in item.items() if key != "transition"})
    if not pieces:
        return None
    return {"id": CAMERA_SOUND, "kind": "audio", "role": "sound", "enabled": True, "items": pieces}


def _export_tracks(timeline: dict, media_by_id: dict[str, dict]) -> list[dict]:
    tracks = list(timeline.get("tracks", []))
    sound = camera_sound_track(timeline, media_by_id)
    if sound:
        first_audio = next((i for i, t in enumerate(tracks) if t.get("kind") == "audio"), len(tracks))
        tracks.insert(first_audio, sound)
    return tracks


def build_otio(
    timeline: dict,
    media_doc: dict,
    media_root: Path,
    *,
    include_disabled: bool = True,
    for_xml: bool = False,
    baked: Optional[dict] = None,
):
    """Build an OTIO Timeline from a validated ``timeline.json``.

    ``baked`` maps a photo item id to ``{"path", "head", "frames"}``: a video
    clip that stands in for the still, with ``head`` spare frames before it.
    """
    otio, ot = _otio()
    timeline_rate = parse_rate(timeline["rate"])
    media_by_id = media_index(media_doc)

    title = timeline.get("title") or "trove-rough-cut"
    result = otio.schema.Timeline(name=title)
    result.global_start_time = _add_rt(ot, Fraction(0), timeline_rate)
    stack = otio.schema.Stack(
        name="tracks",
        metadata={
            "roughcut": {
                "schema": SCHEMA_VERSION,
                "revision": timeline.get("revision", 0),
                "rate": frac_str(timeline_rate),
                "size": timeline.get("size"),
                "features": timeline.get("features", {}),
            }
        },
    )
    result.tracks = stack

    for track in _export_tracks(timeline, media_by_id):
        enabled = track.get("enabled", True)
        if not enabled and not include_disabled:
            continue
        track_kind = (
            otio.schema.TrackKind.Video if track.get("kind") == "video" else otio.schema.TrackKind.Audio
        )
        otio_track = otio.schema.Track(
            name=track["id"],
            kind=track_kind,
            metadata={
                "roughcut": {
                    "id": track["id"],
                    "enabled": enabled,
                    "role": track.get("role"),
                    "camera": track.get("camera"),
                }
            },
        )
        otio_track.enabled = enabled
        items = sorted(track.get("items", []), key=lambda entry: entry["at"])
        cursor = 0
        for index, item in enumerate(items):
            if item["at"] > cursor:
                gap_frames = item["at"] - cursor
                otio_track.append(
                    otio.schema.Gap(
                        duration=_add_rt(ot, Fraction(gap_frames) / timeline_rate, timeline_rate),
                        metadata={"roughcut": {"gap_frames": gap_frames}},
                    )
                )
            dissolve = _transition_frames(item)
            if dissolve:
                half = Fraction(dissolve, 2) / timeline_rate
                otio_track.append(
                    otio.schema.Transition(
                        name=f"{item['id']}-dissolve",
                        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                        in_offset=_add_rt(ot, half, timeline_rate),
                        out_offset=_add_rt(ot, half, timeline_rate),
                        metadata={"roughcut": {"item": item["id"], "frames": dissolve}},
                    )
                )
            source_duration = Fraction(item["frames"]) / timeline_rate
            if item["type"] == "title":
                media_reference = otio.schema.GeneratorReference(
                    name=item["id"],
                    generator_kind="Text",
                    parameters={"text": item.get("text", "")},
                    metadata={
                        "roughcut": {"text": item.get("text", "")},
                        "fcp_xml": {"effecttype": "Text", "mediatype": "video", "effectid": "Text"},
                    },
                )
                source_range = ot.TimeRange(
                    _add_rt(ot, Fraction(0), timeline_rate),
                    _add_rt(ot, source_duration, timeline_rate),
                )
            else:
                media_id = item["media"]
                if media_id not in media_by_id:
                    raise RoughCutError(f"item {item['id']} refers to unknown media {media_id}")
                entry = media_by_id[media_id]
                target_url = _media_abs_path(entry, media_root)
                source_in = parse_fraction(item.get("in", "0/1"))
                tc_offset = _source_timecode_offset(entry)
                if entry.get("kind") == "video":
                    source_rate = parse_rate(entry["rate"])
                else:
                    source_rate = timeline_rate
                # The XML adapter mishandles a dissolve next to a clip whose
                # rate differs from the timeline rate; express that clip in
                # timeline-rate units for the XML only.
                adjacent_to_dissolve = bool(
                    _transition_frames(item)
                    or (index + 1 < len(items) and _transition_frames(items[index + 1]))
                )
                rescale = for_xml and adjacent_to_dissolve and source_rate != timeline_rate
                xml_rate = timeline_rate if rescale else source_rate
                if entry.get("kind") == "video":
                    available_duration = parse_fraction(entry["duration"])
                else:
                    available_duration = max(source_duration, Fraction(1))
                available_range = ot.TimeRange(
                    _add_rt(ot, tc_offset, xml_rate),
                    _add_rt(ot, available_duration, xml_rate),
                )
                source_range = ot.TimeRange(
                    _add_rt(ot, tc_offset + source_in, xml_rate),
                    _add_rt(ot, source_duration, xml_rate),
                )
                reference_meta = {
                    "media": media_id,
                    "path": entry["path"],
                    "timecode_offset_s": frac_str(tc_offset),
                }
                clip_file = (baked or {}).get(item["id"])
                if clip_file:
                    target_url = str(Path(clip_file["path"]).resolve())
                    available_range = ot.TimeRange(
                        _add_rt(ot, Fraction(0), timeline_rate),
                        _add_rt(ot, Fraction(clip_file["frames"]) / timeline_rate, timeline_rate),
                    )
                    source_range = ot.TimeRange(
                        _add_rt(ot, Fraction(clip_file["head"]) / timeline_rate, timeline_rate),
                        _add_rt(ot, source_duration, timeline_rate),
                    )
                    reference_meta["baked"] = True
                media_reference = otio.schema.ExternalReference(
                    target_url=target_url,
                    available_range=available_range,
                    metadata={"roughcut": reference_meta},
                )
            clip = otio.schema.Clip(
                name=item["id"],
                media_reference=media_reference,
                source_range=source_range,
                metadata=_item_metadata(item),
            )
            clip.enabled = enabled
            otio_track.append(clip)
            cursor = item["at"] + item["frames"]
        stack.append(otio_track)

    for marker in timeline.get("markers", []):
        stack.markers.append(
            otio.schema.Marker(
                name=marker["label"],
                marked_range=ot.TimeRange(
                    _add_rt(ot, Fraction(marker["at"]) / timeline_rate, timeline_rate),
                    _add_rt(ot, Fraction(0), timeline_rate),
                ),
                metadata={"roughcut": {"id": marker.get("id"), "at": marker["at"]}},
            )
        )
    return result


def loss_report(timeline: dict, target: str, baked: Optional[dict] = None) -> dict:
    """Everything the target format cannot carry, stated explicitly."""
    normalized = normalize_target(target)
    lost: list[dict] = []
    notes: list[str] = []
    baked = baked or {}
    items = [item for track in timeline.get("tracks", []) for item in track.get("items", [])]
    for track in timeline.get("tracks", []):
        if normalized == "xml" and not track.get("enabled", True):
            continue
        for item in track.get("items", []):
            if item.get("id") in baked:
                lost.append(
                    {
                        "kind": "photo_baked",
                        "item": item["id"],
                        "detail": "the photo is a video clip made to look like the preview, so its move and layout "
                        f"cannot be changed in the editor; the original is {baked[item['id']]['source']}",
                    }
                )
    if normalized == "xml":
        for track in timeline.get("tracks", []):
            if not track.get("enabled", True):
                lost.append(
                    {
                        "kind": "disabled_track",
                        "track": track["id"],
                        "detail": "disabled camera angle left out of the Premiere XML",
                    }
                )
        if any(
            track.get("id") != "V1" or track.get("role") not in (None, "main")
            for track in timeline.get("tracks", [])
        ):
            lost.append(
                {
                    "kind": "track_names",
                    "detail": "Premiere XML does not carry track names, roles or the camera field",
                }
            )
        metadata_fields = sorted(
            {
                field
                for item in items
                for field in ("scene", "place", "why", "notes", "status", "locked", "beat", "treatment", "move", "focus", "layout", "style")
                if item.get(field) not in (None, False)
            }
        )
        if metadata_fields:
            lost.append(
                {
                    "kind": "item_metadata",
                    "fields": metadata_fields,
                    "detail": "Premiere XML carries the clip name and media link only; these fields stay in timeline.json",
                }
            )
        if any(item.get("type") == "title" for item in items):
            lost.append(
                {
                    "kind": "title_text",
                    "detail": "a title is written as a Premiere text generator; its styling is not carried",
                }
            )
        for track in timeline.get("tracks", []):
            track_items = sorted(track.get("items", []), key=lambda entry: entry["at"])
            for index, item in enumerate(track_items):
                if item.get("type") != "photo" or item["id"] in baked:
                    continue
                if item.get("move") not in (None, "none"):
                    lost.append(
                        {
                            "kind": "photo_move",
                            "item": item["id"],
                            "detail": "the photo keeps its exact length; the move must be a baked clip to play in Premiere",
                        }
                    )
                if item.get("treatment") == "slideshow" or item.get("layout"):
                    lost.append(
                        {
                            "kind": "photo_layout",
                            "item": item["id"],
                            "detail": "the photo layout is not carried; bake it into a clip when it matters",
                        }
                    )
            rate = parse_rate(timeline["rate"])
            media_by_id = timeline.get("_media_index", {})
            for index, item in enumerate(track_items):
                if item.get("type") not in ("clip", "broll", "map"):
                    continue
                adjacent = bool(
                    _transition_frames(item)
                    or (index + 1 < len(track_items) and _transition_frames(track_items[index + 1]))
                )
                if not adjacent:
                    continue
                entry = media_by_id.get(item.get("media"))
                if entry and entry.get("kind") == "video" and parse_rate(entry["rate"]) != rate:
                    notes.append(
                        f"{item['id']}: source in is snapped to the nearest timeline frame next to a dissolve in the XML"
                    )
        notes.append("Premiere XML stores source in/out as whole frames at each clip's rate")
    else:
        for track in timeline.get("tracks", []):
            track_items = sorted(track.get("items", []), key=lambda entry: entry["at"])
            for item in track_items:
                if item.get("type") == "photo" and item["id"] not in baked and item.get("move") not in (None, "none"):
                    lost.append(
                        {
                            "kind": "photo_move",
                            "item": item["id"],
                            "detail": "OTIO keeps the photo and its exact length; the move is metadata, not a rendered effect",
                        }
                    )
    if any(_transition_frames(item) for item in items if item.get("type") == "clip"):
        lost.append(
            {
                "kind": "sound_fade",
                "detail": "the camera sound is cut where the picture dissolves; add a cross fade in the editor",
            }
        )
    colour_enabled = bool(timeline.get("color_hash")) or bool(
        (timeline.get("features") or {}).get("color")
    )
    if colour_enabled:
        lost.append(
            {
                "kind": "colour",
                "detail": "OTIO and Premiere XML have no LUT field; use the original clips with the .cube files in color/",
            }
        )
    return {
        "target": normalized,
        "revision": timeline.get("revision", 0),
        "lost": lost,
        "notes": notes,
    }


def _plain(value: Any) -> Any:
    """Deep-convert an OTIO AnyDictionary/AnyVector into plain Python containers."""
    if isinstance(value, dict) or hasattr(value, "keys"):
        return {str(key): _plain(value[key]) for key in value.keys()}
    if isinstance(value, (list, tuple)) or (hasattr(value, "__iter__") and not isinstance(value, (str, bytes))):
        return [_plain(entry) for entry in value]
    return value


def readback(path: Path) -> dict:
    """Read an exported .otio or .xml back into a plain summary for comparison."""
    otio, _ = _otio()
    document = otio.adapters.read_from_file(str(path))
    tracks_out = []
    for track in document.tracks:
        track_items = []
        for index, item in enumerate(track):
            timeline_range = track.range_of_child_at_index(index)
            entry: dict[str, Any] = {
                "kind": type(item).__name__,
                "name": getattr(item, "name", None),
                "programme_start_s": timeline_range.start_time.to_seconds(),
                "duration_s": timeline_range.duration.to_seconds(),
            }
            if isinstance(item, otio.schema.Clip):
                source_range = item.source_range
                if source_range is not None:
                    reference = getattr(item, "media_reference", None)
                    available = getattr(reference, "available_range", None)
                    source_in_time = source_range.start_time
                    if available is not None and available.start_time is not None:
                        source_in_time = source_in_time - available.start_time
                    entry["source_in_s"] = source_in_time.to_seconds()
                    entry["source_duration_s"] = source_range.duration.to_seconds()
                entry["media_kind"] = type(getattr(item, "media_reference", None)).__name__
                entry["target_url"] = getattr(getattr(item, "media_reference", None), "target_url", None)
                entry["metadata"] = _plain(getattr(item, "metadata", {}) or {})
            elif isinstance(item, otio.schema.Transition):
                entry["in_offset_s"] = item.in_offset.to_seconds()
                entry["out_offset_s"] = item.out_offset.to_seconds()
                entry["duration_s"] = entry["in_offset_s"] + entry["out_offset_s"]
            elif isinstance(item, otio.schema.Gap):
                pass
            track_items.append(entry)
        track_meta = _plain(getattr(track, "metadata", {}) or {})
        tracks_out.append(
            {
                "name": track.name,
                "kind": str(track.kind),
                "enabled": bool(track.enabled),
                "metadata": track_meta,
                "items": track_items,
            }
        )
    markers = []
    for marker in document.tracks.markers:
        markers.append(
            {
                "name": marker.name,
                "at_s": marker.marked_range.start_time.to_seconds(),
                "metadata": _plain(getattr(marker, "metadata", {}) or {}),
            }
        )
    return {
        "name": document.name,
        "tracks": tracks_out,
        "markers": markers,
    }


def export_file(
    timeline: dict,
    media_doc: dict,
    media_root: Path,
    out_dir: Path,
    target: str,
    baked: Optional[dict] = None,
) -> dict:
    """Write the export file, its loss report and an export manifest."""
    otio, _ = _otio()
    normalized = normalize_target(target)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    timeline_for_report = dict(timeline)
    timeline_for_report["_media_index"] = media_index(media_doc)
    if normalized == "otio":
        output = out_dir / "roughcut.otio"
        document = build_otio(timeline, media_doc, media_root, include_disabled=True, for_xml=False, baked=baked)
        otio.adapters.write_to_file(document, str(output), adapter_name="otio_json")
    else:
        output = out_dir / "roughcut.xml"
        document = build_otio(timeline, media_doc, media_root, include_disabled=False, for_xml=True, baked=baked)
        otio.adapters.write_to_file(document, str(output), adapter_name="fcp_xml")
    report = loss_report(timeline_for_report, normalized, baked)
    report_path = out_dir / "loss-report.json"
    write_json(report_path, report)
    manifest = {
        "target": target,
        "format": normalized,
        "revision": timeline.get("revision", 0),
        "files": [output.name, report_path.name],
        "loss_report": report,
        "generated": utc_now(),
    }
    write_json(out_dir / "export.json", manifest)
    return {
        "output": str(output),
        "loss_report": str(report_path),
        "manifest": str(out_dir / "export.json"),
        "report": report,
    }
