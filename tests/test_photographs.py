"""Radar finds a change; somebody has to judge it. What they get to look at."""
import io
import json
import zipfile
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from PIL import Image

from snitch import adapters, artifacts, dating, db, geo, photographs, status, worker

NOW = datetime.now(timezone.utc)
#: The satellite comes by at ten in the morning. This was the last time.
LAST = NOW.replace(hour=10, minute=0, second=0, microsecond=0)
if LAST > NOW:
    LAST -= timedelta(days=1)


def ago(days: float) -> str:
    return str((LAST - timedelta(days=days)).date())


class Archive:
    """An archive of photographs: one every five days, of green ground that turns to bare
    soil on the day the change happens."""
    name = "archive"
    skipped = ()

    def __init__(self):
        self.cloudy = lambda day: False
        self.listed = lambda day: True
        self.bare_from = "9999"
        self.down = False
        self.asked, self.opened, self.visits = [], [], 0

    def search(self, aoi, start, end, collection=None, limit=500, max_cloud=90.0):
        self.asked.append((str(start.date()), str(end.date())))
        self.area = aoi
        days = [LAST - timedelta(days=5 * n) for n in range(150)]
        return [adapters.scene_ref(
            {"id": f"S2_{d.date()}", "collection": "sentinel-2-l2a",
             "geometry": {"type": "Polygon", "coordinates":
                          [[[-1, -1], [1, -1], [1, 1], [-1, 1], [-1, -1]]]},
             "properties": {"datetime": d.isoformat()}, "assets": {}}, self.name)
            for d in days if start.date() <= d.date() <= end.date() and self.listed(str(d.date()))]

    def load(self, scene, aoi, bands, resolution, target_crs, buffer_px):
        day = scene.datetime[:10]
        self.opened.append((day, tuple(bands)))
        transform, *grid = adapters.analysis_grid(aoi, target_crs, resolution, buffer_px)
        here = geo.rasterise(GROUND, target_crs, transform, tuple(grid))
        out = {"B02": np.full(grid, 0.03), "B03": np.full(grid, 0.08),
               "B04": np.full(grid, 0.03), "SCL": np.full(grid, 4.0),
               "B8A": np.full(grid, 0.30), "B12": np.full(grid, 0.06)}
        if day >= self.bare_from:
            out["B04"][here], out["B03"][here], out["B12"][here] = 0.25, 0.15, 0.30
        if self.cloudy(day):
            out["SCL"][:] = 9.0
        return {b: out[b].astype("float32") for b in bands} | {
            "_crs": target_crs, "_transform": transform}


GROUND = {"type": "MultiPolygon", "coordinates": [[[
    [0.008, 0.008], [0.011, 0.008], [0.011, 0.011], [0.008, 0.011], [0.008, 0.008]]]]}


@pytest.fixture
def archive(monkeypatch):
    here = Archive()

    def healthy(prefs, sensor=None):
        here.sources, here.visits = prefs, here.visits + 1
        if here.down:
            raise ConnectionError("no answer")
        return here
    monkeypatch.setattr(adapters, "first_healthy", healthy)
    return here


@pytest.fixture
def found(records):
    """A change that radar saw thirty days ago, at a site that is watched by radar only. It had
    come by twelve days earlier."""
    site = records.site(recipe="site_activity_radar")
    records.con.execute("UPDATE project SET adapter_preference='[\"planetary\"]'")
    records.run(site, ago(42))
    event = records.event(site, opened=f"{ago(30)}T17:00:00+00:00")
    alert = records.alert(site, ago(30), event=event)
    records.con.execute("UPDATE alert SET geometry_geojson=?", (json.dumps(GROUND),))
    return site, event, alert


def look(con, site):
    photographs.find(con, None, {"project_id": site["id"], "alert_id": None})


def ask(con, site):
    """As the button on the page does."""
    photographs.find(con, None, {"project_id": site["id"], "alert_id": con.execute(
        "SELECT id FROM alert").fetchone()["id"]})


