"""Before/after/overlay chips: a close-up of the change, so that a person can judge it in a
second. Both frames use identical stretch parameters, computed once, and the values are
printed under the image (spec §13.3)."""
from __future__ import annotations
import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont

RGB = ("B04", "B03", "B02")
#: Shortwave infrared, near infrared, red: burnt ground turns red, living plants green.
BURN = ("B12", "B8A", "B04")
#: Radar return spans several orders of magnitude; it is only legible in decibels.
RADAR = ("VV", "VH")
#: Lifts the shadows. Rainforest reflects a thirtieth of the light, bare soil a fifth, and
#: both have to be recognisable in one picture.
GAMMA = 1.5
MIN_PX, MAX_PX = 512, 1024
#: Longest side of a picture of the whole site: 16 km at 10 m without leaving anything out.
SITE_PX = 1600
#: Widest sheet of pictures next to each other.
SHEET_PX = 1600
#: A change is shown with its surroundings, never less than about a kilometre across at
#: 10 m: without a road or a field edge nearby nobody can tell what they are looking at.
CONTEXT_PX = 96
OUTLINE = (255, 64, 64)
#: Behind the words under a picture.
CAPTION = (16, 18, 22)


def display_bands(recipe: dict) -> tuple:
    """Three bands to draw: what the recipe asks for, else true colour if it loads the
    bands for it, else the bands it does load. Always exactly three, because a one- or
    two-band frame cannot be written as a PNG; a radar recipe gets VV/VH/VV."""
    bands = [x for x in recipe["bands"] if x != "SCL"]
    chosen = list(recipe.get("display_bands") or [x for x in RGB if x in bands])
    chosen += [x for x in bands if x not in chosen]
    chosen = chosen[:3]
    while chosen and len(chosen) < 3:
        chosen.append(chosen[0])
    return tuple(chosen) or RGB


def _plane(data: dict, band: str) -> np.ndarray | None:
    a = data.get(band)
    if a is None or band not in RADAR:
        return a
    with np.errstate(invalid="ignore", divide="ignore"):
        return 10.0 * np.log10(np.where(np.asarray(a) > 0, a, np.nan))


def stretch_from(data: dict, bands=RGB) -> dict:
    """The range of values to draw, for every picture of this site. Reflectance starts at
    zero and ends a little above the brightest ground, so that ground which gets cleared
    or built on still fits. True colour takes one range for all three bands: with a range
    each, forest comes out blue."""
    out = {}
    for b in bands:
        a = _plane(data, b)
        f = a[np.isfinite(a)] if a is not None else np.empty(0)
        if b in RADAR:
            out[b] = ((float(np.percentile(f, 2)), float(np.percentile(f, 98)))
                      if f.size else (-25.0, 0.0))
        else:
            top = 1.25 * float(np.percentile(f, 99)) if f.size else 0.0
            out[b] = (0.0, round(min(max(top, 0.2), 0.6), 2))
    if tuple(bands) == RGB:
        out = dict.fromkeys(bands, max(out.values()))
    return out


def usable_stretch(stretch: dict | None, bands) -> bool:
    """Whether a stored stretch fits the way these bands are drawn now. Older projects hold
    a range per band, and for radar one that is not in decibels."""
    return bool(stretch) and all(b in stretch for b in bands) and all(
        stretch[b][0] < 0 if b in RADAR else stretch[b][0] == 0 for b in bands)


