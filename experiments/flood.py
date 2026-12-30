"""How much of a flood is marked when it fills a small or a large part of a site, and what is marked
on dates without one.

    python experiments/flood.py NAME [--wet FROM TO] [--photographs | --dry DAY … --seen DAY …]
                                [--edges] [--tag TAG] [--code PATH]
    python experiments/flood.py --table

NAME is a place in data/ (fetch.py). The flood method learns from the first eleven months, and then
judges every later image of every orbit, in squares of 2 km, each as if it were a site of its own.
What it wants to see of the land around, it gets as far as the file goes: fetch 8 km. Between the
two days after ``--wet`` there is a flood: for that, the squares are sorted by how much of them is
under water, which is what the method marks if it takes nothing for weather. On all other dates
nothing should be marked.

``--seen`` names days of clear photographs of the flood, ``--dry`` days of clear ones from shortly
before it. The radar images of up to 60 hours before or after a photograph are then held against
it: how much of the new water on it is marked, and how much of the ground that stayed dry? The
squares are sorted by how much of what the method sees around them always is water. Since they
overlap, the hectares count most ground four times, and once for every photograph.
``--photographs`` leaves nothing to choose: it takes every photograph of the flood on which at
least half of the place can be seen, and the last two before it that show nine tenths of the
place without cloud or snow.

"Too dark to tell" is what section 16 asks about: the place as a whole is darker than on every
image that the method learned from, and by at least as much as it takes for weather.

An image that shows less than 95 % of the place is left out. With ``--edges`` it is judged in the
squares that it shows whole.

``--own`` lets every square learn for itself, as a site does, instead of once for the whole place,
and asks the method itself whether it is too dark to tell.

``--code`` runs another copy of Snitch, to compare versions. Results are added to
results/floods.json under "TAG NAME"."""
from __future__ import annotations

import argparse
import json
import sys
import warnings
from datetime import timedelta

import numpy as np
from scipy import ndimage
from skimage import measure

import places

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
ap.add_argument("name", nargs="?")
ap.add_argument("--table", action="store_true")
ap.add_argument("--wet", nargs=2, default=("9999", "9999"), metavar=("FROM", "TO"))
ap.add_argument("--photographs", action="store_true")
ap.add_argument("--dry", nargs="+", default=[], metavar="DAY")
ap.add_argument("--seen", nargs="+", default=[], metavar="DAY")
ap.add_argument("--edges", action="store_true")
ap.add_argument("--own", action="store_true")
ap.add_argument("--tag", default="now")
ap.add_argument("--code")
args = ap.parse_args()
#: Section 16. Towns known for a flood, named before an image of them was read.
FLOODS = {"palamas": ("2023-09-06", "2023-09-30"), "knshah": ("2022-08-27", "2022-10-31"),
          "eldorado": ("2024-05-03", "2024-05-31"), "conselice": ("2023-05-17", "2023-06-10"),
          "lewin": ("2024-09-16", "2024-10-05")}
#: Places without a flood that had no part in choosing how much is taken for weather.
QUIET = [*(f"quiet-{letter}{n}" for letter in "ab" for n in range(1, 6)),
         "mariupol", "volnovakha", "siverskodonetsk", "izium", "lysychansk", "soledar",
         "khanyunis", "ream", "odesa", "duqm", "lulea", "ijmuiden", "gaza"]


def table() -> None:
    """Section 16 from the results."""
    kept = json.loads((places.RESULTS / "floods.json").read_text())
    total: dict = {}
    for name in FLOODS:
        r = kept.get(f"elsewhere {name}", {})
        for key, v in r.items():
            if key.startswith("photograph of"):
                print(f"| `{name}` | {key[14:24]} | {key[-10:]} "
                      f"| {v['new_water_in_percent_of_what_can_be_seen']:.0f} % "
                      f"| {v['of_the_new_water_marked_percent']:.0f} % "
                      f"| {v['of_what_is_marked_dry_percent']:.0f} % |")
            elif key.startswith("squares with"):
                n = v["squares"]
                for of in (key, f"{name}, {key}"):
                    t = total.setdefault(of, [0, 0.0, 0, 0, 0])
                    for i, x in enumerate((n, n * v["of_the_new_water_marked_percent"],
                                           v["half_of_the_water_marked"], v["too_dark_to_tell"],
                                           v["one_or_the_other"])):
                        t[i] += x
        seen = [(v["new_water_ha"], v["of_that_marked_percent"]) for k, v in r.items()
                if k.startswith("photographs, ")]
        water = sum(ha for ha, _ in seen)
        share = sum(ha * marked for ha, marked in seen) / (water or np.nan)
        print(f"{name}: of the new water on all photographs together {share:.0f} % is marked")
    for key in sorted(total):
        n, share, half, dark, either = total[key]
        print(f"{key}: {n}, of the water marked {share / n:.0f} %, half of it or more in "
              f"{half}, too dark to tell {dark}, one or the other {either}")
    dry = {name: kept.get(f"elsewhere {name}", {}).get("dry", {"judged": 0}) for name in QUIET}
    begins = {n: r["too_dark_to_tell_begins_a_year_per_site"] for n, r in dry.items()
              if r["judged"]}
    print(f"{len(begins)} places without a flood, such a message a year per site:",
          f"mean {np.mean(list(begins.values())):.2f}, most {max(begins.values())}",
          {n: x for n, x in begins.items() if x},
          "not judged:", *(n for n, r in dry.items() if not r["judged"]))


