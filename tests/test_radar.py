"""P7 radar path. The one that matters is `test_wishart_false_alarm_rate`: R7's whole
claim is that its threshold is a real false-alarm probability, so the p-values have to
come out uniform on data where nothing changed."""
import numpy as np
import pytest

from snitch import baseline, masks
from snitch.detectors import REGISTRY, S1RatioFlood, WishartOmnibus, _open_water, _otsu

ENL = 4.4
SEED = 20260822
RNG = np.random.default_rng(SEED)


@pytest.fixture(autouse=True)
def _own_noise():
    """The same noise for a test whichever others ran before it."""
    global RNG
    RNG = np.random.default_rng(SEED)


def _speckle(sigma, shape, looks=ENL):
    """Multilook intensity of a homogeneous target: Gamma(L, sigma/L)."""
    return RNG.gamma(looks, sigma / looks, size=shape).astype("float32")


def _stack(n, sigma_vv=0.10, sigma_vh=0.02, shape=(60, 60)):
    return [(float(i * 12), {"VV": _speckle(sigma_vv, shape),
                             "VH": _speckle(sigma_vh, shape)}) for i in range(n)]


# --- R7 -------------------------------------------------------------------

def test_wishart_false_alarm_rate():
    det = WishartOmnibus()
    base = det.fit_baseline(_stack(12), {})
    _, target = _stack(1)[0]
    r = det.score(0.0, target, base, {"threshold": 0.01, "enl": ENL})
    p = r.score[r.valid]
    assert p.size > 3000
    far = float((p <= 0.01).mean())
    # A chi-square approximation with no small-sample correction: the rate must land
    # in the right order of magnitude, not merely "below 1".
    assert 0.002 < far < 0.04, far
    assert 0.3 < float(np.median(p)) < 0.7, "p-values should be roughly uniform"


def test_wishart_detects_a_real_change_and_its_direction():
    det = WishartOmnibus()
    base = det.fit_baseline(_stack(12), {})
    _, target = _stack(1)[0]
    target = {k: v.copy() for k, v in target.items()}
    target["VV"][20:40, 20:40] *= 6.0            # a bright new structure
    target["VH"][20:40, 20:40] *= 6.0
    r = det.score(0.0, target, base, {"threshold": 0.01, "enl": ENL})
    changed = r.score <= 0.01
    assert changed[20:40, 20:40].mean() > 0.8
    assert changed.mean() < 0.2
    # Speckle means a handful of pixels still fall the wrong way at 6x; the direction
    # is a majority statement over the changed area, which is why the pipeline reduces
    # it with a 0.6 fraction rather than demanding unanimity.
    assert r.aux["_loewner"]["increase"][25:35, 25:35].mean() > 0.9
    assert r.aux["_loewner"]["decrease"][25:35, 25:35].mean() < 0.1


def test_wishart_states_expected_false_positives():
    det = WishartOmnibus()
    base = det.fit_baseline(_stack(12), {})
    r = det.score(0.0, _stack(1)[0][1], base, {"threshold": 0.01, "enl": ENL})
    assert r.aux["expected_false_positives"] == round(0.01 * int(r.valid.sum()))
    assert r.notes and "Chance alone makes about" in r.notes[-1]
    assert r.assumptions == [], "true of every image, so no reason to doubt this one"


def test_wishart_polarity_is_declared_so_the_pipeline_compares_the_right_way():
    assert WishartOmnibus.spec.score_polarity == "lower_is_more_change"
    assert WishartOmnibus.spec.default_threshold == 0.01


def _levels(det, stack):
    kept = baseline.Stack(["VV", "VH"])
    for day, data in stack:
        kept.add(day, data)
    try:
        return det.levels(kept.sample(), {})
    finally:
        kept.close()


def _fitted(det, stack, params=None):
    """Learn the way the pipeline does: the shift of whole scenes is worked out first."""
    return det.fit_baseline(stack, {**(params or {}), "_levels": _levels(det, stack)})


def _db(ratio):
    return 10 ** (ratio / 10)


