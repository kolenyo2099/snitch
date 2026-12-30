"""What the screens are told. Did anything change, and would I know if it had?"""
import json
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from snitch import alerting, dating, db, status, worker

V1 = "/api/v1"


def look(client):
    return client.get(f"{V1}/overview").json()


def state(client, name="Site"):
    s = next(s for s in look(client)["sites"] if s["name"] == name)["state"]
    return s["level"], s["title"]


# --- would I know? -------------------------------------------------------------

def test_an_empty_installation_has_nothing_to_say(client):
    o = look(client)
    assert (o["sites"], o["review"], o["problems"], o["to_review"]) == ([], [], [], 0)
    assert o["channels"] == []


def test_a_site_says_when_it_was_last_seen_and_when_it_is_checked_next(client, records):
    site = records.site()
    records.run(site, "2025-05-01")
    records.run(site, "2025-05-11", status="skipped")
    records.run(site, "2025-05-21", status="failed")
    client.post(f"{V1}/projects/{site['uuid']}/activate")
    s = look(client)["sites"][0]
    assert s["state"]["level"] == "watching"
    assert s["last_seen_at"][:10] == "2025-05-01", "a clouded image showed nothing"
    assert s["next_check_at"] > db.now()


def test_a_site_whose_worker_died_is_not_being_watched(client, records):
    records.site()
    db.condition(records.con, "WORKER_DOWN", "error", "The background worker is gone.")
    assert state(client) == ("attention", "Not being watched")
    assert [g["code"] for g in look(client)["problems"]] == ["WORKER_DOWN"]
    db.resolve(records.con, None, "WORKER_DOWN")
    assert state(client) == ("watching", "Being watched")


def test_each_way_of_not_watching_is_called_by_its_name(client, records):
    records.site("draft", status="draft")
    records.site("paused", status="paused")
    records.site("learning", learned=False)
    failed = records.site("failed", learned=False)
    records.con.execute("UPDATE project_methodology SET baseline_error='Too few images.'"
                        " WHERE id=?", (failed["mid"],))
    blind = records.site("blind")
    db.condition(records.con, "ACQUISITION_OVERDUE", "error", "Not seen since May.",
                 project_id=blind["id"], key="S2")
    trying = records.site("trying", status="calibrating")
    db.enqueue(records.con, "backtest", {}, trying["id"])
    assert {n: state(client, n)[0] for n in
            ("draft", "paused", "learning", "failed", "blind", "trying")} == {
        "draft": "setup", "paused": "paused", "learning": "learning",
        "failed": "attention", "blind": "blind", "trying": "learning"}


def test_a_method_nobody_knows_any_more_is_not_watching(client, records):
    """Somebody tidied up the folder of recipes. The site went on "being watched"."""
    site, con = records.site(), records.con
    con.execute("UPDATE project_methodology SET recipe_id='our_own'")
    assert state(client) == ("attention", "Not being watched")
    m, = look(client)["sites"][0]["methods"]
    assert m["state"] == "failed" and "our_own" in m["error"] and "Put its file back" in m["error"]
    # Everything else about the site goes on working, and so does the way out.
    url = f"{V1}/projects/{site['uuid']}"
    assert client.patch(url, json={"name": "Forest"}).json()["name"] == "Forest"
    assert client.get(f"{url}/export").status_code == 200
    r = client.patch(f"{url}/methodologies/{m['id']}", json={"params": {"threshold": 4}})
    assert r.status_code == 409 and "our_own" in r.json()["detail"]
    added = client.post(f"{url}/methodologies", json={"recipe_id": "vegetation_loss_optical"})
    assert added.status_code == 201
    assert client.patch(f"{url}/methodologies/{m['id']}", json={"on": False}).json()[
        "state"] == "off"
    assert state(client, "Forest")[0] == "learning"


def test_nobody_can_dismiss_that_a_site_is_not_being_watched(client, records):
    """It once made a site that nobody had seen for months one that is "being watched", on
    the first screen and in the weekly message."""
    from snitch import notify
    site, con = records.site(), records.con
    says = lambda: (state(client)[0], notify._still_watching(con, 7).title)  # noqa: E731
    db.condition(con, "ACQUISITION_OVERDUE", "warning", "Not seen lately.", site["id"])
    seen, = look(client)["sites"][0]["problems"]
    dismiss = lambda: client.post(  # noqa: E731
        f"{V1}/diagnostics/acknowledge", json={"ids": seen["ids"]}).json()["acknowledged"]
    assert dismiss() == 1 and says() == ("watching", "Your site is being watched")

    db.condition(con, "ACQUISITION_OVERDUE", "error", "Not seen since May.", site["id"])
    assert says() == ("blind", "Your site is not being watched"), "it has become worse"
    assert dismiss() == 0 and says()[0] == "blind"
    r = client.post(f"{V1}/diagnostics/{seen['ids'][0]}/acknowledge")
    assert r.status_code == 409 and "by itself" in r.json()["detail"]
    db.resolve(con, site["id"], "ACQUISITION_OVERDUE")
    assert says()[0] == "watching"


