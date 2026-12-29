"""Several photos in one moving picture, for a frame much wider than they are.

``columns`` fills the frame with tall strips that slide in from above and below,
then widens them one after another.  ``cards`` drops tilted prints onto a
blurred copy of the first photo and lets them float.  ``wall`` builds two rows
of prints and then eases back.  ``strip`` lays whole photos of any shape side by
side and glides along them.  ``magazine`` puts one upright photo beside the
others.  Every photo keeps a slow move of its own, so nothing on screen stands
still.
"""
from __future__ import annotations

import math
from fractions import Fraction
from typing import Iterator

from PIL import Image, ImageDraw, ImageFilter, ImageOps

COLLAGE_RENDERER = 1  # raise it when a collage is drawn differently, so no old picture is reused
PAPER = (246, 241, 230)
_TILTS = (-4.5, 3.5, -3.0, 4.0, -2.5, 3.0)


def _clamp(value: float) -> float:
    return min(1.0, max(0.0, value))


def _smooth(value: float) -> float:
    value = _clamp(value)
    return value * value * (3 - 2 * value)


def _out(value: float) -> float:
    """Fast at first, then settling."""
    return 1 - (1 - _clamp(value)) ** 4


def _back(value: float) -> float:
    """Like ``_out`` but a little past the end and back."""
    value = _clamp(value) - 1
    return 1 + 2.2 * value ** 3 + 1.2 * value ** 2


