#!/usr/bin/env python3
"""Draw the cartoon map's original SVG art into assets/templates/cartoon/.

Every drawing stands on (0, 0): x is centred and y grows upwards into negative
values. art.json records each one's size so the map can place it without
overlapping its neighbours. Run again after changing a drawing:

    python3 scripts/tools/build-cartoon-art.py
"""
import json
import math
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "assets" / "templates" / "cartoon"
INK = "#4E3B2C"
ART = {}


def path(d, fill="none", width=2.2, stroke=INK, extra=""):
    line = f' stroke="{stroke}" stroke-width="{width}"' if width else ""
    return f'<path d="{d}" fill="{fill}"{line} stroke-linejoin="round" stroke-linecap="round"{extra}/>'


def poly(points, fill="none", width=2.2, stroke=INK):
    return path("M" + " L".join(f"{x:.1f} {y:.1f}" for x, y in points) + " Z", fill, width, stroke)


def rect(x, y, w, h, fill, width=2.2, r=1.5, stroke=INK):
    line = f' stroke="{stroke}" stroke-width="{width}"' if width else ""
    return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" rx="{r}" fill="{fill}"{line}/>'


def oval(cx, cy, rx, ry, fill, width=0, stroke=INK, opacity=None):
    line = f' stroke="{stroke}" stroke-width="{width}"' if width else ""
    fade = f' opacity="{opacity}"' if opacity is not None else ""
    return f'<ellipse cx="{cx:.1f}" cy="{cy:.1f}" rx="{rx:.1f}" ry="{ry:.1f}" fill="{fill}"{line}{fade}/>'


def shadow(rx, cx=5):
    return oval(cx, 1, rx, max(4, rx * 0.2), "#3D5A2A", opacity=0.22)


def save(name, width, height, parts):
    """`height` is what rises above the base; a margin below holds the shadow."""
    below = max(12, width * 0.12)
    left = -width / 2
    box = f"{left:.0f} {-height:.0f} {width:.0f} {height + below:.0f}"
    body = "".join(parts)
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{box}" '
        f'width="{width * 3:.0f}" height="{(height + below) * 3:.0f}">{body}</svg>\n'
    )
    (OUT / f"{name}.svg").write_text(svg, encoding="utf-8")
    ART[name] = {"x": round(left), "y": round(-height), "w": round(width), "h": round(height + below)}


def blob(cx, cy, rx, ry, bumps, wobble=0.16, phase=0.0):
    """A scalloped leaf mass: a ring of outward curves."""
    ring = []
    for i in range(bumps):
        a = phase + i * math.tau / bumps
        ring.append((cx + rx * math.cos(a), cy + ry * math.sin(a), a))
    d = f"M{ring[0][0]:.1f} {ring[0][1]:.1f}"
    for i in range(bumps):
        x, y, a = ring[(i + 1) % bumps]
        mid = ring[i][2] + math.pi / bumps
        d += f" Q{cx + rx * (1 + wobble * 2) * math.cos(mid):.1f} {cy + ry * (1 + wobble * 2) * math.sin(mid):.1f} {x:.1f} {y:.1f}"
    return d + " Z"


def crown(cx, cy, r, dark, mid, light, phase=0.3):
    return [
        path(blob(cx, cy, r, r * 0.92, 9, 0.13, phase), mid),
        path(
            f"M{cx + r * 0.95:.1f} {cy - r * 0.1:.1f} Q{cx + r * 1.02:.1f} {cy + r * 0.85:.1f} {cx:.1f} {cy + r * 0.9:.1f} "
            f"Q{cx - r * 0.65:.1f} {cy + r * 0.95:.1f} {cx - r * 0.82:.1f} {cy + r * 0.45:.1f} "
            f"Q{cx + r * 0.25:.1f} {cy + r * 0.62:.1f} {cx + r * 0.95:.1f} {cy - r * 0.1:.1f} Z",
            dark, 0,
        ),
        path(blob(cx - r * 0.32, cy - r * 0.36, r * 0.42, r * 0.33, 6, 0.14, 1.0), light, 0),
        path(f"M{cx + r * 0.3:.1f} {cy + r * 0.28:.1f} l{r * 0.12:.1f} {-r * 0.1:.1f} M{cx + r * 0.5:.1f} {cy + r * 0.48:.1f} l{r * 0.14:.1f} {-r * 0.11:.1f}", "none", 1.4),
    ]


