"""Detectors against synthetic arrays with known injected change (spec §18)."""
import numpy as np
import pytest

from snitch.detectors import HarmonicResidual


def _scene(ndvi: np.ndarray, nbr: np.ndarray | None = None) -> dict:
    """What a satellite would see: B04, B08 and B12 with these indices, or with the same one
    twice."""
    b08 = np.full_like(ndvi, 0.3)
    red, swir = (b08 * (1 - x) / (1 + x) for x in (ndvi, ndvi if nbr is None else nbr))
    return {"B04": red, "B08": b08, "B12": swir}


def _usual(day: float) -> float:
    return 0.7 + 0.15 * np.sin(2 * np.pi * day / 365.25)


def _series(n=48, shape=(32, 32), seed=0, noise=0.01):
    rng = np.random.default_rng(seed)
    return [(i * 12.0, np.full(shape, _usual(i * 12.0)) + rng.normal(0, noise, shape))
            for i in range(n)]


DET = HarmonicResidual()


def _learned(series):
    return DET.fit_baseline([(day, _scene(ndvi)) for day, ndvi in series], {})


def _less(ndvi, share):
    """Ground that has lost this share of its green, by both indices."""
    return _scene(ndvi - share * (ndvi - 0.15), ndvi - share * ndvi)


def test_detects_injected_clearing_and_leaves_the_rest_alone():
    series = _series()
    day, ndvi = series[40]
    ndvi = ndvi.copy()
    ndvi[8:20, 8:20] -= 0.45                   # a clearing in the middle
    r = DET.score(day, _scene(ndvi), _learned(series[:40]), {})

    changed = r.score[8:20, 8:20]
    unchanged = np.concatenate([r.score[:8].ravel(), r.score[24:].ravel()])
    assert np.nanmedian(changed) > 5, "injected clearing must score well above 3 sigma"
    assert np.nanmax(unchanged) < 1, "unchanged pixels must not fire"
    # Of the two indices the one counts that lost less. Bare ground has a burn ratio of 0.
    lost = -np.median(r.aux["_residuals"]["green"][8:20, 8:20])
    assert lost == pytest.approx(0.45 / _usual(day), abs=0.02)


def test_no_change_scores_below_threshold():
    series = _series(seed=1)
    day, ndvi = series[41]
    r = DET.score(day, _scene(ndvi), _learned(series[:40]), {})
    assert np.nanmax(r.score) < 1


def test_what_changed_slowly_while_it_learned_does_not_go_on_for_ever():
    """A forest that grew denser for two years was expected to be greener than green three years
    later, and counted as lost."""
    grew = [(day, ndvi + 0.05 * day / 365.25) for day, ndvi in _series(n=60)]
    day, _ = _series(n=150)[-1]
    now = np.full((32, 32), _usual(day) + 0.1)
    assert np.nanmax(DET.score(day, _scene(now), _learned(grew), {}).score) < 1


@pytest.mark.parametrize("share, marked", [(0.22, False), (0.27, True)])
def test_a_quarter_of_the_green_has_to_be_gone(share, marked):
    series = _series()
    day = series[40][0]
    now = _less(np.full((32, 32), _usual(day)), np.where(np.arange(32) < 8, share, 0.0))
    score = DET.score(day, now, _learned(series[:40]), {}).score
    assert np.all((score[:, :8] >= 3) == marked) and np.nanmax(score[:, 8:]) < 1


def test_ground_that_varies_a_lot_has_to_lose_more():
    """Pasture that is green in one week and brown in the next loses a third all the time."""
    series = _series(noise=0.12)
    day, base = series[40][0], _learned(series[:40])
    some = np.arange(32) < 8

    def marked(share):
        now = _less(np.full((32, 32), _usual(day)), np.where(some, share, 0.0))
        return np.mean(DET.score(day, now, base, {}).score[:, some] >= 3)
    assert marked(0.35) < 0.05 and marked(0.9) > 0.95


def test_what_the_whole_site_loses_is_weather_and_a_clearing_in_it_is_not():
    series = _series()
    day, base = series[40][0], _learned(series[:40])
    dry = np.full((32, 32), 0.14)
    dry[8:20, 8:20] = 0.8
    r = DET.score(day, _less(np.full((32, 32), _usual(day)), dry), base, {})
    assert np.nanmin(r.score[8:20, 8:20]) > 3 and np.nanmax(np.delete(r.score, np.s_[8:20], 0)) < 1
    assert r.aux["green_lost_everywhere"]["ndvi"] == pytest.approx(0.14, abs=0.02)
    # A small site can be cleared as a whole. That is no weather.
    gone = DET.score(day, _less(np.full((32, 32), _usual(day)), 0.8), base, {})
    assert np.nanmin(gone.score) > 3 and gone.aux["green_lost_everywhere"]["ndvi"] == 0.15


def test_one_index_alone_shows_no_loss():
    """Thin smoke lowers the vegetation index and not the burn ratio, wet ground after a flood
    the other way round."""
    series = _series()
    day, base = series[40][0], _learned(series[:40])
    usual = np.full((32, 32), _usual(day))
    half = np.where(np.arange(32) < 8, usual / 2, usual)
    for one, other in ((half, usual), (usual, half)):
        assert np.nanmax(DET.score(day, _scene(one, other), base, {}).score) < 1


def test_bare_ground_has_nothing_to_lose():
    rng = np.random.default_rng(5)
    bare = [(i * 12.0, 0.2 + rng.normal(0, 0.005, (32, 32))) for i in range(40)]
    r = DET.score(480.0, _scene(np.full((32, 32), 0.05)), _learned(bare), {})
    assert np.nanmax(r.score) <= 0 and r.valid.all()


def test_nan_input_propagates_rather_than_filling():
    series = _series(seed=2)
    day, ndvi = series[41]
    ndvi = ndvi.copy()
    ndvi[0:4, :] = np.nan
    r = DET.score(day, _scene(ndvi), _learned(series[:40]), {})
    assert np.isnan(r.score[0:4, :]).all()
    assert not r.valid[0:4, :].any()


def test_short_baseline_emits_a_note():
    series = _series(n=10, seed=3)
    r = DET.score(200.0, _scene(series[-1][1]), _learned(series), {})
    assert r.notes[0].startswith("What is normal here was learned from only 10 images;")
