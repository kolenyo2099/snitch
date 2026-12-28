"""Reading straight from Copernicus: keys that open the images and end some day, bands with
their resolution in the name, no more connections than an account may have."""
import numpy as np
import pytest
from affine import Affine

from conftest import tif
from snitch import adapters, cdse, config, masks
from snitch.adapters import StacAdapter

AOI = {"type": "Polygon", "coordinates": [[
    [2.9991, 0.0002], [3.0060, 0.0002], [3.0060, 0.0035],
    [2.9991, 0.0035], [2.9991, 0.0002]]]}
BANDS = ["B02", "B03", "B04", "B08", "B11", "B12"]


def scene(value=4000, name="S2B_MSIL2A_20250626T101559_N0511_R065_T31NDA_20250626T122000"):
    """An item of their catalogue, and its files by path."""
    files, assets = {}, {}
    for band in [*BANDS, "SCL"]:
        path = f"/eodata/Sentinel-2/{name}/{band}.tif"
        files[path] = tif(np.full((256, 256), 4 if band == "SCL" else value, "uint16"),
                          "EPSG:32631", Affine(10, 0, 499000, 0, -10, 2000))
        assets[f"{band}_{'10m' if band in BANDS[:4] else '20m'}"] = {"href": f"s3:/{path}"}
    return {"id": name, "collection": "sentinel-2-l2a", "assets": assets,
            "properties": {"datetime": "2025-06-26T10:15:59Z"}}, files


@pytest.fixture
def copernicus(image_server, monkeypatch):
    """Their store, and somebody with keys to it."""
    monkeypatch.setitem(cdse.STORE, "AWS_S3_ENDPOINT", image_server.host)
    monkeypatch.setitem(cdse.STORE, "AWS_HTTPS", "NO")
    monkeypatch.setenv("CDSE_S3_ACCESS_KEY", "mine")
    monkeypatch.setenv("CDSE_S3_SECRET_KEY", "secret")
    item, image_server.files = scene()
    image_server.key = "mine"
    monkeypatch.setattr(adapters, "_ask", lambda *a: {"features": [item]})
    return image_server


def load(item, bands=("B04",), source="cdse"):
    return StacAdapter(source).load(adapters.scene_ref(item, source), AOI, list(bands),
                                    resolution=10, target_crs="EPSG:32631")


def test_images_are_read_with_the_keys_and_without_the_offset(copernicus):
    """ESA stores 1000 more than there is since 2022, and here only the name says so."""
    item, _ = scene()
    assert float(load(item)["B04"].mean()) == pytest.approx(0.3)
    old, copernicus.files = scene(3000, "S2A_MSIL2A_20210626T101559_N0301_R065_T31NDA_X")
    assert float(load(old)["B04"].mean()) == pytest.approx(0.3)


@pytest.mark.parametrize("properties, offset", [
    ({"processing:version": "05.11"}, -0.1), ({"s2:processing_baseline": "03.01"}, 0),
    ({"s2:processing_baseline": "05.11"}, -0.1), ({}, 0),
    ({"s2:processing_baseline": "05.11", "earthsearch:boa_offset_applied": True}, 0)])
def test_the_offset_is_taken_off_exactly_once(properties, offset):
    assert adapters._boa_offset({"id": "S2A_X", "properties": properties}) == offset


def test_no_more_connections_than_an_account_may_have(copernicus):
    item, _ = scene()
    copernicus.pause = 0.02
    load(item, BANDS)
    assert 1 < copernicus.most <= cdse.CONNECTIONS
    assert StacAdapter("cdse").images_at_once == 1 < StacAdapter("earthsearch").images_at_once


def test_without_keys_nobody_is_asked(monkeypatch, image_server):
    for key in cdse.KEYS:
        monkeypatch.delenv(key, raising=False)
    assert adapters.usable(["cdse", "earthsearch"], "S2") == ["earthsearch"]
    health = StacAdapter("cdse").health()
    assert not health["ok"] and all(key in health["error"] for key in cdse.KEYS)
    with pytest.raises(RuntimeError, match="CDSE_S3_ACCESS_KEY"):
        StacAdapter("cdse")._sign("s3://eodata/Sentinel-2/x.jp2")


def test_keys_that_have_ended_are_noticed_before_an_image_is_lost(copernicus, monkeypatch):
    assert StacAdapter("cdse").health() == {"adapter": "cdse", "ok": True}
    copernicus.key = "another"
    health = StacAdapter("cdse").health()
    assert not health["ok"] and cdse.HOWTO in health["error"]
    real = StacAdapter.health
    monkeypatch.setattr(StacAdapter, "health", lambda self: real(self) if self.name == "cdse"
                        else {"adapter": self.name, "ok": True})
    used = adapters.first_healthy(["cdse", "earthsearch"], "S2")
    assert used.name == "earthsearch" and used.skipped[0]["adapter"] == "cdse"
    copernicus.key = "mine"
    assert adapters.first_healthy(["cdse", "earthsearch"], "S2").name == "cdse"


def test_the_settings_page_learns_which_keys_are_there_and_never_what_they_are(copernicus):
    assert config.credential_status()["cdse"] == {
        "CDSE_S3_ACCESS_KEY": True, "CDSE_S3_SECRET_KEY": True}


def test_planetary_computer_files_are_signed(monkeypatch):
    monkeypatch.setattr(adapters, "sas_token", lambda acct, c: "sig=1")
    assert StacAdapter("planetary")._sign(
        "https://acct.blob.core.windows.net/c/cog.tif").endswith("?sig=1")


def test_cloud_mask_substitutes_from_scl_and_records_it():
    scl = np.zeros((8, 8), "int16")
    scl[0, :] = 8                       # SCL 8 = cloud medium probability
    data = {"SCL": scl, "B04": np.full((8, 8), 0.1, "float32")}
    invalid, summary, vf = masks.apply_chain(data, ["cloudscore_plus"], {})
    assert summary["cloudscore_plus"] is not None          # not "absent"
    assert data["_mask_substitutes"] == {"cloudscore_plus": "scl_shadow"}
    assert invalid[0, :].all()                  # cloud row, plus 2-px dilation
    assert not invalid[4:, :].any()


def test_mask_stays_absent_without_scl_to_fall_back_on():
    data = {"B04": np.full((4, 4), 0.1, "float32")}
    invalid, summary, vf = masks.apply_chain(data, ["cloudscore_plus"], {})
    assert summary["cloudscore_plus"] is None
    assert data["_mask_substitutes"] == {}
