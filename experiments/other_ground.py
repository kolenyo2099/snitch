"""Does Snitch know a radar image that shows other ground by its picture?

    python experiments/other_ground.py search NAME...
    python experiments/other_ground.py try NAME...
    python experiments/other_ground.py table

From 29 May to 1 June 2026 the images of Sentinel-1D show ground 1.2 km away from the place that
they are filed under. NAME is a place from data/, or a square of forest from data/forest/.
``search`` looks for the ground of every image up to 1.5 km around. For ``try``, up to 40 images
of each orbit from after the change are shown to ``displaced`` in ``snitch/registration.py``, or
the last 18 where there are fewer: as they are, with the ground in the window that lies 1.2 km
further along the flight, and as if everything on the ground had become new since the last image,
for which they are held against another place. Only the second may be refused. The rule was chosen
by the windows in the middle. What it is worth shows in the corners."""
from __future__ import annotations

import json
import sys
import warnings
from collections import defaultdict
from functools import lru_cache

import numpy as np
from scipy import ndimage

import forest
from places import BANDS, NOTHING, RESULTS, Place, fault, write_result
from snitch import registration

warnings.filterwarnings("ignore")
IMAGES = 40
#: Where the ground lies that an image shows with that clock, in pixels down and to the right.
SOUTHBOUND, NORTHBOUND = (123, -27), (-121, -23)
#: A town, forest with fields in it, and farmland. One that is tried itself takes the others.
STRANGERS = ("bakhmut", "K1", "platte")


class View:
    """What one orbit sees of a place."""

    def __init__(self, name: str, orbit: int, echo, names, at, learned: int, lon: float):
        self.name, self.orbit, self.names, self.at = name, orbit, names, at
        self.right = [i for i in range(len(at)) if not self.fault(i)]
        self.learn = [i for i in self.right if i < learned][-30:]
        self.watch = range(learned, len(at))
        self.picture = lru_cache(12)(lambda i: registration.brightness(echo(i)))
        # They come by in the morning on their way south, and in the evening on their way north.
        self.way = SOUTHBOUND if (at[0].hour + at[0].minute / 60 + lon / 15) % 24 < 12 \
            else NORTHBOUND
        frame = registration.Frame()
        for i in self.learn:
            image = echo(i)
            registration.put_in_place(image, frame.usual)
            frame.add(image)
        self.usual = frame.usual

    def fault(self, i: int) -> bool:
        return fault(self.names[i], self.at[i])

    def before(self, i: int) -> list[np.ndarray]:
        return [self.picture(j) for j in [k for k in self.right if k < i][-registration.BEFORE:]]


def views(name: str):
    if (forest.FOLDER / f"{name}.npz").exists():
        z = np.load(forest.FOLDER / f"{name}.npz")
        stored, at = {b: z[b] for b in BANDS}, [forest.date_of(t) for t in z["at"]]
        lon = json.loads((RESULTS / "forest-squares.json").read_text())[name]["centre"][0]
        yield View(name, 0, lambda i: _linear(stored, i), [str(s) for s in z["by"]], at,
                   int((z["at"] < forest.START - 30).sum()), lon)
        return
    place = Place.load(name, faults=True)
    lon = place.area["coordinates"][0][0][0]
    for orbit in np.unique(place.orbit):
        mine = sorted(np.nonzero(place.orbit == orbit)[0], key=lambda i: place.at[i])
        at = [place.at[i] for i in mine]
        learned = min(sum(t < place.change for t in at), len(at) - 18)
        if learned >= 8:
            yield View(name, int(orbit), lambda i, mine=mine: {
                b: place.power(b, mine[i]) for b in BANDS}, [place.ids[i] for i in mine], at,
                learned, lon)


def _linear(stored: dict, i: int) -> dict:
    return {b: np.where(v[i] == NOTHING, np.nan, 10 ** (v[i].astype("float32") / 1000))
            for b, v in stored.items()}


