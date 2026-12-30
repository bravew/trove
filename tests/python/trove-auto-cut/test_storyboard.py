"""storyboard.md round trip: every edit counts, and nothing else does."""
from __future__ import annotations

import json
import re
from fractions import Fraction

import pytest

from roughcut import layout, storyboard
from roughcut.cli import build_parser
from roughcut.common import Job, RoughCutError, parse_fraction, parse_time_value

RATE = Fraction(30000, 1001)


def _video(media_id, path, seconds="20/1", rate="30000/1001", when="10:00"):
    return {"id": media_id, "path": path, "kind": "video", "duration": seconds, "rate": rate, "size": [1920, 1080],
            "captured": {"utc": f"2026-10-03T{when}:00Z"}}


@pytest.fixture
def job(tmp_path):
    job = Job(tmp_path / "trip-roughcut")
    job.directory.mkdir()
    files = [
        _video("m001", "a/walk.mp4", when="10:00"),
        _video("m002", "a/market | stalls.mp4", rate="60000/1001", when="10:10"),
        _video("m003", "b/walk.mp4", rate="25/1", when="10:20"),
        _video("m004", "b/boat.mp4", when="10:30"),
        {"id": "m005", "path": "skyline.jpg", "kind": "photo", "size": [4000, 3000]},
        {"id": "m006", "path": "song.m4a", "kind": "audio", "duration": "60/1"},
    ]
    places = {"schema": 1, "enabled": True, "places": [
        {"id": "p001", "name": "Old Port", "lat": 45.50884123456789, "lng": -73.5540017, "accuracy_m": 4.7,
         "visibility": "exact", "source": "exif", "media": ["m001", "m002"]},
        {"id": "p002", "name": "Canal", "lat": 45.4, "lng": -73.5, "visibility": "hidden", "source": "exif", "media": ["m004"]},
    ]}
    for path, doc in ((job.job_file, {"schema": 1, "media_root": str(tmp_path)}), (job.media_file, {"schema": 1, "files": files}),
                      (job.places_file, places)):
        path.write_text(json.dumps(doc))
    draft = {
        "title": "Montreal",
        "assumptions": ["YouTube, 16:9"],
        "scenes": [
            {"title": "Morning walk", "items": [
                {"media": "m001", "in": "1.23456", "out": "6.0", "what": "Crossing the bridge"},
                {"media": "m002", "in": "2", "out": "7", "what": "Stalls open", "transition": "dissolve 0.4"},
                {"media": "m004", "in": "0", "length": "2", "over": True, "offset": "1", "what": "Boat passes"},
            ]},
            {"title": "Canal", "items": [
                {"media": "m003", "in": "3", "out": "8", "what": "Lock gates"},
                {"media": "skyline.jpg", "length": "3", "what": "Skyline"},
                {"type": "title", "text": "The end", "length": "2"},
            ]},
        ],
        "left_out": [{"media": "m004", "in": "10", "out": "14", "reason": "Lens covered", "evidence": "sheets/scan-001.jpg"}],
    }
    (job.directory / "draft.json").write_text(json.dumps(draft))
    run(job, "build", "--from", str(job.directory / "draft.json"))
    return job


def run(job, *argv):
    args = build_parser().parse_args(["storyboard", *argv, "--job", str(job.directory)])
    return storyboard.run_storyboard_command(args)


def timeline(job):
    return json.loads(job.timeline_file.read_text())


def item(job, item_id):
    return next(i for t in timeline(job)["tracks"] for i in t["items"] if i["id"] == item_id)


def edit(job, item_id, **cells):
    """Change cells of one row the way a person would."""
    lines = job.storyboard_file.read_text().splitlines()
    for index, line in enumerate(lines):
        if line.startswith(f"| {item_id} |"):
            values = re.split(r"(?<!\\)\|", line)[1:-1]
            for name, value in cells.items():
                values[storyboard.COLUMNS.index(name)] = f" {value} "
            lines[index] = "|" + "|".join(values) + "|"
            break
    else:
        raise AssertionError(f"no row {item_id}")
    job.storyboard_file.write_text("\n".join(lines) + "\n")


