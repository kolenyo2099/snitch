"""The duplicate-vertex case that made Earth Search answer 400 on hand-drawn shapes."""
import numpy as np
import pytest

from snitch import db, geo


def test_duplicate_vertex_is_dropped():
    dup = {"type": "Polygon", "coordinates": [[[-70, -33.5], [-70, -33.5],
                                               [-69.9, -33.5], [-69.9, -33.4],
                                               [-70, -33.5]]]}
    ring = geo.clean(dup)["coordinates"][0]
    assert all(a != b for a, b in zip(ring, ring[1:]))
    assert geo.area_km2(geo.clean(dup)) == pytest.approx(geo.area_km2(dup), rel=1e-6)


def test_self_intersection_becomes_valid():
    from shapely.geometry import shape
    bowtie = {"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [1, 0], [0, 1],
                                                  [0, 0]]]}
    assert not shape(bowtie).is_valid
    assert shape(geo.clean(bowtie)).is_valid


def _drawn(*corners):
    return {"type": "Polygon", "coordinates": [[*corners, corners[0]]]}


@pytest.mark.parametrize("corners, share", [
    # Both halves of a bow tie, not only the one that runs the right way round.
    (((0, 0), (.02, .02), (.02, 0), (0, .02)), .5),
    # A field with one corner dragged across the opposite side.
    (((0, 0), (.02, 0), (-.005, .02), (0, .02)), None),
    # A small field beside a large one, joined where the lines cross.
    (((0, 0), (.02, .02), (.02, .03), (.03, .03), (.03, .02), (0, .02)), None)])
def test_all_the_ground_that_is_enclosed_is_watched(corners, share):
    """Half of the area went missing without a word, and nothing on it was ever looked at."""
    from shapely import make_valid
    from shapely.geometry import shape
    drawn = make_valid(shape(_drawn(*corners)))
    kept = shape(geo.clean(_drawn(*corners)))
    assert kept.is_valid and kept.area == pytest.approx(drawn.area, rel=1e-9)
    if share:
        assert kept.area == pytest.approx(share * .02 ** 2)


def test_an_outline_with_a_corner_every_few_centimetres_is_thinned_out():
    """One of 150,000 corners stopped the page of the site."""
    from shapely.geometry import shape
    a = np.linspace(0, 2 * np.pi, 150_000, endpoint=False)
    r = .05 + .0000005 * np.sin(a * 9000)           # rough by half a decimetre
    given = _drawn(*zip((10 + r * np.cos(a)).tolist(), (50 + r * np.sin(a)).tolist()))
    kept = geo.clean(given)
    assert len(kept["coordinates"][0]) < geo.MAX_CORNERS
    lost = shape(given).symmetric_difference(shape(kept)).area
    assert lost / shape(given).area < 1e-3
    assert shape(kept).hausdorff_distance(shape(given)) * 111_320 < 10
    plain = _drawn((10, 50), (10.05, 50), (10.05, 50.000001), (10, 50.03))
    assert len(geo.clean(plain)["coordinates"][0]) == 5, "an ordinary one stays as it is"


def test_degenerate_shape_is_refused():
    with pytest.raises(ValueError):
        geo.clean({"type": "Polygon", "coordinates": [[[0, 0], [1, 1], [0, 0]]]})


def field(west, south=-16.8, wide=0.01):
    return {"type": "Polygon", "coordinates": [[
        [west, south], [west + wide, south], [west + wide, south + 0.01],
        [west, south + 0.01], [west, south]]]}


@pytest.mark.parametrize("drawn, meant", [(180.01, -179.99), (-180.02, 179.98), (368.0, 8.0),
                                          (179.98, 179.98), (-179.99, -179.99), (8.0, 8.0)])
def test_a_map_that_was_pushed_round_the_world_means_the_same_place(drawn, meant):
    """Next to the 180° line every area drawn was refused as "not longitude and latitude"."""
    from shapely.geometry import shape
    west, south, east, north = shape(geo.clean(field(drawn))).bounds
    assert (west, east) == pytest.approx((meant, meant + 0.01)) and south == -16.8


@pytest.mark.parametrize("aoi", [
    field(179.995), field(-180.005),
    {"type": "MultiPolygon", "coordinates": [field(179.99)["coordinates"],
                                             field(-180.0)["coordinates"]]}])
def test_an_area_across_the_180_degree_line_is_two_sites(aoi):
    with pytest.raises(ValueError, match="180° line"):
        geo.clean(aoi)


def test_metres_are_not_degrees():
    for west, south in ((890_555.0, 5_621_521.0), (500_000.0, 40.0), (12.0, 95.0)):
        with pytest.raises(ValueError, match="WGS 84"):
            geo.clean(field(west, south, wide=500))


def test_progress_is_reported_and_tolerates_no_job(tmp_path):
    con = db.connect(str(tmp_path / "t.db"))
    job_id = db.enqueue(con, "noop", {})
    job = con.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()
    db.progress(con, job, 3, 10, "Scoring")
    row = con.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()
    assert (row["progress_done"], row["progress_total"], row["progress_note"]) \
        == (3, 10, "Scoring")
    db.progress(con, job, 4)                     # total/note are kept when omitted
    row = con.execute("SELECT * FROM job WHERE id=?", (job_id,)).fetchone()
    assert (row["progress_done"], row["progress_total"]) == (4, 10)
    db.progress(con, None, 1, 2, "no job")       # must not raise


def test_the_corners_of_a_grid_go_round_it_from_the_north_west():
    from affine import Affine
    nw, ne, se, sw = geo.corners(Affine(10, 0, 600000, 0, -10, 8190000), (500, 400),
                                 "EPSG:32720")
    assert nw[0] < ne[0] and sw[0] < se[0] and nw[1] > sw[1] and ne[1] > se[1]
    assert ne[0] - nw[0] == pytest.approx(4000 / 111_320 / np.cos(np.radians(16.4)), rel=5e-3)
    assert nw[1] != ne[1], "a UTM rectangle is slightly turned on a map"