def shown(con, event):
    return status.event(con, event)["photographs"]


def stretches(con) -> set:
    """The ranges of values the pictures were drawn with. More than one, and before and after
    cannot be compared."""
    return {json.dumps(json.loads(r["meta_json"])["stretch"]) for r in con.execute(
        "SELECT meta_json FROM artifact WHERE media_type='image/png'")}


def colours(con, picture) -> np.ndarray:
    """The picture itself, without the caption below it."""
    image = Image.open(io.BytesIO(artifacts.read(con, picture["id"])))
    w, h = picture["size"]
    return np.asarray(image.crop((0, 0, w, h)).convert("RGB")).astype(int)


# --- what is shown -----------------------------------------------------------

def test_a_change_found_by_radar_is_shown_on_photographs(records, archive, found):
    site, event, alert = found
    archive.bare_from = ago(33)
    archive.cloudy = lambda day: day in (ago(45), ago(30), ago(25))
    look(records.con, site)
    p = shown(records.con, event)
    assert (p["before"]["taken"], p["after"]["taken"]) == (ago(50), ago(20)), \
        "the last clear one from before the change, the first clear one after it"
    before, after, outlined = (colours(records.con, p[k])
                               for k in ("before", "after", "outlined"))
    middle = tuple(n // 2 for n in before.shape[:2])
    assert before[middle][1] > before[middle][0], "green"
    assert after[middle][0] > after[middle][1], "bare"
    red = (outlined == (255, 64, 64)).all(-1)
    assert red.any() and not red[middle], "drawn round the change, not over it"
    assert "true colour" in p["before"]["about"]
    assert len(stretches(records.con)) == 1
    assert "earthsearch" in archive.sources, "though the site names radar sources only"


def test_the_picture_shows_the_change_and_what_surrounds_it(records, archive, found):
    site, event, _ = found
    look(records.con, site)
    size = shown(records.con, event)["after"]["size"]
    assert size[0] == size[1] and geo.area_km2(archive.area) < 0.5 * site["aoi_area_km2"]
    lon, lat = geo.landmark(archive.area)
    assert abs(lon - 0.0095) < 1e-3 and abs(lat - 0.0095) < 1e-3


def test_before_means_before_the_last_radar_image_without_it(records, archive, found,
                                                             monkeypatch):
    """The change happened somewhere between that image and the first one with it. A
    photograph from in between may show either."""
    site, event, _ = found
    monkeypatch.setattr(dating, "dated", lambda *a: {
        "after": {"t": f"{ago(36)}T17:00:00Z"}, "by": {"t": f"{ago(30)}T17:00:00Z", "run": None},
        "likely": False, "trees": False})
    look(records.con, site)
    assert shown(records.con, event)["before"]["taken"] == ago(40)


@pytest.mark.parametrize("likely, before", [(False, 50), (True, 80)])
def test_silence_proves_nothing_where_single_images_hardly_show_the_change(
        records, archive, found, monkeypatch, likely, before):
    """Shelling is told weeks after it happened. The images before that raised no alert either."""
    site, event, _ = found
    records.run(site, ago(45))
    records.con.execute("UPDATE project_methodology SET baseline_end=?", (f"{ago(70)}T10:00:00Z",))
    archive.cloudy = lambda day: day not in (ago(80), ago(50), ago(20))
    monkeypatch.setattr(dating, "dated", lambda *a: {
        "after": None, "by": {"t": f"{ago(30)}T17:00:00Z", "run": None}, "likely": likely,
        "trees": False})
    look(records.con, site)
    assert shown(records.con, event)["before"]["taken"] == ago(before)


def test_an_image_that_was_compared_with_nothing_shows_no_ground_without_it(records, archive,
                                                                              found):
    """Two months of a war were stored that way. What is destroyed on the first image that was
    really judged may have been so for as long."""
    site, event, _ = found
    con = records.con
    con.execute("UPDATE project_methodology SET baseline_end=?", (f"{ago(70)}T10:00:00Z",))
    archive.cloudy = lambda day: day not in (ago(80), ago(50), ago(20))
    look(con, site)
    assert shown(con, event)["before"]["taken"] == ago(50)
    con.execute("UPDATE run SET summary_json='{\"valid_pixels\": 0}' WHERE sensed_at<?",
                (ago(35),))
    con.execute("UPDATE alert SET photographs_json=NULL")
    look(con, site)
    assert shown(con, event)["before"]["taken"] == ago(80)


def scored(records, site, day, changed: bool, seen=0.0, **kw) -> int:
    """An image that shows the whole site as changed, or none of it."""
    score = seen if changed else 9.0        # this method says how likely it is that nothing did
    transform, *grid = adapters.analysis_grid(json.loads(site["aoi_geojson"]),
                                              site["analysis_crs"], 10.0)
    raster = artifacts.put_cog(records.con, np.full(grid, score, "float32"),
                               site["analysis_crs"], transform, {"day": day, "score": score})
    run = records.run(site, day, **kw)
    records.con.execute("UPDATE run SET score_raster_id=?, finished_at=? WHERE id=?",
                        (raster, (NOW - timedelta(minutes=30)).isoformat(), run))
    return run


def test_photographs_go_by_what_a_look_back_finds(records, archive, found):
    """Of ground that had been ruins for three years, the photograph from before was one from
    last month."""
    site, event, _ = found
    con = records.con
    archive.bare_from = ago(130)
    look(con, site)
    first = shown(con, event)
    assert first["before"]["taken"] == ago(45) and photographs.wanted(con, site["id"]) == []
    con.execute("UPDATE alert SET photographs_json=json_set(photographs_json, '$.looked_at', ?,"
                " '$.looked_until', ?)", ((NOW - timedelta(hours=1)).isoformat(),
                                          f"{ago(2)}T12:00:00+00:00"))
    for day in range(54, 240, 12):
        scored(records, site, ago(day), day < 130, kind="backtest")
    assert photographs.wanted(con, site["id"]), "past images were scored since"
    look(con, site)
    p = shown(con, event)
    assert p["before"]["taken"] == ago(140), "the last radar image without it was from day 138"
    assert p["after"] == first["after"] and p["outlined"] == first["outlined"]
    assert len(stretches(con)) == 1, "or the two could not be compared"
    assert photographs.wanted(con, site["id"]) == []

    # Under cloud ever since the alert, the ruins are shown as they were shortly before it.
    con.execute("UPDATE alert SET photographs_json=NULL")
    archive.cloudy = lambda day: day > ago(31)
    look(con, site)
    p = shown(con, event)
    assert p["before"]["taken"] == ago(140)
    assert p["after"]["taken"] == p["outlined"]["taken"] == ago(35)
    archive.cloudy = lambda day: day > ago(131)
    con.execute("UPDATE alert SET photographs_json=NULL")
    look(con, site)
    assert (ago(125), ("SCL",)) in archive.opened and shown(con, event)["after"] is None
    archive.opened.clear()
    ask(con, site)
    assert not archive.opened, "nothing is looked through twice"
    archive.cloudy = lambda day: False
    con.execute("UPDATE alert SET photographs_json=NULL")
    look(con, site)
    first = shown(con, event)

    # Nor does one that shows the ruins stay, if there was no clear one before them.
    archive.cloudy = lambda day: day < ago(130)
    con.execute("UPDATE alert SET photographs_json=json_set(photographs_json,"
                " '$.normal_until', ?)", (f"{ago(42)}T10:00:00+00:00",))
    ask(con, site)
    p = shown(con, event)
    assert p["before"] is None and p["after"] == first["after"]


def test_ruins_that_two_versions_judged_are_dated_by_the_last(records, archive, found):
    """By the first version they were new, by the second they had long been there. One photograph
    was shown as the one from before, and as the one from after as well."""
    site, event, _ = found
    con = records.con
    con.execute("UPDATE run SET score_raster_id=(SELECT score_raster_id FROM run WHERE id=?)"
                " WHERE sensed_at<?", (scored(records, site, ago(43), False), ago(40)))
    archive.cloudy = lambda day: day not in (ago(120), ago(50))

    def told():
        happened = status.event(con, event)["happened"]
        return happened["after"]["t"][:10], happened["by"]["t"][:10]

    def pictures():
        con.execute("UPDATE alert SET photographs_json=NULL")
        look(con, site)
        p = shown(con, event)
        return [p[k] and p[k]["taken"] for k in ("before", "after")]

    def by_the_second(day, changed, kind="backtest"):
        run = scored(records, site, day, changed, 5.0, kind=kind)
        con.execute("UPDATE run SET detector_version='2',"
                    " summary_json='{\"threshold\": 6.0}' WHERE id=?", (run,))
        return run
    for day in range(54, 150, 12):
        by_the_second(ago(day), day < 100)
    grown = records.alert(site, ago(6), event=event, reason="grew",
                          run=by_the_second(ago(6), True, "forward"))
    con.execute("UPDATE alert SET threshold=6 WHERE uuid=?", (grown,))
    con.execute("UPDATE alert SET geometry_geojson=?", (json.dumps(GROUND),))
    assert told() == (ago(42), ago(30)), "the second has not judged that image"
    assert pictures() == [ago(50), None], "what is from before is not from after as well"
    unseen = by_the_second(ago(30), False)
    assert told() == (ago(42), ago(30)), "nor can it date what it does not see"
    con.execute("DELETE FROM run WHERE id=?", (unseen,))
    again = by_the_second(ago(30), True)
    assert told() == (ago(102), ago(90))
    assert pictures() == [ago(120), ago(50)]

    # Where the second has seen nothing but ruins, that the first was silent proves nothing.
    con.execute("UPDATE project_methodology SET baseline_end=?", (f"{ago(110)}T10:00:00Z",))
    con.execute("UPDATE run SET detector_version='1.5' WHERE detector_version='2' AND"
                " sensed_at<?", (ago(100),))
    archive.cloudy = lambda day: day not in (ago(120), ago(105), ago(50))
    happened = status.event(con, event)["happened"]
    assert (happened["after"], happened["by"]["t"][:10]) == (None, ago(90))
    assert pictures() == [ago(120), ago(50)]

    # What the second reports itself does not go by the first, which had judged that image too.
    con.execute("UPDATE run SET detector_version='2' WHERE detector_version='1.5'")
    con.execute("UPDATE run SET kind='reanalysis' WHERE id=?", (again,))
    con.execute("UPDATE run SET summary_json=its.summary_json, score_raster_id=its.score_raster_id"
                " FROM run its WHERE its.id=? AND run.id=(SELECT MIN(run_id) FROM alert)",
                (again,))
    con.execute("UPDATE alert SET run_id=?, threshold=6 WHERE sensed_at<?", (again, ago(20)))
    assert told() == (ago(102), ago(90))


@pytest.fixture
def felled(records):
    """Radar reported a clearing thirty days ago. On every image before that, twelve days apart,
    it had seen nothing."""
    site = records.site(recipe="forest_disturbance_radar")
    for day in range(42, 200, 12):
        scored(records, site, ago(day), True, 0.1)
    event = records.event(site, opened=f"{ago(30)}T10:00:00+00:00")
    records.alert(site, ago(30), event=event)
    records.con.execute("UPDATE alert SET threshold=0.75, geometry_geojson=?",
                        (json.dumps(GROUND),))
    return site, event


def test_photographs_say_until_when_the_trees_stood(records, archive, felled):
    """Felled trees that lie there return as much radar as standing ones. The page said that a
    clear image had not shown the clearing twelve days before, beside a photograph from that month
    on which the ground was bare: "before"."""
    site, event = felled
    con = records.con
    archive.bare_from = ago(100)
    archive.cloudy = lambda day: day == ago(105)
    look(con, site)
    p, happened = shown(con, event), status.event(con, event)["happened"]
    assert [p[k]["taken"] for k in ("before", "after")] == [ago(110), ago(25)]
    assert happened["trees"] and happened["after"] == {"t": f"{LAST - timedelta(days=110)}".replace(
        " ", "T"), "run": None} and happened["by"]["t"][:10] == ago(30)
    assert not any(ago(105) >= day for day, bands in archive.opened if "B12" in bands
                   and day != ago(110)), "nothing is read beyond the one that shows them"

    # Where all of them show bare ground, the oldest is likeliest to show anything else. But
    # nothing is said about when.
    con.execute("UPDATE alert SET photographs_json=NULL")
    archive.bare_from = ago(500)
    look(con, site)
    p, happened = shown(con, event), status.event(con, event)["happened"]
    assert [p[k]["taken"] for k in ("before", "after")] == [ago(390), ago(25)]
    assert happened["after"] is None and happened["by"]["t"][:10] == ago(30)
    assert photographs.wanted(con, site["id"]) == [], "no later image will help"


def test_a_photograph_from_after_radar_saw_it_dates_nothing(records, archive, felled):
    """Looking back, radar turns out to have seen the clearing before the photograph was taken."""
    site, event = felled
    con = records.con
    archive.bare_from = ago(40)
    look(con, site)

    def told():
        happened = status.event(con, event)["happened"]
        return happened["after"] and happened["after"]["t"][:10], happened["by"]["t"][:10]
    assert told() == (ago(45), ago(30))
    for day in (42, 54, 66):
        scored(records, site, ago(day), True, 0.9, kind="reanalysis")
    con.execute("DELETE FROM run WHERE kind='forward' AND sensed_at IN (SELECT sensed_at FROM run"
                " WHERE kind='reanalysis')")
    assert told() == (None, ago(66))
    ask(con, site)
    assert told() == (ago(70), ago(66)) and shown(con, event)["before"]["taken"] == ago(70)


@pytest.mark.parametrize("here, around, stand", [
    ([0.65], [0.65], True),
    ([0.62, 0.3, 0.62], [0.65], True),          # a road through it
    ([0.62, 0.1], [0.65], False),               # half of it is gone
    ([0.55], [0.65], False),                    # thinned out
    ([0.65], [0.1, 0.65, 0.1], True),           # the rest of the wood went long ago
    ([0.15], [0.15], False),                    # winter: a wood is as grey as a field
    ([np.nan], [0.65], False),
])
def test_standing_trees_are_as_green_as_the_greenest_around(here, around, stand):
    burn, mask = np.empty((60, 60)), np.zeros((60, 60), bool)
    mask[20:40, 20:40] = True
    burn[~mask], burn[mask] = np.resize(around, 3200), np.resize(here, 400)
    assert photographs._standing(burn, mask, np.ones((60, 60), bool)) is stand
    assert photographs._standing(burn, mask, ~mask) is False, "a cloud over the change"
    assert photographs._standing(burn, np.ones((60, 60), bool), np.ones((60, 60), bool)) is False


def test_a_photograph_taken_hours_before_radar_saw_it_is_not_one_from_after(records, archive,
                                                                            found):
    site, event, _ = found
    look(records.con, site)
    assert shown(records.con, event)["after"]["taken"] == ago(25), "not that same morning"


def test_ground_that_changed_later_is_shown_after_it_changed(records, archive, found):
    site, event, _ = found
    records.alert(site, ago(12), event=event, reason="confirmed,grew")
    look(records.con, site)
    p = shown(records.con, event)
    assert p["after"]["taken"] == ago(10)
    assert p["before"]["taken"] == ago(45), "still the ground before any of it began"


def test_an_event_that_grew_before_it_was_confirmed_is_shown_after_it_grew(records, archive,
                                                                           found):
    site, event, _ = found
    records.alert(site, ago(18), event=event, reason="grew")
    records.alert(site, ago(6), event=event, reason="confirmed")
    look(records.con, site)
    assert shown(records.con, event)["after"]["taken"] == ago(15)


def test_the_photograph_from_after_follows_when_the_sky_clears(records, archive, found):
    site, event, alert = found
    con = records.con
    archive.cloudy = lambda day: day > ago(31)
    archive.listed = lambda day: day < ago(0)
    look(con, site)
    p = shown(con, event)
    assert p["before"]["taken"] == p["outlined"]["taken"] == ago(45) and p["after"] is None
    assert p["looked_at"] and not p["error"]
    first = p["before"]["id"]

    # Then there is a clear one.
    archive.listed = lambda day: True
    archive.cloudy, archive.bare_from = lambda day: False, ago(1)
    archive.opened.clear()
    assert photographs.wanted(con, site["id"])
    look(con, site)
    p = shown(con, event)
    assert p["before"]["id"] == first and p["after"]["taken"] == p["outlined"]["taken"] == ago(0)
    assert {day for day, _ in archive.opened} == {ago(0)}, "nothing is looked through twice"
    assert len(stretches(con)) == 1
    assert photographs.wanted(con, site["id"]) == []


@pytest.mark.parametrize("gone", [False, True])
@pytest.mark.parametrize("late", [1, 2, 9])
def test_a_photograph_that_is_listed_late_is_found(records, archive, found, monkeypatch, late,
                                                   gone):
    """Whatever had been taken before the last look was never asked for again. By the night after
    it was taken, one in twenty is not listed yet, and at the stand-in archive none."""
    site, event, _ = found
    con = records.con
    archive.cloudy = lambda day: day not in (ago(15), ago(45))
    if gone:
        records.sighting(event, records.run(site, ago(14)), state="gone")

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return LAST - timedelta(days=15) + timedelta(days=night, hours=17)
    monkeypatch.setattr(photographs, "datetime", Clock)
    archive.listed = lambda day: day <= str(Clock.now().date()) and (
        day != ago(15) or night >= late)
    nights = []
    for night in range(12):
        if photographs.wanted(con, site["id"]):
            nights.append(night)
            look(con, site)
    p = shown(con, event)
    assert p["after"] and p["after"]["taken"] == ago(15) and nights == list(range(late + 1))
    assert len(archive.opened) == len(set(archive.opened)), "nothing is looked at twice"


def test_another_tile_of_the_same_pass_is_looked_at_as_well():
    one = adapters.scene_ref({"id": "A", "collection": "sentinel-2-l2a", "assets": {},
                              "properties": {"datetime": f"{ago(1)}T10:00:00Z"}}, "archive")
    both = replace(one, item={**one.item, adapters.MOSAIC: [{"id": "B"}]})
    assert photographs._files(one) == "A" and photographs._files(both) == "A+B"


def test_a_photograph_from_after_it_was_gone_is_no_photograph_of_it(records, archive, found):
    """Water comes and goes. Shown a dry field, everybody would call it a false alarm."""
    site, event, _ = found
    records.sighting(event, records.run(site, ago(18)), state="gone")
    archive.cloudy = lambda day: ago(31) < day < ago(18)
    look(records.con, site)
    p = shown(records.con, event)
    assert p["before"] and p["after"] is None
    assert photographs.wanted(records.con, site["id"]) == [], "no later image will help"

    # Asked again all the same, there is nothing to search. That is not an error.
    archive.asked.clear()
    records.con.execute("UPDATE alert SET photographs_json=json_set(photographs_json,"
                        " '$.looked_until', ?)", (f"{ago(1)}T00:00:00+00:00",))
    ask(records.con, site)
    assert not archive.asked and not shown(records.con, event)["error"]


def test_months_of_cloud_do_not_end_the_search(records, archive, found, monkeypatch):
    """The first job looks at some of the images only. Later it said that there had been no
    clear one since, without ever having looked at the others."""
    site, event, _ = found
    monkeypatch.setattr(photographs, "TRIES", 3)
    archive.cloudy = lambda day: ago(28) < day < ago(4)
    look(records.con, site)
    assert not shown(records.con, event)["after"]
    assert photographs.wanted(records.con, site["id"]), "there is more to look at"
    look(records.con, site)
    assert shown(records.con, event)["after"]["taken"] == ago(0)
    assert len(archive.opened) == len(set(archive.opened)), "nothing is looked at twice"


def test_a_place_that_is_never_clear_is_given_up_on(records, archive, found):
    site, event, _ = found
    archive.cloudy = lambda day: True
    look(records.con, site)
    p = shown(records.con, event)
    assert not p["before"] and not p["after"] and not p["outlined"] and p["looked_at"]
    assert all(bands == ("SCL",) for _, bands in archive.opened), "one small file each"
    assert len(archive.opened) <= 2 * photographs.TRIES


@pytest.mark.parametrize("hide, seen", [
    (lambda c, m: c.__setitem__(m, 9), True),               # taken for cloud: a new roof
    (lambda c, m: c.__setitem__(np.s_[:22, :], 9), True),   # cloud in a corner of the picture
    (lambda c, m: c.__setitem__(np.s_[40:, :], 9), False),  # cloud over the change
    (lambda c, m: c.__setitem__(np.s_[:36, :], 3), False),  # shadow over half the picture
    (lambda c, m: c.__setitem__(np.s_[:], 11), False),      # snow
    (lambda c, m: c.__setitem__(np.s_[:], np.nan), False),  # the edge of the image
])
def test_the_ground_around_the_change_decides_whether_it_can_be_seen(hide, seen):
    classes, mask = np.full((100, 100), 4.0), np.zeros((100, 100), bool)
    mask[46:54, 46:54] = True
    hide(classes, mask)
    assert photographs._in_view(classes, mask) is seen


# --- when --------------------------------------------------------------------

def test_an_archive_that_does_not_answer_alarms_nobody_and_is_asked_again(records, archive,
                                                                          found):
    site, event, _ = found
    con = records.con
    records.alert(site, ago(8))
    archive.down = True
    photographs.queue(con, site["id"])
    worker._load_handlers()
    assert worker.run_one(con) and not worker.run_one(con)
    assert con.execute("SELECT status FROM job").fetchone()["status"] == "done"
    assert not con.execute("SELECT 1 FROM diagnostic").fetchone()
    assert archive.visits == 1, "it will not answer for the next event either"
    con.execute("UPDATE incident SET user_status='false' WHERE id!=?", (event,))
    look(con, site)
    assert shown(con, event)["error"] == "no answer" and not shown(con, event)["before"]
    archive.down = False
    assert photographs.wanted(con, site["id"])
    look(con, site)
    assert shown(con, event)["after"] and not shown(con, event)["error"]


def test_nobody_looks_for_what_nobody_has_to_judge(records, archive, found):
    site, event, alert = found
    con = records.con
    for change in ("UPDATE incident SET user_status='true'",
                   "UPDATE incident SET state='superseded'",
                   f"UPDATE alert SET sensed_at='{ago(200)}'"):
        assert len(photographs.wanted(con, site["id"])) == 1
        con.execute("SAVEPOINT s")
        con.execute(change)
        assert photographs.wanted(con, site["id"]) == [], change
        con.execute("ROLLBACK TO s")
        con.execute("RELEASE s")
    optical = records.site(name="Optical")
    records.alert(optical, ago(3))
    assert photographs.wanted(con, optical["id"]) == []


def test_an_event_nobody_looked_up_yet_goes_first(records, archive, found):
    site, event, _ = found
    con = records.con
    archive.cloudy = lambda day: day > ago(31)
    for d in (20, 10):
        records.alert(site, ago(d))
    newest_first = [r["id"] for r in con.execute(
        "SELECT id FROM alert ORDER BY sensed_at DESC")]
    assert photographs.wanted(con, site["id"]) == newest_first
    photographs.find(con, None, {"project_id": site["id"], "alert_id": newest_first[0]})
    con.execute("UPDATE alert SET photographs_json=json_set(photographs_json,"
                " '$.looked_until', ?) WHERE id=?", (f"{ago(1)}T00:00:00+00:00",
                                                     newest_first[0]))
    assert photographs.wanted(con, site["id"]) == [*newest_first[1:], newest_first[0]], \
        "or places that never clear up would keep all others waiting"


def test_news_of_the_same_site_does_not_wait_for_all_of_them(records, archive, found):
    site, event, _ = found
    con = records.con
    records.alert(site, ago(10))
    photographs.queue(con, site["id"])
    job = db.lease(con)
    db.enqueue(con, "notify", {}, site["id"])           # comes in meanwhile
    photographs.find(con, job, json.loads(job["payload_json"]))
    db.finish(con, job["id"])
    done = "SELECT COUNT(*) FROM alert WHERE photographs_json NOT NULL"
    assert con.execute(done).fetchone()[0] == 1
    news = db.lease(con)
    assert news["kind"] == "notify"
    db.finish(con, news["id"])
    job = db.lease(con)
    assert job["kind"] == "photographs"
    photographs.find(con, job, json.loads(job["payload_json"]))
    assert con.execute(done).fetchone()[0] == 2
    assert con.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 3


def test_only_the_newest_news_of_an_event_needs_them(records, archive, found):
    site, event, _ = found
    records.alert(site, ago(12), event=event, reason="confirmed")
    ids = photographs.wanted(records.con, site["id"])
    assert len(ids) == 1
    assert records.con.execute("SELECT sensed_at FROM alert WHERE id=?",
                               ids).fetchone()[0].startswith(ago(12))


# --- asking for them, keeping them, passing them on ----------------------------

def test_an_older_event_gets_them_when_somebody_asks(records, archive, found, client):
    site, event, alert = found
    con = records.con
    records.run(site, ago(212))
    con.execute("UPDATE alert SET sensed_at=?", (f"{ago(200)}T17:00:00+00:00",))
    assert client.get(f"/api/v1/alerts/{alert}").json()["event"]["photographs"] == {
        "before": None, "after": None, "outlined": None, "looked_at": None, "error": None,
        "looking": False}
    for _ in range(2):
        r = client.post(f"/api/v1/alerts/{alert}/photographs")
        assert r.status_code == 202 and r.json()["event"]["photographs"]["looking"]
    assert con.execute("SELECT COUNT(*) FROM job").fetchone()[0] == 1
    worker._load_handlers()
    assert worker.run_one(con)
    p = client.get(f"/api/v1/alerts/{alert}").json()["event"]["photographs"]
    assert p["before"] and p["after"] and not p["looking"]


def test_an_event_found_on_photographs_needs_no_others(records, client):
    site = records.site()
    alert = records.alert(site, ago(3))
    assert client.get(f"/api/v1/alerts/{alert}").json()["event"]["photographs"] is None
    assert client.post(f"/api/v1/alerts/{alert}/photographs").status_code == 409


def test_photographs_are_kept_and_exported(records, archive, found, client):
    site, event, alert = found
    con = records.con
    look(con, site)
    con.execute("UPDATE artifact SET created_at='2020-01-01T00:00:00+00:00'")
    artifacts.gc(con, dry_run=False)
    p = shown(con, event)
    assert all(artifacts.read(con, p[k]["id"]) for k in ("before", "after", "outlined"))
    r = client.get(f"/api/v1/projects/{site['uuid']}/export")
    assert r.status_code == 200, r.text[:300]
    names = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert {f"photographs/{alert}_{k}.png" for k in ("before", "after", "overlay")} <= \
        {n[n.index("photographs/"):] for n in names if "photographs/" in n}


def test_they_wait_for_news_but_not_for_studies_of_the_past(records):
    con, a, b = records.con, records.site(), records.site(name="Other")
    for kind, site in (("backtest", a), ("photographs", b), ("run", a), ("notify", b)):
        db.enqueue(con, kind, {}, site["id"])
    order = []
    while job := db.lease(con):
        order.append(job["kind"])
        db.finish(con, job["id"])
    assert order == ["run", "notify", "photographs", "backtest"]
