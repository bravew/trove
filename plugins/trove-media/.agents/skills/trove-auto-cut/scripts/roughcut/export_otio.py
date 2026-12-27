"""Export ``timeline.json`` to OpenTimelineIO (.otio) and Premiere XML.

OpenTimelineIO 0.18.1 writes ``.otio``; ``otio-fcp-adapter`` 1.0.0 writes the
Premiere-compatible FCP XML.  Anything a format cannot carry is listed in a
loss report written beside the export.

Two quirks of the XML adapter are handled here:

* it writes disabled tracks as ordinary tracks, so disabled tracks are left
  out of the XML and listed in the loss report;
* a clip next to a dissolve whose source rate differs from the timeline rate
  gets a wrong source in-point.

DaVinci Resolve 21 adds two of its own.  It reads the in-point of an XML clip
in timeline frames, whatever rate the clip names, so every XML clip is written
at the timeline rate and only its ``<file>`` keeps the file's own rate.  It
rounds an OTIO source start down to a timeline frame, so a start is written a
hair after the nearest one.  The ``resolve`` export gathers every file under
``media/`` beside the timeline so one readable location covers the whole cut.
"""
from __future__ import annotations

import os
import shutil
from collections import Counter
from fractions import Fraction
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit
from urllib.request import url2pathname
from xml.etree import ElementTree

from .common import (
    RoughCutError,
    format_timecode,
    frac_str,
    is_drop_frame_rate,
    parse_fraction,
    parse_rate,
    parse_timecode,
    timecode_rate,
    utc_now,
    write_json,
)
from .labels import styled_titles
from .formats import enlarged_clips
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
    if media_entry.get("rate"):
        tc_rate = timecode_rate(tc_rate, parse_rate(media_entry["rate"]))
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
        "beat", "transition", "treatment", "panels", "move", "focus", "layout", "text", "style", "motion", "position", "accent",
        "title", "camera", "gain", "mute", "sound",
    )
    payload = {key: item[key] for key in keys if key in item and item[key] is not None}
    return {"roughcut": payload}


def _add_rt(ot, seconds: Fraction, rate: Fraction):
    return ot.RationalTime(float(seconds * rate), float(rate))


