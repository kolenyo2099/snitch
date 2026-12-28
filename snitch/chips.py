"""Before/after/overlay chips: a close-up of the change, so that a person can judge it in a
second. Both frames use identical stretch parameters, computed once, and the values are
printed under the image (spec §13.3)."""
from __future__ import annotations
import io

import numpy as np
from PIL import Image, ImageDraw, ImageFont

RGB = ("B04", "B03", "B02")
#: Radar return spans several orders of magnitude; it is only legible in decibels.
RADAR = ("VV", "VH")
MIN_PX, MAX_PX = 512, 1024
#: A change is shown with its surroundings, never less than about a kilometre across at
#: 10 m: without a road or a field edge nearby nobody can tell what they are looking at.
CONTEXT_PX = 96
OUTLINE = (255, 64, 64)


def display_bands(recipe: dict) -> tuple:
    """Three bands to draw. Optical recipes get true colour when B04/B03/B02 are
    all in the recipe; otherwise the loaded bands stand in, in recipe order — radar
    recipes therefore get VV/VH/VV as a false-colour composite. Legible either way,
    and labelled on the chip so nobody mistakes it for a photograph. The result is
    always exactly three bands: a one- or two-band frame cannot be rendered as a PNG."""
    bands = [x for x in recipe["bands"] if x != "SCL"]
    chosen = [x for x in RGB if x in bands]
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


def stretch_from(data: dict, bands=RGB, lo_pct=2.0, hi_pct=98.0) -> dict:
    out = {}
    for b in bands:
        a = _plane(data, b)
        if a is None:
            continue
        f = a[np.isfinite(a)]
        out[b] = ((float(np.percentile(f, lo_pct)), float(np.percentile(f, hi_pct)))
                  if f.size else (0.0, 1.0))
    return out


def usable_stretch(stretch: dict | None, bands) -> bool:
    """Whether a stored stretch fits the way these bands are drawn now. Projects from
    before radar was drawn in decibels hold linear limits, which are never negative."""
    return bool(stretch) and all(b in stretch for b in bands) and \
        all(stretch[b][0] < 0 for b in bands if b in RADAR)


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
        planes.append(np.clip((np.where(gap, lo, a) - lo) / max(hi - lo, 1e-6), 0, 1))
    out = (np.stack(planes, -1) * 255).astype("uint8")
    out[missing] = (58, 58, 62)             # masked: visibly "no data", not black ground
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
    """Draw round the change, not over it: what matters is what is inside the line."""
    from scipy.ndimage import binary_dilation
    m = np.array(_fit(Image.fromarray((mask * 255).astype("uint8")))) > 127
    a = np.array(img)
    line = max(2, img.width // 256)
    edge = binary_dilation(m, iterations=line) & ~m
    a[binary_dilation(edge, iterations=1) & ~m] = (20, 20, 20)
    a[edge] = OUTLINE
    return Image.fromarray(a)


def _captioned(img: Image.Image, title: str, detail: str) -> bytes:
    """The label sits below the picture; on a small chip it used to cover a fifth of it."""
    font, small = ImageFont.load_default(size=16), ImageFont.load_default(size=11)
    out = Image.new("RGB", (img.width, img.height + 42), (16, 18, 22))
    out.paste(img, (0, 0))
    d = ImageDraw.Draw(out)
    d.text((8, img.height + 4), title, fill=(255, 255, 255), font=font)
    d.text((8, img.height + 25), detail, fill=(176, 182, 192), font=small)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _describe(bands) -> str:
    if tuple(bands) == RGB:
        return "true colour"
    return ("radar, not a photograph" if bands[0] in RADAR else "false colour")


def render(before: dict | None, after: dict, change_mask: np.ndarray, stretch: dict,
           before_date: str | None, after_date: str, bands=RGB,
           resolution_m: float = 10.0) -> dict[str, bytes]:
    """Returns {'before':png, 'after':png, 'overlay':png}. One stretch, both frames, one
    window. Without a before frame there is no 'before' key: a copy of the after frame
    under an earlier date would be a false statement about the ground."""
    window = focus(change_mask)

    def picture(data):
        cut = {k: v[window] for k, v in data.items() if not k.startswith("_")}
        return _fit(Image.fromarray(_rgb(cut, stretch, bands)))

    mask = change_mask[window]
    km = mask.shape[1] * resolution_m / 1000
    limits = "  ".join(f"{b} {lo:.3g} to {hi:.3g}" for b, (lo, hi) in sorted(stretch.items()))
    detail = f"{km:.1f} km across · {_describe(bands)}, {limits}"
    now = picture(after)
    out = {"after": _captioned(now, f"After · {after_date}", detail),
           "overlay": _captioned(_outline(now, mask), f"Change outlined · {after_date}",
                                 detail)}
    if before is not None:
        out["before"] = _captioned(picture(before), f"Before · {before_date}", detail)
    return out