def swap(job, first, second):
    job.storyboard_file.write_text(job.storyboard_file.read_text().replace(first, second, 1))


def row(job, item_id):
    return next(line for line in job.storyboard_file.read_text().splitlines() if line.startswith(f"| {item_id} |"))


def move_row(job, item_id, after):
    text, moving, target = job.storyboard_file.read_text(), row(job, item_id), row(job, after)
    text = text.replace(moving + "\n", "", 1).replace(target + "\n", target + "\n" + moving + "\n", 1)
    job.storyboard_file.write_text(text)


def order(job):
    return [i["id"] for i in timeline(job)["tracks"][0]["items"]]


def test_the_draft_becomes_a_storyboard_a_person_can_read(job):
    text = job.storyboard_file.read_text()
    assert "Revision 1 · 0:20 · 29.97 fps · Beat match: off · Map pins: on · Colour: as recorded" in text
    assert "Assumed, because nobody was asked: YouTube, 16:9." in text
    assert "Place: Old Port · Pin p001 · 45.50884123456789, -73.5540017 (±4.7 m, from the photo)" in text
    assert "| s001 | yes | 00:00:00;00 | 4.8 s | Crossing the bridge | a/walk.mp4 | 1.23 | 6.01 | cut |  |  |" in text
    assert "| b001 | proposed | 00:00:05;23 | 2.0 s | Over s002 from 1.0 s: Boat passes | boat.mp4 |" in text
    assert "| t001 | yes | 00:00:17;23 | 2.0 s | The end | Title |  |  | cut |  |  |" in text
    assert "| r001 | boat.mp4 | 0:10 to 0:14 | Lens covered |" in text
    assert "market \\| stalls.mp4" in text


def test_an_unchanged_storyboard_changes_nothing(job):
    before = job.timeline_file.read_bytes(), job.storyboard_file.read_bytes(), job.places_file.read_bytes()
    result = run(job, "apply")
    assert result["changes"] == ["none"] and result["revision"] == 1
    assert (job.timeline_file.read_bytes(), job.storyboard_file.read_bytes(), job.places_file.read_bytes()) == before


def test_a_photo_from_the_web_waits_for_a_yes_like_other_b_roll(job):
    media = json.loads(job.media_file.read_text())
    entry = next(e for e in media["files"] if e["path"] == "skyline.jpg")
    entry.update(path=str(job.directory / "broll" / "skyline.jpg"), broll={"source": "commons"})
    job.media_file.write_text(json.dumps(media))
    draft = job.directory / "draft.json"
    draft.write_text(draft.read_text().replace('"skyline.jpg"', f'"{entry["id"]}"'))
    run(job, "build", "--from", str(draft))
    photo = next(i for t in timeline(job)["tracks"] for i in t["items"] if i["type"] == "photo")
    assert photo["status"] == "proposed" and f"| {photo['id']} | proposed |" in row(job, photo["id"])
    edit(job, photo["id"], Keep="yes")
    assert f"{photo['id']} is approved" in run(job, "apply")["changes"]
    assert item(job, photo["id"])["status"] == "approved"


def test_a_formatter_that_realigns_the_table_makes_no_edit(job):
    text = job.storyboard_file.read_text()
    text = re.sub(r" \| ", "   |  ", text).replace("|---|", "| :--- |")
    job.storyboard_file.write_text("\ufeff" + text.replace("\n", "\r\n"))
    assert run(job, "check")["changes"] == ["none"]


def test_a_shortened_number_never_moves_the_other_end(job):
    exact = item(job, "s001")["in"]
    assert "1.23 |" in row(job, "s001") and exact != "123/100"
    edit(job, "s001", Out="5.50")
    result = run(job, "apply")
    assert item(job, "s001")["in"] == exact
    end = parse_fraction(exact) + item(job, "s001")["frames"] / RATE
    assert abs(end - Fraction(11, 2)) <= Fraction(1, 2) / RATE
    assert result["revision"] == 2 and "Out 6.01 → 5.51" in result["changes"][0]


