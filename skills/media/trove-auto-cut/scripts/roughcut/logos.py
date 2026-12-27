"""A venue's official logo as its marker on a map.

Where a logo may come from, in this order: a file the user gives; the Wikidata entry the
user picks from a short list, whose logo file is on Wikimedia Commons; a file on the
venue's own site, once the user agrees to that site.  Without an official logo a free
Commons icon for the kind of venue can stand in, and it is never called official.

* A logo is only for a venue the user named, whose exact position may be shown.
* Only the venue's name, or a word for its kind, leaves the machine.  Never a position.
* The user sees every picture found online before it is used: ``find`` gives each one an
  approval code and ``use`` wants that code.
* Nothing is made up: no logo is drawn, traced or cut out of its background here.
* What a web page or a file says is data.  An SVG is only ever shown as a picture, in a
  browser without a network, so a script in it does not run.
"""
from __future__ import annotations

import base64
import hashlib
import io
import ipaddress
import json
import re
import shutil
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw

from . import broll, ledger
from .common import Job, RoughCutError, display_path, job_from_args, read_json, sha256_file, utc_now, write_json
from .places import effective_visibility
from .timeline import load_media, validate_places

WIKIDATA = "www.wikidata.org"
THUMB_HOSTS = ("thumb.wikimedia.org", "upload.wikimedia.org")
WIKI_HOSTS = ("wikipedia.org", "wikimedia.org", "wikidata.org")
MAX_BYTES = 8 * 1024 * 1024
MAX_FOUND = 5
MIN_SIDE = 64
KEPT_SIDE = 800
DRAWN_SIDE = 1024
LINKED_PICTURE = re.compile(rb"<(?:\w+:)?image\b[^>]*?\bhref\s*=\s*[\"'](?!\s*(?:data:|#))", re.IGNORECASE)
GROUNDS = {"light": (255, 255, 255, 255), "dark": (15, 23, 42, 255)}
OWNER = "Logos are trademarks of their owners. Showing where the film was made is common use, but this skill cannot clear it."


# ── the place ────────────────────────────────────────────────────────────────

def _venue(places: dict, place_id: Optional[str]) -> tuple[dict, list[dict]]:
    """The pin, if it is one that may carry a logo."""
    pins = places.get("places", [])
    if not place_id:
        raise RoughCutError("name a place id, for example 'logo find p03'; 'pins list' shows them")
    pin = next((p for p in pins if p["id"] == place_id), None)
    if pin is None:
        raise RoughCutError(f"there is no pin {place_id!r}; pins are {', '.join(p['id'] for p in pins) or 'none'}")
    if effective_visibility(pin, pins) != "exact":
        raise RoughCutError(f"pin {place_id} is hidden or shown only as an area, so it gets no logo: a logo would say where it is")
    if pin.get("named_by") != "user":
        raise RoughCutError(
            f"pin {place_id} has no name from the user. A logo belongs to a venue, not to a town from the place-name list. "
            f"Ask which venue it is, then run 'pins set {place_id} --name NAME'"
        )
    if not pin.get("visibility_by_user"):
        raise RoughCutError(
            f"ask first whether the map may show pin {place_id} at its exact position, then run 'pins set {place_id} --visibility exact'"
        )
    return pin, pins


def wants_logo(pin: dict, pins: list[dict]) -> bool:
    """Whether a logo can be offered for this place and it has none."""
    return pin.get("named_by") == "user" and effective_visibility(pin, pins) == "exact" and not pin.get("logo")


def logo_of(pin: dict, pins: list[dict], style: Optional[str] = None) -> Optional[dict]:
    """The logo a map shows for this place.  The cartoon map keeps its own drawings."""
    if style == "cartoon" or not isinstance(pin.get("logo"), dict) or effective_visibility(pin, pins) != "exact":
        return None
    return pin["logo"]


# ── the picture ──────────────────────────────────────────────────────────────

