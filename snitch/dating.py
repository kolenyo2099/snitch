"""When a change really happened. Nobody may have been told until years later, if the site was
looked back at, or until weeks later, if the method needs several images to be sure.

Reads only."""
from __future__ import annotations
import json
from functools import lru_cache
from typing import NamedTuple

import numpy as np
from rasterio.errors import RasterioError, WindowError

from . import alerting, artifacts, db, pwtt
from .detectors import REGISTRY as DETECTORS
from .recipes import REGISTRY as RECIPES

#: Where less than this share of a change is to be seen, it is not there yet. Between this and
#: half of it, it is under way.
CLEARLY_NOT = 0.2


def dated(con, first) -> dict:
    """From the first alert of a change: ``after`` the last image that clearly did not show it,
    and ``by`` the first one since then that did. That can be years before anybody was told.
    ``after`` is None where no image shows the ground without the change. ``likely`` says that
    single images show it only faintly, and that all of them were weighed against each other."""
    spec = _spec(con, first["methodology_id"])
    found, likely = (None, None), False
    if spec:
        found = _by_echo(con, first) if spec.together_with_days else None
        likely = found is not None
        if not likely:
            found = _by_score(first, looks_before(con, first), spec.score_polarity)
    after, by = ({"t": r["sensed_at"], "run": r["uuid"]} if r else None for r in found)
    return {"after": after, "by": by or {"t": first["sensed_at"], "run": None}, "likely": likely}


def looks_before(con, alert) -> list:
    """The results that can tell whether the ground of an alert had changed before, the latest
    first. What radar shows from one side it may not show from the other, however long it has
    been there, so a method that uses every orbit is asked about the same one."""
    spec, side = _spec(con, alert["methodology_id"]), None
    if spec and spec.every_orbit:
        side = con.execute("SELECT o.relative_orbit FROM run JOIN observation o ON"
                           " o.id=run.target_observation_id WHERE run.id=?",
                           (alert["run_id"],)).fetchone()
    return _looks(con, alert, "run.sensed_at<:t ORDER BY run.sensed_at DESC",
                  side and side["relative_orbit"])


def _looks(con, alert, which: str, orbit: int | None = None) -> list:
    return con.execute(
        "SELECT run.uuid, run.sensed_at, run.kind, a.sha256, o.relative_orbit,"
        " json_extract(run.summary_json, '$.aux.echo_artifact_id') echo,"
        " json_extract(run.summary_json, '$.aux.weather') weather,"
        " json_extract(run.summary_json, '$.baseline_artifact_id') learned"
        " FROM run LEFT JOIN artifact a ON a.id=run.score_raster_id"
        " LEFT JOIN observation o ON o.id=run.target_observation_id"
        f" WHERE run.methodology_id=:m AND {db.judged_run()} AND {db.live_run()} AND"
        f" (:orbit IS NULL OR o.relative_orbit=:orbit) AND {which}",
        {"m": alert["methodology_id"], "t": alert["sensed_at"], "orbit": orbit}).fetchall()


def _spec(con, methodology_id: int):
    m = con.execute("SELECT recipe_id FROM project_methodology WHERE id=?",
                    (methodology_id,)).fetchone()
    recipe = RECIPES.get(m["recipe_id"] if m else None)
    return DETECTORS[recipe["detector"]].spec if recipe else None


# --- by the results ------------------------------------------------------------------------

def _by_score(first, looks: list, polarity: str) -> tuple:
    """Where every image is judged by itself, its result says whether it showed the change."""
    changed_at, by = float(alerting.strength(first["threshold"], polarity)), None
    for r in looks:
        try:
            shown = r["sha256"] and _shown(artifacts.path_for(r["sha256"]),
                                           first["geometry_geojson"], changed_at, polarity)
        except (RasterioError, WindowError):
            continue                    # deleted, or from before the site was drawn anew
        if shown is None:
            continue
        if shown < CLEARLY_NOT:
            return r, by
        if shown >= 0.5:
            by = r
    return None, by


@lru_cache(4096)
def _shown(path: str, ground: str, changed_at: float, polarity: str) -> float | None:
    """The share of some ground that stands above the threshold in a stored result. None if
    less than half of it could be seen. A result never changes, so each is read once."""
    score = _read(path, ground, (1,))[0]
    if not score.size or np.isfinite(score).mean() < 0.5:
        return None
    return float((alerting.strength(score, polarity) >= changed_at).mean())


def _read(path: str, ground: str, planes: tuple[int, ...]) -> np.ndarray:
    """What a stored raster holds about some ground: one row for every plane."""
    import rasterio
    from rasterio.features import geometry_mask, geometry_window
    from rasterio.transform import from_bounds
    from rasterio.warp import transform_geom
    with rasterio.open(path) as src:
        where = [transform_geom("EPSG:4326", src.crs, json.loads(ground), precision=-1)]
        window = geometry_window(src, where)
        # An event all over a large site is looked at from further away.
        every = max(1, round(max(window.height, window.width) / 500))
        shape = max(1, round(window.height / every)), max(1, round(window.width / every))
        values = src.read(planes, window=window, out_shape=(len(planes), *shape))
        at = from_bounds(*src.window_bounds(window), *shape[::-1])
    return values[:, geometry_mask(where, shape, at, invert=True)]


# --- by the images themselves --------------------------------------------------------------

#: A change that is fainter than this (the square of its distance from before, in usual spreads)
#: cannot be told from the noise of one image.
FAINT = 0.1


