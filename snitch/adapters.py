"""Where images come from. Search returns SceneRefs; load reads the window a site needs.

Every source here answers anybody. None of them wants an account or a key, so there is nothing
that could expire, run out of budget, or tie a watched place to somebody's name."""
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

from . import config, geo
from .fetch import GDAL_OPTIONS, patiently, twice, why
from .log import log

ENDPOINTS = {"earthsearch": "https://earth-search.aws.element84.com/v1",
             "planetary": "https://planetarycomputer.microsoft.com/api/stac/v1"}

#: What they are asked for. Of radar, the images that are corrected for terrain already (gamma0 in
#: UTM). The raw ones that Earth Search lists would need that done here, and lie in a store that
#: bills whoever reads them.
COLLECTIONS = {"S2": "sentinel-2-l2a", "S1": "sentinel-1-rtc"}

#: Whom to ask for each kind of image unless a site says otherwise, the best first.
SOURCES = {"S2": ["earthsearch", "planetary"], "S1": ["planetary"]}

#: Sources of earlier versions, which wanted an account. See ``elsewhere``.
RETIRED = {"cdse": "Copernicus Data Space", "gee": "Google Earth Engine"}

#: The most pixels one image may have: 50 million of 10 m are 5,000 km². A large site is slow,
#: not wrong, as long as the computer has the memory for it.
MAX_GRID_PIXELS = 50_000_000

#: The memory that the worker needs for what it reads, most of it while it learns what is normal.
#: Measured from 50 to 400 km².
GB_PER_1000_KM2 = {"S2": 5.0, "S1": 3.3}


#: A search that reaches this many items is cut off, and says so. Three years over the
#: corner where four Sentinel-2 tiles meet is about 3,000.
MAX_ITEMS = 6000

#: Images of one overpass are cut into tiles, and tiles into reprocessings. Anything this
#: close in time is one look at the ground, whatever it is called. Some catalogues say when the
#: tile was taken and others when the satellite began to record, which near Cape Town is 34
#: minutes earlier. Until the ground is seen anew it takes days, and near the poles 50 minutes.
SAME_PASS = timedelta(minutes=45)

#: Layers that hold classes, not measurements: never interpolated, never scaled.
CATEGORICAL = {"SCL"}

def title(name: str) -> str:
    """What people know a source as, which is also what the settings call it."""
    setting = config.SETTINGS.get(f"adapters.{name}.enabled")
    return setting.label if setting else RETIRED.get(name, name)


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
        return _moment(self.datetime)

    @property
    def tiles(self) -> list[dict]:
        """The entries of the catalogue that this look at the ground is assembled from."""
        return [self.item, *self.item.get(MOSAIC, [])]

    @property
    def footprints(self) -> list[dict]:
        """Outlines of all of them."""
        return [i.get("geometry") for i in self.tiles]

    @property
    def listed(self) -> datetime:
        """When the archive had the first of them, or, where it does not say, when the image was
        taken."""
        said = [i["properties"].get("created") for i in self.tiles]
        return min((_moment(t) for t in said if t), default=self.at)


