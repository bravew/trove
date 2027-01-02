"""Generated OpenFilm media must not become source footage on a later ingest."""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

from roughcut import ingest
from roughcut.common import read_json


def _photo(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 48), (120, 90, 60)).save(path, quality=80)


def _paths(folder: Path, job: Path) -> list[str]:
    ingest.ingest_folder(argparse.Namespace(
        folder=str(folder), job=str(job), wait=0.0, geonames=None, no_places=True,
    ))
    return [entry["path"] for entry in read_json(job / "media.json")["files"]]


def test_ingest_skips_only_marked_subtrees(tmp_path: Path) -> None:
    trip, job = tmp_path / "trip", tmp_path / "job"
    originals = ["assets/camera/photo.jpg", "maps/original.jpg"]
    for path in originals:
        _photo(trip / path)
    assert _paths(trip, job) == originals

    for folder in (trip / "assets/trove-autocut", trip / "maps/leg-1"):
        _photo(folder / "poster.jpg")
        _photo(folder / "baked/out.jpg")
        (folder / ".trove-openfilm-output").touch()
        assert ingest._media_candidates(folder, job) == []
    assert _paths(trip, job) == originals


def test_unmarked_output_names_are_not_reserved(tmp_path: Path) -> None:
    paths = ["assets/trove-autocut/picture.jpg", "maps/leg-1/poster.jpg"]
    for path in paths:
        _photo(tmp_path / path)
    assert _paths(tmp_path, tmp_path / "job") == paths
