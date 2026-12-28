"""STAC source adapters. Search returns SceneRefs; load does windowed COG reads."""
from __future__ import annotations
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import httpx
import numpy as np

from . import cdse, config, geo
from .log import log

ENDPOINTS = {
    "earthsearch": ("https://earth-search.aws.element84.com/v1", "sentinel-2-l2a"),
    "cdse": ("https://stac.dataspace.copernicus.eu/v1", "sentinel-2-l2a"),
    # Sentinel-1 RTC: terrain-corrected gamma0 COGs in UTM. Spec §4.3 rule 1 prefers
    # an RTC collection where one exists, which removes the whole in-app GRD
    # calibration / border-noise / layover chain. Earth Search's sentinel-1-grd is
    # raw SAFE measurement TIFFs on a requester-pays bucket and is not usable here.
    "planetary": ("https://planetarycomputer.microsoft.com/api/stac/v1",
                  "sentinel-1-rtc"),
}

SAR_COLLECTIONS = {"sentinel-1-rtc", "sentinel-1-grd"}

#: Whom to ask for each kind of image unless a site says otherwise, the best first.
SOURCES = {"S2": ["cdse", "earthsearch"], "S1": ["planetary"]}

#: Default ceiling on one analysis grid. AOI size is otherwise only warned about
#: (a large backtest is slow, not wrong), but past this point slow becomes an
#: out-of-memory crash that takes the worker down. Overridable per installation
#: with adapters.max_pixels. 50 Mpx ≈ 5,000 km² at 10 m.
MAX_GRID_PIXELS = 50_000_000


#: A search that reaches this many items is cut off, and says so. Three years over the
#: corner where four Sentinel-2 tiles meet is about 3,000.
MAX_ITEMS = 6000

#: Images of one overpass are cut into tiles, and tiles into reprocessings. Anything this
#: close in time is one look at the ground, whatever it is called.
SAME_PASS = timedelta(minutes=15)

#: Layers that hold classes or probabilities, not measurements: never interpolated,
#: never scaled.
CATEGORICAL = {"SCL", "cloud_probability", "cs"}

#: A read that hangs would park the worker for good, and a single dropped packet should
#: not cost a scene.
GDAL_OPTIONS = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_TIMEOUT": 60,
                "GDAL_HTTP_CONNECTTIMEOUT": 20, "GDAL_HTTP_MAX_RETRY": 4,
                "GDAL_HTTP_RETRY_DELAY": 2}


def title(name: str) -> str:
    """What people know a source as, which is also what the settings call it."""
    setting = config.SETTINGS.get(f"adapters.{name}.enabled")
    return setting.label if setting else name


def why(e: Exception) -> str:
    """What became of a request, for somebody who wants to know whom to blame."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"answered {e.response.status_code} {e.response.reason_phrase}".rstrip()
    if isinstance(e, httpx.TimeoutException):
        return "no answer in time"
    if isinstance(e, httpx.TransportError):
        return "no connection"
    return str(e) or type(e).__name__


def sensor_of(name: str) -> str:
    """S1 or S2, from the adapter's default collection."""
    return "S1" if ENDPOINTS[name][1] in SAR_COLLECTIONS else "S2"


RTC_COLLECTION = "sentinel-1-rtc"
_SAS = "https://planetarycomputer.microsoft.com/api/sas/v1/token"


@dataclass
class SceneRef:
    scene_id: str
    platform: str
    datetime: str
    collection: str
    adapter: str
    relative_orbit: int | None
    pass_direction: str | None
    source_uri: str
    item: dict = field(repr=False)

    @property
    def cloud_cover(self) -> float | None:
        return self.item.get("properties", {}).get("eo:cloud_cover")

    @property
    def at(self) -> datetime:
        d = datetime.fromisoformat(self.datetime.replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=timezone.utc)

    @property
    def footprints(self) -> list[dict]:
        """Outlines of every tile this look at the ground is assembled from."""
        return [i.get("geometry") for i in (self.item, *self.item.get(MOSAIC, []))]


