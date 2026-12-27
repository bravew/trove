"""One frame rate for the whole cut, and the picture format of the finished film.

Clips from several cameras are brought to the timeline's rate before anything
is mixed, moved or drawn.  The finished film preserves bit depth, size
and HDR of the footage it is made of.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable, Optional

from . import decode
from .delivery_policy import target_mbps, vt_options
from .common import NTSC_RATES, clock_text, frames_to_seconds, parse_rate
from .timeline import RESOLUTIONS, main_track, media_index, timeline_length_frames, visible_tracks

STANDARD_RATES = tuple(Fraction(n, d) for n, d in (
    (24000, 1001), (24, 1), (25, 1), (30000, 1001), (30, 1), (48, 1), (50, 1), (60000, 1001), (60, 1),
    (100, 1), (120000, 1001), (120, 1), (240000, 1001), (240, 1)))
HDR_TRANSFERS = ("arib-std-b67", "smpte2084")
TRANSFER_NAMES = {"arib-std-b67": "HLG", "smpte2084": "PQ"}
FOUR_K, FULL_HD = 3840, 1920  # long sides
SHARPEN = 0.4  # how strongly enlarged footage is sharpened, 0 to 1

# ── frame rates ──────────────────────────────────────────────────────────────


def clip_rate(entry: dict) -> Fraction:
    """The rate a clip really runs at.  A variable clip gets the standard rate nearest its average."""
    rate = parse_rate(entry["rate"])
    if not entry.get("variable_rate"):
        return rate
    average = parse_rate(entry["average_rate"]) if entry.get("average_rate") else rate
    return min(STANDARD_RATES, key=lambda standard: abs(standard - average))


def conversion(source: Fraction, target: Fraction, uneven: str = "motion") -> str:
    """How frames get from one rate to the other.

    ``same``; ``every`` (a whole number of frames is skipped between two that
    are kept); ``repeat`` (each frame shows a whole number of times);
    ``nearest`` (the closest frame is good enough); ``motion`` (new frames are
    made between the recorded ones, because repeats and skips would stutter).
    """
    if source == target:
        return "same"
    for ratio, name in ((source / target, "every"), (target / source, "repeat")):
        whole = round(ratio)
        if whole >= 1 and abs(ratio - whole) / whole < Fraction(1, 500):
            return "nearest" if whole == 1 else name
    # From twice the rate up, the nearest frame is at most a quarter of a frame off.
    if source >= 2 * target or uneven == "nearest":
        return "nearest"
    return "motion"


def rate_name(rate: Fraction) -> str:
    return NTSC_RATES.get(rate, f"{float(rate):.5g}")


def common_rate(seconds: dict[Fraction, float]) -> Fraction:
    """The rate that leaves the fewest seconds of the cut with an uneven rhythm.

    Of two rates that do this equally well, such as 29.97 and 59.94, the higher
    one is taken only when more than half of the cut has it.
    """
    if not seconds:
        return Fraction(30000, 1001)

    def even(target: Fraction) -> float:
        return sum(s for rate, s in seconds.items()
                   if conversion(rate, target) in ("same", "every", "repeat") or abs(rate / target - 1) < Fraction(1, 500))

    best = max(even(rate) for rate in seconds)
    good = [rate for rate in seconds if even(rate) > best - 0.01]
    half = sum(seconds.values()) / 2
    return next((rate for rate in good if seconds[rate] > half), min(good))


def _describe(how: str, source: Fraction, target: Fraction) -> str:
    if how == "every":
        count = round(source / target)
        return f"every {count}{'nd' if count == 2 else 'rd' if count == 3 else 'th'} frame"
    return {"same": "as recorded", "repeat": f"each frame {round(target / source)} times",
            "nearest": "the nearest frame", "motion": "new frames made from the motion"}[how]


def rate_report(timeline: dict, media_doc: dict) -> dict:
    """Every frame rate on screen and how it becomes the timeline's rate."""
    target = parse_rate(timeline["rate"])
    media = media_index(media_doc)
    uneven = (timeline.get("features") or {}).get("uneven_rates", "motion")
    groups: dict[Fraction, dict] = {}
    for track in visible_tracks(timeline, "video"):
        for item in track.get("items", []):
            entry = media.get(item.get("media") or "")
            if not entry or entry.get("kind") != "video":
                continue
            rate = clip_rate(entry)
            group = groups.setdefault(rate, {"rate": rate_name(rate), "seconds": 0.0, "items": [], "variable": []})
            group["seconds"] += float(frames_to_seconds(item["frames"], target))
            group["items"].append(item["id"])
            if entry.get("variable_rate"):
                group["variable"].append(item["id"])
    clips = []
    for rate, group in sorted(groups.items(), key=lambda pair: -pair[1]["seconds"]):
        how = conversion(rate, target, uneven)
        clips.append({**group, "seconds": round(group["seconds"], 1), "how": how, "text": _describe(how, rate, target)})
    return {"timeline": rate_name(target), "mixed": len(groups) > 1 or any(c["how"] != "same" for c in clips), "clips": clips}