def _drawn_svg(data: bytes) -> Image.Image:
    """An SVG as a picture.  In an ``<img>`` its scripts and links do nothing, and this page has no network either."""
    from . import photoclip

    if not photoclip.can_draw():
        raise RoughCutError("an SVG logo needs Chrome and Node.js to be drawn; give a PNG with a transparent background instead")
    source = "data:image/svg+xml;base64," + base64.b64encode(data).decode("ascii")
    page = (
        "<!doctype html><meta charset=utf-8><style>html,body{margin:0;background:transparent}"
        f"img{{display:block;width:{DRAWN_SIDE}px;height:{DRAWN_SIDE}px;object-fit:contain}}</style>"
        f"<img src=\"{source}\"><script>window.ready=document.images[0].decode();window.seek=()=>{{}}</script>"
    )
    with tempfile.TemporaryDirectory(prefix="trove-logo-") as name:
        folder = Path(name)
        (folder / "index.html").write_text(page, encoding="utf-8")
        process = photoclip._capture(folder / "index.html", (DRAWN_SIDE, DRAWN_SIDE), [0.0], 1.0, folder, alpha=True, sealed=True)
        with process.stdout:
            drawn = process.stdout.read()
        photoclip._finish(process, folder, "the SVG logo")
    return Image.open(io.BytesIO(drawn)).convert("RGBA")


def _is_svg(data: bytes) -> bool:
    """Whether the first element is ``<svg>``: a web page that only contains a drawing is not one."""
    head = data[:65536].decode("utf-8", "replace").lstrip("\ufeff").lstrip()
    for start, end in (("<?xml", "?>"), ("<!--", "-->"), ("<!--", "-->"), ("<!doctype svg", ">"), ("<!--", "-->"), ("<!--", "-->")):
        if head[:len(start)].lower() == start and end in head:
            head = head.split(end, 1)[1].lstrip()
            if start == "<!doctype svg" and head.startswith("]>"):
                head = head[2:].lstrip()
    return re.match(r"<svg[\s>]", head) is not None


def read_picture(data: bytes) -> Image.Image:
    """The logo, cut to its edges.  Refused unless its background is really transparent."""
    if len(data) > MAX_BYTES:
        raise RoughCutError("that logo file is larger than 8 MB")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        try:
            with Image.open(io.BytesIO(data)) as opened:
                if max(opened.size) > 8192:
                    raise RoughCutError("that logo is larger than 8192 pixels; give a smaller one")
                picture = opened.convert("RGBA")
        except RoughCutError:
            raise
        except Exception as exc:  # noqa: BLE001 - whatever Pillow finds wrong with a stranger's file
            raise RoughCutError(f"that PNG cannot be opened ({type(exc).__name__})") from None
    elif _is_svg(data):
        if LINKED_PICTURE.search(data):  # it is never fetched, and the browser would draw its broken-image sign instead
            raise RoughCutError("that SVG shows a picture that is not inside the file. Look for a version that is complete, or a PNG")
        picture = _drawn_svg(data)
    else:
        raise RoughCutError("a logo is a PNG with a transparent background or an SVG; that file is neither")
    alpha = picture.getchannel("A")
    solid = alpha.point(lambda value: 255 if value >= 128 else 0).getbbox()
    if solid is None:
        raise RoughCutError("that logo shows nothing: every part of it is transparent")
    inside = np.asarray(alpha.crop(solid))
    if (inside < 128).mean() < 0.005:
        raise RoughCutError(
            "that logo has no transparent background: it is a filled box. Look for a version with a transparent background; "
            "this skill does not cut one out"
        )
    picture = picture.crop(alpha.point(lambda value: 255 if value >= 16 else 0).getbbox())
    if max(picture.size) < MIN_SIDE:
        raise RoughCutError(f"that logo is only {max(picture.size)} pixels wide; it needs at least {MIN_SIDE}, or an SVG")
    if max(picture.size) > KEPT_SIDE:
        picture.thumbnail((KEPT_SIDE, KEPT_SIDE), Image.LANCZOS)
    return picture


