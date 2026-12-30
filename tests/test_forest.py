"""R2, forest seen by radar: the odds that add up from image to image, and what the pipeline
makes of them on a site that lies in a forest."""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from scipy import ndimage

from snitch import (
    adapters, baseline, db, dem, geo, landcover, pipeline, recipes, scheduler, status, worker,
)
from snitch.adapters import SceneRef
from snitch.detectors import REGISTRY
from snitch.recipes import REGISTRY as RECIPES

DET = REGISTRY["radd_probabilistic"]
SHAPE = (160, 160)
#: Echo of a forest in decibels, and how much of it is left where the trees are gone.
FOREST, FELLED = {"VV": -7.5, "VH": -13.5}, -2.5


def _echo(rng, shape, moved=0.0) -> dict:
    """One image: speckle on every pixel, and whatever moved the echo, in decibels."""
    out = {}
    for pol, level in FOREST.items():
        speckle = rng.gamma(4.4, 1 / 4.4, shape)
        out[pol] = (10 ** ((level + moved) / 10) * speckle).astype("float32")
    return out


def _learned(rng, trees, images=24, weather=0.6):
    stack = baseline.Stack(["VV", "VH"])
    for i in range(images):
        stack.add(12.0 * i, _echo(rng, trees.shape, rng.normal(0, weather)))
    levels = DET.levels(stack.sample(DET.reference(trees)), {})
    base = baseline.fit(lambda s: DET.fit_baseline(s, {"_levels": levels}), stack,
                        reach=DET.spec.kernel_radius_px)
    stack.close()
    base["coef"]["TREES"] = trees[None].astype("float32")
    return base


@pytest.fixture(scope="module")
def forest():
    trees = np.ones(SHAPE, bool)
    trees[:, 140:] = False
    return _learned(np.random.default_rng(3), trees), trees


def _follow(forest, *images, every=12):
    """The result of each of these images, twelve days apart."""
    base, trees = forest
    rng, so_far, out = np.random.default_rng(11), {}, []
    for moved in images:
        r = DET.score(0.0, _echo(rng, trees.shape, moved), base, so_far)
        so_far = {"_previous_probability": r.score,
                  "_previous_days": np.full(trees.shape, every, "float32")}
        out.append(r)
    return out


def _clearing(size=40, deep=FELLED, at=60):
    moved = np.zeros(SHAPE)
    moved[at:at + size, at:at + size] = deep
    return moved


INSIDE, AWAY = (slice(68, 92), slice(68, 92)), (slice(0, 45), slice(0, 135))


def test_a_clearing_is_likely_on_the_first_image_and_certain_on_the_second(forest):
    quiet, first, second = _follow(forest, 0.0, _clearing(), _clearing())
    assert np.median(quiet.score) == pytest.approx(0.05, abs=1e-6)
    assert (first.score[INSIDE] >= 0.75).all() and np.nanmax(first.score) < 0.85, \
        "one image makes nothing certain"
    assert (second.score[INSIDE] >= 0.975).all()
    for r in (quiet, first, second):
        assert (r.score[AWAY] < 0.75).all()


def test_weather_over_the_whole_forest_is_no_clearing(forest):
    for weather in (-2.5, -1.0, 1.5):
        got, = _follow(forest, weather)
        assert (got.score < 0.75).all()
        assert got.aux["scene_shift_db"]["vh"] == pytest.approx(weather, abs=0.2)
        assert bool(got.notes) == (weather < -1.5)
    dry, = _follow(forest, _clearing() - 2.5)
    assert (dry.score[INSIDE] >= 0.75).all(), "nor does it hide one"
    assert "dB less than usual" in dry.notes[0]


