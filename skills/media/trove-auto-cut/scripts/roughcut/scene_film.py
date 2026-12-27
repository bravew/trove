"""Local, frame-indexed capture for opening and closing scenes."""

import hashlib
import io
import json
import subprocess
import tempfile
import threading
from fractions import Fraction
from pathlib import Path

from PIL import Image

from . import decode, photoclip, picture
from .common import RoughCutError, read_json, sha256_file
from .covers import pick_image
from .timeline import main_track, timeline_length_frames

ASSETS = Path(__file__).resolve().parents[2] / "assets"
ENGINE = ASSETS / "remotion/src/bookend.js"
PAGE = ASSETS / "photo-clips/bookend.html"


def scene_name(canvas, item):
    from .scene_assets import check_bookends

    check_bookends(canvas, [item])
    spec = item["bookend"]
    parts = [
        sha256_file(ENGINE),
        sha256_file(PAGE),
        spec,
        item["frames"],
        item["text"],
        canvas.size,
        str(canvas.rate),
        canvas.space.transfer,
    ]
    for pick in spec["picks"]:
        entry = canvas.media[pick["media"]]
        stat = canvas.job.media_path(entry["path"], canvas.job_doc).stat()
        shot = canvas.items.get(pick.get("shot"), item)
        parts.append(
            [
                entry,
                stat.st_size,
                stat.st_mtime_ns,
                canvas.grade.key(shot, entry) if canvas.grade else None,
            ]
        )
    return (
        hashlib.sha256(
            json.dumps(parts, sort_keys=True, default=str).encode()
        ).hexdigest()
        + ".mp4"
    )


# Ask the same evaluator which frames to decode before starting Chrome.
_REQUESTS = """
import {readFileSync} from 'node:fs';
const {specs,frames,fps,width,height}=JSON.parse(readFileSync(0,'utf8'));
const wanted={};
for(let f=0;f<frames;f++) for(const layer of bookend(specs[0],f,frames,fps,width,height)) {
  if(layer.type==='video') wanted[layer.index]=Math.max(wanted[layer.index]??0,layer.offset+1);
}
console.log(JSON.stringify(wanted));
"""


def _moving(canvas, work, data, engine):
    spec = data["specs"][0]
    if not any(p["kind"] == "video" for p in spec["picks"]):
        return
    node, _ = photoclip._tools()
    script = work / "requests.mjs"
    script.write_text(engine + _REQUESTS, encoding="utf-8")
    request = subprocess.run(
        [node, str(script)], input=json.dumps(data), capture_output=True, text=True
    )
    if request.returncode:
        raise RoughCutError(
            "Could not evaluate scene frame requests: " + request.stderr[-500:]
        )
    for key, count in json.loads(request.stdout).items():
        pick = spec["picks"][int(key)]
        entry = canvas.media[pick["media"]]
        shot = {
            **canvas.items.get(pick.get("shot"), {}),
            "in": str(Fraction(str(pick["start"]))),
            "media": entry["id"],
        }
        source = canvas.job.media_path(entry["path"], canvas.job_doc)
        inputs, filters = picture.clip_chain(canvas, shot, entry, source, 0)
        result = subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-loglevel",
                "error",
                *inputs,
                "-an",
                "-vf",
                filters,
                "-frames:v",
                str(count),
                "-q:v",
                "2",
                "-start_number",
                "0",
                str(work / f"v{key}-%d.jpg"),
            ],
            capture_output=True,
        )
        if result.returncode or not (work / f"v{key}-{count - 1}.jpg").exists():
            raise RoughCutError(
                "Could not prepare moving highlight: "
                + result.stderr.decode(errors="replace")[-500:]
            )


def _page(canvas, work, specs, frames, sheet=False):
    media = read_json(canvas.job.media_file)
    for n, pick in enumerate(specs[0]["picks"]):
        pick_image(canvas.job, media, pick, canvas.size).save(
            work / f"p{n}.jpg", quality=96
        )
    if specs[0].get("cover"):
        from .scene_assets import cover_file

        with Image.open(cover_file(canvas.job, specs[0])) as cover:
            cover.convert("RGB").save(work / "p-1.jpg", quality=96)
    data = dict(
        specs=specs,
        frames=frames,
        fps=float(canvas.rate),
        sheet=sheet,
        width=canvas.size[0],
        height=canvas.size[1],
    )
    engine = ENGINE.read_text("utf-8")
    if not sheet:
        _moving(canvas, work, data, engine)
    html = PAGE.read_text("utf-8").replace(
        "/*ENGINE*/",
        engine.replace("export function ", "function ").replace(
            "export const ", "const "
        ),
    )
    page = work / "index.html"
    page.write_text(
        html.replace("/*DATA*/", json.dumps(data).replace("<", r"\u003c")),
        encoding="utf-8",
    )
    return page


def scene_film(canvas, item):
    out = canvas.job.directory / "cache" / "scenes" / scene_name(canvas, item)
    with photoclip._guard:
        lock = photoclip._drawing.setdefault(str(out), threading.Lock())
    with lock:
        if not out.is_file():
            out.parent.mkdir(exist_ok=True, parents=True)
            with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
                page = _page(
                    canvas,
                    Path(tmp),
                    [{**item["bookend"], "title": item["text"]}],
                    item["frames"],
                )
                photoclip._film(page, canvas.size, canvas.rate, item["frames"], 0, out)
    return out, 0


def compare(job, timeline, media, side, variants, sheet):
    from . import preview
    from .gallery_preview import _sheet

    folder = job.directory / "scenes"
    folder.mkdir(exist_ok=True)
    item = main_track(timeline)["items"][0 if side == "intro" else -1]
    specs = [{**item["bookend"], "theme": name, "variant": v} for name, v in variants]
    size = preview.output_size(timeline, 480 if sheet else 960)
    canvas = preview.make_canvas(
        job, timeline, media, size, decode.proxy_encoder(), originals=True
    )
    if sheet:
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            work = Path(tmp)
            page = _page(canvas, work, specs, item["frames"], True)
            process = photoclip._capture(page, size, list(range(len(specs))), 1, work)
            with process.stdout as stream:
                images = [
                    Image.open(io.BytesIO(raw)).convert("RGB")
                    for raw in photoclip._pngs(stream)
                ]
            photoclip._finish(process, work, "scene catalogue")
        out = folder / f"{side}-catalog.jpg"
        _sheet(
            images,
            [f"{name}   /   {v}" for name, v in variants],
            min(4, len(images)),
            side.title(),
            out,
        )
        return [str(out.relative_to(job.directory))]
    paths = []
    edge = round(2 * canvas.rate)
    first = max(0, item["at"] - edge)
    last = min(timeline_length_frames(timeline), item["at"] + item["frames"] + edge)
    for spec in specs:
        item["bookend"] = spec
        canvas.items[item["id"]]["bookend"] = spec
        out = folder / f"{side}-{spec['theme']}-{spec['variant']}.mp4"
        preview.render(
            canvas,
            timeline,
            first,
            last,
            out,
            job.directory / "cache" / "scene-preview",
            loudness=False,
        )
        paths.append(str(out.relative_to(job.directory)))
    return paths
