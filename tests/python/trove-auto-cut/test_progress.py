"""Render monitoring must stay independent of the renderer's stdout."""
import json
from types import SimpleNamespace

import pytest

from roughcut import cli, progress
from roughcut.common import RoughCutError


def test_progress_lifecycle(tmp_path, capsys):
    (tmp_path / "job.json").write_text("{}")
    args = SimpleNamespace(command="preview", job=tmp_path, scene="sc002")
    watch = ["progress", "--job", str(tmp_path)]
    assert cli.main(watch) == 1
    assert not (tmp_path / "progress").exists()
    with progress.tracking(args):
        progress.update("picture", frames_done=25, frames_total=100, segments_done=2, segments_total=3, reused=1)
        assert cli.main(watch) == 0
        assert "picture 25% · 2/3 segments · 1 cached" in capsys.readouterr().out
        with pytest.raises(RoughCutError, match="already running"):
            with progress.tracking(args):
                pass
        progress.update("joining")
    assert cli.main(watch + ["--follow", "--json"]) == 0
    first = json.loads(capsys.readouterr().out)
    assert first["state"] == "done" and first["scene"] == "sc002"
    with pytest.raises(ValueError):
        with progress.tracking(args):
            raise ValueError()
    assert cli.main(watch) == 1
    assert "failed" in capsys.readouterr().out
    assert cli.main(watch + ["--run", first["run"]]) == 0
    assert cli.main(watch + ["--run", "../job"]) == 1


def test_estimate_does_not_start_render(tmp_path):
    with progress.tracking(SimpleNamespace(command="export", to="mp4", estimate=True, job=tmp_path)):
        pass
    assert not list(tmp_path.iterdir())
