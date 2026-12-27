"""One film from a folder to a 4K master, through the commands a user's assistant runs.

Everything is synthetic: two short 1080p clips, five photos of one moment and an invented
venue.  It needs Chrome, Node.js and the packages of trove-video-mapview, and no network.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import roughcut
from PIL import Image
from test_maps import _clip, _renderer_ready
from test_photos import textured

from roughcut import decode, photoclip

pytestmark = pytest.mark.skipif(not photoclip.can_draw() or not _renderer_ready(), reason="needs Chrome, Node.js and the map renderer's packages")
SCRIPTS = Path(roughcut.__file__).resolve().parent.parent
LOGO = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="48" fill="#ff00c8"/></svg>'


def test_a_folder_becomes_a_4k_film_with_a_gallery_a_label_and_a_venue_on_the_map(tmp_path):
    folder, job = tmp_path / "week end #é", tmp_path / "weekend-roughcut"

    def cut(*argv: str) -> dict:
        done = subprocess.run([sys.executable, "-m", "roughcut.cli", *argv, "--job", str(job), "--json"], capture_output=True, text=True,
                              cwd=tmp_path, env={**os.environ, "PYTHONPATH": str(SCRIPTS), "TROVE_ROUGHCUT_CACHE": str(tmp_path / "cache")}, timeout=900)
        assert done.returncode == 0, f"{' '.join(argv)}\n{done.stderr[-1500:]}{done.stdout[-1500:]}"
        return json.loads(done.stdout)

    folder.mkdir()
    _clip(folder / "arrival.mov", 3, 440, location="+38.7123-009.1457/", when="2026-10-03T10:00:00Z", size="1920x1080")
    _clip(folder / "leaving.mov", 3, 660, location="+38.7123-009.1457/", when="2026-10-03T12:00:00Z", size="1920x1080")
    for n in range(5):
        exif = Image.Exif()
        exif[0x8769] = {36867: f"2026:10:03 11:0{n}:00", 36880: "+00:00"}
        textured(n, (1600, 1200) if n % 2 else (1200, 1600)).save(folder / f"stall-{n}.jpg", quality=90, exif=exif.tobytes())
    (tmp_path / "logo.svg").write_bytes(LOGO)
    before = {path.name: path.read_bytes() for path in folder.iterdir()}

    cut("ingest", str(folder), "--no-places")
    cut("analyze")
    draft = {
        "title": "Weekend", "assumptions": ["synthetic"], "length_reason": "short on purpose",
        "scenes": [
            {"title": "Arrival", "items": [{"media": "arrival.mov", "in": "0", "out": "3", "what": "Arriving"},
                                           {"type": "title", "text": "The market", "length": "2"}]},
            {"title": "Market", "items": [{"media": f"stall-{n}.jpg", "length": "1.6", "what": f"Stall {n}"} for n in range(5)]},
            {"title": "Leaving", "items": [{"media": "leaving.mov", "in": "0", "out": "3", "what": "Leaving"}]},
        ],
    }
    (job / "draft.json").write_text(json.dumps(draft), encoding="utf-8")

    # The first cut is 4K and has a gallery, and nobody ran a photo or size command.
    built = cut("storyboard", "build", "--from", str(job / "draft.json"))
    assert built["film"]["size"].startswith("3840 × 2160")
    items = json.loads((job / "timeline.json").read_text())["tracks"][0]["items"]
    (gallery,) = [i for i in items if i.get("treatment") == "gallery"]
    assert len(gallery["panels"]) == 4 and not [i for i in items if i.get("treatment") == "full-screen"]
    cut("labels", "--style", "ribbon")

    # The venue is named and allowed by the user, and its logo is the marker.
    place = cut("pins", "list")["stops"][0]["id"]
    cut("pins", "on")
    cut("pins", "set", place, "--name", "Quay Museum", "--visibility", "exact")
    cut("logo", "use", place, "--file", str(tmp_path / "logo.svg"))
    plan = cut("map", "plan", "--places", place, "--seconds", "3")
    for argv in plan["argv"]:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=600)
        assert done.returncode == 0, done.stderr[-1500:]
    cut("map", "place", "--clip", str(job / plan["project"] / "map.mp4"))

    preview = cut("preview")
    findings = json.loads((job / "preview.json").read_text())["findings"]
    assert preview["ok"] and "plain_photos" not in {f.get("kind") for f in findings}
    assert cut("check")["ok"]
    options = cut("export", "--to", "mp4", "--estimate")["estimates"]
    assert [d["profile"] for d in options] == ["compact", "balanced", "high", "master"]
    assert not list(job.glob("exports/*/mp4/roughcut.mp4"))
    export = cut("export", "--to", "mp4")
    delivery = export["delivery"]
    assert delivery["codec"] == "hevc" and delivery["profile"] == "balanced"
    assert delivery["estimated_mb"] == options[1]["estimated_mb"] and delivery["timings_s"]["picture"] > 0

    # The master itself: its size, and each part seen in its own place.
    master = job / export["output"]
    stream = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,codec_name,codec_tag_string:format_tags",
                                        "-of", "json", str(master)], capture_output=True, text=True, check=True).stdout)
    assert stream["streams"][0]["codec_name"] == "hevc" and stream["streams"][0]["codec_tag_string"] == "hvc1"
    assert (stream["streams"][0]["width"], stream["streams"][0]["height"]) == (3840, 2160)
    assert not [key for key in (stream["format"].get("tags") or {}) if "location" in key.lower()]
    timeline = json.loads((job / "timeline.json").read_text())
    up, down = map(int, timeline["rate"].split("/"))
    parts = {i.get("treatment") or i["type"]: i for i in timeline["tracks"][0]["items"]}

    def still(item: dict, share: float) -> np.ndarray:
        at = (item["at"] + item["frames"] * share) * down / up
        return next(iter(decode.read_frames(master, (960, 540), start=at)))[1].astype(int)

    first, later = still(parts["gallery"], 0.35), still(parts["gallery"], 0.7)
    assert abs(first - later).mean() > 2 and first.std() > 20  # photos that move
    title = parts["title"]
    assert abs(still(title, 0.5) - still(title, 0.02)).mean() > 0.5  # the label arrives
    mapped = still(parts["map"], 0.9)
    assert ((mapped[..., 0] > 200) & (mapped[..., 1] < 80) & (mapped[..., 2] > 140)).sum() > 500  # the logo
    assert (master.parent / "credits.md").is_file()
    assert {path.name: path.read_bytes() for path in folder.iterdir()} == before