if args.table:
    table()
    raise SystemExit
if args.code:
    sys.path.insert(0, args.code)

from snitch import adapters, baseline, detectors  # noqa: E402

warnings.filterwarnings("ignore")
method = detectors.S1RatioFlood()
SITE, HECTARE = 200, 100        # pixels of 10 m
AROUND = max(method.spec.kernel_radius_px, method.spec.surroundings_px)


def around(part) -> tuple:
    """A part with what a site would see around it."""
    return tuple(slice(max(p.start - AROUND, 0), p.stop + AROUND) for p in part)


def learned_from(images, part=...) -> dict:
    """What is normal, learned as Snitch does: what the weather did to each image as a whole
    first, by a coarse copy of it."""
    stack = baseline.Stack(places.BANDS)
    for i in images:
        stack.add(place.at[i].timestamp() / 86400,
                  {b: place.power(b, i)[part] for b in places.BANDS})
    weather = method.levels(stack.sample(), {})
    out = baseline.fit(lambda some: method.fit_baseline(some, {"_levels": weather}), stack,
                       reach=method.spec.kernel_radius_px)
    stack.close()
    return out


def patches(marked) -> np.ndarray:
    """Without what is smaller than a hectare, as it would be reported."""
    labels = measure.label(marked, connectivity=2)
    size = np.bincount(labels.ravel())
    size[0] = 0
    return np.isin(labels, np.nonzero(size >= HECTARE)[0])


def reported(image, usual, part) -> tuple[np.ndarray, dict]:
    """What Snitch marks of a part of the image, and what else it says about it."""
    read = around(part)
    cut = usual if args.own else {
        "coef": {b: v[(slice(None), *read)] for b, v in usual["coef"].items()},
        "sigma": {b: v[read] for b, v in usual["sigma"].items()}, "n_obs": usual["n_obs"]}
    got = method.score(0.0, {b: v[read] for b, v in image.items()}, cut, {})
    site = got.score[part[0].start - read[0].start:, part[1].start - read[1].start:][:SITE, :SITE]
    return patches(np.nan_to_num(site) >= method.spec.default_threshold), got.aux


def brighter(off, usual, part) -> float:
    """By how many decibels all that is seen of a part and around it returns more than usual,
    asked of the land and of all ground, as the method asks it. Mostly it is less than 0 that
    counts, and then the one that fell less."""
    read = around(part)
    water = (usual["coef"]["VH"][0][read] < -20) & (usual["sigma"]["VV"][read] > 1)
    here = off[read]
    ground = [g for g in (here[~water], here) if np.isfinite(g).sum() >= 400]
    return max((float(np.nanmedian(g)) for g in ground), default=0.0)


def taken(first, days) -> list:
    """The photographs of these days."""
    archive = adapters.get_adapter("earthsearch")
    return adapters.acquisitions(archive.search(
        place.area, first, first + timedelta(days=days), collection=adapters.COLLECTIONS["S2"],
        limit=500, max_cloud=100), place.area)


def photograph(scene) -> tuple:
    """When it was taken, what is under water on it (Xu 2006, doi:10.1080/01431160600589179:
    more green light comes back than shortwave infrared), and what can be seen on it at all.
    Snow would pass for water."""
    photo = adapters.load_scene(adapters.get_adapter("earthsearch"), scene, place.area,
                                ["B03", "B11", "SCL"], resolution=10, target_crs=place.crs)
    assert photo["B03"].shape == (high, wide)
    hidden = np.isin(photo["SCL"], (0, 1, 3, 8, 9, 10, 11)) | ~np.isfinite(photo["B11"])
    return (scene.at, photo["B03"] > photo["B11"],
            ~ndimage.binary_dilation(hidden, iterations=10))


