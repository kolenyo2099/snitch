"""Setting up a site and changing its mind later, through the API."""
import json

import pytest

from conftest import AOI
from snitch import db, scheduler

V1 = "/api/v1"


def make(client, **kw):
    r = client.post(f"{V1}/projects", json={"name": "Site", "aoi_geojson": AOI,
                                            "recipe_id": "vegetation_loss_optical", **kw})
    assert r.status_code == 201, r.text
    return r.json()


def refused(client, **kw):
    r = client.post(f"{V1}/projects", json={"name": "Site", "aoi_geojson": AOI,
                                            "recipe_id": "vegetation_loss_optical", **kw})
    assert r.status_code == 400, r.text
    return r.json()["detail"]


def jobs(kind="poll"):
    con = db.connect()
    out = [(r["status"], json.loads(r["payload_json"]), r["available_at"]) for r in
           con.execute("SELECT * FROM job WHERE kind=? ORDER BY id", (kind,))]
    con.close()
    return out


# --- setting up ------------------------------------------------------------------

def test_a_new_site_can_start_watching_at_once(client, server):
    p = make(client, start=True)
    assert p["status"] == "active" and p["state"]["level"] == "learning"
    assert len(jobs()) == 1 and p["next_check_at"], "one check now, the others on schedule"
    assert p["work"]["kind"] == "poll"


@pytest.mark.parametrize("cron", ["every day", "61 3 * * *", "* * * * *", "0 0 30 2 *",
                                  "*/10 * * * *", ""])
def test_a_schedule_that_makes_no_sense_is_refused_before_it_is_stored(client, cron):
    p = make(client)
    r = client.patch(f"{V1}/projects/{p['uuid']}", json={"schedule_cron": cron})
    assert r.status_code == 400, cron
    assert client.get(f"{V1}/projects/{p['uuid']}").json()["schedule_cron"] == "23 3 * * *"
    if cron:
        refused(client, schedule_cron=cron)


def test_a_new_schedule_takes_effect_and_ends_the_complaint_about_the_old(client, server):
    p = make(client, start=True)
    con = db.connect()
    db.condition(con, "SCHEDULE_INVALID", "error", "unreadable", project_id=1)
    r = client.patch(f"{V1}/projects/{p['uuid']}", json={"schedule_cron": "0 6  * * 1"})
    assert r.json()["schedule_cron"] == "0 6 * * 1" and r.json()["problems"] == []
    assert r.json()["next_check_at"][11:16] == "06:00"
    con.close()


def test_nonsense_is_refused_in_words(client):
    assert "name" in refused(client, name="   ")
    assert "at least one" in refused(client, recipe_id=None)
    assert "unknown" in refused(client, recipe_id="nothing")
    assert "only points or lines" in refused(client, aoi_geojson={
        "type": "Point", "coordinates": [0, 0]})
    assert "larger than the site" in refused(client, params={"min_mapping_unit_m2": 1e8})
    assert "between" in refused(client, recipe_id="site_activity_radar", s1_relative_orbit=88,
                                params={"threshold": 3})
    assert "1 to 175" in refused(client, recipe_id="flood_radar", s1_relative_orbit=900)
    assert "no setting" in refused(client, methods=[
        {"recipe_id": "vegetation_loss_optical", "params": {"enl": 4}}])


def test_a_method_gets_its_own_settings_and_nobody_elses(client):
    both = ["vegetation_loss_optical", "water_extent_optical"]
    p = make(client, recipe_ids=both, params={"water_index": 0.1, "min_mapping_unit_m2": 3000})
    a, b = p["methodologies"]
    assert b["params"]["water_index"] == 0.1 and "water_index" not in a["params"]
    assert a["params"]["min_mapping_unit_m2"] == b["params"]["min_mapping_unit_m2"] == 3000
    assert "cannot share" in refused(client, recipe_ids=both, params={"threshold": 3})
    p = make(client, methods=[{"recipe_id": both[0], "params": {"threshold": 4}},
                              {"recipe_id": both[1], "params": {"threshold": 0.2}}])
    assert [m["params"]["threshold"] for m in p["methodologies"]] == [4, 0.2]


