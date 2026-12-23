"""H.264 encoder for stage.render: hardware that passes a test encode, otherwise libx264.

Written for Trove. The other scripts in this folder come from Leonxlnx/cinetic.
"""

import re
import subprocess as sp
import sys
import tempfile
import warnings
from functools import lru_cache
from pathlib import Path

import numpy as np

MAC = ("h264_videotoolbox",)
OTHER = ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf")
HARDWARE = MAC if sys.platform == "darwin" else OTHER
# Media Foundation and older AMF builds leave the color description out of the stream.
TAGS = (
    "h264_metadata=video_full_range_flag=0:colour_primaries=1"
    ":transfer_characteristics=1:matrix_coefficients=1"
)


def options(encoder, width, height, fps, crf, threads):
    """FFmpeg output options for one picture.

    encoder is "auto", "libx264", a name in MAC or OTHER, or the tuple an earlier call returned.
    "auto" warns when it falls back to libx264. A named encoder that fails its test raises.
    """
    if not isinstance(encoder, str):
        return tuple(encoder)
    software = ("-c:v", "libx264", "-threads", str(threads), "-preset", "fast", "-crf", str(crf))
    # At crf 0 libx264 is lossless, which none of the hardware encoders can match.
    if encoder == "libx264" or (encoder == "auto" and crf < 1):
        return software
    if encoder not in ("auto", *MAC, *OTHER):
        raise ValueError(f"Choose auto, libx264, {', '.join((*MAC, *OTHER))}.")
    faults = []
    for name in HARDWARE if encoder == "auto" else (encoder,):
        if name not in _built():
            faults.append(f"{name}: not in this FFmpeg build")
            continue
        tests = _variants(name, width, height, fps, 15)
        for test, chosen in zip(tests, _variants(name, width, height, fps, crf)):
            fault = _fault(test, width, height, fps)
            if not fault:
                return chosen
            faults.append(f"{name}: {fault}")
    reasons = "; ".join(faults)
    if encoder != "auto":
        raise RuntimeError(f"Encoder test failed at {width}×{height}. {reasons}")
    warnings.warn(
        f"No hardware encoder passed its test at {width}×{height}. "
        f"Using libx264 on the CPU. {reasons}",
        stacklevel=3,
    )
    return software


def one_header(paths):
    """Joined parts share a single H.264 header. Refuse parts that were encoded with another."""
    headers = {
        sp.check_output(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_data_hash", "sha256"]
            + ["-show_entries", "stream=extradata_hash", "-of", "csv=p=0", str(path)]
        )
        for path in paths
    }
    if len(headers) > 1:
        raise RuntimeError(
            "The saved parts have different H.264 headers, so the encoder or its driver changed. "
            "Render again with a new cache folder, or with encoder='libx264'."
        )


def _variants(name, width, height, fps, crf):
    """Option sets for one hardware encoder, preferred first.

    Levels match libx264 at the same crf on dithered dark gradients. Banding shows there first,
    and an average such as PSNR hides it. Files come out larger than libx264's.
    """
    qp = min(51, max(1, round(crf)))
    rate = round(min(3e8, 0.4 * width * height * fps * 2 ** ((15 - crf) / 6)))
    profile = "high"
    if name == "h264_videotoolbox":
        # FFmpeg offers constant quality on Apple silicon only. Intel Macs take a bitrate.
        level = min(100, max(1, round(min(105 - crf, 120 - 2 * crf))))
        modes = [("-q:v", level), ("-b:v", rate)]
    elif name == "h264_nvenc":
        modes = [
            ("-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", qp, "-b:v", 0, "-spatial-aq", 1)
        ]
    elif name == "h264_qsv":
        modes = [("-preset", "medium", "-global_quality", qp)]
    elif name == "h264_amf":
        modes = [("-quality", "quality", "-rc", "cqp", "-qp_i", qp, "-qp_p", qp, "-qp_b", qp)]
    else:
        # Media Foundation stops at QP 16 and maps quality 70 to QP 24. FFmpeg 7.1 and later also
        # pass -global_quality as the QP. The scenario keeps the encoder from dropping frames.
        profile = 100
        level = min(100, max(1, round(100 - 3.75 * (crf - 16))))
        modes = [
            ("-hw_encoding", 1, "-scenario", "camera_record", "-rate_control", "quality")
            + ("-quality", level, "-global_quality", max(16, qp), "-b:v", rate)
        ]
    head = ("-c:v", name, "-pix_fmt", "nv12", "-profile:v", profile)
    return [tuple(map(str, (*head, *mode, "-g", 250, "-bsf:v", TAGS))) for mode in modes]


@lru_cache(maxsize=1)
def _built():
    listing = sp.run(
        ["ffmpeg", "-hide_banner", "-encoders"], stdin=sp.DEVNULL, capture_output=True, check=True
    )
    return set(re.findall(r"^ V\S* (\S+)", listing.stdout.decode("utf8", "replace"), re.M))


def _card(width, height, frames=6):
    """Moving 4 px tiles over a color ramp. Lost, starved or miscolored frames stand out."""
    tiles = np.random.default_rng(0).integers(-40, 41, (height // 4 + 1, width // 4 + 1), "i2")
    tiles = tiles.repeat(4, 0).repeat(4, 1)[:height, :width]
    ramp = np.linspace(70, 185, width).astype("i2")
    card = np.stack([tiles + ramp, tiles + 128, tiles + ramp[::-1]], -1).astype("u1")
    return np.stack([np.roll(card, 4 * i, 1) for i in range(frames)])


@lru_cache(maxsize=None)
def _fault(test, width, height, fps):
    """What went wrong in a short test encode, or "" when every frame came back intact."""
    card = _card(width, height)
    start = ["ffmpeg", "-hide_banner", "-v", "error"]
    raw = ["-f", "rawvideo", "-pix_fmt", "rgb24"]
    source = [*raw, "-video_size", f"{width}x{height}", "-framerate", str(fps), "-i", "pipe:0"]
    color = "scale=in_range=full:out_color_matrix=bt709:out_range=tv,format=yuv420p"
    # A virus scanner on Windows can still hold the file when the folder is removed.
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        movie = str(Path(folder) / "test.mp4")
        try:
            made = sp.run(
                [*start, *source, "-vf", color, *test, movie],
                input=card.tobytes(),
                capture_output=True,
                timeout=60,
            )
            if made.returncode:
                lines = made.stderr.decode("utf8", "replace").splitlines()
                said = (re.sub(r"^(\[[^\]]*\]\s*)+", "", line).strip() for line in lines)
                # Never "", which would mean that the encoder works.
                return next(filter(None, said), "no message")
            back = sp.run(
                [*start, "-i", movie, *raw, "pipe:1"],
                stdin=sp.DEVNULL,
                capture_output=True,
                timeout=60,
            ).stdout
        except sp.TimeoutExpired:
            return "no answer within 60 seconds"
    if len(back) != card.nbytes:
        return "test frames were lost or resized"
    back = np.frombuffer(back, "u1").reshape(card.shape)
    # Mean error per channel. Sound encodes measured 3.2 at most and starved ones 6.5 or more.
    if max(np.abs(a.astype("i2") - b).mean() for a, b in zip(card, back)) > 5:
        return "test frames came back damaged"
    return ""