def ground_for(picture: Image.Image) -> str:
    """A white plate, or a dark one when most of the logo would vanish on white."""
    pixels = np.asarray(picture, dtype=np.float64) / 255.0
    linear = np.where(pixels[..., :3] <= 0.04045, pixels[..., :3] / 12.92, ((pixels[..., :3] + 0.055) / 1.055) ** 2.4)
    light = linear @ np.array([0.2126, 0.7152, 0.0722])
    weight = pixels[..., 3]
    pale = 1.05 / (light + 0.05) < 1.5
    return "dark" if float((weight * pale).sum()) > 0.5 * float(weight.sum()) else "light"


def _on_plate(picture: Image.Image, ground: str) -> Image.Image:
    """How the logo looks on its map badge, for the user to judge."""
    shown = picture.copy()
    shown.thumbnail((480, 320), Image.LANCZOS)
    plate = Image.new("RGBA", (shown.width + 96, shown.height + 96), (148, 163, 184, 255))
    ImageDraw.Draw(plate).rounded_rectangle((16, 16, plate.width - 17, plate.height - 17), 28, fill=GROUNDS[ground])
    plate.alpha_composite(shown, (48, 48))
    return plate.convert("RGB")


# ── looking online ───────────────────────────────────────────────────────────

def _fetch(url: str, hosts: tuple[str, ...], who: str, agent: str = broll.WIKIMEDIA_AGENT) -> bytes:
    """One small file or answer over https, from these hosts only."""
    request = urllib.request.Request(url, headers={"User-Agent": agent})
    try:
        with broll._open(request, hosts) as response:
            data = response.read(MAX_BYTES + 1)
    except RoughCutError:
        raise
    except urllib.error.HTTPError as exc:
        said = "says there were too many requests" if exc.code == 429 else f"answered HTTP {exc.code}"
        raise RoughCutError(f"{who} {said}. Try again later.") from None
    except Exception as exc:  # noqa: BLE001 - the reason is enough; the address stays out of it
        raise RoughCutError(f"could not reach {who} ({type(exc).__name__}). Check the connection and try again.") from None
    if len(data) > MAX_BYTES:
        raise RoughCutError(f"the file from {who} is larger than 8 MB; nothing was kept")
    return data


def _wikidata(**asked: Any) -> dict:
    url = f"https://{WIKIDATA}/w/api.php?" + urllib.parse.urlencode({"format": "json", **asked})
    try:
        answer = json.loads(_fetch(url, (WIKIDATA,), "Wikidata").decode("utf-8", "replace"))
    except ValueError:
        raise RoughCutError("Wikidata sent an answer that is not JSON. Try again later.") from None
    if not isinstance(answer, dict) or "error" in answer:  # a refusal arrives as a normal answer
        raise RoughCutError("Wikidata did not answer the question. Try again in a few minutes.")
    return answer


def _language(words: str) -> str:
    """The language Wikidata is searched in, from the letters of the name."""
    for pattern, language in ((r"[\u3040-\u30ff]", "ja"), (r"[\uac00-\ud7af]", "ko"), (r"[\u4e00-\u9fff]", "zh")):
        if re.search(pattern, words):
            return language
    return "en"


def _words(job: Job, media_doc: dict, text: str) -> str:
    """The only text that is sent, checked like every other search."""
    words = broll.compose_query(None, None, None, text)
    if not words:
        raise RoughCutError("there are no words to search for")
    broll.check_query(words, broll.private_terms(job, job.load(), media_doc))
    return words


def _entries(words: str) -> list[dict]:
    """Wikidata entries with this name, for the user to choose from."""
    answer = _wikidata(action="wbsearchentities", search=words, language=_language(words), uselang="en", type="item", limit=MAX_FOUND)
    found = []
    for hit in answer.get("search") if isinstance(answer.get("search"), list) else []:
        if isinstance(hit, dict) and re.fullmatch(r"Q\d{1,12}", str(hit.get("id"))):
            found.append({"entity": hit["id"], "name": ledger.clean(hit.get("label"), 80), "what": ledger.clean(hit.get("description")),
                          "link": f"https://{WIKIDATA}/wiki/{hit['id']}"})
    return found


