"""AOI helpers: area, analysis CRS, footprints, and moving between rasters and shapes."""
import math

from shapely.geometry import mapping, shape
from shapely.ops import unary_union


def clean(aoi: dict) -> dict:
    """Normalise a user-drawn geometry before it is stored or sent to a STAC API.

    Hand-drawn polygons routinely carry duplicate consecutive vertices (a stray
    double-click) or self-intersections (a bowtie). Earth Search rejects the former
    with a bare 400 -- "Cannot determine orientation: edges adjacent to (x,y)
    coincide" -- which surfaced as an unexplained coverage-check failure. buffer(0)
    drops the duplicates and splits the bowtie into a valid MultiPolygon.
    """
    fixed = shape(aoi).buffer(0)
    if fixed.is_empty:
        raise ValueError("That shape encloses no area. Draw it again.")
    minx, miny, maxx, maxy = fixed.bounds
    if not all(map(math.isfinite, fixed.bounds)) or minx < -180 or maxx > 180 \
            or miny < -90 or maxy > 90:
        raise ValueError("Those coordinates are not longitude and latitude in degrees. "
                         "Export the shape in WGS 84 (EPSG:4326).")
    return mapping(fixed)


def utm_crs(aoi: dict) -> str:
    """UTM zone EPSG code for the AOI centroid — the project's analysis CRS."""
    c = shape(aoi).centroid
    zone = min(int((c.x + 180) // 6) + 1, 60)
    return f"EPSG:{326 if c.y >= 0 else 327}{zone:02d}"


def area_km2(aoi: dict) -> float:
    """Geodesic area via an equal-area projection centred on the AOI."""
    from pyproj import Geod
    g = shape(aoi)
    geod = Geod(ellps="WGS84")
    polys = g.geoms if g.geom_type == "MultiPolygon" else [g]
    return sum(abs(geod.geometry_area_perimeter(p)[0]) for p in polys) / 1e6


def pixel_area_m2(transform) -> float:
    return abs(transform.a * transform.e)


def vectorise(mask, transform, crs: str) -> dict:
    """Binary mask -> GeoJSON MultiPolygon in EPSG:4326."""
    from rasterio.features import shapes
    from rasterio.warp import transform_geom

    outlines = [geom for geom, val in shapes(mask.astype("uint8"), mask=mask,
                                             transform=transform) if val == 1]
    if not outlines:
        return {"type": "MultiPolygon", "coordinates": []}
    polys = [shape(g) for g in transform_geom(crs, "EPSG:4326", outlines, precision=-1)]
    from shapely.geometry import MultiPolygon
    u = unary_union(polys)
    return mapping(u if u.geom_type == "MultiPolygon" else MultiPolygon([u]))


def rasterise(geometry: dict, crs: str, transform, grid: tuple):
    """GeoJSON in EPSG:4326 -> boolean mask of the pixels whose centre lies inside."""
    import numpy as np
    from rasterio.features import geometry_mask
    from rasterio.warp import transform_geom
    if not geometry or not geometry.get("coordinates"):
        return np.zeros(grid, bool)
    # precision=-1 keeps full doubles; rounding to six decimals moves edges by a decimetre
    # and flips pixel centres that were vectorised from this very grid.
    return geometry_mask([transform_geom("EPSG:4326", crs, geometry, precision=-1)], grid,
                         transform, all_touched=False, invert=True)


def overlaps(a: dict, b: dict) -> bool:
    return shape(a).buffer(0).intersection(shape(b).buffer(0)).area > 0


def iou(a: dict, b: dict) -> float:
    ga, gb = shape(a).buffer(0), shape(b).buffer(0)
    u = ga.union(gb).area
    return (ga.intersection(gb).area / u) if u else 0.0


def coverage(footprints: list, aoi: dict) -> float:
    """Share of the area that these scene footprints cover together. A scene that does not
    say where it is gets the benefit of the doubt; its missing pixels are counted later."""
    target = shape(aoi)
    parts = []
    for f in footprints:
        try:
            parts.append(shape(f).buffer(0))
        except Exception:  # noqa: BLE001
            return 1.0
    if not parts or not target.area:
        return 1.0
    return float(unary_union(parts).intersection(target).area / target.area)


def landmark(geometry: dict) -> tuple[float, float] | None:
    """One (longitude, latitude) to look up on any map: a point inside the largest patch.
    The centre of several patches is usually a spot where nothing happened."""
    if not geometry or not geometry.get("coordinates"):
        return None
    g = shape(geometry)
    largest = max(getattr(g, "geoms", [g]), key=lambda part: part.area)
    point = largest.representative_point()
    return point.x, point.y


def bbox(aoi: dict) -> tuple:
    return shape(aoi).bounds


def suggest_cron(aoi: dict, sensor: str) -> str:
    """Check every night. How often an image *arrives* depends on the satellite and the
    latitude, but asking the catalogue costs one small request, and a check that waits for
    the average revisit finds each image days after it was published."""
    return "23 3 * * *"


def revisit_days(aoi: dict, sensor: str) -> int:
    """Roughly how often a new image can be expected here. S2 is 5 days at the equator,
    tightening toward the poles as swaths overlap; S1 repeats one orbit every 12 days per
    satellite, 6 with two flying."""
    lat = abs(shape(aoi).centroid.y)
    if sensor == "S1":
        return 6
    return 5 if lat < 30 else (3 if lat < 60 else 2)
