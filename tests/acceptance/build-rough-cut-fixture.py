"""Build the synthetic rough-cut job and export it for a hand import check.

    uv run --frozen --project skills/media/trove-rough-cut/scripts \
      python tests/acceptance/build-rough-cut-fixture.py FOLDER

FOLDER is created if needed. The media is generated; no real footage is used.
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(REPO / "tests/python/trove-rough-cut"),
    str(REPO / "skills/media/trove-rough-cut/scripts"),
]

from fixture_builder import build_fixture  # noqa: E402
from roughcut.common import Job, write_json  # noqa: E402
from roughcut.export_otio import export_file  # noqa: E402
from roughcut.titles import bake_titles  # noqa: E402

if len(sys.argv) != 2:
    sys.exit(__doc__)
root = Path(sys.argv[1]).expanduser().resolve()
fixture = build_fixture(root)
timeline = fixture["timeline"]
timeline.pop("color_hash", None)  # this job has no colour step
job = Job(fixture["job_dir"])
write_json(job.job_file, {"schema": 1, "media_root": str(fixture["media_root"])})
# A title over the picture, next to the one that is a card of its own.
broll = next(track for track in timeline["tracks"] if track["id"] == "V2")
broll["items"].append({"id": "t002", "type": "title", "text": "Over the picture // Second line", "style": "poster",
                       "at": 990, "frames": 60})
swaps = bake_titles(job, timeline, fixture["media_doc"])
for target in ("otio", "resolve", "xml"):
    result = export_file(
        timeline, fixture["media_doc"], fixture["media_root"], root / "export" / target, target, baked=swaps
    )
    print(result["output"])
