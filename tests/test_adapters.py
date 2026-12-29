"""The archives: whom to ask for what, one look per overpass, and images that become numbers on
one grid."""
from datetime import timedelta

import httpx
import numpy as np
import pytest
import rasterio
import xarray as xr
from affine import Affine

from conftest import tif
from snitch import adapters, config
from snitch.adapters import SceneRef, StacAdapter, as_array_dict


AOI = {"type": "Polygon", "coordinates": [[
    [2.9991, 0.0002], [3.0010, 0.0002], [3.0010, 0.0020],
    [2.9991, 0.0020], [2.9991, 0.0002],
]]}


def _tif(path, value, resolution, size):
    transform = Affine(resolution, 0, 499800, 0, -resolution, 400)
    with rasterio.open(path, "w", driver="GTiff", width=size, height=size, count=1,
                       dtype="uint16", crs="EPSG:32631", transform=transform,
                       nodata=0) as dst:
        dst.write(np.full((1, size, size), value, "uint16"))


def _scene(red, swir, date="2025-06-01T10:00:00Z"):
    return SceneRef(
        scene_id=f"S2_{date[:10]}", platform="S2A", datetime=date,
        collection="sentinel-2-l2a", adapter="earthsearch",
        relative_orbit=None, pass_direction=None, source_uri="fixture",
        item={"id": f"S2_{date[:10]}", "collection": "sentinel-2-l2a",
              "properties": {"datetime": date, "platform": "S2A",
                             "s2:mean_solar_azimuth": 140.0,
                             "s2:mean_solar_zenith": 30.0},
              "assets": {"red": {"href": str(red)},
                         "swir16": {"href": str(swir)}}})


def test_load_returns_time_y_x_dataset_on_one_analysis_grid(tmp_path):
    red, swir = tmp_path / "red.tif", tmp_path / "swir.tif"
    _tif(red, 2000, 10, 60)
    _tif(swir, 4000, 20, 30)
    adapter = StacAdapter("earthsearch")
    ds = adapter.load(_scene(red, swir), AOI, ["B04", "B11"], resolution=10,
                      target_crs="EPSG:32631")
    assert isinstance(ds, xr.Dataset)
    assert ds.sizes["time"] == 1 and ds.sizes["x"] > 10 and ds.sizes["y"] > 10
    assert ds["B04"].shape == ds["B11"].shape
    assert np.isclose(float(ds["B04"].median()), 0.2, atol=1e-3)
    assert np.isclose(float(ds["B11"].median()), 0.4, atol=1e-3)
    assert ds.attrs["crs"] == "EPSG:32631"

    arrays = as_array_dict(ds)
    assert arrays["B04"].ndim == 2
    assert arrays["_solar_azimuth"] == 140.0


def test_buffer_expands_the_window_and_multiple_scenes_stack_in_time(tmp_path):
    red, swir = tmp_path / "red.tif", tmp_path / "swir.tif"
    _tif(red, 2000, 10, 60)
    _tif(swir, 4000, 20, 30)
    adapter = StacAdapter("earthsearch")
    scene = _scene(red, swir)
    plain = adapter.load(scene, AOI, ["B04"], resolution=10,
                         target_crs="EPSG:32631")
    buffered = adapter.load(scene, AOI, ["B04"], resolution=10,
                            target_crs="EPSG:32631", buffer_px=3)
    assert buffered.sizes["x"] == plain.sizes["x"] + 6
    assert buffered.sizes["y"] == plain.sizes["y"] + 6

    second = _scene(red, swir, "2025-06-11T10:00:00Z")
    stacked = adapter.load([scene, second], AOI, ["B04"], resolution=10,
                           target_crs="EPSG:32631")
    assert stacked.sizes["time"] == 2
    assert str(stacked.time.values[0])[:10] == "2025-06-01"


@pytest.mark.parametrize("answer, said", [
    (httpx.ConnectError("[Errno 111] Connection refused"), "no connection"),
    (httpx.ReadTimeout("timed out"), "no answer in time"),
    (503, "answered 503 Service Unavailable")])