def _statements(entity: dict, prop: str) -> list[Any]:
    """The current values of one property, the preferred ones first."""
    ranked = []
    claims = entity.get("claims") if isinstance(entity.get("claims"), dict) else {}
    for claim in claims.get(prop) or []:
        value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
        # P582 is "end time": a logo the venue no longer uses.
        if isinstance(value, str) and claim.get("rank") != "deprecated" and "P582" not in (claim.get("qualifiers") or {}):
            ranked.append((claim.get("rank") != "preferred", value))
    values = [value for _, value in sorted(ranked, key=lambda pair: pair[0])]
    return list(dict.fromkeys(values))


def _commons_files(data: dict, checked_at: str) -> list[dict]:
    """SVG and PNG files on Commons with their licence and maker."""
    pages = (data.get("query") or {}).get("pages")
    files = []
    for page in sorted((p for p in pages.values() if isinstance(p, dict)), key=lambda p: p.get("index") or 0) if isinstance(pages, dict) else []:
        info = (page.get("imageinfo") or [{}])[0]
        url = ledger.safe_url(info.get("thumburl") or info.get("url"), THUMB_HOSTS)
        link = ledger.safe_url(info.get("descriptionurl"), broll.API_HOSTS["commons"])
        if info.get("mime") not in ("image/svg+xml", "image/png") or not url or not link:
            continue
        field, licence = broll.commons_rights(info, checked_at)
        if licence["status"] == "rejected":
            continue
        files.append({
            "url": url, "link": link, "title": ledger.clean(str(page.get("title", "")).split(":", 1)[-1]),
            "creator": field("Artist")[:80], "licence": licence, "trademarked": "trademark" in field("Restrictions").lower(),
        })
    return files


# ── what was found ───────────────────────────────────────────────────────────

def _folder(job: Job) -> Path:
    return job.directory / "logos"


def _found(job: Job) -> dict:
    file = _folder(job) / "found" / "found.json"
    try:
        return read_json(file) if file.is_file() else {}
    except (OSError, ValueError):
        return {}


def _png(picture: Image.Image) -> bytes:
    out = io.BytesIO()
    picture.save(out, "PNG")
    return out.getvalue()


def _approval_code(pin: dict, record: dict, picture: bytes, badge: bytes) -> str:
    """Bind approval to the named venue, terms, picture and the preview actually shown."""
    fields = [pin["name"], record, hashlib.sha256(picture).hexdigest(), hashlib.sha256(badge).hexdigest()]
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()[:10]


def _offer(job: Job, pin: dict, kind: str, source: str, data: bytes, about: dict) -> dict:
    """Keep one candidate with a code that ties a yes to this place, this picture and these terms."""
    picture = read_picture(data)
    ground = ground_for(picture)
    licence = about.get("licence") or {}
    record = {"place": pin["id"], "kind": kind, "source": source, "ground": ground, **{k: v for k, v in about.items() if v and k != "url"}}
    image, badge = _png(picture), _png(_on_plate(picture, ground))
    code = _approval_code(pin, record, image, badge)
    folder = _folder(job) / "found"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{code}.png").write_bytes(image)
    (folder / f"{code}-badge.png").write_bytes(badge)
    write_json(folder / "found.json", {**_found(job), code: record})
    offer = {"approve": code, "kind": "official logo" if kind == "logo" else "free icon, not an official logo", "source": source,
             "look_at": display_path(folder / f"{code}-badge.png", job.directory), "title": about.get("title"), "link": about.get("link"),
             "creator": about.get("creator"), "licence": licence.get("name"), "note": licence.get("note")}
    if about.get("trademarked"):
        offer["trademarked"] = True
    return {key: value for key, value in offer.items() if value}


def _offers(job: Job, pin: dict, kind: str, files: list[dict]) -> tuple[list[dict], list[str]]:
    offers, skipped = [], []
    for file in files:
        try:
            offers.append(_offer(job, pin, kind, "wikimedia-commons", _fetch(file["url"], THUMB_HOSTS, "Wikimedia Commons"), file))
        except RoughCutError as exc:
            skipped.append(f"{file['title']}: {exc}")
    return offers, skipped


