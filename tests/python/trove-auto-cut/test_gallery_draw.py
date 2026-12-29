"""Galleries are drawn side by side, before the segments that show them."""
from __future__ import annotations

import threading
from types import SimpleNamespace

from roughcut import photoclip, picture
from roughcut.common import RoughCutError


def _canvas(**treatments: str) -> SimpleNamespace:
    return SimpleNamespace(items={i: {"id": i, "type": "photo", "treatment": t} for i, t in treatments.items()})


def _segment(name: str, a: str, b: str | None = None) -> SimpleNamespace:
    return SimpleNamespace(name=name, a=a, b=b, frames=1)


def _stub(monkeypatch, draw, *, browser: bool = True) -> list[tuple[str, str]]:
    """Replace the browser and the segment renderer; return what happened, in order."""
    events: list[tuple[str, str]] = []

    def gallery_film(canvas, item):
        draw(item["id"])
        events.append(("gallery", item["id"]))

    def render_segment(canvas, segment, folder, prefix=""):
        events.append(("segment", segment.name))
        return folder / f"{segment.name}.mp4", False

    monkeypatch.setattr(photoclip, "can_draw", lambda: browser)
    monkeypatch.setattr(photoclip, "gallery_film", gallery_film)
    monkeypatch.setattr(picture, "render_segment", render_segment)
    monkeypatch.setattr(picture, "_key", lambda canvas, segment: segment.name)
    return events


def test_galleries_are_drawn_side_by_side_before_any_segment(monkeypatch, tmp_path):
    together = threading.Barrier(2, timeout=10)  # breaks unless two are drawn at once
    monkeypatch.setattr(picture, "GALLERY_WORKERS", 2, raising=False)
    events = _stub(monkeypatch, lambda item_id: together.wait())
    canvas = _canvas(g1="gallery", g2="gallery", c1="collage")
    segments = [_segment("s1", "g1"), _segment("s2", "g1", "c1"), _segment("s3", "c1"), _segment("s4", "g2")]

    picture.render_all(canvas, segments, tmp_path)

    assert sorted(events[:2]) == [("gallery", "g1"), ("gallery", "g2")]
    assert [kind for kind, _ in events[2:]] == ["segment"] * 4


def test_a_segment_already_rendered_needs_no_gallery(monkeypatch, tmp_path):
    events = _stub(monkeypatch, lambda item_id: None)
    (tmp_path / "s1.mp4").write_bytes(b"made before")
    canvas = _canvas(g1="gallery", g2="gallery")

    picture.render_all(canvas, [_segment("s1", "g1"), _segment("s2", "g2")], tmp_path)

    assert [name for kind, name in events if kind == "gallery"] == ["g2"]


def test_a_gallery_that_fails_early_is_left_to_its_segment(monkeypatch, tmp_path):
    def fail(item_id):
        raise RoughCutError("the browser gave up")

    events = _stub(monkeypatch, fail)

    picture.render_all(_canvas(g1="gallery"), [_segment("s1", "g1")], tmp_path)

    assert events == [("segment", "s1")]


def test_without_a_browser_nothing_is_drawn_early(monkeypatch, tmp_path):
    events = _stub(monkeypatch, lambda item_id: None, browser=False)

    picture.render_all(_canvas(g1="gallery"), [_segment("s1", "g1")], tmp_path)

    assert events == [("segment", "s1")]