def test_ground_that_is_always_busy_needs_a_larger_change():
    """A car park differs from itself on every pass. Judged by speckle alone it raised an
    alarm on every image."""
    det = WishartOmnibus()

    def scene(day):
        d = {"VV": _speckle(0.10, (60, 60)), "VH": _speckle(0.02, (60, 60))}
        for pol in d:
            d[pol][:, :30] *= _db(RNG.normal(0, 3.5, (60, 30))).astype("float32")
        return d
    base = _fitted(det, [(i * 12.0, scene(i)) for i in range(24)])
    p = det.score(300.0, scene(0), base, {"threshold": 0.01, "enl": ENL}).score
    assert (p[2:-2, 2:28] <= 0.01).mean() < 0.05
    assert (p[2:-2, 32:-2] <= 0.01).mean() < 0.04
    built = scene(0)
    for pol in built:
        built[pol][20:40, 5:25] *= 60
    p = det.score(300.0, built, base, {"threshold": 0.01, "enl": ENL}).score
    assert (p[22:38, 7:23] <= 0.01).mean() > 0.8


def test_frost_over_the_whole_scene_is_not_activity():
    det = WishartOmnibus()
    base = _fitted(det, _stack(16))
    _, target = _stack(1)[0]
    frozen = {k: v * _db(-3) for k, v in target.items()}
    r = det.score(0.0, frozen, base, {"threshold": 0.01, "enl": ENL})
    assert (r.score <= 0.01).mean() < 0.04
    assert any("whole scene" in n or "whole site" in n for n in r.notes), r.notes


def test_a_change_over_a_third_of_the_site_does_not_hide_itself():
    det = WishartOmnibus()
    base = _fitted(det, _stack(16, shape=(80, 80)))
    _, target = _stack(1, shape=(80, 80))[0]
    for pol in target:
        target[pol][:27] *= _db(8)
    r = det.score(0.0, target, base, {"threshold": 0.01, "enl": ENL})
    assert abs(r.aux["scene_shift_db"]["vv"]) < 0.4
    assert (r.score[34:] <= 0.01).mean() < 0.04


# --- R4 -------------------------------------------------------------------

def test_flood_finds_the_drop_not_the_rise():
    det = S1RatioFlood()
    base = _fitted(det, _stack(10), {"polarisation": "VH"})
    _, target = _stack(1)[0]
    target = {k: v.copy() for k, v in target.items()}
    target["VH"][10:30, 10:30] *= 0.1            # flooded: specular, return collapses
    target["VH"][40:56, 40:56] *= 8.0            # brighter: not a flood
    r = det.score(0.0, target, base, {"polarisation": "VH", "threshold": 1.25})
    flooded = r.score >= 1.25
    assert flooded[15:25, 15:25].mean() > 0.9
    assert not flooded[42:54, 42:54].any()
    assert not flooded[:4].any() and not flooded[36:].any()
    assert np.nanmedian(r.aux["_residuals"]["vh_db"][15:25, 15:25]) < -7


def test_frozen_fields_are_not_a_flood():
    """Frost and drought darken every field at once. On a farmland site that opened a
    2,000 hectare "flood" in January, behind which the real one in March went unreported."""
    det = S1RatioFlood()
    base = _fitted(det, _stack(12, shape=(80, 80)))
    _, target = _stack(1, shape=(80, 80))[0]
    frozen = {k: v * _db(-3.5) for k, v in target.items()}
    r = det.score(0.0, frozen, base, {"threshold": 1.25})
    assert not (r.score >= 1.25).any()
    assert r.aux["darker_by_db"] == pytest.approx(3.5, abs=0.4)
    assert r.aux["scene_shift_db"] == -det.WEATHER       # so much of it was taken for the weather
    assert "2.5 dB were left out" in r.notes[0]
    frozen["VH"][20:50, 20:50] *= _db(-8)        # and a flood on such a day still shows
    r = det.score(0.0, frozen, base, {"threshold": 1.25})
    assert (r.score >= 1.25)[25:45, 25:45].mean() > 0.95


def test_rain_on_the_fields_makes_no_flood_of_the_rest():
    """Wet soil returns more. What only stays as it was, or loses a little, is not under water
    because everything around it got brighter."""
    det = S1RatioFlood()
    base = _fitted(det, _stack(12, shape=(80, 80)))
    _, target = _stack(1, shape=(80, 80))[0]
    target["VH"][:] *= _db(3)
    target["VH"][20:50, 20:50] *= _db(-5.5)
    r = det.score(0.0, target, base, {"threshold": 1.25})
    assert not (r.score >= 1.25).any()


