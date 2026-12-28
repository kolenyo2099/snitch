"""Optical and forest methods on synthetic scenes: the change they are for, and next to it
the everyday thing that looks like it."""
from pathlib import Path

import numpy as np
import pytest

from snitch import seasons
from snitch.detectors import (
    BuiltupDual, DNBR, MNDWIExtent, RaddProbabilistic, REGISTRY, SeasonalDistance,
)
from snitch.recipes import REGISTRY as RECIPES

SEED = 8222026
RNG = np.random.default_rng(SEED)


@pytest.fixture(autouse=True)
def _own_noise():
    """The same noise for a test whichever others ran before it."""
    global RNG
    RNG = np.random.default_rng(SEED)
YEAR = 365.25


def _from_index(value, a=0.3):
    return a * (1 - value) / (1 + value)


def _scene(shape=(40, 40), noise=0.004, **bands):
    """Reflectances with a little noise, as numbers or arrays."""
    return {b: (np.broadcast_to(np.asarray(v, "float32"), shape)
                + RNG.normal(0, noise, shape)).astype("float32") for b, v in bands.items()}


def _years(make, n=24, every=30.0):
    return [(i * every, make(i * every)) for i in range(n)]


# --- the seasonal normal ---------------------------------------------------

def test_the_normal_follows_the_season_and_ignores_an_odd_date():
    days = np.arange(0, 720, 20.0)
    truth = 0.4 + 0.2 * np.cos(2 * np.pi * days / YEAR)
    y = np.repeat(truth[:, None, None], 4, axis=2) + RNG.normal(0, 0.01, (len(days), 1, 4))
    y[7] = 0.0                                          # a cloud that nobody masked
    y[:, 0, 3] = np.nan
    y[:4, 0, 3] = 0.5                                   # seen four times, never again
    coef, spread = seasons.learn(days, y)
    summer = 5 * YEAR + 180
    assert np.allclose(seasons.expected(coef, summer)[0, :3],
                       0.4 + 0.2 * np.cos(2 * np.pi * summer / YEAR), atol=0.02)
    assert (spread[0, :3] < 0.02).all()
    assert np.isnan(coef[:, 0, 3]).all() and np.isnan(spread[0, 3])


# --- fire ------------------------------------------------------------------

def _forest(day=0.0, **over):
    return _scene(**{"B03": 0.04, "B8A": 0.30, "B12": _from_index(0.60), **over})


def _square(inside, outside, shape=(40, 40)):
    a = np.full(shape, outside, "float32")
    a[10:30, 10:30] = inside
    return a


def test_dnbr_detects_a_burn_and_counts_severity_classes():
    det = DNBR()
    base = det.fit_baseline(_years(_forest), {})
    r = det.score(800, _forest(B8A=_square(0.12, 0.30), B12=_square(0.17, 0.075)), base, {})
    assert np.nanmedian(r.score[12:28, 12:28]) > 700
    assert np.nanmax(r.score[:8]) < 100
    assert r.aux["severity_pixel_counts"]["high"] > 380
    assert sum(r.aux["severity_pixel_counts"].values()) == 1600


def test_vegetation_that_only_dries_out_has_not_burnt():
    det = DNBR()
    base = det.fit_baseline(_years(_forest), {})
    # Shortwave infrared doubles as leaves lose water; near-infrared hardly moves.
    r = det.score(800, _forest(B8A=_square(0.28, 0.30), B12=_square(0.15, 0.075)), base, {})
    assert np.nanmax(r.score) < 100
    assert np.nanmedian(r.aux["_residuals"]["nbr"][12:28, 12:28]) < -0.25   # yet it dropped


def test_a_lake_has_not_burnt_whatever_its_burn_ratio_says():
    det = DNBR()
    lake = {"B03": 0.05, "B8A": 0.030, "B12": 0.010}
    base = det.fit_baseline(_years(lambda d: _scene(noise=0.002, **lake)), {})
    r = det.score(800, _scene(noise=0.002, B03=0.05, B8A=0.015, B12=0.03), base, {})
    assert np.nanmax(r.score) < 100
    # Nor has a field that is under water now.
    base = det.fit_baseline(_years(_forest), {})
    r = det.score(800, _forest(B03=0.06, B8A=0.03, B12=0.02), base, {})
    assert np.nanmax(r.score) < 100


