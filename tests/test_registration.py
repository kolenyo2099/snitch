"""Radar images that do not lie where the others do, and what they must not look like: a change of
the ground."""
import json
import warnings
from dataclasses import replace
from datetime import timedelta

import numpy as np
import pytest
from scipy import ndimage

from snitch import dem, registration
from snitch.registration import BANDS, REACH_PX, Frame, brightness, find, moved, put_in_place
from test_battle_damage import _site, _watch, town  # noqa: F401 - the fixture


def _ground(size=(170, 180), walls=2.0, quarters=2.0, seed=1) -> np.ndarray:
    """Some place as radar shows it, in decibels and without speckle: walls and whole quarters
    differ by so much. It goes on beyond its edges."""
    rng, out = np.random.default_rng(seed), np.full(size, -10.0)
    for blur, contrast in ((1.2, walls), (6.0, quarters)):
        field = ndimage.gaussian_filter(rng.normal(size=size), blur, mode="wrap")
        out += field / field.std() * contrast
    return out


def _image(ground, down=0.0, right=0.0, seed=0) -> dict:
    """An image of it that lies so many pixels too far down and right."""
    rng, (y, x) = np.random.default_rng(seed), np.mgrid[:ground.shape[0], :ground.shape[1]]
    lies = ndimage.map_coordinates(ground, [y - down, x - right], order=3, mode="grid-wrap")
    return {b: (10 ** (lies / 10) * _speckle(rng, ground.shape)).astype("float32") for b in BANDS}


def _speckle(rng, shape) -> np.ndarray:
    """Of 4.4 looks. Neighbouring pixels share some of it, as in the real images."""
    return ndimage.uniform_filter(rng.gamma(1.1, 1 / 1.1, shape), 2, mode="wrap")


def _usual(ground, images=20) -> np.ndarray:
    frame = Frame()
    for n in range(images):
        frame.add(_image(ground, seed=100 + n))
    return frame.usual


INNER = (slice(REACH_PX, -REACH_PX),) * 2
SLOPING = np.linspace(-3, 4, 170)[:, None], np.linspace(2, -2, 170)[:, None]


@pytest.mark.parametrize("down, right, within", [
    (-4.1, 2.3, 0.2), (0.4, 0.0, 0.2), (4.8, -6.1, 0.2), (*SLOPING, 0.6)],
    ids=["as a whole", "by half a pixel", "far", "more in the south than in the north"])
def test_an_image_goes_where_the_others_lie(down, right, within):
    ground = _ground()
    usual, image = _usual(ground), _image(ground, down, right)
    away = np.nanstd((brightness(image) - usual)[INNER])
    shift = put_in_place(image, usual)
    for found, lies in zip(shift.at(), (down, right)):
        assert np.abs(found - lies).max() < within
    said = shift.summary()
    assert said["applied"] and not said["too_far"]
    assert said["shift_yx_px"] == pytest.approx([-np.mean(down), -np.mean(right)], abs=0.3)
    left = np.nanstd((brightness(image) - usual)[INNER])
    right_there = np.nanstd((brightness(_image(ground)) - usual)[INNER])
    assert left < away and left == pytest.approx(right_there, rel=0.03)


def test_an_image_in_its_place_is_left_as_it_is():
    ground = _ground()
    image = _image(ground)
    before = dict(image)
    said = put_in_place(image, _usual(ground)).summary()
    assert all(image[b] is before[b] for b in BANDS)
    assert not said["applied"] and said["shift_px"] < 0.1


def test_the_first_image_settles_where_the_others_go():
    ground = _ground()
    frame, first = Frame(), _image(ground, 3, -2)
    assert put_in_place(first, frame.usual) is None
    frame.add(first)
    assert put_in_place(_image(ground, seed=5), frame.usual).summary()["shift_yx_px"] \
        == pytest.approx([3, -2], abs=0.15)


@pytest.mark.parametrize("size", [(170, 180), (400, 420)])
def test_closed_forest_gives_nothing_to_go_by(size):
    """Every image fits a little better somewhere else, by chance."""
    even = np.full(size, -9.0)
    usual = _usual(even, 5)
    assert not any(find(brightness(_image(even, seed=n)), usual).longest_px for n in range(5))


def _striped() -> np.ndarray:
    """Rows of trees between fields, 270 m apart, in the north of some woods."""
    ground = _ground((300, 300), 0.7, 0.7) + 2
    ground[:120] -= 2.5 * (np.arange(120)[:, None] % 27 >= 9)
    return ground


