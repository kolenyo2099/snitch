"""Masks against fixtures with known pixel counts (spec §18)."""
import numpy as np

from snitch import masks


def _fixture():
    scl = np.zeros((20, 20), "float32")
    scl[0:2, 0:2] = 9        # a 2x2 cloud
    scl[10, 10] = 11         # one snow pixel
    return {"B08": np.ones((20, 20), "float32"),
            "B03": np.full((20, 20), 0.1, "float32"),
            "B11": np.full((20, 20), 0.3, "float32"),
            "SCL": scl}


def test_cloud_is_dilated_by_two_pixels():
    data = _fixture()
    m = masks.scl_shadow(data, {})
    assert m[0:2, 0:2].all()
    assert m[3, 3] and not m[5, 5]      # 2-px dilation reaches (3,3), not (5,5)


def test_snow_uses_scl_and_ndsi():
    data = _fixture()
    assert masks.snow(data, {})[10, 10]
    data["B03"] = np.full((20, 20), 0.9, "float32")   # NDSI 0.5 everywhere
    assert masks.snow(data, {}).all()


def test_chain_reports_per_mask_counts_and_valid_fraction():
    invalid, summary, vf = masks.apply_chain(_fixture(), ["scl_shadow", "snow"])
    assert set(summary) >= {"nodata", "scl_shadow", "snow"}
    assert summary["nodata"] == 0
    assert summary["scl_shadow"] > 0
    assert abs(vf - (1 - invalid.mean())) < 1e-9
    assert 0 < vf < 1


def test_nodata_masks_nan_pixels():
    data = _fixture()
    data["B08"][5, 5] = np.nan
    invalid, summary, vf = masks.apply_chain(data, [])
    assert invalid[5, 5] and summary["nodata"] == 1


def test_an_image_without_its_own_cloud_map_is_not_called_cloudless():
    data = {"B08": np.ones((8, 8), "float32")}
    invalid, summary, _ = masks.apply_chain(data, ["scl_shadow", "snow"])
    assert summary["scl_shadow"] is None and summary["snow"] == 0
    assert not invalid.any()


def test_optional_permanent_water_layer_has_named_count():
    data = {"B03": np.ones((8, 8), "float32"),
            "permanent_water": np.zeros((8, 8), "float32")}
    data["permanent_water"][2:5, 1:4] = 1
    invalid, summary, fraction = masks.apply_chain(data, ["water_permanent"])
    assert summary["water_permanent"] == 9
    assert invalid.sum() == 9
    # A river is there on every date. It shrinks what can be watched; it does not make a
    # clear day look cloudy.
    assert fraction == 1.0
    assert abs(data["_scoreable_fraction"] - 55 / 64) < 1e-9