def test_a_file_from_a_gis_is_read_whole(client):
    """Feature collections, several shapes, heights: all of it is one site."""
    def field(x):
        return {"type": "Feature", "properties": {}, "geometry": {
            "type": "Polygon", "coordinates": [[[x, 0, 7], [x + 0.01, 0, 7],
                                                [x + 0.01, 0.01, 7], [x, 0.01, 7], [x, 0, 7]]]}}
    doc = {"type": "FeatureCollection", "features": [field(0), field(0.05)]}
    seen = client.post(f"{V1}/aoi/preview", json={"aoi_geojson": doc}).json()
    assert seen["aoi"]["type"] == "MultiPolygon" and not seen["too_large"]
    one = client.post(f"{V1}/aoi/preview", json={"aoi_geojson": field(0)}).json()
    assert seen["area_km2"] == pytest.approx(2 * one["area_km2"], rel=1e-3)
    assert "7" not in json.dumps(seen["aoi"]), "catalogues reject heights"
    assert make(client, aoi_geojson=doc)["area_km2"] == pytest.approx(seen["area_km2"])


def aoi_of(shape):
    from shapely.geometry import mapping
    return json.loads(json.dumps(mapping(shape)))


def test_a_site_whose_images_could_never_be_read_is_refused_at_once(client):
    """Images are read for the whole rectangle around an area. A pipeline of 200 km² was let in
    for its size, shown as watched, and then failed on every single image."""
    from shapely.geometry import LineString, MultiPolygon, box
    for shape in (LineString([(10, 45), (12, 46.3)]).buffer(0.005),
                  MultiPolygon([box(10, 45, 10.05, 45.05), box(11, 46, 11.05, 46.05)])):
        seen = client.post(f"{V1}/aoi/preview", json={"aoi_geojson": aoi_of(shape)}).json()
        assert seen["area_km2"] < 250 and seen["slow"]
        assert "whole rectangle" in seen["too_large"]
        assert refused(client, aoi_geojson=aoi_of(shape)) == seen["too_large"]


def test_a_large_area_says_how_much_memory_it_takes(client):
    from shapely.geometry import box
    seen = client.post(f"{V1}/aoi/preview", json={"aoi_geojson": aoi_of(
        box(10, 0, 10.285, 0.285))}).json()
    assert seen["area_km2"] == pytest.approx(1000, rel=0.02)
    assert seen["slow"] and not seen["too_large"] and seen["memory_gb"] == 5.0
    # With the two kilometres around it, a strip of 2 by 266 km is three times as much.
    strip = client.post(f"{V1}/aoi/preview", json={"aoi_geojson": aoi_of(
        box(10, 0, 10.018, 2.4))}).json()
    assert strip["area_km2"] == pytest.approx(530, rel=0.02)
    assert strip["memory_gb"] == pytest.approx(3.3 * 6 * 270 / 1000, abs=0.1)


@pytest.mark.parametrize("corner", [(0.02, 0.02), (0.05, 0.001)])
def test_the_limit_that_lets_a_site_in_is_the_one_its_images_are_read_under(
        client, monkeypatch, corner):
    from shapely.geometry import LineString
    from snitch import adapters, config, geo
    aoi = aoi_of(LineString([(7.0, 60.0), (7.0 + corner[0], 60.0 + corner[1])]).buffer(0.003))
    *_, height, width = adapters.frame(aoi)

    def limit(pixels):
        monkeypatch.setenv("SNITCH_ADAPTERS__MAX_PIXELS", str(pixels))
        config.config.cache_clear()
    limit(height * width)
    make(client, aoi_geojson=aoi)
    _, *read = adapters.analysis_grid(aoi, geo.utm_crs(aoi), 10.0, buffer_px=5)
    assert read == [height + 10, width + 10], "the strip a method needs around it is no reason"
    limit(height * width - 1)
    refused(client, aoi_geojson=aoi)
    with pytest.raises(ValueError, match="several sites"):
        adapters.analysis_grid(aoi, geo.utm_crs(aoi), 10.0)


def test_battle_damage_has_no_limit_of_its_own(client):
    """Earth Engine, which used to work it out, stopped at 400 km² and 100 km."""
    from shapely.geometry import box
    method = {"recipe_id": "battle_damage_radar", "params": {"war_start": "2022-02-24"}}
    for region in ((30, 50, 30.35, 50.25), (33, 50, 33.01, 51)):
        make(client, aoi_geojson=aoi_of(box(*region)), **method)