def scene_ref(item: dict, adapter: str, scene_id: str | None = None) -> SceneRef:
    """A scene from its catalogue item. Runs and observations keep whole items, so a scene
    can be read again without asking the catalogue."""
    p = item["properties"]
    return SceneRef(
        scene_id=scene_id or item["id"], platform=p.get("platform", "unknown"),
        datetime=p["datetime"], collection=item.get("collection", ""), adapter=adapter,
        relative_orbit=_relative_orbit(p),
        pass_direction=(p.get("sat:orbit_state") or "").upper() or None,
        source_uri=(item.get("links") or [{}])[0].get("href", item["id"]), item=item)


#: Where the other tiles of the same overpass travel inside a stored item.
MOSAIC = "snitch:mosaic"


def _slim(item: dict) -> dict:
    """What it takes to find and read a scene again. Whole items run to 30 KB each, most
    of it alternative formats of the same bands."""
    keep = {k: item[k] for k in ("id", "collection", "geometry", "bbox", "properties")
            if k in item}
    keep["assets"] = {k: {"href": v["href"]} for k, v in item.get("assets", {}).items()
                      if "href" in v and not k.endswith("-jp2")}
    keep["links"] = [l for l in item.get("links", []) if l.get("rel") == "self"][:1] \
        or item.get("links", [])[:1]
    return keep


def _processing(item: dict) -> float:
    """ESA processing baseline as a number (05.10 -> 5.1); 0 when unknown."""
    p = item.get("properties", {})
    raw = p.get("s2:processing_baseline") or p.get("processing:version") or ""
    m = re.match(r"\s*0*(\d+)\.(\d+)", str(raw))
    return float(f"{m[1]}.{m[2]}") if m else 0.0


def acquisitions(scenes: list[SceneRef], aoi: dict, join: bool = True) -> list[SceneRef]:
    """One entry per overpass, oldest first.

    A catalogue lists files, not looks at the ground. The same overpass can appear as two
    overlapping tiles, as an old and a new reprocessing of each, or as two tiles that only
    cover the area between them. Counted separately they would confirm each other, crowd
    the statistics, or each be thrown out for covering half the site. So each overpass
    becomes its best tile plus whichever others show ground that one does not. ``join`` is
    off for a source that can only read one tile at a time."""
    groups: list[list[SceneRef]] = []
    for s in sorted(scenes, key=lambda s: s.at):
        if groups and s.at - groups[-1][0].at <= SAME_PASS:
            groups[-1].append(s)
        else:
            groups.append([s])
    out = []
    for group in groups:
        # Newest processing first, then the tile that shows most; the id settles ties so
        # that every date is read from the same tile wherever there is a choice.
        ranked = sorted(group, key=lambda s: (
            -_processing(s.item),
            -round(geo.coverage([s.item.get("geometry")], aoi), 2), s.scene_id))
        chosen, covered = [ranked[0]], geo.coverage([ranked[0].item.get("geometry")], aoi)
        for s in ranked[1:] if join else ():
            if covered > 0.995:
                break
            wider = geo.coverage([c.item.get("geometry") for c in (*chosen, s)], aoi)
            if wider > covered + 0.005:
                chosen.append(s)
                covered = wider
        chosen.sort(key=lambda s: -round(geo.coverage([s.item.get("geometry")], aoi), 2))
        first, item = chosen[0], _slim(chosen[0].item)
        if chosen[1:]:
            item[MOSAIC] = [_slim(s.item) for s in chosen[1:]]
        out.append(replace(first, item=item))
    return out