def test_what_earlier_images_showed_fades(forest):
    """Grass and trunks bring the echo back while the trees are still gone. And after a year
    without images nobody knows whether what was seen still holds."""
    seen = _follow(forest, *[_clearing()] * 6)
    assert np.median(seen[-1].score[INSIDE]) > 0.999
    after = _follow(forest, *[_clearing()] * 6, _clearing(deep=-1.0))
    assert np.median(after[-1].score[INSIDE]) > 0.9, "one weaker image does not undo six"
    back = _follow(forest, *[_clearing()] * 3, *[0.0] * 6)
    assert np.median(back[-1].score[INSIDE]) == pytest.approx(0.05, abs=0.01)
    old = {"_previous_probability": seen[-1].score, "_previous_days": np.full(SHAPE, 360.0)}
    neither = _echo(np.random.default_rng(1), SHAPE, _clearing(deep=-1.0))
    assert np.median(DET.score(0.0, neither, forest[0], old).score[INSIDE]) < 0.5


def test_ground_that_was_never_seen_starts_from_the_beginning(forest):
    base, _ = forest
    unknown = {"_previous_probability": np.full(SHAPE, np.nan, "float32"),
               "_previous_days": np.zeros(SHAPE, "float32")}
    image = _echo(np.random.default_rng(2), SHAPE, _clearing())
    assert np.array_equal(DET.score(0.0, image, base, unknown).score,
                          DET.score(0.0, image, base, {}).score)


def test_a_forest_that_goes_bit_by_bit_does_not_become_the_weather(forest):
    """Were felled ground still counted as forest, the median would sink with it: the rest of
    the forest would look brighter than ever, and the next clearing would not show."""
    moved = np.zeros(SHAPE)
    images = []
    for step in range(5):
        moved = moved.copy()
        moved[:, 20 * step:20 * (step + 1)] = FELLED
        images += [moved, moved]
    last = _follow(forest, *images)[-1]
    assert (last.score[8:-8, 4:94] >= 0.975).mean() > 0.97, "five sevenths of the trees are gone"
    assert (last.score[:, 108:138] < 0.75).all()
    assert abs(last.aux["scene_shift_db"]["vv"]) < 0.4


def test_what_went_since_the_image_before_does_not_pass_for_the_weather(forest):
    """No forest returns the same everywhere. When nearly half of this one went at once, the
    middle of all of it sank by more than half a decibel, and most of the felling was hidden."""
    rng = np.random.default_rng(12)
    patchy = ndimage.gaussian_filter(rng.normal(0, 1, SHAPE), 8)
    moved = patchy * 0.6 / patchy.std() + rng.normal(0, 0.5)
    weather = np.median(moved[:, 70:130])
    moved[:, :63] -= 1.9
    r, = _follow(forest, moved)
    assert r.aux["scene_shift_db"]["vh"] == pytest.approx(weather, abs=0.25)
    assert (r.score[:, :56] >= 0.75).mean() > 0.6
    assert (r.score[:, 72:130] >= 0.75).mean() < 0.05


@pytest.fixture(scope="module")
def large():
    """A forest of 15 by 5 kilometres, as if learned, and one like it on any day: no forest
    returns the same everywhere."""
    shape, rng = (1500, 500), np.random.default_rng(21)
    base = {"n_obs": 24, "sigma": {}, "coef": {"TREES": np.ones((1, *shape), "float32")}}
    for pol, level in FOREST.items():
        base["coef"][pol] = np.full((1, *shape), level, "float32")
        base["sigma"][pol] = np.full(shape, 0.4, "float32")
    patchy = ndimage.gaussian_filter(rng.normal(0, 1, shape), 8)
    return base, patchy * 0.35 / patchy.std()


def _today(large, moved):
    base, patchy = large
    return DET.score(0.0, _echo(np.random.default_rng(22), patchy.shape, patchy + moved), base, {})