def test_a_site_whose_last_method_goes_does_not_pass_for_a_watched_one(client, records):
    """Removing the only method that was on left nothing to look with, and nothing said so."""
    site = records.site()
    url = f"{V1}/projects/{site['uuid']}/methodologies"
    other = client.post(url, json={"recipe_id": "water_extent_optical"}).json()["id"]
    assert client.patch(f"{url}/{site['mid']}", json={"on": False}).status_code == 200
    for refused in (client.patch(f"{url}/{other}", json={"on": False}),
                    client.delete(f"{url}/{other}")):
        assert refused.status_code == 400 and "only method that is on" in \
            refused.json()["detail"]
    records.con.execute("UPDATE project_methodology SET status='off'")   # an earlier version
    assert state(client) == ("attention", "Not being watched")


def test_a_warning_that_blinds_nobody_does_not_raise_the_alarm(client, records):
    site = records.site()
    db.condition(records.con, "ADAPTER_FALLBACK", "warning", "Second source in use.",
                 project_id=site["id"])
    assert state(client)[0] == "watching"
    assert [g["code"] for g in look(client)["sites"][0]["problems"]] == ["ADAPTER_FALLBACK"]


def test_one_method_that_fails_does_not_hide_behind_one_that_works(client, records):
    site = records.site()
    t = db.now()
    records.con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,baseline_error,created_at,updated_at) VALUES (?,'water_extent_optical','2.0',"
        "'{}','on','Too few images.',?,?)", (site["id"], t, t))
    level, title = state(client)
    assert (level, title) == ("attention", "Water extent is not working")


def test_the_same_fault_every_night_is_one_problem_with_a_beginning(client, records):
    site = records.site()
    for day in ("2025-05-01", "2025-05-02", "2025-05-03"):
        db.diagnostic(records.con, "MISREGISTRATION", "warning", f"Shifted on {day}.",
                      project_id=site["id"], detail={"scene": day})
        records.con.execute("UPDATE diagnostic SET occurred_at=?, last_seen_at=? WHERE"
                            " message LIKE ?", (day, day, f"%{day}%"))
    g, = status.problems(records.con, site["id"])
    assert (g["n"], g["since"], g["message"]) == (3, "2025-05-01", "Shifted on 2025-05-03.")
    r = client.post(f"{V1}/diagnostics/acknowledge", json={"ids": g["ids"]})
    assert r.json()["acknowledged"] == 3 and status.problems(records.con) == []


@pytest.mark.parametrize("kind, error, title, text, remedy", [
    ("baseline", RuntimeError("40 images could not be read"),
     "Learning what is normal failed", "40 images could not be read", "tried again"),
    ("run", KeyError("B04"), "Scoring an image failed",
     "Scoring the image of 2025-05-02 failed: KeyError: 'B04'", "tried again"),
    ("backtest", RuntimeError("the archive is empty"), "Looking back at past images failed",
     "The archive is empty", "Start it again"),
])
def test_what_failed_is_called_by_its_name(client, records, monkeypatch, kind, error, title,
                                           text, remedy):
    """With nothing learned nothing is watched. "An image could not be scored" would make
    that sound like bad luck with one night."""
    from snitch import db, worker
    site = records.site(learned=kind != "baseline")

    def fails(con, job, payload):
        raise error
    monkeypatch.setitem(worker.HANDLERS, kind, fails)
    job = db.enqueue(records.con, kind, {
        "project_id": site["id"],
        "item": {"properties": {"datetime": "2025-05-02T10:00:00Z"}}}, site["id"])
    records.con.execute("UPDATE job SET max_attempts=1 WHERE id=?", (job,))
    worker.run_one(records.con)
    [p] = client.get(f"{V1}/projects/{site['uuid']}").json()["problems"]
    assert (p["title"], p["message"]) == (title, text) and remedy in p["remedy"]
    state = client.get(f"{V1}/projects/{site['uuid']}").json()["state"]
    if kind == "backtest":
        assert state["level"] == "watching", "nobody watches by looking back"
    else:
        assert (state["level"], state["title"], state["text"]) == ("attention", title, text)


def test_a_job_that_waits_for_the_night_is_not_work_in_progress(client, records):
    site = records.site()
    later = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")
    db.enqueue(records.con, "poll", {}, site["id"], available_at=later)
    assert look(client)["sites"][0]["work"] is None
    db.enqueue(records.con, "poll", {}, site["id"])
    assert look(client)["sites"][0]["work"]["running"] is False


# --- did anything change? ------------------------------------------------------

def test_what_needs_a_decision_comes_first_however_old(client, records):
    site = records.site()
    records.alert(site, "2025-04-01", area=400_000, severity="high")
    records.alert(site, "2025-05-20", area=2_500, severity="low")
    records.alert(site, "2025-05-10", area=8_000, severity="medium")
    o = look(client)
    assert [e["sensed_at"][:10] for e in o["review"]] == [
        "2025-04-01", "2025-05-10", "2025-05-20"]
    assert o["to_review"] == o["sites"][0]["to_review"] == 3


def test_a_small_change_seen_once_is_counted_apart(client, records, monkeypatch):
    """Half of them are gone on the next image. The rule is the one that decides whether a
    message is sent, so the list and the messages never tell different stories."""
    from snitch import config
    site = records.site()
    small = records.alert(site, "2025-05-20", severity="low", confidence="provisional")
    large = records.alert(site, "2025-05-21", severity="medium", confidence="provisional")

    def listed(review):
        return [e["alert"] for e in client.get(
            f"{V1}/events", params={"review": review}).json()["items"]]
    assert (listed("waiting"), listed("early")) == ([large], [small])
    o = look(client)
    assert (o["to_review"], o["early"]) == (1, 1)
    real = config.get
    monkeypatch.setattr(config, "get", lambda key, *a: (
        "never" if key == "alerts.notify_first_sighting" else real(key, *a)))
    assert (listed("waiting"), sorted(listed("early"))) == ([], sorted([small, large]))