def test_a_burn_is_measured_against_unburnt_ground_on_the_same_day():
    """A dry year lowers the ratio everywhere. That part is not the fire's."""
    det = DNBR()
    base = det.fit_baseline(_years(_forest), {})
    dry = _from_index(0.52)
    burnt = det.score(800, _forest(B8A=_square(0.12, 0.30), B12=_square(0.17, dry)), base, {})
    wet = det.score(800, _forest(B8A=_square(0.12, 0.30), B12=_square(0.17, 0.075)), base, {})
    assert 60 < burnt.aux["unburnt_drift"] <= 100
    gap = np.nanmedian(wet.score[12:28, 12:28]) - np.nanmedian(burnt.score[12:28, 12:28])
    assert gap == pytest.approx(burnt.aux["unburnt_drift"] - wet.aux["unburnt_drift"], abs=15)


def test_dnbr_compares_with_the_same_time_of_year_and_accepts_custom_breaks():
    det = DNBR()

    def seasonal(day):
        return _forest(B12=_from_index(0.50 + 0.15 * np.cos(2 * np.pi * day / YEAR)))
    base = det.fit_baseline(_years(seasonal, 36), {})
    r = det.score(3 * YEAR + 182, seasonal(3 * YEAR + 182), base,
                  {"severity_breaks": [-300, -120, 80, 250, 400, 600]})
    assert np.nanmax(r.score) < 100
    assert abs(np.nanmedian(r.aux["_residuals"]["nbr"])) < 0.02
    assert r.aux["severity_breaks"][2] == 80


# --- water -----------------------------------------------------------------

def _water_scene(water, noise=0.003):
    return _scene(water.shape, noise, B03=np.where(water, 0.08, 0.06),
                  B08=np.where(water, 0.03, 0.28), B11=np.where(water, 0.01, 0.20))


def _lake(rows=slice(10, 30)):
    water = np.zeros((40, 40), bool)
    water[rows, 10:30] = True
    return water


def test_water_is_scored_as_a_share_of_what_is_normal_here():
    det = MNDWIExtent()
    base = det.fit_baseline(_years(lambda d: _water_scene(_lake())), {})
    r = det.score(800, _water_scene(_lake(slice(5, 30))), base, {})
    assert r.direction == {"water_extent": "increase", "fraction": pytest.approx(0.25)}
    assert np.allclose(r.score[5:10, 10:30], 0.25)
    assert not r.score[:5].any() and not r.score[12:28, 12:28].any()
    assert r.aux["usual_water_pixels"] == 400
    r = det.score(800, _water_scene(_lake(slice(20, 30))), base, {})
    assert r.direction == {"water_extent": "decrease", "fraction": pytest.approx(-0.5)}
    assert np.allclose(r.score[10:20, 10:30], 0.5)


def test_only_ground_that_moved_the_same_way_as_the_whole_carries_the_score():
    """A lake that gains more on one side than it loses on the other has grown, and the
    alert outlines what it gained."""
    det = MNDWIExtent()
    base = det.fit_baseline(_years(lambda d: _water_scene(_lake())), {})
    r = det.score(800, _water_scene(_lake(slice(12, 38))), base, {})
    assert r.direction == {"water_extent": "increase", "fraction": pytest.approx(0.30)}
    assert (r.aux["gained_pixels"], r.aux["lost_pixels"]) == (160, 40)
    assert np.allclose(r.score[30:38, 10:30], 0.30) and not r.score[10:12].any()


def test_a_shore_that_always_moves_is_not_news():
    det = MNDWIExtent()
    tops = [4, 9, 14] * 10                      # low, middle and high water, over and over
    stack = [(i * 37.0, _water_scene(_lake(slice(top, 30)))) for i, top in enumerate(tops)]
    base = det.fit_baseline(stack, {})
    for top in (4, 14):
        assert not det.score(1115, _water_scene(_lake(slice(top, 30))), base, {}).score.any()
    flood = det.score(1115, _water_scene(_lake(slice(0, 40))), base, {})
    assert flood.score[:4, 10:30].all() and flood.score[30:, 10:30].all()


