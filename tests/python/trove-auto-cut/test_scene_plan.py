from pathlib import Path

import pytest
from PIL import Image

from roughcut import analysis, storyboard
from roughcut.common import Job, RoughCutError, write_json
from roughcut.timeline import empty_timeline, main_track


def reviewed(root: Path):
    job = Job(root / "job")
    write_json(job.job_file, {"schema": 1, "media_root": str(root)})
    media = {"schema": 1, "files": []}
    timeline = empty_timeline("30/1", [640, 360], title="By the sea")
    timeline["scenes"] = [{"id": "sc001", "title": "Arrival"}]
    review = {"files": {}, "signatures": {}, "bursts": [{"photos": ["p0", "p1"]}]}
    for n, colour in enumerate(["blue", "red", "orange", "green"]):
        key = f"p{n}"
        Image.new("RGB", (640, 360), colour).save(root / f"{key}.jpg")
        entry = {"id": key, "path": f"{key}.jpg", "kind": "photo", "size": [640, 360]}
        media["files"].append(entry)
        review["signatures"][key] = analysis._signature(job, entry)
        review["files"][key] = {
            "kind": "photo",
            "sharpness": n + 1,
            "review": {"kind": "wide", "what": "Sea"}
            if n != 2
            else {"skip": "private"},
        }
        if n < 3:
            main_track(timeline)["items"].append(
                {
                    "id": f"s{n}",
                    "type": "photo",
                    "media": key,
                    "at": 90 * n,
                    "frames": 90,
                    "scene": "sc001",
                }
            )
    write_json(job.media_file, media)
    write_json(job.directory / "analysis.json", review)
    return job, timeline, media


def test_plan_needs_current_evidence_and_applied_board(tmp_path):
    from roughcut.scene_plan import context

    job, timeline, media = reviewed(tmp_path)
    with pytest.raises(RoughCutError, match="storyboard"):
        context(job)
    board = storyboard.commit(job, timeline, media, None)
    plan = context(job)[-1]
    assert [x["media"] for x in plan["intro"]] == ["p1"]
    job.storyboard_file.write_text(board.replace("Arrival", "Departure"))
    with pytest.raises(RoughCutError):
        context(job)
    job.storyboard_file.write_text(board)
    (tmp_path / "p3.jpg").write_bytes(b"changed")
    with pytest.raises(RoughCutError, match="p3"):
        context(job)