def test_a_shower_over_one_end_of_a_large_site_is_weather_there(large, monkeypatch):
    """Three squares near each other, watched as one site of 19 by 22 kilometres, brought 41
    places on a single day when it had rained on some of them."""
    moved = np.zeros((1500, 500))
    moved[:600] = -0.8
    moved[200:240, 200:240] += FELLED
    r = _today(large, moved)
    dry = np.zeros(moved.shape, bool)
    dry[:500] = True
    dry[180:260, 180:260] = False
    nothing = (r.score[dry] >= 0.75).mean()
    assert (r.score[206:234, 206:234] >= 0.75).mean() > 0.9, "the clearing lies in the dry part"
    low, high = r.aux["weather_by_part_db"]["vv"]
    assert (low, high) == (pytest.approx(-0.8, abs=0.15), pytest.approx(0.0, abs=0.15))
    monkeypatch.setattr(DET, "weather_by_part", lambda off, tells, whole: whole)
    assert nothing < 0.002 < 0.02 < (_today(large, moved).score[dry] >= 0.75).mean()


def test_a_clearing_larger_than_a_part_does_not_pass_for_its_weather(large):
    """The rest of the site tells that there was no such weather."""
    moved = np.zeros((1500, 500))
    moved[:600] = FELLED
    r = _today(large, moved)
    assert (r.score[:590] >= 0.75).mean() > 0.95 and (r.score[700:] >= 0.75).mean() < 0.01


def test_the_weather_of_a_part_that_nobody_saw_comes_from_the_nearest(large):
    """The edge of the satellite's track runs through the site."""
    base, patchy = large
    image = _echo(np.random.default_rng(22), patchy.shape, patchy - 1.2)
    for pol in DET.POLS:
        image[pol][700:] = np.nan
    r = DET.score(0.0, image, base, {})
    assert (r.score[:692] >= 0.75).mean() < 0.01 and not r.valid[710:].any()


def test_a_wood_on_its_own_is_measured_against_the_fields_around_it():
    """Felled in one go, it would otherwise be its own weather."""
    rng = np.random.default_rng(5)
    wood = np.zeros(SHAPE, bool)
    wood[60:100, 60:100] = True
    base = _learned(rng, wood)
    r = DET.score(0.0, _echo(rng, SHAPE, _clearing()), base, {})
    assert (r.score[INSIDE] >= 0.75).all()


def test_a_wood_by_the_sea_is_not_measured_against_the_waves():
    """So few trees that the ground around them has to tell the weather, and most of that is
    water. A windy day passed for one on which everything returns more, and the wood for felled.
    On a calm day a real clearing went unseen."""
    trees, water = np.zeros((2, 200, 200), bool)
    trees[70:120, 20:70], water[:, 85:] = True, True
    rng = np.random.default_rng(12)

    def today(wind, felled=False):
        out = {}
        for pol, field, sea in (("VV", -10.0, -18.0), ("VH", -17.0, -26.0)):
            level = np.where(trees, FOREST[pol], np.where(water, sea + wind, field))
            level[80:110, 30:60] += FELLED * felled
            out[pol] = (10 ** (level / 10) * rng.gamma(4.4, 1 / 4.4, trees.shape)).astype("float32")
        return out
    stack = baseline.Stack(["VV", "VH"])
    for i in range(24):
        stack.add(12.0 * i, today(rng.normal(0, 2.5)))
    levels = DET.levels(stack.sample(DET.reference(trees)), {})
    base = baseline.fit(lambda s: DET.fit_baseline(s, {"_levels": levels}), stack,
                        reach=DET.spec.kernel_radius_px)
    stack.close()
    base["coef"]["TREES"] = trees[None].astype("float32")
    for wind in (-3.0, 3.0):
        still = DET.score(0.0, today(wind), base, {})
        assert (still.score[trees] < 0.75).all(), f"nothing was felled, the wind changed by {wind}"
        cut = DET.score(0.0, today(wind, felled=True), base, {})
        assert (cut.score[85:105, 35:55] >= 0.75).mean() > 0.95, wind