def test_one_image_that_shows_more_does_not_make_a_confirmed_change_doubtful(client, records):
    """The newest alert used to speak for the whole event, so growth that one image showed
    took a confirmed change off the list of what somebody should look at."""
    site = records.site()
    event = records.event(site, "2025-05-01")
    records.alert(site, "2025-05-01", event, area=5_000, confidence="provisional")
    sure = records.alert(site, "2025-05-06", event, area=5_000, reason="confirmed",
                         severity="low")
    more = records.alert(site, "2025-05-11", event, area=20_000, confidence="provisional",
                         reason="grew", severity="low")

    def listed(**query):
        return [(e["alert"], e["certainty"]["label"]) for e in client.get(
            f"{V1}/events", params=query).json()["items"]]
    assert listed(review="waiting") == [(more, "growth not confirmed yet")]
    assert listed(review="early") == [] == listed(confidence="provisional")
    # The next image shows what was there before, and years later nothing has changed that.
    records.sighting(event, records.run(site, "2025-05-16"), area=5_000)
    assert listed(review="waiting") == listed(confidence="confirmed") == [(sure, "confirmed")]
    records.con.execute("UPDATE incident SET state='closed'")
    assert listed(review="waiting") == [(sure, "confirmed")]
    assert look(client)["to_review"] == 1
    assert client.get(f"{V1}/alerts/{more}").json()["event"]["alert"] == sure


def test_it_is_said_what_a_change_still_needs_to_be_confirmed(client, records):
    site = records.site(recipe="construction_optical")
    event = records.event(site, "2025-05-01")
    records.alert(site, "2025-05-01", event, confidence="provisional")
    records.sighting(event, records.run(site, "2025-05-06"), area=10_000)
    e, = client.get(f"{V1}/events").json()["items"]
    assert e["certainty"] == {"label": "seen twice", "text":
                              "It takes 3 clear images in a row to confirm it."}


@pytest.mark.parametrize("confidence, still_needed, enough", [
    ("provisional", "It takes 2 images at least 3 days apart to confirm it.", None),
    ("confirmed", None, "Enough images, at least 3 days apart, show it.")])
def test_images_from_several_orbits_have_to_lie_apart(client, records, confidence, still_needed,
                                                      enough):
    """Two of them can pass within hours. That they show the same rain confirms nothing."""
    site = records.site(recipe="battle_damage_radar")
    run = records.run(site, "2025-05-01")
    records.con.execute("UPDATE run SET detector_id='pwtt_damage' WHERE id=?", (run,))
    records.alert(site, "2025-05-01", run=run, confidence=confidence)
    e, = client.get(f"{V1}/events").json()["items"]
    assert e["certainty"]["text"] == (still_needed or enough)
    apart = {r["id"]: r["days_apart"] for r in client.get(f"{V1}/recipes").json()}
    assert apart.pop("battle_damage_radar") == 3 and set(apart.values()) == {0}


CLEARED = "everal images together make it nearly certain that the trees are gone."


@pytest.mark.parametrize("recipe, detector, seen, confirmed, said", [
    ("construction_optical", "builtup_dual", 1, False,
     "It takes 3 clear images in a row to confirm it, unless radar images show it too."),
    ("construction_optical", "builtup_dual", 1, True, "Radar images show it too."),
    ("construction_optical", "builtup_dual", 3, True, "Enough clear images in a row show it."),
    ("vegetation_loss_optical", "harmonic_residual", 4, False,
     "But not the same ground on 2 clear images in a row. That confirms a change."),
    ("battle_damage_radar", "pwtt_damage", 4, False,
     "But not the same ground on 2 images at least 3 days apart. That confirms a change."),
    ("forest_disturbance_radar", "radd_probabilistic", 1, False,
     f"It is confirmed once s{CLEARED}"),
    ("forest_disturbance_radar", "radd_probabilistic", 2, True, f"S{CLEARED}")])
def test_every_method_says_what_it_takes_for_proof(client, records, recipe, detector, seen,
                                                   confirmed, said):
    """The forest method adds up probabilities, and its events said "Enough clear images in a
    row show it" about the first one. Others had been seen four times, and "It takes 2"."""
    site = records.site(recipe=recipe)
    event = records.event(site, "2025-05-01")
    for i in range(seen):
        run = records.run(site, f"2025-05-{1 + 5 * i:02d}")
        records.con.execute("UPDATE run SET detector_id=? WHERE id=?", (detector, run))
        if i in (0, seen - 1):
            records.alert(site, f"2025-05-{1 + 5 * i:02d}", event, run, confidence="confirmed" if
                          confirmed and i == seen - 1 else "provisional")
        else:
            records.sighting(event, run, area=10_000)
    e, = client.get(f"{V1}/events").json()["items"]
    assert e["certainty"]["text"] == said