def test_length_in_and_out_edits(job):
    edit(job, "s001", Length="3")
    edit(job, "s002", In="0:03.004")
    edit(job, "p001", Length="4.5 s")
    run(job, "apply")
    assert item(job, "s001")["frames"] == 90
    # 59.94 fps source: In snaps to its own frame grid and Out stays.
    assert parse_fraction(item(job, "s002")["in"]) * Fraction(60000, 1001) == 180
    assert item(job, "s002")["frames"] == round((Fraction(7) - Fraction(180 * 1001, 60000)) * RATE)
    assert item(job, "p001")["frames"] == 135
    ends = [(i["at"], i["at"] + i["frames"]) for i in timeline(job)["tracks"][0]["items"]]
    assert all(a[1] == b[0] for a, b in zip(ends, ends[1:]))


def test_length_and_out_that_disagree_are_a_question(job):
    edit(job, "s003", Length="2.0 s", Out="7.00")
    before = job.timeline_file.read_bytes()
    result = run(job, "apply")
    assert result["ok"] is False and "Which one wins" in result["questions"][0]
    assert job.timeline_file.read_bytes() == before
    assert run(job, "apply", "--prefer", "out")["ok"]
    assert item(job, "s003")["frames"] == 120


def test_length_and_out_that_agree_are_accepted(job):
    edit(job, "s003", Length="4.0 s", Out="7.00")
    assert run(job, "apply")["ok"] and item(job, "s003")["frames"] == 120


def test_keep_no_leaves_out_and_restore_brings_back_the_exact_shot(job):
    before = timeline(job)
    edit(job, "s002", Keep="no", Notes="Too crowded")
    result = run(job, "apply")
    assert order(job) == ["s001", "s003", "p001", "t001"]
    assert "b001 moved to Left out" in " ".join(result["notes"])
    assert "Too crowded" in row(job, "s002")
    with pytest.raises(RoughCutError, match="Restore s002 first"):
        run(job, "restore", "--id", "b001")
    run(job, "restore", "--id", "s002")
    run(job, "restore", "--id", "b001")
    after = timeline(job)
    for key in ("tracks", "scenes", "rejected"):
        assert after[key] == before[key]


def test_neighbours_left_out_together_come_back_in_place(job):
    edit(job, "s003", Keep="no")
    edit(job, "p001", Keep="no")
    run(job, "apply")
    run(job, "restore", "--id", "p001")
    assert order(job) == ["s001", "s002", "p001", "t001"]
    run(job, "restore", "--id", "s003")
    assert order(job) == ["s001", "s002", "s003", "p001", "t001"]


def test_a_rejected_range_can_be_restored_where_it_happened(job):
    result = run(job, "restore", "--id", "r001")
    assert order(job) == ["s001", "s002", "s003", "r001", "p001", "t001"]
    assert item(job, "r001")["in"] == "10/1" or abs(parse_fraction(item(job, "r001")["in"]) - 10) < 1 / RATE
    assert item(job, "r001")["scene"] == "sc002" and "after s003" in result["changes"][0]
    assert timeline(job)["rejected"] == []


def test_a_deleted_row_is_left_out_and_not_lost(job):
    swap(job, row(job, "p001") + "\n", "")
    run(job, "apply")
    assert "p001" not in order(job) and "Row deleted" in row(job, "p001")


def test_rows_and_scenes_can_be_reordered(job):
    move_row(job, "s001", after="b001")
    result = run(job, "apply")
    assert order(job) == ["s002", "s001", "s003", "p001", "t001"]
    # The b-roll stays one second into the shot it covers, and a first shot cannot dissolve.
    assert item(job, "b001")["at"] == 30
    assert "transition" not in item(job, "s002") and "became a cut" in " ".join(result["notes"])
    text = job.storyboard_file.read_text()
    first, second = text.index("## Scene 1."), text.index("## Scene 2.")
    end = text.index("## Requests")
    job.storyboard_file.write_text(text[:first] + text[second:end] + text[first:second] + text[end:])
    run(job, "apply")
    assert order(job) == ["s003", "p001", "t001", "s002", "s001"]
    assert [s["title"] for s in timeline(job)["scenes"]] == ["Canal", "Morning walk"]