def _felled(ground):
    """The rows of trees are gone: what was the brighter part is the darker one now."""
    ground[:120] -= 9.0 * (np.arange(120)[:, None] % 27 < 9)


def _flooded(ground):
    ground[100:260, 40:] = -19


@pytest.mark.parametrize("change, off", [(_felled, 0.0), (_flooded, 0.0), (_flooded, 3.0)])
def test_what_is_new_is_not_what_is_misplaced(change, off):
    """Felled rows of trees looked like the field between them, moved by 60 metres."""
    ground = _striped()
    usual, now = _usual(ground), ground.copy()
    change(now)
    found = find(brightness(_image(now, off, -off)), usual).at()
    assert np.abs(found - np.array([off, -off])[:, None, None]).max() < 1.0


@pytest.mark.parametrize("walls, quarters, off", [
    (2.0, 2.0, 11.0), (3.0, 0.7, 12.0), (2.0, 1.5, 15.0)],
    ids=["as far as it goes", "the quarters fit and the walls do not", "it stopped half way"])
def test_an_image_from_too_far_away_is_said_to_be(walls, quarters, off):
    ground = _ground((200, 200), walls, quarters)
    usual = _usual(ground)
    for seed in (1, 2, 3):
        assert put_in_place(_image(ground, off, seed=seed), usual).summary()["too_far"]


def test_how_much_is_read_around_a_site():
    """As far as the method looks and an image may have to be moved, and never so little that
    nobody could tell where it lies."""
    from snitch.recipes import REGISTRY, margin

    def around(recipe, km):
        side = km / 111.2
        return margin(REGISTRY[recipe], {"analysis_crs": "EPSG:32631", "aoi_geojson": json.dumps({
            "type": "Polygon", "coordinates": [[[3, 0], [3 + side, 0], [3 + side, side], [3, side],
                                                [3, 0]]]})})
    assert around("battle_damage_radar", 5) == REACH_PX + 2
    assert around("flood_radar", 5) == around("forest_disturbance_radar", 5) == REACH_PX + 200
    assert around("construction_optical", 5) == REACH_PX, "it asks radar too"
    assert around("vegetation_loss_optical", 5) == around("vegetation_loss_optical", 0.4) == 0
    for recipe in ("site_activity_radar", "battle_damage_radar", "construction_optical"):
        assert 200 <= 40 + 2 * around(recipe, 0.4) <= 202


@pytest.mark.parametrize("gone", [np.s_[:, 45:], np.s_[::12]],
                         ids=["the edge of a pass", "shadows everywhere"])
def test_what_is_missing_does_not_mislead(gone):
    ground = _ground()
    image = _image(ground, -4.0, 3.0)
    for b in BANDS:
        image[b][gone] = np.nan
    shift = put_in_place(image, _usual(ground))
    assert np.abs(shift.at() - np.array([-4, 3])[:, None, None]).max() < 0.4


def test_gaps_stay_gaps():
    """The edge of a pass, a shadow, and ground that no image has shown yet."""
    ground = _ground()
    image, usual = _image(ground, 3.0, 2.0), _usual(ground)
    usual[:, :30] = np.nan
    for b in BANDS:
        image[b][:, 120:] = np.nan
        image[b][60:64, 70:74] = 0
    shift = put_in_place(image, usual)
    assert np.abs(shift.at() - np.array([3, 2])[:, None, None]).max() < 0.25
    for b in BANDS:
        gone = ~np.isfinite(image[b])
        assert gone[:, 119:].all() and gone[57:61, 68:72].all()
        assert not gone[REACH_PX:-REACH_PX, REACH_PX:117].sum() > 40
        assert np.nanmin(image[b]) > 0


def test_moving_an_image_does_not_make_it_smoother():
    """An average of the neighbours would, and the others would seem to have become rougher."""
    speckle = _speckle(np.random.default_rng(0), (400, 400)).astype("float32")
    half = registration.Shift(np.full((2, 2, 2), 0.5), speckle.shape)
    rough = np.log(speckle).std()
    assert np.nanstd(np.log(moved(speckle, half))) > 0.9 * rough
    assert ndimage.shift(np.log(speckle), 0.5, order=1)[1:, 1:].std() < 0.8 * rough


