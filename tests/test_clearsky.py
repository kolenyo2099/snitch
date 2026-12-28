"""Telling weather from change, on a small synthetic site with a known answer."""
import numpy as np
import pytest

from snitch import clearsky

SEED = 20140622
RNG = np.random.default_rng(SEED)


@pytest.fixture(autouse=True)
def _own_noise():
    """The same noise for a test whichever others ran before it."""
    global RNG
    RNG = np.random.default_rng(SEED)
SHAPE = (60, 60)
GROUND = {"B02": 0.04, "B04": 0.05, "B08": 0.30, "B11": 0.18}
SUN = {"_solar_azimuth": 180.0, "_solar_zenith": 45.0, "_resolution_m": 10.0}   # from the south
NOTHING = np.zeros(SHAPE, bool)


def scene(**over):
    out = {b: np.full(SHAPE, v, "float32") + RNG.normal(0, 0.003, SHAPE).astype("float32")
           for b, v in GROUND.items()}
    return {**out, **SUN, **over}


def paint(data, where, **bands):
    for band, value in bands.items():
        data[band] = data[band].copy()
        data[band][where] = value
    return data


def cloud(data, where, strength=0.10):
    for band in GROUND:
        data[band] = data[band].copy()
        data[band][where] += strength
    return data


@pytest.fixture(scope="module")
def sky():
    stack = []
    for i in range(40):
        d = scene(hidden=np.zeros(SHAPE, "float32"))
        if i % 5 == 0:                          # thin cloud that the classifier missed
            cloud(d, (slice(0, 40), slice(0, 60)), 0.08)
        stack.append((i * 18.0, d))
    return clearsky.fit(stack)


PATCH = (slice(20, 40), slice(20, 40))


def hidden(data, sky, classified=NOTHING, cover=30.0, earlier=()):
    return clearsky.obscured(data, sky, 730.0, classified, cover, lambda: earlier)


def test_normal_is_learned_past_the_clouds_a_classifier_missed(sky):
    usual = clearsky.normal(sky, 730.0)
    assert np.allclose(usual["blue"], GROUND["B02"], atol=0.01)
    assert np.allclose(usual["nir"], GROUND["B08"], atol=0.02)
    assert np.nanmax(usual["spread"]) < 0.01


def test_a_clear_image_has_nothing_hidden(sky):
    assert not hidden(scene(), sky).any()


def test_thin_cloud_is_found_without_a_classifier(sky):
    out = hidden(cloud(scene(), PATCH), sky)
    assert out[PATCH].all()
    assert not out[:12, :12].any()


def test_ground_that_was_cleared_or_burnt_is_not_cloud(sky):
    bare = paint(scene(), PATCH, B02=0.08, B04=0.16, B08=0.22, B11=0.32)
    burnt = paint(scene(), PATCH, B02=0.04, B04=0.05, B08=0.10, B11=0.22)
    assert not hidden(bare, sky).any()
    assert not hidden(burnt, sky).any()


def test_a_white_roof_is_hidden_once_and_then_believed(sky):
    """A cloud does not come back to the same place looking the same. A building does."""
    roof = {"B02": 0.35, "B04": 0.36, "B08": 0.40, "B11": 0.38}
    first = paint(scene(), PATCH, **roof)
    second = paint(scene(), PATCH, **roof)
    classified = NOTHING.copy()
    classified[PATCH] = True                    # and the classifier insists, every time
    assert hidden(first, sky, classified)[PATCH].all()
    assert not hidden(second, sky, classified, earlier=[clearsky.planes(first)])[PATCH].any()


def test_a_classifier_that_sees_cloud_over_ordinary_ground_is_overruled(sky):
    classified = NOTHING.copy()
    classified[PATCH] = True
    assert not hidden(scene(), sky, classified).any()


def test_smoke_that_lingers_is_not_taken_for_ground(sky):
    smoky = cloud(scene(), PATCH, 0.0)
    for band, rise in (("B02", 0.09), ("B04", 0.07)):   # infrared sees through it
        smoky[band][PATCH] += rise
    assert hidden(smoky, sky, earlier=[clearsky.planes(smoky)])[PATCH].all()


def test_only_the_far_side_of_a_cloud_can_be_its_shadow(sky):
    data = cloud(scene(), (slice(28, 34), slice(20, 40)))
    north, south = (slice(8, 20), slice(22, 38)), (slice(44, 56), slice(22, 38))
    for where in (north, south):
        paint(data, where, B02=0.02, B04=0.02, B08=0.09, B11=0.05)
    out = hidden(data, sky)
    assert out[north].mean() > 0.9              # the sun is in the south
    assert not out[46:54, 24:36].any()          # dark on the sunny side: that is a change


def test_on_a_cloudless_day_bright_ground_is_ground(sky):
    data = cloud(scene(), PATCH)
    assert hidden(data, sky, cover=30.0)[PATCH].all()
    assert not hidden(data, sky, cover=0.1).any()


def test_the_test_steps_aside_when_a_band_is_missing(sky):
    data = scene()
    del data["B02"]
    assert hidden(data, sky) is None
