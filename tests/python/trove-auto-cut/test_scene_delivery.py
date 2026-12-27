import os
import subprocess
from fractions import Fraction

import pytest
from PIL import Image

from fixture_builder import _clip
from roughcut import cli, photoclip, picture, scene_plan, storyboard
from roughcut.common import Job, RoughCutError, read_json, write_json
from roughcut.timeline import main_track
from test_scene_plan import reviewed


def command(job, *argv):
    args = cli.build_parser().parse_args([*argv, "--job", str(job.directory)])
    return args.handler(args)


def test_intersection():
    row = {
        "review": {"use": [{"in": "1/2", "out": "2.5"}]},
        "candidates_s": [[0, 1.1], [1.5, 3]],
    }
    item = {"in": "1", "frames": 60}
    assert scene_plan._range(item, row, Fraction(30)) == (1, 1.5)
    row["candidates_s"] = [[0, 1.1]]
    assert scene_plan._range(item, row, Fraction(30)) is None


def test_plan_revision_and_cover(tmp_path):
    job, timeline, media = reviewed(tmp_path)
    storyboard.commit(job, timeline, media, None)
    plan = command(job, "scenes", "plan")["plan"]
    command(job, "cover", "--export", "--clean", "--width", "640")
    command(job, "scenes", "intro", "--apply", "--cover", "--cut", plan["cut"])
    item = main_track(read_json(job.timeline_file))["items"][0]
    assert item["bookend"]["cover_id"] and item["bookend"]["picks"][0]["media"] == "p1"
    with pytest.raises(RoughCutError, match="Stale"):
        command(job, "scenes", "outro", "--apply", "--cut", plan["cut"])
    with pytest.raises(RoughCutError, match="reviewed"):
        command(job, "scenes", "outro", "--apply", "--pick", "p2")
    command(job, "scenes", "intro", "--remove")
    assert (
        main_track(read_json(job.timeline_file))["items"]
        == main_track(timeline)["items"]
    )


@pytest.mark.skipif(not photoclip.can_draw(), reason="Chrome and Node required")
def test_mixed_delivery(tmp_path):
    job = Job(tmp_path / "job")
    rate = "60/1" if os.getenv("SCENE_UHD") else "30000/1001"
    size = [3840, 2160] if os.getenv("SCENE_UHD") else [640, 360]
    write_json(job.job_file, {"schema": 1, "media_root": str(tmp_path)})
    _clip(tmp_path / "v.mp4", rate, 3, audio=False)
    Image.new("RGB", (320, 180), "orange").save(tmp_path / "p.jpg")
    write_json(
        job.media_file,
        {
            "schema": 1,
            "files": [
                {
                    "id": "v",
                    "path": "v.mp4",
                    "kind": "video",
                    "rate": rate,
                    "duration": "3/1",
                    "size": [320, 180],
                },
                {"id": "p", "path": "p.jpg", "kind": "photo", "size": [320, 180]},
            ],
        },
    )
    command(job, "analyze")
    notes = tmp_path / "notes.json"
    write_json(
        notes,
        {
            "files": {
                "v": {
                    "what": "Moving geometry",
                    "kind": "wide",
                    "use": [{"in": 0, "out": 3, "why": "motion"}],
                },
                "p": {"what": "Orange", "kind": "detail"},
            },
            "interview": [
                {
                    "question": "Opening?",
                    "options": ["Motion", "Still"],
                    "answer": "Motion",
                }
            ],
        },
    )
    command(job, "analyze", "--notes", str(notes))
    draft = tmp_path / "draft.json"
    write_json(
        draft,
        {
            "title": "Geometry",
            "size": size,
            "rate": rate,
            "scenes": [
                {
                    "title": "Patterns",
                    "items": [{"media": "v", "in": "0", "out": "2"}, {"media": "p"}],
                }
            ],
        },
    )
    command(job, "storyboard", "build", "--from", str(draft))
    plan = command(job, "scenes", "plan")["plan"]
    assert {p["media"] for p in plan["intro"]} == {"p", "v"}
    before = job.timeline_file.read_bytes()
    sheet = command(job, "scenes", "intro", "--catalog", "--title", "</script>")
    assert Image.open(job.directory / sheet["output"]).width > 900
    preview = command(job, "scenes", "outro", "--theme", "last-look", "--seconds", "1")
    assert picture.frame_count(job.directory / preview["output"]) == 3 * round(
        Fraction(rate)
    )
    assert before == job.timeline_file.read_bytes()
    command(
        job,
        "scenes",
        "intro",
        "--theme",
        "cinematic-destination",
        "--pick",
        "v",
        "--seconds",
        "4",
        "--apply",
    )
    command(job, "scenes", "outro", "--theme", "last-look", "--seconds", "1", "--apply")
    timeline = read_json(job.timeline_file)
    command(job, "export", "--to", "mp4")
    film = next((job.directory / "exports").rglob("roughcut.mp4"))
    assert picture.frame_count(film) == sum(
        i["frames"] for i in main_track(timeline)["items"]
    )
    assert timeline["size"] == size
    stream = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,r_frame_rate",
            "-of",
            "csv=p=0",
            str(film),
        ],
        text=True,
    )
    assert stream.strip() == f"hevc,{size[0]},{size[1]},{rate}"
    frames = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            str(film),
            "-an",
            "-frames:v",
            "12",
            "-f",
            "framemd5",
            "-",
        ],
        text=True,
    )
    assert (
        len(
            {
                line.split(",")[-1]
                for line in frames.splitlines()
                if not line.startswith("#")
            }
        )
        > 5
    )


