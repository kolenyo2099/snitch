"""Reading files from a server that has bad days.

Began with an image that failed on every retry of three nights although the server had been
well again after a minute: GDAL had kept the half it got the first time."""
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from affine import Affine

from conftest import tif
from snitch import adapters, dem, fetch
from snitch.adapters import StacAdapter

AOI = {"type": "Polygon", "coordinates": [[
    [2.9991, 0.0002], [3.0060, 0.0002], [3.0060, 0.0035],
    [2.9991, 0.0035], [2.9991, 0.0002]]]}
GRID = ("EPSG:32632", Affine(10, 0, 500000, 0, -10, 5000400), (40, 40))     # 9° E, 45.155° N


# --- images -------------------------------------------------------------------

@pytest.fixture
def load(image_server):
    noise = np.random.default_rng(1).integers(1000, 4000, (256, 256), dtype="uint16")
    image_server.files["/B04.tif"] = tif(noise, "EPSG:32631", Affine(10, 0, 499000, 0, -10, 2000))
    item = {"id": "S2_X", "collection": "sentinel-2-l2a",
            "properties": {"datetime": "2025-01-01T10:00:00Z"},
            "assets": {"red": {"href": f"{image_server.url}/B04.tif"}}}

    def load():
        ds = StacAdapter("earthsearch").load(adapters.scene_ref(item, "earthsearch"), AOI,
                                             ["B04"], resolution=10, target_crs="EPSG:32631")
        return float(ds["B04"].mean())
    return load


def test_a_download_that_breaks_off_does_not_cost_the_image(image_server, load):
    image_server.bad = "breaks off once"
    assert load() == pytest.approx(0.25, abs=0.02)
    assert image_server.bad is None, "it did break off"


@pytest.mark.parametrize("bad", ["breaks off", "not found", "busy", "hangs up"])
def test_an_image_that_failed_is_read_once_the_server_is_well_again(image_server, load, bad):
    image_server.bad = bad
    with pytest.raises(RuntimeError, match="^B04 of S2_X from Earth Search could not be read: "
                                           "(?!Read failed)"):
        load()
    image_server.bad = None
    assert load() == pytest.approx(0.25, abs=0.02)


def test_a_request_waits_out_an_overloaded_server(image_server):
    image_server.files["/x"] = b"here"
    answers = iter([httpx.Response(503), httpx.Response(429, headers={"Retry-After": "7"}),
                    httpx.Response(429, headers={"Retry-After": "Fri, 1 Jan 2027 00:00:00 GMT"}),
                    httpx.Response(200, text="here")])
    assert fetch.patiently(lambda: next(answers)).text == "here"
    assert [round(s - 0.25) for s in image_server.waited] == [1, 7, 4]


@pytest.mark.parametrize("bad, tries", [("busy", 4), ("hangs up", 4), ("not found", 1)])
def test_a_request_gives_up_in_the_end(image_server, bad, tries):
    image_server.bad = bad
    send = lambda: httpx.get(f"{image_server.url}/x")  # noqa: E731
    if bad == "hangs up":
        with pytest.raises(httpx.TransportError):
            fetch.patiently(send)
    else:
        assert fetch.patiently(send).status_code == {"busy": 503, "not found": 404}[bad]
    assert len(image_server.asked) == tries


# --- elevation ------------------------------------------------------------------

@pytest.fixture
def ground(image_server, monkeypatch):
    """Files of the elevation model, made of a function of longitude and latitude."""
    monkeypatch.setattr(dem, "RELEASES", ((f"{image_server.url}/fine", 10),
                                          (f"{image_server.url}/coarse", 30)))
    monkeypatch.setattr(dem, "_not_before", {})
    dem._elevation.cache_clear()
    dem._hand.cache_clear()

    def put(release, name, height, n=1200):
        south, west = int(name[1:3]), int(name[8:11])
        lon, lat = np.meshgrid(west + (np.arange(n) + 0.5) / n, south + 1 - (np.arange(n) + 0.5) / n)
        step = {"fine": 10, "coarse": 30}[release]
        full = f"Copernicus_DSM_COG_{step}_{name}_DEM"
        image_server.files[f"/{release}/{full}/{full}.tif"] = tif(
            np.broadcast_to(height(lon, lat), lon.shape).astype("float32"), "EPSG:4326",
            Affine(1 / n, 0, west, 0, -1 / n, south + 1))
    yield put
    dem._elevation.cache_clear()
    dem._hand.cache_clear()