def test_the_supply_of_images_counts_looks_not_files(client, monkeypatch):
    """Two tiles of one overpass are one image, and an orbit that shows half the site is no
    recommendation, however often it comes by."""
    from snitch import adapters

    def scene(day, orbit=None, west=0.0, cloud=10):
        ring = [[west, -1], [1, -1], [1, 1], [west, 1], [west, -1]]
        return adapters.scene_ref({
            "id": f"{day}-{orbit}-{west}", "geometry": {"type": "Polygon",
                                                        "coordinates": [ring]},
            "properties": {"datetime": f"{day}T10:00:00Z", "eo:cloud_cover": cloud,
                           "sat:relative_orbit": orbit, "sat:orbit_state": "ascending"}}, "x")

    class Source:
        name = "earthsearch"

        def search(self, aoi, start, end, collection=None, max_cloud=100):
            if collection == "sentinel-1-rtc":
                return [scene(f"2025-05-{d:02d}", 15, west=0.01) for d in range(1, 9)] + \
                       [scene(f"2025-05-{d:02d}", 88, west=-1) for d in (10, 22)]
            return [scene("2025-05-01"), scene("2025-05-01", west=-1),
                    scene("2025-05-06", west=-1, cloud=95)]
    monkeypatch.setattr(adapters, "first_healthy", lambda *a, **k: Source())
    monkeypatch.setattr(adapters, "get_adapter", lambda name: Source())
    out = client.post(f"{V1}/aoi/supply", json={"aoi_geojson": AOI}).json()
    assert out["optical"] == {"source": "earthsearch", "images_per_year": 2,
                              "clear_per_year": 1}
    assert [(o["relative_orbit"], o["images_per_90_days"], o["covers"])
            for o in out["radar"]["orbits"]] == [(88, 2, 1.0), (15, 8, 0.5)]
    assert out["errors"] == {}

    monkeypatch.setattr(adapters, "get_adapter",
                        lambda name: (_ for _ in ()).throw(ConnectionError("no answer")))
    out = client.post(f"{V1}/aoi/supply", json={"aoi_geojson": AOI}).json()
    assert out["radar"] is None and "no answer" in out["errors"]["radar"]
    assert out["optical"]["images_per_year"] == 2, "one source failing is not both"


# --- checking now ------------------------------------------------------------------

def test_asking_twice_does_not_check_twice(client):
    p = make(client, start=True)
    url = f"{V1}/projects/{p['uuid']}"
    first = client.post(f"{url}/run-now").json()["job_id"]
    assert client.post(f"{url}/run-now").json()["job_id"] == first
    client.post(f"{url}/activate")
    assert len(jobs()) == 1


def test_a_check_that_waits_for_its_turn_is_brought_forward(client):
    p = make(client)
    con = db.connect()
    db.enqueue(con, "poll", {"project_id": 1, "scheduled": True}, 1,
               available_at="2999-01-01T00:00:00+00:00")
    con.close()
    client.post(f"{V1}/projects/{p['uuid']}/run-now")
    (_, _, due), = jobs()
    assert due <= db.now()


def test_a_check_that_is_running_may_be_past_what_is_asked_now(client):
    """It worked out which methods to go through when it began."""
    p = make(client, recipe_ids=["vegetation_loss_optical", "water_extent_optical"], start=True)
    con = db.connect()
    assert db.lease(con)["kind"] == "poll"
    off = p["methods"][1]
    assert patch(client, p, off, on=False).json()["state"] == "off"
    assert patch(client, p, off, on=True).json()["state"] != "off"
    waiting = [json.loads(r[0]) for r in con.execute(
        "SELECT payload_json FROM job WHERE status='queued' AND kind='poll'")]
    con.close()
    assert waiting == [{"project_id": 1, "methodology_id": off["id"]}]


def test_a_pause_takes_back_the_check_that_waits(client):
    """One that failed is made again every few hours. Not at a site nobody watches."""
    p = make(client, start=True)
    client.post(f"{V1}/projects/{p['uuid']}/pause")
    assert jobs() == []
    r = client.post(f"{V1}/projects/{p['uuid']}/run-now")
    assert r.status_code == 409 and "paused" in r.json()["detail"] and jobs() == []


