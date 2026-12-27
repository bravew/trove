"""Register scene and cover options without loading the renderers."""

import argparse

STYLES = ("cinematic", "editorial", "split", "postcard", "collage", "illustrated")
ASPECTS = {"landscape": (16, 9), "portrait": (9, 16), "square": (1, 1)}


def add_cover(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--catalog",
        action="store_true",
        help="draw a sheet that compares eligible pictures and styles",
    )
    parser.add_argument(
        "--photo",
        action="append",
        default=[],
        metavar="ID",
        help="a reviewed photo or video of the cut; repeat it for a collage",
    )
    parser.add_argument(
        "--image",
        action="append",
        default=[],
        metavar="PATH",
        help="your own local picture, such as an approved design; repeat it for a collage",
    )
    parser.add_argument(
        "--at",
        type=float,
        metavar="SECONDS",
        help="the source time of the frame, when the first picture is a video",
    )
    parser.add_argument(
        "--style", choices=STYLES, help="default cinematic; a catalog shows every style"
    )
    parser.add_argument(
        "--aspect",
        choices=[*ASPECTS, "all"],
        help="default: the film's own orientation",
    )
    parser.add_argument(
        "--title", help="default: the film's title; ' // ' starts the second line"
    )
    parser.add_argument(
        "--subtitle", help="second line; nothing is made up when it is left out"
    )
    parser.add_argument(
        "--focus",
        metavar="X,Y",
        help="what stays in view, as shares of the first picture from its top left",
    )
    parser.add_argument(
        "--accent",
        metavar="#RRGGBB",
        help="default: the strongest colour of the first picture",
    )
    parser.add_argument(
        "--count",
        type=int,
        default=6,
        help="pictures compared by --catalog (1-12, default 6)",
    )
    parser.add_argument("--clean", action="store_true", help="draw no words")
    parser.add_argument(
        "--export",
        action="store_true",
        help="write the full-size cover, the clean picture and cover.json",
    )
    parser.add_argument(
        "--width",
        type=int,
        metavar="PIXELS",
        help="long side of the picture (320-7680)",
    )
    parser.add_argument(
        "--format",
        choices=["jpg", "png"],
        default="jpg",
        help="of the typeset export; clean pictures are PNG",
    )
    parser.add_argument(
        "--guides",
        action="store_true",
        help="also draw the safe area, text bounds and focus on a separate picture",
    )


THEMES = {
    "intro": "road-trip-journal passport-adventure cinematic-destination living-postcards memory-box filmstrip travel-magazine animated-atlas polaroid-table destination-letters highlights-mosaic summer-memories documentary adventure-pulse watercolour-journey hero-photograph".split(),
    "outro": "final-postcard journey-complete memory-wall closing-album last-look polaroid-farewell then-and-now trip-in-numbers rolling-memories signature-stamp cinematic-fade creator-end-screen".split(),
}


def add_scenes(p):
    p.add_argument("side", choices=["plan", *THEMES])
    action = p.add_mutually_exclusive_group()
    for name in ("catalog", "variants", "apply", "remove"):
        action.add_argument("--" + name, action="store_true")
    action.add_argument("--compare", nargs="+", metavar="THEME")
    p.add_argument(
        "--theme", help="choose a name from the intro or outro --catalog sheet"
    )
    p.add_argument("--variant", type=int, choices=(1, 2, 3), default=1)
    p.add_argument("--seconds", type=float)
    p.add_argument("--title")
    for name in ("subtitle", "stamp", "accent", "song"):
        p.add_argument("--" + name, default="")
    p.add_argument(
        "--motion", choices=["gentle", "lively", "reduced"], default="gentle"
    )
    p.add_argument(
        "--music", choices=["continuous", "dedicated", "natural"], default="continuous"
    )
    p.add_argument(
        "--sections", nargs="+", choices=["hook", "route", "prints", "title"]
    )
    p.add_argument("--pick", action="append", metavar="ID")
    p.add_argument("--caption", action="append", default=[])
    p.add_argument(
        "--stop",
        action="append",
        default=[],
        help="confirmed schematic route label, in travel order",
    )
    p.add_argument("--cover", action="store_true")
    p.add_argument(
        "--from-plan",
        action="store_true",
        help="use the saved order and captions from scene-plan.json",
    )
    p.add_argument("--cut", help="require this exact scenes plan hash")


def cmd_cover(args):
    from .covers import run_cover

    return run_cover(args)


def cmd_scenes(args):
    from .scenes import run_scenes

    return run_scenes(args)