def test_elevation_is_read_from_the_finest_file_there_is(image_server, ground):
    ground("coarse", "N45_00_E009_00", lambda lon, lat: 300)
    assert np.allclose(dem._elevation(*GRID)[:, 2:], 300), "a country the finer one leaves out"
    dem._elevation.cache_clear()
    ground("fine", "N45_00_E009_00", lambda lon, lat: 200)
    ground("fine", "N45_00_E008_00", lambda lon, lat: 200)
    assert np.allclose(dem._elevation(*GRID), 200)


def test_a_site_across_two_files_gets_both(ground):
    ground("fine", "N45_00_E008_00", lambda lon, lat: 100)
    ground("fine", "N45_00_E009_00", lambda lon, lat: 200)
    z = dem._elevation(GRID[0], Affine(10, 0, 499800, 0, -10, 5000400), GRID[2])
    assert np.allclose(z[:, :17], 100) and np.allclose(z[:, 23:], 200)


def test_where_there_is_no_file_there_is_sea_and_nothing_is_steep(image_server, ground):
    assert (dem.slope_deg(*GRID) == 0).all() and (dem.hand_m(*GRID) == 0).all()
    asked = len(image_server.asked)
    dem.slope_deg(*GRID)
    assert len(image_server.asked) == asked, "what was found is remembered"


@pytest.mark.parametrize("bad", ["busy", "breaks off"])
def test_a_bad_minute_does_not_switch_the_terrain_mask_off_for_good(
        image_server, ground, monkeypatch, bad):
    now = SimpleNamespace(at=1000.0)
    monkeypatch.setattr(dem, "time", SimpleNamespace(monotonic=lambda: now.at))
    # A hillside of 20 degrees, with the roughness that makes a file large.
    ground("fine", "N45_00_E009_00", lambda lon, lat: 40_000 * (lat % 1)
           + np.random.default_rng(2).normal(0, 0.1, lon.shape))
    ground("fine", "N45_00_E008_00", lambda lon, lat: 40_000 * (lat % 1))
    image_server.bad = bad
    assert dem.slope_deg(*GRID) is None and dem.hand_m(*GRID) is None
    asked = len(image_server.asked)
    now.at += dem.PAUSE - 1
    assert dem.slope_deg(*GRID) is None
    assert len(image_server.asked) == asked, "a long job does not wait for it at every image"
    image_server.bad = None
    now.at += 2
    assert np.median(dem.slope_deg(*GRID)) == pytest.approx(20, abs=1)
    assert dem.hand_m(*GRID) is not None


def test_a_wood_on_flat_land_is_not_a_cliff(image_server, ground):
    def wood(lon, lat):                 # 170 m across, its trees 8 m high
        return np.where((lon > 9.0013) & (lon < 9.0035) & (lat > 45.154) & (lat < 45.1556), 8, 0)
    ground("fine", "N45_00_E009_00", wood, n=3600)
    from_pixel_to_pixel = np.degrees(np.arctan(np.hypot(
        *np.gradient(dem._elevation(*GRID), 10))))
    assert (from_pixel_to_pixel > 5).mean() > 0.1, "it is there"
    assert dem.slope_deg(*GRID).max() < 5


def test_the_floor_of_a_narrow_valley_is_not_steep(ground):
    """It is what gets flooded. Seen from afar, its walls reach down onto it."""
    from_middle = lambda lon: np.abs(lon - 9.0025) * 78_600  # noqa: E731  metres
    for file in ("N45_00_E008_00", "N45_00_E009_00"):       # walls of 30 degrees
        ground("fine", file, lambda lon, lat: 100 + np.maximum(0, from_middle(lon) - 80)
               * np.tan(np.radians(30)), n=3600)
    slope = dem.slope_deg(*GRID)
    x = from_middle(9 + (np.arange(GRID[2][1]) + 0.5) * 10 / 78_600)
    assert slope[:, x < 60].max() < 5, "the floor"
    assert slope[:, x > 130].min() > 20, "the walls, up to the edge of the site"