def test_learning_in_strips_is_learning(forest):
    """A large site does not fit into memory at once."""
    rng, trees = np.random.default_rng(4), forest[1]
    images = [(12.0 * i, _echo(rng, SHAPE)) for i in range(12)]
    images[3][1]["VV"][40:44] = np.nan
    stack = baseline.Stack(["VV", "VH"])
    for day, image in images:
        stack.add(day, image)
    params = {"_levels": DET.levels(stack.sample(trees), {})}
    whole = DET.fit_baseline(images, params)
    parts = baseline.fit(lambda s: DET.fit_baseline(s, params), stack, budget=1 << 20,
                         reach=DET.spec.kernel_radius_px)
    for part in ("coef", "sigma"):
        for pol in DET.POLS:
            np.testing.assert_allclose(parts[part][pol], whole[part][pol], atol=2e-3)


def test_ground_seen_on_too_few_images_is_not_judged():
    rng, trees = np.random.default_rng(9), np.ones((60, 60), bool)
    stack = [(12.0 * i, _echo(rng, trees.shape)) for i in range(20)]
    for _, image in stack[3:]:
        image["VH"][:, :20] = np.nan        # the edge of the satellite's track
    base = DET.fit_baseline(stack, {"_levels": {p: np.zeros(20) for p in DET.POLS}})
    base["coef"]["TREES"] = trees[None].astype("float32")
    r = DET.score(0.0, _echo(rng, trees.shape), base, {})
    assert not r.valid[:, :20].any() and r.valid[:, 20:].all()


# --- the pipeline ------------------------------------------------------------

#: 90 by 90 pixels in the middle of a forest.
AOI = {"type": "Polygon", "coordinates": [[[-60.4, -16.4], [-60.3916, -16.4],
                                           [-60.3916, -16.3919], [-60.4, -16.3919],
                                           [-60.4, -16.4]]]}


class Radar:
    """The archive: one orbit comes by every twelve days, for more than two years so far."""
    name = "planetary"

    def __init__(self):
        self.today = datetime.now(timezone.utc).replace(microsecond=0)
        self.first = self.today - timedelta(days=60 * 12 + 4)   #: when image 0 was taken
        self.missing: set[int] = set()                          #: images it does not have
        self.felled = []                                        #: (first image, which ground)
        self.weather, self.fields = (lambda n: 0.0,) * 2        #: echo of all ground, or of
                                                                #: all that is no forest

    def health(self):
        return {"adapter": self.name, "ok": True}

    def search(self, aoi, start, end, collection=None, limit=500, max_cloud=90.0):
        scenes = [self._scene(n) for n in range(self.newest() + 1) if n not in self.missing]
        return [s for s in scenes if start <= s.at <= end]

    def newest(self):
        return (self.today - self.first).days // 12

    def _scene(self, n):
        name, at = f"S1_{n:03d}", (self.first + timedelta(days=12 * n)).isoformat()
        return SceneRef(
            scene_id=name, platform="sentinel-1a", datetime=at, collection="sentinel-1-rtc",
            adapter=self.name, relative_orbit=83, pass_direction="DESCENDING", source_uri="x",
            item={"id": name, "collection": "sentinel-1-rtc", "assets": {}, "links": [],
                  "geometry": {"type": "Polygon", "coordinates": [[
                      [-62, -18], [-59, -18], [-59, -15], [-62, -15], [-62, -18]]]},
                  "properties": {"datetime": at, "platform": "sentinel-1a",
                                 "sat:relative_orbit": 83, "sat:orbit_state": "descending"}})

    def load(self, scene, aoi, bands, resolution, target_crs, buffer_px):
        transform, height, width = adapters.analysis_grid(aoi, target_crs, resolution, buffer_px)
        n, moved = int(scene.scene_id[3:]), np.zeros((height, width))
        for since, (rows, cols) in self.felled:
            if n >= since:
                at = slice(rows.start + buffer_px, rows.stop + buffer_px), slice(
                    cols.start + buffer_px, cols.stop + buffer_px)
                moved[at] = FELLED
        rng = np.random.default_rng(n)
        moved += np.where(self.trees(moved.shape), 0.0, self.fields(n))
        out = _echo(rng, moved.shape, moved + rng.normal(0, 0.5) + self.weather(n))
        return {**out, "_crs": target_crs, "_transform": transform, "_resolution_m": resolution}