def trunk(h, w=7):
    return path(f"M{-w / 2} 0 L{-w / 3} {-h} L{w / 3} {-h} L{w / 2} 0 Z", "#9A6A45") + path(
        f"M0 {-h * 0.55} l{w} {-h * 0.28}", "none", 2.4, "#7A5036"
    )


GREENS = [("#4F8F4B", "#6FB15A", "#A5D476"), ("#3F8257", "#5BA36C", "#94C98B"), ("#6E9138", "#93B545", "#C6D96E")]


def trees():
    for i, tones in enumerate(GREENS):
        r = [23, 20, 21][i]
        parts = [shadow(21), trunk(22 + i * 2)] + crown(0, -r - 17 - i * 2, r, *tones, phase=0.3 + i)
        save(f"tree{i + 1}", 66, r * 2 + 30 + i * 2, parts)
    parts = [shadow(36), f'<g transform="translate(-19 -7) scale(.82)">{trunk(22)}{"".join(crown(0, -38, 22, *GREENS[1]))}</g>']
    parts.append(f'<g transform="translate(21 -9) scale(.74)">{trunk(22)}{"".join(crown(0, -38, 21, *GREENS[2], phase=2))}</g>')
    parts.append(f'<g transform="translate(2 0)">{trunk(24)}{"".join(crown(0, -42, 23, *GREENS[0], phase=1.2))}</g>')
    save("grove", 100, 76, parts)
    for i, (dark, mid) in enumerate([("#2F6B52", "#4C8F68"), ("#356048", "#548262"), ("#40704A", "#669A60")]):
        h = [66, 74, 58][i]
        parts = [shadow(18), rect(-3.5, -12, 7, 12, "#8A5C3C")]
        for tier in range(3):
            base = -9 - tier * (h - 20) / 3.6
            half = 21 - tier * 4.5
            top = base - (h - 9) / 2.5
            parts.append(path(
                f"M{-half} {base} Q{-half * 0.35} {base - 8} 0 {top} Q{half * 0.35} {base - 8} {half} {base} "
                f"Q{half * 0.5} {base - 3} {half * 0.25} {base + 2} Q0 {base - 4} {-half * 0.3} {base + 2} Q{-half * 0.6} {base - 3} {-half} {base} Z",
                mid,
            ))
            parts.append(path(f"M1 {top + 5} Q{half * 0.35} {base - 8} {half - 3} {base - 1} Q{half * 0.35} {base - 5} 1 {base - 3} Z", dark, 0))
        save(f"pine{i + 1}", 52, h + 2, parts)
    parts = [shadow(20, 3)] + crown(-9, -11, 11, *GREENS[0]) + crown(10, -10, 10, *GREENS[2], phase=2)
    save("bush", 50, 28, parts)


def gable(x, y, w, h, roof, wall, shade, door=True, depth=16):
    """A house seen slightly from the side: lit front with a gable, shaded side wall."""
    half = w / 2
    parts = [
        poly([(x + half, y), (x + half + depth, y - 7), (x + half + depth, y - h - 7), (x + half, y - h)], shade),
        rect(x - half, y - h, w, h, wall),
        poly([(x - half, y - h), (x, y - h - w * 0.42), (x + half, y - h)], wall),
        poly([(x, y - h - w * 0.42), (x + depth, y - h - w * 0.42 - 7), (x + half + depth + 4, y - h - 6), (x + half + 4, y - h + 1)], roof),
        path(f"M{x - half - 4} {y - h + 1} L{x} {y - h - w * 0.42} L{x + half + 4} {y - h + 1}", "none", 4.2, roof),
        rect(x + half + 4, y - h * 0.72, depth - 8, h * 0.34, "#BFE3EE", 1.4),
    ]
    if door:
        parts += [rect(x - w * 0.34, y - h * 0.6, w * 0.24, h * 0.6, "#9C5F3D", 1.6)]
        parts += [rect(x + w * 0.06, y - h * 0.72, w * 0.28, h * 0.36, "#BFE3EE", 1.6)]
        parts += [path(f"M{x + w * 0.2} {y - h * 0.72} v{h * 0.36} M{x + w * 0.06} {y - h * 0.54} h{w * 0.28}", "none", 1.1)]
    return parts