@pytest.mark.parametrize("share, swing, found, said", [
    (0.2, 1.3, 0.90, False), (0.4, 1.3, 0.90, False), (0.45, 1.8, 0.85, False),
    (0.7, 1.3, 0.40, True), (1.0, 1.3, 0.40, True)])
def test_a_large_flood_does_not_hide_itself(share, swing, found, said):
    """Oleshky below the Kakhovka dam, 9 June 2023: a quarter of the site was under water. That
    pulled the site's median down, a part of it was taken for weather, and a third of the flood
    was not marked. Where more than half of a site was flooded, nothing was."""
    det, rng = S1RatioFlood(), np.random.default_rng(3)

    def scene():
        """No field returns the same on two dates, whatever the weather."""
        mood = _smooth(rng.normal(0, 1, (160, 160)))
        return {pol: _speckle(level, (160, 160)) * _db(swing * mood)
                for pol, level in (("VV", 0.10), ("VH", 0.025))}
    base = _fitted(det, [(i * 12.0, scene()) for i in range(20)])
    now, wet = scene(), np.zeros((160, 160), bool)
    wet[:, :round(160 * share)] = True
    now["VH"][wet] *= _db(-6.5)
    r = det.score(400.0, now, base, {"threshold": 1.25})
    marked = r.score >= 1.25
    assert marked[wet].mean() > found
    assert not wet.all() or r.aux["darker_by_db"] > 4
    assert share == 1.0 or marked[:, round(160 * share) + 6:].mean() < 0.02
    assert bool(r.notes) == said


def _smooth(noise, reach=8):
    """The same noise at the size of fields, varying by 1."""
    from scipy.ndimage import gaussian_filter
    field = gaussian_filter(noise, reach)
    return field / field.std()


def test_a_field_whose_return_always_swings_is_not_a_flood():
    """The same drop is news on steady ground and ordinary on ground that keeps being
    ploughed, sown and mown."""
    det = S1RatioFlood()

    def scene(swing):
        d = {"VV": _speckle(0.10, (90, 90)), "VH": _speckle(0.02, (90, 90))}
        d["VH"][:, :24] *= _db(swing)
        return d
    base = _fitted(det, [(i * 12.0, scene(3.0 * (-1) ** i)) for i in range(24)])
    now = scene(-5.0)
    now["VH"][30:60, 50:74] *= _db(-5.0)
    r = det.score(400.0, now, base, {"threshold": 1.25})
    assert (r.score >= 1.25)[:, :18].mean() < 0.02
    assert (r.score >= 1.25)[36:54, 56:68].mean() > 0.9


def test_cold_spells_in_the_past_do_not_blur_what_is_normal():
    stack = _stack(24, shape=(80, 80))
    for _, data in stack[::3]:                   # every third image was taken in frost
        for pol in data:
            data[pol] *= _db(-3.5)
    flood, activity = S1RatioFlood(), WishartOmnibus()
    levels = _levels(flood, stack)["VH"]
    frozen = np.arange(24) % 3 == 0
    assert levels[frozen].mean() - levels[~frozen].mean() == pytest.approx(-3.5, abs=0.2)
    assert np.median(_fitted(flood, stack)["sigma"]["VH"]) < 0.6
    assert np.median(_fitted(activity, stack)["coef"]["UNREST"]) < 1.3


def test_flood_baseline_ignores_one_flooded_reference_date():
    det = S1RatioFlood()
    stack = _stack(10)
    stack[4][1]["VH"][:] *= 0.05                 # one flooded date in the reference
    flooded, clean = _fitted(det, stack), _fitted(det, _stack(10))
    assert abs(np.nanmedian(flooded["coef"]["VH"][0] - clean["coef"]["VH"][0])) < 1.0


# --- open water, for every method that takes the weather out ---------------

def _coast(rng, land, wind=0.0, weather=0.0, moved=0.0):
    """One image of land and water. The wind roughens or smooths the water and nothing else."""
    out = {}
    for pol, field, sea in (("VV", -10.0, -19.0), ("VH", -16.0, -26.0)):
        level = np.where(land, field + weather, sea + wind) + moved
        out[pol] = (_db(level) * rng.gamma(ENL, 1 / ENL, land.shape)).astype("float32")
    return out


