"""A project may watch one AOI with several methodologies at once."""
import json

import pytest

from snitch import db


@pytest.fixture
def con(tmp_path, monkeypatch):
    monkeypatch.setenv("SNITCH_DATA_DIR", str(tmp_path))
    from snitch import config, db as _db
    config.config.cache_clear()
    monkeypatch.setattr(_db, "DB_PATH", str(tmp_path / "t.db"))
    c = _db.connect(str(tmp_path / "t.db"))
    yield c
    c.close()

AOI = {"type": "Polygon", "coordinates": [[
    [5.60, 52.46], [5.82, 52.46], [5.82, 52.56], [5.60, 52.56], [5.60, 52.46]]]}


def _create(client, **kw):
    body = {"name": "multi", "aoi_geojson": AOI, **kw}
    r = client.post("/api/v1/projects", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def test_project_can_be_created_with_several_recipes(client):
    p = _create(client, recipe_ids=["vegetation_loss_optical", "water_extent_optical"])
    ids = [m["recipe_id"] for m in p["methodologies"]]
    assert ids == ["vegetation_loss_optical", "water_extent_optical"]
    # the primary is mirrored onto the project row for single-methodology clients
    assert p["recipe_id"] == "vegetation_loss_optical"


def test_each_methodology_keeps_its_own_parameters(client):
    p = _create(client, recipe_ids=["vegetation_loss_optical", "water_extent_optical"])
    a, b = p["methodologies"]
    client.post(f"/api/v1/projects/{p['uuid']}/threshold?methodology={b['id']}",
                json={"threshold": 9.5, "source": "calibrated"})
    ms = client.get(f"/api/v1/projects/{p['uuid']}/methodologies").json()["items"]
    by_id = {m["id"]: m for m in ms}
    assert by_id[b["id"]]["params"]["threshold"] == 9.5
    assert by_id[a["id"]]["params"].get("threshold") != 9.5


def test_a_second_methodology_can_be_added_and_removed(client):
    p = _create(client, recipe_id="vegetation_loss_optical")
    added = client.post(f"/api/v1/projects/{p['uuid']}/methodologies",
                        json={"recipe_id": "water_extent_optical"})
    assert added.status_code == 201, added.text
    assert len(client.get(f"/api/v1/projects/{p['uuid']}").json()["methodologies"]) == 2
    dup = client.post(f"/api/v1/projects/{p['uuid']}/methodologies",
                      json={"recipe_id": "water_extent_optical"})
    assert dup.status_code == 409
    gone = client.delete(
        f"/api/v1/projects/{p['uuid']}/methodologies/{added.json()['id']}")
    assert gone.status_code == 204
    assert len(client.get(f"/api/v1/projects/{p['uuid']}").json()["methodologies"]) == 1


def test_the_last_methodology_cannot_be_removed(client):
    p = _create(client, recipe_id="vegetation_loss_optical")
    only = p["methodologies"][0]["id"]
    r = client.delete(f"/api/v1/projects/{p['uuid']}/methodologies/{only}")
    assert r.status_code == 400
    assert "only method that is on" in r.json()["detail"]


def test_radar_can_be_added_to_a_site_that_so_far_had_only_optical_images(client):
    """It is what Snitch recommends for a cloudy site, so it has to work."""
    p = _create(client, recipe_id="vegetation_loss_optical")
    url = f"/api/v1/projects/{p['uuid']}/methodologies"
    r = client.post(url, json={"recipe_id": "flood_radar"})
    assert r.status_code == 400 and "relative orbit" in r.json()["detail"]

    r = client.post(url, json={"recipe_id": "flood_radar", "s1_relative_orbit": 88,
                               "s1_pass_direction": "ascending"})
    assert r.status_code == 201, r.text
    p = client.get(f"/api/v1/projects/{p['uuid']}").json()
    assert p["s1_relative_orbit"] == 88 and p["s1_pass_direction"] == "ASCENDING"
    assert p["adapter_preference"] == ["earthsearch", "planetary"]


def test_what_was_wrong_with_a_method_ends_when_it_is_switched_off(client, records):
    """Advised to add a radar method because of the clouds, and to do without the other, one
    had a site that said for ever that it could not see."""
    con = records.con
    s = records.site(recipe="vegetation_loss_optical", learned=False)
    con.execute("UPDATE project SET adapter_preference='[\"earthsearch\",\"planetary\"]'")
    url = f"/api/v1/projects/{s['uuid']}/methodologies"
    radar = client.post(url, json={"recipe_id": "site_activity_radar",
                                   "s1_relative_orbit": 110}).json()["id"]
    for code, key in (("BASELINE_TOO_SHORT", "vegetation_loss_optical"),
                      ("PERSISTENT_OCCLUSION", "S2"), ("ORBIT_MISMATCH", "S1"),
                      ("MASK_UNAVAILABLE", "scl_shadow"),
                      ("RUN_FAILED", f"baseline:{s['mid']}"), ("RUN_FAILED", f"run:{radar}")):
        db.condition(con, code, "error", "...", project_id=s["id"], key=key)
    assert client.patch(f"{url}/{s['mid']}", json={"on": False}).json()["state"] == "off"

    now = client.get("/api/v1/overview").json()["sites"][0]
    assert {g["code"] for g in now["problems"]} == {"ORBIT_MISMATCH", "RUN_FAILED"}, \
        "those of the method that goes on are still there"
    assert con.execute("SELECT json_extract(detail_json,'$.key') FROM diagnostic WHERE"
                       " code='RUN_FAILED' AND resolved_at IS NULL").fetchone()[0] == \
        f"run:{radar}"


def test_a_source_list_somebody_chose_is_not_changed_behind_their_back(client):
    p = _create(client, recipe_id="vegetation_loss_optical", s1_relative_orbit=88,
                adapter_preference=["earthsearch"])
    r = client.post(f"/api/v1/projects/{p['uuid']}/methodologies",
                    json={"recipe_id": "flood_radar"})
    assert r.status_code == 400 and "S1" in r.json()["detail"]


def test_mixing_sensors_requires_a_preference_that_serves_both(client):
    r = client.post("/api/v1/projects", json={
        "name": "mixed", "aoi_geojson": AOI, "s1_relative_orbit": 88,
        "recipe_ids": ["vegetation_loss_optical", "flood_radar"],
        "adapter_preference": ["earthsearch"]})
    assert r.status_code == 400
    assert "S1" in r.json()["detail"]

    ok = client.post("/api/v1/projects", json={
        "name": "mixed", "aoi_geojson": AOI, "s1_relative_orbit": 88,
        "recipe_ids": ["vegetation_loss_optical", "flood_radar"],
        "adapter_preference": ["earthsearch", "planetary"]})
    assert ok.status_code == 201, ok.text
    assert len(ok.json()["methodologies"]) == 2


def test_existing_single_recipe_projects_adopt_a_methodology(con):
    """A row written before the table existed must keep working without a migration
    step, because the baseline and threshold live on the methodology now."""
    t = db.now()
    pid = con.execute(
        "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,"
        "recipe_id,recipe_version,params_json,adapter_preference,schedule_cron,"
        "status,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,'draft',?,?)",
        (db.new_uuid(), "legacy", json.dumps(AOI), 1.0, "EPSG:32631",
         "vegetation_loss_optical", "1.0", json.dumps({"threshold": 3.3}),
         json.dumps(["earthsearch"]), "0 3 * * *", t, t)).lastrowid
    rows = db.ensure_methodologies(con, pid)
    assert len(rows) == 1
    assert rows[0]["recipe_id"] == "vegetation_loss_optical"
    assert json.loads(rows[0]["params_json"])["threshold"] == 3.3
    # idempotent: reading again must not create a second one
    assert len(db.ensure_methodologies(con, pid)) == 1


# --- the check of the references that runs on GitHub ----------------------------------------

def test_only_a_reference_that_leads_nowhere_fails_the_check(monkeypatch):
    """The server of the Forest Service sent a program away one afternoon, and everything
    turned red over a paper that had been there an hour earlier."""
    import httpx
    from snitch import recipes
    where = {"found": ("https://doi.org/10.1/found", 200), "gone": ("https://a.gov/gone", 404),
             "refused": ("https://a.gov/refused", 403), "broken": ("https://a.gov/broken", 503),
             "journal": ("https://doi.org/10.1/journal", 403),
             "no doi": ("https://doi.org/10.1/typo", 404), "slow": ("https://a.gov/slow", None)}

    def answer(request):
        url = str(request.url)
        code = next((c for u, c in where.values() if u.rsplit("/", 1)[1] in url), 404)
        if code is None:
            raise httpx.ReadTimeout("no answer", request=request)
        if request.url.host == "doi.org" and code != 404:
            return httpx.Response(302, headers={"location": "https://journal.org" + request.url.path})
        return httpx.Response(code)
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(answer), **kw))
    monkeypatch.setattr(recipes, "REGISTRY", {k: {"reference": {"url": u}} for k, (u, _) in where.items()})

    checked = recipes.verify_references()
    assert {k: v["ok"] for k, v in checked.items()} == {
        "found": True, "journal": True, "gone": False, "no doi": False,
        "refused": None, "broken": None, "slow": None}
    assert all(checked[k]["note"].startswith("could not be checked") for k in ("refused", "broken", "slow"))
    assert not recipes.references_hold(checked)

    def hold(*keys):
        return recipes.references_hold({k: checked[k] for k in keys})
    assert hold("found", "refused", "broken", "slow", "journal")
    assert not hold("found", "gone") and not hold("refused", "slow")     # nothing was checked at all