class StacAdapter:
    """One class for every STAC-API source; they differ only by base URL."""

    def __init__(self, name: str):
        self.name = name
        self.base, self.collection = ENDPOINTS[name]
        self.supported_collections = [self.collection]
        self.skipped: list[dict] = []

    def search(self, aoi: dict, start: datetime, end: datetime,
               collection: str | None = None, limit: int = MAX_ITEMS,
               max_cloud: float = 90.0) -> list[SceneRef]:
        coll = collection or self.collection
        body = {
            "collections": [coll],
            # Normalise here rather than only at ingress: projects stored before this
            # existed still hold the raw drawn shape, and every STAC call routes here.
            "intersects": geo.clean(aoi),
            "datetime": f"{start.date()}T00:00:00Z/{end.date()}T23:59:59Z",
            "limit": 100,
        }
        # Radar has no cloud property to filter on, and asking for "under 100%" would drop
        # exactly the fully clouded scenes a caller at 100 wants to know about.
        if coll not in SAR_COLLECTIONS and max_cloud < 100:
            body["query"] = {"eo:cloud_cover": {"lt": max_cloud}}
        items = []
        # STAC pagination: the `next` link carries its own method and body. Earth
        # Search returns method=POST with the paging token merged into the original
        # query; re-issuing it as a bare GET (or a POST with no body) silently drops
        # every filter and returns the unfiltered catalogue — S1 GRD scenes nowhere
        # near the AOI, which then fail on band lookup, footprint, and bucket auth.
        method, url, payload = "POST", f"{self.base}/search", body
        timeout = float(config.get("adapters.timeout_s", 60))
        with httpx.Client(timeout=timeout, follow_redirects=True) as c:
            while url and len(items) < limit:
                page = _ask(c, method, url, payload)
                got = page.get("features", [])
                items += got
                link = next((l for l in page.get("links", [])
                             if l.get("rel") == "next"), None)
                if not got or not link:
                    break
                method = link.get("method", "GET").upper()
                url = link["href"]
                next_body = link.get("body")
                if method == "POST":
                    # merge=true means the body is a delta on the request just sent.
                    payload = ({**(payload or {}), **next_body}
                               if link.get("merge") and next_body else next_body)
                    if payload is None:
                        break   # a POST next link with no body cannot be filtered
                else:
                    payload = next_body if link.get("merge") else None
            else:
                if url and len(items) >= limit:
                    log.warning("catalogue search cut off", extra={"extra": {
                        "adapter": self.name, "items": len(items),
                        "oldest": min((i["properties"]["datetime"] for i in items),
                                      default=None)}})
        wrong = {i.get("collection") for i in items} - {coll}
        if wrong:
            raise RuntimeError(
                f"{self.name} returned collections {sorted(wrong)} for a "
                f"{coll} search; refusing to mix sensors")
        return [self._ref(i) for i in items[:limit]]

    def _ref(self, item: dict) -> SceneRef:
        return scene_ref({"collection": self.collection, **item}, self.name)

    def load(self, scenes: SceneRef | list[SceneRef], aoi: dict, bands: list[str],
             resolution: float | None = None, target_crs: str | None = None,
             buffer_px: int = 0):
        """Windowed read into an xarray Dataset with dims ``time, y, x``.

        Every band and scene is reprojected to one AOI-derived analysis grid. Only the
        buffered AOI window is read from each source COG; whole scenes are never read.

        S2 arrays are surface reflectance. S1 RTC arrays are **linear gamma0 power**,
        not dB: the Wishart detector needs unlogged intensities, and every dB figure a
        detector or the UI wants is one `10*log10` away. Converting here would be
        lossy in the direction that matters."""
        import xarray as xr

        scenes = [scenes] if isinstance(scenes, SceneRef) else list(scenes)
        if not scenes:
            raise ValueError("load requires at least one scene")
        opened = self._gdal()
        if not (target_crs and resolution):
            import rasterio
            with opened(), rasterio.open(self._sign(self._href(scenes[0], bands[0]))) as f:
                target_crs = target_crs or str(f.crs)
                resolution = resolution or min(abs(f.transform.a), abs(f.transform.e))
        crs, res = target_crs, float(resolution)
        transform, height, width = analysis_grid(aoi, crs, res, buffer_px)
        xs = transform.c + (np.arange(width) + 0.5) * res
        ys = transform.f - (np.arange(height) + 0.5) * res

        datasets = []
        for scene in scenes:
            sar = scene.collection in SAR_COLLECTIONS
            tiles = [scene.item, *scene.item.get(MOSAIC, [])]

            def plane(band: str) -> np.ndarray:
                out = None
                for tile in tiles:
                    got = self._read(opened, tile, band, sar, crs, transform,
                                     (height, width))
                    out = got if out is None else np.where(np.isfinite(out), out, got)
                    if np.isfinite(out).all():
                        break
                return out

            # Each band is its own file on the other side of the world: reading them side
            # by side is the difference between a backtest of minutes and of hours.
            with ThreadPoolExecutor(max_workers=min(len(bands), 8)) as pool:
                planes = dict(zip(bands, pool.map(plane, bands)))
            azimuth, zenith = _sun(scene.item)
            ds = xr.Dataset(
                {b: (("time", "y", "x"), v[None]) for b, v in planes.items()},
                coords={"time": [np.datetime64(scene.at.replace(tzinfo=None))],
                        "y": ys, "x": xs})
            ds.attrs.update({"crs": crs, "transform": transform, "resolution_m": res,
                             "scene_id": scene.scene_id, "solar_azimuth": azimuth,
                             "solar_zenith": zenith})
            datasets.append(ds)
        return xr.concat(datasets, dim="time") if len(datasets) > 1 else datasets[0]

    def _gdal(self):
        """A factory of read environments. Each reading thread needs its own."""
        import rasterio
        session = cdse.session() if self.name == "cdse" else None
        return lambda: rasterio.Env(session=session, **GDAL_OPTIONS)

    def _read(self, opened, item: dict, band: str, sar: bool, crs: str, transform,
              shape: tuple) -> np.ndarray:
        """One band of one tile on the analysis grid, in physical units, NaN where the tile
        has no data. Only the window the grid needs is fetched."""
        import rasterio
        from rasterio.vrt import WarpedVRT
        from rasterio.warp import Resampling
        height, width = shape
        with opened(), rasterio.open(self._sign(_asset(item, band, self.name))) as src:
            nodata = src.nodata if src.nodata is not None else 0
            with WarpedVRT(src, crs=crs, transform=transform, width=width, height=height,
                           src_nodata=nodata, nodata=np.nan, dtype="float32",
                           resampling=(Resampling.nearest if band in CATEGORICAL
                                       else Resampling.bilinear)) as warped:
                out = warped.read(1).astype("float32")
        if sar:
            out[~np.isfinite(out) | (out <= 0)] = np.nan
        elif band not in CATEGORICAL:
            out = out / 10000.0 + _boa_offset(item)
        return out

    def _sign(self, href: str) -> str:
        """Make an asset href readable. Planetary Computer blobs get an anonymous
        SAS token; CDSE s3://eodata paths become /vsis3/ paths read with the
        short-lived S3 keys exchanged by snitch.cdse."""
        if href.startswith("s3://eodata/"):
            if not cdse.configured():
                raise RuntimeError(
                    "CDSE pixels need CDSE_CLIENT_ID and CDSE_CLIENT_SECRET (an "
                    "API client created in the CDSE portal); without them only "
                    "Earth Search can serve optical scenes")
            return "/vsis3/" + href[len("s3://"):]
        if "blob.core.windows.net" not in href or "?" in href:
            return href
        acct, container = href.split("//")[1].split(".")[0], href.split("/")[3]
        return f"{href}?{sas_token(acct, container)}"

    def _href(self, scene: SceneRef, band: str) -> str:
        return _asset(scene.item, band, self.name)

    def health(self) -> dict:
        if self.name == "cdse":
            # The catalogue is public; the pixels are not. Healthy means the S3 key
            # exchange works, not merely that the catalogue answered.
            if not cdse.configured():
                return {"adapter": self.name, "ok": False,
                        "error": "CDSE_CLIENT_ID / CDSE_CLIENT_SECRET are not set; "
                                 "optical scenes fall back to Earth Search, whose "
                                 "scenes carry no CDSE cloud layers"}
            try:
                cdse.s3_credentials()
                cdse.session()
                return {"adapter": self.name, "ok": True,
                        "s3": "credentials exchanged"}
            except Exception as e:  # noqa: BLE001
                return {"adapter": self.name, "ok": False, "error": why(e)}
        try:
            with httpx.Client(timeout=15) as c:
                r = c.get(f"{self.base}/collections/{self.collection}")
            r.raise_for_status()
            return {"adapter": self.name, "ok": True, "status": r.status_code}
        except Exception as e:  # noqa: BLE001
            return {"adapter": self.name, "ok": False, "error": why(e)}