def _snapped(source_in: Fraction, length: Fraction, available: Fraction, rate: Fraction) -> Fraction:
    """The In point on the nearest timeline frame, plus a hair that survives rounding down."""
    frame = round(source_in * rate)
    while frame > 0 and frame / rate + length > available and frame / rate > source_in:
        frame -= 1  # the nearest frame would run past the end of the file
    return (frame + Fraction(1, 100)) / rate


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
            # A muted shot's sound is already on the game's own sound track.
            if item["type"] in ("clip", "map") and entry.get("has_audio") and not item.get("mute"):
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

    ``baked`` maps a photo item id to ``{"path", "source"}``, a graded still to
    use in place of the photo.  With ``head`` and ``frames`` as well it is a
    video clip that stands in for the photo or title, with ``head`` spare
    frames before it.
    """
    otio, ot = _otio()
    timeline_rate = parse_rate(timeline["rate"])
    media_by_id = media_index(media_doc)

    title = timeline.get("title") or "trove-auto-cut"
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
        for item in items:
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
                # Whole frames on both sides, split the way the preview does it.
                before = dissolve // 2
                otio_track.append(
                    otio.schema.Transition(
                        name=f"{item['id']}-dissolve",
                        transition_type=otio.schema.TransitionTypes.SMPTE_Dissolve,
                        in_offset=_add_rt(ot, before / timeline_rate, timeline_rate),
                        out_offset=_add_rt(ot, (dissolve - before) / timeline_rate, timeline_rate),
                        metadata={"roughcut": {"item": item["id"], "frames": dissolve}},
                    )
                )
            source_duration = Fraction(item["frames"]) / timeline_rate
            clip_file = (baked or {}).get(item["id"])
            if clip_file and "frames" in clip_file:
                source_range = ot.TimeRange(
                    _add_rt(ot, Fraction(clip_file["head"]) / timeline_rate, timeline_rate),
                    _add_rt(ot, source_duration, timeline_rate),
                )
                reference_meta = {"baked": True}
                if item.get("media"):
                    reference_meta.update(media=item["media"], path=media_by_id[item["media"]]["path"])
                else:
                    reference_meta["text"] = item.get("text", "")
                media_reference = otio.schema.ExternalReference(
                    target_url=str(Path(clip_file["path"]).resolve()),
                    available_range=ot.TimeRange(
                        _add_rt(ot, Fraction(0), timeline_rate),
                        _add_rt(ot, Fraction(clip_file["frames"]) / timeline_rate, timeline_rate),
                    ),
                    metadata={"roughcut": reference_meta},
                )
                media_reference.name = Path(clip_file["path"]).name
            elif item["type"] == "title":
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
                xml_rate = timeline_rate if for_xml else source_rate
                if entry.get("kind") == "video":
                    available_duration = parse_fraction(entry["duration"])
                else:
                    available_duration = max(source_duration, Fraction(1))
                available_range = ot.TimeRange(
                    _add_rt(ot, tc_offset, xml_rate),
                    _add_rt(ot, available_duration, xml_rate),
                )
                if entry.get("kind") != "photo" and not for_xml:
                    source_in = _snapped(source_in, source_duration, available_duration, timeline_rate)
                source_range = ot.TimeRange(
                    _add_rt(ot, tc_offset + source_in, xml_rate),
                    _add_rt(ot, source_duration, xml_rate),
                )
                reference_meta = {
                    "media": media_id,
                    "path": entry["path"],
                    "timecode_offset_s": frac_str(tc_offset),
                }
                if clip_file:
                    target_url = str(Path(clip_file["path"]).resolve())
                media_reference = otio.schema.ExternalReference(
                    target_url=target_url,
                    available_range=available_range,
                    metadata={"roughcut": reference_meta},
                )
                media_reference.name = Path(clip_file["path"] if clip_file else entry["path"]).name
            metadata = _item_metadata(item)
            if track["id"] == CAMERA_SOUND:
                # The XML adapter writes two equal clips as one, and the picture's
                # start next to a dissolve means nothing on a sound track.
                metadata["roughcut"]["sound_only"] = True
            clip = otio.schema.Clip(
                name=item["id"],
                media_reference=media_reference,
                source_range=source_range,
                metadata=metadata,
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


def loss_report(timeline: dict, target: str, baked: Optional[dict] = None, music_off: Optional[list[dict]] = None,
                enlarged: Optional[dict[str, list[str]]] = None) -> dict:
    """Everything the target format cannot carry, stated explicitly."""
    normalized = normalize_target(target)
    lost: list[dict] = []
    notes: list[str] = []
    baked = {name: swap for name, swap in (baked or {}).items() if "frames" in swap}  # a graded still loses nothing
    items = [item for track in timeline.get("tracks", []) for item in track.get("items", [])]
    for track in timeline.get("tracks", []):
        if normalized == "xml" and not track.get("enabled", True):
            continue
        for item in track.get("items", []):
            if item.get("id") in baked and item.get("type") == "photo":
                lost.append(
                    {
                        "kind": "photo_baked",
                        "item": item["id"],
                        "detail": "the photo is a video clip made to look like the preview, so its move and layout "
                        f"cannot be changed in the editor; the original is {baked[item['id']]['source']}",
                    }
                )
    drawn = [item["id"] for item in items if item.get("type") == "title" and item["id"] in baked]
    if drawn:
        lost.append(
            {
                "kind": "title_baked",
                "detail": "these titles are ready-made Rec.709 clips that look like the preview, so their words are changed "
                f"with 'storyboard' and a new export, not in the editor: {', '.join(drawn)}",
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
        if any(item.get("type") == "title" and item["id"] not in baked for item in items):
            lost.append(
                {
                    "kind": "title_text",
                    "detail": "a title is written as a Premiere text generator; its styling is not carried",
                }
            )
        for track in timeline.get("tracks", []):
            track_items = sorted(track.get("items", []), key=lambda entry: entry["at"])
            for item in track_items:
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
        notes.append("Premiere XML stores each clip's source in and out as whole timeline frames, so a cut can sit up to half a frame off")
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
        notes.append("each source start is on the nearest timeline frame, because Resolve rounds it down to one")
    levels = [f"{item['id']} {item['gain']:+g} dB" for item in items if item.get("gain") and not item.get("mute")]
    if levels:
        lost.append({"kind": "clip_gain", "detail": f"set the volume of these clips by hand: {', '.join(levels)}"})
    if enlarged:
        which = "; ".join(f"{', '.join(ids)} by {factor}" for factor, ids in enlarged.items())
        lost.append({"kind": "clip_size", "detail": "these clips are smaller than the timeline and are linked at their own size. If the editor shows "
                     "them with black around them, scale them to the frame (in Premiere: Set to Frame Size; in Resolve: Scale entire image to fit): " + which})
    if music_off:
        when = ", ".join(f"{row['from']:.1f}-{row['to']:.1f} s" for row in music_off)
        lost.append({"kind": "music_fades", "detail": f"the songs come at full level: fade them out for {when}, where the camera's sound leads, "
                     "and turn the camera's sound down about 18 dB everywhere else"})
    looks = [item["id"] for item in styled_titles(timeline) if item["id"] not in baked]
    if looks:
        lost.append({"kind": "title_style", "detail": f"these titles come as plain text without their style: {', '.join(looks)}"})
    styled = [f"{item['id']} ({item['transition']['style']})" for item in items if _transition_frames(item) and item["transition"].get("style")]
    if styled:
        lost.append({"kind": "transition_style", "detail": "these transitions are plain dissolves of the same length in the editor: " + ", ".join(styled)})
    if (timeline.get("features") or {}).get("loop"):
        lost.append({"kind": "loop", "detail": "the last picture turns into the first only in the preview and the MP4; an editor project ends with a cut"})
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
                "detail": "OTIO and Premiere XML have no LUT field; the clips are originals and the cubes are in luts/, with grade.md listing which goes where (photos are graded copies)",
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


def _link_path(link: Optional[str]) -> Optional[str]:
    if link and link.startswith("file://"):
        return url2pathname(urlsplit(link).path)
    return link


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
                entry["target_url"] = _link_path(getattr(getattr(item, "media_reference", None), "target_url", None))
                entry["media_name"] = getattr(getattr(item, "media_reference", None), "name", None)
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


def _xml_rate(rate_e: ElementTree.Element) -> Fraction:
    base = int(rate_e.findtext("timebase", "30"))
    ntsc = (rate_e.findtext("ntsc") or "").upper() == "TRUE"
    return Fraction(base * 1000, 1001) if ntsc else Fraction(base)


def _polish_xml(path: Path, timeline: dict, media_doc: dict, media_root: Path, baked: Optional[dict] = None) -> None:
    """Correct what the adapter gets wrong in Premiere XML.

    It writes plain paths where the format wants a URL, says every file has
    sound, writes drop-frame sources as non-drop, repeats ``<rate>`` in each
    clip and leaves the sequence without a frame size.  Every clip is written
    at the timeline rate; the description of its file goes back to the file's
    own rate.
    """
    tree = ElementTree.parse(path)
    root = tree.getroot()
    by_path = {_media_abs_path(entry, media_root): entry for entry in media_doc["files"]}
    # A baked photo or title is a silent clip at the rate and size of the sequence.
    clip = {"kind": "video", "rate": timeline["rate"], "size": timeline["size"], "has_audio": False}
    for swap in (baked or {}).values():
        path_text = str(Path(swap["path"]).resolve())
        if "frames" in swap:
            by_path[path_text] = {**clip, "alpha": bool(swap.get("alpha"))}
        else:
            by_path[path_text] = by_path.get(_media_abs_path({"path": swap["source"]}, media_root), {"kind": "photo"})

    def size_into(parent: ElementTree.Element, size: Any) -> None:
        for tag, value in zip(("width", "height"), size):
            found = parent.find(tag)
            if found is None:
                found = ElementTree.SubElement(parent, tag)
            found.text = str(int(value))

    def to_native(parent: ElementTree.Element, native: Fraction, paths: tuple[str, ...]) -> None:
        rate_e = parent.find("rate")
        written = _xml_rate(rate_e)
        if written == native:
            return
        for found in (parent.find(name) for name in paths):
            if found is not None and found.text and int(found.text) >= 0:
                found.text = str(round(int(found.text) * native / written))
        for each in [rate_e, *parent.findall("timecode/rate")]:
            each.find("timebase").text = str(round(native))
            each.find("ntsc").text = "TRUE" if native.denominator == 1001 else "FALSE"

    entries: dict[str, dict] = {}
    for file_e in root.iter("file"):
        link = file_e.find("pathurl")
        if link is None or not link.text:
            continue
        entry = by_path.get(link.text)
        link.text = Path(link.text).as_uri().replace("file://", "file://localhost", 1)
        if entry is None:
            continue
        entries[file_e.get("id", "")] = entry
        if entry.get("kind") == "video":
            to_native(file_e, parse_rate(entry["rate"]), ("duration", "timecode/frame"))
        media_e = file_e.find("media")
        if media_e is not None:
            sound = media_e.find("audio")
            if sound is not None and entry.get("kind") != "audio" and not entry.get("has_audio"):
                media_e.remove(sound)
            picture = media_e.find("video")
            if picture is not None and entry.get("size"):
                traits = picture.find("samplecharacteristics")
                if traits is None:
                    traits = ElementTree.SubElement(picture, "samplecharacteristics")
                size_into(traits, entry["size"])
        code = file_e.find("timecode")
        if code is not None:
            rate = _xml_rate(code.find("rate"))
            drop = bool((entry.get("timecode") or {}).get("drop_frame")) and is_drop_frame_rate(rate)
            code.find("string").text = format_timecode(int(code.findtext("frame", "0")), rate, drop)
            code.find("displayformat").text = "DF" if drop else "NDF"

    for item_e in root.iter("clipitem"):
        for extra in item_e.findall("rate")[1:]:
            item_e.remove(extra)
        file_e = item_e.find("file")
        entry = entries.get(file_e.get("id", "")) if file_e is not None else None
        if entry is not None and entry.get("alpha"):
            ElementTree.SubElement(item_e, "alphatype").text = "straight"

    for video_e in root.iterfind(".//sequence/media/video"):
        format_e = video_e.find("format")
        if format_e is None:
            format_e = ElementTree.Element("format")
            video_e.insert(0, format_e)
        traits = format_e.find("samplecharacteristics")
        if traits is None:
            traits = ElementTree.SubElement(format_e, "samplecharacteristics")
        size_into(traits, timeline["size"])

    body = ElementTree.tostring(root, encoding="unicode")
    path.write_text(f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n{body}\n', encoding="utf-8")


def _link_file(source: Path, destination: Path) -> None:
    os.link(source, destination)


def _unique_names(sources: list[Path]) -> dict[Path, str]:
    """File names for the gathered folder; a name shared by two files gets its folder added."""
    counts = Counter(source.name for source in sources)
    names: dict[Path, str] = {}
    used: set[str] = set()
    for source in sources:
        if counts[source.name] == 1:
            names[source] = source.name
            used.add(source.name)
    for source in sources:
        if source in names:
            continue
        candidate = source.name
        for parent in reversed(source.parent.parts):
            if parent in ("/", ".", ""):
                continue
            candidate = f"{parent}-{candidate}"
            if candidate not in used:
                break
        stem, suffix = os.path.splitext(candidate)
        number = 2
        while candidate in used:
            candidate = f"{stem}-{number}{suffix}"
            number += 1
        names[source] = candidate
        used.add(candidate)
    return names


def _referenced_files(document) -> list[Path]:
    otio, _ = _otio()
    seen: dict[str, Path] = {}
    for track in document.tracks:
        for item in track:
            reference = getattr(item, "media_reference", None)
            if isinstance(reference, otio.schema.ExternalReference) and reference.target_url:
                seen.setdefault(reference.target_url, Path(reference.target_url))
    return list(seen.values())


def gather_media(sources: list[Path], out_dir: Path) -> dict:
    """Put every referenced file in ``out_dir/media`` so Resolve finds all of them in one folder.

    Resolve must be able to read the destination. Opening the timeline alone
    may leave its media inaccessible in the Mac App Store edition. Use hard
    links where possible and copy files when the filesystem requires it.
    """
    media_dir = Path(out_dir) / "media"
    media_dir.mkdir(parents=True, exist_ok=True)
    names = _unique_names(sources)
    links: dict[str, str] = {}
    linked = copied = 0
    for source in sources:
        if not source.is_file():
            raise RoughCutError(f"cannot gather media for Resolve: {source} is missing")
        destination = (media_dir / names[source]).resolve()
        if destination.exists() and os.path.samefile(source, destination):
            linked += 1
        else:
            if destination.exists():
                destination.unlink()
            try:
                _link_file(source, destination)
                linked += 1
            except OSError:
                shutil.copy2(source, destination)
                copied += 1
        links[str(source)] = str(destination)
    return {
        "folder": str(media_dir.resolve()),
        "files": len(sources),
        "linked": linked,
        "copied": copied,
        "links": links,
    }


def _relink(document, links: dict[str, str]) -> None:
    otio, _ = _otio()
    for track in document.tracks:
        for item in track:
            reference = getattr(item, "media_reference", None)
            if isinstance(reference, otio.schema.ExternalReference) and reference.target_url in links:
                destination = links[reference.target_url]
                reference.target_url = destination
                reference.name = Path(destination).name


def export_file(
    timeline: dict,
    media_doc: dict,
    media_root: Path,
    out_dir: Path,
    target: str,
    baked: Optional[dict] = None,
    music_off: Optional[list[dict]] = None,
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
        gathered = None
        if target == "resolve":
            gathered = gather_media(_referenced_files(document), out_dir)
            _relink(document, gathered.pop("links"))
        otio.adapters.write_to_file(document, str(output), adapter_name="otio_json")
    else:
        output = out_dir / "roughcut.xml"
        document = build_otio(timeline, media_doc, media_root, include_disabled=False, for_xml=True, baked=baked)
        otio.adapters.write_to_file(document, str(output), adapter_name="fcp_xml")
        _polish_xml(output, timeline, media_doc, Path(media_root), baked)
        gathered = None
    report = loss_report(timeline_for_report, normalized, baked, music_off, enlarged_clips(timeline, media_doc))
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
    if gathered:
        manifest["media"] = {"folder": "media", **{key: gathered[key] for key in ("files", "linked", "copied")}}
    write_json(out_dir / "export.json", manifest)
    result = {
        "output": str(output),
        "loss_report": str(report_path),
        "manifest": str(out_dir / "export.json"),
        "report": report,
    }
    if gathered:
        result["media"] = {key: gathered[key] for key in ("folder", "files", "linked", "copied")}
    return result
