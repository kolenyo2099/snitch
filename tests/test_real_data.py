"""Live smoke test against the open archives. No account, no credentials.

Run with:  SNITCH_LIVE=1 python -m pytest tests/test_real_data.py -v
Skipped by default so CI stays offline.
"""
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from snitch import adapters

live = pytest.mark.skipif(
    os.environ.get("SNITCH_LIVE") != "1",
    reason="live network test; set SNITCH_LIVE=1 to run")

# ~2 km box over Rondônia — cloud-light, covered by every S2 orbit.
AOI = {"type": "Polygon", "coordinates": [[
    [-63.02, -9.02], [-63.00, -9.02], [-63.00, -9.00], [-63.02, -9.00], [-63.02, -9.02]]]}


@pytest.fixture(scope="module", params=adapters.SOURCES["S2"])
def scene(request):
    end = datetime.now(timezone.utc)
    a = adapters.get_adapter(request.param)
    scenes = a.search(AOI, end - timedelta(days=60), end, adapters.COLLECTIONS["S2"],
                      max_cloud=20, limit=20)
    assert scenes, "no S2 scene found over the AOI in the last 60 days"
    return a, scenes[0]


@live
def test_search_returns_optical_scenes(scene):
    _, s = scene
    assert s.collection == "sentinel-2-l2a"


@live
def test_radar_comes_ready_to_use_and_without_an_account():
    end = datetime.now(timezone.utc)
    a = adapters.first_healthy(adapters.SOURCES["S1"], "S1")
    scenes = a.search(AOI, end - timedelta(days=60), end, adapters.COLLECTIONS["S1"], limit=20)
    assert scenes and all(s.relative_orbit and s.pass_direction for s in scenes)
    data = adapters.load_scene(a, scenes[0], AOI, ["VV", "VH"], resolution=10)
    assert 0.001 < np.nanmedian(data["VH"]) < np.nanmedian(data["VV"]) < 1


@live
def test_both_archives_show_the_same_ground_on_the_same_day():
    """Same overpass, same numbers: the second archive can stand in for the first."""
    end = datetime.now(timezone.utc) - timedelta(days=10)
    archives = [adapters.get_adapter(n) for n in adapters.SOURCES["S2"]]
    found = [adapters.acquisitions(a.search(AOI, end - timedelta(days=90), end,
                                            adapters.COLLECTIONS["S2"], max_cloud=20), AOI)
             for a in archives]
    pairs = [(x, y) for x in found[0] for y in found[1]
             if abs(x.at - y.at) <= adapters.SAME_PASS]
    assert pairs, "no image that both have"
    red = [adapters.load_scene(a, s, AOI, ["B04"], resolution=10)["B04"]
           for a, s in zip(archives, pairs[-1])]
    assert np.nanmedian(np.abs(red[0] - red[1])) < 0.005


@live
def test_windowed_load_returns_real_reflectance(scene):
    """The regression that broke production: unsigned S3 reads and band lookup."""
    a, s = scene
    data = adapters.load_scene(a, s, AOI, ["B02", "B04", "B08", "SCL"], resolution=10)
    for band in ("B02", "B04", "B08"):
        arr = data[band]
        assert arr.size > 100, f"{band} window is empty"
        finite = arr[np.isfinite(arr)]
        assert finite.size, f"{band} is all-NaN — window missed the raster"
        assert 0.0 <= np.nanmedian(finite) <= 1.6, f"{band} not scaled reflectance"
    assert set(np.unique(data["SCL"][np.isfinite(data["SCL"])])) <= set(range(12))
    assert data["_crs"].startswith("EPSG:")


@live
def test_pagination_never_leaks_another_collection():
    """Root cause of the production failure: the STAC `next` link is method=POST with
    the filters in its body. Re-issuing it without that body returns the unfiltered
    catalogue — S1 GRD scenes that fail on band B02, footprint, and bucket auth."""
    end = datetime.now(timezone.utc)
    a = adapters.get_adapter("earthsearch")
    # limit > one page (Earth Search pages at ~50) so pagination is exercised.
    scenes = a.search(AOI, end - timedelta(days=365), end, adapters.COLLECTIONS["S2"],
                      max_cloud=100, limit=180)
    assert len(scenes) > 60, f"only {len(scenes)} scenes — pagination stopped early"
    assert {s.collection for s in scenes} == {"sentinel-2-l2a"}
    assert not [s for s in scenes if s.scene_id.startswith("S1")]
