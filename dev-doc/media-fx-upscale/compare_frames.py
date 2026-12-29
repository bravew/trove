"""Where an upscaled frame differs from the original: level, colour and position.

    python3 dev-doc/media-fx-upscale/compare_frames.py --reference REF --made NAME=FILE ... --sheet OUT.png

Prints mean plane values and the sub-pixel shift that best explains each file,
and draws the same enlarged crop of every file side by side.
"""
import argparse
import subprocess
import sys

import numpy as np
from PIL import Image, ImageDraw

WIDTH, HEIGHT = 1920, 1080


def frame(path: str, second: float, pix_fmt: str) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-ss", str(second), "-i", path, "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", pix_fmt, "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, np.uint8)


def shift(made: np.ndarray, reference: np.ndarray) -> tuple[float, float]:
    """Least-squares translation of `made` against `reference`, in pixels."""
    down, across = np.gradient(reference.astype(np.float64))
    error = made.astype(np.float64) - reference
    inner = (slice(8, -8), slice(8, -8))
    system = np.stack([across[inner].ravel(), down[inner].ravel(), np.ones(error[inner].size)], axis=1)
    solved = np.linalg.lstsq(system, -error[inner].ravel(), rcond=None)[0]
    return round(float(solved[0]), 3), round(float(solved[1]), 3)


def psnr(made: np.ndarray, reference: np.ndarray) -> float:
    error = np.mean((made.astype(np.float64) - reference) ** 2)
    return round(float(10 * np.log10(255**2 / error)), 2) if error else float("inf")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--reference", required=True)
    parser.add_argument("--made", action="append", required=True, metavar="NAME=FILE")
    parser.add_argument("--sheet")
    parser.add_argument("--second", type=float, default=5.0)
    parser.add_argument("--crop", default="760,420,240,160", help="x,y,width,height")
    args = parser.parse_args()
    files = [("original", args.reference)] + [tuple(item.split("=", 1)) for item in args.made]
    x, y, wide, tall = (int(part) for part in args.crop.split(","))
    panels, truth = [], None
    for name, path in files:
        planes = frame(path, args.second, "yuv420p")
        luma = planes[: WIDTH * HEIGHT].reshape(HEIGHT, WIDTH)
        chroma = planes[WIDTH * HEIGHT :].reshape(2, HEIGHT // 2, WIDTH // 2)
        truth = luma if truth is None else truth
        print(f"{name:16} Y={luma.mean():7.2f} U={chroma[0].mean():7.2f} V={chroma[1].mean():7.2f} "
              f"Ymin={luma.min():3} Ymax={luma.max():3} shift(x,y)={shift(luma, truth)}")
        legal = np.clip(truth, 16, 235)
        outside = 100 * np.mean((truth < 16) | (truth > 235))
        print(f"{'':16} psnr_y={psnr(luma, truth)} against legal-range original={psnr(np.clip(luma, 16, 235), legal)} "
              f"(original pixels outside 16-235: {outside:.2f}%)")
        rgb = frame(path, args.second, "rgb24").reshape(HEIGHT, WIDTH, 3)
        panel = Image.fromarray(rgb[y : y + tall, x : x + wide].copy()).resize((wide * 3, tall * 3), Image.Resampling.NEAREST)
        ImageDraw.Draw(panel).text((8, 8), name, fill=(255, 255, 0))
        panels.append(panel)
    if args.sheet:
        columns = 3
        rows = (len(panels) + columns - 1) // columns
        sheet = Image.new("RGB", (columns * wide * 3, rows * tall * 3))
        for index, panel in enumerate(panels):
            sheet.paste(panel, (index % columns * wide * 3, index // columns * tall * 3))
        sheet.save(args.sheet)
    return 0


if __name__ == "__main__":
    sys.exit(main())