def test_what_confirmed_a_change_does_not_change_with_every_image(client, records):
    site = records.site(recipe="construction_optical")
    event = records.event(site, "2025-05-01")
    for i in range(5):
        day = f"2025-05-{1 + 5 * i:02d}"
        run = records.run(site, day)
        records.con.execute("UPDATE run SET detector_id='builtup_dual' WHERE id=?", (run,))
        if i:
            records.sighting(event, run, area=10_000)
        else:
            records.alert(site, day, event, run, confidence="confirmed")
    e, = client.get(f"{V1}/events").json()["items"]
    assert e["certainty"]["text"] == "Radar images show it too."


def test_an_image_that_cannot_tell_is_not_the_latest_news(client, records):
    """Half of the radar images are taken from the other side, where a wall hides the ground.
    The list said "under cloud" about a change that was there two days before."""
    site = records.site()
    event = records.event(site, "2025-05-01")
    records.alert(site, "2025-05-01", event)
    records.sighting(event, records.run(site, "2025-05-06"), "faint", 5_000)
    for day in ("2025-05-08", "2025-05-11"):
        records.sighting(event, records.run(site, day), "hidden")

    def latest():
        e, = client.get(f"{V1}/events").json()["items"]
        return e["now"], e["now_at"][:10], e["blind_since"]
    assert latest() == ("faint", "2025-05-06", 2)
    records.sighting(event, records.run(site, "2025-05-16"), "gone")
    assert latest() == ("gone", "2025-05-16", 0)


def test_what_one_image_showed_is_not_called_the_largest_a_change_has_been(client, records):
    """Wet snow marks a whole town for a day, on top of the block that is really gone. A flood
    whose size was confirmed before it ran off is another matter."""
    site = records.site()
    snow, flood = records.event(site, "2025-05-01"), records.event(site, "2025-05-01")
    first, then = records.run(site, "2025-05-01"), records.run(site, "2025-05-06")
    for event, claimed in ((snow, "provisional"), (flood, "confirmed")):
        records.alert(site, "2025-05-01", event, first, area=900_000, confidence=claimed)
        records.alert(site, "2025-05-06", event, then, area=20_000, reason="confirmed")
        records.con.execute("UPDATE incident SET cumulative_area_m2=900000 WHERE id=?", (event,))
    said = {e["id"]: (e["largest_area_m2"], e["largest_confirmed"])
            for e in client.get(f"{V1}/events").json()["items"]}
    assert said == {snow: (900_000, False), flood: (900_000, True)}


def test_a_speck_that_came_and_went_asks_nobody_for_a_decision(client, records):
    site = records.site()
    speck = records.alert(site, "2025-05-01", records.event(site, "2025-05-01", "closed"),
                          confidence="provisional", severity="low")
    flood = records.alert(site, "2025-05-11", records.event(site, "2025-05-11", "closed"))
    o = look(client)
    assert [e["alert"] for e in o["review"]] == [flood]
    assert (o["to_review"], o["early"]) == (1, 0)
    assert {e["alert"] for e in client.get(f"{V1}/events").json()["items"]} == {speck, flood}


def test_an_event_is_one_entry_however_often_it_was_in_the_news(client, records):
    site = records.site()
    event = records.event(site, "2025-04-01")
    records.alert(site, "2025-04-01", event, area=5_000, confidence="provisional")
    records.alert(site, "2025-04-06", event, area=6_000, reason="confirmed")
    last = records.alert(site, "2025-05-01", event, area=20_000, reason="grew")
    gone = records.run(site, "2025-05-06")
    records.sighting(event, gone, "hidden")
    e, = client.get(f"{V1}/events").json()["items"]
    assert (e["alert"], e["n_alerts"], e["area_m2"]) == (last, 3, 20_000)
    assert e["headline"] == "change has grown to 2.0 hectares"
    assert (e["last_seen_at"][:10], e["now"], e["blind_since"]) == ("2025-05-01", "seen", 1)
    assert e["part"] == "south-west" and e["location"]["lat"] == pytest.approx(0.0015, abs=1e-3)


def test_results_that_were_replaced_and_deleted_sites_are_not_in_the_list(client, records):
    site, other = records.site(), records.site("Other")
    records.alert(site, "2025-05-01")
    records.run(site, "2025-05-01", kind="reanalysis")      # scored again, nothing found
    records.alert(other, "2025-05-01")
    client.delete(f"{V1}/projects/{other['uuid']}")
    assert client.get(f"{V1}/events").json() == {"items": [], "total": 0,
                                                 "next_cursor": None}
    assert look(client)["to_review"] == 0