def _ask(client: httpx.Client, method: str, url: str, payload: dict | None,
         attempts: int = 4) -> dict:
    """One catalogue request, waiting out the moments when it is overloaded."""
    for attempt in range(attempts):
        last = attempt == attempts - 1
        try:
            r = (client.post(url, json=payload) if method == "POST"
                 else client.get(url, params=payload))
            if r.status_code not in (429, 500, 502, 503, 504) or last:
                r.raise_for_status()
                return r.json()
            wait = float(r.headers.get("Retry-After") or 2 ** attempt)
        except httpx.TransportError:
            if last:
                raise
            wait = 2 ** attempt
        time.sleep(min(wait, 30.0))
    raise RuntimeError("unreachable")  # pragma: no cover


def analysis_grid(aoi: dict, crs: str, res: float, buffer_px: int = 0):
    """The pixel grid an area is analysed on: (transform, height, width).

    Snapped to whole multiples of the resolution, which is how Sentinel products are laid
    out, so that a 10 m band in its own zone is copied and not blurred by half a pixel."""
    from rasterio.transform import from_origin
    from rasterio.warp import transform_geom
    from shapely.geometry import shape
    minx, miny, maxx, maxy = shape(transform_geom("EPSG:4326", crs, aoi)).bounds
    left, top = np.floor(minx / res) - buffer_px, np.ceil(maxy / res) + buffer_px
    width = max(1, int(np.ceil(maxx / res) + buffer_px - left))
    height = max(1, int(top - np.floor(miny / res) + buffer_px))
    cap = int(config.get("adapters.max_pixels", MAX_GRID_PIXELS))
    if width * height > cap:
        km2 = width * height * res * res / 1e6
        raise ValueError(
            f"This area is {width * height:,} pixels on the {res:g} m analysis "
            f"grid (≈{km2:,.0f} km²), past the {cap:,}-pixel ceiling. That is not "
            "a big job, it is an out-of-memory crash: split the area into "
            "smaller projects (adapters.max_pixels raises the ceiling if you "
            "really mean it).")
    return from_origin(left * res, top * res, res, res), height, width


