"""Learning from a stack of scenes that is larger than memory, and keeping the result."""
import numpy as np
import pytest
from rasterio.transform import from_origin

from snitch import baseline as bl, db
from snitch.detectors import REGISTRY

SEED = 5
RNG = np.random.default_rng(SEED)


@pytest.fixture(autouse=True)
def _own_noise():
    """The same noise for a test whichever others ran before it."""
    global RNG
    RNG = np.random.default_rng(SEED)
SHAPE = (50, 40)


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    con = db.connect()
    yield con
    con.close()


def stack_of(bands, dates=14, packed=False, gaps=0.05, scale=0.2):
    stack = bl.Stack(bands, packed=packed)
    scenes = {}
    for i in RNG.permutation(dates):
        data = {b: (scale * RNG.gamma(4.4, 1 / 4.4, SHAPE)).astype("float32") for b in bands}
        for plane in data.values():
            plane[RNG.random(SHAPE) < gaps] = np.nan
        stack.add(float(i * 12), data)
        scenes[float(i * 12)] = data
    return stack, scenes


@pytest.mark.parametrize("packed", [False, True])
def test_scenes_come_back_in_order_with_their_gaps(packed):
    stack, scenes = stack_of(["B04", "B08"], packed=packed)
    back = stack.read()
    assert [day for day, _ in back] == sorted(scenes)
    for day, data in back:
        for band, plane in data.items():
            assert np.array_equal(np.isnan(plane), np.isnan(scenes[day][band]))
            assert np.nanmax(np.abs(plane - scenes[day][band])) <= (6e-5 if packed else 0)
    stack.close()


def test_ground_can_be_taken_out_of_one_scene():
    stack, _ = stack_of(["B04", "B08"], packed=True, gaps=0)
    where = np.zeros(SHAPE, bool)
    where[10:20, 5:15] = True
    first = stack.order()[0]
    stack.blank(first, where)
    (_, oldest), (_, second) = stack.read()[:2]
    assert all(np.array_equal(np.isnan(v), where) for v in oldest.values())
    assert not np.isnan(second["B04"]).any()
    stack.close()


def test_scenes_on_another_grid_are_refused():
    stack, _ = stack_of(["VV"])
    with pytest.raises(ValueError, match="grid"):
        stack.add(999.0, {"VV": np.zeros((3, 3), "float32")})
    stack.close()


def test_a_sample_covers_every_scene_and_all_of_the_site():
    stack, scenes = stack_of(["VV", "VH"])
    sample = stack.sample()
    assert [day for day, _ in sample] == sorted(scenes)
    assert sample[0][1]["VV"].shape == (10, 8)
    assert sample[3][1]["VH"][2, 1] == pytest.approx(
        np.nanmean(scenes[36.0]["VH"][10:15, 5:10]))
    thinned = stack.sample(most=20)
    np.testing.assert_array_equal(thinned[3][1]["VH"], sample[3][1]["VH"][::2, ::2])
    stack.close()


def test_a_site_smaller_than_one_block_can_still_be_sampled():
    stack = bl.Stack(["VV"])
    stack.add(1.0, {"VV": np.full((3, 7), 2.0, "float32")})
    assert np.array_equal(stack.sample()[0][1]["VV"], [[2.0]])
    stack.close()


@pytest.mark.parametrize("method, bands, scale", [
    ("s1_ratio_flood", ["VV", "VH"], 0.1), ("wishart_omnibus", ["VV", "VH"], 0.1),
    ("harmonic_residual", ["B04", "B08", "B12"], 0.2),
    ("mndwi_extent", ["B03", "B08", "B11"], 0.2)])
def test_strips_give_the_same_answer_as_the_whole_site(method, bands, scale):
    """A site is read a few rows at a time. A method that averages over 50 m must still see
    across the edge of a strip, and one that judges whole scenes must see whole scenes."""
    det = REGISTRY[method]
    stack, _ = stack_of(bands, scale=scale)
    params = {}
    if hasattr(det, "levels"):
        params["_levels"] = det.levels(stack.sample(), {})
    whole = det.fit_baseline(stack.read(), params)
    strips = bl.fit(lambda scenes: det.fit_baseline(scenes, params), stack,
                    budget=len(stack) * SHAPE[1] * 4 * len(bands) * 7,      # seven rows
                    reach=det.spec.kernel_radius_px)
    for group in ("coef", "sigma"):
        assert strips[group].keys() == whole[group].keys()
        for name in whole[group]:
            np.testing.assert_allclose(strips[group][name], whole[group][name], atol=2e-4,
                                       err_msg=f"{group} {name}")
    stack.close()


def test_a_baseline_is_stored_with_the_look_of_the_site(con):
    plane = RNG.random(SHAPE).astype("float32")
    fitted = {"harmonics": 2, "n_obs": 31, "day0": 1.0,
              "coef": {"NDVI": np.stack([plane, plane + 1])}, "sigma": {"NDVI": plane + 2},
              "sky": {"coef": {"blue": np.stack([plane + 3, plane + 4, plane + 5])},
                      "sigma": {"blue": plane + 6}}}
    kept = bl.save(con, fitted, "EPSG:32631", from_origin(500000, 0, 10, 10), [1, 2],
                   ("2021-01-01", "2022-12-31"), "harmonic_residual", "1.0", adapter="earthsearch")
    back = bl.load(con, kept)
    assert back["meta"]["detector_version"] == "1.0" and back["n_obs"] == 31
    np.testing.assert_array_equal(back["coef"]["NDVI"], fitted["coef"]["NDVI"])
    np.testing.assert_array_equal(back["sigma"]["NDVI"], fitted["sigma"]["NDVI"])
    np.testing.assert_array_equal(back["sky"]["coef"]["blue"], fitted["sky"]["coef"]["blue"])
    np.testing.assert_array_equal(back["sky"]["sigma"]["blue"], fitted["sky"]["sigma"]["blue"])
    # The same numbers learned by a newer version are another baseline, and say so.
    newer = bl.save(con, fitted, "EPSG:32631", from_origin(500000, 0, 10, 10), [1, 2],
                    ("2021-01-01", "2022-12-31"), "harmonic_residual", "2.0", adapter="earthsearch")
    assert newer != kept
    assert bl.load(con, newer)["meta"]["detector_version"] == "2.0"
    del fitted["sky"]                           # and one learned before that existed
    kept = bl.save(con, fitted, "EPSG:32631", from_origin(500000, 0, 10, 10), [1, 2],
                   ("2021-01-01", "2022-12-31"), "harmonic_residual", "1.0")
    assert bl.load(con, kept)["sky"] is None