def test_snow_and_cloud_are_not_water():
    """Both have a high water index, and both are bright in near-infrared."""
    det = MNDWIExtent()
    base = det.fit_baseline(_years(lambda d: _water_scene(_lake())), {})
    snow = _water_scene(_lake())
    for band, value in (("B03", 0.7), ("B08", 0.6), ("B11", 0.1)):
        snow[band][30:] = value
    assert not det.score(800, snow, base, {}).score.any()


# --- construction ----------------------------------------------------------

def _built_scene(changed=False, brown=0.0):
    noise = RNG.normal(0, 0.006, (36, 36)).astype("float32")
    d = {b: v + noise for b, v in {
        "B02": 0.08 + brown / 2, "B03": 0.09 + brown / 2, "B04": 0.10 + brown / 2,
        "B08": 0.34 - brown, "B11": 0.20 + brown, "B12": 0.15}.items()}
    if changed:
        for b, rise in (("B02", 0.12), ("B03", 0.12), ("B04", 0.12), ("B11", 0.22)):
            d[b][10:26, 10:26] += rise
    return {b: v.astype("float32") for b, v in d.items()}


def test_construction_requires_both_index_and_brightness_to_rise():
    det = BuiltupDual()
    base = det.fit_baseline(_years(lambda d: _built_scene()), {})
    assert np.nanmedian(det.score(800, _built_scene(changed=True), base, {})
                        .score[12:24, 12:24]) > 5
    unchanged = det.score(801, _built_scene(), base, {})
    assert (unchanged.score >= 3).mean() < 0.01
    assert unchanged.aux["streams"] == ["optical"]


def test_the_seasons_neither_hide_construction_nor_look_like_it():
    """Grass that browns every winter used to widen "normal" until a factory fitted in."""
    det = BuiltupDual()

    def brown(day):
        return 0.06 * np.cos(2 * np.pi * day / YEAR)
    base = det.fit_baseline(_years(lambda d: _built_scene(brown=brown(d)), 30), {})
    for day in (3 * YEAR, 3 * YEAR + 182):
        r = det.score(day, _built_scene(changed=True, brown=brown(day)), base, {})
        assert (r.score[12:24, 12:24] >= 3).mean() > 0.95
        assert (r.score[:8] >= 3).mean() < 0.02


def _radar(vv=0.08, vh=0.02, shape=(36, 36)):
    return {"VV": RNG.gamma(4.4, vv / 4.4, shape).astype("float32"),
            "VH": RNG.gamma(4.4, vh / 4.4, shape).astype("float32")}


def test_construction_fuses_radar_and_marks_cross_stream_agreement():
    det = BuiltupDual()
    base = det.fit_baseline(_years(lambda d: _built_scene()), {})
    stack = _years(lambda d: _radar(), 16)
    radar = det.fit_radar_baseline(stack, det.radar_levels(stack))
    base["coef"].update(radar["coef"])
    base["sigma"].update(radar["sigma"])
    base["coef"]["_RADAR_COUNT"] = np.full((1, 36, 36), 16, "float32")
    base["sigma"]["_RADAR_COUNT"] = np.zeros((36, 36), "float32")
    target = {**_built_scene(changed=True), **_radar()}
    for pol in ("VV", "VH"):
        target[pol][10:26, 10:26] *= 8
    r = det.score(800, target, base, {})
    assert r.aux["_cross_stream_agreement"][12:24, 12:24].mean() > 0.95
    assert r.aux["streams"] == ["optical", "radar"]
    assert r.aux["radar_baseline_n_obs"] == 16


# --- anything at all -------------------------------------------------------

USUAL = {"B02": 0.04, "B03": 0.07, "B04": 0.06, "B08": 0.32, "B11": 0.20, "B12": 0.11}


def test_general_change_finds_the_patch_and_leaves_the_rest():
    det = SeasonalDistance()

    def scene(day, **over):
        green = 0.08 * np.cos(2 * np.pi * day / YEAR)
        return _scene(noise=0.006, **{**USUAL, "B08": 0.32 + green, **over})
    base = det.fit_baseline(_years(scene, 30), {})
    day = 3 * YEAR + 182
    quiet = det.score(day, scene(day), base, {})
    assert (quiet.score >= 3).mean() < 0.01
    changed = scene(day)
    for band, step in (("B02", 0.06), ("B03", 0.07), ("B04", 0.10), ("B08", -0.06)):
        changed[band][14:30, 14:30] += step
    r = det.score(day, changed, base, {})
    assert (r.score[14:30, 14:30] >= 3).mean() > 0.95
    assert (r.score[:10] >= 3).mean() < 0.01
    assert np.nanmedian(r.aux["_residuals"]["ndvi"][14:30, 14:30]) < -0.2