@pytest.fixture
def woods(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    from snitch import config, photographs
    config.config.cache_clear()
    radar = Radar()
    monkeypatch.setattr(adapters, "first_healthy", lambda prefs, sensor=None: radar)
    monkeypatch.setattr(adapters, "get_adapter", lambda name: radar)
    monkeypatch.setattr(photographs, "queue", lambda *a, **k: None)
    radar.trees, radar.mapped = lambda shape: np.ones(shape, bool), []

    def trees(crs, transform, shape, year):
        radar.mapped.append(year)
        return radar.trees(shape), year
    monkeypatch.setattr(landcover, "trees", trees)
    monkeypatch.setattr(dem, "slope_deg", lambda crs, transform, shape: np.zeros(shape))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    con = db.connect()
    worker._load_handlers()
    yield con, radar
    con.close()


def _site(con, version=None, recipe="forest_disturbance_radar", **params):
    now, r = db.now(), RECIPES[recipe]
    pid = con.execute(
        "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,recipe_id,"
        "recipe_version,params_json,adapter_preference,schedule_cron,status,created_at,"
        "updated_at,s1_relative_orbit,s1_pass_direction) VALUES (?,'Woods',?,?,?,?,?,?,"
        "'[\"planetary\"]','0 3 * * *','active',?,?,83,'DESCENDING')",
        (db.new_uuid(), json.dumps(AOI), geo.area_km2(AOI), geo.utm_crs(AOI), r["id"],
         version or r["version"], json.dumps({**r["defaults"], **params}), now, now)).lastrowid
    return db.ensure_methodologies(con, pid)[0]


def _work(con, m):
    for _ in range(400):
        con.execute("UPDATE job SET available_at=? WHERE status='queued' AND kind!='notify'",
                    (db.now(),))
        if not worker.run_one(con):
            break
    failed = [r["last_error"] for r in con.execute("SELECT * FROM job WHERE status='failed'")]
    assert not failed, failed
    return db.methodology(con, m["project_id"], m["id"])


def _watch(con, m):
    scheduler.check_now(con, m["project_id"])
    return _work(con, m)


def _next(con, radar, m, monkeypatch, images=1):
    """The satellite has come by again."""
    for _ in range(images):
        radar.today += timedelta(days=12)
        monkeypatch.setattr(pipeline, "_now", lambda: radar.today)
        m = _watch(con, m)
    return m


def _alerts(con):
    """Oldest first."""
    return con.execute("SELECT alert.*, run.scene_id FROM alert JOIN run ON run.id=run_id"
                       " ORDER BY alert.id").fetchall()


def _problems(con):
    return {(d["code"], d["severity"]): d["message"] for d in con.execute(
        "SELECT * FROM diagnostic WHERE resolved_at IS NULL")}


def _hectares(alert):
    return geo.area_km2(json.loads(alert["geometry_geojson"])) * 100


FIELD = slice(25, 65), slice(25, 65)            #: 16 hectares in the middle of the site


def test_a_clearing_is_told_on_the_first_image_and_confirmed_by_the_next(woods, monkeypatch):
    con, radar = woods
    m = _watch(con, _site(con))
    learned_until = radar.today - pipeline.LOOK_BACK
    assert not m["baseline_error"] and radar.mapped == [learned_until.year - 1]
    assert not _alerts(con)
    radar.felled = [(radar.newest() + 1, FIELD)]
    _next(con, radar, m, monkeypatch, images=4)
    first, second = _alerts(con)
    assert (first["confidence"], second["confidence"]) == ("provisional", "confirmed")
    assert first["scene_id"] < second["scene_id"] == f"S1_{radar.felled[0][0] + 1:03d}"
    assert _hectares(second) == pytest.approx(16.0, rel=0.2)
    assert first["explanation_text"].startswith(
        "First sighting. It is confirmed once several images together make it nearly certain that "
        "the trees are gone.")
    assert second["explanation_text"].startswith(
        "Several images together make it nearly certain that the trees are gone, so this change "
        "is now confirmed.")
    for a in (first, second):
        assert "It looks like felled trees: the radar echo fell by 2." in a["explanation_text"]
        assert a["severity"] == "high"
    event, = con.execute("SELECT * FROM incident").fetchall()
    assert event["state"] == "open"


def test_only_the_ground_that_is_certain_counts_as_confirmed(woods, monkeypatch):
    con, radar = woods
    m = _watch(con, _site(con))
    n = radar.newest() + 1
    radar.felled = [(n, (slice(10, 40), slice(20, 60))), (n + 1, (slice(40, 85), slice(20, 60)))]
    _next(con, radar, m, monkeypatch, images=3)
    said = [(a["reason"], a["confidence"], round(_hectares(a))) for a in _alerts(con)]
    assert said[0][:2] == ("opened", "provisional") and said[0][2] in range(9, 16)
    assert said[1][:2] == ("grew", "provisional"), "the larger half was seen once"
    assert "The new part is not certain yet." in _alerts(con)[1]["explanation_text"]
    assert said[2][0].startswith("confirmed") and said[2][1] == "confirmed"
    assert said[2][2] in range(25, 36)


def test_a_small_site_can_lose_all_of_its_trees_at_once(woods, monkeypatch):
    """The forest around it tells the weather. Without that, the median of the site itself
    would fall with the trees, and nothing would have changed."""
    con, radar = woods
    m = _watch(con, _site(con))
    radar.felled = [(radar.newest() + 1, (slice(0, 90), slice(0, 90)))]
    _next(con, radar, m, monkeypatch, images=2)
    assert _hectares(_alerts(con)[-1]) > 0.85 * geo.area_km2(AOI) * 100


def test_what_is_felled_around_a_small_site_does_not_pass_for_the_weather(woods, monkeypatch):
    """A site of 80 hectares lies in the middle of 2,500 that are read with it. After three
    fifths of those had been felled bit by bit, nothing that happened at the site was seen: only
    what had been felled on the site itself was remembered from image to image."""
    con, radar = woods
    m = _watch(con, _site(con))
    n, rows = radar.newest() + 1, slice(-208, 298)
    radar.felled = [(n, (rows, slice(-208, -105))), (n + 2, (rows, slice(-105, -8))),
                    (n + 4, (rows, slice(98, 200)))]
    m = _next(con, radar, m, monkeypatch, images=6)
    before = len(_alerts(con))
    radar.felled.append((n + 6, FIELD))
    _next(con, radar, m, monkeypatch, images=2)
    first, second = _alerts(con)[before:]
    assert (first["confidence"], second["confidence"]) == ("provisional", "confirmed")
    assert first["scene_id"] == f"S1_{n + 6:03d}" and _hectares(second) == pytest.approx(16, rel=.2)
    assert ("WHOLE_FOREST", "warning") not in _problems(con)


def test_a_dry_spell_is_no_clearing(woods, monkeypatch):
    """Nor is most of the forest going at once, to this method. It looks the same, but does not
    pass, and somebody has to be told."""
    con, radar = woods
    m = _watch(con, _site(con))
    dry = radar.newest() + 1
    radar.weather = lambda n: -2.0 if dry <= n < dry + 3 else 0.0
    m = _next(con, radar, m, monkeypatch, images=2)
    whole = ("WHOLE_FOREST", "warning")
    assert not _alerts(con) and whole not in _problems(con), "an image or two is weather"
    said = json.loads(con.execute("SELECT summary_json s FROM run ORDER BY sensed_at DESC")
                      .fetchone()["s"])["notes"]
    assert any("less than usual, which is what drought and frost do" in x for x in said)
    m = _next(con, radar, m, monkeypatch)
    assert not _alerts(con) and _problems(con)[whole].startswith("On the last 3 images, since ")
    _next(con, radar, m, monkeypatch)
    assert whole not in _problems(con), "it was weather after all"


def test_a_flood_over_everything_is_told_though_nothing_is_marked(woods, monkeypatch):
    """It looks like frost. The year before says how dark frost gets here, and what is darker than
    that is told, until an image looks normal again."""
    from snitch import notify
    con, radar = woods
    monkeypatch.setattr(dem, "hand_m", lambda crs, transform, shape, *a, **k: np.zeros(shape))
    was = radar.newest()
    radar.weather = lambda n: {was - 15: -3.2, was + 1: -3.0, was + 2: -4.2}.get(n, 0.0)
    m = _watch(con, _site(con, recipe="flood_radar"))
    dark = ("TOO_DARK_TO_TELL", "error")
    m = _next(con, radar, m, monkeypatch)
    assert not _alerts(con) and dark not in _problems(con), "there was a frost like that before"
    m = _next(con, radar, m, monkeypatch)
    assert not _alerts(con), "if this is a flood, no alert says so"
    assert "less than usual came back. That is frost, a drought, or a flood" in _problems(con)[dark]
    told = notify._trouble(con, con.execute("SELECT * FROM diagnostic WHERE code=?", dark[:1])
                           .fetchall())
    assert told.title == "Woods: frost, drought or a large flood"
    _next(con, radar, m, monkeypatch)
    assert dark not in _problems(con)


def test_how_dark_it_gets_is_learned_when_a_flood_site_is_updated(woods, monkeypatch):
    """What version 2.1 had learned says nothing about it, so the message would never come."""
    con, radar = woods
    monkeypatch.setattr(dem, "hand_m", lambda crs, transform, shape, *a, **k: np.zeros(shape))
    was = radar.newest()
    radar.weather = lambda n: {was + 1: -4.2}.get(n, 0.0)
    flood = type(REGISTRY["s1_ratio_flood"])
    learn = flood.fit_baseline
    with monkeypatch.context() as before:
        before.setattr(flood, "spec", replace(flood.spec, version="2.1"))
        before.setattr(flood, "fit_baseline", lambda *a: {
            k: v for k, v in learn(*a).items() if k != "darkest"})
        m = _watch(con, _site(con, recipe="flood_radar"))
    old = baseline.meta(con, m["baseline_artifact_id"])
    assert old["detector_version"] == "2.1" and old["darkest"] is None
    m = _next(con, radar, m, monkeypatch)
    now = baseline.meta(con, m["baseline_artifact_id"])
    assert now["detector_version"] == flood.spec.version and now["darkest"] > -2.5
    assert ("TOO_DARK_TO_TELL", "error") in _problems(con)


def test_a_site_without_forest_is_told_so(woods):
    con, radar = woods
    radar.trees = lambda shape: np.zeros(shape, bool)
    m = _watch(con, _site(con))
    assert m["baseline_error"].startswith("There is no forest at this site that could be watched")
    assert not m["baseline_artifact_id"]
    assert ("BASELINE_TOO_SHORT", "error") in _problems(con)
    said, = [p for p in status.problems(con) if p["blocking"]]
    assert said["title"] == "No forest at this site" and "“Vegetation loss”" in said["remedy"]


def test_ground_without_trees_is_left_out_and_that_is_said(woods, monkeypatch):
    """Nor does it count for the weather: most of what lies here are fields, and they shine
    whenever it has rained."""
    con, radar = woods

    def west(shape):
        trees = np.zeros(shape, bool)
        trees[:, shape[1] // 5:shape[1] // 2] = True
        return trees
    radar.trees, radar.fields = west, lambda n: 6.0 * (n % 2)
    m = _watch(con, _site(con))
    assert "only watched on 4" in _problems(con)["AREA_EXCLUDED", "info"]
    n = radar.newest() + 1
    radar.felled = [(n, (slice(30, 60), slice(55, 85))), (n + 2, (slice(30, 60), slice(5, 35)))]
    _next(con, radar, m, monkeypatch, images=2)
    assert not _alerts(con), "a harvested field"
    _next(con, radar, m, monkeypatch, images=2)
    first, second = _alerts(con)
    assert second["confidence"] == "confirmed"
    assert "of the ground this method judges could be seen that day" in second["explanation_text"]


def test_an_event_ends_where_no_trees_stand_any_more(woods, monkeypatch, client):
    """The first version watched fields as well. What it had reported there stayed "going on",
    and "not in view" on every image, after the new one had stopped looking."""
    con, radar = woods
    m = _watch(con, _site(con))
    radar.felled = [(radar.newest() + 1, FIELD)]
    m = _next(con, radar, m, monkeypatch, images=2)

    def page():
        event, = client.get("/api/v1/events").json()["items"]
        return event["state"], event["now"], event["blind_since"]
    assert page() == ("open", "seen", 0)
    radar.trees = lambda shape: np.indices(shape)[0] < shape[0] // 2 - 25     # north of it
    site = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    url = f"/api/v1/projects/{site}/methodologies/{m['id']}/relearn"
    assert client.post(url).status_code == 202
    m = _next(con, radar, _work(con, m), monkeypatch, images=2)
    assert page() == ("closed", "unjudged", 0)
    story = client.get(f"/api/v1/alerts/{_alerts(con)[-1]['uuid']}").json()
    assert [s["state"] for s in story["event"]["sightings"]] == ["seen", "seen", "unjudged"]


def test_how_certain_it_has_to_be_can_be_tried_out(woods, monkeypatch, client):
    """The rehearsal of other settings goes by the same rule as the alerts."""
    con, radar = woods
    m = _watch(con, _site(con))
    radar.felled = [(radar.newest() + 1, FIELD)]
    _next(con, radar, m, monkeypatch, images=2)
    uuid = con.execute("SELECT uuid FROM project").fetchone()["uuid"]
    url = f"/api/v1/projects/{uuid}/methodologies/{m['id']}/rehearse"
    got = client.post(url, json={"params": {"confirmation_probability": 0.999}}).json()
    assert (got["now"]["events"], got["now"]["confirmed"]) == (1, 1)
    assert (got["then"]["events"], got["then"]["confirmed"]) == (1, 0)
    assert client.post(url, json={"params": {"confirmation_probability": 0.9999}}).status_code \
        == 400, "no number of images ever makes it that certain"


def test_a_site_watched_with_the_old_version_moves_to_the_new_one(woods, monkeypatch):
    """What somebody chose stays, except for the size: the old one was made for other noise.
    What is normal is learned again, with the map of trees that the old version did not know."""
    con, radar = woods
    with monkeypatch.context() as before:
        before.setattr(type(DET), "spec", replace(DET.spec, version="1.0"))
        m = _watch(con, _site(con))
    learned = m["baseline_artifact_id"]
    con.execute("UPDATE project_methodology SET recipe_version='1.0', params_json=?", (json.dumps({
        "threshold": 0.75, "flag_probability": 0.75, "confirmation_probability": 0.99,
        "min_mapping_unit_m2": 1000, "consecutive_confirmations": 2, "max_slope_deg": 10.0,
        "exit_ratio": 0.8}),))
    assert recipes.upgrade(con) == 1
    m = db.methodology(con, m["project_id"], m["id"])
    kept = json.loads(m["params_json"])
    assert (kept["confirmation_probability"], kept["max_slope_deg"]) == (0.99, 10.0)
    assert kept["min_mapping_unit_m2"] == 5000
    assert not {"flag_probability", "consecutive_confirmations"} & set(kept)
    assert "Smallest change to report" in _problems(con)["METHOD_UPDATED", "info"]
    radar.mapped.clear()
    m = _next(con, radar, m, monkeypatch)
    assert m["baseline_artifact_id"] != learned and radar.mapped
    assert baseline.meta(con, m["baseline_artifact_id"])["detector_version"] \
        == DET.spec.version