def _by_echo(con, first) -> tuple | None:
    """Where several images are judged together, a result shows a change only weeks after it
    happened. So the images are asked instead: how much of what those since the alert have in
    common did each one before it show? They are asked for the orbit that shows it best. None if
    they were not kept."""
    since = {}
    for r in _looks(con, first, "run.sensed_at>=:t ORDER BY run.sensed_at LIMIT 60"):
        if r["echo"] and len(since.setdefault(r["relative_orbit"], [])) < pwtt.WINDOWS[-1]:
            since[r["relative_orbit"]].append(r)
    if not since or min(r[0]["sensed_at"] for r in since.values()) != first["sensed_at"]:
        return None
    learned = con.execute("SELECT sha256, meta_json FROM artifact WHERE id=?",
                          (next(iter(since.values()))[0]["learned"],)).fetchone()

    def stored(rows):
        return tuple((artifacts.local_path(con, r["echo"]), r["weather"]) for r in rows)
    try:
        ground = _Ground(artifacts.path_for(learned["sha256"]),
                         tuple(json.loads(learned["meta_json"])["bands"]),
                         first["geometry_geojson"])
        clearest = max(since, key=lambda o: _strength(ground, o, stored(since[o])))
        looks = [r for r in _looks(con, first, "run.sensed_at<:t ORDER BY run.sensed_at DESC",
                                   clearest) if r["echo"]]
        turn = _turn(ground, clearest, stored(since[clearest]), stored(looks))
    except (RasterioError, WindowError):
        return None                     # deleted, or from before the site was drawn anew
    return tuple(None if i is None else looks[i] for i in turn)


class _Ground(NamedTuple):
    """Some ground, and the file that says what every orbit showed there before."""
    learned: str
    names: tuple[str, ...]
    outline: str


@lru_cache(512)
def _strength(ground: _Ground, orbit: int, since: tuple) -> float:
    return float(_in_common(_moved(ground, orbit, since))[1].mean())


@lru_cache(512)
def _turn(ground: _Ground, orbit: int, since: tuple, before: tuple) -> tuple:
    """Which of the images ``before``, newest first, is the last without a change and which the
    first with it. None for the second if that is the image of the alert."""
    images = _moved(ground, orbit, since)
    change, shown = _in_common(images), []
    if change[1].mean() < FAINT:
        return None, None
    for look in before:
        try:
            shown.append(_share(change, *_moved(ground, orbit, (look,))))
        except (RasterioError, WindowError):
            shown.append(np.nan)
        if _long_not(shown):
            break
    return turn(shown, _share(change, images[0]))


def _moved(ground: _Ground, orbit: int, looks: tuple) -> list[np.ndarray]:
    """For every image: how far the echo of this ground lies from before, both bands in a row."""
    import rasterio
    planes = [n for n, name in enumerate(ground.names, 1)
              if name.split(":")[0].endswith(f"@{orbit}")]
    held = {"coef": {}, "sigma": {}}
    for n, values in zip(planes, _read(ground.learned, ground.outline, tuple(planes))):
        name, part = ground.names[n - 1].split(":")
        held["sigma" if part == "sigma" else "coef"][name] = (
            values if part == "sigma" else values[None])
    before, out = pwtt.unpacked(held, orbit), []
    with rasterio.open(ground.learned) as src:
        grid = src.shape, src.transform
    for echo, weather in looks:
        with rasterio.open(echo) as src:
            if (src.shape, src.transform) != grid:
                raise WindowError("the site has been drawn anew since")
        image = pwtt.from_echo(_read(echo, ground.outline, (1, 2)))
        moved = pwtt.moved(before, image, np.isfinite(image["VV"]), json.loads(weather))
        out.append(np.concatenate([moved[b] for b in pwtt.BANDS]))
    return out


def _in_common(images: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """The change that these images agree on, and its square without what noise adds to that.
    One image varies by 1, because that is the unit."""
    seen = np.isfinite(images)
    n = np.maximum(seen.sum(0), 1)
    change = np.where(seen, images, 0).sum(0) / n
    return change, np.where(seen.any(0), change ** 2 - 1 / n, 0)


def _share(change: tuple, image: np.ndarray) -> float:
    """How much of a change is to be seen in one image: 0 for nothing of it and 1 for all, give
    or take the noise. NaN if less than half of the ground was in view."""
    seen = np.isfinite(image)
    if seen.mean() < 0.5:
        return np.nan
    return float((image * change[0])[seen].mean() / max(change[1][seen].mean(), FAINT / 2))


def _long_not(shown: list[float]) -> bool:
    """Eight images without the change, one after the other or as good as that: whatever older
    ones show is something else."""
    so_far = np.cumsum(np.nan_to_num(shown, nan=0.5) - 0.5)
    return so_far.max(initial=0) - so_far[-1] >= 4


def turn(shown: list[float], last: float) -> tuple[int | None, int | None]:
    """Where the images split best into those without a change and those with it. ``shown`` is
    how much of it each one before the alert had, newest first, and ``last`` the one of the
    alert. The more they differ among each other, the more it takes to be sure of one, and the
    longer the time between the two that are returned."""
    held = np.nan_to_num([last, *shown], nan=0.5)
    start = int(np.argmax(np.cumsum(held - 0.5)))       # the oldest one with it
    rest = np.concatenate([held[:start + 1] - 1, held[start + 1:start + 9]])
    spread = float(np.sqrt((rest ** 2).mean()))
    there, not_yet = min(0.5 + spread, 0.9), min(CLEARLY_NOT, 0.5 - spread)
    by = next((i for i in range(start, 0, -1) if held[i] >= there), 0)
    after = next((i for i in range(max(start, by) + 1, len(held)) if held[i] < not_yet), None)
    return after and after - 1, by - 1 if by else None
