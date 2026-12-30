"""Do the photo methods find what was cleared or burnt, and what do they mark where nothing was?

    python experiments/vegetation.py fetch NAME LON LAT DAY UNTIL [--km 5] [--metres 20]
    python experiments/vegetation.py try NAME [NAME ...]
    python experiments/vegetation.py table [--rules RULE ...] [--each]
    python experiments/vegetation.py outlines

``fetch`` reads the photographs of a square as Snitch does. What it looks like in clear weather is
learned from the two years before DAY, and from more if they show too little. What cloud hides is
left out, and images that show less than 70 % are too. ``try`` goes through the images from DAY on
as Snitch does, once for every rule in RULES: the photo methods as they are, "Vegetation loss" as it
was, and with one thing about it changed at a time. ``table`` shows what came of it, and
``outlines`` what it gains and costs to draw an outline further (README.md, section 15).

What was cleared of forest, and when, ``forest.py fetch`` has found out for its squares. After a
fire or a felling of known date it is the ground that had still lost half of its green when the
same season came round again."""
from __future__ import annotations

import argparse
import json
import time
import warnings
from collections import deque
from dataclasses import dataclass
from typing import Callable

import numpy as np
from scipy import ndimage

from forest import read, square_around
from places import DATA, NOTHING, RESULTS, moment, write_result
from snitch import adapters, alerting, clearsky, geo, masks, seasons
from snitch.detectors import REGISTRY as DETECTORS, index
from snitch.recipes import REGISTRY as RECIPES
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


#: The method itself. It is also asked what the ground is still missing a year later.
OWN = DETECTORS["harmonic_residual"]
HALF_A_HECTARE = 5000.0
#: When a fire or a felling was over, and the weeks a year later that show what stayed gone.
LOST = {"altadena": ("2025-01-12", "2025-11-15", "2026-02-20"),
        "landiras": ("2022-07-26", "2023-06-10", "2023-09-05"),
        "dadia": ("2023-09-08", "2024-07-15", "2024-09-20"),
        "gruenheide": ("2020-02-28", "2021-01-15", "2021-04-20"),
        "palisades": ("2025-01-12", "2025-11-15", "2026-02-20"),
        "jasper": ("2024-08-10", "2025-06-15", "2025-09-15"),
        "rhodes": ("2023-07-30", "2024-06-10", "2024-09-10")}