def test_a_source_that_fails_is_named_with_what_became_of_the_request(monkeypatch, answer, said):
    """This sentence ends up in front of whoever has to find out why nothing comes in."""
    def handle(request):
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(answer)
    real = httpx.Client
    monkeypatch.setattr(adapters.httpx, "Client", lambda **kw: real(
        transport=httpx.MockTransport(handle), **kw))
    with pytest.raises(RuntimeError) as failed:
        adapters.first_healthy(["earthsearch"], "S2")
    assert str(failed.value) == f"Earth Search: {said}"


# --- whom to ask ---------------------------------------------------------------

def test_a_source_is_only_asked_for_what_it_has(monkeypatch):
    """Lists from earlier versions still name sources that wanted an account."""
    everybody = ["cdse", "gee", "earthsearch", "planetary"]
    assert adapters.usable(everybody, "S2") == ["earthsearch", "planetary"]
    assert adapters.usable(everybody, "S1") == ["planetary"]
    monkeypatch.setenv("SNITCH_ADAPTERS__EARTHSEARCH__ENABLED", "false")
    config.config.cache_clear()
    assert adapters.usable(everybody, "S2") == ["planetary"]
    monkeypatch.undo()
    config.config.cache_clear()
    with pytest.raises(RuntimeError, match="no source of such images is switched on"):
        adapters.first_healthy(["cdse"], "S2")


def test_what_was_not_asked_for_is_refused(monkeypatch):
    """A page of radar images once came back for a search for photographs."""
    asked = []

    def answer(client, method, url, body):
        asked.append(body)
        return {"features": [{"id": "S1C_X", "collection": "sentinel-1-rtc", "assets": {},
                              "properties": {"datetime": "2025-06-01T10:00:00Z"}}]}
    monkeypatch.setattr(adapters, "_ask", answer)
    when = _at("2025-06-01T00:00:00Z"), _at("2025-06-02T00:00:00Z")
    planetary = StacAdapter("planetary")
    assert [s.scene_id for s in planetary.search(AOI, *when, "sentinel-1-rtc")] == ["S1C_X"]
    with pytest.raises(RuntimeError, match="refusing to mix sensors"):
        planetary.search(AOI, *when, "sentinel-2-l2a")
    assert [b["collections"] for b in asked] == [["sentinel-1-rtc"], ["sentinel-2-l2a"]]
    assert ["query" in b for b in asked] == [False, True], "radar sees through clouds"


# --- the same image from two archives -------------------------------------------------

def _at(iso):
    return adapters.scene_ref({"id": "x", "properties": {"datetime": iso}}, "x").at


def _tile(name, at, source="earthsearch"):
    ring = [[2, -1], [4, -1], [4, 1], [2, 1], [2, -1]]
    return adapters.scene_ref({"id": name, "collection": "sentinel-2-l2a", "assets": {},
                               "geometry": {"type": "Polygon", "coordinates": [ring]},
                               "properties": {"datetime": at.isoformat()}}, source)


@pytest.mark.parametrize("minutes, looks", [(3.4, 1), (34.2, 1), (50, 2)])
def test_one_overpass_is_one_look_whatever_time_an_archive_gives_it(minutes, looks):
    """One archive dates an image by when the tile was recorded, the other by when the satellite
    began to record. Near Cape Town that is up to 34 minutes earlier. Counted as two, an image
    would confirm itself. Near the poles the next satellite comes by after 50 minutes."""
    seen = _at("2025-06-26T08:46:29Z")
    found = adapters.acquisitions([
        _tile("S2B_34HBH_20250626_0_L2A", seen),
        _tile("S2B_MSIL2A_20250626T081609_R121_T34HBH", seen - timedelta(minutes=minutes),
              "planetary")], AOI)
    assert len(found) == looks


@pytest.mark.parametrize("properties, offset", [
    ({"s2:processing_baseline": "05.11"}, -0.1), ({"s2:processing_baseline": "03.01"}, 0),
    ({"processing:version": "05.11"}, -0.1), ({}, 0),
    ({"s2:processing_baseline": "05.11", "earthsearch:boa_offset_applied": True}, 0)])
def test_the_offset_is_taken_off_exactly_once(properties, offset):
    """ESA has stored 1000 more than there is since 2022. Earth Search takes it off again, the
    Planetary Computer hands out the files as they came."""
    assert adapters._boa_offset({"id": "S2A_X", "properties": properties}) == offset