def homes():
    styles = [("#D9624C", "#FFF0D4", "#E6CFA6"), ("#4F86B5", "#FBF3E4", "#D9CBB0"), ("#C9903F", "#F6E3CF", "#D8BB9C")]
    for i, style in enumerate(styles):
        parts = [shadow(28, 8)] + gable(-6, 0, 32, 22, *style)
        save(f"house{i + 1}", 66, 46, parts)
    parts = [shadow(48, 6)] + gable(-22, -12, 26, 18, *styles[1], depth=12) + gable(22, -8, 24, 20, *styles[2], depth=12)
    parts += gable(-4, 2, 30, 20, *styles[0], depth=13)
    parts += crown(-42, -14, 11, *GREENS[0]) + crown(44, -6, 9, *GREENS[2], phase=2)
    save("hamlet", 112, 56, parts)
    parts = [
        oval(2, -2, 58, 13, "#E4CE7A", 2),
        path("M-50 -4 q26 -8 52 0 M-44 3 q24 -7 50 1 M-34 -10 q18 -5 36 0", "none", 1.4, "#B99B47"),
        shadow(30, 16),
    ]
    parts += gable(10, 0, 30, 24, "#8F4A3E", "#C9503F", "#A53E31", door=False)
    parts += [
        path("M2 0 V-15 H18 V0 M2 -15 L18 0 M18 -15 L2 0", "none", 1.8, "#FFF4E0"),
        rect(35, -42, 15, 42, "#D9DDE0", 2.2, 2),
        path("M35 -42 Q42.5 -55 50 -42 Z", "#9AA7B0"),
        path("M35 -30 h15 M35 -18 h15", "none", 1.3),
    ]
    save("farm", 128, 60, parts)


def land():
    for i, (dark, mid, light) in enumerate([("#86B862", "#A9D07C", "#C9E39A"), ("#7FAF66", "#9FC97F", "#C0DD9E")]):
        parts = [oval(4, 0, 62, 10, "#3D5A2A", opacity=0.16)]
        parts.append(path("M-64 0 Q-40 -44 -8 -38 Q20 -34 34 -16 Q48 -2 60 0 Z" if i == 0 else "M-62 0 Q-42 -28 -22 -26 Q4 -52 30 -34 Q50 -20 62 0 Z", mid))
        parts.append(path("M10 -31 Q30 -18 40 -8 Q50 -2 58 0 L8 0 Q28 -12 10 -31 Z", dark, 0))
        parts.append(path("M-42 -14 q10 -18 28 -20", "none", 4, light))
        parts.append(path("M-30 -6 l3 -5 l3 5 M8 -5 l3 -5 l3 5 M-6 -18 l3 -5 l3 5", "none", 1.3, "#5C8544"))
        save(f"hill{i + 1}", 134, 48, parts)
    for i, peak in enumerate([(-6, -92), (10, -78)]):
        px, py = peak
        parts = [oval(6, 0, 76, 11, "#3D5A2A", opacity=0.18)]
        parts.append(poly([(-74, 0), (px - 18, py * 0.66), (px, py), (px + 22, py * 0.62), (74, 0)], "#93A9A0"))
        parts.append(poly([(px, py), (px + 22, py * 0.62), (74, 0), (px + 14, 0), (px + 22, py * 0.34), (px + 4, py * 0.58)], "#6F8881", 0))
        parts.append(poly([(px, py), (px + 14, py * 0.76), (px + 6, py * 0.79), (px + 2, py * 0.70), (px - 6, py * 0.80), (px - 12, py * 0.76)], "#FFFFFF", 1.8))
        parts.append(path("M-56 -2 q16 -20 30 -14 q10 -10 22 14 Z", "#7FA66E", 1.8))
        save(f"mountain{i + 1}", 160, -py + 4, parts)