def focus(mask: np.ndarray) -> tuple[slice, slice]:
    """The part of the grid worth showing: the change and what surrounds it."""
    out = []
    side = 0
    for axis in (1, 0):
        hit = np.flatnonzero(mask.any(axis))
        if hit.size:
            side = max(side, 2 * int(hit[-1] - hit[0] + 1))
    side = max(side, CONTEXT_PX)
    for axis, size in ((1, mask.shape[0]), (0, mask.shape[1])):
        hit = np.flatnonzero(mask.any(axis))
        if not hit.size or side >= size:
            out.append(slice(0, size))
            continue
        middle = int(hit[0] + hit[-1] + 1) // 2
        start = min(max(middle - side // 2, 0), size - side)
        out.append(slice(start, start + side))
    return out[0], out[1]


def _rgb(data: dict, stretch: dict, bands=RGB) -> np.ndarray:
    planes, missing = [], None
    for b in bands:
        a = _plane(data, b)
        if a is None:                       # fall back to a grey composite
            a = next(v for k, v in data.items() if not k.startswith("_"))
        lo, hi = stretch.get(b, (0.0, 0.3))
        gap = ~np.isfinite(a)
        missing = gap if missing is None else missing & gap
        shade = np.clip((np.where(gap, lo, a) - lo) / max(hi - lo, 1e-6), 0, 1)
        planes.append(shade if b in RADAR else shade ** (1 / GAMMA))
    out = (np.stack(planes, -1) * 255).astype("uint8")
    out[missing] = (58, 58, 62)             # never recorded: "no data", not black ground
    return out


def _scale(shape: tuple) -> float:
    longest = max(shape)
    if longest > MAX_PX:
        return MAX_PX / longest
    return max(1, int(np.ceil(MIN_PX / longest)))


def _fit(img: Image.Image) -> Image.Image:
    """Whole-number enlargement with hard pixel edges. Smoothing would invent detail the
    satellite never recorded."""
    s = _scale((img.height, img.width))
    if s == 1:
        return img
    return img.resize((max(1, round(img.width * s)), max(1, round(img.height * s))),
                      Image.NEAREST)


def _outline(img: Image.Image, mask: np.ndarray) -> Image.Image:
    """Draw round the change, not over it: what matters is what is inside the line. A gap that
    the line would fill is left out, or hundreds of red specks hide what they stand on."""
    from scipy.ndimage import binary_dilation, label
    m = np.array(_fit(Image.fromarray((mask * 255).astype("uint8")))) > 127
    a = np.array(img)
    line = max(2, img.width // 256)
    gaps = label(~m)[0]
    m = ~np.isin(gaps, np.unique(gaps[~binary_dilation(m, iterations=line + 1)]))
    edge = binary_dilation(m, iterations=line) & ~m
    a[binary_dilation(edge, iterations=1) & ~m] = (20, 20, 20)
    a[edge] = OUTLINE
    return Image.fromarray(a)


def _captioned(img: Image.Image, title: str, detail: str) -> bytes:
    """The label sits below the picture; on a small chip it used to cover a fifth of it."""
    font, small = ImageFont.load_default(size=16), ImageFont.load_default(size=11)
    out = Image.new("RGB", (img.width, img.height + 42), CAPTION)
    out.paste(img, (0, 0))
    d = ImageDraw.Draw(out)
    d.text((8, img.height + 4), title, fill=(255, 255, 255), font=font)
    d.text((8, img.height + 25), detail, fill=(176, 182, 192), font=small)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def describe(bands, stretch: dict) -> str:
    """What the colours are, and the range drawn, for the line under the picture."""
    used = list(dict.fromkeys(bands))
    limits = {b: stretch[b] for b in used if b in stretch}
    if used and used[0] in RADAR:
        return "radar, not a photograph, " + "  ".join(
            f"{b} {lo:.0f} to {hi:.0f} dB" for b, (lo, hi) in limits.items())
    name = {RGB: "true colour", BURN: "infrared: burnt ground is red, plants are green"}.get(
        tuple(bands), "false colour")
    ranges = {f"{lo:g} to {hi:g}" for lo, hi in limits.values()}
    shown = ranges.pop() if len(ranges) == 1 else "  ".join(
        f"{b} {lo:g} to {hi:g}" for b, (lo, hi) in limits.items())
    return f"{name}, reflectance {shown}, gamma {GAMMA:g}"


def site_view(data: dict, stretch: dict, bands=RGB) -> bytes:
    """The whole site as one image shows it. Nothing is written on it, because it is laid on
    the map and held against other dates; its date and colours are kept beside it."""
    a = _rgb(_thinned(data), stretch, bands)
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, "WEBP", quality=88, method=4)
    return buf.getvalue()


def _thinned(data: dict) -> dict:
    """Every second pixel, or third, of a site too large to be drawn whole."""
    planes = {k: v for k, v in data.items() if not k.startswith("_")}
    step = -(-max(next(iter(planes.values())).shape) // SITE_PX)
    return {k: v[::step, ::step] for k, v in planes.items()}


def side_by_side(rows: list[list[bytes]]) -> bytes:
    """Several finished pictures as one, for channels that take a single file and phones that
    fetch it over the air."""
    pictures, gap = [[Image.open(io.BytesIO(png)) for png in row] for row in rows], 6
    width = max(sum(p.width + gap for p in row) for row in pictures) - gap
    heights = [max(p.height for p in row) + gap for row in pictures]
    sheet, y = Image.new("RGB", (width, sum(heights) - gap), CAPTION), 0
    for row, height in zip(pictures, heights):
        x = 0
        for p in row:
            sheet.paste(p, (x, y))
            x += p.width + gap
        y += height
    sheet.thumbnail((SHEET_PX, SHEET_PX * len(rows)))
    buf = io.BytesIO()
    sheet.save(buf, "JPEG", quality=80)
    return buf.getvalue()


def render(before: dict | None, after: dict | None, change_mask: np.ndarray, stretch: dict,
           before_date: str | None, after_date: str | None, bands=RGB,
           resolution_m: float = 10.0) -> dict[str, tuple[bytes, dict]]:
    """Returns {'before', 'after', 'overlay'}: a PNG each, and what is on it. One stretch,
    both frames, one window. A frame there is none of has no key: a copy of the other under
    its date would be a false statement about the ground. The outline goes on the later one."""
    window = focus(change_mask)

    def picture(data):
        cut = {k: v[window] for k, v in data.items() if not k.startswith("_")}
        return _fit(Image.fromarray(_rgb(cut, stretch, bands)))

    mask = change_mask[window]
    km = mask.shape[1] * resolution_m / 1000
    detail = f"{km:.1f} km across · {describe(bands, stretch)}"

    def chip(img, title, taken):
        # The size is that of the picture itself, without the caption below it.
        return (_captioned(img, f"{title} · {taken}", detail),
                {"taken": taken, "about": detail, "size": list(img.size)})
    out, latest = {}, None
    for name, data, taken in (("before", before, before_date), ("after", after, after_date)):
        if data is not None:
            latest = picture(data), taken
            out[name] = chip(latest[0], name.capitalize(), taken)
    out["overlay"] = chip(_outline(latest[0], mask), "Change outlined", latest[1])
    return out