def test_a_large_image_is_moved_piece_by_piece():
    image = _image(_ground())["VV"]
    image[40:50, 90:] = np.nan
    shift = registration.Shift(np.random.default_rng(3).uniform(-5, 5, (2, 3, 3)), image.shape)
    np.testing.assert_array_equal(moved(image, shift, strip=37), moved(image, shift, strip=9999))


def test_the_usual_picture_is_the_average_of_what_was_seen():
    ground, frame = _ground((60, 70)), Frame()
    images = [_image(ground, seed=n) for n in range(4)]
    images[0]["VV"][:20] = images[2]["VH"][10:30] = np.nan
    for d in images:
        d["VV"][5, 5] = np.nan
        frame.add(d)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        np.testing.assert_allclose(frame.usual, np.nanmean([*map(brightness, images)], axis=0),
                                   rtol=1e-4)


def test_a_site_of_one_field_is_not_moved():
    """Nothing to compare: smaller than the squares it is compared by."""
    ground = _ground((30, 30))
    assert put_in_place(_image(ground, 4.0), _usual(ground)).longest_px == 0


# --- what the methods make of it ---------------------------------------------

METHODS = "battle_damage_radar", "flood_radar", "site_activity_radar", "forest_disturbance_radar"


@pytest.fixture
def ordinary(town, monkeypatch):  # noqa: F811
    """A town where nothing happens."""
    from snitch import landcover
    con, radar = town
    radar.destroyed = radar.now + timedelta(days=900)
    for what in ("slope_deg", "hand_m"):
        monkeypatch.setattr(dem, what, lambda crs, transform, shape, *more: np.zeros(shape))
    monkeypatch.setattr(landcover, "trees", lambda crs, transform, shape, year: (
        np.ones(shape, bool), year))
    return con, radar


def _follow(con, radar, method):
    m = _site(con, radar, recipe=method)
    con.execute("UPDATE project SET s1_relative_orbit=64, s1_pass_direction='DESCENDING'")
    return _watch(con, m)


@pytest.mark.parametrize("method", METHODS)
def test_when_the_archive_shifts_its_images_nothing_has_changed(ordinary, method):
    """From one day on all images lie 30 metres further south. At every wall that looked like a
    change, and it lasted."""
    con, radar = ordinary
    since = radar.now - timedelta(days=30)
    radar.lies_off = lambda scene: 3 if scene.at >= since else 0
    _follow(con, radar, method)
    late = [json.loads(r["summary_json"]) for r in con.execute(
        "SELECT * FROM run WHERE status='ok' AND sensed_at>=?", (since.isoformat(),))]
    assert len(late) > 1
    for s in late:
        lay = s["aux"]["coregistration"]
        assert lay["applied"] and lay["shift_yx_px"] == pytest.approx([-3, 0], abs=0.05)
        assert any("about 30 m beside the others" in n for n in s["notes"])
    assert not con.execute("SELECT COUNT(*) FROM alert").fetchone()[0]
    assert not any("MISREGISTRATION" in r["summary_json"] for r in con.execute(
        "SELECT summary_json FROM run"))


@pytest.mark.parametrize("method", METHODS)
def test_images_are_learned_from_where_the_first_one_lies(ordinary, method, monkeypatch):
    """Learned as they came, every wall would seem to come and go, and hide what happens there."""
    from snitch import artifacts, pipeline
    con, radar = ordinary

    def spread():
        import rasterio
        m = _follow(con, radar, method)
        with rasterio.open(artifacts.local_path(con, m["baseline_artifact_id"])) as src:
            names = pipeline._baseline_meta(con, m["baseline_artifact_id"])["bands"]
            planes = [src.read(n) for n, name in enumerate(names, 1) if name.endswith(":sigma")
                      and name.startswith(("VV", "VH", "UNREST"))]
        assert planes
        return np.nanmean([p[20:-20, 20:-20] for p in planes])
    usual = spread()
    radar.lies_off = lambda scene: 3 * (scene.at.toordinal() // 60 % 2)
    assert spread() == pytest.approx(usual, rel=0.05)


def test_an_image_that_cannot_be_put_right_is_marked(ordinary, monkeypatch):
    con, radar = ordinary
    monkeypatch.setattr(registration, "find", lambda picture, usual: replace(
        find(picture, usual), too_far=True))
    _follow(con, radar, "site_activity_radar")
    marked = ["MISREGISTRATION" in r["summary_json"] for r in con.execute("SELECT * FROM run")]
    assert marked and all(marked)