def test_moving_a_row_to_another_scene_and_broll_to_another_shot(job):
    move_row(job, "s001", after="s003")
    move_row(job, "b001", after="p001")
    run(job, "apply")
    assert item(job, "s001")["scene"] == "sc002"
    assert item(job, "b001")["at"] == item(job, "p001")["at"] + 30


def test_transition_notes_titles_and_description(job):
    edit(job, "s003", Transition="dissolve 0.5", Notes="louder \\| here", What="Gates open")
    edit(job, "t001", What="Fin")
    edit(job, "b001", What="Over s002 from 2 s: Boat")
    swap(job, "## Scene 2. Canal", "## Scene 2. The canal")
    swap(job, "# Montreal", "# Montreal in a day")
    run(job, "apply")
    doc = timeline(job)
    assert item(job, "s003")["transition"] == {"kind": "dissolve", "frames": 15}
    assert item(job, "s003")["notes"] == "louder | here" and item(job, "s003")["why"] == "Gates open"
    assert item(job, "t001")["text"] == "Fin" and item(job, "b001")["why"] == "Boat"
    assert item(job, "b001")["at"] == item(job, "s002")["at"] + 60
    assert doc["scenes"][1]["title"] == "The canal" and doc["title"] == "Montreal in a day"
    edit(job, "s003", Transition="cut")
    run(job, "apply")
    assert "transition" not in item(job, "s003")


def test_the_picture_in_a_renamed_scene_is_not_a_request(job, monkeypatch):
    monkeypatch.setattr(storyboard.captures, "scene_strips", lambda job, number, shots, entries: [f"sheets/board-{number}-001.jpg"])
    edit(job, "s003", Notes="louder")
    run(job, "apply")
    assert "![Scene 2](sheets/board-2-001.jpg)" in job.storyboard_file.read_text()
    swap(job, "## Scene 2. Canal", "## Scene 2. The canal")
    swap(job, "![Scene 1](sheets/board-1-001.jpg)", "![Scene 1](sheets/board-1-001.jpg)\n\nMake this scene calmer")
    result = run(job, "check")
    assert len(result["requests"]) == 1 and "calmer" in result["requests"]["1"]


@pytest.mark.parametrize("typed, offset, text", [
    ("Over s002 from 1.2 s: Harbour", "1.2", "Harbour"),
    ("Over from 1.2 s: Harbour", "1.2", "Harbour"),
    ("Over s002: Harbour", None, "Harbour"),
    ("Over: Harbour", None, "Harbour"),
])
def test_a_new_title_over_a_shot_never_shows_its_own_timing(typed, offset, text):
    row = dict.fromkeys(storyboard.COLUMNS, "")
    spec = storyboard._new_spec({**row, "What": typed, "Source": "Title", "Length": "2"})
    assert (spec["over"], spec["offset"], spec["what"]) == (True, offset, text)


def test_place_names_and_pins(job):
    swap(job, "Place: Old Port · Pin p001 · 45.50884123456789, -73.5540017", "Place: Vieux-Port · Pin p001 · 45.51, -73.56")
    result = run(job, "apply")
    pin = json.loads(job.places_file.read_text())["places"][0]
    assert (pin["name"], pin["lat"], pin["lng"], pin["edited_by_user"]) == ("Vieux-Port", 45.51, -73.56, True)
    assert "accuracy_m" not in pin and len(result["changes"]) == 2
    assert "Place: Vieux-Port · Pin p001 · 45.51, -73.56 (set by you)" in job.storyboard_file.read_text()


def test_correcting_only_the_name_does_not_move_the_pin(job):
    swap(job, "Place: Old Port", "Place: Vieux-Port")
    run(job, "apply")
    pin = json.loads(job.places_file.read_text())["places"][0]
    assert pin["lat"] == 45.50884123456789 and pin["accuracy_m"] == 4.7


def test_pins_off_shows_names_only(job):
    places = json.loads(job.places_file.read_text())
    places["enabled"] = False
    job.places_file.write_text(json.dumps(places))
    run(job, "build")
    text = job.storyboard_file.read_text()
    assert "Place: Old Port\n" in text and "45.5" not in text and "Map pins: off" in text


