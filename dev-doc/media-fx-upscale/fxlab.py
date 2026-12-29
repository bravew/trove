"""Experiments on fx-upscale against the ffmpeg upscale the media skills use today.

    python3 dev-doc/media-fx-upscale/fxlab.py hang    SOURCE.mp4 --work DIR
    python3 dev-doc/media-fx-upscale/fxlab.py sizes   SOURCE.mp4 --work DIR
    python3 dev-doc/media-fx-upscale/fxlab.py quality SOURCE.mp4 --work DIR
    python3 dev-doc/media-fx-upscale/fxlab.py speed   SOURCE.mp4 --work DIR
    python3 dev-doc/media-fx-upscale/fxlab.py edges   SOURCE.mp4 --work DIR

Every fx-upscale run happens in its own new directory, because fx-upscale writes
"<name> Upscaled.<ext>" beside its input and refuses to replace it.  A run that
stops reporting progress is killed and reported as a hang.  Needs Metal, so it
does not work inside a sandbox that hides the GPU.
"""
import argparse
import json
import os
import re
import resource
import select
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PERCENT = re.compile(rb"(\d+\.\d+)%")
SKILL = Path(__file__).resolve().parents[2] / "skills/media/trove-ffmpeg/scripts"
BT709 = "h264_metadata=colour_primaries=1:transfer_characteristics=1:matrix_coefficients=1:video_full_range_flag=0"
PRORES = ["-c:v", "prores_ks", "-profile:v", "2", "-pix_fmt", "yuv422p10le"]


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


def place(source: Path, work: Path) -> Path:
    """A private directory holding the source under a plain name."""
    room = Path(tempfile.mkdtemp(prefix="run.", dir=work))
    linked = room / f"in{source.suffix.lower()}"
    try:
        os.link(source, linked)
    except OSError:
        shutil.copyfile(source, linked)
    return linked


def run_fx(source: Path, work: Path, width: int, height: int, codec: str = "hevc",
           stall: float = 20.0, limit: float = 900.0) -> dict:
    linked = place(source, work)
    command = ["fx-upscale", str(linked), "--width", str(width), "--height", str(height), "--codec", codec]
    started = moved = time.monotonic()
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    percent, tail, hung, size = b"", b"", False, 0
    while True:
        ready, _, _ = select.select([process.stdout], [], [], 0.5)
        if ready:
            chunk = os.read(process.stdout.fileno(), 65536)
            if not chunk:
                break
            tail = (tail + chunk)[-600:]
            seen = PERCENT.findall(chunk)
            if seen and seen[-1] != percent:
                percent, moved = seen[-1], time.monotonic()
        now = time.monotonic()
        # Progress text is block-buffered on a pipe, so a growing output also counts as alive.
        grown = sum(path.stat().st_size for path in linked.parent.iterdir() if path != linked)
        if grown != size:
            size, moved = grown, now
        if now - moved > stall or now - started > limit:
            hung = True
            process.kill()
            break
    process.wait()
    seconds = time.monotonic() - started
    made = sorted(path for path in linked.parent.iterdir() if path != linked)
    status = "hang" if hung else "ok" if process.returncode == 0 and made else "error"
    plain = re.sub(rb"\x1b\[[0-9;]*[A-Za-z]", b"", tail).decode("utf-8", "replace")
    return {"status": status, "seconds": round(seconds, 2), "exit": process.returncode,
            "percent": percent.decode(), "out": str(made[0]) if made else None,
            "bytes": made[0].stat().st_size if made else 0,
            "message": "" if status == "ok" else plain.strip().splitlines()[-1][:200] if plain.strip() else ""}


