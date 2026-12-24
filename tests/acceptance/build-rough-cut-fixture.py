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
from roughcut.export_otio import export_file  # noqa: E402

if len(sys.argv) != 2:
    sys.exit(__doc__)
root = Path(sys.argv[1]).expanduser().resolve()
fixture = build_fixture(root)
for target in ("otio", "xml"):
    result = export_file(
        fixture["timeline"], fixture["media_doc"], fixture["media_root"], root / "export" / target, target
    )
    print(result["output"])