def test_turning_pages_loses_nothing_and_repeats_nothing(client, records):
    site = records.site()
    days = [f"2025-05-{1 + i:02d}" for i in range(4)]
    runs = {day: records.run(site, day) for day in days}
    made = [records.alert(site, days[i // 3], run=runs[days[i // 3]],
                          corner=(0.001 * i, 0.001))
            for i in range(10)]           # three events on each day
    for sort in ("newest", "largest"):      # all of the same size: the harder case
        seen, cursor = [], None
        for _ in range(10):
            page = client.get(f"{V1}/events", params={"limit": 4, "sort": sort, **(
                {"cursor": cursor} if cursor else {})}).json()
            assert page["total"] == 10
            seen += [e["alert"] for e in page["items"]]
            cursor = page["next_cursor"]
            if not cursor:
                break
        assert sorted(seen) == sorted(made)
        assert client.get(f"{V1}/events?cursor=nonsense&sort={sort}").status_code == 400
    assert client.get(f"{V1}/events?cursor=2025-05-01|3&sort=largest").status_code == 400


def test_the_largest_changes_can_come_first(client, records):
    site = records.site()
    small = records.alert(site, "2025-05-03", area=1_000)
    large = records.alert(site, "2025-05-01", corner=(0.004, 0.004), area=90_000)
    middle = records.alert(site, "2025-05-02", corner=(0.008, 0.008), area=20_000)
    def order(sort):
        return [e["alert"] for e in client.get(f"{V1}/events?sort={sort}").json()["items"]]
    assert order("newest") == [small, middle, large]
    assert order("largest") == [large, middle, small]
    assert client.get(f"{V1}/events?sort=random").status_code == 422


def test_finding_events_again(client, records):
    a, b = records.site("A"), records.site("B", recipe="water_extent_optical")
    first = records.alert(a, "2025-05-01", severity="high")
    second = records.alert(b, "2025-05-31", confidence="provisional", severity="low")
    closed = records.alert(a, "2025-04-01", records.event(a, "2025-04-01", state="closed"))
    client.patch(f"{V1}/alerts/{closed}", json={"user_status": "false"})

    def found(**query):
        return {e["alert"] for e in client.get(f"{V1}/events", params=query).json()["items"]}
    assert found() == {first, second, closed}
    assert found(site=b["uuid"]) == found(method="water_extent_optical") == {second}
    assert found(review="new") == {first, second} and found(review="decided") == {closed}
    assert found(state="closed") == found(review="false") == {closed}
    assert found(severity="high") == {first} and found(confidence="provisional") == {second}
    assert found(since="2025-05-01", until="2025-05-31") == {first, second}, \
        "both days count, to their end"
    assert client.get(f"{V1}/events?site=nowhere").status_code == 404


# --- one event -----------------------------------------------------------------

def test_an_alert_tells_the_whole_story_of_its_event(client, records):
    site = records.site()
    event = records.event(site, "2025-04-01")
    first = records.alert(site, "2025-04-01", event, confidence="provisional")
    second = records.alert(site, "2025-04-11", event, reason="confirmed")
    records.sighting(event, records.run(site, "2025-04-06"), "hidden")
    records.con.execute("INSERT INTO notification(alert_id,channel,status,reason,at) SELECT"
                        " id,'email','sent','confirmed','2025-04-12' FROM alert WHERE uuid=?",
                        (second,))
    d = client.get(f"{V1}/alerts/{first}").json()
    assert d["site"]["name"] == "Site" and d["site"]["aoi"]["type"] == "Polygon"
    assert [(a["sensed_at"][:10], a["reason"]) for a in d["event"]["alerts"]] == [
        ("2025-04-01", "opened"), ("2025-04-11", "confirmed")]
    assert [s["state"] for s in d["event"]["sightings"]] == ["seen", "hidden", "seen"]
    assert d["event"]["alerts"][1]["messages"][0]["channel"] == "email"
    assert d["replaced_by"] is None
    assert client.get(f"{V1}/alerts/nothing").status_code == 404


def test_an_old_link_leads_to_what_is_thought_of_that_day_now(client, records):
    site = records.site()
    old = records.alert(site, "2025-04-01")
    again = records.run(site, "2025-04-01", kind="reanalysis")
    elsewhere = records.alert(site, "2025-04-01", run=again, corner=(0.015, 0.015))
    assert client.get(f"{V1}/alerts/{old}").json()["replaced_by"]["alert"] is None
    new = records.alert(site, "2025-04-01", run=again, corner=(0.0011, 0.001))
    d = client.get(f"{V1}/alerts/{old}").json()
    assert d["replaced_by"]["alert"] == new != elsewhere


# --- decisions -------------------------------------------------------------------

def test_a_verdict_is_about_the_event_and_can_be_taken_back(client, records):
    site = records.site()
    event = records.event(site)
    first, second = (records.alert(site, day, event) for day in ("2025-04-01", "2025-04-11"))

    def said():
        return ([r["user_status"] for r in records.con.execute(
            "SELECT user_status FROM alert ORDER BY id")] + [records.con.execute(
                "SELECT user_status FROM incident").fetchone()["user_status"]])
    d = client.patch(f"{V1}/alerts/{first}", json={"user_status": "false",
                                                   "user_note": " a harvest "}).json()
    assert said() == ["false"] * 3
    assert d["event"]["user_note"] == "a harvest" and look(client)["to_review"] == 0
    client.patch(f"{V1}/alerts/{second}", json={"user_note": "checked on site"})
    assert said() == ["false"] * 3, "a note is not a verdict"
    client.patch(f"{V1}/alerts/{second}", json={"user_status": "new"})
    assert said() == ["new"] * 3 and look(client)["to_review"] == 1


def test_deciding_about_several_events_at_once(client, records):
    site = records.site()
    event = records.event(site)
    mine = [records.alert(site, "2025-04-01", event), records.alert(site, "2025-04-11", event),
            records.alert(site, "2025-04-11", corner=(0.01, 0.01))]
    untouched = records.alert(site, "2025-04-21", corner=(0.015, 0.01))
    r = client.post(f"{V1}/alerts/triage", json={"uuids": mine, "user_status": "true"})
    assert r.json()["outdated"] == []
    assert r.json()["updated"] == 2, "two events, named by three alerts"
    left, = client.get(f"{V1}/events?review=new").json()["items"]
    assert left["alert"] == untouched
    assert client.patch(f"{V1}/alerts/nothing", json={"user_status": "true"}
                        ).status_code == 404
    assert client.patch(f"{V1}/alerts/{untouched}", json={"user_status": "maybe"}
                        ).status_code == 422


# --- the record --------------------------------------------------------------------

def test_the_history_of_a_site_is_one_line_per_image(client, records):
    site = records.site()
    records.run(site, "2025-05-11", changed_area_m2=500.0, score_patch=2.0, threshold=3.0)
    records.run(site, "2025-05-01", status="skipped")
    records.run(site, "2025-05-11", kind="reanalysis", changed_area_m2=900.0)
    records.run(site, "2025-05-21", status="failed")
    records.run(site, "2025-05-21", changed_area_m2=0.0)      # it worked the second time
    records.run(site, "2025-05-31", status="failed")
    records.run(site, "2025-06-10", changed_area_m2=100.0)
    records.run(site, "2025-06-10", status="failed", kind="reanalysis")
    alert = records.alert(site, "2025-06-20", area=7_000.0)
    items = client.get(f"{V1}/projects/{site['uuid']}/history").json()["items"]
    assert [(x["t"][:10], x["status"], x["area"]) for x in items] == [
        ("2025-05-01", "skipped", None), ("2025-05-11", "ok", 900.0),
        ("2025-05-21", "ok", 0.0), ("2025-05-31", "failed", None),
        ("2025-06-10", "ok", 100.0), ("2025-06-20", "ok", 7_000.0)]
    assert items[-1]["alert"] == alert


def test_the_cover_of_a_site_is_a_photograph_if_there_is_one(client, records):
    """Most people cannot read a radar image, and that is often the newest."""
    site = records.site()

    def picture(day, artifact, about):
        records.run(site, day)
        records.con.execute(
            "UPDATE observation SET picture_json=? WHERE scene_id=?",
            (json.dumps({"artifact_id": artifact, "corners": [], "about": about}),
             f"S2_{day}"))
    picture("2025-05-01", 1, "radar, not a photograph, VV -22 to -9 dB")
    assert look(client)["sites"][0]["picture"] == 1
    picture("2025-05-02", 2, "true colour")
    picture("2025-05-03", 3, "true colour")
    picture("2025-05-04", 4, "radar, not a photograph, VV -22 to -9 dB")
    assert look(client)["sites"][0]["picture"] == 3


def test_every_image_is_listed_with_what_came_of_it(client, records):
    """Those that showed nothing too: left out, they would look like a quiet week."""
    from snitch import adapters, pipeline
    site = records.site()
    t = db.now()
    other = records.con.execute(
        "INSERT INTO project_methodology(project_id,recipe_id,recipe_version,params_json,"
        "status,created_at,updated_at) VALUES (?,'water_extent_optical','2.0','{}','active',"
        "?,?)", (site["id"], t, t)).lastrowid
    records.run(site, "2025-05-01")
    records.run({**dict(site), "mid": other}, "2025-05-01")
    alert = records.alert(site, "2025-05-11")
    records.con.execute("INSERT INTO run(uuid,project_id,methodology_id,kind,detector_id,"
                        "detector_version,params_json,started_at,status,compute_backend,"
                        "scene_id,sensed_at) VALUES ('lost',?,?,'forward','d','1','{}','x',"
                        "'failed','local','S2_lost','2025-05-06T10:00:00Z')",
                        (site["id"], site["mid"]))
    scene = adapters.scene_ref({"id": "S2_half", "geometry": None, "properties": {
        "datetime": "2025-05-16T10:00:00Z"}}, "fake")
    pipeline._write_observation(records.con, site, scene, 0.0, {}, "rejected", "half of it")

    url = f"{V1}/projects/{site['uuid']}/images"
    items = client.get(url).json()["items"]
    assert [(i["scene_id"], i["status"], len(i["results"])) for i in items] == [
        ("S2_half", "rejected", 0), ("S2_2025-05-11", "usable", 1), ("S2_lost", "failed", 1),
        ("S2_2025-05-01", "usable", 2)]
    assert items[0]["reason"] == "half of it" and items[1]["results"][0]["alerts"] == [alert]

    def shown(**query):
        return [i["scene_id"] for i in client.get(url, params=query).json()["items"]]
    assert shown(show="changed") == ["S2_2025-05-11"]
    assert shown(show="unseen") == ["S2_half", "S2_lost"]
    first = client.get(url, params={"limit": 3}).json()
    rest = client.get(url, params={"limit": 3, "cursor": first["next_cursor"]}).json()
    assert [len(first["items"]), len(rest["items"]), rest["next_cursor"]] == [3, 1, None]


def test_a_result_knows_its_neighbours_and_its_successor(client, records):
    site = records.site()
    records.run(site, "2025-05-01")
    records.run(site, "2025-05-11")
    records.run(site, "2025-05-06")
    records.run(site, "2025-05-06", kind="reanalysis")
    uuids = [r["uuid"] for r in records.con.execute("SELECT uuid FROM run ORDER BY id")]
    old = client.get(f"{V1}/runs/{uuids[2]}").json()
    assert old["replaced_by"] == uuids[3]
    now = client.get(f"{V1}/runs/{uuids[3]}").json()
    assert now["previous"]["uuid"] == uuids[0] and now["next"]["uuid"] == uuids[1]
    assert now["replaced_by"] is None and now["site"]["uuid"] == site["uuid"]
    assert client.get(f"{V1}/runs/nothing").status_code == 404


def test_a_look_back_does_not_replace_what_monitoring_found(client, records):
    site, con = records.site(), records.con
    for version, kind in (("1", "forward"), ("2", "backtest"), ("2", "backtest")):
        records.run(site, "2025-05-01", kind=kind)
        con.execute("UPDATE run SET detector_version=? WHERE id=(SELECT MAX(id) FROM run)",
                    (version,))
    watched, first, second = [r["uuid"] for r in con.execute("SELECT uuid FROM run ORDER BY id")]

    def counting(**how):
        return {r["uuid"] for r in con.execute(f"SELECT uuid FROM run WHERE {db.live_run(**how)}")}
    assert counting() == {watched}
    assert counting(of_version=True) == {watched, second}, "each version by itself"
    says = {u: client.get(f"{V1}/runs/{u}").json()["replaced_by"] for u in (watched, first, second)}
    assert says == {watched: None, first: watched, second: watched}
    records.run(site, "2025-05-01", kind="reanalysis")
    assert len(counting()) == 1 and not counting() & {watched, first, second}


def test_the_small_chart_only_shows_what_was_watched(client, records):
    site = records.site()
    records.run(site, "2024-05-01", kind="backtest", changed_area_m2=10.0)
    records.run(site, "2025-05-01", changed_area_m2=20.0)
    records.run(site, "2025-05-06", status="skipped")
    records.alert(site, "2025-05-11", area=30.0)
    recent = look(client)["sites"][0]["methods"][0]["recent"]
    assert [(r["area"], r["alert"]) for r in recent] == [(20.0, False), (30.0, True)]


def test_results_that_cannot_be_compared_are_told_apart(client, records, monkeypatch):
    """After an update the chart of a ruined town fell from 1,100 hectares to 20 for four weeks,
    and nothing had been rebuilt."""
    site, con = records.site(), records.con
    det = status.DETECTORS["harmonic_residual"]

    def updated(version):
        monkeypatch.setattr(type(det), "spec", replace(det.spec, version=version))

    def judged(day, version, area, **kw):
        run = records.run(site, day, changed_area_m2=area, **kw)
        con.execute("UPDATE run SET detector_id='harmonic_residual', detector_version=?"
                    " WHERE id=?", (version, run))

    def chart():
        return [(r["area"], r["older"]) for r in status.history(con, site["mid"])]

    def small_chart():
        return [r["area"] for r in look(client)["sites"][0]["methods"][0]["recent"]]
    updated("2.1")
    judged("2025-05-01", "2.0", 20.0)
    judged("2025-05-06", "2.1", 21.0)
    assert chart() == [(20.0, False), (21.0, False)] and small_chart() == [20.0, 21.0]
    # Nothing has been judged by the new version yet. The settings of the site offered to count
    # events in results that it cannot make anything of.
    updated("3.1")
    assert chart() == [(20.0, True), (21.0, True)] and small_chart() == [20.0, 21.0]
    # Looked back at by the new version, before it has judged a new image.
    judged("2025-04-01", "3.0", 1100.0, kind="backtest")
    assert chart() == [(1100.0, False), (20.0, True), (21.0, True)] and small_chart() == []
    judged("2025-05-11", "3.0", 1090.0)
    judged("2025-05-16", "3.1", 1095.0)
    records.run(site, "2025-05-21", status="failed")
    assert chart() == [(1100.0, False), (20.0, True), (21.0, True), (1090.0, False),
                       (1095.0, False), (None, False)]
    assert small_chart() == [1090.0, 1095.0]


def test_the_first_news_after_an_update_may_be_old(records):
    """A version that sees more reports at once what has been there for years."""
    from types import SimpleNamespace as Spec
    site, con = records.site(), records.con
    new, fixed = Spec(id="d", version="2.0"), Spec(id="d", version="1.1")

    def fresh(day, spec=new, event=None):
        return dating.newly_judged(con, site["mid"], spec, f"{day}T10:00:00+00:00", event)

    def judged(day, version="2.0", **kw):
        run = records.run(site, day, **kw)
        con.execute("UPDATE run SET detector_version=? WHERE id=?", (version, run))
        return run
    assert not fresh("2025-05-01"), "nobody has looked before"
    judged("2025-05-01", "1.0")
    judged("2025-05-04", kind="backtest")
    known = records.event(site, "2025-05-01")
    records.alert(site, "2025-05-01", event=known, run=judged("2025-05-02", "1.0"))
    assert fresh("2025-05-06") and fresh("2025-05-06", event=known)
    assert not fresh("2025-05-06", fixed), "it measures the same"

    # Until it is confirmed, it goes on being the first news. Then the ground is what is new.
    event, first = records.event(site, "2025-05-06"), judged("2025-05-06")
    assert fresh("2025-05-30", event=known), (
        "a clearing was said to have grown, because it took the new version some images to see "
        "all of it")
    assert not fresh("2025-08-20", event=known), "by now it knows that ground"
    records.alert(site, "2025-05-06", event=event, run=first, confidence="provisional")
    assert fresh("2025-05-11", event=event) and not fresh("2025-05-11")
    records.alert(site, "2025-05-11", event=event, run=judged("2025-05-11"), reason="confirmed")
    assert not fresh("2025-05-16", event=event)


@pytest.mark.parametrize("error, said", [
    (ValueError("The archive is empty."), "The archive is empty."),
    (worker.Reported("No radar image answers."), "No radar image answers."),
    (KeyError("B04"), "KeyError: 'B04'")])
def test_what_went_wrong_is_said_in_a_line(client, records, monkeypatch, error, said):
    """The page of a site showed forty lines of Python instead."""
    def fails(*a):
        raise error
    site = records.site()
    monkeypatch.setitem(worker.HANDLERS, "baseline", fails)
    db.enqueue(records.con, "baseline", {"project_id": site["id"]}, project_id=site["id"])
    worker.run_one(records.con)
    records.con.execute("UPDATE job SET available_at='2020-01-01'")
    assert client.get(f"{V1}/projects/{site['uuid']}").json()["work"]["error"] == said


def test_an_image_that_was_compared_with_nothing_does_not_count_as_quiet(client, records):
    """The first method for battle damage stored "nothing differs" for every image of the first
    two months, because there was nothing yet to compare it with."""
    site = records.site()
    records.run(site, "2025-05-01", valid_pixels=0, changed_area_m2=0, notes=["Too early."],
                no_alert_reason="below_threshold", no_alert_reason_text="Nothing differed.")
    records.run(site, "2025-05-06", valid_pixels=0, changed_area_m2=0, score_patch=0)
    assert look(client)["sites"][0]["last_seen_at"] is None, "nobody has seen it yet"
    assert alerting.history(records.con, site["mid"], "9999") == [], "nothing to be ranked with"
    records.run(site, "2025-05-11", valid_pixels=9, changed_area_m2=0,
                no_alert_reason_text="Nothing differed.")
    recent = look(client)["sites"][0]["methods"][0]["recent"]
    assert [r["t"][:10] for r in recent] == ["2025-05-11"]
    results = [i["results"][0] for i in reversed(client.get(
        f"{V1}/projects/{site['uuid']}/images").json()["items"])]
    assert [(r["status"], r["reason"], r["area"], r["reason_text"]) for r in results] == [
        ("skipped", "not_judged", None, "Too early."),
        ("skipped", "not_judged", None, "There was nothing to compare this image with."),
        ("ok", None, 0, "Nothing differed.")]
    page = client.get(f"{V1}/runs/{results[0]['run']}").json()["summary"]
    assert page["no_alert_reason_text"] == "Too early."


def test_an_overview_of_a_large_event_is_still_small(client, records):
    """The outline of a clearing of 400 hectares runs to hundreds of kilobytes."""
    site = records.site()
    records.alert(site, "2025-05-01")
    assert "geometry" not in look(client)["review"][0]
    assert "geometry" in client.get(f"{V1}/events?geometry=true").json()["items"][0]
    assert len(json.dumps(look(client))) < 6_000


def test_an_image_says_what_hid_the_ground_and_how_much_of_it(client, records):
    """Each cause gets its share of the whole site, so the shares add up to what was not
    seen. A mask that removed nothing, or could not run, is no cause."""
    site = records.site()
    records.run(site, "2025-05-01", status="skipped", valid_fraction=0.4, mask_summary={
        "scl_shadow": 300, "snow": 100, "nodata": 0, "clear_sky": None})
    records.run(site, "2025-05-06", valid_fraction=1.0, mask_summary={"nodata": 0})
    # A quarter of what is built up was under cloud, and a fifth of the site is fields.
    records.run(site, "2025-05-11", valid_fraction=0.75, scoreable_fraction=0.8,
                mask_summary={"scl_shadow": 200, "built_up": 200})
    cloudy, clear, town = (
        client.get(f"{V1}/runs/{r['uuid']}").json()["hidden"] for r in
        records.con.execute("SELECT uuid FROM run ORDER BY sensed_at").fetchall())
    assert [(h["label"], round(h["share"], 3)) for h in cloudy] == [
        ("Cloud or shadow, by Sentinel-2's own map", 0.45), ("Snow or ice", 0.15)]
    assert clear == []
    assert {h["label"]: round(h["share"], 3) for h in town} == {
        "Cloud or shadow, by Sentinel-2's own map": 0.2, "Not built up before the fighting": 0.2}


def test_a_result_of_an_earlier_version_reads_like_any_other(client, records):
    """Its two cloud masks have the same name now, and the archive it came from is history."""
    site = records.site()
    records.run(site, "2025-05-01", status="skipped", valid_fraction=0.4, mask_summary={
        "cloudscore_plus": 300, "s2cloudless": 100, "snow": 200}, aux={"mask_layers": {
            "cloudscore_plus": 7, "s2cloudless": 8, "snow": 9}})
    records.con.execute("UPDATE observation SET adapter='cdse'")
    r = client.get(f"{V1}/runs/run-{records.n}").json()
    assert [(h["label"], round(h["share"], 3)) for h in r["hidden"]] == [
        ("Cloud or shadow", 0.4), ("Snow or ice", 0.2)]
    assert r["masks"] == [{"id": 7, "label": "Cloud or shadow"}, {"id": 9, "label": "Snow or ice"}]
    assert r["image"]["source"] == "Copernicus Data Space"