def rate_line(report: dict) -> Optional[str]:
    """One sentence for the storyboard, or None when every clip already matches."""
    if not report["mixed"]:
        return None
    parts = [f"{c['rate']} fps, {c['seconds']:g} s ({', '.join(c['items'])}): {c['text']}" for c in report["clips"]]
    return f"Every clip runs at {report['timeline']} fps before dissolves, photo moves and titles. " + "; ".join(parts) + "."


# ── the finished film's format ───────────────────────────────────────────────

@dataclass(frozen=True)
class Space:
    """Bit depth and colour of the frames that are mixed and encoded."""

    depth: int = 8
    transfer: str = "bt709"

    @property
    def hdr(self) -> bool:
        return self.transfer in HDR_TRANSFERS

    @property
    def planar(self) -> str:
        return "yuv420p" if self.depth == 8 else "yuv420p10le"

    @property
    def matrix(self) -> str:
        return "bt2020" if self.hdr else "bt709"

    @property
    def primaries(self) -> str:
        return "bt2020" if self.hdr else "bt709"

    @property
    def colorspace(self) -> str:
        return "bt2020nc" if self.hdr else "bt709"

    @property
    def tags(self) -> str:
        """Every segment must carry the same tags, or the engine refuses to join them."""
        place = ":chroma_location=left" if decode.names_chroma_place() else ""
        return (f"setsar=1,setparams=range=tv:color_primaries={self.primaries}:color_trc={self.transfer}"
                f":colorspace={self.colorspace}{place}")

    @property
    def options(self) -> list[str]:
        return ["-colorspace", self.colorspace, "-color_primaries", self.primaries,
                "-color_trc", self.transfer, "-color_range", "tv"]


@dataclass(frozen=True)
class Delivery:
    space: Space
    encoder: tuple[str, ...]
    codec: str
    megabits: int
    notes: tuple[str, ...]

    def summary(self) -> str:
        name = {"hevc": "HEVC", "h264": "H.264"}[self.codec]
        colour = TRANSFER_NAMES.get(self.space.transfer, "SDR")
        return f"{name}, {self.space.depth}-bit, {colour}"


# Encoding again costs a little, and hardware encoders often stay under the
# rate they are given, so the film gets more bits than the camera used.
BITRATE_MARGIN = 1.5
DEFAULT_BITS_PER_PIXEL = 0.2


def upright_size(entry: dict) -> tuple[int, int]:
    """Width and height as the viewer sees them."""
    width, height = entry.get("size") or (0, 0)
    turned = abs(int(entry.get("rotation") or 0) + int(entry.get("rotate_fix") or 0)) % 180 == 90
    return (height, width) if turned else (width, height)


def largest_like(shape: tuple[int, int], entries: Iterable[dict]) -> tuple[int, int]:
    """The largest frame in the user's own video that has this shape."""
    best = shape
    for entry in entries:
        if entry.get("kind") != "video" or entry.get("broll") or entry.get("origin"):
            continue
        width, height = upright_size(entry)
        if not width or not height or width % 2 or height % 2:
            continue
        if abs(width * shape[1] / (height * shape[0]) - 1) < 0.01 and width * height > best[0] * best[1]:
            best = (width, height)
    return best


def at_4k(size: Iterable[int]) -> tuple[int, int]:
    """The same shape with a long side of 3840.  A larger picture stays as it is."""
    width, height = size
    scale = max(1.0, FOUR_K / max(width, height))
    return round(width * scale / 2) * 2, round(height * scale / 2) * 2