def hang(source: Path, work: Path, repeats: int) -> None:
    silent = work / "silent.mp4"
    clean = work / "clean.mp4"
    ffmpeg("-i", str(source), "-map", "0:v:0", "-c", "copy", str(silent))
    ffmpeg("-i", str(source), "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-crf", "12",
           "-preset", "fast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(clean))
    cases = [
        ("remux+ac3 2160p hevc", source, 3840, 2160, "hevc"),
        ("remux no-audio 2160p hevc", silent, 3840, 2160, "hevc"),
        ("re-encoded+aac 2160p hevc", clean, 3840, 2160, "hevc"),
        ("remux+ac3 1440p hevc", source, 2560, 1440, "hevc"),
        ("remux+ac3 2160p h264", source, 3840, 2160, "h264"),
        ("remux+ac3 2160p prores", source, 3840, 2160, "prores"),
    ]
    for label, path, width, height, codec in cases:
        for attempt in range(1, repeats + 1):
            result = run_fx(path, work, width, height, codec)
            print(json.dumps({"case": label, "try": attempt, **result}), flush=True)
            if result["out"]:
                shutil.rmtree(Path(result["out"]).parent)


def sizes(source: Path, work: Path, repeats: int) -> None:
    """Which output sizes and codecs stall, with a long wait so slow is not mistaken for stuck."""
    cases = [(2560, 1440, "hevc"), (2880, 1620, "hevc"), (3200, 1800, "hevc"),
             (3840, 2160, "hevc"), (3840, 2160, "h264"), (3840, 2160, "prores")]
    for width, height, codec in cases:
        for attempt in range(1, repeats + 1):
            result = run_fx(source, work, width, height, codec, stall=60)
            print(json.dumps({"size": f"{width}x{height}", "codec": codec, "try": attempt, **result}), flush=True)
            if result["out"]:
                shutil.rmtree(Path(result["out"]).parent)


def scores(made: Path, reference: Path, work: Path) -> dict:
    """PSNR, SSIM, VMAF and VMAF-NEG (which does not reward sharpening) of `made`."""
    log = work / "vmaf.json"
    prepare = "settb=AVTB,setpts=N,format=yuv420p"
    models = "version=vmaf_v0.6.1\\:name=vmaf|version=vmaf_v0.6.1neg\\:name=neg"
    graph = (f"[0:v]{prepare}[made];[1:v]{prepare}[ref];[made][ref]libvmaf=model='{models}'"
             f":feature='name=psnr|name=float_ssim':n_threads=8:log_fmt=json:log_path={log}")
    ffmpeg("-i", str(made), "-i", str(reference), "-lavfi", graph, "-f", "null", "-")
    pooled = json.loads(log.read_text())["pooled_metrics"]
    names = {"psnr_y": "psnr_y", "psnr_cb": "psnr_cb", "psnr_cr": "psnr_cr", "float_ssim": "ssim",
             "vmaf": "vmaf", "neg": "vmaf_neg"}
    return {short: round(pooled[name]["mean"], 4 if short == "ssim" else 2) for name, short in names.items()}


def stream(path: Path) -> dict:
    shown = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
                            "stream=codec_name,pix_fmt,width,height,color_space,color_range,nb_read_packets"
                            ":format=bit_rate,size", "-of", "json", str(path)],
                           check=True, capture_output=True, text=True)
    found = json.loads(shown.stdout)
    return {**found["streams"][0], "mbps": round(int(found["format"]["bit_rate"]) / 1e6, 1)}


def quality(source: Path, work: Path, repeats: int) -> None:
    reference = work / "reference.mp4"
    ffmpeg("-i", str(source), "-map", "0:v:0", "-c", "copy", "-bsf:v", BT709, str(reference))
    for low_w, low_h in ((960, 540), (1280, 720)):
        low = work / f"low{low_h}.mp4"
        ffmpeg("-i", str(reference), "-vf", f"scale={low_w}:{low_h}:flags=bicubic+accurate_rnd", "-c:v", "libx264",
               "-crf", "10", "-preset", "medium", "-pix_fmt", "yuv420p", "-bsf:v", BT709, str(low))
        made = {}
        filters = {"bicubic": "scale=1920:1080:flags=bicubic",
                   "lanczos": "scale=1920:1080:flags=lanczos",
                   "lanczos+cas0.4": "scale=1920:1080:flags=lanczos+accurate_rnd,cas=strength=0.4"}
        for name, chain in filters.items():
            made[name] = work / f"{low_h}-{name.replace('+', '-')}.mov"
            ffmpeg("-i", str(low), "-vf", chain, *PRORES, str(made[name]))
            made[f"{name} -> hevc 9M"] = work / f"{low_h}-{name.replace('+', '-')}-hevc.mp4"
            ffmpeg("-i", str(low), "-vf", chain, "-c:v", "hevc_videotoolbox", "-prio_speed", "1", "-b:v", "9M",
                   "-pix_fmt", "yuv420p", "-tag:v", "hvc1", str(made[f"{name} -> hevc 9M"]))
        for name, codec in (("fx", "prores"), ("fx direct hevc", "hevc")):
            result = run_fx(low, work, 1920, 1080, codec)
            if result["status"] != "ok":
                print(json.dumps({"from": low_h, "method": name, **result}), flush=True)
                continue
            made[name] = Path(result["out"])
        if "fx" in made:
            made["fx -> hevc 9M"] = work / f"{low_h}-fx-hevc.mp4"
            ffmpeg("-i", str(made["fx"]), "-c:v", "hevc_videotoolbox", "-prio_speed", "1", "-b:v", "9M",
                   "-pix_fmt", "yuv420p", "-tag:v", "hvc1", str(made["fx -> hevc 9M"]))
        for name, path in made.items():
            print(json.dumps({"from": low_h, "method": name, **scores(path, reference, work), **stream(path)}), flush=True)