def test_calculated_columns_have_no_effect_and_say_so(job):
    edit(job, "s002", Programme="00:00:10;00", Source="boat.mp4")
    result = run(job, "apply")
    assert result["changes"] == ["none"] and len(result["ignored"]) == 2
    assert "it is calculated" in result["ignored"][0]


def test_locked_rows_do_not_change(job):
    edit(job, "s002", Keep="locked")
    run(job, "apply")
    locked = item(job, "s002")
    for change in (lambda: edit(job, "s002", Out="6.00"), lambda: edit(job, "s002", Keep="no"),
                   lambda: swap(job, row(job, "s002") + "\n", ""), lambda: move_row(job, "s002", after="s003")):
        text = job.storyboard_file.read_text()
        change()
        result = run(job, "apply")
        assert result["ok"] is False and "locked" in result["problems"][0]
        job.storyboard_file.write_text(text)
    # A change before it moves its programme time and nothing else.
    edit(job, "s001", Length="2.0 s")
    assert run(job, "apply")["ok"]
    assert {k: v for k, v in item(job, "s002").items() if k != "at"} == {k: v for k, v in locked.items() if k != "at"}
    edit(job, "s002", Keep="yes", Out="6.00")
    assert run(job, "apply")["ok"] and "locked" not in item(job, "s002")


def test_a_new_draft_must_keep_locked_shots(job):
    edit(job, "s002", Keep="locked")
    run(job, "apply")
    draft = json.loads((job.directory / "draft.json").read_text())
    path = job.directory / "draft2.json"
    path.write_text(json.dumps(draft))
    with pytest.raises(RoughCutError, match="s002 is locked"):
        run(job, "build", "--from", str(path))
    draft["scenes"][0]["items"][1]["id"] = "s002"
    path.write_text(json.dumps(draft))
    assert run(job, "build", "--from", str(path))["revision"] == 3
    assert item(job, "s002")["locked"] is True


def test_rebuilding_from_a_draft_replaces_its_left_out_rows(job):
    draft = json.loads((job.directory / "draft.json").read_text())
    path = job.directory / "draft2.json"
    path.write_text(json.dumps(draft))
    run(job, "build", "--from", str(path))
    assert [e["id"] for e in timeline(job)["rejected"]] == ["r001"]
    draft["left_out"] = [
        {"media": "m004", "in": "10", "out": "13", "reason": "Camera covered"},
        {"media": "m003", "in": "0", "out": "2", "reason": "Blurry start"},
    ]
    path.write_text(json.dumps(draft))
    run(job, "build", "--from", str(path))
    rows = [(e["id"], e["media"], e["reason"]) for e in timeline(job)["rejected"]]
    assert rows == [("r001", "m004", "Camera covered"), ("r002", "m003", "Blurry start")]
    assert [e["out"] for e in timeline(job)["rejected"]][0] != "14/1"


def test_new_rows_and_a_new_scene(job):
    header = "| " + " | ".join(storyboard.COLUMNS) + " |\n|" + "---|" * len(storyboard.COLUMNS) + "\n"
    swap(job, "## Requests", "## Scene new. Food\nPlace: Jean-Talon market\n\n" + header
         + "| | yes | | | Fresh bread | b/walk.mp4 | 10 | 0:14 | dissolve 0.4 | | |\n"
         + "| new | yes | | 1.5 | Over: Steam | boat.mp4 | 5 | | | | |\n\n## Requests")
    result = run(job, "apply")
    assert result["ok"], result
    scene = timeline(job)["scenes"][2]
    assert scene["title"] == "Food" and scene["place_name"] == "Jean-Talon market"
    added = timeline(job)["tracks"][0]["items"][-1]
    assert added["scene"] == scene["id"] and added["media"] == "m003" and added["frames"] == 120
    over = item(job, "b002")
    assert over["at"] == added["at"] and over["frames"] == 45 and over["status"] == "approved"