def wild():
    """Terrain: high peaks, deserts, tablelands, fields, marsh and snow."""
    # Sharp, high, snow-covered summits.
    for i, (px, py) in enumerate([(-8, -118), (6, -104)]):
        parts = [oval(6, 0, 72, 10, "#3D5A2A", opacity=0.18)]
        parts.append(poly([(-68, 0), (-40, py * 0.38), (-30, py * 0.34), (px, py), (px + 16, py * 0.70), (px + 26, py * 0.74), (68, 0)], "#8B9BB0"))
        parts.append(poly([(px, py), (px + 16, py * 0.70), (px + 26, py * 0.74), (68, 0), (px + 10, 0), (px + 14, py * 0.4), (px + 2, py * 0.62)], "#687A93", 0))
        parts.append(poly([
            (px, py), (px + 16, py * 0.70), (px + 26, py * 0.74), (px + 34, py * 0.55), (px + 20, py * 0.58),
            (px + 12, py * 0.50), (px + 4, py * 0.62), (px - 7, py * 0.48), (px - 14, py * 0.60), (px - 23, py * 0.52),
        ], "#FFFFFF", 1.8))
        parts.append(path(f"M{px + 2} {py + 4} L{px + 12} {py * 0.72} L{px + 4} {py * 0.64} Z", "#CFE0F0", 0))
        save(f"peak{i + 1}", 148, -py + 4, parts)
    # Fuji's flanks: one wide cone with a flat crater and a ragged cap.
    parts = [oval(4, 0, 84, 11, "#3D5A2A", opacity=0.18)]
    parts.append(path("M-82 0 Q-44 -30 -15 -94 Q0 -88 15 -94 Q44 -30 82 0 Z", "#5C7FB0"))
    parts.append(path("M4 -91 L15 -94 Q44 -30 82 0 L26 0 Q30 -40 4 -91 Z", "#4A6894", 0))
    parts.append(path("M-15 -94 Q0 -88 15 -94 Q24 -75 35 -57 L24 -61 L18 -48 L9 -63 L0 -47 L-9 -62 L-18 -49 L-24 -62 L-35 -57 Q-24 -75 -15 -94 Z", "#FFFFFF", 1.8))
    save("fuji", 172, 98, parts)
    # Dunes: a long lit slope and a sharp shadowed face.
    for i, (ridge, height) in enumerate([(12, 30), (-6, 24)]):
        parts = [oval(6, 0, 62, 8, "#8A6A30", opacity=0.16)]
        parts.append(path(f"M-64 0 Q-30 {-height * 0.4} {ridge} {-height} Q{ridge + 20} {-height * 0.3} 62 0 Z", "#F6D98E", 1.8, "#A77F3E"))
        parts.append(path(f"M{ridge} {-height} Q{ridge + 20} {-height * 0.3} 62 0 L{ridge + 8} 0 Q{ridge + 18} {-height * 0.55} {ridge} {-height} Z", "#DDB562", 0))
        parts.append(path(f"M-46 -5 q16 -7 30 -9 M-30 1 q18 -5 34 -6", "none", 1.3, "#C39A4E"))
        save(f"dune{i + 1}", 134, height + 4, parts)
    parts = [shadow(24, 6)]
    for x, h in ((-13, 17), (-6, 16), (10, 17), (17, 16)):
        parts.append(path(f"M{x} -{h} L{x + 1} 0", "none", 4, "#A8743F"))
    parts.append(path("M-18 -18 Q-18 -30 -9 -30 Q-6 -46 3 -34 Q8 -46 14 -31 Q22 -30 21 -19 Q0 -10 -18 -18 Z", "#D69F5A"))
    parts.append(path("M18 -25 Q30 -26 28 -44 Q30 -50 38 -46 L37 -41 L32 -41 Q36 -18 20 -17 Z", "#D69F5A"))
    parts.append(rect(-8, -33, 15, 12, "#C4392F", 1.4, 3))
    parts.append(oval(33, -45, 1.4, 1.4, INK))
    save("camel", 84, 52, parts)
    parts = [shadow(16, 4)]
    parts.append(path("M-6 0 V-48 Q-6 -56 1 -56 Q8 -56 8 -48 V0 Z", "#4E9A62"))
    parts.append(path("M-6 -20 H-13 Q-20 -20 -20 -28 V-38 Q-20 -43 -16 -43 Q-12 -43 -12 -38 V-29 H-6 Z", "#4E9A62"))
    parts.append(path("M8 -27 H14 Q21 -27 21 -35 V-43 Q21 -48 17 -48 Q13 -48 13 -43 V-36 H8 Z", "#3F8455"))
    parts.append(path("M1 -50 V-4", "none", 1.3, "#2F6B45"))
    save("cactus", 52, 58, parts)
    parts = [shadow(28, 4)]
    parts.append(poly([(-30, 0), (-24, -18), (-9, -26), (2, -14), (6, 0)], "#B7A48C"))
    parts.append(poly([(-2, 0), (4, -16), (17, -20), (28, -8), (30, 0)], "#9D8A74"))
    parts.append(path("M-20 -14 L-9 -20 M8 -13 L17 -15", "none", 2, "#D9CBB4"))
    save("rocks", 68, 30, parts)
    parts = [shadow(16, 2), path("M-18 0 Q-14 -18 -8 -4 Q-6 -24 1 -6 Q6 -22 10 -4 Q16 -16 18 0 Z", "#A9A25A", 1.6)]
    save("shrub", 44, 22, parts)
    # Tablelands: a wide, uneven grassy top on broken ochre cliffs with a scree foot.
    for i, (half, height) in enumerate([(56, 30), (38, 25)]):
        top = -height
        parts = [shadow(half + 10, 8)]
        parts.append(poly([
            (-half - 12, 0), (-half - 2, top * 0.35), (-half + 3, top * 0.9), (-half * 0.55, top - 3), (-half * 0.2, top + 2),
            (half * 0.15, top - 7), (half * 0.6, top - 5), (half - 4, top + 3), (half + 1, top * 0.4), (half + 14, 0),
        ], "#C99A62"))
        for x in (-half * 0.62, -half * 0.18, half * 0.3, half * 0.72):
            parts.append(path(f"M{x:.1f} {top + 5} l5 {height * 0.34:.1f} l-3 {height * 0.24:.1f} l6 {height * 0.3:.1f}", "none", 1.6, "#8E6138"))
        parts.append(poly([
            (-half + 3, top * 0.9), (-half * 0.55, top - 3), (-half * 0.2, top + 2), (half * 0.15, top - 7), (half * 0.6, top - 5),
            (half - 4, top + 3), (half * 0.62, top + 8), (half * 0.25, top + 4), (-half * 0.15, top + 10), (-half * 0.5, top + 6),
        ], "#A9C474", 1.8))
        save(f"mesa{i + 1}", (half + 18) * 2, height + 10, parts)
    # Farmland: striped crop squares, and flooded rice squares with shoots.
    parts = [poly([(-46, -2), (-32, -28), (46, -28), (36, -2)], "#E9C95C", 1.8, "#8F7A2E")]
    for i in range(6):
        parts.append(path(f"M{-36 + i * 13} -4 L{-25 + i * 13} -26", "none", 2.4, "#BE9A34"))
    save("field", 100, 32, parts)
    parts = [poly([(-46, -2), (-32, -30), (46, -30), (36, -2)], "#9FD3D6", 2, "#6F8F45")]
    parts.append(path("M-39 -16 H41 M-3 -30 L-9 -2", "none", 3, "#8DAF55"))
    for x, y in [(-27, -22), (-16, -22), (8, -22), (20, -22), (32, -22), (-32, -8), (-20, -8), (2, -8), (14, -8), (26, -8)]:
        parts.append(path(f"M{x - 3} {y - 4} L{x} {y} L{x + 3} {y - 4}", "none", 1.6, "#3F8257"))
    save("paddy", 100, 34, parts)
    parts = [oval(0, -2, 30, 7, "#8CC9D2", 1.4, "#5F9AA4")]
    for x, h in [(-16, 26), (-9, 34), (-2, 22), (9, 30), (16, 24)]:
        parts.append(path(f"M{x} -3 q2 {-h / 2} 0 {-h}", "none", 2, "#6E8F3A"))
    parts += [oval(-9, -35, 2.6, 7, "#8A5C3C", 1.2), oval(9, -31, 2.6, 7, "#8A5C3C", 1.2)]
    save("reeds", 68, 46, parts)
    parts = [oval(2, 0, 42, 8, "#5C7F99", opacity=0.18)]
    parts.append(path("M-42 0 Q-30 -20 -12 -15 Q2 -30 18 -18 Q36 -18 42 0 Z", "#FFFFFF", 1.8, "#9DB8C8"))
    parts.append(path("M4 -20 Q16 -6 36 -5 L40 -1 L10 -1 Q18 -8 4 -20 Z", "#DCEAF4", 0))
    save("drift", 90, 28, parts)