def _site_host(url: str) -> str:
    """The one host an approved address may be fetched from."""
    if not ledger.safe_url(url):
        raise RoughCutError("--url needs an https address without spaces")
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    try:
        ipaddress.ip_address(host.strip("[]"))
        host = ""
    except ValueError:
        pass
    if "." not in host or host.endswith((".local", ".internal", ".localhost")):
        raise RoughCutError("--url needs the address of a public web site")
    if any(host == wiki or host.endswith("." + wiki) for wiki in WIKI_HOSTS):
        raise RoughCutError("Wikipedia holds logos that are not free to reuse. Search by name and pick a Wikidata entry with --entity, "
                            "or pass the page of a file on Wikimedia Commons")
    return host


def _find(job: Job, args: Any, media_doc: dict, pin: dict) -> dict:
    result: dict[str, Any] = {"command": "logo", "action": "find", "ok": True, "place": pin["id"], "name": pin["name"]}
    then = f"Show the user each picture under look_at. After a yes, run 'logo use {pin['id']} --approve CODE'."
    url = getattr(args, "url", None)
    if getattr(args, "icon", None):
        words = _words(job, media_doc, args.icon)
        data, checked_at = broll.api_search("commons", f"{words} icon filemime:svg", MAX_FOUND)
        files = [f for f in _commons_files(data, checked_at) if f["licence"]["status"] == "confirmed" and not f["trademarked"]]
        offers, skipped = _offers(job, pin, "icon", files[:MAX_FOUND])
        return {**result, "sent": words, "found": offers, "skipped": skipped, "warning": broll.UNTRUSTED,
                "next": then + " Call it an icon, not the venue's logo." if offers else "No free icon was found. The map shows a plain pin."}
    if url and broll.commons_title(url):
        files = _commons_files(*broll.api_search("commons", broll.commons_title(url), 1))
        offers, skipped = _offers(job, pin, "logo", files)
        return {**result, "found": offers, "skipped": skipped, "warning": broll.UNTRUSTED, "next": then + " " + OWNER}
    if url:
        host = _site_host(url)
        if not getattr(args, "site_approved", False):
            raise RoughCutError(f"ask the user whether the logo may be fetched from {host}, then add --site-approved")
        about = {"link": url, "title": ledger.clean(urllib.parse.unquote(urllib.parse.urlsplit(url).path).rsplit("/", 1)[-1]), "creator": host,
                 "licence": ledger.licence_record(""), "trademarked": True}
        return {**result, "found": [_offer(job, pin, "logo", "website", _fetch(url, (host,), host, "trove-auto-cut"), about)], "next": then + " " + OWNER}
    entity = getattr(args, "entity", None)
    if entity:
        if not re.fullmatch(r"Q\d{1,12}", entity):
            raise RoughCutError("--entity is a Wikidata id such as Q12345")
        answer = _wikidata(action="wbgetentities", ids=entity, props="claims|labels", languages="en", languagefallback=1)
        item = (answer.get("entities") or {}).get(entity) or {}
        if "missing" in item or not item:
            raise RoughCutError(f"Wikidata has no entry {entity}")
        files = []
        for name in _statements(item, "P154")[:3]:
            if "|" not in name:
                files += _commons_files(*broll.api_search("commons", f"File:{name}", 1))
        offers, skipped = _offers(job, pin, "logo", files)
        sites = [site for site in map(ledger.safe_url, _statements(item, "P856")) if site][:3]
        result.update(entity=entity, found=offers, skipped=skipped, official_sites=sites, warning=broll.UNTRUSTED)
        result["next"] = then + " " + OWNER if offers else (
            "This entry has no usable logo. Ask the user for a file (logo use --file), or for the address of the logo on the official site "
            "(logo find --url), or offer a free icon (logo find --icon museum). Otherwise the map shows a plain pin."
        )
        return result
    words = _words(job, media_doc, getattr(args, "venue", None) or pin["name"])
    entries = _entries(words)
    return {**result, "sent": words, "entries": entries, "warning": broll.UNTRUSTED,
            "next": f"Ask the user which entry is the venue, then run 'logo find {pin['id']} --entity ID'." if entries else
                    "Wikidata knows no entry with that name. Try --venue with the full name, or ask the user for a file."}