def test_scene_audio_and_source_guards(tmp_path):
    import numpy as np
    from roughcut import preview, decode
    from roughcut.scene_assets import check_bookends
    from test_scene_edit import film

    job, timeline, media = film(tmp_path, song_s=20)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=330:sample_rate=48000:duration=20",
            str(tmp_path / "song.wav"),
        ],
        check=True,
    )
    write_json(job.media_file, media)
    write_json(
        job.music_file,
        {
            "schema": 1,
            "track": "song.wav",
            "media": "song",
            "mode": "off",
            "beats": [{"t": str(n), "strength": 1} for n in range(20)],
        },
    )
    storyboard.commit(job, timeline, media, None)
    command(job, "scenes", "intro", "--apply", "--seconds", "2")
    timeline = read_json(job.timeline_file)
    item = main_track(timeline)["items"][0]
    assert item["bookend"]["beats"] == [0, 30]
    canvas = preview.make_canvas(
        job, timeline, media, (640, 360), decode.proxy_encoder(), originals=True
    )
    check_bookends(canvas, [item])
    _, bed = preview.soundtrack.build(canvas, timeline, 0, 120)
    assert bed is not None and all(
        np.max(np.abs(section)) > 0.001 for section in np.array_split(bed, 4)
    )
    with pytest.raises(RoughCutError, match="Remove opening"):
        command(job, "music", "--apply")
    (tmp_path / "p1.jpg").write_bytes(b"changed")
    with pytest.raises(RoughCutError, match="changed"):
        check_bookends(canvas, [item])
    command(job, "scenes", "intro", "--remove")


def test_incomplete_and_unreadable_reviews(tmp_path):
    job, timeline, media = reviewed(tmp_path)
    storyboard.commit(job, timeline, media, None)
    path = job.directory / "analysis.json"
    review = read_json(path)
    for doc in (
        {},
        {**review, "unreadable": ["p3"]},
        {
            **review,
            "files": {
                **review["files"],
                "p3": {"kind": "photo", "review": {"skip": "private"}},
            },
        },
    ):
        write_json(path, doc)
        with pytest.raises(RoughCutError, match="full analyze"):
            command(job, "scenes", "plan")


def test_saved_plan_uses_only_order_and_captions(tmp_path):
    job, timeline, media = reviewed(tmp_path)
    storyboard.commit(job, timeline, media, None)
    plan = command(job, "scenes", "plan")["plan"]
    path = job.directory / "scene-plan.json"
    plan["intro"][0].update(media="p2")
    write_json(path, plan)
    with pytest.raises(RoughCutError, match="reviewed"):
        command(job, "scenes", "intro", "--from-plan", "--apply")
    plan["intro"][0].update(
        media="p1", shot="not-a-shot", start=600, caption="High tide"
    )
    write_json(path, plan)
    command(job, "scenes", "intro", "--from-plan", "--apply")
    pick = main_track(read_json(job.timeline_file))["items"][0]["bookend"]["picks"][0]
    assert (pick["shot"], pick["start"], pick["caption"]) == ("s1", 0, "High tide")
    with pytest.raises(RoughCutError, match="Stale"):
        command(job, "scenes", "outro", "--from-plan", "--apply")