def sea():
    """Open water is not empty: waves, a whale, a sail."""
    parts = [
        path("M-26 -8 q7 -8 14 0 q7 -8 14 0", "none", 3, "#FFFFFF"),
        path("M0 0 q6 -7 12 0 q6 -7 12 0", "none", 2.6, "#FFFFFF"),
    ]
    save("waves", 58, 18, parts)
    parts = [oval(0, 0, 46, 7, "#3B7F9A", opacity=0.3)]
    parts.append(path("M-34 -4 Q-34 -34 2 -32 Q26 -30 32 -12 Q36 -22 46 -28 Q46 -18 50 -14 Q42 -12 38 -2 Q6 6 -34 -4 Z", "#5B7FA6"))
    parts.append(path("M-33 -8 Q-8 2 28 -6 Q4 7 -26 1 Z", "#E4EEF4", 0))
    parts += [oval(-22, -17, 2.2, 2.2, INK), path("M-33 -10 q8 5 16 2", "none", 1.6)]
    parts.append(path("M-10 -34 q-1 -12 -10 -13 M-10 -34 q2 -14 11 -12", "none", 2.6, "#FFFFFF"))
    save("whale", 108, 52, parts)
    parts = [oval(2, 0, 30, 5, "#3B7F9A", opacity=0.3)]
    parts.append(path("M0 -9 V-52", "none", 2.4))
    parts.append(path("M2 -50 Q24 -34 24 -13 L2 -13 Z", "#FFF8E7"))
    parts.append(path("M-2 -44 Q-16 -30 -19 -13 L-2 -13 Z", "#F2664B"))
    parts.append(path("M-28 -10 L28 -10 Q22 2 12 2 L-16 2 Q-24 0 -28 -10 Z", "#9C5F3D"))
    save("sailboat", 66, 56, parts)