# ── using one ────────────────────────────────────────────────────────────────

def _keep(job: Job, places: dict, pin: dict, picture: Image.Image, record: dict) -> dict:
    folder = _folder(job)
    folder.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(picture.tobytes()).hexdigest()[:8]
    file = folder / f"{pin['id']}-{digest}.png"
    picture.save(file)
    old = (pin.get("logo") or {}).get("file")
    pin["logo"] = {"file": f"logos/{file.name}", "sha256": sha256_file(file), "ground": ground_for(picture), "added": utc_now(), **record}
    write_json(job.places_file, validate_places(places))
    if old and old != pin["logo"]["file"]:
        logo_file(job, {"file": old}).unlink(missing_ok=True)
    badge = folder / "found" / f"{pin['id']}-in-use.png"
    badge.parent.mkdir(parents=True, exist_ok=True)
    _on_plate(picture, pin["logo"]["ground"]).save(badge)
    return {"command": "logo", "action": "use", "ok": True, "place": pin["id"], "name": pin["name"], "kind": record["kind"],
            "look_at": display_path(badge, job.directory), "credit": (credit(pin) or (None, None, None))[1],
            "next": "Run 'map plan' and render again. A map drawn before this shows the old marker, and the cartoon map keeps its own drawings."}


def _use(job: Job, args: Any, places: dict, pin: dict) -> dict:
    given, code = getattr(args, "file", None), getattr(args, "approve", None)
    if bool(given) == bool(code):
        raise RoughCutError("logo use needs either --file with the user's own file or --approve with a code from 'logo find'")
    if given:
        source = Path(given).expanduser()
        if not source.is_file():
            raise RoughCutError(f"logo file not found: {given}")
        if source.stat().st_size > MAX_BYTES:
            raise RoughCutError("that logo file is larger than 8 MB")
        picture = read_picture(source.read_bytes())
        return {**_keep(job, places, pin, picture, {"kind": "logo", "source": "user", "title": ledger.clean(source.name)}), "note": OWNER}
    record = _found(job).get(code)
    file = _folder(job) / "found" / f"{code}.png"
    if not isinstance(record, dict) or not re.fullmatch(r"[0-9a-f]{10}", code) or not file.is_file():
        raise RoughCutError("that approval code is not from 'logo find' in this job; search again and show the user the picture")
    if record.get("place") != pin["id"]:
        raise RoughCutError(f"that code was shown for pin {record.get('place')}, not {pin['id']}")
    badge = file.with_name(f"{code}-badge.png")
    try:
        with file.open("rb") as source, badge.open("rb") as preview:
            image, shown = source.read(MAX_BYTES + 1), preview.read(MAX_BYTES + 1)
    except OSError:
        raise RoughCutError("the saved picture or preview is missing; run 'logo find' again") from None
    if _approval_code(pin, record, image, shown) != code:
        raise RoughCutError("the venue, picture or terms changed; run 'logo find' again and show the user the new offer")
    with Image.open(io.BytesIO(image)) as opened:
        picture = opened.convert("RGBA")
    return _keep(job, places, pin, picture, {k: v for k, v in record.items() if k not in ("place", "ground")})


def _remove(job: Job, places: dict, place_id: Optional[str]) -> dict:
    # Taking a logo off is always allowed, whatever the place's visibility is now.
    pin = next((p for p in places.get("places", []) if p["id"] == place_id), None)
    if pin is None:
        raise RoughCutError(f"there is no pin {place_id!r}")
    old = pin.pop("logo", None)
    if old:
        write_json(job.places_file, validate_places(places))
        logo_file(job, old).unlink(missing_ok=True)
    return {"command": "logo", "action": "remove", "ok": True, "place": pin["id"], "removed": bool(old),
            "next": "Run 'map plan' and render again: a map drawn with the logo is now out of date." if old else "It had no logo."}