def test_both_archives_give_the_same_numbers(image_server):
    where = "EPSG:32631", Affine(10, 0, 499000, 0, -10, 2000)
    image_server.files = {"/red.tif": tif(np.full((256, 256), 3000, "uint16"), *where),
                          "/B04.tif": tif(np.full((256, 256), 4000, "uint16"), *where)}

    def red(source, band, **more):
        item = {"id": "S2B_X", "collection": "sentinel-2-l2a",
                "assets": {band: {"href": f"{image_server.url}/{band}.tif"}},
                "properties": {"datetime": "2025-06-26T10:15:59Z",
                               "s2:processing_baseline": "05.11", **more}}
        ds = StacAdapter(source).load(adapters.scene_ref(item, source), AOI, ["B04"],
                                      resolution=10, target_crs="EPSG:32631")
        return float(ds["B04"].mean())
    assert red("earthsearch", "red", **{"earthsearch:boa_offset_applied": True}) == \
        pytest.approx(0.3)
    assert red("planetary", "B04") == pytest.approx(0.3)


def test_files_of_the_planetary_computer_are_opened_with_its_token(monkeypatch):
    monkeypatch.setattr(adapters, "sas_token", lambda account, container: f"{account}={container}")
    files = StacAdapter("planetary")
    blob = "https://sentinel2l2a01.blob.core.windows.net/sentinel2-l2/10/T/ET/B04_10m.tif"
    assert files._sign(blob) == f"{blob}?sentinel2l2a01=sentinel2-l2"
    assert files._sign("https://example.org/red.tif") == "https://example.org/red.tif"


class Shelf:
    """An archive that holds these images, or is out of order."""

    def __init__(self, name, *scenes, down=False):
        self.name, self.scenes, self.down = name, scenes, down

    def search(self, aoi, start, end, collection, max_cloud):
        if self.down:
            raise httpx.ConnectError("[Errno 111] Connection refused")
        return [s for s in self.scenes if start.date() <= s.at.date() <= end.date()]


def _shelves(monkeypatch, *shelves):
    by_name = {s.name: s for s in shelves}
    monkeypatch.setattr(adapters, "get_adapter", by_name.__getitem__)


def test_an_image_from_a_source_that_wanted_an_account_is_found_elsewhere(monkeypatch):
    """It is on record under that source's name for it, and stays so."""
    began = _at("2023-05-01T08:16:09Z")
    old = _tile("S2B_MSIL2A_20230501T081609_N0509_R121_T34HBH_20230501T120000", began, "cdse")
    same = _tile("S2B_34HBH_20230501_0_L2A", began + timedelta(minutes=30))
    others = [_tile(f"day {d}", began + timedelta(days=d, minutes=30)) for d in (-5, 5)]
    # Catalogues answer with whole days, and in the far north the next track is seen that day.
    others.append(_tile("S2A_34HBH_20230501_1_L2A", began + timedelta(hours=10)))
    earlier = _tile("S2A_34HBH_20230501_0_L2A", began - timedelta(minutes=40))
    _shelves(monkeypatch, Shelf("earthsearch", *others, earlier, same),
             Shelf("planetary", down=True))
    source, scene = adapters.elsewhere(old, AOI)
    assert (source.name, scene.adapter, scene.item["id"]) == (
        "earthsearch", "earthsearch", same.scene_id)
    assert (scene.scene_id, scene.datetime) == (old.scene_id, old.datetime)

    _shelves(monkeypatch, Shelf("earthsearch", *others), Shelf("planetary", same))
    assert adapters.elsewhere(old, AOI)[0].name == "planetary", "the first does not have it"
    _shelves(monkeypatch, Shelf("earthsearch", down=True), Shelf("planetary", same))
    assert adapters.elsewhere(old, AOI)[0].name == "planetary", "the first does not answer"
    _shelves(monkeypatch, Shelf("earthsearch", down=True), Shelf("planetary", *others))
    with pytest.raises(LookupError) as gone:
        adapters.elsewhere(old, AOI)
    assert str(gone.value) == (
        "The image of 2023-05-01 came from Copernicus Data Space, which is no longer asked, and "
        "no other source has it (no connection).")