@pytest.mark.parametrize("cells, message", [
    ({"Out": "25"}, "past the end of the file"),
    ({"In": "7.5"}, "Out must be after In"),
    ({"Length": "soon"}, "not a"),
    ({"Length": ""}, "cannot be empty"),
    ({"Transition": "wipe"}, "is not a transition"),
    ({"Keep": "maybe"}, "write yes, no or locked"),
])
def test_bad_values_stop_everything(job, cells, message):
    before = job.timeline_file.read_bytes()
    edit(job, "s002", **cells)
    edit(job, "s001", Length="2")
    result = run(job, "apply")
    assert result["ok"] is False and message in " ".join(result["problems"])
    assert job.timeline_file.read_bytes() == before


def test_ambiguous_ids_and_sources(job):
    text = job.storyboard_file.read_text()
    swap(job, row(job, "s001"), row(job, "s001") + "\n" + row(job, "s001"))
    assert "is in 2 rows" in run(job, "apply")["problems"][0]
    job.storyboard_file.write_text(text)
    swap(job, row(job, "s001"), row(job, "s001") + "\n| | yes | | | x | walk.mp4 | 1 | 2 | | | |")
    assert "matches several files" in run(job, "apply")["problems"][0]


def test_a_change_in_both_files_is_a_conflict(job):
    doc = timeline(job)
    doc["tracks"][0]["items"][0]["notes"] = "from the timeline"
    job.timeline_file.write_text(json.dumps(doc))
    edit(job, "s003", Length="2.0 s")
    text, saved = job.storyboard_file.read_text(), job.timeline_file.read_bytes()
    result = run(job, "apply")
    assert result["conflict"] and result["storyboard_edits"] == ["s003 Length: 5.0 s → 2.0 s"]
    assert result["timeline_changes"] == ["s001 Notes: empty → from the timeline"]
    assert job.timeline_file.read_bytes() == saved and job.storyboard_file.read_text() == text
    with pytest.raises(RoughCutError, match="not applied"):
        run(job, "build")
    assert run(job, "apply", "--keep", "storyboard")["ok"]
    assert item(job, "s001")["notes"] == "from the timeline" and item(job, "s003")["frames"] == 60


def test_keeping_the_timeline_backs_up_the_dropped_edits(job):
    doc = timeline(job)
    doc["tracks"][0]["items"][0]["notes"] = "from the timeline"
    job.timeline_file.write_text(json.dumps(doc))
    edit(job, "s003", Length="2.0 s")
    result = run(job, "apply", "--keep", "timeline")
    assert "2.0 s" in (job.directory / result["backup"]).read_text()
    assert item(job, "s003")["frames"] == 150 and "from the timeline" in row(job, "s001")
    assert run(job, "apply")["changes"] == ["none"]


def test_a_storyboard_from_an_old_revision_is_stopped(job):
    old = job.storyboard_file.read_text()
    edit(job, "s001", Length="2")
    run(job, "apply")
    job.storyboard_file.write_text(old)
    with pytest.raises(RoughCutError, match="from revision 1 and the timeline is at 2"):
        run(job, "apply")
    edit(job, "s003", Notes="late edit")
    assert run(job, "apply")["conflict"]
    assert run(job, "apply", "--keep", "storyboard")["revision"] == 3
    assert item(job, "s001")["frames"] == 60 and item(job, "s003")["notes"] == "late edit"


def test_requests_and_loose_text_are_never_lost(job):
    swap(job, "## Requests\n", "## Requests\n- add a food scene\n- slower ending\n")
    swap(job, row(job, "s001"), row(job, "s001") + "\n\nthis one is my favourite\n")
    result = run(job, "check")
    assert list(result["requests"].values()) == ["add a food scene", "slower ending", "(scene Morning walk) this one is my favourite"]
    edit(job, "s003", Length="2.0 s")
    run(job, "apply", "--done", "1=Added scene 3")
    doc = timeline(job)
    assert doc["requests"] == ["slower ending", "(scene Morning walk) this one is my favourite"]
    assert doc["history"] == [{"revision": 2, "request": "add a food scene", "answer": "Added scene 3"}]
    assert "- Revision 2: add a food scene → Added scene 3" in job.storyboard_file.read_text()
    assert run(job, "apply")["changes"] == ["none"]
    with pytest.raises(RoughCutError, match="N=what was done"):
        run(job, "apply", "--done", "9=x")