def test_a_site_whose_schedule_cannot_be_read_says_so_once_it_is_started(client):
    """Written by an earlier version, or by hand."""
    p = make(client)
    con = db.connect()
    con.execute("UPDATE project SET schedule_cron='gibberish'")
    r = client.post(f"{V1}/projects/{p['uuid']}/activate")
    assert r.status_code == 200 and r.json()["next_check_at"] is None
    scheduler.queue_due(con)
    con.close()
    state = client.get(f"{V1}/projects/{p['uuid']}").json()["state"]
    assert state["level"] == "attention" and "cannot be read" in state["title"]
    r = client.patch(f"{V1}/projects/{p['uuid']}", json={"schedule_cron": "0 6 * * *"})
    assert r.json()["state"]["level"] != "attention" and r.json()["next_check_at"]


def test_a_deleted_site_leaves_no_work_behind(client):
    p = make(client, start=True)
    assert client.delete(f"{V1}/projects/{p['uuid']}").status_code == 204
    assert jobs() == []


# --- methods -------------------------------------------------------------------------

def patch(client, p, m, **body):
    return client.patch(f"{V1}/projects/{p['uuid']}/methodologies/{m['id']}", json=body)


def test_a_noisy_method_can_be_switched_off_without_losing_its_history(client, records):
    p = make(client, recipe_ids=["vegetation_loss_optical", "water_extent_optical"],
             start=True)
    a, b = p["methods"]
    records.con.execute(
        "INSERT INTO run(uuid,project_id,methodology_id,kind,detector_id,detector_version,"
        "params_json,started_at,status,compute_backend) VALUES"
        " ('r',1,?,'forward','d','1','{}','2025-01-01','ok','local')", (a["id"],))
    r = client.delete(f"{V1}/projects/{p['uuid']}/methodologies/{a['id']}")
    assert r.status_code == 409 and "Switch it off" in r.json()["detail"]
    assert patch(client, p, a, on=False).json()["state"] == "off"
    r = patch(client, p, b, on=False)
    assert r.status_code == 400 and "pause the site" in r.json()["detail"]
    assert patch(client, p, a, on=True).json()["state"] != "off"


def test_what_is_switched_off_is_not_polled(client, monkeypatch, records):
    from snitch import pipeline
    p = make(client, recipe_ids=["vegetation_loss_optical", "water_extent_optical"])
    a, b = p["methods"]
    patch(client, p, a, on=False)
    asked = []
    monkeypatch.setattr(pipeline, "_poll_one",
                        lambda con, job, pid, mid, patient: asked.append(mid) or 0)
    pipeline.poll(records.con, None, {"project_id": 1})
    pipeline.poll(records.con, None, {"project_id": 1, "methodology_id": a["id"]})
    assert asked == [b["id"]]


def test_a_new_threshold_counts_from_now_on_unless_the_past_is_scored_again(client):
    p = make(client)
    m, = p["methods"]
    r = patch(client, p, m, params={"threshold": 4}).json()
    assert r["threshold"] == 4 and r["job_id"] is None
    assert r["params"]["threshold_provenance"]["source"] == "manual"
    r = patch(client, p, m, params={"threshold": 3.0}).json()
    assert r["params"]["threshold_provenance"]["source"] == "default"
    first = patch(client, p, m, params={"threshold": 5}, rescore=True).json()
    again = patch(client, p, m, params={"min_mapping_unit_m2": 900}, rescore=True).json()
    assert first["job_id"] == again["job_id"], "one pass over the past does both"
    assert again["threshold"] == 5 and again["params"]["min_mapping_unit_m2"] == 900


def test_a_setting_that_shapes_what_is_learned_means_learning_again(client, records, shaping):
    p = make(client)
    m, = p["methods"]
    r = patch(client, p, m, params={"enl": 5}).json()
    assert r["job_id"] is None, "nothing was learned yet"
    records.con.execute("INSERT INTO artifact(id,sha256,path,media_type,bytes,created_at)"
                        " VALUES (1,'x','x','x',1,'x')")
    records.con.execute("UPDATE project_methodology SET baseline_artifact_id=1")
    r = patch(client, p, m, params={"enl": 6}).json()
    assert r["relearning"] and r["params"]["enl"] == 6, "saved is saved"
    (_, payload, _), = jobs("reanalyse")
    assert payload["relearn"] and "params" not in payload


