"""AOI helpers: area, analysis CRS, footprints, and moving between rasters and shapes."""
import math

from shapely import force_2d, get_num_coordinates, make_valid
from shapely.affinity import translate
from shapely.geometry import mapping, shape
from shapely.ops import unary_union


def _outlines(doc) -> list:
    """Every polygon in a GeoJSON document of whatever kind."""
    kind = doc.get("type") if isinstance(doc, dict) else None
    if kind == "FeatureCollection":
        return [g for f in doc.get("features") or [] for g in _outlines(f)]
    if kind == "Feature":
        return _outlines(doc.get("geometry"))
    if kind == "GeometryCollection":
        return [x for g in doc.get("geometries") or [] for x in _outlines(g)]
    return [shape(doc)] if kind in ("Polygon", "MultiPolygon") else []


def _turned_back(outline):
    """The same ground with its longitudes from -180 to 180. A map that can be pushed round the
    world several times counts on: a field in Samoa can be at 188 degrees there."""
    west, south, east, north = outline.bounds
    if west < -540 or east > 540 or south < -90 or north > 90:
        return outline                       # metres of some projection, or nonsense
    return translate(outline, -360 * math.floor((west + east) / 720 + 0.5))


def clean(aoi: dict) -> dict:
    """The area of any GeoJSON document, as one valid polygon or multipolygon.

    Hand-drawn polygons routinely carry duplicate consecutive vertices (a stray
    double-click) or lines that cross (a bow tie). Earth Search rejects the former
    with a bare 400 -- "Cannot determine orientation: edges adjacent to (x,y)
    coincide" -- which surfaced as an unexplained coverage-check failure. All the ground that
    is enclosed counts, on whichever side of a crossing it lies. Files exported from a GIS hold
    features, often several, and sometimes heights.
    """
    outlines = _outlines(aoi)
    if not outlines:
        raise ValueError("There is no area in it, only points or lines. Snitch needs at "
                         "least one polygon.")
    parts = [g for g in (make_valid(force_2d(g), method="structure", keep_collapsed=False)
                         for g in outlines) if not g.is_empty]
    if not parts:
        raise ValueError("That shape encloses no area. Draw it again.")
    fixed = unary_union([_turned_back(g) for g in parts])
    west, south, east, north = fixed.bounds
    if west < -540 or east > 540 or south < -90 or north > 90:
        raise ValueError("Those coordinates are not longitude and latitude in degrees. "
                         "Export the shape in WGS 84 (EPSG:4326).")
    if west < -180 or east > 180:
        raise ValueError("This area lies across the 180° line in the Pacific Ocean. Make it two "
                         "sites, one on each side of the line.")
    if east - west > 90:
        raise ValueError("Its parts lie on both sides of the 180° line in the Pacific Ocean, or "
                         "too far apart for one site. Make each of them a site of its own.")
    # Coasts and parcels come with a corner every few centimetres. A pixel is ten metres wide.
    for metres in (1, 2, 5, 10):
        if get_num_coordinates(fixed) <= MAX_CORNERS:
            break
        fixed = fixed.simplify(metres / 111_320)
    return mapping(fixed)


#: An outline with more corners than this makes every page of the site slow.
MAX_CORNERS = 10_000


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


def part_of(aoi: dict, point: tuple[float, float]) -> str:
    """Which part of a site a point is in, the way people say it: "north-east", "centre"."""
    w, s, e, n = shape(aoi).bounds

    def third(value, low, high, names):
        share = (value - low) / (high - low) if high > low else 0.5
        return names[0] if share < 1 / 3 else names[2] if share > 2 / 3 else names[1]
    ns = third(point[1], s, n, ("south", "", "north"))
    ew = third(point[0], w, e, ("west", "", "east"))
    return "-".join(x for x in (ns, ew) if x) or "centre"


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


def corners(transform, shape: tuple, crs) -> list[list[float]]:
    """Where a grid lies on a map: its corners as lon/lat, clockwise from the north-west.
    One by one, because a rectangle in UTM is slightly turned there."""
    from rasterio.transform import xy
    from rasterio.warp import transform as warp
    h, w = shape
    xs, ys = xy(transform, [0, 0, h, h], [0, w, w, 0], offset="ul")
    return [[round(x, 6), round(y, 6)] for x, y in zip(*warp(crs, "EPSG:4326", xs, ys))]