def _moment(iso: str) -> datetime:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def scene_ref(item: dict, adapter: str, scene_id: str | None = None,
              sensed_at: str | None = None) -> SceneRef:
    """A scene from its catalogue item. Runs and observations keep whole items, so a scene
    can be read again without asking the catalogue. The name and time it goes by here can come
    from another source than the item."""
    p = item["properties"]
    return SceneRef(
        scene_id=scene_id or item["id"], platform=p.get("platform", "unknown"),
        datetime=sensed_at or p["datetime"], collection=item.get("collection", ""),
        adapter=adapter,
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
    m = re.match(r"\s*0*(\d+)\.(\d+)", str(raw)) \
        or re.search(r"_N(\d\d)(\d\d)_", str(item.get("id")))
    return float(f"{m[1]}.{m[2]}") if m else 0.0


def acquisitions(scenes: list[SceneRef], aoi: dict) -> list[SceneRef]:
    """One entry per overpass, oldest first.

    A catalogue lists files, not looks at the ground. The same overpass can appear as two
    overlapping tiles, as an old and a new reprocessing of each, or as two tiles that only
    cover the area between them. Counted separately they would confirm each other, crowd
    the statistics, or each be thrown out for covering half the site. So each overpass
    becomes its best tile plus whichever others show ground that one does not."""
    groups: list[list[SceneRef]] = []
    for s in sorted(scenes, key=lambda s: s.at):
        if groups and s.at - groups[-1][0].at <= SAME_PASS:
            groups[-1].append(s)
        else:
            groups.append([s])
    out = []
    for group in groups:
        # What anybody can read, then the newest processing, then the tile that shows most; the
        # id settles ties so that every date is read from the same tile wherever there is a
        # choice.
        ranked = sorted(group, key=lambda s: (
            _billed(s.item), -_processing(s.item),
            -round(geo.coverage([s.item.get("geometry")], aoi), 2), s.scene_id))
        chosen, covered = [ranked[0]], geo.coverage([ranked[0].item.get("geometry")], aoi)
        for s in ranked[1:]:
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
    """One class for every source: they speak the same language (STAC) and differ only by
    address."""
    #: How many images, and how many bands of each, are read side by side.
    images_at_once, bands_at_once = 3, 8

    def __init__(self, name: str):
        self.name, self.base = name, ENDPOINTS[name]
        self.skipped: list[dict] = []

    def search(self, aoi: dict, start: datetime, end: datetime, collection: str,
               limit: int = MAX_ITEMS, max_cloud: float = 90.0) -> list[SceneRef]:
        body = {
            "collections": [collection],
            # Normalise here rather than only at ingress: projects stored before this
            # existed still hold the raw drawn shape, and every STAC call routes here.
            "intersects": geo.clean(aoi),
            "datetime": f"{start.date()}T00:00:00Z/{end.date()}T23:59:59Z",
            "limit": 100,
        }
        # Radar has no cloud property to filter on, and asking for "under 100%" would drop
        # exactly the fully clouded scenes a caller at 100 wants to know about.
        if collection != COLLECTIONS["S1"] and max_cloud < 100:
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
        wrong = {i.get("collection") for i in items} - {collection}
        if wrong:
            raise RuntimeError(
                f"{self.name} returned collections {sorted(map(str, wrong))} for a "
                f"{collection} search; refusing to mix sensors")
        return [scene_ref(i, self.name) for i in items[:limit]]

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
        if any(_billed(t) for s in scenes for t in (s.item, *s.item.get(MOSAIC, []))):
            found = [elsewhere(s, aoi) for s in scenes]
            return found[0][0].load([s for _, s in found], aoi, bands, resolution, target_crs,
                                    buffer_px)
        if not (target_crs and resolution):
            import rasterio
            with rasterio.Env(**GDAL_OPTIONS), \
                    rasterio.open(self._sign(_asset(scenes[0].item, bands[0]))) as f:
                target_crs = target_crs or str(f.crs)
                resolution = resolution or min(abs(f.transform.a), abs(f.transform.e))
        crs, res = target_crs, float(resolution)
        transform, height, width = analysis_grid(aoi, crs, res, buffer_px)
        xs = transform.c + (np.arange(width) + 0.5) * res
        ys = transform.f - (np.arange(height) + 0.5) * res

        datasets = []
        for scene in scenes:
            sar = scene.collection == COLLECTIONS["S1"]
            tiles = [scene.item, *scene.item.get(MOSAIC, [])]

            def plane(band: str) -> np.ndarray:
                out = None
                for tile in tiles:
                    got = self._read(tile, band, sar, crs, transform, (height, width))
                    out = got if out is None else np.where(np.isfinite(out), out, got)
                    if np.isfinite(out).all():
                        break
                return out

            # Each band is its own file on the other side of the world: reading them side
            # by side is the difference between a backtest of minutes and of hours.
            with ThreadPoolExecutor(min(len(bands), self.bands_at_once)) as pool:
                planes = dict(zip(bands, pool.map(plane, bands)))
            azimuth, zenith = _sun(scene.item)
            ds = xr.Dataset(
                {b: (("time", "y", "x"), v[None]) for b, v in planes.items()},
                coords={"time": [np.datetime64(scene.at.replace(tzinfo=None))],
                        "y": ys, "x": xs})
            ds.attrs.update({"crs": crs, "transform": transform, "resolution_m": res,
                             "scene_id": scene.scene_id, "source": self.name,
                             "solar_azimuth": azimuth,
                             "solar_zenith": zenith})
            datasets.append(ds)
        return xr.concat(datasets, dim="time") if len(datasets) > 1 else datasets[0]

    def _read(self, item: dict, band: str, sar: bool, crs: str, transform,
              shape: tuple) -> np.ndarray:
        """One band of one tile on the analysis grid, in physical units, NaN where the tile
        has no data. Only the window the grid needs is fetched."""
        import rasterio
        from rasterio.vrt import WarpedVRT
        from rasterio.warp import Resampling
        height, width = shape

        def read() -> np.ndarray:
            # Each reading thread needs an environment of its own.
            with rasterio.Env(**GDAL_OPTIONS), \
                    rasterio.open(self._sign(_asset(item, band))) as src:
                nodata = src.nodata if src.nodata is not None else 0
                with WarpedVRT(src, crs=crs, transform=transform, width=width, height=height,
                               src_nodata=nodata, nodata=np.nan, dtype="float32",
                               resampling=(Resampling.nearest if band in CATEGORICAL
                                           else Resampling.bilinear)) as warped:
                    return warped.read(1).astype("float32")

        out = twice(read, f"{band} of {item['id']} from {title(self.name)}")
        if sar:
            out[~np.isfinite(out) | (out < FAINTEST)] = np.nan
        elif band not in CATEGORICAL:
            out = out / 10000.0 + _boa_offset(item)
        return out

    def _sign(self, href: str) -> str:
        """The files of the Planetary Computer open with a token that it hands to anybody who
        asks. The others need nothing."""
        if "blob.core.windows.net" not in href or "?" in href:
            return href
        acct, container = href.split("//")[1].split(".")[0], href.split("/")[3]
        return f"{href}?{sas_token(acct, container)}"

    def health(self) -> dict:
        wanted = next(COLLECTIONS[s] for s, names in SOURCES.items() if self.name in names)
        try:
            with httpx.Client(timeout=15) as c:
                r = c.get(f"{self.base}/collections/{wanted}")
            r.raise_for_status()
            return {"adapter": self.name, "ok": True}
        except Exception as e:  # noqa: BLE001
            return {"adapter": self.name, "ok": False, "error": why(e)}


def _ask(client: httpx.Client, method: str, url: str, payload: dict | None) -> dict:
    """One catalogue request."""
    r = patiently(lambda: client.post(url, json=payload) if method == "POST"
                  else client.get(url, params=payload))
    r.raise_for_status()
    return r.json()


def frame(aoi: dict, res: float = 10.0, crs: str | None = None) -> tuple[int, int, int, int]:
    """(left, top, height, width) in pixels of the rectangle around an area. It is what has to
    be read of every image: for a pipeline, or for two parks far apart, a hundred times the
    area itself."""
    from rasterio.warp import transform_geom
    from shapely.geometry import shape
    west, south, east, north = shape(
        transform_geom("EPSG:4326", crs or geo.utm_crs(aoi), aoi)).bounds
    left, top = int(np.floor(west / res)), int(np.ceil(north / res))
    return (left, top, max(1, top - int(np.floor(south / res))),
            max(1, int(np.ceil(east / res)) - left))


def frame_km2(aoi: dict, around_px: int = 0) -> float:
    *_, height, width = frame(aoi)
    return (height + 2 * around_px) * (width + 2 * around_px) / 1e4


def too_large(km2: float, res: float = 10.0) -> str | None:
    """Why a rectangle of this size cannot be read, or None if it can."""
    limit = int(config.get("adapters.max_pixels", MAX_GRID_PIXELS)) * res * res / 1e6
    if km2 <= limit:
        return None
    return (f"Images are read for the whole rectangle around an area, which here is {km2:,.0f} "
            f"km². This installation reads at most {limit:,.0f} km² at once. Draw a smaller area, "
            "or split it into several sites.")


def analysis_grid(aoi: dict, crs: str, res: float, buffer_px: int = 0):
    """The pixel grid an area is analysed on: (transform, height, width).

    Snapped to whole multiples of the resolution, which is how Sentinel products are laid
    out, so that a 10 m band in its own zone is copied and not blurred by half a pixel."""
    from rasterio.transform import from_origin
    left, top, height, width = frame(aoi, res, crs)
    if no := too_large(height * width * res * res / 1e6, res):
        raise ValueError(no)
    return (from_origin((left - buffer_px) * res, (top + buffer_px) * res, res, res),
            height + 2 * buffer_px, width + 2 * buffer_px)


def _key(assets: dict, band: str) -> str | None:
    """What one band is called. Earth Search goes by its colour, the others by its number."""
    return next((k for k in (band, band.lower(), _ALIASES.get(band, band)) if k in assets),
                None)


def _asset(item: dict, band: str) -> str:
    """The address of one band."""
    key = _key(item["assets"], band)
    if key is None:
        raise KeyError(f"band {band} not in {item['id']}: {sorted(item['assets'])}")
    return item["assets"][key]["href"]


def _billed(item: dict) -> bool:
    """Whether an entry leads to ESA's own files, in a store that bills whoever reads them. Two
    in a thousand of Earth Search's do, and near the date line one in six."""
    assets = item.get("assets") or {}
    key = _key(assets, "B04")
    return key is not None and assets[key]["href"].startswith("s3://")


def carries(scene: SceneRef, bands: list[str]) -> bool:
    """Whether an image has all of these bands, as far as the catalogue says. Radar was sent out
    in one polarisation only for some of the early images, and in another one near the poles."""
    assets = scene.item.get("assets")
    return not assets or all(_key(assets, b) for b in bands)


#: Sentinel-1 cannot measure an echo below some -30 dB. What lies below -40 comes from a damaged
#: file: on 17 December 2024 all of Gaza City was at -51 in one polarisation, and would have been
#: reported as destroyed in one go.
FAINTEST = 1e-4

#: Until this pass Earth Search handed most images on as ESA sends them, and since then none.
_AS_SENT_UNTIL = "2022-02-27T15:00"


def _boa_offset(item: dict) -> float:
    """Since processing baseline 04.00 (January 2022) ESA stores surface reflectance with 1000
    added, so that dark pixels do not clip at zero. Left in, every ratio index drops on the
    day the format changed. Taken out twice, a forest is greener than anything can be, and all
    of a site has changed.

    Earth Search takes it out itself, and notes whether it did. "Yes" is right. "No" stands on
    a million images and is right only for some of the first five weeks. Those are looked at."""
    p = item.get("properties", {})
    note, processing = p.get("earthsearch:boa_offset_applied"), _processing(item)
    if note or processing < 4.0:
        return 0.0
    if note is False and not (processing == 4.0 and p["datetime"] < _AS_SENT_UNTIL
                              and _as_sent(_asset(item, "B04"), _asset(item, "B12"))):
        return 0.0
    return -0.1


@lru_cache(maxsize=256)
def _darkest(href: str) -> float:
    """The darkest hundredth of a whole tile, from its smallest overview."""
    import rasterio

    def read() -> np.ndarray:
        with rasterio.Env(**GDAL_OPTIONS), rasterio.open(href) as src:
            return src.read(1, out_shape=(min(343, src.height), min(343, src.width)))
    values = twice(read, href.rsplit("/", 1)[-1])
    return float(np.percentile(values[values > 0], 1)) if (values > 0).any() else 0.0


_LOOKING = threading.Lock()


def _as_sent(*hrefs: str) -> bool:
    """Whether the 1000 are still in these bands. Water, shadow and forest then lie just above
    it, and otherwise far below."""
    with _LOOKING:          # the bands of an image are read side by side, and all of them ask
        return all(_darkest(href) > 750 for href in hrefs)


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


@lru_cache(maxsize=8)
def _sas_token(account: str, container: str, _bucket: int = 0) -> str:
    """A token to read Planetary Computer's files with. They hand out few in a short time."""
    r = patiently(lambda: httpx.get(f"{_SAS}/{account}/{container}", timeout=30), attempts=5)
    r.raise_for_status()
    return r.json()["token"]


_SAS_LOCK = threading.Lock()


def sas_token(account: str, container: str) -> str:
    # ponytail: tokens last ~24 h; a 30-minute cache bucket beats parsing msft:expiry.
    # One caller at a time: bands are read side by side, and eight threads asking for the
    # same new token at once is how to get throttled.
    with _SAS_LOCK:
        return _sas_token(account, container, int(time.time()) // 1800)


_ALIASES = {"B02": "blue", "B03": "green", "B04": "red", "B08": "nir",
            "B8A": "nir08", "B11": "swir16", "B12": "swir22"}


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
    out["_source"] = data.attrs.get("source")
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


def usable(preference: list[str], sensor: str) -> list[str]:
    """The sources worth asking for this kind of image, in order."""
    return [n for n in preference
            if n in SOURCES[sensor] and config.get(f"adapters.{n}.enabled", True)]


def first_healthy(preference: list[str], sensor: str) -> StacAdapter:
    """The first source that answers. Its ``skipped`` names those that should have and did
    not."""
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


def elsewhere(scene: SceneRef, aoi: dict) -> tuple[StacAdapter, SceneRef]:
    """An image whose files are out of reach where it was found, from a source that anybody can
    read: the first one is no longer asked, or bills for them. It is the same overpass at another
    address, and keeps the name and time it has on record."""
    trouble = None
    for name in usable(SOURCES["S2"], "S2"):
        source = get_adapter(name)
        try:
            near = source.search(aoi, scene.at - SAME_PASS, scene.at + SAME_PASS,
                                 COLLECTIONS["S2"], max_cloud=100)
        except Exception as e:  # noqa: BLE001 - the next one may have it
            trouble = e
            continue
        # Whoever asks gets whole days. And two satellites can pass within that time close to
        # the poles.
        near = [s for s in acquisitions([s for s in near if not _billed(s.item)], aoi)
                if abs(s.at - scene.at) <= SAME_PASS]
        if near:
            found = min(near, key=lambda s: abs(s.at - scene.at))
            return source, replace(found, scene_id=scene.scene_id, datetime=scene.datetime)
    raise LookupError(f"The image of {scene.datetime[:10]} came from {title(scene.adapter)}, "
                      "where it cannot be read without an account, and no other source has it"
                      + (f" ({why(trouble)})" if trouble else "") + ".") from trouble