def beside(when) -> list:
    """The radar images of up to 60 hours before or after."""
    return [i for i, at in enumerate(place.at) if abs(at - when) <= timedelta(hours=60)]


def all_photographs() -> tuple[dict, dict]:
    """The last two before the flood that show nine tenths of the place, and those of the flood
    that show at least half of it and have a radar image beside them."""
    first, last = (places.moment(d) for d in args.wet)
    flood = {s.datetime[:10]: photograph(s) for s in taken(first, (last - first).days + 1)
             if beside(s.at)}
    before: dict = {}
    for s in sorted(taken(first - timedelta(days=365), 363), key=lambda s: s.at, reverse=True):
        if len(before) < 2 and s.cloud_cover < 30 and s.datetime[:10] not in before:
            photo = photograph(s)
            before |= {s.datetime[:10]: photo} if photo[2].mean() >= 0.9 else {}
    return before, {d: v for d, v in flood.items() if v[2].mean() >= 0.5}


def under_water(image, usual, part) -> np.ndarray:
    """What the published ratio marks if nothing is taken for weather."""
    before, spread = usual["coef"]["VH"][0][part], usual["sigma"]["VH"][part]
    now = detectors._db(detectors._average(image["VH"][part], method.spec.kernel_radius_px))
    return patches((now <= method.spec.default_threshold * before) & (now < method.DARK["VH"])
                   & (now - before < -method.SPREADS * np.maximum(spread, method.LEAST)))