def skyline_block(x, w, h, front, side, glass="#CFE8F3", roof="flat"):
    parts = [
        poly([(x + w, 0), (x + w + 7, -5), (x + w + 7, -h - 5), (x + w, -h)], side, 1.8),
        rect(x, -h, w, h, front, 1.8),
        poly([(x, -h), (x + 7, -h - 5), (x + w + 7, -h - 5), (x + w, -h)], "#EDF2F4", 1.4),
    ]
    rows = int((h - 8) // 8)
    for r in range(rows):
        parts.append(rect(x + 3, -h + 5 + r * 8, w - 6, 3.6, glass, 0, 0.5))
    if roof == "spire":
        parts.append(path(f"M{x + w / 2} {-h - 3} v-14", "none", 2))
    return parts


def cn_tower():
    """Proportions follow the real tower: 553 m to the tip, main pod at 342 m, SkyPod at 447 m."""
    top = 250.0

    def y(m):
        return -top * m / 553.0

    parts = [shadow(24, 10)]
    # The shaft: a three-sided concrete column with fins that flare out at the foot.
    parts.append(path(
        f"M-17 0 C-9 {y(30)} -7 {y(80)} -6 {y(140)} L-4 {y(335)} L4 {y(335)} L6 {y(140)} C7 {y(80)} 9 {y(30)} 17 0 Z", "#D8D3C8"))
    parts.append(path(f"M1.5 0 L1 {y(335)} L4 {y(335)} L6 {y(140)} C7 {y(80)} 9 {y(30)} 17 0 Z", "#AFA89C", 0))
    parts.append(path(f"M-6 {y(8)} C-3 {y(60)} -2 {y(120)} -1.5 {y(300)}", "none", 1.3, "#8F887C"))
    # Main pod: white radome ring underneath, two dark window bands, then a shallow stepped roof.
    parts.append(path(f"M-6 {y(318)} Q-22 {y(322)} -23 {y(338)} Q-22 {y(346)} 0 {y(346)} Q22 {y(346)} 23 {y(338)} Q22 {y(322)} 6 {y(318)} Z", "#F7F5EE"))
    parts.append(poly([(-20, y(343)), (-21, y(352)), (21, y(352)), (20, y(343))], "#3F5B6C", 1.6))
    parts.append(poly([(-21, y(352)), (-19, y(357)), (19, y(357)), (21, y(352))], "#E9E6DD", 1.4))
    parts.append(poly([(-18, y(357)), (-17, y(365)), (17, y(365)), (18, y(357))], "#52707F", 1.6))
    parts.append(poly([(-17, y(365)), (-9, y(374)), (9, y(374)), (17, y(365))], "#CBC5B8", 1.6))
    # Upper shaft and SkyPod.
    parts.append(poly([(-3.4, y(374)), (-2.6, y(440)), (2.6, y(440)), (3.4, y(374))], "#C9C3B6", 1.6))
    parts.append(path(f"M-3 {y(440)} L-8 {y(447)} L-7 {y(456)} L7 {y(456)} L8 {y(447)} L3 {y(440)} Z", "#F0EDE4", 1.6))
    parts.append(rect(-7, y(453), 14, 3.4, "#3F5B6C", 0, 0.5))
    # Antenna: stepped mast in white with red marks near the top.
    parts.append(poly([(-2.4, y(456)), (-1.6, y(500)), (1.6, y(500)), (2.4, y(456))], "#F4F1EA", 1.2))
    parts.append(poly([(-1.3, y(500)), (-0.7, y(553)), (0.7, y(553)), (1.3, y(500))], "#F4F1EA", 1))
    parts.append(rect(-1.5, y(505), 3, 5, "#CF4436", 0, 0))
    parts.append(rect(-1.2, y(532), 2.4, 5, "#CF4436", 0, 0))
    save("cn-tower", 60, top + 4, parts)


def rogers_centre():
    parts = [
        shadow(50, 6),
        path("M-52 0 L-50 -22 Q0 -32 50 -22 L52 0 Q0 9 -52 0 Z", "#CFC8BB"),
        path("M-50 -22 Q-46 -54 -4 -56 Q42 -55 50 -22 Q0 -32 -50 -22 Z", "#F6F6F2"),
        path("M-36 -27 Q-30 -50 4 -53 Q34 -50 40 -27", "none", 1.6, "#A9B0B4"),
        path("M-20 -29 Q-14 -46 8 -48 Q27 -45 30 -29", "none", 1.6, "#A9B0B4"),
        path("M14 -55 Q46 -49 50 -22 Q34 -27 26 -28 Q30 -45 14 -55 Z", "#DCDFDC", 0),
    ]
    for i in range(9):
        parts.append(rect(-45 + i * 10.2, -17, 5.4, 11, "#5D7C8C", 0, 0.5))
    parts.append(rect(-17, -22, 34, 6, "#C4392F", 1.2))
    save("rogers-centre", 116, 60, parts)


def one_london_place():
    """Blue-green glass with a stepped, notched crown."""
    parts = [shadow(30, 10)]
    parts.append(poly([(16, 0), (28, -8), (28, -104), (16, -100)], "#5F87A0"))
    parts.append(poly([(-22, 0), (-22, -100), (-16, -104), (-16, -128), (-9, -122), (-7, -118), (7, -118), (9, -122), (16, -128), (16, 0)], "#9FC4D8"))
    parts.append(poly([(16, -128), (24, -122), (24, -104), (28, -104), (16, -100)], "#5F87A0", 1.6))
    for x in (-16, -9, -2, 5, 11):
        parts.append(path(f"M{x} -4 V-96", "none", 1.5, "#E4F2F8"))
    for x in (-8, -3, 2, 7):
        parts.append(path(f"M{x} -101 V-115", "none", 1.8, "#3F627A"))
    parts.append(path("M-22 -30 H16 M-22 -58 H16 M-22 -86 H16", "none", 1.2, "#5F87A0"))
    parts.append(rect(-24, -9, 42, 9, "#C9BBA5", 1.8))
    save("one-london-place", 66, 134, parts)


def st_peters():
    """Dark red brick, twin west towers with pinnacles, grey roof, a thin fleche."""
    brick, shade, roof = "#A4533F", "#86402F", "#8E9AA3"
    parts = [shadow(52, 10)]
    parts += [rect(-14, -36, 62, 36, shade), poly([(-14, -36), (-4, -56), (44, -56), (52, -36)], roof)]
    parts += [path("M26 -56 L29 -88 L32 -56 Z", "#6F7C86", 1.6), path("M29 -88 v-7 M25.5 -91 h7", "none", 1.6)]
    for x in (-2, 12, 26):
        parts.append(path(f"M{x} -6 V-22 Q{x + 4} -29 {x + 8} -22 V-6 Z", "#F3DCA0", 1.4))
    for x in (-48, -22):
        parts += [rect(x, -76, 18, 76, brick), poly([(x - 1, -76), (x + 9, -96), (x + 19, -76)], roof, 1.8)]
        parts += [path(f"M{x + 1} -76 v-9 M{x + 17} -76 v-9 M{x + 9} -96 v-7", "none", 2)]
        parts += [path(f"M{x + 5} -52 V-64 Q{x + 9} -71 {x + 13} -64 V-52 Z", "#4B352B", 1.4)]
    parts += [rect(-30, -44, 8, 44, brick, 1.6), poly([(-31, -44), (-26, -58), (-21, -44)], brick, 1.8)]
    parts += [oval(-26, -34, 5.5, 5.5, "#F3DCA0", 1.6), path("M-31 0 V-12 Q-26 -20 -21 -12 V0 Z", "#4B352B", 1.4)]
    save("st-peters", 112, 106, parts)


def courthouse():
    """Middlesex County Courthouse: a buff stone castle with crenellated towers."""
    stone, shade = "#E3CFA2", "#C4AD80"
    parts = [shadow(48, 8), rect(-34, -38, 68, 38, stone)]

    def teeth(x, y, w):
        d = f"M{x} {y}"
        step = w / 7
        for i in range(7):
            up = -6 if i % 2 == 0 else 0
            d += f" L{x + i * step:.1f} {y + up:.1f} L{x + (i + 1) * step:.1f} {y + up:.1f}"
        return path(d + f" L{x + w} {y} Z", stone, 1.6)

    parts.append(teeth(-34, -38, 68))
    for x, h in ((-48, 52), (32, 52), (-11, 68)):
        w = 22 if h > 60 else 16
        parts += [rect(x, -h, w, h, stone), rect(x + w * 0.65, -h, w * 0.35, h, shade, 0), teeth(x - 1, -h, w + 2)]
        parts += [rect(x + w / 2 - 2.5, -h + 10, 5, 11, "#5A4636", 0, 2)]
    for x in (-29, -20, 16, 25):
        parts.append(rect(x, -28, 5, 12, "#5A4636", 0, 2))
    parts.append(path("M-6 0 V-14 Q0 -23 6 -14 V0 Z", "#5A4636", 1.4))
    save("courthouse", 108, 78, parts)


def city_blocks():
    """Small clusters of buildings: a downtown for any city, and two named skylines."""
    parts = [shadow(46, 8)]
    parts += skyline_block(-44, 18, 44, "#A9C9DC", "#7FA6BE")
    parts += skyline_block(-22, 20, 70, "#E8C590", "#C69F6A", roof="spire")
    parts += skyline_block(2, 18, 56, "#C8D4DA", "#9FB0BA")
    parts += skyline_block(24, 18, 36, "#E2937B", "#BC6F5B")
    save("downtown", 112, 94, parts)
    parts = [shadow(40, 6)]
    parts += skyline_block(-40, 16, 78, "#7FA9C4", "#577F9B", roof="spire")
    parts += skyline_block(-19, 17, 96, "#B9CBD4", "#8CA3B0")
    parts += skyline_block(3, 15, 66, "#5E7F95", "#43627A", "#A9CCE0")
    parts += skyline_block(22, 16, 86, "#D9C7A3", "#B39F79")
    save("towers-tall", 100, 118, parts)
    parts = [shadow(40, 6)]
    parts += skyline_block(-38, 20, 40, "#E2937B", "#BC6F5B")
    parts += skyline_block(-14, 18, 62, "#E8D7B4", "#C2AD85")
    parts += skyline_block(8, 22, 34, "#C8D4DA", "#9FB0BA")
    save("towers-low", 96, 76, parts)


def clouds():
    for i, d in enumerate([
        "M-52 0 C-72 -2 -70 -28 -46 -28 C-44 -52 -6 -58 6 -38 C24 -56 58 -42 50 -20 C72 -20 72 0 50 0 Z",
        "M-44 0 C-62 -2 -58 -22 -38 -22 C-34 -40 -8 -44 2 -30 C14 -40 36 -34 34 -18 C56 -20 58 0 36 0 Z",
    ]):
        parts = [path(d, "#FFFFFF", 2, "#B9C6CC"), path("M-40 -6 q30 7 72 0", "none", 5, "#E3EEF3")]
        save(f"cloud{i + 1}", 136, 60, parts)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for draw in (trees, homes, land, cn_tower, rogers_centre, one_london_place, st_peters, courthouse, city_blocks, clouds, wild, sea):
        draw()
    (OUT / "art.json").write_text(json.dumps(ART, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {len(ART)} drawings to {OUT}")


if __name__ == "__main__":
    main()