def _asset(item: dict, band: str, adapter: str) -> str:
    assets = item["assets"]
    base = (band, band.lower(), _ALIASES.get(band, band))
    keys = list(base)
    if adapter == "cdse":
        # CDSE's 2025 STAC renamed every band to <BAND>_<res> (B04_10m, SCL_20m…).
        # Finest first: the analysis grid reprojects either way.
        keys += [f"{k}_{r}" for k in base for r in ("10m", "20m", "60m")]
    for key in keys:
        if key in assets:
            return assets[key]["href"]
    raise KeyError(f"band {band} not in {item['id']}: {sorted(assets)}")


def _boa_offset(item: dict) -> float:
    """Since processing baseline 04.00 (January 2022) ESA stores surface reflectance with
    1000 added, so that dark pixels do not clip at zero. Left in, every ratio index drops
    on the day the format changed. Earth Search already removes it, and says so."""
    if item.get("properties", {}).get("earthsearch:boa_offset_applied"):
        return 0.0
    return -0.1 if _processing(item) >= 4.0 else 0.0


def _sun(item: dict) -> tuple[float | None, float | None]:
    p = item.get("properties", {})
    azimuth = p.get("s2:mean_solar_azimuth", p.get("view:sun_azimuth"))
    zenith = p.get("s2:mean_solar_zenith")
    if zenith is None and p.get("view:sun_elevation") is not None:
        zenith = 90.0 - float(p["view:sun_elevation"])
    return azimuth, zenith


def _relative_orbit(p: dict) -> int | None:
    if p.get("sat:relative_orbit") is not None:
        return p["sat:relative_orbit"]
    m = re.search(r"_R(\d{3})_", str(p.get("s2:product_uri", "")))
    return int(m[1]) if m else None


_SAS_MAX_ATTEMPTS = 5


def _sas_fetch(account: str, container: str) -> str:
    """Mint a read SAS token, backing off on Planetary Computer's throttling.

    The token endpoint is aggressively rate-limited. A bare retry (one per scene in a
    backtest) turns a single 429 into a storm against the very endpoint that is already
    throttling us, so honour Retry-After and back off with jitter instead."""
    import random
    url = f"{_SAS}/{account}/{container}"
    for attempt in range(_SAS_MAX_ATTEMPTS):
        r = httpx.get(url, timeout=30)
        if r.status_code not in (429, 503) or attempt == _SAS_MAX_ATTEMPTS - 1:
            r.raise_for_status()
            return r.json()["token"]
        wait = float(r.headers.get("Retry-After") or 2 ** attempt) + random.uniform(0, 0.5)
        time.sleep(min(wait, 30.0))
    raise RuntimeError("unreachable")  # pragma: no cover