def timed(command: list) -> tuple[float, float]:
    before = resource.getrusage(resource.RUSAGE_CHILDREN)
    started = time.monotonic()
    subprocess.run(command, check=True, capture_output=True)
    wall = time.monotonic() - started
    after = resource.getrusage(resource.RUSAGE_CHILDREN)
    return wall, after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime


def speed(source: Path, work: Path, repeats: int) -> None:
    """1080p to 2160p: the skill tools as they are, matched-bitrate ffmpeg, and fx-upscale."""
    scale = "scale=3840:2160:flags=lanczos"
    hevc = ["-c:v", "hevc_videotoolbox", "-prio_speed", "1", "-b:v", "28M", "-pix_fmt", "yuv420p", "-tag:v", "hvc1",
            "-c:a", "aac", "-b:a", "192k"]

    def tool(name: str, *args: str):
        return lambda out: [sys.executable, str(SKILL / name), str(source), *args, "-o", str(out), "--overwrite"]

    def direct(chain: str):
        return lambda out: ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(source), "-vf", chain, *hevc, str(out)]

    methods = {
        "fit.py --width 3840 (x264 medium)": tool("fit.py", "--width", "3840"),
        "fit.py --width 3840 --hw": tool("fit.py", "--width", "3840", "--hw"),
        "export.py --preset youtube4k (x264 slow)": tool("export.py", "--preset", "youtube4k", "--no-normalize"),
        "ffmpeg lanczos -> hevc_vt 28M": direct(scale),
        "ffmpeg lanczos+cas -> hevc_vt 28M": direct(scale + "+accurate_rnd,cas=strength=0.4"),
    }
    for label, build in methods.items():
        walls, cpus, out = [], [], work / "speed.mp4"
        for _ in range(repeats):
            wall, cpu = timed(build(out))
            walls.append(wall)
            cpus.append(cpu)
        print(json.dumps({"method": label, "wall_s": round(statistics.median(walls), 2),
                          "cpu_s": round(statistics.median(cpus), 1), **stream(out)}), flush=True)
        out.unlink()
    for label, codec in (("fx-upscale direct hevc", "hevc"), ("fx-upscale prores -> hevc_vt 28M", "prores")):
        walls, last = [], {}
        for _ in range(repeats):
            result = run_fx(source, work, 3840, 2160, codec)
            if result["status"] != "ok":
                print(json.dumps({"method": label, **result}), flush=True)
                continue
            out, wall = Path(result["out"]), result["seconds"]
            if codec == "prores":
                final = out.parent / "final.mp4"
                wall += timed(["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(out), "-i", str(source),
                               "-map", "0:v:0", "-map", "1:a:0?", *hevc, str(final)])[0]
                out = final
            walls.append(wall)
            last = stream(out)
            shutil.rmtree(out.parent)
        if walls:
            print(json.dumps({"method": label, "wall_s": round(statistics.median(walls), 2), **last}), flush=True)


def described(path: Path) -> str:
    shown = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                            "stream=codec_type,codec_name,width,height,pix_fmt,sample_aspect_ratio,color_range,"
                            "color_space,color_transfer,r_frame_rate,avg_frame_rate:stream_side_data=rotation",
                            "-of", "json", str(path)], check=True, capture_output=True, text=True)
    parts = []
    for found in json.loads(shown.stdout)["streams"]:
        if found.pop("codec_type") != "video":
            parts.append(found["codec_name"])
            continue
        found.pop("r_frame_rate", None)
        turned = [item.get("rotation") for item in found.pop("side_data_list", [])]
        parts.append(" ".join(f"{value}" if key in ("codec_name", "pix_fmt") else f"{key}={value}"
                              for key, value in found.items()) + (f" rotation={turned[0]}" if turned else ""))
    return " | ".join(parts)