place = places.Place.load(args.name, faults=True)
learned_until = min(place.at) + timedelta(days=330)
high, wide = place.stored["VV"].shape[1:]
# Every square overlaps the next one by half.
sites = [(slice(y, y + SITE), slice(x, x + SITE)) for y in range(0, high - SITE + 1, SITE // 2)
         for x in range(0, wide - SITE + 1, SITE // 2)]
dry, wet, compared, dark = [], [], [], []
if args.photographs:
    earlier, photographs = all_photographs()
else:
    earlier, photographs = ({d: photograph(taken(places.moment(d), 1)[0]) for d in days}
                            for days in (args.dry, args.seen))
print(args.name, "before:", *earlier, "flood:", *(
    f"{d} ({100 * v[2].mean():.0f} % to be seen)" for d, v in photographs.items()), flush=True)
# Nothing is known about ground that was under cloud before the flood.
always = np.any([water | ~clear for _, water, clear in earlier.values()], axis=0)
#: The most that the method takes for weather, in decibels.
MOST = 2.5
for orbit in np.unique(place.orbit):
    images = np.nonzero(place.orbit == orbit)[0]
    learned = [i for i in images if place.at[i] < learned_until]
    if len(learned) < 12:
        continue
    usual = learned_from(learned)
    # The darkest that every square and what is around it was in the year before.
    off = {i: detectors._db(detectors._average(place.power("VH", i), method.spec.kernel_radius_px))
           - usual["coef"]["VH"][0] for i in images}
    darkest = [min(brighter(off[i], usual, part) for i in learned) for part in sites]
    own = [learned_from(learned, around(part)) if args.own else usual for part in sites]
    for i in images:
        day = f"{place.at[i]:%Y-%m-%d}"
        if place.at[i] < learned_until + timedelta(days=30):
            continue
        image = {b: place.power(b, i) for b in places.BANDS}
        whole = np.isfinite(image["VH"]).mean() >= 0.95
        if not (whole or args.edges):
            continue
        flood = args.wet[0] <= day <= args.wet[1]
        for n, part in enumerate(sites):
            if not whole and np.isfinite(image["VH"][part]).mean() < 0.95:
                continue
            found, says = reported(image, own[n], part)
            now = brighter(off[i], usual, part)
            darker = (now <= -MOST, now <= -MOST and now < darkest[n])
            if args.own:
                darker = (darker[0], says["too_dark_to_tell"])
            for d, (when, wet_ground, clear) in photographs.items():
                if i not in beside(when):
                    continue
                known = clear[part] & ~always[part]
                new, land = known & wet_ground[part], known & ~wet_ground[part]
                compared.append((always[around(part)].mean(), new.sum(), (found & new).sum(),
                                 land.sum(), (found & land).sum(), darker, day, d))
            if flood:
                water = under_water(image, usual, part)
                wet.append((water.mean(), (found & water).sum() / max(water.sum(), 1), darker,
                            day))
            else:
                dry.append((float(found.mean()), day))
                dark.append((int(orbit), n, place.at[i], *darker))

result = {
    "version": method.spec.version, "learned_until": f"{learned_until:%Y-%m-%d}",
    "dry": {"judged": len(dry), "something_marked": sum(m > 0 for m, _ in dry),
            "more_than_1_percent": sum(m >= 0.01 for m, _ in dry),
            "more_than_5_percent": sum(m >= 0.05 for m, _ in dry),
            "worst": [f"{day}: {100 * m:.0f} %" for m, day in sorted(dry, reverse=True)[:3] if m]}}
RULES = {"too_dark_to_tell": 1, "only_as_dark_as_that": 0}    # the second without the year before
for rule, n in RULES.items() if dark else ():
    begins, years = 0, 0.0
    for site in {d[:2] for d in dark}:
        looks = sorted((d[2], d[3 + n]) for d in dark if d[:2] == site)
        begins += sum(now and not before for (_, before), (_, now) in
                      zip([(None, False), *looks], looks))
        years += (looks[-1][0] - looks[0][0]).days / 365.25
    result["dry"] |= {rule: sum(d[3 + n] for d in dark),
                      f"{rule}_begins_a_year_per_site": round(begins / max(years, .1), 2)}
for least, most in ((0.02, 0.2), (0.2, 0.35), (0.35, 0.5), (0.5, 1.01)):
    some = [w for w in wet if least <= w[0] < most]
    if some:
        result[f"{100 * least:.0f} to {min(100 * most, 100):.0f} percent under water"] = {
            "judged": len(some), "of_that_marked_percent": round(100 * float(np.mean(
                [w[1] for w in some]))),
            **{rule: sum(w[2][n] for w in some) for rule, n in RULES.items()}}
if any(w[2][1] for w in wet):
    result["too_dark_to_tell_on"] = {
        day: f"{sum(w[2][1] for w in wet if w[3] == day)} of {sum(w[3] == day for w in wet)}"
        for day in sorted({w[3] for w in wet})}
for least, most in ((0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 0.8), (0.8, 1.01)):
    some = np.array([c[1:5] for c in compared if least <= c[0] < most], float).sum(axis=0)
    if some.any():
        result[f"photographs, {100 * least:.0f} to {min(100 * most, 100):.0f} percent water "
               "around"] = {
            "new_water_ha": round(some[0] / HECTARE),
            "of_that_marked_percent": round(100 * some[1] / max(some[0], 1), 1),
            "dry_ha": round(some[2] / HECTARE),
            "of_that_marked_as_well_percent": round(100 * some[3] / max(some[2], 1), 2)}
# One square after the other, where at least half of it can be judged on the photograph.
seen = [(float(c[1] / (c[1] + c[3])), float(c[2] / max(c[1], 1)), float(c[4] / max(c[3], 1)),
         c[5]) for c in compared if c[1] + c[3] >= SITE ** 2 / 2]
for least, most in ((0, 0.05), (0.05, 0.2), (0.2, 0.5), (0.5, 1.01)):
    some = [s for s in seen if least <= s[0] < most]
    if some:
        result[f"squares with {100 * least:.0f} to {min(100 * most, 100):.0f} percent new water "
               "on the photograph"] = {
            "squares": len(some),
            "of_the_new_water_marked_percent": round(100 * float(np.mean([s[1] for s in some]))),
            "of_the_dry_ground_marked_percent": round(
                100 * float(np.mean([s[2] for s in some])), 1),
            "half_of_the_water_marked": sum(s[1] >= 0.5 for s in some),
            **{rule: sum(s[3][n] for s in some) for rule, n in RULES.items()},
            "one_or_the_other": sum(s[3][1] or s[1] >= 0.5 for s in some)}
for day, d in sorted({c[6:] for c in compared}):
    some = np.array([c[1:5] for c in compared if c[6:] == (day, d)], float).sum(axis=0)
    result[f"photograph of {d}, radar image of {day}"] = {
        "of_the_new_water_marked_percent": round(100 * some[1] / max(some[0], 1), 1),
        "of_what_is_marked_dry_percent": round(100 * some[3] / max(some[1] + some[3], 1), 1),
        "new_water_in_percent_of_what_can_be_seen": round(
            100 * some[0] / max(some[0] + some[2], 1), 1)}
if compared:
    result["radar_images_held_against_photographs"] = sorted({c[6] for c in compared})
places.write_result("floods.json", f"{args.tag} {args.name}", result)
print(args.tag, args.name, result)