def _backdrop(photo: Image.Image, size: tuple[int, int]) -> Image.Image:
    small = ImageOps.fit(photo, (max(2, size[0] // 8), max(2, size[1] // 8)), Image.Resampling.BILINEAR)
    small = small.filter(ImageFilter.GaussianBlur(max(2, size[1] // 160))).point(lambda value: int(value * 0.5))
    return small.resize(size, Image.Resampling.BICUBIC)


def _drift(backdrop: Image.Image, progress: float) -> Image.Image:
    """The backdrop, slowly coming closer."""
    width, height = backdrop.size
    share = 1 / (1 + 0.1 * progress)
    left, top = width * (1 - share) / 2, height * (1 - share) / 2
    return backdrop.resize(backdrop.size, Image.Resampling.BILINEAR, box=(left, top, width - left, height - top))


def _spotlights(seconds: float, count: int, begin: float, end: float) -> list[float]:
    """How much each panel is picked out, one after another between ``begin`` and ``end``."""
    slot = (end - begin) / count
    if slot < 0.7:  # too quick to follow
        return [0.0] * count
    ramp = min(0.5, slot * 0.4)
    return [_smooth((seconds - begin - k * slot) / ramp) - _smooth((seconds - begin - (k + 1) * slot) / ramp)
            for k in range(count)]


def _columns(photos: list[Image.Image], size: tuple[int, int], length: float):
    width, height = size
    count = len(photos)
    boost = 0.6 if count > 2 else 0.3
    widest = width * (1 + boost) / (count + boost)
    works = []
    for photo in photos:
        scale = min(1.0, max(widest * 1.25 / photo.width, height * 1.25 / photo.height))
        works.append(photo if scale == 1.0 else photo.resize(
            (max(2, round(photo.width * scale)), max(2, round(photo.height * scale))), Image.Resampling.LANCZOS))
    backdrop = _backdrop(photos[0], size)
    edge = max(1, round(height * 0.004))
    stagger = min(0.4, length * 0.22 / max(1, count - 1))
    slide = 0.7
    begin = (count - 1) * stagger + slide * 0.8

    def draw(seconds: float, progress: float) -> Image.Image:
        frame = _drift(backdrop, progress)
        lights = _spotlights(seconds, count, begin, length - 0.3)
        lit = sum(lights)
        shares = [(1 + boost * light) / (count + boost * lit) for light in lights]
        edges = [round(width * sum(shares[:k])) for k in range(count)] + [width]
        for k, work in enumerate(works):
            entered = _out((seconds - 0.1 - k * stagger) / slide)
            if entered <= 0:
                continue
            wide = edges[k + 1] - edges[k]
            top = round((1 - entered) * height * (-1 if k % 2 == 0 else 1))
            zoom = (1.03 + 0.13 * progress if k % 2 == 0 else 1.16 - 0.13 * progress) + 0.07 * lights[k]
            crop_w, crop_h = work.width, work.width * height / wide
            if crop_h > work.height:
                crop_w, crop_h = work.height * wide / height, work.height
            crop_w, crop_h = crop_w / zoom, crop_h / zoom
            # Each strip also glides a little, up or down against its neighbour.
            middle = 0.5 + (0.035 if k % 2 == 0 else -0.035) * (progress - 0.5)
            left = (work.width - crop_w) / 2
            upper = min(work.height - crop_h, max(0.0, work.height * middle - crop_h / 2))
            panel = work.resize((wide, height), Image.Resampling.BICUBIC, box=(left, upper, left + crop_w, upper + crop_h))
            shade = 0.42 * _clamp(lit - lights[k])
            if shade > 0:
                panel = panel.point([round(value * (1 - shade)) for value in range(256)] * 3)
            frame.paste(panel, (edges[k], top))
            if k:
                ImageDraw.Draw(frame).rectangle((edges[k] - edge, top, edges[k] + edge - 1, top + height - 1), fill=PAPER)
        return frame

    return draw


def _card(photo: Image.Image, wide: int, tall: int, frame_height: int) -> Image.Image:
    """A print with a white border and a soft shadow."""
    border = max(2, round(frame_height * 0.013))
    paper = Image.new("RGB", (wide + 2 * border, tall + 3 * border), PAPER)
    paper.paste(ImageOps.fit(photo, (wide, tall), Image.Resampling.LANCZOS), (border, border))
    pad = border * 5
    card = Image.new("RGBA", (paper.width + 2 * pad, paper.height + 2 * pad), (0, 0, 0, 0))
    card.paste((0, 0, 0, 150), (pad, pad + border, pad + paper.width, pad + border + paper.height))
    card = card.filter(ImageFilter.GaussianBlur(border * 1.6))
    card.paste(paper, (pad, pad))
    return card


def _place(frame: Image.Image, card: Image.Image, centre: tuple[float, float], degrees: float, scale: float, opacity: float) -> None:
    """Turn, size and lay a card with sub-pixel accuracy, so a slow move does not judder."""
    angle = math.radians(degrees)
    cos, sin = math.cos(angle), math.sin(angle)
    box_w = math.ceil(scale * (card.width * abs(cos) + card.height * abs(sin))) + 2
    box_h = math.ceil(scale * (card.width * abs(sin) + card.height * abs(cos))) + 2
    ox, oy = math.floor(centre[0] - box_w / 2), math.floor(centre[1] - box_h / 2)
    dx, dy = ox - centre[0], oy - centre[1]
    # Pillow wants, for each pixel of the tile, the point of the card it shows.
    data = (cos / scale, sin / scale, (cos * dx + sin * dy) / scale + card.width / 2,
            -sin / scale, cos / scale, (-sin * dx + cos * dy) / scale + card.height / 2)
    tile = card.transform((box_w, box_h), Image.Transform.AFFINE, data, Image.Resampling.BICUBIC)
    if opacity < 1:
        tile.putalpha(tile.getchannel("A").point(lambda value: round(value * opacity)))
    frame.paste(tile, (ox, oy), tile)


def _prints(size, backdrop, cards, spots, stagger: float, ease_back: bool, turn: float = 1.0):
    """Cards land one after another on ``spots`` and then float.  ``turn`` scales how far they tilt."""
    width, height = size

    def draw(seconds: float, progress: float) -> Image.Image:
        frame = _drift(backdrop, progress)
        # A wall is shown closer at first and eases back; a few cards come closer.
        pull = 1.07 - 0.07 * progress if ease_back else 1.0 + 0.05 * progress
        for k, card in enumerate(cards):
            since = seconds - 0.12 - k * stagger
            if since <= 0:
                continue
            landed, settled = _back(since / 0.6), _clamp(since / 0.6)
            x, y = spots[k]
            cx = width / 2 + (x - width / 2) * pull + (1 - landed) * width * 0.05 * (-1 if k % 2 == 0 else 1)
            cy = (height / 2 + (y - height / 2) * pull - 0.3 * height * (1 - landed)
                  + 0.006 * height * settled * math.sin(1.5 * seconds + 1.9 * k))
            tilt = turn * (_TILTS[k % len(_TILTS)] * (3 - 2 * landed) + 0.9 * settled * math.sin(1.1 * seconds + k))
            _place(frame, card, (cx, cy), tilt, (1.45 - 0.45 * landed) * pull, _clamp(since / 0.25))
        return frame

    return draw


def _cards(photos: list[Image.Image], size: tuple[int, int], length: float):
    width, height = size
    count = len(photos)
    share = 0.8 if count <= 2 else 0.7 if count == 3 else 0.62
    # Prints may overlap a little, but never hide each other.
    share *= min(1.0, width * 1.05 / sum(share * height * photo.width / photo.height for photo in photos))
    cards = [_card(photo, round(share * height * photo.width / photo.height), round(share * height), height) for photo in photos]
    spots = [(width * (k + 1) / (count + 1), height * (0.49 + 0.03 * (k % 2))) for k in range(count)]
    if count > 3:
        spots = [(width * (k + 0.5) / count, y) for k, (_, y) in enumerate(spots)]
    stagger = min(0.6, length * 0.3 / max(1, count - 1))
    return _prints(size, _backdrop(photos[0], size), cards, spots, stagger, ease_back=False)


def _wall(photos: list[Image.Image], size: tuple[int, int], length: float):
    width, height = size
    count = len(photos)
    above = (count + 1) // 2
    wide = round(width * min(0.285, 0.86 / above))
    cards = [_card(photo, wide, round(wide * 9 / 16), height) for photo in photos]
    spots = []
    for k in range(count):
        row, in_row = (0, above) if k < above else (1, count - above)
        column = k if k < above else k - above
        spots.append((width * (0.5 + 0.31 * (column - (in_row - 1) / 2) * 3 / max(3, above)),
                      height * (0.29 + 0.43 * row if count > 1 else 0.5)))
    stagger = min(0.55, length * 0.45 / max(1, count - 1))
    return _prints(size, _backdrop(photos[0], size), cards, spots, stagger, ease_back=True)


def _whole_card(photo: Image.Image, box: tuple[float, float], frame_height: int) -> tuple[Image.Image, int, int]:
    """A print of the whole photo, as large as ``box`` allows, and the photo's size on it."""
    scale = min(box[0] / photo.width, box[1] / photo.height)
    wide, tall = max(2, round(photo.width * scale)), max(2, round(photo.height * scale))
    return _card(photo, wide, tall, frame_height), wide, tall


def _strip(photos: list[Image.Image], size: tuple[int, int], length: float):
    width, height = size
    count = len(photos)
    made = [_whole_card(photo, (width * 0.88, height * 0.84), height) for photo in photos]
    gap = height * 0.07
    centres, edge = [], 0.0
    for _, wide, _ in made:
        centres.append(edge + wide / 2)
        edge += wide + gap
    total = edge - gap
    # The glide starts and ends on a full frame when the row is long enough for one.
    margin = width * 0.05
    if total + 2 * margin > width:
        low, high = width / 2 - margin, total + margin - width / 2
        stops = [low]
        # Photos that already fit in the view beside a neighbour need no stop of their own.
        for centre in centres:
            stop = min(high, max(low, centre))
            if stop - stops[-1] > width * 0.05:
                stops.append(stop)
        stops[-1] = high
    else:
        stops = [total / 2]
    backdrops = [_backdrop(photo, size) for photo in photos]

    def view(progress: float) -> float:
        """Rests on the first and last photo, slows at the others, and never quite stands still."""
        drift = width * 0.03 * (progress - 0.5)
        if len(stops) == 1:
            return stops[0] + drift
        place = _smooth((progress - 0.18) / 0.7) * (len(stops) - 1)
        k = min(len(stops) - 2, int(place))
        share = place - k
        share = 0.3 * share + 0.7 * _smooth(share)
        return stops[k] + (stops[k + 1] - stops[k]) * share + drift

    def nearest(camera: float) -> tuple[int, float]:
        """The photo at or left of the view's middle, and how far the view is on the way to the next."""
        k = max([n for n in range(count - 1) if centres[n] <= camera], default=0)
        return k, _clamp((camera - centres[k]) / (centres[k + 1] - centres[k]))

    def draw(seconds: float, progress: float) -> Image.Image:
        camera = view(progress)
        k, share = nearest(camera)
        frame = _drift(Image.blend(backdrops[k], backdrops[k + 1], _smooth(share)), progress)
        for n, (card, wide, _) in enumerate(made):
            entered = _out((seconds - 0.08 * n) / 0.9)
            if entered <= 0:
                continue
            x = width / 2 + centres[n] - camera + (1 - entered) * width * 0.35
            if x + wide < 0 or x - wide > width:
                continue
            # The photo nearest the middle stands a little closer than its neighbours.
            near = 1 - _clamp(abs(x - width / 2) / (width * 0.6))
            y = height * 0.5 + 0.006 * height * math.sin(1.3 * seconds + 1.7 * n)
            _place(frame, card, (x, y), 0.0, 0.95 + 0.05 * _smooth(near), _clamp((seconds - 0.08 * n) / 0.35))
        return frame

    return draw


def _magazine(photos: list[Image.Image], size: tuple[int, int], length: float):
    width, height = size
    # The tallest photo leads; the others keep their order beside it.
    lead = min(range(len(photos)), key=lambda k: photos[k].width / photos[k].height)
    others = [photo for k, photo in enumerate(photos) if k != lead]
    margin, gap = height * 0.07, height * 0.06
    first, wide, _ = _whole_card(photos[lead], (width * 0.42, height * 0.86), height)
    left = margin + wide + gap
    room_w, room_h = width - left - margin, height - 2 * margin
    # The grid that shows the smallest photo largest.
    best = (0.0, 1, len(others))
    for columns in range(1, len(others) + 1):
        rows = math.ceil(len(others) / columns)
        cell = ((room_w - gap * (columns - 1)) / columns, (room_h - gap * (rows - 1)) / rows)
        if min(cell) > 0:
            smallest = min(photo.width * photo.height * min(cell[0] / photo.width, cell[1] / photo.height) ** 2 for photo in others)
            best = max(best, (smallest, columns, rows))
    _, columns, rows = best
    cell_w, cell_h = (room_w - gap * (columns - 1)) / columns, (room_h - gap * (rows - 1)) / rows
    prints = [_whole_card(photo, (cell_w, cell_h), height) for photo in others]
    # Pull the prints together and centre the whole group in the frame.
    step_x, step_y = max(p[1] for p in prints) + gap, max(p[2] for p in prints) + gap
    grid = columns * step_x - gap
    left = (width - wide - gap - grid) / 2
    cards, spots = [first], [(left + wide / 2, height / 2)]
    for k, (card, _, _) in enumerate(prints):
        row, column = divmod(k, columns)
        in_row = min(columns, len(others) - row * columns)
        cards.append(card)
        spots.append((left + wide + gap + grid / 2 + (column - (in_row - 1) / 2) * step_x,
                      height / 2 + (row - (rows - 1) / 2) * step_y))
    stagger = min(0.6, length * 0.35 / max(1, len(cards) - 1))
    return _prints(size, _backdrop(photos[lead], size), cards, spots, stagger, ease_back=True, turn=0.3)


def layout_for(shapes: list[tuple[int, int]]) -> str:
    """The layout that suits photos of these upright sizes, when none is named."""
    wide = sum(width > height for width, height in shapes)
    if len(shapes) == 2:
        return "cards"
    if wide == len(shapes):
        return "wall"
    if wide:  # mixed shapes: show each one whole
        return "magazine" if len(shapes) - wide == 1 else "strip"
    return "columns" if len(shapes) <= 4 else "strip"


LAYOUTS = {"columns": _columns, "cards": _cards, "wall": _wall, "strip": _strip, "magazine": _magazine}


def collage_frames(photos: list[Image.Image], size: tuple[int, int], item: dict, first: int, count: int,
                   rate: Fraction, seen: tuple[int, int] = (0, 0)) -> Iterator[Image.Image]:
    """RGB frames ``first`` to ``first + count`` of a collage item.

    ``seen`` is how long a transition shows the item before and after its own
    range; the slow moves cover that too.
    """
    length = float(Fraction(item["frames"]) / rate)
    draw = LAYOUTS[item.get("layout") or "columns"](photos, size, length)
    head, tail = seen
    last = max(1, item["frames"] + head + tail - 1)
    for index in range(first, first + count):
        yield draw(float(Fraction(index) / rate), _clamp((index + head) / last))


MOST = 6  # photos one collage can hold
_CHANGE_S = 0.4  # one collage dissolves into the next


def in_turn(count: int) -> list[int]:
    """How many photos each of several collages shows: as few collages as possible, evenly filled."""
    parts = max(1, math.ceil(count / MOST))
    return [count // parts + (index < count % parts) for index in range(parts)]


def gallery_frames(photos: list[Image.Image], size: tuple[int, int], item: dict, first: int, count: int,
                   rate: Fraction, seen: tuple[int, int] = (0, 0)) -> Iterator[Image.Image]:
    """A gallery without a browser: its photos as animated collages of up to six, one after another."""
    shares = in_turn(len(photos))
    edges = [round(item["frames"] * sum(shares[:index]) / len(photos)) for index in range(len(shares) + 1)]
    shortest = min(b - a for a, b in zip(edges, edges[1:]))
    half = min(round(Fraction(str(_CHANGE_S)) * rate / 2), shortest // 2)
    end = first + count
    runs = []
    for index, (start, stop) in enumerate(zip(edges, edges[1:])):
        group = photos[sum(shares[:index]):sum(shares[:index + 1])]
        head, tail = half if index else seen[0], half if index + 1 < len(shares) else seen[1]
        low = max(first, start - half) if index else first
        high = min(end, stop + half) if index + 1 < len(shares) else end
        if low < high:
            part = {"frames": stop - start, "layout": layout_for([photo.size for photo in group])}
            runs.append((low, high, collage_frames(group, size, part, low - start, high - low, rate, (head, tail))))
    for frame in range(first, end):
        shown = [(low, next(pictures)) for low, high, pictures in runs if low <= frame < high]
        # Two collages at once: the later one comes in over the earlier one.
        picture = shown[0][1]
        for _, later in shown[1:]:
            into = next(edge for edge in edges[1:-1] if edge - half <= frame < edge + half)
            picture = Image.blend(picture, later, (frame - into + half + 0.5) / (2 * half))
        yield picture