def edges(source: Path, work: Path, repeats: int) -> None:
    """Inputs a skill could meet, made from two seconds of the source."""
    base = work / "base.mp4"
    ffmpeg("-i", str(source), "-t", "2", "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-crf", "14",
           "-pix_fmt", "yuv420p", "-c:a", "aac", str(base))
    video = ["-an", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p"]
    hevc10 = ["-an", "-c:v", "libx265", "-crf", "14", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1",
              "-x265-params", "log-level=error"]

    def made(name: str, *args: str) -> Path:
        ffmpeg(*args, str(work / name))
        return work / name

    inputs = {
        "anamorphic 1440x1080 SAR 4:3": made("anamorphic.mp4", "-i", str(base), "-vf", "scale=1440:1080,setsar=4/3", *video),
        "rotated 90": made("rotated.mp4", "-display_rotation", "90", "-i", str(base), "-c", "copy"),
        "10-bit SDR": made("ten.mp4", "-i", str(base), *hevc10),
        "HLG HDR": made("hlg.mp4", "-i", str(base), "-vf", "setparams=color_primaries=bt2020:color_trc=arib-std-b67:"
                        "colorspace=bt2020nc", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67",
                        "-colorspace", "bt2020nc", *hevc10),
        "full range": made("full.mp4", "-i", str(base), "-vf", "scale=in_range=tv:out_range=pc,format=yuvj420p",
                           "-an", "-c:v", "libx264", "-crf", "14", "-color_range", "pc"),
        "variable frame rate": made("vfr.mp4", "-i", str(base), "-vf", "select='lt(n,12)+not(mod(n,3))'", "-fps_mode",
                                    "vfr", *video),
        "two audio + text subtitle": made("tracks.mp4", "-i", str(base), "-f", "lavfi", "-i", "sine=d=2", "-i",
                                          str(subtitle(work)), "-map", "0:v", "-map", "0:a", "-map", "1:a", "-map",
                                          "2:s", "-c:v", "copy", "-c:a", "aac", "-c:s", "mov_text"),
    }
    rows = [(label, path, ["--width", "3840"]) for label, path in inputs.items()]
    rows += [("height only", base, ["--height", "2160"]), ("short -h", base, ["-h", "2160"]),
             ("no size (2x)", base, []), ("width 998 (odd height)", base, ["--width", "998"]),
             ("downscale to 1280", base, ["--width", "1280"]),
             ("MTS container", made("raw.mts", "-i", str(base), "-c", "copy", "-f", "mpegts"), ["--width", "3840"])]
    for label, path, size in rows:
        linked = place(path, work)
        try:
            done = subprocess.run(["fx-upscale", str(linked), *size], capture_output=True, text=True, timeout=60)
            exit_code = done.returncode
            said = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", done.stdout + done.stderr)
        except subprocess.TimeoutExpired:
            exit_code, said = "timeout", ""
        outputs = [item for item in linked.parent.iterdir() if item != linked]
        note = next((line for line in said.splitlines() if "rror" in line or "USAGE" in line), "")
        print(f"{label}: exit={exit_code} {note[:150]}\n    in : {described(path)}")
        for output in outputs:
            try:
                print(f"    out: {described(output)}")
            except subprocess.CalledProcessError:
                print(f"    out: unreadable {output.stat().st_size} bytes")
        if label == "height only" and outputs:
            again = subprocess.run(["fx-upscale", str(linked), *size], capture_output=True, text=True, timeout=60)
            print(f"    second run over an existing output: exit={again.returncode} "
                  + next((line for line in (again.stdout + again.stderr).splitlines() if "rror" in line), ""))
        sys.stdout.flush()


def subtitle(work: Path) -> Path:
    path = work / "line.srt"
    path.write_text("1\n00:00:00,000 --> 00:00:01,500\nhello\n")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("experiment", choices=["hang", "sizes", "quality", "speed", "edges"])
    parser.add_argument("source", type=Path)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=True)
    run = {"hang": hang, "sizes": sizes, "quality": quality, "speed": speed, "edges": edges}[args.experiment]
    run(args.source.resolve(), args.work.resolve(), args.repeats)
    return 0


if __name__ == "__main__":
    sys.exit(main())