class Place:
    """The photographs of a square, the usual look of its ground, and what is known about it."""

    def __init__(self, name: str):
        z = np.load(FOLDER / f"{name}.npz")
        self.name, self.at, self.learned = name, z["at"], z["learned"]
        self.metres = int(z["metres"])
        self.bands = {b: np.where(z[b] == NOTHING, np.nan, z[b] / 2e3).astype("float32")
                      for b in BANDS}
        self.watch, self.shape = np.flatnonzero(~self.learned), self.bands["B04"].shape[1:]
        self.normal = self.learn(OWN)
        self.water = np.nanmedian(self.bands["B08"][self.learned], 0) < 0.05
        self.green = ~self.water & (self.normal["coef"]["NDVI"][0] > 0.3)
        self.trees = self.gone = None
        #: Ground that was cleared together, and the day from which a photograph shows it bare.
        self.clearings: list[tuple[np.ndarray, float]] = []
        known = DATA / "forest" / f"{name.split('_')[0]}.npz"
        if known.exists():
            self._forest(np.load(known))
        elif name in LOST:
            self.over, since, until = map(day_of, LOST[name])
            still = np.nanmedian([self.missing(i) for i in self.watch
                                  if since <= self.at[i] <= until], 0) >= 0.5
            self.gone, self.later = self.large(still & self.green, HALF_A_HECTARE), since

    def image(self, i: int) -> dict:
        return {b: v[i] for b, v in self.bands.items()}

    def learn(self, method) -> dict:
        return method.fit_baseline([(self.at[i], self.image(i))
                                    for i in np.flatnonzero(self.learned)], {})

    def missing(self, i: int) -> np.ndarray:
        """The share of its usual green that the ground does not show."""
        return -OWN.score(self.at[i], self.image(i), self.normal, {}).aux["_residuals"]["green"]

    def pixels(self, m2: float) -> int:
        return alerting.min_pixels(m2, self.metres ** 2)

    def large(self, ground: np.ndarray, m2: float) -> np.ndarray:
        return alerting.patches(ground, self.pixels(m2))[0] > 0

    @staticmethod
    def reaching(ground: np.ndarray, there: np.ndarray) -> np.ndarray:
        """The patches of this ground that have something of the other in them."""
        labels, n = ndimage.label(ground)
        has = np.zeros(n + 1, bool)
        has[np.unique(labels[there & ground])] = True
        return has[labels] & ground

    def around(self, ground: np.ndarray) -> np.ndarray:
        """With the 60 m next to it."""
        return ndimage.binary_dilation(ground, iterations=60 // self.metres)

    def _forest(self, z) -> None:
        """Clearings are ground side by side that went within the same 40 days."""
        step = self.metres // 10

        def here(a):
            a = a[::step, ::step]
            return np.pad(a, [(0, max(0, n - m)) for n, m in zip(self.shape, a.shape)],
                          "edge")[:self.shape[0], :self.shape[1]]
        forest, gone = here(z["forest"]), here(z["gone"]) + day_of("2022-01-01")
        self.trees, self.cleared = forest & ~self.around(np.isfinite(gone)), np.isfinite(gone)
        left = forest & (gone >= self.at[self.watch].min())
        while left.any():
            first = np.unravel_index(np.argmin(np.where(left, gone, np.inf)), self.shape)
            labels, _ = ndimage.label(left & (gone <= gone[first] + 40), np.ones((3, 3)))
            spot = labels == labels[first]
            left &= ~spot
            if spot.sum() >= self.pixels(HALF_A_HECTARE):
                self.clearings.append((spot, float(np.median(gone[spot]))))


# -- the rules -------------------------------------------------------------------------------------

@dataclass
class Rule:
    #: Goes through the images that are watched: the number of each, and its scores.
    scores: Callable
    recipe: str = "vegetation_loss_optical"
    threshold: float | None = None
    #: The outline of a patch goes on over all ground connected with it that still reaches this
    #: share of the threshold. That decides nothing about what is reported, only how large it is.
    lower: float = 1.0

    def setting(self, name: str) -> float:
        return RECIPES[self.recipe]["defaults"][name]


def snitch(recipe: str) -> Rule:
    """A method as it is."""
    method = DETECTORS[RECIPES[recipe]["detector"]]

    def scores(place):
        normal, params = place.learn(method), RECIPES[recipe]["defaults"]
        for i in place.watch:
            yield i, method.score(place.at[i], place.image(i), normal, params).score
    return Rule(scores, recipe)


def changed(threshold: float = 3.0, **constants) -> Rule:
    """"Vegetation loss" with other constants. Its ALL stands for the share of the green that has
    to be gone: the threshold divided by it."""
    method = type(OWN)()
    vars(method).update(constants)

    def scores(place):
        for i in place.watch:
            yield i, method.score(place.at[i], place.image(i), place.normal, {}).score
    return Rule(scores, threshold=threshold)


def either(place):
    """Whichever index lost more counts, and not the one that lost less."""
    alone = [changed(BARE={name: bare}) for name, bare in OWN.BARE.items()]
    for (i, one), (_, other) in zip(*(rule.scores(place) for rule in alone)):
        yield i, np.fmax(one, other)


def basis(days, waves: int, trend: bool = False) -> np.ndarray:
    turn = 2 * np.pi * np.atleast_1d(np.asarray(days, "float64")) / seasons.YEAR
    return np.stack([np.ones_like(turn), *[turn] * trend,
                     *(f(k * turn) for k in range(1, waves + 1) for f in (np.cos, np.sin))], 1)


def curves(X: np.ndarray, y: np.ndarray, keep: np.ndarray, hold: np.ndarray) -> np.ndarray:
    """One curve per pixel over the dates in ``keep``: terms, pixels."""
    left = np.einsum("ti,tj,tp->pij", X, X, keep.astype("float64"), optimize=True) + hold
    right = np.einsum("ti,tp->pi", X, np.where(keep, y, 0), optimize=True)
    return np.linalg.solve(left, right[..., None])[..., 0].T


def series(place, bands: tuple[str, str]) -> np.ndarray:
    return np.stack([index(place.image(i), *bands).ravel() for i in range(len(place.at))])


def former(place):
    """Version 1.1: a trend and two waves a year, by plain least squares. The score is how many
    usual spreads the ground lies below that, in whichever index fell further."""
    X, below = basis(place.at, 2, trend=True), []
    for bands in OWN.INDICES.values():
        y = series(place, bands)
        known = np.isfinite(y) & place.learned[:, None]
        off = y - X @ curves(X, y, known, 1e-9 * np.eye(X.shape[1]))
        inside = np.where(known, off, np.nan)
        spread = 1.4826 * np.nanmedian(np.abs(inside - np.nanmedian(inside, 0)), 0)
        below.append(-off / spread)
    for i in place.watch:
        yield i, np.fmax(*(z[i] for z in below)).reshape(place.shape)


def two_waves(place):
    """A curve that can follow two harvests a year, learned as carefully as Snitch's own."""
    X, usual, spread = basis(place.at, 2), {}, {}
    hold = np.diag([1e-6, 0.5, 0.5, 2.0, 2.0])
    for name, bands in OWN.INDICES.items():
        y = series(place, bands)
        known = keep = np.isfinite(y) & place.learned[:, None]
        for _ in range(3):
            usual[name] = X @ curves(X, y, keep, hold)
            off, dates = np.abs(y - usual[name]), keep.sum(0)
            spread[name] = (1.4826 * seasons.quantile(np.where(known, off, np.nan), 0.5)
                            * np.sqrt(dates / np.maximum(dates - 5, 1)))
            keep = known & (off <= 3 * spread[name] + 1e-6)
    nothing = np.zeros((2, *place.shape), "float32")
    sigma = {name: v.reshape(place.shape) for name, v in spread.items()}
    for i in place.watch:
        # A curve that never moves, at the height of this one on that day.
        coef = {name: np.stack([v[i].reshape(place.shape).astype("float32"), *nothing])
                for name, v in usual.items()}
        yield i, OWN.score(place.at[i], place.image(i),
                           {"coef": coef, "sigma": sigma, "n_obs": 99}, {}).score


RULES = {
    "version 1.1": Rule(former), "version 2.0": snitch("vegetation_loss_optical"),
    "outline to 0.7": Rule(snitch("vegetation_loss_optical").scores, lower=0.7),
    "one index is enough": Rule(either), "any share of the green": changed(ALL=1e9),
    "a fifth of the green": changed(ALL=15), "a third of the green": changed(ALL=9),
    "two spreads": changed(2.0, ALL=8), "four spreads": changed(4.0, ALL=16),
    "no weather": changed(WEATHER=0.0), "two waves a year": Rule(two_waves),
    **{RECIPES[r]["display_name"]: snitch(r) for r in (
        "general_change_optical", "burn_severity_optical", "water_extent_optical",
        "construction_optical")}}


# -- what came of it -------------------------------------------------------------------------------

def judge(place: Place, rule: Rule) -> dict:
    """What was found, how soon, and what was marked where nothing is known to have changed: per
    image, and as places that were new, and that were confirmed. ``years`` are years on 10 km2."""
    threshold = rule.threshold or rule.setting("threshold")
    smallest = rule.setting("min_mapping_unit_m2")
    in_a_row = rule.setting("consecutive_confirmations")
    everywhere = np.ones(place.shape, bool)
    ground = (place.trees if place.trees is not None else
              {"vegetation_loss_optical": place.green, "water_extent_optical": everywhere}.get(
                  rule.recipe, ~place.water))
    if place.gone is not None:
        ground = ground & ~place.around(place.gone)
    ever, sure, one, three = (np.zeros(place.shape, bool) for _ in range(4))
    streak, looks = (np.zeros(place.shape, int) for _ in range(2))
    share, places, opened, kept = [], [], 0, {}
    hits, within = ([[] for _ in place.clearings] for _ in range(2))
    inside, beyond, shown = 0, 0, np.zeros(place.shape, bool)
    spots = np.any([*(s for s, _ in place.clearings), np.zeros(place.shape, bool)], 0)
    edge = ndimage.binary_dilation(place.cleared) if place.clearings else spots

    def fresh(marked, before):
        labels, sizes = alerting.patches(marked & ground, place.pixels(smallest))
        return [labels == n for n in range(1, len(sizes) + 1) if not before[labels == n].any()]
    for i, score in rule.scores(place):
        seen = np.isfinite(score)
        marked = place.large(np.where(seen, score, -np.inf) >= threshold, smallest)
        outline = place.reaching(np.where(seen, score, -np.inf) >= rule.lower * threshold, marked)
        share.append((marked & ground).sum() / max(1, (seen & ground).sum()))
        opened += len(fresh(marked, ever))
        streak = np.where(seen, np.where(marked, streak + 1, 0), streak)
        certain = marked & (streak >= in_a_row)
        places += [(i, spot) for spot in fresh(certain, sure)]
        if place.gone is not None and place.over <= place.at[i] < place.later:
            looks += seen
            one |= marked & (looks == 1)
            three |= marked & (looks <= 3)
        ever, sure = ever | marked, sure | certain
        kept[i] = np.where(seen, score, np.nan).astype("float16")
        for (spot, when), hit, some in zip(place.clearings, hits, within):
            if place.at[i] >= when and seen[spot].mean() > 0.5:
                hit.append((marked & spot).sum() >= min(0.2 * spot.sum(),
                                                        place.pixels(HALF_A_HECTARE)))
                some.append((outline & spot).sum() / (seen & spot).sum())
        shown |= place.reaching(outline & ground, certain)
        reaches = place.reaching(outline, spots)
        inside, beyond = inside + (reaches & edge).sum(), beyond + (reaches & ~edge).sum()

    def still(i, spot) -> bool | None:
        """Whether it was still so in the same season a year later."""
        later = [n for n in place.watch if abs(place.at[n] - place.at[i] - 365) < 50
                 and np.isfinite(kept[n][spot]).mean() > 0.5]
        if not later:
            return None
        if rule.recipe != "vegetation_loss_optical":
            return np.median([np.nanmedian(kept[n][spot]) for n in later]) >= 0.7 * threshold
        now, then = (np.median([np.nanmedian(place.missing(n)[spot]) for n in some])
                     for some in ([i], later))
        return then >= max(0.1, now / 2)
    fate = [still(i, spot) for i, spot in places]
    outlined = [(spot.sum(), max(some[:3])) for (spot, _), some in zip(place.clearings, within)
                if some]
    hits = [h for h in hits if h]
    out = {"images": len(share), "learned": int(place.learned.sum()),
           "ground_ha": float(ground.sum() * place.metres ** 2 / 1e4),
           "years": float((place.at.max() - place.at[place.watch].min()) / 365.25
                          * ground.sum() * place.metres ** 2 / 1e7),
           "marked": float(np.mean(share)), "worst": float(np.max(share)),
           "opened": opened, "confirmed": len(places), "lasting": fate.count(True),
           "unknown": fate.count(None),
           "ever_confirmed": float((sure & ground).sum() / max(1, ground.sum())),
           # The same with all that lies inside the outlines of confirmed places.
           "ever_outlined": float(shown.sum() / max(1, ground.sum()))}
    if place.clearings:
        out["clearings"] = {"all": len(hits), "first": sum(h[0] for h in hits),
                            "three": sum(any(h[:3]) for h in hits), "ever": sum(map(any, hits)),
                            # Hectares, how much of them is outlined on the best of the first three
                            # images, and what those patches cover beyond the edge, for each inside.
                            "ha": sum(n for n, _ in outlined) * place.metres ** 2 / 1e4,
                            "outlined": (sum(n * x for n, x in outlined)
                                         / max(1, sum(n for n, _ in outlined))),
                            "beyond": beyond / max(1, inside)}
    if place.gone is not None:
        out["gone"] = {"ha": float(place.gone.sum() * place.metres ** 2 / 1e4),
                       **{k: float(v[place.gone].mean()) for k, v in (
                           ("first", one), ("three", three), ("ever", ever))}}
    return out


def attempt(names: list[str]) -> None:
    for name in names:
        began, place = time.time(), Place(name)
        write_result("vegetation.json", name, json.loads(json.dumps(
            {title: judge(place, rule) for title, rule in RULES.items()},
            default=lambda v: round(float(v), 6))))
        print(f"{name}: {len(place.watch)} images, {time.time() - began:.0f} s", flush=True)


#: The places, by what they stand for. Version 2.0 was chosen on all but the last two groups. Those
#: were set apart and first looked at when it was fixed (commit 881d4a3).
GROUPS = {
    "rain forest in Pará": "P1 P2 P3 P4 P5 P6",
    "other rain forest": "L1 M1 C1 K1 U1 U2",
    "dry forest": "G1 D2 V0 V1 V2",
    "forest that sheds leaves or needles": "hainich schwarzwald vindeln",
    "grass, scrub, olives": "sandhills serengeti cerrado creus padres jaen",
    "city, mangrove": "london sundarbans",
    "fields, tea, plantations": "boerde iowa kericho sabah",
    "after a fire or a felling": "altadena landiras dadia gruenheide",
    "fresh": "jaci R1 K2 smokies kruger punjab rioja moianes limerick nairobi gippsland almonds",
    "fresh, after a fire": "palisades jasper rhodes"}


def summary(got: list[dict]) -> str:
    """Several places in one line. Around a fire much is singed, so what is marked there says
    nothing about ground that did not change."""
    def mean(of: list[dict], key: str, weight: str) -> float:
        return sum(x[key] * x[weight] for x in of) / sum(x[weight] for x in of)

    def soon(some: list[dict], whole: str) -> str:
        return "/".join(f"{x:.0%}" for x in (
            sum(x[k] * (x[whole] if whole == "ha" else 1) for x in some) / sum(
                x[whole] for x in some) for k in ("first", "three", "ever")))
    out, burnt = [], [g["gone"] for g in got if "gone" in g]
    if burnt:
        return f"of {sum(x['ha'] for x in burnt):.0f} ha gone {soon(burnt, 'ha')}"
    if some := [g["clearings"] for g in got if "clearings" in g]:
        ha = sum(x["ha"] for x in some)
        inside, beyond = (sum(x[k] * x["ha"] for x in some) / ha for k in ("outlined", "beyond"))
        out = [f"of {sum(x['all'] for x in some)} clearings {soon(some, 'all')}, of {ha:.0f} ha "
               f"{inside:.0%} outlined and {beyond:.0%} beyond"]
    years = sum(g["years"] for g in got)
    new, sure, still, unknown = (sum(g[k] for g in got) / years
                                 for k in ("opened", "confirmed", "lasting", "unknown"))
    return " | ".join([
        *out, f"marked {mean(got, 'marked', 'ground_ha'):.2%}, at most "
        f"{max(g['worst'] for g in got):.0%}", f"a year on 10 km2: new {new:.1f}, confirmed "
        f"{sure:.1f} (still so a year later {still:.1f}, not known {unknown:.1f})",
        f"ever confirmed {mean(got, 'ever_confirmed', 'ground_ha'):.1%}, outlined "
        f"{mean(got, 'ever_outlined', 'ground_ha'):.1%}"])


def table(rules: list[str] | None, each: bool) -> None:
    known = json.loads((RESULTS / "vegetation.json").read_text())
    for title, names in GROUPS.items():
        names = [n for n in names.split() if n in known]
        for some in ([[n] for n in names] if each else [names] if names else []):
            print(f"\n{title}: {' '.join(some)}, learned from "
                  f"{min(known[n]['version 2.0']['learned'] for n in some)} images or more")
            for rule in rules or RULES:
                print(f"  {rule:24s}", summary([known[n][rule] for n in some]))


def outlines() -> None:
    """What is outlined more if an outline goes on: of the clearings, beyond their edges, and in
    confirmed places where nothing went. In hectares."""
    known = json.loads((RESULTS / "vegetation.json").read_text())

    def hectares(name: str, rule: str) -> np.ndarray:
        x = known[name][rule]
        inside = x["clearings"]["ha"] * x["clearings"]["outlined"]
        return np.array([inside, inside * x["clearings"]["beyond"],
                         x["ever_outlined"] * x["ground_ha"]])
    for names in ("P1 P2 P4 P5 P6 L1 M1 C1 K1 U1 U2 G1 K2 R1", "G1_10", "C1_10"):
        total = np.zeros(3)
        for name in names.split():
            old, new = (hectares(name, r) for r in ("version 2.0", "outline to 0.7"))
            total += new - old
            of = known[name]["version 2.0"]["clearings"]["ha"]
            print(f"  {name:6s} {of:5.0f} ha cleared, outlined {old[0]:5.0f} -> {new[0]:5.0f}, "
                  f"beyond the edge {old[1]:4.0f} -> {new[1]:4.0f}, for nothing {old[2]:4.0f} -> "
                  f"{new[2]:4.0f}")
        print(f"{names}: gained {total[0]:.0f} ha, wrong {total[1] + total[2]:.0f} ha\n")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    some = ap.add_subparsers(dest="what", required=True)
    one = some.add_parser("fetch")
    for text in ("name", "lon", "lat", "day", "until"):
        one.add_argument(text, type=float if text in ("lon", "lat") else str)
    one.add_argument("--km", type=float, default=5.0)
    one.add_argument("--metres", type=int, default=20)
    some.add_parser("try").add_argument("names", nargs="+")
    one = some.add_parser("table")
    one.add_argument("--rules", nargs="+", choices=list(RULES))
    one.add_argument("--each", action="store_true")
    some.add_parser("outlines")
    args = vars(ap.parse_args())
    {"fetch": fetch, "try": attempt, "table": table, "outlines": outlines}[
        args.pop("what")](**args)