@pytest.fixture(scope="module")
def bay():
    """Land on the left, and more sea than land. No two days are as windy."""
    rng, land = np.random.default_rng(5), np.ones((160, 160), bool)
    land[:, 72:] = False
    return land, [(i * 12.0, _coast(rng, land, rng.normal(0, 2.5), rng.normal(0, 0.5)))
                  for i in range(20)]


def test_a_calm_sea_does_not_hide_a_flood(bay):
    """When the wind dies down the sea gets darker, all of it. That passed for a frost over the
    whole site, and most of the flood beside it for a part of that."""
    land, stack = bay
    det, wet = S1RatioFlood(), np.zeros(land.shape, bool)
    wet[50:110, 10:60] = True
    base = _fitted(det, stack)
    for wind in (-4.0, 0.0, 4.0):
        now = _coast(np.random.default_rng(8), land, wind, moved=np.where(wet, -5.0, 0.0))
        r = det.score(400.0, now, base, {"threshold": 1.25})
        marked = r.score >= 1.25
        assert marked[56:104, 16:54].mean() > 0.85, wind
        assert marked[:44].mean() < 0.01 and marked[:, 72:].mean() < 0.01, wind
        assert not r.aux["too_dark_to_tell"], wind


def test_a_river_tells_that_a_large_flood_is_no_frost():
    """Two thirds of the land are under water. Asked alone it would say that everything has got
    darker. But the river returns what it always does."""
    rng, land = np.random.default_rng(6), np.ones((160, 160), bool)
    land[:, 96:] = False
    det, wet = S1RatioFlood(), np.zeros(land.shape, bool)
    wet[:, :66] = True
    base = _fitted(det, [(i * 12.0, _coast(rng, land, rng.normal(0, 1.5))) for i in range(20)])
    r = det.score(400.0, _coast(rng, land, moved=np.where(wet, -5.0, 0.0)), base,
                  {"threshold": 1.25})
    assert (r.score >= 1.25)[:, 6:60].mean() > 0.85 and not r.notes


@pytest.mark.parametrize("fallen, dark", [(-1.0, False), (-3.2, False), (-5.0, True)])
def test_darker_than_ever_may_be_a_flood_or_not(fallen, dark):
    """Khairpur Nathan Shah, August 2022, and the valley of the Platte in March 2019: nearly all the
    land in sight was under water, which looks like frost. The year before tells how dark frost
    gets there. Anything darker cannot be told, and that has to be said."""
    det, stack = S1RatioFlood(), _stack(20, shape=(80, 80))
    for pol in ("VV", "VH"):
        stack[5][1][pol] *= _db(-3.5)            # one frozen day
    base = _fitted(det, stack)
    assert base["darkest"] == pytest.approx(-3.5, abs=0.15)
    now = {pol: v * _db(fallen) for pol, v in _stack(1, shape=(80, 80))[0][1].items()}
    r = det.score(400.0, now, base, {"threshold": 1.25})
    assert r.aux["too_dark_to_tell"] is dark
    assert r.aux["darker_by_db"] == pytest.approx(-fallen, abs=0.15)
    assert any("cannot tell which it is" in n for n in r.notes) is dark
    del base["darkest"]                          # learned before this was asked
    assert not det.score(400.0, now, base, {"threshold": 1.25}).aux["too_dark_to_tell"]


def test_waves_are_no_activity_in_a_harbour(bay):
    """The wind moved the middle of the site up and down, and the quay lay the other way."""
    land, stack = bay
    det, yard = WishartOmnibus(), np.s_[60:80, 20:40]
    base = _fitted(det, stack)
    for wind in (-4.0, 4.0):
        now = _coast(np.random.default_rng(9), land, wind)
        for pol in now:
            now[pol][yard] *= _db(6.0)
        busy = det.score(0.0, now, base, {"threshold": 0.01, "enl": ENL}).score <= 0.01
        assert busy[yard].mean() > 0.6, wind
        busy[yard] = False
        assert busy[land].mean() < 0.04 and busy[~land].mean() < 0.04, wind


def test_sand_is_as_dark_as_water_but_no_wind_moves_it():
    shape = (40, 40)
    water, sand = (_open_water(np.full(shape, vh), np.full(shape, spread))
                   for vh, spread in ((-26.0, 2.5), (-26.0, 0.6)))
    fields = _open_water(np.full(shape, -16.0), np.full(shape, 2.5))
    assert water.all() and not sand.any() and not fields.any()


