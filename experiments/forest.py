"""Does a rule find real clearings of forest, how soon, and what does it report for nothing?

    python experiments/forest.py fetch NAME LON LAT [--dry] [--km 5]
    python experiments/forest.py look NAME...
    python experiments/forest.py try NAME... --rule RULE...
    python experiments/forest.py table [--rule RULE...]
    python experiments/forest.py when [NAME...]
    python experiments/forest.py weather NAME...
    python experiments/forest.py chance NAME...

``fetch`` stores a square of 5 km: every radar image of one orbit since June 2022, moved into place
as Snitch does it, the trees on the land cover map of 2022, and when each spot stopped being forest,
as photographs (Sentinel-2) show it. ``--dry`` is for forest that loses its leaves. ``look`` draws
the clearest photograph of every half year with what was dated as cleared by then. ``try`` learns
from the images until April 2023 and follows a rule through those since June. ``table`` adds up what
is in results/forest.json. ``when`` holds the date that Snitch gives for every clearing it finds
against the photographs, and without a name adds up what is in results/forest-dates.json.
``weather`` counts the images on which the forest that still stands returned far less than usual.
``chance`` says how often a place put down at random would pass for one that changed after all.

RULE is ``snitch``, or ``paper`` for the method as published, or one of them with steps replaced,
such as ``snitch,polar=max`` or ``paper,radius=7``. The steps are listed at SNITCH and PAPER below.
``code`` asks Snitch's detector itself, to see that ``snitch`` stands for it. With ``site=100`` the
square is cut into sites of 1 km2, each of which sees no more than the two kilometres around it.
NAME can also be several squares on the same radar images, such as V0+V1+V2, which are then taken as
one large site."""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

from places import DATA, NOTHING, RESULTS, fault, moment, write_result
from snitch import (adapters, baseline, chips, dating, detectors, geo, landcover, photographs,
                    registration)

warnings.filterwarnings("ignore")
FOLDER = DATA / "forest"
POLS = ("VV", "VH")
#: Days are counted from here. Rules are followed from June 2023, and learn until 30 days before.
DAY0, START = moment("2022-01-01"), 516
#: Snitch's rule was chosen on the first squares. What it is worth shows on the others.
APART = "All of these that had no part in choosing the rule"
GROUPS = {
    "Felled, where the rule was chosen: Para in Brazil": ("P1", "P2", "P3", "P4", "P5", "P6"),
    "Felled elsewhere: Amazonas and Mato Grosso, Congo, Cambodia": ("L1", "M1", "C1", "K1"),
    "Burnt floodplain forest: Peru": ("U1", "U2"),
    "Dry forest: Bolivia": ("V0", "V1", "V2", "G1", "D2"),
    APART: ("L1", "M1", "C1", "K1", "U1", "U2", "G1", "D2"),
    "Rubber plantation: Cambodia": ("K2",),
    # The land cover map takes most of it for fields, so Snitch watches little of it.
    "Plantation of short rotation: Sumatra": ("R1",)}
UNSEEN = -128
#: Clearings by size in hectares, and how many images may pass until one is reported.
SIZES = {"small": (0.5, 2), "medium": (2, 10), "large": (10, np.inf)}
SOON = (1, 3, np.inf)
#: The published method, and the same with two of Snitch's steps (see PAPER below).
COMPARED = ("paper", "paper,radius=7,smallest=50,corners=0")
#: What a place in standing forest is held against, to see whether it changed after all. A blind
#: look at photographs (standing.py) spoke for neither everywhere, so both numbers are kept.
LEVELS = ("middle", "greenest")

#: Snitch's own rule (RaddProbabilistic). An echo is averaged over a disc of ``radius`` pixels, and
#: what the forest that is ``left`` did that day is taken out as the weather. What lies ``again``
#: decibels below the rest does not count for that (see weather_of). On more than 5 km the weather
#: is a map: what the ground ``parts`` pixels around did, no further than ``limit`` decibels from
#: the whole (see weather_parts). With ``near`` it is another map (see weather_near). Felled forest
#: returns ``drop`` decibels less, or so many ``spreads`` less if that is more, and nothing varies
#: by less than ``least``. The evidence of both polarisations is added up. One image counts at most
#: ``one`` to one, all of them ``all`` as log odds, and half of it is forgotten in ``fade`` days.
#: Reported from ``first`` and ``smallest`` pixels, confirmed from ``sure``. Watched is what the
#: ``map`` calls trees, or the forest of the ``photographs``. The whole square is one site, or it is
#: cut into sites of ``site`` pixels. Those remember what they made of the ground ``around`` them,
#: or forget it from one image to the next.
SNITCH = dict(ground="map", radius=7, weather="left", again=1.5, near=0, usual="mean", season=0,
              law="drop", drop=2.0, spreads=0, least=0.45, polar="sum", start=0.05, one=100,
              all=9.0, fade=60, window=0, trigger=0.75, first=0.75, sure=0.975, smallest=50,
              corners=0, site=0, around=1, parts=250, limit=0.4)
#: As published. Reiche et al. 2018 (doi 10.3390/rs10050777): felled forest returns four spreads
#: less than the median, and both vary by twice the spread. Reiche et al. 2021 (doi
#: 10.1088/1748-9326/abd0a8): the median of the forest is taken out, the clearer polarisation
#: counts, one image starts an alert from 0.75, it is shown from 0.85, and confirmed from 0.975
#: within 90 days or dropped. At least 0.2 ha, joined at corners as well. How far the speckle filter
#: reached is not said. Held against the pixel's own past it does the same as an average.
PAPER = dict(SNITCH, radius=3, weather="forest", again=0, usual="median", law="spread",
             polar="max", one=0, all=0, fade=0, window=90, first=0.85, smallest=20, corners=1,
             parts=0)


def rule(text: str) -> dict:
    name, *changes = text.split(",")
    steps = dict({"snitch": SNITCH, "code": dict(SNITCH, itself=1), "paper": PAPER}[name])
    for change in changes:
        step, value = change.split("=")
        steps[step] = type(steps[step])(value) if isinstance(steps[step], str) else float(value)
    return steps


def days(stamps) -> np.ndarray:
    return np.array([(moment(s) - DAY0).total_seconds() / 86400 for s in stamps])


def date_of(day: float) -> datetime:
    return DAY0 + timedelta(days=float(day))


# -- fetching a square, and dating its clearings ---------------------------------------------------