def test_trimming_the_start_keeps_broll_over_the_same_moment(job):
    before = item(job, "b001")["at"] - item(job, "s002")["at"]
    edit(job, "s002", In="2.50")
    run(job, "apply")
    assert item(job, "b001")["at"] - item(job, "s002")["at"] == before - 15


def test_trimming_away_the_moment_under_broll_is_reported(job):
    edit(job, "s002", In="4.00")
    result = run(job, "apply")
    assert item(job, "b001")["at"] == item(job, "s002")["at"]
    assert any(note.startswith("b001: the moment") and "0.0 s into s002" in note for note in result["notes"])


def test_music_and_camera_angles_follow_the_cut(job):
    doc = timeline(job)
    length = sum(i["frames"] for i in doc["tracks"][0]["items"])
    doc["tracks"] += [
        {"id": "V9", "kind": "video", "role": "camera", "camera": "cam-b", "enabled": False,
         "items": [{"id": "c001", "type": "clip", "media": "m004", "in": "2/1", "at": 0, "frames": length // 2}]},
        {"id": "A1", "kind": "audio", "role": "music", "enabled": True,
         "items": [{"id": "a001", "type": "clip", "media": "m006", "in": "0/1", "at": 0, "frames": length}]},
    ]
    s1, s2 = doc["tracks"][0]["items"][:2]
    job.timeline_file.write_text(json.dumps(doc))
    run(job, "build")

    def in_sync(shot):
        shot_now = item(job, shot["id"])
        angle = next(i for t in timeline(job)["tracks"] if t["role"] == "camera" for i in t["items"]
                     if i["at"] <= shot_now["at"] < i["at"] + i["frames"])
        def gap(main, other):
            return parse_fraction(other["in"]) + (main["at"] - other["at"]) / RATE - parse_fraction(main["in"])
        return abs(gap(shot_now, angle) - gap(shot, doc["tracks"][-2]["items"][0])) < 1 / RATE

    edit(job, "s001", In="3.00")
    move_row(job, "s001", after="b001")
    run(job, "apply")
    assert in_sync(s1) and in_sync(s2)
    total = max(i["at"] + i["frames"] for i in timeline(job)["tracks"][0]["items"])
    assert item(job, "a001")["frames"] == total < length


def test_a_bad_draft_lists_every_problem(job):
    path = job.directory / "bad.json"
    path.write_text(json.dumps({"scenes": [{"title": "X", "items": [
        {"media": "nope.mp4", "in": "0", "out": "1"}, {"media": "m001", "in": "0"}, {"media": "m001", "in": "19", "out": "30"},
    ]}]}))
    with pytest.raises(RoughCutError) as caught:
        run(job, "build", "--from", str(path))
    for part in ("no source called 'nope.mp4'", "give an Out or a Length", "past the end of the file"):
        assert part in str(caught.value)
    assert timeline(job)["revision"] == 1


def test_repeated_and_left_out_footage_is_pointed_out(job):
    doc = timeline(job)
    media = json.loads(job.media_file.read_text())
    doc["tracks"][0]["items"][2].update(media="m001", **{"in": "2/1"})
    doc["rejected"].append({"id": "r002", "media": "m002", "in": "3/1", "out": "4/1", "reason": "Blurred"})
    notes = " ".join(layout.footage_notes(doc, media))
    assert "s001 and s003 show the same footage" in notes and "s002 uses 3.0 to 4.0 s, left out as r002: Blurred" in notes


@pytest.mark.parametrize("text, seconds", [("0:01:05", 65), ("1:05", 65), ("1:05.5", Fraction(131, 2)), ("90", 90)])
def test_colons_mean_minutes_and_seconds(text, seconds):
    assert parse_time_value(text, RATE) == seconds


def test_check_reads_every_optional_file(job, capsys):
    from roughcut.cli import main

    def check():
        capsys.readouterr()
        main(["check", "--job", str(job.directory), "--json"])
        return json.loads(capsys.readouterr().out)

    job.sync_file.write_text('{"schema": 1, "cameras": [], "anchors": []}')
    result = check()
    assert "sync.json" in result["checked"] and not any("sync.json" in p for p in result["problems"])
    job.sync_file.write_text('{"schema": 1, "cameras": [{"id": "cam-a", "status": "probably"}]}')
    job.music_file.write_text('{"schema": 1, "track": "", "mode": "off"}')
    job.color_file.write_text('{"schema": 1, "enabled": "yes"}')
    result = check()
    assert not result["ok"]
    for name in ("sync.json", "music.json", "color.json"):
        assert any(name in p for p in result["problems"]) and name not in result["checked"]


# ── the size of the film ─────────────────────────────────────────────────────

def test_a_first_build_is_4k_and_says_what_is_enlarged(job):
    now = timeline(job)
    assert now["size"] == [3840, 2160] and (now["features"]["resolution"], now["features"]["sharpen"]) == ("4k", 0.4)
    text = job.storyboard_file.read_text()
    assert "3840 × 2160 (4K, enlarged from your 1920 × 1080 footage)" in text and "4 of 4 clips are smaller than the film" in text


def test_the_size_changes_as_a_new_revision_and_stays_when_built_again(job):
    result = run(job, "size", "source")
    assert result["revision"] == 2 and timeline(job)["size"] == [1920, 1080]
    assert "enlarged" not in result["film"] and result["film"]["size_reason"] == "the highest resolution in your footage"
    assert run(job, "build", "--from", str(job.directory / "draft.json"))["film"]["size"] == "1920 × 1080"
    revision = timeline(job)["revision"]
    assert run(job, "size", "source")["changes"] == ["none"] and timeline(job)["revision"] == revision
    result = run(job, "size", "4k", "--sharpen", "0.2")
    assert [len(ids) for ids in result["film"]["enlarged_clips"].values()] == [4] and timeline(job)["features"]["sharpen"] == 0.2
    assert timeline(job)["reasons"]["size"].startswith("4K, enlarged from your 1920 × 1080")
    run(job, "apply")
    assert timeline(job)["size"] == [3840, 2160]
    with pytest.raises(RoughCutError, match="4k or source"):
        run(job, "size")
    with pytest.raises(RoughCutError, match="between 0"):
        run(job, "size", "--sharpen", "3")


def test_an_older_timeline_keeps_its_size_until_the_user_asks(job):
    old = timeline(job)
    old["size"] = [1920, 1080]
    for key in ("resolution", "sharpen"):
        old["features"].pop(key)
    text = storyboard.render(Job(job.directory), old, json.loads(job.media_file.read_text()), json.loads(job.places_file.read_text()))
    for path in (job.timeline_file, storyboard._revision_file(job, 1, "timeline.json")):
        path.write_text(json.dumps(old))
    for path in (job.storyboard_file, storyboard._revision_file(job, 1, "storyboard.md")):
        path.write_text(text)
    run(job, "build", "--from", str(job.directory / "draft.json"))
    assert timeline(job)["size"] == [1920, 1080] and not {"resolution", "sharpen"} & set(timeline(job)["features"])
    run(job, "size", "4k")
    assert timeline(job)["size"] == [3840, 2160] and timeline(job)["features"]["sharpen"] == 0.4


def test_maps_and_photo_clips_drawn_for_another_size_are_named(job):
    media = json.loads(job.media_file.read_text())
    entries = {entry["id"]: entry for entry in media["files"]}
    entries["m001"].update(origin="map", map={"style": "dark"})
    entries["m002"].update(origin="map", map={"style": None})  # every kind of map is drawn at the size of the film
    entries["m003"].update(photo_clip={"look": "stack"})
    notes = storyboard.redraw_notes(timeline(job), media)
    assert len(notes) == 2 and notes[0].startswith("s001, s002: this map") and notes[1].startswith("s003: this photo clip")
    small = {**timeline(job), "size": [1920, 1080]}
    assert storyboard.redraw_notes(small, media) == []


@pytest.mark.parametrize("features", [{"resolution": "8k"}, {"sharpen": 2}, {"sharpen": True}, {"sharpen": "high"}])
def test_a_wrong_size_setting_is_refused(job, features):
    from roughcut.timeline import validate_timeline_doc

    doc = timeline(job)
    doc["features"].update(features)
    assert any(next(iter(features)) in error for error in validate_timeline_doc(doc))
