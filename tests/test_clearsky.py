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


def dried(data):
    """What four months without rain did to the forest of Velasco in 2024."""
    for band, rise in (("B02", 0.015), ("B04", 0.055), ("B08", -0.03), ("B11", 0.06)):
        data[band] = data[band] + rise
    return data


def test_smoke_is_found_above_ground_that_a_drought_has_turned_red(sky):
    data = dried(scene())
    assert not hidden(data, sky).any()
    for band, rise in (("B02", 0.05), ("B04", 0.03)):
        data[band][PATCH] += rise
    out = hidden(data, sky)
    assert out[PATCH].all()
    assert out.mean() < 0.35


def test_a_clearing_in_a_drought_is_not_smoke(sky):
    data = paint(dried(scene()), PATCH, B02=0.09, B04=0.19, B08=0.24, B11=0.34)
    assert not hidden(data, sky).any()
    most = paint(dried(scene()), (slice(0, 50), slice(0, 60)), B02=0.09, B04=0.19, B08=0.24,
                 B11=0.34)
    assert not hidden(most, sky).any(), "even when it is most of the site"


def test_white_ground_on_a_dry_building_site_is_not_smoke(sky):
    """Crushed stone is as white as smoke, but bright in shortwave infrared too, or the day is
    known to be cloudless."""
    stone = paint(dried(scene()), PATCH, B02=0.105, B04=0.155, B08=0.27, B11=0.38)
    assert not hidden(stone, sky).any()
    large = (slice(10, 50), slice(10, 46))
    like_smoke = paint(dried(scene()), large, B02=0.105, B04=0.155, B08=0.27, B11=0.25)
    assert hidden(like_smoke, sky)[large].all()
    assert not hidden(like_smoke, sky, cover=0.1).any()


def test_a_plume_over_most_of_a_dry_site_is_found_nearly_to_its_edge(sky):
    """It is part of what the site did as a whole, until it is left out of that."""
    data = dried(scene())
    plume = np.linspace(0, 0.09, SHAPE[1])
    data["B02"] += plume.astype("float32")
    data["B04"] += (0.6 * plume).astype("float32")
    assert hidden(data, sky)[:, plume > 0.05].mean() > 0.99


def test_what_a_fire_left_standing_is_not_smoke(sky):
    data = scene()
    for band, fall in (("B02", 0.035), ("B04", 0.04), ("B08", 0.2), ("B11", 0.02)):
        data[band] -= fall
    paint(data, PATCH, **GROUND)
    assert not hidden(data, sky)[PATCH].any()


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


def test_haze_over_the_site_is_haze_however_clear_the_rest_of_the_tile(sky):
    """On two days in July 2026 less than half a percent of the tile was cloud. It lay over the
    site, and passed for 298 hectares of lost forest."""
    most = (slice(2, 38), slice(2, 38))
    data = scene()
    for band, rise in (("B02", 0.06), ("B04", 0.04)):       # infrared sees through it
        data[band][most] += rise
    assert hidden(data, sky, cover=0.38)[most].all()


def test_ground_without_any_blue_in_the_light_of_day_was_not_seen(sky):
    """On 4 August 2024 the smoke over Velasco was so dense that the archive, which takes the
    haze off every image, took off more blue than there was on two thirds of the site."""
    out = hidden(paint(scene(), PATCH, B02=-0.02, B04=0.02), sky, cover=0.1)
    assert out[PATCH].all() and not out[:8, :8].any()
    assert out[30, 12], "eighty metres away too much was taken off as well"
    lake = paint(scene(), PATCH, B02=0.0, B04=0.01, B08=0.02, B11=0.01)
    assert not hidden(lake, sky).any(), "clear water gives back hardly any light"
    specks = paint(scene(), (slice(None, None, 4), slice(None, None, 4)), B02=0.0)
    assert not hidden(specks, sky).any()
    ever_dark = {**sky, "coef": {**sky["coef"], "blue": sky["coef"]["blue"] / 10}}
    assert not hidden(paint(scene(), (...,), B02=0.0), ever_dark).any()
    # The same goes for an image from which the 1,000 that ESA adds were taken off twice.
    twice = scene()
    for band in GROUND:
        twice[band] = twice[band] - 0.1
    assert hidden(twice, sky, cover=0.1).all()


def test_the_test_steps_aside_when_a_band_is_missing(sky):
    data = scene()
    del data["B02"]
    assert hidden(data, sky) is None