def square_around(lon: float, lat: float, km: float = 5.0) -> dict:
    high = km / 111.32 / 2
    wide = high / math.cos(math.radians(lat))
    return {"type": "Polygon", "coordinates": [[
        [lon - wide, lat - high], [lon + wide, lat - high], [lon + wide, lat + high],
        [lon - wide, lat + high], [lon - wide, lat - high]]]}


def fetch(name: str, lon: float, lat: float, dry: bool, km: float) -> None:
    area = square_around(lon, lat, km)
    crs, radar = geo.utm_crs(area), adapters.get_adapter("planetary")
    whole = [s for s in passes(radar, "S1", area)
             if adapters.carries(s, list(POLS)) and geo.coverage(s.footprints, area) > 0.98]
    orbit = Counter(s.relative_orbit for s in whole).most_common(1)[0][0]
    images = read(radar, [s for s in whole if s.relative_orbit == orbit], area, crs, POLS, 10)
    at, transform = days([s.datetime for s, _ in images]), images[0][1]["_transform"]
    frame, stored = registration.Frame(), {p: [] for p in POLS}
    for t, (_, image) in zip(at, images):
        registration.put_in_place(image, frame.usual)
        if t < START - 30:
            frame.add(image)
        for p in POLS:
            known = np.isfinite(image[p]) & (image[p] > adapters.FAINTEST)
            echo = np.rint(1000 * np.log10(np.where(known, image[p], 1)))
            stored[p].append(np.where(known, echo, NOTHING).astype("int16"))
        image.clear()
    shape = stored["VV"][0].shape
    trees, _ = landcover.trees(crs, transform, shape, 2022)
    seen = (photographed(area, crs, dry) if km <= 5 else
            by_parts(lon, lat, km, crs, transform, shape, dry))
    seen = {**{k: finer(seen[k], shape) for k in ("forest", "last", "gone")},
            "seen_at": seen["seen_at"],
            "green": np.stack([fitted(g, [(n + 1) // 2 for n in shape]) for g in seen["green"]])}
    cleared = seen["forest"] & np.isfinite(seen["gone"])
    FOLDER.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(FOLDER / f"{name}.npz", at=at, trees=trees, crs=crs,
                        by=[s.scene_id[:3] for s, _ in images], transform=np.array(transform[:6]),
                        **seen, **{p: np.stack(stored[p]) for p in POLS})
    write_result("forest-squares.json", name, {
        "centre": [lon, lat], "km": km, "dry": dry, "orbit": orbit, "radar_images": len(images),
        "photographs": len(seen["seen_at"]), "forest_ha": round(float(seen["forest"].sum()) / 100),
        "cleared_ha": round(float(cleared.sum()) / 100),
        "cleared_trees_on_the_map": round(float(trees[cleared].mean()), 2)})
    print(name, json.loads((RESULTS / "forest-squares.json").read_text())[name])


def passes(archive, sensor: str, area: dict, **more) -> list:
    return adapters.acquisitions(archive.search(
        area, moment("2022-06-01"), datetime.now(timezone.utc), limit=3000,
        collection=adapters.COLLECTIONS[sensor], **more), area)


def read(archive, scenes, area: dict, crs: str, bands, metres: int) -> list:
    def one(scene):
        for again in range(3):
            try:
                return scene, adapters.load_scene(archive, scene, area, list(bands), metres, crs)
            except Exception as wrong:          # a broken file must not cost the others
                problem = wrong
                time.sleep(1 + 2 * again)
        print("left out:", scene.scene_id, str(problem)[:80])
    with ThreadPoolExecutor(10) as pool:
        return [x for x in pool.map(one, scenes) if x]


def photographed(area: dict, crs: str, dry: bool) -> dict:
    """Where the forest is, when each spot was last seen as forest and first seen bare, and how
    green everything was on each photograph (the burn ratio in hundredths, 20 m)."""
    archive, bands = adapters.get_adapter("earthsearch"), ("B04", "B8A", "B12", "SCL")
    looks = read(archive, passes(archive, "S2", area, max_cloud=70), area, crs, bands, 20)
    looks.sort(key=lambda x: x[0].datetime)
    at = days([s.datetime for s, _ in looks])
    burn, forest, last, gone = (falls if dry else clears)(
        at, *(np.stack([d[b] for _, d in looks]) for b in bands))
    some = np.isfinite(burn).any((1, 2))
    green = np.where(np.isfinite(burn), np.rint(100 * burn).clip(-99, 99), UNSEEN).astype("int8")
    return {"forest": forest, "last": last, "gone": gone, "seen_at": at[some],
            "green": green[some], "corner": looks[0][1]["_transform"][2:6:3]}


def by_parts(lon, lat, km: float, crs: str, transform, shape: tuple, dry: bool) -> dict:
    """The same for a larger square, five kilometres at a time: all of its photographs do not fit
    into memory together."""
    many, parts = math.ceil(km / 5), []
    for i in range(many):
        for j in range(many):
            up, right = (((k + 0.5) / many - 0.5) * km / 111.32 for k in (i, j))
            parts.append(photographed(square_around(
                lon + right / math.cos(math.radians(lat)), lat + up, km / many + 0.1), crs, dry))
            print(len(parts), "of", many ** 2, "parts", flush=True)
    seen_at = np.unique(np.concatenate([p["seen_at"] for p in parts]))
    half = [(n + 1) // 2 for n in shape]
    out = {"forest": np.zeros(half, bool), "last": np.full(half, np.nan),
           "gone": np.full(half, np.nan), "seen_at": seen_at,
           "green": np.full((len(seen_at), *half), UNSEEN, "int8")}
    for p in parts:
        left = round((p["corner"][0] - transform[2]) / 20)
        top, (high, wide) = round((transform[5] - p["corner"][1]) / 20), p["forest"].shape
        there = np.s_[max(top, 0):top + high, max(left, 0):left + wide]
        here = np.s_[max(-top, 0):half[0] - top, max(-left, 0):half[1] - left]
        for k in ("forest", "last", "gone"):
            out[k][there] = p[k][here]
        for day, green in zip(np.searchsorted(seen_at, p["seen_at"]), p["green"]):
            out["green"][day][there] = green[here]
    return out


def look(name: str) -> None:
    z, about = np.load(FOLDER / f"{name}.npz"), json.loads(
        (RESULTS / "forest-squares.json").read_text())[name]
    area = square_around(*about["centre"], about.get("km", 5.0))
    archive = adapters.get_adapter("earthsearch")
    clearest: dict[tuple, adapters.Scene] = {}
    for s in sorted(passes(archive, "S2", area, max_cloud=20),
                    key=lambda s: -s.item["properties"].get("eo:cloud_cover", 100)):
        clearest[s.datetime[:4], s.datetime[5:7] > "06"] = s
    side, sheet = 400, []
    for s, data in read(archive, [clearest[k] for k in sorted(clearest)], area, str(z["crs"]),
                        ("B12", "B8A", "B04"), 20):
        colours = np.stack([data["B12"] / 0.35, data["B8A"] / 0.45, data["B04"] / 0.15], -1)
        picture = np.array(Image.fromarray(
            (np.clip(np.nan_to_num(colours), 0, 1) * 255).astype("uint8")).resize((side, side)))
        bare = np.array(Image.fromarray(
            z["forest"] & (z["gone"] <= days([s.datetime])[0])).resize((side, side), 0))
        picture[bare & ~ndimage.binary_erosion(bare)] = (255, 255, 0)
        picture = Image.fromarray(picture)
        ImageDraw.Draw(picture).text((6, 6), f"{name} {s.datetime[:10]}", fill="white")
        sheet.append(np.array(picture))
    sheet += [np.zeros_like(sheet[0])] * (-len(sheet) % 4)
    path = FOLDER / f"{name}.png"
    Image.fromarray(np.concatenate([np.concatenate(sheet[i:i + 4], 1)
                                    for i in range(0, len(sheet), 4)])).save(path)
    print(path)


def finer(a: np.ndarray, shape: tuple) -> np.ndarray:
    """From the 20 m of the photographs to the 10 m of the radar."""
    return fitted(a.repeat(2, 0).repeat(2, 1), shape)


def fitted(a: np.ndarray, shape: tuple) -> np.ndarray:
    return np.pad(a, [(0, max(0, n - m)) for n, m in zip(shape, a.shape)], "edge")[
        :shape[0], :shape[1]]


def usable(scl, red, nir, swir, brightest: float, rim: int, least: float) -> np.ndarray:
    """Where a photograph shows the ground, with a rim around what is called cloud or shadow."""
    ok = np.isin(scl, (4, 5, 7)) & (nir > 0.05) & (red < brightest)
    ok &= np.isfinite(nir) & np.isfinite(swir)
    for i in range(len(ok)):
        ok[i] &= ~ndimage.binary_dilation(np.isin(scl[i], (1, 3, 8, 9, 10)), iterations=rim)
        if ok[i].mean() < least:
            ok[i] = False
    return ok


def patches(a: np.ndarray) -> np.ndarray:
    """Without patches of less than a hectare, which are noise of the photographs."""
    lab, n = ndimage.label(a)
    return (np.bincount(lab.ravel(), minlength=n + 1)[lab] >= 25) & (lab > 0)


def dated(at, bare, wood, times: int, during: float) -> tuple[np.ndarray, np.ndarray]:
    """(when each spot was last seen as forest, when it was first seen bare), if it was bare so many
    times in a row for so many days."""
    shape = bare.shape[1:]
    gone, last, first, seen = (np.full(shape, np.nan) for _ in range(4))
    count = np.zeros(shape, int)
    for i in np.argsort(at):
        open_, still = np.isnan(gone) & bare[i], np.isnan(gone) & wood[i]
        first = np.where(open_ & (count == 0), at[i], first)
        count = np.where(open_, count + 1, np.where(still, 0, count))
        seen = np.where(still, at[i], seen)
        with np.errstate(invalid="ignore"):
            sure = np.isnan(gone) & (count >= times) & (at[i] - first >= during)
        gone, last = np.where(sure, first, gone), np.where(sure, seen, last)
    return last, gone


def clears(at, red, nir, swir, scl):
    """Rain forest: green all year, so a fixed level tells it from bare ground."""
    ok = usable(np.rint(scl), red, nir, swir, 0.25, 6, 0.15)
    burn = np.where(ok, (nir - swir) / np.maximum(nir + swir, 0.01), np.nan)
    green = np.where(ok, (nir - red) / np.maximum(nir + red, 0.01), np.nan)[at < 365]
    usual, low = np.nanpercentile(burn[at < 365], (40, 10), axis=0)
    forest = (usual > 0.5) & (low > 0.35) & (np.nanpercentile(green, 25, axis=0) > 0.7)
    return burn, forest, *bare_since(at, burn, forest)


def bare_since(at, burn, forest) -> tuple[np.ndarray, np.ndarray]:
    """When rain forest went. In smoke or drought all of it shows less green, and would pass for
    bare ground. So what the greenest tenth of the forest lost on a photograph, against the first
    year, is given back to all of it first."""
    usual = np.nanpercentile(burn[at < 365], 40, axis=0)
    best, burn = np.nanpercentile(usual[forest], 90), burn.copy()
    for i, b in enumerate(burn):
        some = b[forest & np.isfinite(b)]
        if len(some) > 500:
            burn[i] = b - min(0, np.percentile(some, 90) - best)
    last, gone = dated(at, burn < np.minimum(0.25, usual - 0.3),
                       burn >= np.minimum(0.4, usual - 0.15), 3, 0)
    kept = patches(np.isfinite(gone))
    return np.where(kept, last, np.nan), np.where(kept, gone, np.nan)


def falls(at, red, nir, swir, scl):
    """Dry forest loses its leaves: each photograph is held against the forest of that day."""
    ok = usable(np.rint(scl), red, nir, swir, 0.3, 5, 0.2)
    burn = np.where(ok, (nir - swir) / np.maximum(nir + swir, 0.01), np.nan)
    early, leaves = at < START, (at % 365.25) < 167
    forest = np.nanpercentile(burn[early & leaves], 30, axis=0) > 0.55
    level = np.array([np.nanpercentile(b[forest], 60) if np.isfinite(b[forest]).sum() > 500
                      else np.nan for b in burn])
    off = burn - level[:, None, None]
    usual = np.nanmedian(off[early], axis=0)
    off -= usual
    forest &= np.nanpercentile(np.abs(off[early]), 75, axis=0) < 0.12
    last, gone = dated(at, (off < -0.22) & (burn < 0.4), off > -0.12, 4, 25)
    kept = patches(ndimage.binary_opening(np.isfinite(gone)))
    return burn, forest, np.where(kept, last, np.nan), np.where(kept, gone, np.nan)


# -- following a rule ------------------------------------------------------------------------------

def stored(name: str) -> dict:
    """What ``fetch`` has stored. Joined squares lie one below the other, with a gap between them
    that nothing reaches across."""
    parts = [dict(np.load(FOLDER / f"{one}.npz")) for one in name.split("+")]
    out = parts[0]
    if len(parts) == 1:
        return out
    if any(len(p["at"]) != len(out["at"]) or abs(p["at"] - out["at"]).max() > 0.01 for p in parts):
        sys.exit(f"{name}: these squares do not lie on the same radar images")
    wide, gap = max(p["trees"].shape[1] for p in parts), 250
    seen_at = np.unique(np.concatenate([p["seen_at"] for p in parts]))

    def below(field: str, empty, pixel: int = 1) -> np.ndarray:
        rows = []
        for p in parts:
            a = p[field]
            if field == "green":
                a = np.full((len(seen_at), *a.shape[1:]), empty, a.dtype)
                a[np.searchsorted(seen_at, p["seen_at"])] = p[field]
            high = (p["trees"].shape[0] + gap + 1) // 2 * 2 // pixel
            around = [(0, high - a.shape[-2]), (0, (wide + 1) // 2 * 2 // pixel - a.shape[-1])]
            rows.append(np.pad(a, [(0, 0)] * (a.ndim - 2) + around, constant_values=empty))
        return np.concatenate(rows, axis=-2)
    return {**out, "seen_at": seen_at, "green": below("green", UNSEEN, 2),
            **{p: below(p, NOTHING) for p in POLS}, "trees": below("trees", False),
            "forest": below("forest", False), "last": below("last", np.nan),
            "gone": below("gone", np.nan)}


class Square:
    def __init__(self, name: str):
        z = stored(name)
        right = [not fault(str(by), date_of(day)) for by, day in zip(z["by"], z["at"])]
        self.name, self.at, self.known = name, z["at"][right], {}
        self.stored = {p: z[p][right] for p in POLS}
        self.learn, self.watch = np.where(self.at < START - 30)[0], np.where(self.at >= START)[0]
        if len(self.learn) < 12:
            sys.exit(f"{name}: only {len(self.learn)} radar images to learn from")
        forest, self.last, gone = z["forest"], z["last"], z["gone"]
        self.gone = gone
        self.ground, cleared = {"map": z["trees"], "photographs": forest}, np.isfinite(gone)
        #: Forest that stood until the end, 60 m and more from everything that was cleared.
        self.stands = (ndimage.binary_erosion(forest, iterations=3)
                       & ~ndimage.binary_dilation(cleared, iterations=6))
        self.years = (self.at[-1] - START) / 365
        #: Clearings: ground side by side that went within the same 40 days. Not in the first days,
        #: and not in the last two months, which would leave no time to report them.
        self.clearings = []
        self.cleared = wanted = forest & (gone > START + 12) & (gone < self.at[-1] - 60)
        for since in np.arange(START, self.at[-1], 40):
            lab, n = ndimage.label(wanted & (gone >= since) & (gone < since + 40))
            for i in range(1, n + 1):
                spot = np.nonzero(lab == i)
                if len(spot[0]) >= 50:
                    self.clearings.append((spot, float(np.nanmedian(gone[spot]))))

        self.seen_at, self.forest = z["seen_at"], forest
        self.green = np.where(z["green"] == UNSEEN, np.nan, z["green"] / 100).astype("float32")
        self.behind = {level: self.fallen(level) for level in LEVELS}

    def fallen(self, level: str) -> np.ndarray:
        """On each photograph, how far behind the rest of the forest every spot had fallen since the
        year of learning, there and on the photograph of it before. The rest is the ``middle`` of
        the standing forest, or the ``greenest`` tenth of all forest that is left."""
        early, green = self.seen_at < START, self.green
        if level == "middle":
            some = self.stands[::2, ::2]
            off = green - np.array([np.nanmedian(g[some]) if np.isfinite(g[some]).sum() > 300
                                    else np.nan for g in green])[:, None, None]
            off -= np.nanmedian(off[early], axis=0)
        else:
            forest, gone = self.forest[::2, ::2], self.gone[::2, ::2]
            off, best, usual = green - np.nanmedian(green[early], axis=0), [], []
            for at, g in zip(self.seen_at, off):
                left = g[forest & ~(gone <= at)]
                enough = np.isfinite(left).sum() > 300
                best.append(np.nanpercentile(left, 90) if enough else np.nan)
                usual.append(np.nanmedian(left) if enough else np.nan)
            best = np.array(best)
            off -= (best + np.nanmedian((np.array(usual) - best)[early]))[:, None, None]
        behind, before = np.empty_like(off), np.nan
        for i, g in enumerate(off):
            behind[i] = np.maximum(g, before)
            before = np.where(np.isfinite(g), g, before)
        return behind

    def changed(self, place: np.ndarray, t: float, level: str = LEVELS[0]) -> bool:
        """Did a place in what looks like standing forest lose its green after all, such as a small
        field that was green again within weeks? A quarter of it has to fall 0.2 behind the forest,
        two photographs in a row, from 100 days before to 200 after."""
        near = (self.seen_at > t - 100) & (self.seen_at < t + 200)
        if not near.any():
            return False
        spot = ndimage.binary_dilation(place[::2, ::2])
        return bool(np.nanpercentile(
            np.fmin.reduce(self.behind[level][near][:, spot]), 25) < -0.2)

    def decibels(self, pol: str, radius: int) -> np.ndarray:
        if (pol, radius) not in self.known:
            out = []
            for a in self.stored[pol]:
                echo = np.where(a == NOTHING, np.nan, 10 ** (a.astype("float32") / 1000))
                out.append(detectors._db(detectors._average(echo, radius)))
            self.known[pol, radius] = np.stack(out).astype("float32")
        return self.known[pol, radius]


def logit(p: float) -> float:
    return math.log(p / (1 - p))


def sites_of(shape: tuple, side: int, reach: int = 200) -> list[tuple]:
    """Sites that lie side by side and fill the square, and the ground that is read with each: two
    kilometres around it, as far as the square goes."""
    if not side:
        return [(np.s_[:, :], np.s_[:, :])]
    rows, columns = ([(a, b) for a, b in zip(at, [*at[1:], n])] for n, at in (
        (n, range(0, n - side // 2, side)) for n in shape))
    return [(np.s_[top:bottom, left:right],
             np.s_[max(top - reach, 0):bottom + reach, max(left - reach, 0):right + reach])
            for top, bottom in rows for left, right in columns]


def itself(square: Square, side: int):
    """The same from the detector as it stands in the code, asked the way the pipeline asks it."""
    detector, trees = detectors.RaddProbabilistic(), square.ground["map"]
    sites, learned = sites_of(trees.shape, side), []

    def image(i, seen):
        return {p: np.where(square.stored[p][i][seen] == NOTHING, np.nan,
                            10 ** (square.stored[p][i][seen].astype("float32") / 1000))
                for p in POLS}
    for _, seen in sites:
        past = baseline.Stack(list(POLS))
        for i in square.learn:
            past.add(float(square.at[i]), image(i, seen))
        levels = detector.levels(past.sample(detector.reference(trees[seen])), {})
        learned.append(baseline.fit(
            lambda some: detector.fit_baseline(some, {"_levels": levels}), past,
            reach=detector.spec.kernel_radius_px))
        past.close()
        learned[-1]["coef"]["TREES"] = trees[seen][None].astype("float32")
    likely, before = [None] * len(sites), 0.0
    for i in square.watch:
        t, whole = float(square.at[i]), np.zeros(trees.shape, "float32")
        for k, (site, seen) in enumerate(sites):
            now = image(i, seen)
            r = detector.score(t, now, learned[k], {
                "_recorded": now, "_previous_probability": likely[k], "_previous_days": t - before})
            likely[k] = np.where(r.valid, r.score, np.nan if likely[k] is None else likely[k])
            own = np.full(trees.shape, np.nan, "float32")
            own[seen] = likely[k]
            whole[site] = own[site]
        before = t
        yield trees & (whole >= SNITCH["first"]), trees & (whole >= SNITCH["sure"])


def weather_of(off: list, tells: np.ndarray, below: float, metres: int = 10) -> list[float]:
    """What the weather did to the echo in each polarisation: the middle of the ground that tells
    it. What was felled since the image before would pull that down with it. So what lies far
    ``below`` it is left out, with 70 m around, and the middle taken again, three times."""
    out = [float(np.nanmedian(x[tells])) if tells.any() else 0.0 for x in off]
    for _ in range(3 if below else 0):
        low = sum(x - w for x, w in zip(off, out)) / len(off) < -below
        left = tells & (ndimage.distance_transform_edt(~low, metres) > 70) if low.any() else tells
        if left.sum() * metres ** 2 < 250_000:
            break
        out = [float(np.nanmedian(x[left])) for x in off]
    return out


def small_sites(square: Square, o: dict, bands: list):
    """Snitch's rule for sites side by side. Each makes up its own mind about the weather, and about
    the ground around it. Every third pixel does for that."""
    trees, start = square.ground[o["ground"]], logit(o["start"])
    sites = [(site, tuple(slice(s.start, s.stop, 3) for s in seen))
             for site, seen in sites_of(trees.shape, int(o["site"]))]
    odds, before = np.zeros(trees.shape, "float32"), None
    around = [np.zeros(trees[seen].shape, "float32") for _, seen in sites]
    for i in square.watch:
        t, off = square.at[i], [echo[i] - usual for echo, usual, _ in bands]
        faded, before = 1 if before is None else 0.5 ** ((t - before) / o["fade"]), t
        for k, (site, seen) in enumerate(sites):
            felled = around[k] * faded + start >= logit(o["sure"])
            if not o["around"]:
                own = np.zeros(trees.shape, bool)
                own[site] = True
                felled &= own[seen]
            tells = trees[seen] & ~felled
            weather = weather_of([x[seen] for x in off],
                                 tells if tells.sum() * 9 >= 5000 else ~felled, o["again"], 30)

            def go_on(so_far, part):
                one = sum(-o["drop"] / np.maximum(spread[part], o["least"]) ** 2
                          * (x[part] - w + o["drop"] / 2)
                          for x, w, (*_, spread) in zip(off, weather, bands))
                one = np.clip(np.nan_to_num(one), -math.log(o["one"]), math.log(o["one"]))
                return np.clip(so_far * faded + one, 0, o["all"] - start)
            around[k], odds[site] = go_on(around[k], seen), go_on(odds[site], site)
        yield (trees & (odds + start >= logit(o["first"])),
               trees & (odds + start >= logit(o["sure"])))


def weather_parts(off: list, tells: np.ndarray, whole: list, o: dict) -> list:
    """The weather of a large site, which may differ from one end to the other: what ``weather_of``
    says of the ground ``parts`` pixels around one spot in every kilometre, but at most ``limit``
    decibels away from the whole. In between it changes gradually."""
    spots = []
    for n in tells.shape:
        many = max(0, round((n - 2 * o["parts"]) / 100)) + 1
        spots.append(np.linspace(o["parts"], n - o["parts"], many) if many > 1 else None)
    if all(s is None for s in spots):
        return whole
    windows = [[slice(0, None, 3)] if s is None else
               [slice(int(x - o["parts"]), int(x + o["parts"]), 3) for x in s] for s in spots]
    grid = np.full((len(off), *map(len, windows)), np.nan)
    for i, rows in enumerate(windows[0]):
        for j, columns in enumerate(windows[1]):
            some = tells[rows, columns]
            seen = (some & np.isfinite(off[0][rows, columns])).sum() * 9
            if seen >= 2500:
                grid[:, i, j] = weather_of([x[rows, columns] for x in off], some, o["again"], 30)
    if np.isnan(grid).all():
        return whole
    nearest = ndimage.distance_transform_edt(np.isnan(grid[0]), return_distances=False,
                                             return_indices=True)
    out = []
    for values, middle in zip(grid[:, nearest[0], nearest[1]], whole):
        values = np.clip(values, middle - o["limit"], middle + o["limit"])
        for axis, (n, s) in enumerate(zip(tells.shape, spots)):
            weight = np.ones((n, 1)) if s is None else np.stack(
                [np.interp(np.arange(n), s, one) for one in np.eye(len(s))], 1)
            values = weight @ values if axis == 0 else values @ weight.T
        out.append(values.astype("float32"))
    return out


def weather_near(fell, tells, whole: float, reach: float, side: int = 25) -> np.ndarray:
    """The weather as a map. A shower darkens all the forest in a neighbourhood, while a clearing
    leaves the trees beside it as bright as ever. So the brightest fifth of the forest within
    ``reach`` pixels is held against that of the whole square. What it falls short by, at most two
    decibels, is weather too."""
    rows, columns = (-(-n // side) for n in fell.shape)
    known = np.pad(np.where(tells, fell, np.nan), [
        (0, rows * side - fell.shape[0]), (0, columns * side - fell.shape[1])],
        constant_values=np.nan)
    tiles = known.reshape(rows, side, columns, side).swapaxes(1, 2).reshape(rows, columns, -1)
    level = np.where(np.isfinite(tiles).sum(-1) < side * side / 4, np.nan, np.nanmedian(tiles, -1))
    if np.isfinite(level).sum() < 20:
        return np.full(fell.shape, whole)
    y, x = np.mgrid[:rows, :columns]
    bright, shower = np.nanpercentile(level, 80), np.zeros(level.shape)
    for i in range(rows):
        for j in range(columns):
            some = level[(y - i) ** 2 + (x - j) ** 2 <= (reach / side) ** 2]
            some = some[np.isfinite(some)]
            if len(some) >= 8:
                shower[i, j] = np.clip(np.percentile(some, 80) - bright, -2, 0)
    return whole + ndimage.map_coordinates(
        shower, np.mgrid[:fell.shape[0], :fell.shape[1]] / side - 0.5, order=1, mode="nearest")


def follow(square: Square, o: dict):
    """What the rule reports on every image watched, and what it takes for certain."""
    if o.get("itself"):
        yield from itself(square, int(o["site"]))
        return
    trees = square.ground[o["ground"]]
    shape, bands = trees.shape, []
    angle = 2 * np.pi * square.at / 365.25
    wave = np.stack([np.ones_like(angle), np.sin(angle), np.cos(angle)], 1)
    ground = np.ones_like(trees) if o["weather"] == "site" else trees
    for pol in POLS:
        echo, season = square.decibels(pol, int(o["radius"])), 0.0
        past = echo[square.learn]
        off = np.nanmedian((past - np.nanmedian(past, axis=0))[:, ground], axis=1)
        past = past - off[:, None, None]
        if o["season"]:                     # a yearly wave for every pixel, as in the paper of 2018
            fit = np.linalg.lstsq(
                wave[square.learn],
                np.where(np.isfinite(past), past, np.nanmean(past, axis=0)).reshape(len(past), -1),
                rcond=None)[0][1:]
            season = np.stack([(w[1:] @ fit).reshape(shape) for w in wave])
            past = past - season[square.learn]
        usual = np.nanmedian(past, axis=0) if o["usual"] == "median" else np.nanmean(past, axis=0)
        bands.append((echo - season, usual, np.nanstd(past, axis=0)))
    if o["site"]:
        yield from small_sites(square, o, bands)
        return

    start, began = logit(o["start"]), np.full(shape, np.nan)
    odds, certain, before = np.zeros(shape, "float32"), np.zeros(shape, bool), None
    for i in square.watch:
        t, says = square.at[i], []
        if o["fade"] and before is not None:
            odds = odds * 0.5 ** ((t - before) / o["fade"])
        tells = ground & (odds + start < logit(0.975)) if o["weather"] == "left" else ground
        off = [echo[i] - usual for echo, usual, _ in bands]
        shower = weather_of(off, tells, o["again"])
        if o["parts"] and not o["near"]:
            shower = weather_parts(off, tells, shower, o)
        for fell, weather, (_, _, spread) in zip(off, shower, bands):
            fell = fell - (weather_near(fell, tells, weather, o["near"]) if o["near"] else weather)
            if o["law"] == "drop":
                spread = np.maximum(spread, o["least"])
                drop = np.maximum(o["drop"], o["spreads"] * spread)
                says.append(-drop / spread ** 2 * (fell + drop / 2))
            else:
                says.append(-fell / np.maximum(spread, 1e-3) - 2)
        one = {"sum": sum(says), "max": np.maximum(*says), "vv": says[0], "vh": says[1]}[o["polar"]]
        one = np.nan_to_num(one)
        if o["one"]:
            one = np.clip(one, -math.log(o["one"]), math.log(o["one"]))
        if o["window"]:             # as published: one image starts it, others confirm it or not
            runs = np.isfinite(began)
            starts = ~runs & (one > logit(o["trigger"]))
            odds = np.where(runs, odds + one, np.where(starts, one, 0))
            began = np.where(starts, t, began)
            certain |= odds > logit(o["sure"])
            out = np.isfinite(began) & ~certain & ((odds < 0) | (t - began > o["window"]))
            odds, began = np.where(out, 0, odds), np.where(out, np.nan, began)
            yield trees & (certain | (odds > logit(o["first"]))), trees & certain
        else:
            odds = np.clip(odds + one, 0, (o["all"] or np.inf) - start)
            yield (trees & (odds + start >= logit(o["first"])),
                   trees & (odds + start >= logit(o["sure"])))
        before = t


def judge(square: Square, o: dict) -> dict:
    """How many of the clearings were reported, how soon, and what was reported for nothing. A
    clearing counts from the image on which a fifth of it, or half a hectare, was reported. A place
    more than half of which lies in standing forest counts once, and as false unless it changed.
    The papers count hectares: how many that were confirmed had been cleared and how many still
    stand, and how much of the inside of the clearings was confirmed. ``bursts`` are the images on
    which three places or more were reported for nothing."""
    joined = np.ones((3, 3)) if o["corners"] else None
    when = [np.full(square.stands.shape, np.inf) for _ in range(2)]
    seen = [np.zeros(square.stands.shape, bool) for _ in range(2)]
    standing, false, bursts = [0, 0], {level: [0, 0] for level in LEVELS}, Counter()
    for i, marks in zip(square.watch, follow(square, o)):
        for k, mark in enumerate(marks):
            lab, n = ndimage.label(mark, joined)
            size = np.bincount(lab.ravel(), minlength=n + 1)
            large = size >= o["smallest"]
            large[0] = False
            stands = np.bincount(lab.ravel(), square.stands.ravel(), n + 1) > size / 2
            known = np.bincount(lab.ravel(), seen[k].ravel(), n + 1) > 0
            for place in np.nonzero(large & stands & ~known)[0]:
                nothing = {level: not square.changed(lab == place, square.at[i], level)
                           for level in LEVELS}
                standing[k] += 1
                for level in LEVELS:
                    false[level][k] += nothing[level]
                if not k:
                    bursts[f"{date_of(square.at[i]):%Y-%m-%d}"] += nothing[LEVELS[0]]
            mark = large[lab]
            when[k] = np.where(mark & np.isinf(when[k]), square.at[i], when[k])
            seen[k] |= ndimage.binary_dilation(mark, iterations=2)
    watched, out = square.at[square.watch], {}
    for name, (least, most) in SIZES.items():
        some = [c for c in square.clearings if least <= len(c[0][0]) / 100 < most]
        counts = np.zeros((2, len(SOON)), int)
        for spot, gone in some:
            for k in range(2):
                days_ = when[k][spot]
                days_ = np.sort(days_[days_ >= square.last[spot] - 12])
                enough = max(1, min(len(spot[0]) // 5, 50))
                if len(days_) >= enough and np.isfinite(days_[enough - 1]):
                    images = int(((watched > gone) & (watched <= days_[enough - 1])).sum())
                    counts[k] += [images <= n for n in SOON]
        out[name] = {"clearings": len(some), "reported": counts[0].tolist(),
                     "confirmed": counts[1].tolist()}
    sure, inside = np.isfinite(when[1]), ndimage.binary_erosion(square.cleared, iterations=2)
    hectares = {"cleared": square.cleared & sure, "standing": square.stands & sure,
                "inside": inside & sure, "of": inside}
    return {**out, "standing": standing, "false": false["middle"],
            "false_greenest": false["greenest"],
            "bursts": {day: n for day, n in bursts.items() if n >= 3},
            "confirmed_ha": {k: round(float(v.sum()) / 100, 1) for k, v in hectares.items()},
            "km2_years": round(float(square.stands.sum()) * 1e-4 * square.years, 2)}


def weather(square: Square) -> dict:
    """On how many images the standing forest as a whole lay so many decibels below its usual echo
    in one of the polarisations, and on how many of them in a row."""
    trees, middle = square.ground["map"], []
    for pol in POLS:
        echo = square.decibels(pol, int(SNITCH["radius"]))
        past = echo[square.learn]
        off = np.nanmedian((past - np.nanmedian(past, axis=0))[:, trees], axis=1)
        usual = np.nanmean(past - off[:, None, None], axis=0)
        middle.append(np.nanmedian((echo[square.watch] - usual)[:, square.stands], axis=1))
    lowest, out = np.minimum(*middle), {"images": len(square.watch)}
    for limit in (1.0, 1.5, 2.0):
        row, rows = 0, [0]
        for low in lowest < -limit:
            row = row + 1 if low else 0
            rows.append(row)
        out[f"{limit} dB less"] = {"images": int((lowest < -limit).sum()), "in a row": max(rows)}
    return out


def chance(square: Square, times: int = 400) -> float:
    """Of so many places put down at random in standing forest, discs of half a hectare to two on
    the day of any image, the share that ``changed`` would excuse."""
    rng, stands, hits, n = np.random.default_rng(7), square.stands, 0, 0
    y, x = np.mgrid[:stands.shape[0], :stands.shape[1]]
    middles = np.argwhere(stands)
    while n < times:
        (down, along), reach = middles[rng.integers(len(middles))], rng.uniform(4, 8)
        place = (y - down) ** 2 + (x - along) ** 2 <= reach ** 2
        if 2 * (stands & place).sum() > place.sum():
            n += 1
            hits += square.changed(place, square.at[rng.choice(square.watch)])
    return hits / times


# -- when was it felled? ---------------------------------------------------------------------------

def when(square: Square) -> list[list]:
    """Every clearing that Snitch reports: its hectares; the day of the first radar image with it,
    of the last one that clearly did not show it, when half of it had been seen bare, and of the
    photograph from before that Snitch shows; how much of it had trees on that day, and how much
    was bare; and whether Snitch says that the trees still stood."""
    out, marks, reported = [], [], np.zeros(square.stands.shape, bool)
    at, cleared = square.at[square.watch], square.cleared
    for n, (mark, _) in enumerate(follow(square, SNITCH)):
        lab, count = ndimage.label(mark)
        size = np.bincount(lab.ravel(), minlength=count + 1)
        known = np.bincount(lab.ravel(), reported.ravel(), count + 1) > 0
        right = np.bincount(lab.ravel(), cleared.ravel(), count + 1) >= size / 2
        size[0] = 0
        for place in np.nonzero((size >= SNITCH["smallest"]) & right & ~known)[0]:
            spot = lab == place
            bare, last = square.gone[spot & cleared], square.last[spot & cleared]
            if at[n] < np.median(last):
                continue                    # reported before the trees went
            by, without = at[n], None
            for t, shown in zip(at[:n][::-1], (m[spot].mean() for m in marks[::-1])):
                if shown < dating.CLEARLY_NOT:
                    without = t
                    break
                by = t if shown >= 0.5 else by
            shot, stood = photograph(square, spot, by)
            out.append([size[place] / 100, by, without, np.median(bare), shot, *(
                [None, None] if shot is None else
                [(last >= shot - 0.5).mean(), (bare <= shot + 0.5).mean()]), stood])
        reported |= ndimage.binary_dilation((size >= SNITCH["smallest"])[lab], iterations=2)
        marks.append(mark)
    return [[None if x is None else bool(x) if isinstance(x, (bool, np.bool_)) else round(
        float(x), 2) for x in row] for row in out]


def photograph(square: Square, spot: np.ndarray, by: float) -> tuple[float | None, bool]:
    """The day of the photograph from before that Snitch shows (snitch/photographs.py), and whether
    it says that the trees still stood on it."""
    view, oldest = tuple(slice(s.start // 2, s.stop // 2) for s in chips.focus(spot)), None
    place = spot[::2, ::2][view]
    around = ndimage.binary_dilation(place, iterations=photographs.CLOSE_PX // 2) & ~place
    for i in np.flatnonzero((square.seen_at < by) & (square.seen_at > by - 365))[::-1]:
        green = square.green[i][view]
        seen = np.isfinite(green)
        if (seen[around].mean() < photographs.CLOSE
                or seen[~place].mean() < photographs.WHOLE):
            continue
        if photographs._standing(green, place, seen):
            return square.seen_at[i], True
        oldest = square.seen_at[i]
    return oldest, False


def dates() -> None:
    known = json.loads((RESULTS / "forest-dates.json").read_text())
    for what, names in {**GROUPS, "All": tuple(known)}.items():
        rows = [row for n in names for row in known.get(n, [])]
        silent = [r for r in rows if r[2] is not None]
        stood, not_sure = [r for r in rows if r[7]], [r for r in rows if r[4] and not r[7]]

        def share(some, of):
            return f"{100 * sum(some) / max(len(of), 1):3.0f} of 100"
        print(f"\n{what}: {len(rows)} clearings\n"
              f"  a radar image clearly without it: {share([1 for _ in silent], rows)}, but half of"
              f" it bare before that: {share([r[3] < r[2] for r in silent], silent)}\n"
              f"  a photograph with trees: {share([1 for _ in stood], rows)}, they stood on 80 %:"
              f" {share([r[5] >= 0.8 for r in stood], stood)}, half of it bare:"
              f" {share([r[6] >= 0.5 for r in stood], stood)}, days until radar saw it:"
              f" {np.median([r[1] - r[4] for r in stood]) if stood else 0:.0f}\n"
              f"  only the oldest clear one: {len(not_sure)}, trees on 80 %:"
              f" {share([r[5] >= 0.8 for r in not_sure], not_sure)}")


# -- adding up -------------------------------------------------------------------------------------

def table(rules: list[str] | None) -> None:
    """Of the clearings of each size in 100: reported on the first image, within three, ever, and
    ever confirmed. Then the places reported, and confirmed, for nothing in a year on 10 km2, held
    against the middle of the forest and against its greenest tenth, and those in standing forest
    altogether. Of the confirmed hectares in 100 the right ones, and of the inside of the clearings
    the confirmed."""
    tried: dict[str, dict] = {}
    for key, value in json.loads((RESULTS / "forest.json").read_text()).items():
        name, text = key.split(" ", 1)
        tried.setdefault(text, {})[name] = value
    for what, names in GROUPS.items():
        print(f"\n{what} ({' '.join(names)})")
        for text in rules or tried:
            got = [tried[text][n] for n in names if n in tried.get(text, {})]
            if len(got) < len(names):
                continue
            line = f"  {text:28s}"
            for size in SIZES:
                n = sum(g[size]["clearings"] for g in got) or np.nan
                share = [sum(g[size]["reported"][k] for g in got) / n for k in range(3)]
                share.append(sum(g[size]["confirmed"][2] for g in got) / n)
                line += f" | {n:4.0f}: " + " ".join(f"{100 * s:3.0f}" for s in share)
            years = sum(g["km2_years"] for g in got) / 10
            for words, what_for in (("for nothing", "false"), ("or", "false_greenest"),
                                    ("at most", "standing")):
                if all(what_for in g for g in got):
                    line += f" | {words}" + "".join(
                        f" {sum(g[what_for][k] for g in got) / years:5.2f}" for k in range(2))
            if all("confirmed_ha" in g for g in got):
                right, wrong, inside, of = (sum(g["confirmed_ha"][k] for g in got) for k in (
                    "cleared", "standing", "inside", "of"))
                line += f" | area {100 * right / (right + wrong or np.nan):3.0f}"
                line += f" {100 * inside / (of or np.nan):3.0f}"
            print(line)
    print("\nHow sure is that? The squares that had no part in it, drawn again and again")
    sure(rules or ("snitch", *COMPARED), GROUPS[APART], tried)


def sure(rules, names: tuple, tried: dict) -> None:
    """The number of squares decides, not that of the clearings. So the squares are drawn again and
    again, and what 90 in 100 of the draws give stands in brackets. Then the same for how far each
    rule is from the first one: what is hard for one is hard for the other as well."""
    again = np.random.default_rng(0).integers(0, len(names), (20000, len(names)))
    found = [(f"Of 100 clearings reported {when}", 100,
              lambda g, k=k: sum(g[size]["reported"][k] for size in SIZES),
              lambda g: sum(g[size]["clearings"] for size in SIZES))
             for when, k in (("on the first image", 0), ("ever", 2))]
    wrong = [(f"A year on 10 km2 {words} for nothing, by the {level} of the forest", 10,
              lambda g, field=field, k=k: g[field][k], lambda g: g["km2_years"])
             for level, field in zip(LEVELS, ("false", "false_greenest"))
             for k, words in enumerate(("reported", "confirmed"))]
    for what, times, count, of in found + wrong:
        first = None
        print(f"  {what}")
        for text in rules:
            got = [tried[text][n] for n in names]
            a, b = np.array([[count(g), of(g)] for g in got], float).T
            now = np.append(a[again].sum(1) / b[again].sum(1), a.sum() / b.sum()) * times
            line = f"    {text:36s}"
            for x in (now,) if first is None else (now, now - first):
                low, high = np.percentile(x[:-1], (5, 95))
                line += f" | {x[-1]:6.2f} ({low:5.1f} to {high:5.1f})"
            print(line)
            first = now if first is None else first


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("what", choices=("fetch", "look", "try", "table", "when", "weather", "chance"))
    ap.add_argument("names", nargs="*")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--km", type=float, default=5.0)
    ap.add_argument("--rule", nargs="+")
    args = ap.parse_args()
    if args.what == "fetch":
        fetch(args.names[0], *map(float, args.names[1:3]), args.dry, args.km)
    elif args.what == "table":
        table(args.rule)
    elif args.what == "look":
        for name in args.names:
            look(name)
    elif args.what == "when":
        for name in args.names:
            write_result("forest-dates.json", name, when(Square(name)))
        if not args.names:
            dates()
    elif args.what == "weather":
        for name in args.names:
            result = weather(Square(name))
            write_result("forest-weather.json", name, result)
            print(name, json.dumps(result), flush=True)
    elif args.what == "chance":
        for name in args.names:
            result = chance(Square(name))
            write_result("forest-chance.json", name, result)
            print(name, f"{result:.1%}", flush=True)
    else:
        for name in args.names:
            square = Square(name)
            for text in args.rule or ("snitch", "paper"):
                began, result = time.time(), judge(square, rule(text))
                write_result("forest.json", f"{name} {text}", result)
                print(name, text, f"{time.time() - began:.0f} s", json.dumps(result), flush=True)
