"""Does "Vegetation loss" find what was cleared, and what does it mark where everything still grows?

    python experiments/vegetation.py fetch NAME LON LAT DAY UNTIL [--km 5] [--metres 20]

``fetch`` reads the photographs of a square as Snitch does. What it looks like in clear weather is
learned from the two years before DAY, and from more if they show too little. What cloud hides is
left out, and images that show less than 70 % are too."""
from __future__ import annotations

import argparse
import time
import warnings
from collections import deque

import numpy as np

from forest import read, square_around
from places import DATA, NOTHING, moment
from snitch import adapters, clearsky, geo, masks
from white_ground import RULES as ASKED, asked, day_of

warnings.filterwarnings("ignore")
FOLDER = DATA / "vegetation"
#: All that the photo methods use. Kept in steps of half a thousandth.
BANDS = ("B02", "B03", "B04", "B08", "B8A", "B11", "B12")
#: As in the recipe: images to learn from, and the share of the site that one has to show.
ENOUGH, SHOWN = 30, 0.7


def fetch(name: str, lon: float, lat: float, day: str, until: str, km: float, metres: int) -> None:
    began, area = time.time(), square_around(lon, lat, km)
    crs, archive, since = geo.utm_crs(area), adapters.get_adapter("earthsearch"), day_of(day)

    def images(first: float, last: float) -> list[tuple]:
        found = adapters.acquisitions(archive.search(
            area, moment(np.datetime64(int(first), "D")), moment(np.datetime64(int(last), "D")),
            collection=adapters.COLLECTIONS["S2"], limit=3000, max_cloud=100), area)
        whole = [s for s in found if geo.coverage(s.footprints, area) >= SHOWN]
        return sorted(((day_of(s.datetime), s.cloud_cover, d) for s, d in read(
            archive, whole, area, crs, [*BANDS, "SCL"], metres)), key=lambda x: x[0])

    def classified(image: dict) -> np.ndarray:
        return masks.scl_shadow(image, {}) | masks.snow(image, {})

    looks, learn = images(since - 760, day_of(until)), []
    for years in range(3):
        for at, cover, image in looks if not years else images(
                since - 760 - 365 * years, since - 760 - 365 * (years - 1)):
            if at < since and cover < 60:
                cloud, blank = classified(image), masks.nodata(image, {})
                if (~cloud & ~blank).mean() >= SHOWN:
                    learn.append((at, cover, image, cloud))
        if len(learn) >= ENOUGH:
            break
    learn.sort(key=lambda x: x[0])
    sky = clearsky.fit([(at, {**image, "hidden": cloud.astype("float32")})
                        for at, _, image, cloud in learn])
    kept, before = [], deque(maxlen=3)
    for at, cover, image, cloud in learn:
        hidden = clearsky.obscured(image, sky, at, cloud, cover, lambda: before)
        before.append(clearsky.planes(image))
        kept.append((at, True, image, hidden))
    history = [(at, float((~hidden).mean()), 0.0, clearsky.planes(image))
               for at, _, image, hidden in kept[-3:]]
    judged = 0
    for at, cover, image in looks:
        if at < since:
            continue
        judged += 1
        earlier = asked(history[::-1], *ASKED["and 3 below 40 % cloud"])
        hidden, _, share = masks.apply_chain(
            image, ["scl_shadow", "clear_sky", "snow"], {},
            lambda cloud: clearsky.obscured(image, sky, at, cloud, cover, lambda: earlier))
        history = [*history, (at, share, cover, clearsky.planes(image))][-40:]
        if share >= SHOWN:
            kept.append((at, False, image, hidden))

    def packed(a, hidden):
        a = np.where(hidden | ~np.isfinite(a), NOTHING, np.rint(np.nan_to_num(a) * 2e3))
        return a.clip(NOTHING, 4000).astype("int16")
    FOLDER.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        FOLDER / f"{name}.npz", at=[k[0] for k in kept], learned=[k[1] for k in kept],
        centre=[lon, lat], km=km, metres=metres, day=day,
        **{b: np.stack([packed(image[b], hidden) for _, _, image, hidden in kept]) for b in BANDS})
    print(f"{name}: learned from {len(learn)} photographs, {len(kept) - len(learn)} of {judged}"
          f" since then show enough, {kept[0][2]['B04'].shape} pixels, {time.time() - began:.0f} s",
          flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    some = ap.add_subparsers(dest="what", required=True)
    one = some.add_parser("fetch")
    for text in ("name", "lon", "lat", "day", "until"):
        one.add_argument(text, type=float if text in ("lon", "lat") else str)
    one.add_argument("--km", type=float, default=5.0)
    one.add_argument("--metres", type=int, default=20)
    args = vars(ap.parse_args())
    {"fetch": fetch}[args.pop("what")](**args)