def test_neither_one_odd_band_nor_haze_over_everything_counts_as_change():
    det = SeasonalDistance()
    base = det.fit_baseline(_years(lambda d: _scene(noise=0.006, **USUAL)), {})
    odd = _scene(noise=0.006, **USUAL)
    odd["B12"][10:30, 10:30] += 0.5
    assert (det.score(800, odd, base, {}).score >= 3).mean() < 0.01
    hazy = {b: v + 0.018 for b, v in _scene(noise=0.006, **USUAL).items()}
    assert (det.score(800, hazy, base, {}).score >= 3).mean() < 0.01


def test_the_shadow_of_an_unseen_cloud_is_not_a_change_but_dark_water_is():
    det = SeasonalDistance()
    base = det.fit_baseline(_years(lambda d: _scene(noise=0.006, **USUAL)), {})
    now = _scene(noise=0.006, **USUAL)
    for band in now:
        now[band][4:18, 4:18] *= 0.45
    water = {"B02": 0.05, "B03": 0.06, "B04": 0.05, "B08": 0.03, "B11": 0.015, "B12": 0.01}
    for band, value in water.items():
        now[band][24:38, 24:38] = value + (now[band][24:38, 24:38] - USUAL[band])
    score = det.score(800, now, base, {}).score
    assert (score[4:18, 4:18] >= 3).mean() < 0.02
    assert (score[24:38, 24:38] >= 3).mean() > 0.95


# --- forest, by radar ------------------------------------------------------

def _radar_stack(n=16, shape=(42, 42)):
    return [(float(i), {
        "VV": RNG.lognormal(np.log(0.10), 0.12, shape).astype("float32"),
        "VH": RNG.lognormal(np.log(0.025), 0.12, shape).astype("float32"),
    }) for i in range(n)]


def test_radd_probability_finds_backscatter_collapse_only():
    det = RaddProbabilistic()
    base = det.fit_baseline(_radar_stack(), {})
    assert all(s.ndim == 2 for s in base["sigma"].values())
    target = _radar_stack(1)[0][1]
    target = {k: v.copy() for k, v in target.items()}
    for pol in ("VV", "VH"):
        target[pol][12:30, 12:30] *= 0.15
    r = det.score(30, target, base, {})
    assert np.nanmedian(r.score[14:28, 14:28]) > 0.95
    outside = np.concatenate([r.score[:8].ravel(), r.score[34:].ravel()])
    assert np.nanpercentile(outside, 95) < 0.75


def test_radd_accumulates_the_previous_probability_as_bayesian_prior():
    det = RaddProbabilistic()
    base = det.fit_baseline(_radar_stack(), {})
    target = _radar_stack(1)[0][1]
    for pol in ("VV", "VH"):
        target[pol][12:30, 12:30] *= 0.55
    first = det.score(30, target, base, {})
    second = det.score(36, target, base, {"_previous_probability": first.score})
    a = np.nanmedian(first.score[14:28, 14:28])
    b = np.nanmedian(second.score[14:28, 14:28])
    assert b > a
    assert second.aux["previous_probability_used"] is True


def test_every_recipe_resolves_to_a_compatible_detector():
    code = "".join(p.read_text() for p in (Path(__file__).parent.parent / "snitch").glob("*.py"))
    # Eight local recipes plus the Earth Engine PWTT lane.
    assert len(RECIPES) == 9
    for recipe in RECIPES.values():
        det = REGISTRY[recipe["detector"]]
        assert recipe["sensor"] == det.spec.sensor
        assert set(det.spec.required_bands) <= set(recipe["bands"])
        assert recipe["defaults"]["threshold"] == det.spec.default_threshold
        # A setting that no code reads is a promise nobody keeps.
        assert [k for k in recipe["defaults"] if f'"{k}"' not in code] == [], recipe["id"]