def search(name: str) -> dict:
    """How far away the ground of an image lies: where it fits best, up to 1.5 km around, against
    the twelve images of its orbit that are nearest in time. Images that show less than half of
    the ground are left out."""
    fits, far = [], []
    for view in views(name):
        whole = {i: view.picture(i).copy() for i in range(len(view.at))}
        pictures = {i: _standing_out(p) for i, p in whole.items() if np.isfinite(p).mean() > 0.5}
        h, w = whole[0].shape
        rim, reach = np.outer(np.hanning(h), np.hanning(w)), min(150, h // 2 - 5, w // 2 - 5)
        for i, picture in pictures.items():
            near = sorted(pictures, key=lambda j: abs(view.at[j] - view.at[i]))[1:13]
            a, b = picture * rim, np.median([pictures[j] for j in near], axis=0) * rim
            fit = np.fft.irfft2(np.fft.rfft2(a) * np.conj(np.fft.rfft2(b)), (h, w))
            fit = np.roll(fit / max(np.sqrt((a ** 2).sum() * (b ** 2).sum()), 1e-9),
                          (reach, reach), (0, 1))[:2 * reach + 1, :2 * reach + 1]
            south, east = (int(n) - reach for n in np.unravel_index(np.argmax(fit), fit.shape))
            fits.append(float(fit[reach - 7:reach + 8, reach - 7:reach + 8].max()))
            if np.hypot(south, east) > 7:
                far.append([view.names[i][:3], f"{view.at[i]:%Y-%m-%d %H:%M}", 10 * south,
                            10 * east, round(float(fit.max()), 2), round(fits[-1], 2)])
    return {"images": len(fits), "fit_in_place": round(float(np.median(fits)), 2),
            "worst_percent": round(float(np.percentile(fits, 1)), 2), "further_than_70_m": far}


def _standing_out(picture: np.ndarray) -> np.ndarray:
    known = np.where(np.isfinite(picture), picture, np.nanmedian(picture))
    out = ndimage.gaussian_filter(known, 2.0) - ndimage.gaussian_filter(known, 20.0)
    return np.clip(out / (out.std() + 1e-9), -3, 3).astype("float32")


def windows(shape: tuple, way: tuple):
    """What to call a window, its side, its top left corner, and whether there is room for the
    ground 1.2 km further on."""
    for size, km in ((200, "2 km"), (350, "3.5 km")):
        room = [(max(w, 0), n - size + min(w, 0)) for n, w in zip(shape, way)]
        if any(least > most for least, most in room):
            continue
        yield f"{km}, middle", size, [(n - size) // 2 + w // 2 for n, w in zip(shape, way)], True
        if size == 200:
            for top in room[0]:
                for left in room[1]:
                    yield f"{km}, corners", size, (top, left), True
    yield "5 km", min(shape), (0, 0), False


def attempt(name: str, strangers: list[View]) -> dict:
    """How many images were refused, of how many, for every kind of window and image."""
    counts, faults = defaultdict(lambda: [0, 0]), []
    for view in views(name):
        some = {view.watch[int(n)] for n in np.linspace(0, len(view.watch) - 1, IMAGES)}
        for n, i in enumerate(sorted(some | {i for i in view.watch if view.fault(i)})):
            picture, before = view.picture(i), view.before(i)
            stranger = strangers[n % len(strangers)]
            for kind, size, (top, left), room in windows(picture.shape, view.way):
                def cut(whole, down=0, right=0):
                    return whole[top + down:top + down + size, left + right:left + right + size]

                def refused(shown, usual, last):
                    return registration.displaced(shown, cut(usual), lambda: [
                        registration.middle(cut(p)) for p in last])
                far = refused(cut(picture), view.usual, before)
                if view.fault(i):
                    faults.append([view.names[i][:3], f"{view.at[i]:%Y-%m-%d %H:%M}", kind,
                                   far and round(10 * far)])
                    continue
                counts[f"{kind}: as it is"][0] += far is not None
                counts[f"{kind}: as it is"][1] += 1
                if room:
                    down, right = view.way
                    far = refused(cut(picture, -down, -right), view.usual, before)
                    right_place = far is not None and bool(abs(far - np.hypot(down, right)) < 8)
                    counts[f"{kind}: moved"][0] += right_place
                    counts[f"{kind}: moved"][1] += 1
                if stranger.usual.shape[0] >= top + size and stranger.usual.shape[1] >= left + size:
                    last = stranger.before(stranger.watch[-1])
                    far = refused(cut(picture), stranger.usual, last)
                    counts[f"{kind}: all new"][0] += far is not None
                    counts[f"{kind}: all new"][1] += 1
    return {**dict(sorted(counts.items())), "wrong_clock": faults}


def table() -> None:
    known = json.loads((RESULTS / "other_ground.json").read_text())
    squares = {n for names in forest.GROUPS.values() for n in names}
    towns = [n for n in known if n not in squares]
    for what, names in (("Towns", towns), ("Forest", [n for n in known if n not in towns]),
                        ("All", list(known))):
        print(f"\n{what} ({len(names)} places)")
        total = defaultdict(lambda: np.zeros(2, int))
        for n in names:
            for kind, count in known[n].items():
                if kind != "wrong_clock":
                    total[kind] += count
        for kind, (refused, tried) in sorted(total.items()):
            print(f"  {kind:22s} refused {refused:5d} of {tried:5d}, "
                  f"{100 * refused / tried:6.2f} %")
    print("\nImages with the wrong clock, and how far away Snitch saw their ground:")
    for n, of in known.items():
        for satellite, at, kind, far in of["wrong_clock"]:
            print(f"  {n:10s} {satellite} {at} {kind:15s} {f'{far} m' if far else 'not seen'}")


if __name__ == "__main__":
    if sys.argv[1] == "table":
        table()
    elif sys.argv[1] == "search":
        for name in sys.argv[2:]:
            write_result("far_search.json", name, search(name))
            print(name, json.loads((RESULTS / "far_search.json").read_text())[name], flush=True)
    else:
        from_others = {n: next(views(n)) for n in STRANGERS}
        for name in sys.argv[2:]:
            result = attempt(name, [v for n, v in from_others.items() if n != name])
            write_result("other_ground.json", name, result)
            print(name, json.dumps(result), flush=True)