def film_size_choice(native: Iterable[int], draft: dict, previous: Optional[dict], moving: bool) -> tuple[tuple[int, int], Optional[str]]:
    """``(size, resolution)`` for a cut whose footage or draft gives ``native``.

    The draft decides first, then what an earlier build was given.  A new cut
    becomes 4K when its footage is at least Full HD.  A size written in the
    draft is kept as it is, unless the draft asks for a resolution too.
    """
    native = tuple(native)
    wanted = draft.get("resolution")
    if wanted is not None and wanted not in RESOLUTIONS:
        raise ValueError(f"choose one of {', '.join(RESOLUTIONS)}")
    if wanted is None:
        if draft.get("size"):
            return native, None
        if previous:
            wanted = (previous.get("features") or {}).get("resolution")
        else:
            wanted = "4k" if moving and max(native) >= FULL_HD else "source"
    return (at_4k(native) if wanted == "4k" else native), wanted


def size_reason(native: Iterable[int], moving: bool) -> str:
    """Why a film is larger than its footage."""
    width, height = native
    what = f"your {width} × {height} footage" if moving else f"{width} × {height}, the largest size at which the photos stay sharp"
    return f"4K, enlarged from {what}"


def format_reasons(draft: dict, moving: bool, previous: Optional[dict], enlarged_from: Optional[Iterable[int]] = None) -> dict[str, str]:
    """Why the film has this size and this length, for the user to read at the review."""
    if enlarged_from:
        size = size_reason(enlarged_from, moving)
    elif draft.get("size"):
        size = draft.get("size_reason") or "set in the draft"
    else:
        size = "the highest resolution in your footage" if moving else "the largest size at which the photos stay sharp"
    length = draft.get("length_reason") or ((previous or {}).get("reasons") or {}).get("length")
    return {key: " ".join(str(text).split())[:300] for key, text in (("size", size), ("length", length)) if text}


def enlargement(picture: tuple[int, int], frame: Iterable[int]) -> float:
    """How much a whole picture grows to fill the frame; 1 when it does not have to."""
    width, height = frame
    factor = min(width / picture[0], height / picture[1]) if all(picture) else 1.0
    return factor if factor > 1.01 else 1.0  # a few pixels of rounding do not count


def enlarged_clips(timeline: dict, media_doc: dict) -> dict[str, list[str]]:
    """Item ids by how much their footage is enlarged, the most enlarged first."""
    entries = media_index(media_doc)
    found: dict[float, list[str]] = {}
    for track in visible_tracks(timeline, "video"):
        for item in track.get("items", []):
            entry = entries.get(item.get("media") or "")
            if entry and entry.get("kind") == "video":
                factor = enlargement(upright_size(entry), timeline["size"])
                if factor > 1:
                    found.setdefault(factor, []).append(item["id"])
    named: dict[str, list[str]] = {}
    for factor, ids in sorted(found.items(), reverse=True):
        named.setdefault(f"{factor:.2g}×", []).extend(ids)
    return named


def format_summary(timeline: dict, media_doc: dict) -> dict:
    """Size, rate and length of the finished film, each with its reason."""
    rate = parse_rate(timeline["rate"])
    width, height = timeline["size"]
    entries = media_index(media_doc)
    clips = [i for track in visible_tracks(timeline, "video") for i in track.get("items", [])
             if (entries.get(i.get("media") or "") or {}).get("kind") == "video"]
    grown = enlarged_clips(timeline, media_doc)
    reasons = timeline.get("reasons") or {}
    out = {
        "size": f"{width} × {height}", "size_reason": reasons.get("size", "set when the cut was first built"),
        "rate": f"{NTSC_RATES.get(rate, f'{float(rate):g}')} fps",
        "length": clock_text(frames_to_seconds(timeline_length_frames(timeline), rate)),
        "length_reason": reasons.get("length", "not written down yet"),
    }
    if grown:
        how = ", ".join(f"{len(ids)} by {factor}" for factor, ids in grown.items())
        out["enlarged"] = f"{sum(map(len, grown.values()))} of {len(clips)} clips are smaller than the film and are enlarged: {how}"
        out["enlarged_clips"] = grown
    return out


def _most(votes: Counter, fallback):
    return votes.most_common(1)[0][0] if votes else fallback


