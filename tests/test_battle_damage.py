"""R9 on Snitch's own feet: the published statistic, and what the pipeline makes of it.

The arithmetic is held against the formulas of the published program, written out here once
more the slow way. The rest runs against a town that two radar orbits look at."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from snitch import (
    adapters, baseline, dating, db, geo, landcover, pipeline, pwtt, scheduler, worker)
from snitch.adapters import SceneRef
from snitch.detectors import REGISTRY
from snitch.recipes import REGISTRY as RECIPES

RNG = np.random.default_rng(7)


# --- the statistic ----------------------------------------------------------

def test_the_speckle_filter_is_the_published_one():
    """Lee over 3 by 3 pixels, of which only those count that were seen."""
    power = RNG.gamma(4.4, 0.1 / 4.4, (9, 11)) * RNG.uniform(1, 5, (9, 11))
    power[4, 5] = np.nan
    power[0, 0] = 0.0
    out = pwtt.without_speckle(power)
    for y in range(9):
        for x in range(11):
            near = power[max(y - 1, 0):y + 2, max(x - 1, 0):x + 2]
            near = near[near > 0]
            if not power[y, x] > 0:
                assert np.isnan(out[y, x]), "a gap stays a gap"
                continue
            mean, spread = near.mean(), near.var()
            own = (spread - mean ** 2 / 5) / (1 + 1 / 5) / spread
            want = mean + min(max(own, 0), 1) * (power[y, x] - mean)
            assert out[y, x] == pytest.approx(np.log(want), abs=1e-5)


def _seen(n, shape=(6, 7), level=-2.0):
    return [{b: RNG.normal(level, 0.3, shape).astype("float32") for b in pwtt.BANDS}
            for _ in range(n)]


def test_one_new_image_against_those_before_is_the_published_t():
    images, new = _seen(9), _seen(1)[0]
    images[3]["VV"][2, 2] = np.nan              # not seen that day, in either channel
    before = pwtt.Before()
    for image in images:
        before.add(image)
    t = pwtt.compare(before, new)

    def published(y, x, band):
        a = np.array([i[band][y, x] for i in images if np.isfinite(i["VV"][y, x])])
        b = np.array([new[band][y, x]])
        pooled = ((len(a) - 1) * a.var() + (len(b) - 1) * b.var()) / (len(a) + len(b) - 2)
        return abs(b.mean() - a.mean()) / np.sqrt(pooled * (1 / len(a) + 1 / len(b)))
    for y in range(6):
        for x in range(7):
            assert t[y, x] == pytest.approx(max(published(y, x, b) for b in pwtt.BANDS),
                                            rel=1e-3)
    assert before.n[2, 2] == 8 and before.n[0, 0] == 9


def test_a_place_is_judged_together_with_its_surroundings():
    """Median of 3 by 3, then the mean of itself and its circles of 50, 100 and 150 m. Ground
    that does not count, and ground that was not seen, takes no part in the means."""
    t = RNG.exponential(1.0, (40, 45)).astype("float32")
    counts = RNG.random(t.shape) < 0.7
    t[20:23, 30:33] = np.nan
    out = pwtt.with_surroundings(t, counts, 10.0)
    known = np.where(np.isfinite(t), t, 0)
    padded = np.pad(known, 1, mode="edge")
    middle = np.array([[np.median(padded[y:y + 3, x:x + 3]) for x in range(45)]
                       for y in range(40)])
    use = counts & np.isfinite(t)
    gy, gx = np.mgrid[:40, :45]
    for y, x in [(0, 0), (12, 13), (19, 31), (39, 44), (25, 20)]:
        if not use[y, x]:
            assert np.isnan(out[y, x])
            continue
        away = np.hypot(gy - y, gx - x) * 10
        want = np.mean([middle[y, x], *(middle[use & (away <= r)].mean() for r in (50, 100, 150))])
        assert out[y, x] == pytest.approx(want, rel=1e-5)
    assert np.isnan(out[~use]).all() and np.isfinite(out[use]).all()


def test_what_was_learned_is_the_same_after_a_night_on_the_disk(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    from affine import Affine
    con = db.connect(str(tmp_path / "t.db"))
    known, new = {}, _seen(1)[0]
    for orbit, n in ((64, 14), (137, 20)):
        known[orbit] = pwtt.Before()
        for image in _seen(n, level=-orbit / 50):
            image["VH"][:3, 0] = np.nan if known[orbit].images < 5 else -2.0
            known[orbit].add(image)
    built = np.ones((6, 7), bool)
    built[0] = False
    id_ = baseline.save(con, pwtt.packed(known, built, 12), "EPSG:32636",
                        Affine(10, 0, 5e5, 0, -10, 3.5e6), [1], ("2021-01-01", "2021-12-31"),
                        "pwtt_damage", "2.0")
    stored = baseline.load(con, id_)
    assert pwtt.orbits(stored["meta"]["bands"]) == {64, 137}
    assert pwtt.unpacked(stored, 8) is None
    assert ((stored["coef"]["BUILT"][0] > 0.5) == built).all()
    for orbit, before in known.items():
        again = pwtt.unpacked(stored, orbit)
        a, b = pwtt.compare(before, new), pwtt.compare(again, new)
        assert again.images == before.images
        scarce = before.n < 12
        assert scarce.any() == (orbit == 64)
        assert np.isnan(b[scarce]).all(), "too few images of this ground to know it"
        assert np.allclose(a[~scarce], b[~scarce], rtol=1e-4)


@pytest.mark.parametrize("when, months, then", [
    ("2022-02-24", 12, "2021-02-24"), ("2024-03-31", 1, "2024-02-29"),
    ("2022-01-15", 2, "2021-11-15"), ("2022-12-31", 12, "2021-12-31"),
    ("2022-06-30", 1.5, "2022-05-15")])
def test_months_are_months_of_the_calendar(when, months, then):
    assert pwtt.minus_months(datetime.fromisoformat(when), months) \
        == datetime.fromisoformat(then)


# --- the arithmetic of several images --------------------------------------

def _before(rng, shape, n=30):
    before = pwtt.Before()
    for _ in range(n):
        before.add({b: rng.normal(-2, 0.3, shape).astype("float32") for b in pwtt.BANDS})
    return before


def _images(rng, before, n, by=0.0):
    """So many images after it, moved by so many usual spreads."""
    return [{b: (before.mean[b] + np.sqrt(before.variance(b)) * (
        by + rng.normal(0, 1, before.n.shape))).astype("float32") for b in pwtt.BANDS}
        for _ in range(n)]


def test_what_lasts_is_the_mean_of_the_last_images_of_every_orbit():
    """Written out for one square after the other, with one orbit that has fewer images, one
    that does not show all of the ground, and squares that are missing on some images."""
    rng, shape, metres = np.random.default_rng(5), (31, 34), 10.0
    counts = rng.random(shape) < 0.8
    sides = []
    for n, by in ((10, 0.8), (4, -1.5), (2, 9.0)):
        before = _before(rng, shape)
        if n == 4:
            before.n[:, :6] = 0
        images = _images(rng, before, n, by * (np.mgrid[:31, :34][1] > 20))
        for image in images[:2]:
            image["VV"][5:9, 5:9] = np.nan
        sides.append((before, images))
    out = pwtt.lasting([(b, iter(i)) for b, i in sides], counts, metres)

    def far(before, images, y, x):
        """One orbit and one square: the mean of these images in units of its own noise."""
        d = {b: [] for b in pwtt.BANDS}
        for image, off in images:
            here = {b: (image[b][y, x] - before.mean[b][y, x])
                    / np.sqrt(before.squares[b][y, x] / before.n[y, x]) for b in pwtt.BANDS}
            if before.n[y, x] and all(np.isfinite(v) for v in here.values()):
                for b, v in here.items():
                    d[b].append(np.clip(v - off[b], -3, 3))
        n = len(d["VV"])
        return None if n < 3 else max(abs(np.mean(v)) for v in d.values()) / np.sqrt(
            1 / n + 1 / before.n[y, x] + 0.18)

    def town(before, image):
        out = {}
        for b in pwtt.BANDS:
            with np.errstate(all="ignore"):
                d = ((image[b] - before.mean[b]) / np.sqrt(before.variance(b)))[
                    counts & (before.n > 0)]
            out[b] = np.clip(np.median(d[np.isfinite(d)]), -1, 1)
        return out
    known = [(b, [(i, town(b, i)) for i in images]) for b, images in sides]
    each = {k: np.full(shape, np.nan) for k in (3, 5, 8)}
    for k in each:
        for y, x in zip(*np.nonzero(counts)):
            t = [f for b, images in known if (f := far(b, images[:k], y, x)) is not None]
            if t:
                each[k][y, x] = np.mean(t)
    gy, gx = np.mgrid[:31, :34]
    for y, x in [(0, 0), (6, 6), (12, 3), (15, 28), (30, 33), (20, 20)]:
        near = np.hypot(gy - y, gx - x) * metres <= 150
        want = max(1.75 * np.nanmean(np.where(near, e, np.nan)) for e in each.values())
        assert out[y, x] == (pytest.approx(want, rel=1e-4) if counts[y, x]
                             else pytest.approx(np.nan, nan_ok=True)), (y, x)
    assert np.isnan(out[~counts]).all()


def test_neither_one_odd_image_nor_the_weather_can_mark_ground():
    """A town under water for a day, a file that arrived damaged, and a wet January. All three
    marked whole towns when these images were simply averaged."""
    rng, shape = np.random.default_rng(6), (60, 60)
    before, all_of_it = _before(rng, shape), np.ones(shape, bool)

    def marked(images):
        return (pwtt.lasting([(before, images)], all_of_it, 10.0) >= 3.3).mean()
    calm = _images(rng, before, 8)
    odd, = _images(rng, before, 1, by=40 * (rng.random(shape) < 0.5))
    assert marked(calm) == 0 and marked([odd, *calm[1:]]) == 0
    assert marked([odd, *calm[1:3]]) == 0, "not even among three"
    wet = _images(rng, before, 8, by=0.95)
    assert marked(wet) == 0
    wet = pwtt.lasting([(before, wet)], all_of_it, 10.0)
    assert np.allclose(wet.mean(), pwtt.lasting([(before, calm)], all_of_it, 10.0).mean(),
                       rtol=0.1), "it is taken off"
    destroyed = _images(rng, before, 3, by=3.0)
    assert marked(destroyed) == 1, "a site that was razed as a whole is not taken for weather"


def test_shelling_too_weak_for_one_image_shows_in_several():
    rng, shape = np.random.default_rng(7), (80, 80)
    before, counts = _before(rng, shape), np.ones(shape, bool)
    pattern = np.zeros(shape)
    pattern[20:60, 20:60] = rng.normal(0, 1.4, (40, 40))        # up here and down there
    images = _images(rng, before, 8, pattern)
    one = pwtt.with_surroundings(pwtt.compare(before, images[0]), counts, 10.0)
    several = pwtt.lasting([(before, images)], counts, 10.0)
    assert (one >= 3.3).mean() == 0
    assert (several[33:47, 33:47] >= 3.3).all() and (several[:12] >= 3.3).sum() == 0
    assert pwtt.lasting([(before, images[:2])], counts, 10.0) is None, "two are not enough"
    other = _before(rng, shape)
    assert pwtt.lasting([(before, images[:2]), (other, _images(rng, other, 1))], counts,
                        10.0) is None, "nor three from different sides"


def test_an_image_is_kept_to_a_twentieth_of_a_decibel(tmp_path, monkeypatch):
    from affine import Affine
    from snitch import artifacts
    import rasterio
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    con, rng = db.connect(str(tmp_path / "t.db")), np.random.default_rng(8)
    image = {b: rng.normal(-3, 1, (50, 60)).astype("float32") for b in pwtt.BANDS}
    counts = rng.random((50, 60)) < 0.9
    image["VV"][3, 3] = np.nan
    id_ = artifacts.put_cog(con, pwtt.echo(image, counts), "EPSG:32636",
                            Affine(10, 0, 5e5, 0, -10, 3.5e6), nodata=pwtt.NOTHING)
    with rasterio.open(artifacts.local_path(con, id_)) as src:
        assert src.dtypes == ("int16", "int16") and src.nodata == pwtt.NOTHING
        back = pwtt.from_echo(src.read())
    for b in pwtt.BANDS:
        use = counts & np.isfinite(image[b])
        assert np.isnan(back[b][~use]).all()
        assert np.abs(back[b] - image[b])[use].max() <= 0.0501 / pwtt.DB


# --- the detector ----------------------------------------------------------

def _echo(shape, texture, decibels=0.0):
    speckle = RNG.gamma(4.4, 1 / 4.4, shape)
    return (texture * speckle * 10 ** (np.asarray(decibels) / 10)).astype("float32")


@pytest.fixture(scope="module")
def learned():
    """Thirty images from orbit 64 and fifteen from 137, of a town of 80 by 80 pixels whose
    first rows are fields."""
    shape, built = (80, 80), np.ones((80, 80), bool)
    built[:15] = False
    known, texture = {}, {}
    for orbit, n in ((64, 30), (137, 15)):
        texture[orbit] = RNG.lognormal(-2, 1.2, shape)
        known[orbit] = pwtt.Before()
        for _ in range(n):
            known[orbit].add({b: pwtt.without_speckle(_echo(shape, texture[orbit]))
                              for b in pwtt.BANDS})
    return pwtt.packed(known, built, 12), texture


def _judge(learned, orbit, change=0.0, seen_from=None):
    base, texture = learned
    image = {b: _echo((80, 80), texture[seen_from or orbit], change) for b in pwtt.BANDS}
    return REGISTRY["pwtt_damage"].score(0.0, image, base, {"_orbit": orbit})


def test_destroyed_streets_stand_out_and_the_rest_of_the_town_does_not(learned):
    change = np.zeros((80, 80))
    change[40:52, 40:52] = 6.0
    change[2:12, 40:52] = 6.0           # a field that somebody ploughed
    for orbit in (64, 137):
        r = _judge(learned, orbit, change)
        hit = np.nan_to_num(r.score) >= 3.3
        assert hit[42:50, 42:50].all()
        assert hit[:, :30].mean() == 0
        assert not r.valid[:15].any(), "only what was built up is judged"
        moved = r.aux["_residuals"]["vh_town_db"][40:52, 40:52]
        assert np.nanmedian(moved) == pytest.approx(6.0, abs=0.7)


def test_an_image_from_another_side_would_look_like_destruction(learned):
    """Which is why no orbit is ever compared with another."""
    assert (_judge(learned, 64).score[20:] >= 3.3).mean() < 0.01
    assert (_judge(learned, 64, seen_from=137).score[20:] >= 3.3).mean() > 0.1
    with pytest.raises(ValueError, match="from orbit 8 before the fighting"):
        REGISTRY["pwtt_damage"].score(0.0, {}, learned[0], {"_orbit": 8})


@pytest.mark.parametrize("everywhere, said", [(0.3, None), (2.5, "2.5 dB more"),
                                              (-2.5, "2.5 dB less")])
def test_a_town_that_changed_as_a_whole_is_a_reason_for_doubt(learned, everywhere, said):
    r = _judge(learned, 64, everywhere)
    assert bool(r.notes) == bool(said)
    assert r.aux["scene_shift_db"]["vv"] == pytest.approx(everywhere, abs=0.15)
    if said:
        assert said in r.notes[0] and "some days later tells" in r.notes[0]


def test_few_images_from_before_are_a_reason_for_doubt(learned):
    assert "only 15 images" in _judge(learned, 137).notes[0]


# --- the pipeline ------------------------------------------------------------

AOI = {"type": "Polygon", "coordinates": [[[34.45, 31.5], [34.459, 31.5], [34.459, 31.508],
                                           [34.45, 31.508], [34.45, 31.5]]]}
WAR = 20            #: days ago
HIT = 17


class Radar:
    """The archive of radar images. Every orbit sees the town in its own way: 64 and 137 as a
    whole, 100 only its western half, and 8 has come by for just two months."""
    name = "planetary"

    def __init__(self):
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        #: orbit: (days since it came by last, how far back it goes)
        self.orbits = {64: (2, 900), 137: (7, 900), 100: (4, 900), 8: (5, 80)}
        self.destroyed = self.now - timedelta(days=HIT)
        self.broken, self.read, self.hidden = False, [], set()
        self.unreadable = set()             #: names of images that cannot be had just now
        self.spoil = lambda scene, bands: None
        self.lies_off = lambda scene: 0     #: so many pixels further down than the others

    def health(self):
        return {"adapter": self.name, "ok": True}

    def search(self, aoi, start, end, collection=None, limit=500, max_cloud=90.0):
        out = []
        for orbit, (last, back) in self.orbits.items():
            for days in range(last, back, 12):
                at = self.now - timedelta(days=days)
                if start <= at <= end:
                    out.append(self._scene(orbit, at))
        return out

    def _scene(self, orbit, at):
        east = 34.4545 if orbit == 100 else 35.0
        name = f"S1_{orbit}_{at:%Y%m%d}"
        return SceneRef(
            scene_id=name, platform="sentinel-1a", datetime=at.isoformat(),
            collection="sentinel-1-rtc", adapter=self.name, relative_orbit=orbit,
            pass_direction="ASCENDING" if orbit % 2 else "DESCENDING", source_uri="x",
            item={"id": name, "collection": "sentinel-1-rtc", "assets": {}, "links": [],
                  "geometry": {"type": "Polygon", "coordinates": [[
                      [34, 31], [east, 31], [east, 32], [34, 32], [34, 31]]]},
                  "properties": {"datetime": at.isoformat(), "platform": "sentinel-1a",
                                 "sat:relative_orbit": orbit, "sat:orbit_state":
                                     "ascending" if orbit % 2 else "descending"}})

    def load(self, scene, aoi, bands, resolution, target_crs, buffer_px):
        if self.broken or scene.scene_id in self.unreadable:
            raise ConnectionError("the archive hung up")
        self.read.append(scene.scene_id)
        transform, height, width = adapters.analysis_grid(aoi, target_crs, resolution,
                                                          buffer_px)
        texture = np.random.default_rng(scene.relative_orbit).lognormal(-2, 1.2,
                                                                        (height, width))
        # The same speckle whatever the time is, or a test would fail once a week.
        rng = np.random.default_rng([scene.relative_orbit, (self.now - scene.at).days])
        out = {b: texture * rng.gamma(4.4, 1 / 4.4, (height, width)) for b in bands}
        if scene.at >= self.destroyed:
            for site in map(_inner, out.values()):
                site[40:56, 40:56] *= 4
        if scene.scene_id in self.hidden:           # half of it was never sent to the ground
            for plane in out.values():
                plane[:, : width // 2] = np.nan
        self.spoil(scene, {b: _inner(v) for b, v in out.items()})
        beyond = np.random.default_rng(1000 + scene.relative_orbit).lognormal(-2, 1.2,
                                                                              (200, width))
        return {**{b: moved_down(v, self.lies_off(scene), beyond) for b, v in out.items()},
                "_crs": target_crs,
                "_transform": transform, "_resolution_m": resolution}


def moved_down(plane, by, beyond):
    """The image if it lies so many pixels further down, and shows what is beyond its edge."""
    whole = np.concatenate([plane, beyond]).astype("float32")
    return np.roll(whole, by, 0)[:len(plane)]


def _inner(plane):
    """The site, without the ground around it that an image is read with so that it can be put
    in its place."""
    _, *site = adapters.analysis_grid(AOI, geo.utm_crs(AOI), 10.0, pwtt.REACH_PX)
    return plane[tuple(slice((n - m) // 2, (n + m) // 2) for n, m in zip(plane.shape, site))]


@pytest.fixture
def town(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    from snitch import config, photographs
    config.config.cache_clear()
    radar = Radar()
    monkeypatch.setattr(adapters, "first_healthy", lambda prefs, sensor=None: radar)
    monkeypatch.setattr(adapters, "get_adapter", lambda name: radar)
    monkeypatch.setattr(photographs, "queue", lambda *a, **k: None)
    radar.built = lambda shape: np.ones(shape, bool)
    radar.mapped = []

    def built_up(crs, transform, shape, year):
        radar.mapped.append(year)
        built = np.zeros(shape, bool)
        _inner(built)[:] = radar.built(_inner(built).shape)
        return built, year
    monkeypatch.setattr(landcover, "built_up", built_up)
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    con = db.connect()
    worker._load_handlers()
    yield con, radar
    con.close()


def _site(con, radar, recipe="battle_damage_radar", version=None, **params):
    now, r = db.now(), RECIPES[recipe]
    params = {**r["defaults"], "war_start":
              (radar.now - timedelta(days=WAR)).date().isoformat(), **params}
    pid = con.execute(
        "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,recipe_id,"
        "recipe_version,params_json,adapter_preference,schedule_cron,status,created_at,"
        "updated_at) VALUES (?,'Town',?,?,?,?,?,?,'[\"planetary\"]','0 3 * * *','active',?,?)",
        (db.new_uuid(), json.dumps(AOI), geo.area_km2(AOI), geo.utm_crs(AOI), recipe,
         version or r["version"], json.dumps(params), now, now)).lastrowid
    return db.ensure_methodologies(con, pid)[0]


def _watch(con, m):
    scheduler.check_now(con, m["project_id"])
    for _ in range(60):
        if not worker.run_one(con):
            break
    failed = [r["last_error"] for r in con.execute("SELECT * FROM job WHERE status='failed'")]
    assert not failed, failed
    return db.methodology(con, m["project_id"], m["id"])


def _problems(con):
    return {(d["code"], d["severity"]): d["message"] for d in con.execute(
        "SELECT * FROM diagnostic WHERE resolved_at IS NULL")}


def _night(con, m):
    """A check, and everything that follows from it, tried as often as it takes."""
    scheduler.check_now(con, m["project_id"])
    return _work(con, m)


def _work(con, m):
    for _ in range(300):
        con.execute("UPDATE job SET available_at=? WHERE status='queued' AND kind!='notify'",
                    (db.now(),))
        if not worker.run_one(con):
            return db.methodology(con, m["project_id"], m["id"])
    raise AssertionError("the queue never emptied")


def _later(radar, monkeypatch, cycles=1):
    """Every orbit has come by again."""
    radar.now += timedelta(days=12 * cycles)
    radar.orbits = {o: (last, back + 12 * cycles) for o, (last, back) in radar.orbits.items()}
    monkeypatch.setattr(pipeline, "_now", lambda: radar.now)


def _day(radar, ago):
    return (radar.now - timedelta(days=ago)).date().isoformat()


def _change(client, con, m, **params):
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    r = client.patch(f"/api/v1/projects/{uuid}/methodologies/{m['id']}", json={"params": params})
    assert r.status_code == 200, r.text
    return r.json()


def _known(con, m):
    """The orbits that a site knows from before the fighting."""
    return pwtt.orbits((baseline.meta(con, m["baseline_artifact_id"])
                        or {"bands": ()})["bands"])


def _counting(con):
    """The results that count, oldest first."""
    return con.execute(f"SELECT * FROM run WHERE status!='failed' AND {db.live_run()}"
                       " ORDER BY sensed_at").fetchall()


def _went_by(con):
    """Which start of the fighting each of them went by, and what it was compared with."""
    return {(json.loads(r["params_json"])["war_start"],
             json.loads(r["summary_json"])["baseline_artifact_id"]) for r in _counting(con)}


def test_destruction_is_seen_in_the_first_image_and_confirmed_from_another_side(town):
    con, radar = town
    m = _watch(con, _site(con, radar))
    learned = {r["sensed_at"]: r["scene_id"] for r in con.execute(
        "SELECT o.* FROM artifact a, json_each(a.meta_json, '$.observation_ids') j"
        " JOIN observation o ON o.id=j.value WHERE a.id=?", (m["baseline_artifact_id"],))}
    war = radar.now - timedelta(days=WAR)
    assert {name.split("_")[1] for name in learned.values()} == {"64", "137"}, \
        "one of them has too few images from before, one sees half of the town"
    began = datetime(war.year, war.month, war.day, tzinfo=timezone(timedelta(hours=34.45 / 15)))
    assert pwtt.minus_months(began, 12) <= datetime.fromisoformat(min(learned))
    assert datetime.fromisoformat(max(learned)) < began, "by the clocks of that place"
    assert not any("_8_" in x or "_100_" in x for x in radar.read), "nor was that read"
    assert set(radar.mapped) == {war.year - 1}

    runs = con.execute("SELECT * FROM run ORDER BY sensed_at").fetchall()
    assert [(r["scene_id"].split("_")[1], r["status"]) for r in runs] == [
        ("137", "ok"), ("64", "ok"), ("137", "ok"), ("64", "ok")]
    assert min(r["sensed_at"] for r in runs) > war.isoformat(), \
        "what was taken before shows the town as it was"
    assert {r["compute_backend"] for r in runs} == {"local"}
    alerts = con.execute("SELECT alert.*, run.sensed_at at FROM alert JOIN run ON"
                         " run.id=run_id ORDER BY alert.id").fetchall()
    assert [(a["at"], a["confidence"]) for a in alerts] == [
        (runs[1]["sensed_at"], "provisional"), (runs[2]["sensed_at"], "confirmed")]
    text = alerts[1]["explanation_text"]
    assert "images from before the fighting, taken from the same angle between" in text
    assert "The radar echo rose by" in text and "Destruction can do either" in text
    assert "So can building work" in text and "this alone is no proof" in text
    area = geo.area_km2(json.loads(alerts[1]["geometry_geojson"])) * 1e6
    assert 16_000 < area < 60_000, "160 by 160 m, and some of what is next to it"
    before, after = (_picture(con, alerts[1], k) for k in ("before", "after"))
    assert before["taken"] < radar.destroyed.isoformat()[:10] < after["taken"]


def test_an_alert_says_what_confirms_it(town):
    con, radar = town
    _watch(con, _site(con, radar))
    first, second = [r["explanation_text"] for r in con.execute("SELECT * FROM alert ORDER BY"
                                                                " sensed_at")]
    assert first.startswith("First sighting. It takes 2 images at least 3 days apart to confirm "
                            "it.")
    assert second.startswith("Seen again on images at least 3 days apart, so this change is now "
                             "confirmed.")


def test_an_alert_and_its_image_agree_on_what_it_was_compared_with(town, client):
    """The page counted the images of every orbit, the alert those of its own."""
    con, radar = town
    _watch(con, _site(con, radar))
    for a in con.execute("SELECT alert.*, run.uuid run, run.scene_id scene FROM alert"
                         " JOIN run ON run.id=run_id").fetchall():
        with_ = client.get(f"/api/v1/runs/{a['run']}").json()["learned_from"]
        assert (f"with {with_['n']} images from before the fighting, taken from the same angle "
                f"between {with_['first'][:10]} and {with_['last'][:10]}."
                in a["explanation_text"])
        sides = {r["scene_id"].split("_")[1] for r in con.execute(
            "SELECT o.scene_id FROM run, json_each(run.reference_observation_ids) j"
            " JOIN observation o ON o.id=j.value WHERE run.uuid=?", (a["run"],))}
        assert sides == {a["scene"].split("_")[1]}


def test_an_image_shows_where_the_ground_differs_with_or_without_an_alert(town, client):
    """The last image raised no alert, because the destruction was known by then. It is still
    there, and the page of that image said how large it is but not where."""
    con, radar = town
    _watch(con, _site(con, radar))
    runs = con.execute("SELECT * FROM run ORDER BY sensed_at").fetchall()
    assert not con.execute("SELECT 1 FROM alert WHERE run_id=?", (runs[3]["id"],)).fetchone()
    got = [client.get(f"/api/v1/runs/{r['uuid']}/changed").json() for r in runs]
    assert [g["run"] for g in got] == [r["uuid"] for r in runs]
    assert got[0]["geometry"] is None, "before the destruction"
    for r, g in list(zip(runs, got))[1:]:
        assert geo.area_km2(g["geometry"]) * 1e6 == pytest.approx(
            json.loads(r["summary_json"])["changed_area_m2"], rel=0.02)
    # Patches too small to report are no part of it.
    con.execute("UPDATE run SET params_json=json_set(params_json,'$.min_mapping_unit_m2',1e6)")
    assert not client.get(f"/api/v1/runs/{runs[3]['uuid']}/changed").json()["geometry"][
        "coordinates"]
    # What was judged by an earlier version has a page as well.
    con.execute("UPDATE run SET summary_json=json_remove(summary_json,'$.threshold')")
    assert client.get(f"/api/v1/runs/{runs[3]['uuid']}/changed").json()["geometry"] is None


def _picture(con, alert, name):
    row = con.execute("SELECT meta_json FROM artifact WHERE id=?",
                      (alert[f"{name}_chip_id"],)).fetchone()
    return json.loads(row["meta_json"])


def test_the_picture_from_before_was_taken_from_the_same_side(town, monkeypatch):
    """Radar draws a street differently from every side. Beside each other, two such pictures
    would make every town look destroyed."""
    from snitch import pipeline
    con, radar = town
    drawn, render = [], pipeline._before_frame

    def frame(con, project, recipe, bands, mid, base, before, like, recent):
        del radar.read[:]
        found = render(con, project, recipe, bands, mid, base, before, like, recent)
        drawn.append((like.scene.relative_orbit, radar.read[-1] if radar.read else None))
        return found
    monkeypatch.setattr(pipeline, "_before_frame", frame)
    _watch(con, _site(con, radar))
    assert [d[0] for d in drawn] == [64, 137]
    assert all(name.startswith(f"S1_{orbit}_") for orbit, name in drawn)


def test_a_site_is_never_blind_because_one_orbit_stopped(town):
    """It goes on with the other. Only when none of those it knows is left is that said, and
    then by its own name: another radar method of the site may still see everything."""
    con, radar = town
    m = _watch(con, _site(con, radar))
    radar.orbits[64] = (400, 900)
    _watch(con, m)
    assert not any(code == "ORBIT_MISMATCH" for code, _ in _problems(con))
    radar.orbits[137] = (400, 900)
    _watch(con, m)
    said = con.execute("SELECT * FROM diagnostic WHERE code='ORBIT_MISMATCH'").fetchone()
    assert said["severity"] == "error" and json.loads(said["detail_json"])["key"] == "battle_damage_radar"
    assert "on orbit 64 or 137" in said["message"] and "8, 100" in said["message"]
    assert "longer reference period" in json.loads(said["detail_json"])["remedy"]


def test_a_town_that_radar_has_not_seen_is_not_told_to_try_radar(town):
    from snitch import pipeline, status
    con, radar = town
    radar.orbits = {64: (25, 900)}
    _watch(con, _site(con, radar))
    assert "ACQUISITION_OVERDUE" not in {code for code, _ in _problems(con)}, \
        "it comes by every 12 days, and has left out one visit"
    con.execute("DELETE FROM observation WHERE sensed_at>?",
                ((radar.now - timedelta(days=30)).isoformat(),))
    pipeline._check_overdue(con, con.execute("SELECT * FROM project").fetchone(),
                            RECIPES["battle_damage_radar"])
    overdue, = [g for g in status.problems(con) if g["code"] == "ACQUISITION_OVERDUE"]
    assert "37 days ago. One is expected about every 12 days" in overdue["message"]
    assert "the weather is not the cause" in overdue["remedy"]


def test_a_place_without_buildings_is_not_watched_for_battle_damage(town):
    con, radar = town
    radar.built = lambda shape: np.zeros(shape, bool)
    m = _watch(con, _site(con, radar))
    assert m["baseline_error"].startswith("No ground of this site was built up in")
    assert len(radar.read) <= 4, "a year of images need not be read to find that out"
    assert ("BASELINE_TOO_SHORT", "error") in _problems(con)
    before = len(radar.read)
    _watch(con, m)
    assert len(radar.read) == before, "nor every night again"


def test_what_could_be_seen_is_a_share_of_what_is_judged(town):
    """An alert said that all of the site could be seen, and nine tenths were fields that
    this method never looks at."""
    con, radar = town

    def middle(shape):
        built = np.zeros(shape, bool)
        built[25:75, 25:75] = True
        return built
    radar.built = middle
    radar.hidden = {f"S1_64_{radar.now - timedelta(days=2):%Y%m%d}"}
    _watch(con, _site(con, radar))
    texts = [a["explanation_text"] for a in con.execute("SELECT * FROM alert")]
    assert texts and all(" of the ground this method judges could be seen that day." in t
                         and "of the site could be seen" not in t for t in texts)
    left_out, = con.execute("SELECT summary_json FROM run WHERE status='skipped'")
    assert "60% of the ground this method judges was visible" in left_out["summary_json"]


def test_a_site_that_is_mostly_fields_says_what_is_watched(town):
    con, radar = town

    def corner(shape):
        built = np.zeros(shape, bool)
        built[30:65, 30:65] = True
        return built
    radar.built = corner
    m = _watch(con, _site(con, radar))
    said = _problems(con)
    assert "only watched on 1" in said["AREA_EXCLUDED", "info"]
    alert = con.execute("SELECT * FROM alert WHERE confidence='confirmed'").fetchone()
    assert alert, "the destroyed streets lie in the part that is"
    assert alert["severity"] == "high", "a fifth of the ground that counts"
    assert "of the ground that is watched" in alert["severity_basis"]
    summary = json.loads(con.execute("SELECT summary_json FROM run ORDER BY id DESC").fetchone()
                         ["summary_json"])
    assert summary["valid_fraction"] == 1.0, "fields are no clouds"
    assert summary["mask_summary"]["built_up"] > 0 and m["baseline_artifact_id"]


@pytest.mark.parametrize("wrong, right, reason", [
    ({"min_scenes_per_orbit": 90}, {"min_scenes_per_orbit": 12}, "at most 3"),
    ({"war_start": "2014-01-01"}, None, "there is no radar image of this site")])
def test_a_corrected_setting_is_tried_at_once_and_not_next_week(town, client, wrong, right,
                                                               reason):
    con, radar = town
    m = _site(con, radar, **wrong)
    war = json.loads(m["params_json"])["war_start"]
    m = _watch(con, m)
    assert reason in m["baseline_error"] and "needs at least" in m["baseline_error"]
    assert not m["baseline_artifact_id"]
    right = right or {"war_start": (radar.now - timedelta(days=WAR)).date().isoformat()}
    assert war or right
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    r = client.patch(f"/api/v1/projects/{uuid}/methodologies/{m['id']}",
                     json={"params": right})
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "learning" and not _problems(con)
    for _ in range(40):
        if not worker.run_one(con):
            break
    assert db.methodology(con, m["project_id"], m["id"])["baseline_artifact_id"]
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 2


def test_a_setting_corrected_while_it_was_learning_counts(town, monkeypatch):
    """The attempt with the wrong one ends in "too few images", and that is no news."""
    from snitch import pipeline
    con, radar = town
    m = _site(con, radar, min_scenes_per_orbit=90)
    fit = pipeline._fit_baseline

    def slowly(*a, **k):
        out = fit(*a, **k)
        pipeline._set_params(con, m["id"], {"min_scenes_per_orbit": 12})
        return out
    monkeypatch.setattr(pipeline, "_fit_baseline", slowly)
    m = _watch(con, m)
    assert m["baseline_artifact_id"] and not m["baseline_error"] and not _problems(con)


def test_another_start_of_the_fighting_is_another_town_to_compare_with(town, client):
    con, radar = town
    m = _watch(con, _site(con, radar, war_start=(radar.now - timedelta(days=300)).date()
                          .isoformat()))
    first = m["baseline_end"]
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    later = (radar.now - timedelta(days=100)).date().isoformat()
    r = client.patch(f"/api/v1/projects/{uuid}/methodologies/{m['id']}",
                     json={"params": {"war_start": later}})
    assert r.json()["relearning"]
    for _ in range(40):
        if not worker.run_one(con):
            break
    m = db.methodology(con, m["project_id"], m["id"])
    assert first < m["baseline_end"] < later
    kept = con.execute("SELECT params_json, supersedes_run_id s FROM run ORDER BY id DESC"
                       ).fetchone()
    assert json.loads(kept["params_json"])["war_start"] == later and kept["s"]


@pytest.mark.parametrize("asked", ["", "years=3&"], ids=["since it began", "three years"])
def test_looking_back_goes_to_the_start_of_the_fighting_and_opens_nothing(town, client, asked):
    con, radar = town
    m = _watch(con, _site(con, radar, war_start=(radar.now - timedelta(days=200)).date()
                          .isoformat()))
    events = con.execute("SELECT COUNT(*) n FROM incident").fetchone()["n"]
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    client.post(f"/api/v1/projects/{uuid}/backtest?{asked}methodology={m['id']}")
    read = len(radar.read)
    for _ in range(40):
        if not worker.run_one(con):
            break
    looked = con.execute("SELECT * FROM run WHERE kind='backtest'").fetchall()
    assert len(looked) > 20 and {r["status"] for r in looked} == {"ok"}
    assert min(r["sensed_at"] for r in looked) > (radar.now - timedelta(days=201)).isoformat()
    assert len(radar.read) - read < 2 * len(looked), "the time before is known already"
    assert con.execute("SELECT COUNT(*) n FROM incident").fetchone()["n"] == events


def test_looking_back_dates_destruction_by_the_side_that_sees_it(town, client, monkeypatch):
    """Bakhmut, watched since December 2026. An image from the other side did not show what had
    been destroyed in 2023, and the page said that it had happened between that image and the
    next one."""
    from snitch import photographs, status
    con, radar = town
    radar.orbits = {64: (7, 900), 137: (2, 900)}
    began, radar.destroyed = radar.now - timedelta(days=160), radar.now + timedelta(days=1)

    def one_side(scene, bands):
        if scene.relative_orbit == 64 and scene.at >= began:
            for band in bands.values():
                band[40:56, 40:56] *= 4
    radar.spoil = one_side
    m = _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    event = con.execute("SELECT * FROM incident").fetchone()
    first = con.execute("SELECT * FROM alert ORDER BY id").fetchone()
    from_the_other_side = con.execute("SELECT * FROM run WHERE scene_id LIKE '%_137_%'"
                                      " ORDER BY sensed_at").fetchone()
    assert from_the_other_side["sensed_at"] < event["opened_at"] == first["sensed_at"]

    def happened():
        said = status.event(con, event["id"])["happened"]
        assert said["likely"]
        return said["after"] and said["after"]["t"][:10], said["by"]["t"][:10], said["by"]["run"]

    def photographed_before():
        return photographs._last_normal(con, first).date().isoformat()
    after, by, run = happened()
    assert (after, by) == (None, _day(radar, 127)) and run, "as far back as the first check went"
    assert photographed_before() < _day(radar, 300), "it may have happened on the first day"
    asked = []
    monkeypatch.setattr(photographs, "queue", lambda con, site: asked.append(site))
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    client.post(f"/api/v1/projects/{uuid}/backtest?methodology={m['id']}")
    _work(con, m)
    after, by, run = happened()
    assert (after, by) == (_day(radar, 163), _day(radar, 151)) and run
    assert photographed_before() == after and asked, "so another photograph is needed"


def test_the_map_is_of_the_year_before_the_fighting(town):
    """In the east 1 January begins while it is still December in Greenwich, and what counted was
    the map of another year before."""
    con, radar = town
    scheduler.check_now(con, _site(con, radar, war_start=f"{radar.now.year}-01-01")["project_id"])
    while not radar.mapped:
        assert worker.run_one(con)
    assert set(radar.mapped) == {radar.now.year - 1}


def _shelled(radar, began, strength=2.8, where=np.s_[25:65, 25:65]):
    """A part of the town is hit house by house: the echo goes up here and down there, by about
    as much as one image differs from the next anyway."""
    def hit(scene, bands):
        rng = np.random.default_rng(1000 + scene.relative_orbit)
        for band in bands.values():
            some = rng.normal(0, strength, band[where].shape)
            if scene.at >= began:
                band[where] *= 10 ** (some / 10)
    radar.destroyed, radar.spoil = radar.now + timedelta(days=1), hit


def test_no_image_shows_shelling_by_itself(town, monkeypatch):
    """Bakhmut again: at the end of the battle 1% of the town was marked."""
    con, radar = town
    _shelled(radar, radar.now - timedelta(days=60))
    monkeypatch.setattr(pipeline, "_echoes", lambda *a: {})
    _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    assert not con.execute("SELECT 1 FROM incident").fetchone()


def test_shelling_is_found_and_dated(town):
    from snitch import status
    con, radar = town
    _shelled(radar, radar.now - timedelta(days=60))
    _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    event, = con.execute("SELECT * FROM incident").fetchall()
    first, *_ = alerts = con.execute("SELECT alert.*, run.kind FROM alert JOIN run ON"
                                     " run.id=run_id ORDER BY sensed_at").fetchall()
    assert first["sensed_at"][:10] == _day(radar, 26), "the first image it was watched on"
    assert {a["kind"] for a in alerts} == {"forward"}
    assert geo.area_km2(json.loads(alerts[-1]["geometry_geojson"])) > 0.05, "of 16 hectares"
    assert "In some spots the radar echo rose, in others it fell." in first["explanation_text"]
    assert ("Also the average of this image and the 15 before it, since "
            f"{_day(radar, 115)}, because weaker damage only shows in several images together."
            in first["explanation_text"])
    said = status.event(con, event["id"])["happened"]
    assert said["likely"] and said["by"]["run"]
    after, by = (datetime.fromisoformat(said[k]["t"]) for k in ("after", "by"))
    assert after < radar.now - timedelta(days=60) <= by, "whichever orbit shows it best"
    assert by - after == timedelta(days=12), "and that one alone"
    # What is kept for that goes when the site goes, and not before.
    from snitch import artifacts
    artifacts.gc(con)
    assert all(artifacts.read(con, json.loads(r["summary_json"])["aux"]["echo_artifact_id"])
               for r in _counting(con))


def test_the_first_check_looks_further_back_and_tells_nobody(town, monkeypatch):
    """An image is judged together with those before it. The first ones would have had none."""
    con, radar = town
    radar.destroyed = radar.now - timedelta(days=80)
    m = _watch(con, _site(con, radar, war_start=_day(radar, 110)))
    runs = con.execute("SELECT * FROM run ORDER BY id").fetchall()
    ago = [(radar.now - datetime.fromisoformat(r["sensed_at"])).days for r in runs]
    assert ago == sorted(ago, reverse=True) and 98 < ago[0] <= 110
    assert {k for a, k in zip(ago, (r["kind"] for r in runs)) if a > 30} == {"backtest"}
    assert {k for a, k in zip(ago, (r["kind"] for r in runs)) if a <= 30} == {"forward"}
    told = con.execute("SELECT MIN(sensed_at) t FROM alert").fetchone()["t"]
    assert (radar.now - datetime.fromisoformat(told)).days <= 30
    _later(radar, monkeypatch)
    _night(con, m)
    new = con.execute("SELECT kind FROM run WHERE id>?", (runs[-1]["id"],)).fetchall()
    assert [r["kind"] for r in new] == ["forward"] * 2, "once is enough"


@pytest.mark.parametrize("updated", [False, True])
def test_images_judged_together_are_asked_for_until_they_are_there(town, monkeypatch, updated):
    """The archive was away for an hour, just when they were to be read. Without them shelling
    was noticed four weeks later."""
    con, radar = town
    if updated:
        m, det = _watched_by_version_2(con, radar, monkeypatch)
        _later(radar, monkeypatch)
    else:
        _shelled(radar, radar.now - timedelta(days=60))
        radar.destroyed = radar.now + timedelta(days=400)
        m = _site(con, radar, war_start=_day(radar, 300))
    learned = pipeline._go_by

    def then_it_hangs_up(*a):
        learned(*a)
        radar.broken = True
    with monkeypatch.context() as outage:
        outage.setattr(pipeline, "_go_by", then_it_hangs_up)
        m = _night(con, m)

    def company(status):
        return {r["scene_id"] for r in con.execute(
            "SELECT scene_id FROM run WHERE kind='backtest' AND status=?", (status,))}
    missing = company("failed")
    assert len(missing) > 10 and not company("ok")

    radar.broken = False
    con.execute("DELETE FROM job")
    db.enqueue(con, "poll", {"project_id": m["project_id"], "scheduled": True}, m["project_id"])
    m = _work(con, m)
    assert company("ok") == missing, "the next check on the schedule has them all"
    _later(radar, monkeypatch)
    _night(con, m)
    last = json.loads(_counting(con)[-1]["summary_json"])["aux"]["together_with"]
    assert last["images"] == 15
    n = len(company("ok"))
    _later(radar, monkeypatch)
    _night(con, m)
    assert len(company("ok")) == n, "once is enough"


def _watched_by_version_2(con, radar, monkeypatch):
    """A shelled town, and what it had on record before the update: nothing that a new image
    could be judged together with."""
    _shelled(radar, radar.now - timedelta(days=60))
    radar.destroyed = radar.now + timedelta(days=400)       # nothing else happens
    det = REGISTRY["pwtt_damage"]
    with monkeypatch.context() as before:
        before.setattr(type(det), "spec", replace(det.spec, version="2.0", together_with_days=0))
        before.setattr(pipeline, "_echoes", lambda *a: {})
        m = _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    con.execute("UPDATE run SET summary_json=json_remove(summary_json,"
                " '$.aux.echo_artifact_id')")
    return m, det


def test_after_an_update_the_images_before_are_read_again(town, client, monkeypatch):
    """A site in Bakhmut went from version 2 to 3, and shelling would not have been seen for
    another three months."""
    from snitch import status
    con, radar = town
    m, det = _watched_by_version_2(con, radar, monkeypatch)
    old = [r["id"] for r in _counting(con)]
    assert len(old) == 5 and not con.execute("SELECT 1 FROM incident").fetchone()
    _later(radar, monkeypatch)
    m = _night(con, m)
    company = con.execute("SELECT * FROM run WHERE kind='backtest' ORDER BY id").fetchall()
    ago = [(radar.now - datetime.fromisoformat(r["sensed_at"])).days for r in company]
    assert ago == sorted(ago, reverse=True) and 118 < ago[0] <= 130 and ago[-1] == 14
    assert {r["detector_version"] for r in company} == {det.spec.version}

    # They are company, and take the place of nothing that monitoring found.
    counting = _counting(con)
    assert [r["id"] for r in counting if r["detector_version"] == "2.0"] == old
    new = [r for r in counting if r["kind"] == "forward" and r["id"] not in old]
    assert [(radar.now - datetime.fromisoformat(r["sensed_at"])).days for r in new] == [7, 2]
    again = next(r for r in company if r["scene_id"] in {x["scene_id"] for x in counting
                                                         if x["id"] in old})
    page = client.get(f"/api/v1/runs/{again['uuid']}").json()
    assert page["replaced_by"] in {r["uuid"] for r in counting if r["id"] in old}
    assert client.get(f"/api/v1/runs/{page['replaced_by']}").json()["replaced_by"] is None

    # So the first new image says what lasts, and the images before it say since when.
    event, = con.execute("SELECT * FROM incident").fetchall()
    first = con.execute("SELECT * FROM alert ORDER BY sensed_at").fetchone()
    assert first["run_id"] == new[0]["id"] and first["confidence"] == "confirmed"
    assert "Also the average of this image and the 15 before it" in first["explanation_text"]
    assert "METHOD_UPDATED" in json.loads(first["caveats_json"])
    assert "may have been there for longer" in first["explanation_text"]

    began = radar.now - timedelta(days=72)
    for _ in range(2):
        said = status.event(con, event["id"])["happened"]
        after, by = (datetime.fromisoformat(said[side]["t"]) for side in ("after", "by"))
        assert said["likely"] and after < began <= by and (by - after).days == 12
        _later(radar, monkeypatch)
        _night(con, m)
    n = con.execute("SELECT COUNT(*) n FROM run WHERE kind='backtest'").fetchone()["n"]
    assert n == len(company), "once is enough"


def test_looking_back_right_after_an_update_leaves_no_gap(town, client, monkeypatch):
    """It leaves out what monitoring has judged, so those images were still missing."""
    con, radar = town
    m, det = _watched_by_version_2(con, radar, monkeypatch)
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    client.post(f"/api/v1/projects/{uuid}/backtest?methodology={m['id']}")
    _work(con, m)

    def by_now():
        return {r["scene_id"] for r in con.execute(
            "SELECT scene_id FROM run WHERE detector_version=? AND status='ok'",
            (det.spec.version,))}
    watched = {r["scene_id"] for r in _counting(con) if r["kind"] == "forward"}
    assert len(by_now()) > 20 and len(watched) == 5 and not watched & by_now()
    _later(radar, monkeypatch)
    _night(con, m)
    assert watched < by_now()
    first = con.execute("SELECT * FROM alert ORDER BY sensed_at").fetchone()
    assert (f"Also the average of this image and the 15 before it, since {_day(radar, 98)}"
            in first["explanation_text"])


def test_what_is_judged_together(town, monkeypatch):
    """At most eight images of an orbit, none older than a hundred days, none from before the
    fighting, and none of an orbit that has not come by for a month."""
    con, radar = town
    m = _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    last = _counting(con)[-1]
    p = con.execute("SELECT * FROM project").fetchone()
    scene = radar._scene(64, radar.now - timedelta(days=2))
    transform, shape = _grid_of(con, last)
    war = pipeline._day_there(AOI, _day(radar, 300))

    def held(scene=scene, war=war, transform=transform, shape=shape):
        found = pipeline._echoes(con, REGISTRY["pwtt_damage"], m["id"], scene, war, transform,
                                 shape)
        return {o: [(radar.now - at).days for at, _ in images] for o, images in found.items()}
    assert held() == {64: list(range(14, 98, 12)), 137: list(range(7, 102, 12))}
    assert held(war=radar.now - timedelta(days=40)) == {64: [14, 26, 38], 137: [7, 19, 31]}
    assert held(shape=(shape[0] + 1, shape[1])) == {}, "from before the site was drawn anew"
    assert held(transform=transform * type(transform).translation(1, 0)) == {}
    late = radar._scene(137, radar.now + timedelta(days=5))
    assert set(held(late)) == {64, 137}
    con.execute("UPDATE run SET status='skipped' WHERE sensed_at>?",
                ((radar.now - timedelta(days=30)).isoformat(),))
    assert held(late) == {} and p, "31 and 38 days ago are too long for both"


@pytest.mark.parametrize("last, shown, after, by", [
    (1.0, [0.0, 0.1, 0.0, 0.0], 0, None),
    (1.0, [1.0, 0.9, 1.1, 0.0, 0.1, 0.0], 3, 2),
    (1.0, [1.0, 0.1, 1.0, 0.9, 0.0, 0.1, 0.0, 0.0], 4, 3),          # one odd image in between
    (1.0, [1.0, 0.7, 0.4, 0.3, 0.1, 0.0, 0.0, 0.0], 4, 1),          # it grew for weeks
    (1.0, [1.0, 1.0, 1.0], None, 2),                                # on every image there is
    (1.0, [], None, None),
    (0.6, [0.9, float("nan"), 0.0, 0.0, 0.0, 0.0], 2, 0),           # not in view that day
], ids=["new", "weeks ago", "odd image", "grew", "always", "no image", "not in view"])
def test_the_images_split_into_those_without_it_and_those_with_it(last, shown, after, by):
    from snitch import dating
    assert dating.turn(shown, last) == (after, by)


def test_the_more_the_images_differ_the_longer_the_time_that_is_named():
    from snitch import dating
    calm = [1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    restless = [1.4, 0.5, 0.7, 0.3, -0.4, 0.4, -0.3, 0.2, -0.4]
    (a, b), (c, d) = (dating.turn(s, 1.0) for s in (calm, restless))
    assert (a, b) == (3, 2) and c > a and d < b


def test_older_images_are_not_asked_once_the_change_is_clearly_gone():
    from snitch import dating
    assert not dating._long_not([1.0, 1.0] + [0.0] * 7)
    assert dating._long_not([1.0, 1.0] + [0.0] * 8)


def test_looking_back_over_a_large_area_says_how_long_it_takes(town, client, monkeypatch):
    from snitch import api
    con, radar = town
    m = _site(con, radar, war_start=(radar.now - timedelta(days=365 * 4)).date().isoformat())
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    monkeypatch.setattr(api, "SLOW_KM2", 100.0)
    monkeypatch.setattr(adapters, "frame_km2", lambda aoi: 1800.0)
    said = [client.post(f"/api/v1/projects/{uuid}/backtest?{years}methodology={m['id']}")
            .json()["warning"] for years in ("", "years=1&")]
    assert "is 1,800 km²" in said[0] and "about 8 hours" in said[0] and "2 hours" in said[1]


def test_a_long_war_can_be_looked_back_on_as_a_whole(town, client, monkeypatch):
    """However long ago it began. With a number of years one had to do the sum, and five was
    the most that the page offered."""
    con, radar = town
    m = _watch(con, _site(con, radar))
    began = (radar.now - timedelta(days=365 * 9)).date()
    con.execute("UPDATE project_methodology SET params_json=json_set(params_json,"
                "'$.war_start',?)", (began.isoformat(),))
    asked = []
    monkeypatch.setattr(pipeline, "_backtest_baseline",
                        lambda *a: asked.append(a[-1].date().isoformat()) or (None, "enough"))
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    for years in ("", "years=2&"):
        assert client.post(f"/api/v1/projects/{uuid}/backtest?{years}methodology={m['id']}"
                           ).status_code == 202
        while worker.run_one(con):
            pass
    # That day began at 21:42 the evening before in Greenwich.
    assert asked == [(began - timedelta(days=1)).isoformat(),
                     (radar.now - timedelta(days=730)).date().isoformat()]


def test_an_orbit_whose_images_turn_out_useless_is_left_out(town):
    """The catalogue does not say that half of an image is empty. What counts is how many
    showed the town."""
    con, radar = town
    war = radar.now - timedelta(days=WAR)
    scenes = [s for s in radar.search(AOI, war - timedelta(days=365), war)
              if s.relative_orbit == 64]
    radar.hidden = {s.scene_id for s in scenes[::2]}
    m = _watch(con, _site(con, radar))
    assert len(scenes) > 24 and _known(con, m) == {64, 137}
    con.execute("DELETE FROM job")
    radar.hidden = {s.scene_id for s in scenes[5:]}
    out = pipeline.fit_baseline(con, None, {"project_id": m["project_id"],
                                            "methodology_id": m["id"]})
    assert out["fitted"]
    assert _known(con, db.methodology(con, m["project_id"], m["id"])) == {137}


def _before_the_war(radar, orbit):
    war = radar.now - timedelta(days=WAR)
    return [s.scene_id for s in radar.search(AOI, war - timedelta(days=366), war)
            if s.relative_orbit == orbit]


def test_an_orbit_is_not_given_up_because_two_images_could_not_be_read(town, monkeypatch):
    """One that is left out sees nothing any more, and that would have been for good."""
    con, radar = town
    radar.orbits = {64: (2, 900), 137: (7, 180)}
    few = _before_the_war(radar, 137)
    assert len(few) == 13, "it needs twelve"
    radar.unreadable = set(few[:2])
    m = _site(con, radar)
    scheduler.check_now(con, m["project_id"])
    while worker.run_one(con):
        pass
    m = db.methodology(con, m["project_id"], m["id"])
    assert not m["baseline_artifact_id"], "it is worth another try, minutes later"
    assert not _problems(con)

    m = _work(con, m)               # but not for ever: the other orbit can see something
    assert _known(con, m) == {64}
    said = _problems(con)["BASELINE_TOO_SHORT", "warning"]
    assert said.startswith("2 radar images from before the fighting could not be read.")
    assert "does not know yet how this site looked from orbit 137" in said
    first = m["baseline_artifact_id"]
    assert _night(con, m)["baseline_artifact_id"] == first, "not again every night"

    # A week later it is tried again, once: nobody reads a year of images three times over
    # when the site is being watched.
    def tried():
        last = con.execute("SELECT * FROM job WHERE kind='baseline' ORDER BY id DESC").fetchone()
        return last["id"], last["status"], last["attempts"]
    before, *_ = tried()
    _later(radar, monkeypatch)
    m = _night(con, m)
    assert _known(con, m) == {64} and tried()[0] > before and tried()[1:] == ("done", 1)

    # Now the archive has lost others. What is known is not given up for that.
    had = m["baseline_artifact_id"]
    _later(radar, monkeypatch)
    radar.unreadable = set(_before_the_war(radar, 64))
    m = _night(con, m)
    assert m["baseline_artifact_id"] == had and tried()[1:] == ("done", 1)
    assert "orbit 137" in _problems(con)["BASELINE_TOO_SHORT", "warning"]

    _later(radar, monkeypatch)
    radar.unreadable = set()
    m = _night(con, m)
    assert _known(con, m) == {64, 137} and not _problems(con)
    _night(con, m)                  # and from now on it is watched from both sides again
    assert {r["scene_id"].split("_")[1] for r in _counting(con)[-2:]} == {"64", "137"}


def test_an_orbit_learned_after_an_event_does_not_close_its_page(town, monkeypatch, client):
    """It is asked about the images since then, but knows nothing of the time before."""
    con, radar = town
    radar.orbits = {64: (2, 900), 137: (7, 180)}
    radar.unreadable = set(_before_the_war(radar, 137)[:2])
    m = _work(con, _night(con, _site(con, radar)))
    assert _known(con, m) == {64}
    first = con.execute("SELECT * FROM alert ORDER BY id").fetchone()
    said = dating.dated(con, first)
    assert said["likely"] and said["by"]

    radar.unreadable = set()
    for _ in range(2):
        _later(radar, monkeypatch)
        m = _night(con, m)
    assert _known(con, m) == {64, 137}
    assert {r["scene_id"].split("_")[1] for r in _counting(con)} == {"64", "137"}
    assert dating.dated(con, first) == said
    assert client.get(f"/api/v1/alerts/{first['uuid']}").status_code == 200


def test_an_orbit_that_knows_too_little_of_the_town_is_not_used(town):
    """Every image shows three quarters of it, and every time another part is missing. No
    place has been seen twelve times, so none of its images could be compared with anything."""
    con, radar = town
    radar.orbits = {64: (2, 900), 137: (7, 180)}

    def strip(scene, bands):
        if scene.relative_orbit == 137:
            for b in ("VV", "VH"):
                w = bands[b].shape[1]
                n = (radar.now - scene.at).days // 12 % 5
                bands[b][:, w * n // 5:w * (n + 1) // 5] = np.nan
    radar.spoil = strip
    m = _watch(con, _site(con, radar))
    assert _known(con, m) == {64} and not _problems(con)
    assert {r["scene_id"].split("_")[1] for r in _counting(con)} == {"64"}


def test_ground_that_nothing_is_known_about_is_not_called_unchanged(town):
    """A quarter of the town is missing on two of three images from before the fighting, and
    there the houses were destroyed. "Nothing differed from normal" would be a lie."""
    con, radar = town
    radar.orbits = {64: (2, 900)}
    war = radar.now - timedelta(days=WAR)

    def gap(scene, bands):
        if scene.at < war and (radar.now - scene.at).days // 12 % 3:
            for b in ("VV", "VH"):
                w = bands[b].shape[1]
                bands[b][:, int(w * 0.42):int(w * 0.66)] = np.nan
    radar.spoil = gap
    _watch(con, _site(con, radar))
    seen = json.loads(_counting(con)[-1]["summary_json"])
    unknown = seen["mask_summary"]["reference"]
    assert unknown > 1000 and seen["changed_area_m2"] < 5000
    assert seen["valid_fraction"] == pytest.approx(0.72, abs=0.05)
    assert seen["valid_pixels"] + unknown == pytest.approx(
        seen["valid_pixels"] / seen["valid_fraction"], rel=0.01)


def test_an_image_without_anything_to_compare_with_says_why(town):
    """The same, for an orbit that was dropped when the date was corrected."""
    con, radar = town
    radar.orbits = {64: (2, 1400), 137: (7, 520)}
    radar.destroyed = radar.now - timedelta(days=300)
    m = _watch(con, _site(con, radar, war_start=_day(radar, 200)))
    assert _known(con, m) == {64, 137}
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 0, \
        "the ruins are what everything is compared with"
    db.enqueue(con, "reanalyse", {"project_id": m["project_id"], "methodology_id": m["id"],
                                  "relearn": True}, m["project_id"])
    pipeline._set_params(con, m["id"], {"war_start": _day(radar, 400)})
    m = _work(con, m)
    assert _known(con, m) == {64}
    by_orbit = {}
    for r in _counting(con):
        by_orbit.setdefault(r["scene_id"].split("_")[1], []).append(r)
    assert {r["status"] for r in by_orbit["64"]} == {"ok"}
    assert {r["status"] for r in by_orbit["137"]} == {"skipped"}, "not: nothing has changed"
    assert json.loads(by_orbit["137"][0]["summary_json"])["no_alert_reason_text"] == (
        "Not scored: 0% of the site could be compared with enough images from before the "
        "fighting, taken from the same angle, and this method needs at least 70%.")
    event, = con.execute("SELECT * FROM incident WHERE state='open'").fetchall()
    assert con.execute("SELECT confidence FROM alert WHERE incident_id=? ORDER BY id DESC",
                       (event["id"],)).fetchone()["confidence"] == "confirmed"


def test_images_that_cannot_be_compared_are_not_learned_from(town):
    """Some early ones were sent out in one polarisation only, and some entries of the
    catalogue do not say from which orbit an image was taken."""
    con, radar = town
    radar.orbits = {64: (2, 900), 137: (7, 900), 8: (5, 900)}
    make = radar._scene

    def scene(orbit, at):
        s = make(orbit, at)
        s.item["assets"] = {b: {"href": "x"} for b in (("vv",) if orbit == 137 else
                                                       ("vv", "vh"))}
        if orbit == 8:
            s.relative_orbit = None
        return s
    radar._scene = scene
    m = _watch(con, _site(con, radar))
    assert _known(con, m) == {64} and not _problems(con)
    assert not [name for name in radar.read if name.startswith(("S1_137", "S1_8_"))]


def test_the_day_the_fighting_began_is_a_day_of_the_place(town, monkeypatch):
    """In Myanmar an attack at two in the morning happens the evening before in Greenwich, and
    so does the image taken at sunrise. It shows the ruins already, and does not belong to the
    images from before."""
    con, radar = town
    there = {"type": "Polygon", "coordinates": [[[x + 62.0, y - 10.0] for x, y in
                                                 AOI["coordinates"][0]]]}
    monkeypatch.setitem(globals(), "AOI", there)
    began = (radar.now - timedelta(days=27)).replace(hour=0, minute=0, second=0)
    radar.destroyed = began - timedelta(hours=4, minutes=30)
    sunrise = began - timedelta(minutes=25)
    make = radar._scene

    def scene(orbit, at):
        s = make(orbit, at)
        s.item["geometry"]["coordinates"] = [[[95, 20], [98, 20], [98, 23], [95, 23], [95, 20]]]
        return s

    def search(aoi, start, end, *a, **k):       # a catalogue answers with whole days
        start, end = start.replace(hour=0, minute=0), end.replace(hour=23, minute=59)
        return [scene(64, at) for at in (sunrise + timedelta(days=12 * n) for n in range(-60, 3))
                if start <= at <= min(end, radar.now)]
    radar.search = search
    m = _watch(con, _site(con, radar, war_start=began.date().isoformat()))
    assert m["baseline_end"] < (sunrise - timedelta(days=11)).isoformat()
    first = _counting(con)[0]
    assert first["sensed_at"] == sunrise.isoformat()
    assert json.loads(first["summary_json"])["changed_area_m2"] > 20_000


def test_a_site_whose_images_all_end_halfway_is_told_so(town):
    con, radar = town
    radar.orbits = {100: (4, 900)}
    m = _watch(con, _site(con, radar))
    assert "too few of them show at least 70% of it" in m["baseline_error"]
    remedy = json.loads(con.execute("SELECT detail_json FROM diagnostic").fetchone()[0])["remedy"]
    assert "track ends inside this site" in remedy


@pytest.mark.parametrize("began, late", [("2016-10-17", True), ("2017-08-25", True),
                                         ("2018-03-01", False)])
def test_a_war_from_before_the_first_map_is_judged_by_a_map_from_within_it(
        town, monkeypatch, began, late):
    """What had been destroyed and cleared by then is not on it, and nobody would know why
    nothing is reported there."""
    con, radar = town
    radar.orbits = {64: (2, 4600)}
    radar.destroyed = radar.now - timedelta(days=17)
    monkeypatch.setattr(landcover, "built_up", lambda crs, transform, shape, year:
                        (np.ones(shape, bool), max(year, 2017)))
    m = _watch(con, _site(con, radar, war_start=began))
    assert _known(con, m) == {64}
    said = _problems(con).get(("AREA_EXCLUDED", "warning"), "")
    assert ("That is the oldest map there is, but the fighting had started by then" in said) \
        == late


def test_a_wrong_date_that_was_corrected_leaves_no_problem_behind(town, client):
    con, radar = town
    m = _watch(con, _site(con, radar))
    right, first = json.loads(m["params_json"])["war_start"], m["baseline_artifact_id"]
    _change(client, con, m, war_start="2014-03-01")
    m = _work(con, m)
    said = _problems(con)["BASELINE_TOO_SHORT", "warning"]
    assert "there is no radar image of this site" in said
    job = con.execute("SELECT * FROM job WHERE kind='reanalyse' ORDER BY id DESC").fetchone()
    for text in (said, job["progress_note"]):
        assert text.endswith("Watching goes on with what was learned before.")
    assert _went_by(con) == {(right, first)}
    _change(client, con, m, war_start=right)
    m = _work(con, m)
    assert not _problems(con) and m["baseline_artifact_id"] == first


def test_six_days_into_the_fighting_no_orbit_is_missing_yet(town):
    """The satellite takes twelve days for all of them."""
    con, radar = town
    radar.orbits = {64: (8, 900), 137: (9, 900), 8: (2, 80)}
    m = _watch(con, _site(con, radar, war_start=_day(radar, 6)))
    assert _known(con, m) == {64, 137} and not _problems(con)
    pipeline._set_params(con, m["id"], {"war_start": _day(radar, 40)})
    radar.orbits = {8: (2, 80)}
    _watch(con, m)
    assert "No radar image on orbit 64 or 137" in _problems(con)["ORBIT_MISMATCH", "error"]


@pytest.mark.parametrize("stopped", [False, True], ids=["in one go", "with a restart"])
def test_a_corrected_date_reaches_every_result(town, client, stopped):
    """Whoever corrects it gets results that all go by the new one, also when the computer is
    restarted while they are being made."""
    con, radar = town
    m = _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    old, n = m["baseline_artifact_id"], len(_counting(con))
    assert n > 3 and _went_by(con) == {(_day(radar, 300), old)}
    assert _change(client, con, m, war_start=_day(radar, 100))["relearning"]
    if stopped:
        again = []

        def stop(scene, bands):
            if db.methodology(con, m["project_id"], m["id"])["baseline_artifact_id"] != old:
                again.append(scene.scene_id)
                if len(again) == 2:
                    raise worker.StopWorker("docker compose up -d")
        radar.spoil = stop
        with pytest.raises(worker.StopWorker):
            _work(con, m)
        assert len(_went_by(con)) == 2, "one has the new date, the others the old one"
        radar.spoil = lambda scene, bands: None
    m = _work(con, m)
    assert m["baseline_artifact_id"] != old and len(_counting(con)) == n
    assert _went_by(con) == {(_day(radar, 100), m["baseline_artifact_id"])}


def test_a_result_left_behind_catches_up_the_next_time(town, client):
    """One image could not be read when the date was corrected, and keeps its old result. When
    the past is scored again it must not be compared with the old reference once more."""
    con, radar = town
    m = _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    before = _went_by(con)
    radar.unreadable = {_counting(con)[2]["scene_id"]}
    _change(client, con, m, war_start=_day(radar, 100))
    m = _work(con, m)
    new = (_day(radar, 100), m["baseline_artifact_id"])
    assert _went_by(con) == before | {new}
    radar.unreadable = set()
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    assert client.patch(f"/api/v1/projects/{uuid}/methodologies/{m['id']}",
                        json={"rescore": True}).status_code == 200
    _work(con, m)
    assert _went_by(con) == {new}


def test_a_corrected_date_is_not_forgotten_when_the_archive_is_down(town, client, monkeypatch):
    """Three attempts and then never again: the site would have gone on with the wrong date,
    while the settings showed the right one."""
    con, radar = town
    m = _watch(con, _site(con, radar, war_start=_day(radar, 300)))
    old, wanted = m["baseline_artifact_id"], _day(radar, 100)
    radar.broken = True
    _change(client, con, m, war_start=wanted)
    m = _work(con, m)
    assert m["baseline_artifact_id"] == old
    d = con.execute("SELECT * FROM diagnostic WHERE code='RUN_FAILED' AND resolved_at IS NULL"
                    ).fetchone()
    assert "Snitch tries again with the next check" in json.loads(d["detail_json"])["remedy"]
    radar.broken = False
    _later(radar, monkeypatch)
    m = _night(con, m)
    assert _went_by(con) == {(wanted, m["baseline_artifact_id"])} and not _problems(con)


def test_that_nothing_was_scored_again_is_not_called_done(town, client):
    """Results from the time of Google: the site has yet to learn anything itself."""
    from snitch import recipes
    con, radar = town
    m = _site(con, radar, version="1.0", post_interval=2.0)
    p = con.execute("SELECT * FROM project").fetchone()
    for scene in radar.search(AOI, radar.now - timedelta(days=30), radar.now)[:3]:
        obs = pipeline._write_observation(con, p, scene, 1.0, {}, "usable")
        pipeline._insert_run(con, {
            "uuid": db.new_uuid(), "project_id": p["id"], "methodology_id": m["id"],
            "kind": "forward", "detector_id": "pwtt_damage", "detector_version": "1.0",
            "params_json": "{}", "started_at": scene.datetime, "scene_id": scene.scene_id,
            "sensed_at": scene.datetime, "status": "ok", "summary_json": "{}",
            "compute_backend": "gee", "target_observation_id": obs})
    recipes.upgrade(con)

    def score_again():
        db.enqueue(con, "reanalyse", {"project_id": p["id"], "methodology_id": m["id"]}, p["id"])
        _work(con, m)
        return con.execute("SELECT progress_note FROM job WHERE kind='reanalyse' ORDER BY id"
                           " DESC").fetchone()["progress_note"], {
            r["detector_version"] for r in _counting(con)}
    orbits, radar.orbits = radar.orbits, {8: (5, 80)}
    note, by = score_again()
    assert note.startswith("Stopped: From ") and "needs at least 12" in note and by == {"1.0"}
    radar.orbits = orbits
    assert score_again() == ("Done: 3 dates scored again", {REGISTRY["pwtt_damage"].spec.version})


def test_what_an_earlier_version_measured_is_not_compared_with(town, client):
    """Their numbers mean something else. Neither may they confirm a change, nor say what the
    method would have reported."""
    con, radar = town
    m = _watch(con, _site(con, radar))
    det, last = REGISTRY["pwtt_damage"], _counting(con)[-1]
    grid = baseline.load(con, m["baseline_artifact_id"])["meta"]

    def before():
        return len(list(pipeline._nearby_scores(con, det, m["id"], radar.now.isoformat(),
                                                *_grid_of(con, last))))
    p = con.execute("SELECT * FROM project").fetchone()
    n = len(_counting(con))
    def tried():
        return len(pipeline.rehearse(con, p, m, {})["images"])
    assert grid and before() == n == tried()
    con.execute("UPDATE run SET detector_version='3.9' WHERE id=?", (last["id"],))
    assert before() == n == tried(), "only the first number says that the scores mean another thing"
    con.execute("UPDATE run SET detector_version='1.9' WHERE id=?", (last["id"],))
    assert before() == n - 1 == tried()
    # Nor with one that had nothing to judge. The first version stored "nothing differed".
    con.execute("UPDATE run SET detector_version='2.0', summary_json=json_set(summary_json,"
                " '$.valid_pixels', 0) WHERE id=?", (last["id"],))
    assert before() == n - 1 == tried()


def _grid_of(con, run):
    import rasterio
    from snitch import artifacts
    with rasterio.open(artifacts.local_path(con, run["score_raster_id"])) as src:
        return src.transform, src.shape


def test_an_archive_that_hangs_up_is_no_lack_of_images(town):
    con, radar = town
    radar.broken = True
    m = _site(con, radar)
    scheduler.check_now(con, m["project_id"])
    for _ in range(5):
        worker.run_one(con)
    m = db.methodology(con, m["project_id"], m["id"])
    assert not m["baseline_error"] and not m["baseline_attempted_at"]
    assert "could not be read" in con.execute(
        "SELECT last_error FROM job WHERE kind='baseline'").fetchone()["last_error"]


def test_a_site_that_went_by_google_carries_on(town):
    """Version 1 left the calculation to Earth Engine and never learned anything itself."""
    from snitch import recipes
    con, radar = town
    m = _site(con, radar, version="1.0", post_interval=2.0, min_scenes_per_orbit=4,
              min_mapping_unit_m2=300, consecutive_confirmations=1, threshold=3.0)
    assert recipes.upgrade(con) == 1
    m = _watch(con, m)
    now = json.loads(m["params_json"])
    assert "post_interval" not in now and now["threshold"] == 3.0, "somebody chose that"
    assert (now["min_mapping_unit_m2"], now["consecutive_confirmations"],
            now["min_scenes_per_orbit"]) == (2000, 2, 12)
    assert "judges every new image on its own" in _problems(con)["METHOD_UPDATED", "info"]
    assert con.execute("SELECT COUNT(*) n FROM alert").fetchone()["n"] == 2


def test_no_orbit_is_asked_for(client):
    """It uses all there are. Another radar method that joins it later does need one."""
    ring = {"aoi_geojson": AOI, "name": "Town"}
    war = {"recipe_id": "battle_damage_radar", "params": {"war_start": "2022-02-24"}}
    offered = {r["id"]: r["needs_orbit"] for r in client.get("/api/v1/recipes").json()}
    assert not offered["battle_damage_radar"] and offered["flood_radar"]
    r = client.post("/api/v1/projects", json={**ring, "methods": [war]})
    assert r.status_code == 201, r.text
    site = f"/api/v1/projects/{r.json()['uuid']}/methodologies"
    assert "relative orbit" in client.post(site, json={"recipe_id": "flood_radar"}).text
    assert client.post(site, json={"recipe_id": "flood_radar",
                                   "s1_relative_orbit": 64}).status_code == 201


@pytest.mark.parametrize("day, wrong", [(-1, False), (0, False), (3, True)])
def test_a_war_cannot_begin_next_week(client, day, wrong):
    start = (datetime.now(timezone.utc) + timedelta(days=day)).date().isoformat()
    r = client.post("/api/v1/projects", json={"aoi_geojson": AOI, "name": "Town", "methods": [
        {"recipe_id": "battle_damage_radar", "params": {"war_start": start}}]})
    assert r.status_code == (400 if wrong else 201)
    assert not wrong or "already come" in r.json()["detail"]


# --- the map of built-up ground, and of trees --------------------------------

@pytest.mark.parametrize("lon, lat, name", [
    (34.45, 31.5, "36R"), (-122.72, 38.47, "10S"), (37.5, 47.1, "37T"), (10.75, 59.91, "32V"),
    (5.32, 60.39, "31V"), (151.2, -33.9, "56H"), (179.9, -17.0, "60K")])
def test_the_file_of_a_place_is_known_by_its_name(lon, lat, name):
    first = landcover._files(lon, lat, lon + 0.01, lat + 0.01)
    assert first[0] == name and len(set(first)) == len(first)


def test_the_map_of_built_up_ground(image_server, monkeypatch):
    """That of the year before; the latest one where it is not out yet; from the neighbouring
    square where two meet."""
    from affine import Affine
    from conftest import tif
    monkeypatch.setattr(landcover, "FILES", image_server.url)
    crs, shape = "EPSG:32636", (40, 60)
    at = Affine(10, 0, 637000, 0, -10, 3486000)
    land = np.zeros((300, 300), "uint8")
    land[:, :100], land[:, 100:130] = 7, 2          # built up, then a wood, then no data
    image_server.files["/36R_2021.tif"] = tif(land, crs, at * Affine.translation(-80, -50))
    built, year = landcover.built_up(crs, at, shape, 2021)
    assert year == 2021 and built[:, :20].all() and not built[:, 20:].any()
    trees, year = landcover.trees(crs, at, shape, 2021)
    assert year == 2021 and trees[:, 20:50].all() and trees.sum() == 30 * 40
    built, year = landcover.built_up(crs, at, shape, 2023)
    assert year == 2021 and built.sum() == 800, "the latest there is"

    land = np.full((300, 300), 7, "uint8")
    image_server.files["/37R_2021.tif"] = tif(land, crs, at * Affine.translation(-80, -50))
    built, _ = landcover.built_up(crs, at, shape, 2021)
    assert built[:, :20].all() and not built[:, 20:50].any() and built[:, 50:].all()

    image_server.files.clear()
    with pytest.raises(LookupError, match="no land cover map"):
        landcover.built_up(crs, at, shape, 2021)
    image_server.bad = "busy"
    with pytest.raises(Exception, match="503"):     # that says nothing about the place
        landcover.built_up(crs, at, shape, 2021)