def test_the_last_thing_saved_counts(client):
    """Somebody has the past scored again with 5, and changes their mind before the worker
    gets round to it. It used to put the 5 back."""
    p = make(client)
    m, = p["methods"]
    patch(client, p, m, params={"threshold": 5}, rescore=True)
    assert patch(client, p, m, params={"threshold": 2.5}).json()["threshold"] == 2.5
    (_, payload, _), = jobs("reanalyse")
    assert "params" not in payload, "the pass goes by what is saved when it begins"


def test_a_refused_setting_changes_nothing(client):
    p = make(client)
    m, = p["methods"]
    for params in ({"threshold": "high"}, {"threshold": 4, "nothing": 1},
                   {"consecutive_confirmations": 0}, {"min_mapping_unit_m2": 1e12}):
        assert patch(client, p, m, params=params).status_code == 400, params
    assert client.get(f"{V1}/projects/{p['uuid']}/methodologies").json()["items"] == [m]


def test_learning_again_is_asked_for_once(client):
    p = make(client, start=True)
    url = f"{V1}/projects/{p['uuid']}/methodologies/{p['methods'][0]['id']}/relearn"
    assert client.post(url).status_code == client.post(url).status_code == 202
    assert len(jobs("baseline")) == 1


def test_another_orbit_means_learning_again(client, records):
    p = make(client, methods=[{"recipe_id": "flood_radar"},
                              {"recipe_id": "vegetation_loss_optical"}],
             s1_relative_orbit=15, start=True)
    records.con.execute("INSERT INTO artifact(id,sha256,path,media_type,bytes,created_at)"
                        " VALUES (1,'x','x','x',1,'x')")
    records.con.execute("UPDATE project_methodology SET baseline_artifact_id=1")
    db.condition(records.con, "ORBIT_MISMATCH", "error", "gone", project_id=1, key="S1")
    r = client.patch(f"{V1}/projects/{p['uuid']}", json={"s1_relative_orbit": 88}).json()
    assert r["s1_relative_orbit"] == 88 and r["problems"] == []
    assert [m["state"] for m in r["methods"]] == ["learning", "watching"], \
        "optical images do not care about radar orbits"
    assert client.patch(f"{V1}/projects/{p['uuid']}", json={"s1_relative_orbit": None}
                        ).status_code == 400


# --- looking back ------------------------------------------------------------------------

def test_looking_back_does_not_stop_the_watch(client):
    p = make(client, start=True)
    url = f"{V1}/projects/{p['uuid']}"
    first = client.post(f"{url}/backtest").json()["job_id"]
    assert client.post(f"{url}/backtest").json()["job_id"] == first
    assert client.get(url).json()["status"] == "active"
    assert client.post(f"{url}/backtest?years=20").status_code == 400
    draft = make(client)
    client.post(f"{V1}/projects/{draft['uuid']}/backtest")
    assert client.get(f"{V1}/projects/{draft['uuid']}").json()["state"]["title"] \
        == "Looking back"


def test_a_look_back_that_waits_still_takes_another_number_of_years(client):
    """The second wish was dropped, and the page said "Started"."""
    url = f"/api/v1/projects/{make(client)['uuid']}/backtest"

    def asked():
        (_, wanted, _), = jobs("backtest")
        return wanted["years"]
    first = client.post(url, params={"years": 1}).json()
    assert client.post(url, params={"years": 5}).json()["job_id"] == first["job_id"]
    assert asked() == 5
    db.connect().execute("UPDATE job SET status='leased' WHERE kind='backtest'")
    assert client.post(url, params={"years": 5}).status_code == 202, "that is under way"
    r = client.post(url, params={"years": 2})
    assert r.status_code == 409 and "looking back already" in r.json()["detail"]
    assert asked() == 5


def test_the_look_back_of_one_method_is_not_the_other_ones(client):
    p = make(client, recipe_ids=["vegetation_loss_optical", "water_extent_optical"])
    a, b = p["methods"]
    url = f"{V1}/projects/{p['uuid']}/backtest"
    client.post(url, params={"methodology": a["id"]})
    assert client.get(url, params={"methodology": a["id"]}).json()["job"]["kind"] == "backtest"
    assert client.get(url, params={"methodology": b["id"]}).json()["job"] is None
    assert client.get(url, params={"methodology": 99}).status_code == 404