def delivery(clips: Iterable[tuple[float, dict]], size: tuple[int, int], rate: Fraction, *, graded: bool, profile: str = "balanced", codec: Optional[str] = None) -> Delivery:
    """The format that keeps what the footage has.

    ``clips`` holds ``(seconds on screen, probe of the original)`` for the
    shots of the main track.  ``graded`` cuts are Rec.709, because that is what
    the colour step makes.
    """
    requested = codec
    source_seconds = enlarged_seconds = 0.0
    codecs: Counter = Counter()
    transfers: Counter = Counter()
    depth, density = 8, 0.0
    notes: list[str] = []
    odd: set[str] = set()
    for seconds, info in clips:
        hdr = info.get("hdr") or {}
        source_codec = info.get("codec") or "h264"
        codecs[source_codec] += seconds
        transfer = hdr.get("transfer")
        transfers[transfer if transfer in HDR_TRANSFERS else "bt709"] += seconds
        if (hdr.get("bit_depth") or 8) > 8:
            depth = 10
        if any(mark in (hdr.get("pix_fmt") or "") for mark in ("422", "444", "p210", "p216")):
            odd.add("the footage has finer colour detail (4:2:2 or 4:4:4) than this film (4:2:0)")
        if (hdr.get("bit_depth") or 8) > 10:
            odd.add(f"the footage is {hdr['bit_depth']}-bit and this film is 10-bit")
        if hdr.get("dolby_vision"):
            odd.add("Dolby Vision information is left out; the HDR picture under it stays")
        source_seconds += seconds
        if info["size"][0] * info["size"][1] < size[0] * size[1]:
            enlarged_seconds += seconds
        pixels = info["size"][0] * info["size"][1] * float(info["rate"])
        if source_codec in ("hevc", "h264") and info.get("bit_rate") and pixels:
            density = max(density, info["bit_rate"] / pixels)
    codec = _most(codecs, "h264")
    if codec not in ("hevc", "h264"):
        notes.append(f"the footage is {codec}, which this export does not write")
        codec = "hevc"
    codec = requested or (codec if profile == "master" else "hevc")
    transfer = "bt709" if graded else _most(transfers, "bt709")
    if transfer in HDR_TRANSFERS:
        depth = 10
    if depth == 10 and codec == "h264":
        if requested == "h264":
            raise ValueError("10-bit footage needs HEVC. Remove --codec h264 to keep its colour.")
        notes.append("the film is HEVC, because few players show 10-bit H.264")
        codec = "hevc"
    source = size[0] * size[1] * float(rate) * (density * BITRATE_MARGIN or DEFAULT_BITS_PER_PIXEL) / 1e6
    megabits = target_mbps(size, rate, profile, codec=codec, source_mbps=source,
                           upscale=enlarged_seconds > source_seconds / 2)
    encoder, depth_made = decode.film_encoder(codec, depth, tuple(size), fps=rate, mbps=megabits)
    if depth_made != depth:
        notes.append("this computer has no 10-bit encoder, so the film is 8-bit")
        depth, transfer = 8, "bt709"
    if encoder[1] == "libx264" and codec == "hevc":
        if requested == "hevc":
            raise ValueError("no working HEVC encoder; try --codec h264 for 8-bit delivery")
        notes.append("HEVC unavailable; using software H.264")
        codec = "h264"
        megabits = target_mbps(size, rate, profile, codec=codec, source_mbps=source,
                               upscale=enlarged_seconds > source_seconds / 2)
    # Software intermediates still use CRF. Only finished delivery uses an average rate.
    if "-crf" in encoder:
        pos = encoder.index("-crf")
        encoder = encoder[:pos] + encoder[pos + 2:]
    encoder = (*encoder, "-b:v", f"{megabits}M")
    speed = vt_options(encoder[1], profile)
    if speed and decode._encodes((*encoder, *speed, "-bf", "0"), tuple(size), rate):
        encoder = (*encoder, *speed)
    return Delivery(Space(depth, transfer), encoder, codec, megabits, (*notes, *sorted(odd)))


def film_format(job, job_doc: dict, timeline: dict, media: dict, size: tuple[int, int], *,
                profile: str = "balanced", codec: Optional[str] = None) -> Delivery:
    rate = parse_rate(timeline["rate"])
    entries = media_index(media)
    clips = []
    for item in main_track(timeline)["items"]:
        entry = entries.get(item.get("media") or "")
        if entry and entry["kind"] == "video" and item["type"] == "clip":
            path = job.media_path(entry["path"], job_doc)
            if path.is_file():
                clips.append((float(frames_to_seconds(item["frames"], rate)), decode.probe(path)))
    return delivery(clips, size, rate, graded=bool(timeline.get("color_hash")), profile=profile, codec=codec)