@lru_cache(maxsize=8)
def _sas_token(account: str, container: str, _bucket: int = 0) -> str:
    return _sas_fetch(account, container)


_SAS_LOCK = threading.Lock()


def sas_token(account: str, container: str) -> str:
    # ponytail: tokens last ~24 h; a 30-minute cache bucket beats parsing msft:expiry.
    # One caller at a time: bands are read side by side, and eight threads asking for the
    # same new token at once is how to get throttled.
    with _SAS_LOCK:
        return _sas_token(account, container, int(time.time()) // 1800)


_ALIASES = {"B02": "blue", "B03": "green", "B04": "red", "B08": "nir",
            "B8A": "nir08", "B11": "swir16", "B12": "swir22", "SCL": "scl",
            "cloud_probability": "cloud_probability", "cs": "cs"}


def as_array_dict(data) -> dict:
    """Normalize xarray production loads and lightweight synthetic test adapters."""
    if isinstance(data, dict):
        return data
    if not hasattr(data, "data_vars"):
        raise TypeError(f"unsupported adapter load result: {type(data).__name__}")
    out = {name: np.asarray(value.isel(time=0).values, dtype="float32")
           for name, value in data.data_vars.items()}
    out["_crs"] = data.attrs["crs"]
    out["_transform"] = data.attrs["transform"]
    out["_resolution_m"] = data.attrs.get("resolution_m")
    out["_solar_azimuth"] = data.attrs.get("solar_azimuth")
    out["_solar_zenith"] = data.attrs.get("solar_zenith")
    return out


def load_scene(adapter, scene: SceneRef, aoi: dict, bands: list[str],
               resolution: float | None = None, target_crs: str | None = None,
               buffer_px: int = 0) -> dict:
    """Compatibility boundary for protocol adapters and small synthetic fixtures."""
    if isinstance(adapter, StacAdapter):
        loaded = adapter.load(scene, aoi, bands, resolution=resolution,
                              target_crs=target_crs, buffer_px=buffer_px)
    else:
        try:
            loaded = adapter.load(scene, aoi, bands, resolution=resolution,
                                  target_crs=target_crs, buffer_px=buffer_px)
        except TypeError:
            # Three-argument synthetic fixtures: no grid control, and none needed.
            loaded = adapter.load(scene, aoi, bands)
    return as_array_dict(loaded)


def get_adapter(name: str) -> StacAdapter:
    return StacAdapter(name)


def usable(preference: list[str], sensor: str | None = None) -> list[str]:
    """The sources worth asking, in order: switched on, carrying this sensor's data, and
    set up. A source nobody configured is not a source that failed."""
    names = [n for n in preference if config.get(f"adapters.{n}.enabled", True)]
    if sensor:
        names = [n for n in names if sensor_of(n) == sensor]
        if not names:
            raise RuntimeError(f"NO_SOURCE_FOR_SENSOR: no enabled source serves {sensor}")
    ready = [n for n in names if n != "cdse" or cdse.configured()]
    return ready or names


def first_healthy(preference: list[str], sensor: str | None = None) -> StacAdapter:
    """`sensor` ("S1"/"S2") restricts the candidates to sources that actually carry
    that data. Without it an optical project whose preference lists a radar source
    loads S1 scenes and every band lookup fails with `band B02 not in S1..._GRDH...`.

    The result's ``skipped`` names the sources that should have answered and did not."""
    skipped = []
    for name in usable(preference, sensor):
        a = get_adapter(name)
        h = a.health()
        if h["ok"]:
            a.skipped = skipped
            return a
        skipped.append(h)
    raise RuntimeError("; ".join(f"{title(h['adapter'])}: {h.get('error', 'no answer')}"
                                 for h in skipped)
                       or "no source of such images is switched on")