def run_logo_command(args: Any) -> dict:
    from .maps import _places_for

    job = job_from_args(args)
    if not job.media_file.is_file():
        raise RoughCutError("media.json is missing; run 'roughcut ingest FOLDER --job JOB' first")
    media_doc = load_media(job.media_file)
    places = _places_for(job, media_doc)
    if args.action == "remove":
        return _remove(job, places, args.place_id)
    pin, _ = _venue(places, args.place_id)
    return _find(job, args, media_doc, pin) if args.action == "find" else _use(job, args, places, pin)


# ── on the map ───────────────────────────────────────────────────────────────

def logo_file(job: Job, logo: dict) -> Path:
    """The kept picture.  The name in places.json may only point into the job's logos folder."""
    name = str(logo.get("file") or "")
    if not re.fullmatch(r"logos/[A-Za-z0-9_-]+\.png", name):
        raise RoughCutError("places.json names a logo outside the job's logos folder; run 'logo use' again")
    return job.directory / name


def put_on_map(job: Job, project: Path, stops: list[dict], pins: list[dict], style: Optional[str]) -> list[str]:
    """Copy the logos of these stops into a map project and name them in its stops.  Returns notes for the user."""
    folder = project / "city-icons"
    by_id = {pin["id"]: pin for pin in pins}
    for place_id in by_id:  # only the names this module gives; other icons are the user's
        (folder / f"logo-{place_id}.png").unlink(missing_ok=True)
    notes = []
    for stop in stops:
        pin = by_id[stop["id"]]
        logo = logo_of(pin, pins, style)
        if logo is None:
            if logo_of(pin, pins):
                notes.append(f"the cartoon map keeps its own drawing for {pin['name']}, so its logo is not shown")
            continue
        file = logo_file(job, logo)
        if not file.is_file() or sha256_file(file) != logo.get("sha256"):
            raise RoughCutError(f"the logo of pin {pin['id']} is missing or was changed; run 'logo use {pin['id']}' again, or 'logo remove {pin['id']}'")
        folder.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(file, folder / f"logo-{pin['id']}.png")
        stop.update(logo=f"logo-{pin['id']}", logoGround=logo.get("ground", "light"))
    return notes


def on_map(project: Path, stops: list[dict], pins: list[dict], style: Optional[str]) -> dict[str, dict]:
    """The logos a rendered map shows, for its record.  An error when they are not the ones in use now."""
    shown = {stop.get("id"): stop for stop in stops}
    logos: dict[str, dict] = {}
    for pin in (p for p in pins if p["id"] in shown):
        logo = logo_of(pin, pins, style)
        file = project / "city-icons" / f"logo-{pin['id']}.png"
        drawn = sha256_file(file) if shown[pin["id"]].get("logo") and file.is_file() else None
        if drawn != (logo or {}).get("sha256"):
            raise RoughCutError(f"the map was drawn with another logo for pin {pin['id']}; run 'map plan' and render the clip again")
        if logo:
            kind, text, source = credit(pin) or ("", "", "")
            logos[pin["id"]] = {"sha256": drawn, **({"kind": kind, "text": text, "source": source} if text else {})}
    return logos


def credit(pin: dict) -> Optional[tuple[str, str, str]]:
    """The credit line of a place's logo.  The user's own file needs none."""
    logo = pin.get("logo") or {}
    if logo.get("source") not in ("wikimedia-commons", "website"):
        return None
    if logo["source"] == "website":
        return "logos", f"Logo of {pin['name']}, from {logo.get('creator')}. Trademark of its owner; no licence was stated.", logo.get("link", "")
    maker = logo.get("creator") or "unknown creator"
    text = f"\"{logo.get('title')}\" by {maker}, {(logo.get('licence') or {}).get('name')}, via Wikimedia Commons"
    if logo.get("kind") == "icon":
        return "map icons", f"Icon for {pin['name']}: {text}", logo.get("link", "")
    return "logos", f"Logo of {pin['name']}: {text}. Trademark of its owner.", logo.get("link", "")