def test_what_was_learned_before_water_was_told_apart_still_serves(bay):
    land, stack = bay
    det = WishartOmnibus()
    base = _fitted(det, stack)
    del base["coef"]["WATER"]
    r = det.score(0.0, _coast(np.random.default_rng(9), land), base, {"enl": ENL})
    assert r.valid.all() and (r.score <= 0.01).mean() < 0.04


def test_otsu_mode_derives_and_records_a_threshold():
    det = S1RatioFlood()
    base = _fitted(det, _stack(12))
    _, target = _stack(1)[0]
    target = {k: v.copy() for k, v in target.items()}
    target["VH"][:24] *= 0.08
    r = det.score(0.0, target, base, {"polarisation": "VH", "threshold_mode": "otsu"})
    t = r.aux["derived_threshold"]
    assert 1.05 < t < 2.0, t
    assert (r.score >= t)[2:20].mean() > 0.9
    assert (r.score >= t)[30:].mean() < 0.05


def test_otsu_falls_back_loudly_when_the_scene_is_unimodal():
    det = S1RatioFlood()
    base = _fitted(det, _stack(10))
    r = det.score(0.0, _stack(1)[0][1], base, {"threshold_mode": "otsu"})
    # a unimodal scene still yields a split; what must not happen is silence
    assert r.aux["threshold_mode"] == "otsu"
    assert "derived_threshold" in r.aux or any("Otsu" in n for n in r.notes)


def test_otsu_refuses_a_sample_too_small_to_split():
    assert _otsu(np.arange(10, dtype="float64")) is None


# --- masks and the orbit rule ---------------------------------------------

def test_unavailable_masks_are_reported_as_none_not_as_zero():
    data = {"VV": np.ones((8, 8), "float32"), "VH": np.ones((8, 8), "float32"),
            "_crs": "EPSG:32721", "_transform": None}
    invalid, summary, vf = masks.apply_chain(data, ["slope", "hand"], {})
    assert summary["hand"] is None                 # never computed in v1
    assert summary["slope"] is None                # no AOI/transform to fetch a DEM
    assert vf == 1.0 and not invalid.any()


def test_slope_mask_excludes_steep_ground(monkeypatch):
    slope = np.zeros((8, 8), "float32")
    slope[:3] = 20.0
    monkeypatch.setattr("snitch.dem.slope_deg", lambda *a, **k: slope)
    data = {"VV": np.ones((8, 8), "float32"),
            "_crs": "EPSG:32721", "_transform": object()}
    m = masks.slope(data, {"_aoi": {"type": "Point", "coordinates": [0, 0]},
                           "max_slope_deg": 5.0})
    assert m[:3].all() and not m[3:].any()


def test_orbit_rule_rejects_every_path_not_just_polling():
    from snitch.pipeline import _orbit_reason

    project = {"s1_relative_orbit": 10, "s1_pass_direction": "DESCENDING"}
    recipe = {"sensor": "S1"}
    ok = type("S", (), {"relative_orbit": 10, "pass_direction": "DESCENDING"})()
    wrong_orbit = type("S", (), {"relative_orbit": 24, "pass_direction": "DESCENDING"})()
    wrong_pass = type("S", (), {"relative_orbit": 10, "pass_direction": "ASCENDING"})()
    assert _orbit_reason(project, recipe, ok) is None
    assert "relative orbit" in _orbit_reason(project, recipe, wrong_orbit)
    assert "pass direction" in _orbit_reason(project, recipe, wrong_pass)
    assert _orbit_reason(project, {"sensor": "S2"}, wrong_orbit) is None


@pytest.mark.parametrize("rid", ["flood_radar", "site_activity_radar"])
def test_radar_recipes_resolve_to_a_registered_detector(rid):
    from snitch.recipes import REGISTRY as RECIPES

    r = RECIPES[rid]
    det = REGISTRY[r["detector"]]
    assert r["sensor"] == "S1" == det.spec.sensor
    assert set(det.spec.required_bands) <= set(r["bands"])
    assert r["defaults"]["threshold"] == det.spec.default_threshold
    assert any("every six to twelve days" in x for x in r["limitations"]), "or silence misleads"
