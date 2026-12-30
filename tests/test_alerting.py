"""The alert rules (BUILD.md §10), played out date by date on a small raster.

Everything here is about one promise: a change is reported once, at the right moment, and
never lost. The dates go through the same judge/commit pair the pipeline uses."""
import json
import types
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from affine import Affine

from snitch import alerting, config, db, geo, notify
from snitch.alerting import Draft

CRS = "EPSG:32631"
GRID = Affine(10.0, 0, 500000, 0, -10.0, 5800000)
SHAPE = (60, 60)
AOI_M2 = 60 * 60 * 100.0
HIGHER, LOWER = "higher_is_more_change", "lower_is_more_change"
HERE, THERE = np.s_[10:20, 10:20], np.s_[40:50, 40:50]       # 1 ha each


class Site:
    """One methodology at one site. ``see`` scores a date and returns what was raised."""

    def __init__(self, con, polarity=HIGHER, threshold=3.0, needed=1, mmu=1000.0,
                 exit_ratio=0.7, orbits=False):
        self.con, self.polarity, self.threshold = con, polarity, threshold
        self.needed, self.mmu, self.exit_ratio = needed, mmu, exit_ratio
        #: A method that uses several orbits, as battle damage does.
        self.orbits = {"apart": alerting.SAME_WEATHER} if orbits else {}
        self.scores, self.orbit_of = {}, {}
        t = db.now()
        self.project = con.execute(
            "INSERT INTO project(uuid,name,aoi_geojson,aoi_area_km2,analysis_crs,"
            "recipe_id,recipe_version,params_json,adapter_preference,schedule_cron,status,"
            "created_at,updated_at) VALUES (?,'t','{}',0.36,?,'r','1','{}','[]','','active',"
            "?,?)", (db.new_uuid(), CRS, t, t)).lastrowid
        self.methodology = db.methodology(con, self.project)["id"]

    def scene(self, *patches, background=0.0, hidden=()):
        score = np.full(SHAPE, background, "float32")
        for where, value in patches:
            score[where] = value
        for where in hidden:
            score[where] = np.nan
        return score

    def see(self, day, score, kind="forward", scene=None, orbit=None, left_out=None):
        at = day if "T" in day else f"{day}T10:30:00Z"
        power = alerting.strength(score, self.polarity)
        level = float(alerting.strength(self.threshold, self.polarity))
        exit_at = float(alerting.strength(
            alerting.exit_level(self.threshold, self.exit_ratio, self.polarity),
            self.polarity))
        smallest = alerting.min_pixels(self.mmu, 100.0)
        bars = {"level": level, "exit_at": exit_at, "smallest": smallest}

        def looks(days):
            return [alerting.Look(t, self.scores[t], side=self.orbit_of[t], **bars)
                    for t in days]
        before = looks(t for t in sorted(self.scores, reverse=True) if t < at)
        after = looks(t for t in sorted(self.scores) if t > at)
        self.scores[at], self.orbit_of[at] = power, orbit
        sightings = alerting.judge(
            alerting.open_events(self.con, self.methodology, at, CRS, GRID, SHAPE,
                                 late=kind == "forward", looks=before, needed=self.needed),
            at, before=before, after=after if kind == "forward" else (), power=power,
            transform=GRID, needed=self.needed, watched_m2=AOI_M2, polarity=self.polarity,
            past=alerting.history(self.con, self.methodology, at), side=orbit, **bars,
            left_out=left_out, **self.orbits)
        best = alerting.patch_score(power, smallest)
        drafts = {i: Draft(geo.vectorise(s.mask, GRID, CRS), "text")
                  for i, s in enumerate(sightings) if s.reasons}
        with db.transaction(self.con):
            image = self.con.execute(
                "INSERT INTO observation(project_id,scene_id,platform,collection,adapter,"
                "sensed_at,discovered_at,relative_orbit,valid_fraction,mask_summary_json,"
                "status,source_uri,stac_item_json) VALUES (?,?,'','','',?,'',?,1,'{}',"
                "'usable','','{}') ON CONFLICT(project_id, scene_id) DO UPDATE SET"
                " relative_orbit=excluded.relative_orbit RETURNING id",
                (self.project, scene or f"S2_{at}", at, orbit)).fetchone()["id"]
            run = self.con.execute(
                "INSERT INTO run(uuid,project_id,methodology_id,kind,detector_id,"
                "detector_version,params_json,started_at,finished_at,status,summary_json,"
                "compute_backend,scene_id,sensed_at,target_observation_id) VALUES"
                " (?,?,?,?,'d','1','{}',?,?,'ok',?,'local',?,?,?)",
                (db.new_uuid(), self.project, self.methodology, kind, db.now(), db.now(),
                 json.dumps({"score_new": alerting.in_units(best, self.polarity),
                             "new_area_m2": sum(s.area_m2 for s in sightings)}),
                 scene or f"S2_{at}", at, image)).lastrowid
            raised = alerting.commit(
                self.con, run, project_id=self.project, methodology_id=self.methodology,
                sensed_at=at, polarity=self.polarity, threshold=self.threshold,
                aoi_area_m2=AOI_M2, title="t", sightings=sightings, drafts=drafts,
                needed=self.needed,
                over={i: geo.vectorise(s.event.over, GRID, CRS)
                      for i, s in enumerate(sightings) if s.event and s.event.over.any()},
                awaited=(notify.awaited(self.con, self.project)
                         if kind == "reanalysis" else None))
            for r in raised:
                notify.hand_over(self.con, self.project, r["incident_id"], r["instead_of"])
        self.last = sightings
        return [(r["reason"], r["confidence"]) for r in raised]

    def events(self):
        return self.con.execute("SELECT * FROM incident ORDER BY id").fetchall()


@pytest.fixture
def con(tmp_path):
    c = db.connect(str(tmp_path / "t.db"))
    yield c
    c.close()


# --- rule 1: patches ---------------------------------------------------------

def test_a_date_crosses_exactly_when_its_patch_score_does():
    """The number shown for a date and the decision taken on it can never disagree."""
    rng = np.random.default_rng(3)
    from scipy.ndimage import gaussian_filter
    for _ in range(25):
        power = gaussian_filter(rng.normal(size=(40, 40)), 1.5) * 10
        power[rng.random(power.shape) < 0.1] = -np.inf
        smallest = int(rng.integers(1, 40))
        best = alerting.patch_score(power, smallest)
        for level in rng.uniform(-3, 5, 20):
            _, sizes = alerting.patches(power >= level, smallest)
            assert bool(len(sizes)) == (best is not None and best >= level)


def test_one_bright_pixel_is_not_the_score_of_the_date():
    power = np.zeros(SHAPE)
    power[5, 5] = 99.0
    power[HERE] = 4.0
    assert alerting.patch_score(power, 50) == 4.0


def test_a_patch_score_needs_enough_connected_ground():
    power = np.full(SHAPE, -np.inf)
    power[::2, ::2] = 5.0                       # 900 scored pixels, none touching
    assert alerting.patch_score(power, 4) is None


# --- rule 2: hysteresis --------------------------------------------------------

def test_a_flapping_score_is_one_event_not_forty_alerts(con):
    site = Site(con)
    raised = []
    for i in range(40):
        day = (datetime(2025, 1, 1) + timedelta(days=5 * i)).strftime("%Y-%m-%d")
        raised += site.see(day, site.scene((HERE, 3.2 if i % 2 else 2.6)))
    assert raised == [("opened", "confirmed")]
    assert len(site.events()) == 1


def test_below_the_threshold_but_above_the_exit_bar_is_faint(con):
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 4.0)))
    assert site.see("2025-01-06", site.scene((HERE, 2.5))) == []
    assert [s.state for s in site.last] == ["faint"]
    assert alerting.quiet_reason(site.last, any_crossing=False) == "hysteresis"


def test_the_exit_bar_is_easier_to_stay_above_whichever_way_scores_run():
    assert alerting.exit_level(3.0, 0.7, HIGHER) == pytest.approx(2.1)
    assert alerting.exit_level(0.01, 0.5, LOWER) == pytest.approx(0.02)


# --- rule 3: confirmation --------------------------------------------------------

def test_a_change_is_told_when_first_seen_and_again_when_confirmed(con):
    site = Site(con, needed=3)
    clearing = site.scene((HERE, 5.0))
    assert site.see("2025-01-01", clearing) == [("opened", "provisional")]
    assert site.see("2025-01-06", clearing) == []
    assert alerting.quiet_reason(site.last, True) == "awaiting_confirmation"
    assert site.see("2025-01-11", clearing) == [("confirmed", "confirmed")]
    assert site.see("2025-01-16", clearing) == []
    assert alerting.quiet_reason(site.last, True) == "continuing"
    assert len(site.events()) == 1


def test_a_cloud_over_the_change_does_not_restart_the_count(con):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-06", site.scene(hidden=[np.s_[5:25, 5:25]]))
    assert [s.state for s in site.last] == ["hidden"]
    assert site.see("2025-01-11", site.scene((HERE, 5.0))) == [("confirmed", "confirmed")]


@pytest.mark.parametrize("needed,confirmed", [(2, "2025-01-11"), (3, "2025-01-21")])
def test_an_old_clearing_does_not_keep_a_new_one_from_being_confirmed(con, needed, confirmed):
    """What stands on every image has been seen often enough at once. The search has to go on
    for the ground that was under a cloud last time."""
    site = Site(con, needed=needed)
    old, new = (HERE, 9.0), (THERE, 4.0)
    for day in range(2, 30, 3):
        site.see(f"2024-12-{day:02d}", site.scene(old))
    told = {}
    for n, day in enumerate(("2025-01-01", "2025-01-06", "2025-01-11", "2025-01-16",
                             "2025-01-21", "2025-01-26")):
        seen = site.scene(old, new) if n % 2 == 0 else site.scene(old, hidden=[THERE])
        told.update({day: r[0] for r in site.see(day, seen)})
    assert told == {"2025-01-01": "opened", confirmed: "confirmed"}


def test_a_clear_look_at_normal_ground_does_restart_it(con):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-06", site.scene())
    assert [s.state for s in site.last] == ["gone"]
    assert site.see("2025-01-11", site.scene((HERE, 5.0))) == []
    assert site.see("2025-01-16", site.scene((HERE, 5.0))) == [("confirmed", "confirmed")]


def test_two_orbits_within_one_spell_of_weather_do_not_confirm_each_other(con):
    """One satellite passes in the morning, another in the evening, and it rains all day."""
    site = Site(con, needed=2, orbits=True)
    everywhere, block = (np.s_[:, :], 5.0), (HERE, 5.0)
    assert site.see("2025-01-01T06:00:00Z", site.scene(everywhere), orbit=64) == \
        [("opened", "provisional")]
    assert site.see("2025-01-01T18:00:00Z", site.scene(everywhere), orbit=137) == []
    assert site.see("2025-01-03T17:00:00Z", site.scene(block), orbit=64) == [], "still too soon"
    assert site.see("2025-01-06T18:00:00Z", site.scene(block), orbit=137) == \
        [("confirmed", "confirmed")]
    assert site.last[0].area_m2 == 10_000


def test_what_shows_from_one_side_only_is_confirmed_from_that_side(con):
    """A wall that fell can be missing in the echo from the west and not in that from the
    east. The other orbits never showed it, so they cannot say that it is gone. But they are a
    reason to look once more."""
    site = Site(con, needed=2, orbits=True)
    block, told = (HERE, 5.0), {}
    for n in range(12):
        day, orbit = f"2025-{1 + n // 7:02d}-{1 + 4 * (n % 7):02d}", (64, 137, 35)[n % 3]
        told[day] = site.see(day, site.scene(*[block] * (orbit == 64)), orbit=orbit)
        assert [s.state for s in site.last] == ["seen" if orbit == 64 else "hidden"]
    assert {day: r for day, r in told.items() if r} == {
        "2025-01-01": [("opened", "provisional")], "2025-01-25": [("confirmed", "confirmed")]}
    assert [e["state"] for e in site.events()] == ["open"]


def test_but_a_normal_image_from_the_side_that_showed_it_starts_the_count_again(con):
    site = Site(con, needed=2, orbits=True)
    block = (HERE, 5.0)
    for day, there in (("01-01", True), ("01-13", True), ("01-25", False), ("02-06", True),
                       ("02-18", True)):
        site.see(f"2025-{day}", site.scene(*[block] * there), orbit=64)
        site.see(f"2025-{day}T22:00:00Z", site.scene(), orbit=137)
        assert not con.execute("SELECT 1 FROM alert WHERE confidence='confirmed'").fetchone()
    assert site.see("2025-03-02", site.scene(block), orbit=64) == [("confirmed", "confirmed")]


def test_an_orbit_that_showed_a_change_can_say_that_it_is_over(con):
    site = Site(con, needed=2, orbits=True)
    site.see("2025-01-01", site.scene((HERE, 5.0)), orbit=64)
    site.see("2025-01-05", site.scene((HERE, 5.0)), orbit=137)
    states = []
    for day, orbit in (("2025-01-09", 35), ("2025-01-13", 64), ("2025-01-17", 137)):
        site.see(day, site.scene(), orbit=orbit)
        states.append(site.last[0].state)
    assert states == ["hidden", "gone", "gone"]


def test_a_change_whose_only_witness_has_failed_does_not_stay_open_for_ever(con):
    """Sentinel-1B broke down in December 2021. The other orbits never showed the change, so for
    a month they are not asked. After that there is nobody else."""
    site = Site(con, needed=2, orbits=True)
    _weeks(site, "2025-01-01", 3, (HERE, 5.0), orbits=(64,), every=12)
    states = {}
    for n in range(12):
        day = f"{datetime(2025, 1, 30) + timedelta(days=6 * n):%m-%d}"
        site.see(f"2025-{day}", site.scene(), orbit=137)
        states[day] = site.last[0].state if site.last else None
    assert [*states.values()] == ["hidden"] * 5 + ["gone"] * 3 + [None] * 4
    event, = site.events()
    assert event["state"] == "closed" and event["closed_at"].startswith("2025-03-13")


@pytest.mark.parametrize("orbits", [False, True])
def test_an_event_ends_where_the_method_stops_looking(con, orbits):
    """A new version of the forest method leaves out ground without trees. A field that the
    old one had reported was "not in view" from then on, and went on for ever."""
    site = Site(con, needed=2, orbits=orbits)
    for day in ("2025-01-01", "2025-01-13"):
        site.see(day, site.scene((HERE, 5.0), (THERE, 5.0)), orbit=64 if orbits else None)
    fields = np.zeros(SHAPE, bool)
    fields[HERE] = True
    now = {"left_out": fields, "orbit": 137 if orbits else None}
    assert site.see("2025-01-25", site.scene((THERE, 5.0), hidden=[HERE]), **now) == []
    assert [s.state for s in site.last] == ["unjudged", "seen"]
    assert [(e["state"], e["closed_at"]) for e in site.events()] == [
        ("closed", "2025-01-25T10:30:00Z"), ("open", None)]
    site.see("2025-02-06", site.scene((THERE, 5.0), hidden=[HERE]), **now)
    assert [s.state for s in site.last] == ["seen"]


def test_what_is_still_judged_of_an_event_decides_about_it(con):
    """Three quarters of it are left out now. The rest is large enough to be seen, and its
    ground is normal again."""
    site = Site(con, needed=2)
    for day in ("2025-01-01", "2025-01-13"):
        site.see(day, site.scene((HERE, 5.0)))
    fields = np.zeros(SHAPE, bool)
    rows, cols = HERE
    fields[rows.start:rows.stop - (rows.stop - rows.start) // 4, cols] = True
    away = site.scene()
    away[fields] = np.nan
    states = []
    for day in ("2025-01-25", "2025-02-06", "2025-02-18", "2025-03-02"):
        site.see(day, away, left_out=fields)
        states += [s.state for s in site.last]
    assert states == ["gone"] * 4
    assert [e["state"] for e in site.events()] == ["closed"]


def test_a_late_image_is_not_confirmed_by_one_from_the_same_day(con):
    site = Site(con, needed=2, orbits=True)
    everywhere = np.s_[:, :], 5.0
    site.see("2025-01-01T18:00:00Z", site.scene(everywhere), orbit=137)
    assert site.see("2025-01-01T06:00:00Z", site.scene(everywhere), orbit=64) == []
    assert site.see("2024-12-28T06:00:00Z", site.scene(everywhere), orbit=35) == \
        [("confirmed", "confirmed")]


def test_an_orbit_that_stopped_coming_by_is_not_waited_for(con):
    """Its last image is years old. Looking for it on every date would take minutes."""
    asked = []

    def looks():
        for n in range(200):
            asked.append(n)
            day = datetime(2025, 6, 1) - timedelta(days=6 * n + 6)
            yield alerting.Look(day.isoformat(), np.zeros(SHAPE), level=3.0, exit_at=2.0,
                                smallest=10, side=64)
    count = alerting.stood(np.ones(SHAPE, bool), alerting._day("2025-06-01"), looks(), 1,
                           side=137)
    assert not count.any() and len(asked) < 8


def test_changes_in_two_places_do_not_confirm_each_other(con):
    site = Site(con, needed=2)
    assert site.see("2025-01-01", site.scene((HERE, 5.0))) == [("opened", "provisional")]
    assert site.see("2025-01-06", site.scene((THERE, 5.0))) == [("opened", "provisional")]
    assert len(site.events()) == 2


def test_the_same_ground_has_to_be_seen_again(con):
    """Two blots of noise in one corner of a site are one place, and no confirmation."""
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((np.s_[10:20, 10:20], 5.0)))
    site.see("2025-01-06", site.scene((np.s_[10:18, 28:36], 5.0)))
    assert [(s.state, s.confidence) for s in site.last] == [("seen", "provisional")]
    assert site.see("2025-01-11", site.scene((np.s_[10:18, 28:36], 5.0))) == \
        [("confirmed", "confirmed")]


def test_a_method_can_confirm_by_its_own_rule(con):
    site = Site(con, needed=3)
    s = alerting.judge(
        [], "2025-01-01T00:00:00Z",
        power=alerting.strength(site.scene((HERE, 5.0)), HIGHER), level=3.0, exit_at=2.1,
        smallest=10, transform=GRID, needed=3, watched_m2=AOI_M2, past=[],
        polarity=HIGHER, confirms=lambda mask: bool(mask.any()))
    assert s[0].confidence == "confirmed"


# --- rule 4: events ----------------------------------------------------------------

def test_new_ground_beside_a_known_event_is_growth_with_only_the_new_area(con):
    site = Site(con)
    site.see("2025-01-01", site.scene((np.s_[10:20, 10:20], 5.0)))
    assert site.see("2025-01-06", site.scene((np.s_[10:20, 10:40], 5.0))) == \
        [("grew", "confirmed")]
    a = con.execute("SELECT * FROM alert ORDER BY id DESC").fetchone()
    assert a["changed_area_m2"] == 30_000
    assert a["new_area_m2"] == 18_000           # 20 columns, less the 2-pixel edge
    assert len(site.events()) == 1


def test_patches_close_together_are_one_place(con):
    site = Site(con)
    track, field, far = np.s_[2:4, 0:20], np.s_[10:20, 5:15], np.s_[50:60, 50:60]
    assert site.see("2025-01-01", site.scene((track, 5.0), (field, 5.0), (far, 5.0))) == \
        [("opened", "confirmed")] * 2
    assert [(len(s.areas), s.area_m2) for s in site.last] == [(2, 14_000), (1, 10_000)]
    # Joined by what already belongs to it: next to the field, out of reach of the track.
    assert site.see("2025-01-06", site.scene((field, 5.0), (np.s_[10:20, 25:35], 5.0))) \
        == [("grew", "confirmed")]
    assert len(site.events()) == 2


def test_change_all_over_a_site_is_one_event(con, monkeypatch):
    monkeypatch.setattr(alerting, "PLACE_M", 30.0)
    dots = [np.s_[y:y + 4, x:x + 4] for y in range(0, 60, 15) for x in range(0, 60, 15)]
    few, many = Site(con), Site(con)
    assert len(few.see("2025-01-01", few.scene(*((d, 5.0) for d in dots[:8])))) == 8
    assert many.see("2025-01-01", many.scene(*((d, 5.0) for d in dots))) == \
        [("opened", "confirmed")]
    assert len(many.last[0].areas) == 16


def test_growth_is_told_once_it_matters(con):
    site = Site(con, mmu=300)
    def front(width):
        return site.scene((np.s_[10:50, 0:width], 5.0))
    site.see("2025-01-01", front(30))
    assert site.see("2025-01-06", front(33)) == []          # 1 more column than the edge
    assert site.see("2025-01-11", front(34)) == []
    assert site.see("2025-01-16", front(35)) == [("grew", "confirmed")]     # 10% in all
    a = con.execute("SELECT * FROM alert ORDER BY id DESC").fetchone()
    assert a["new_area_m2"] == 3 * 40 * 100


def test_the_first_line_of_an_alert_names_what_the_method_takes_for_proof():
    def says(proof, streak=1, confidence="confirmed", reasons=("confirmed",)):
        return alerting.lead(alerting.Sighting("seen", None, streak=streak, reasons=list(reasons),
                                               confidence=confidence), proof)
    counting, orbits = alerting.Proof(2), alerting.proof("pwtt_damage",
                                                         {"consecutive_confirmations": 2})
    building = alerting.proof("builtup_dual", {"consecutive_confirmations": 3})
    forest = alerting.proof("radd_probabilistic", {})
    assert says(counting, 2) == "Seen on 2 clear images in a row, so this change is now confirmed."
    assert says(orbits, 2) == ("Seen again on images at least 3 days apart, so this change is now "
                               "confirmed.")
    assert says(building, 2) == "Radar images show it too, so this change is now confirmed."
    assert says(building, 3) == "Seen on 3 clear images in a row, so this change is now confirmed."
    assert says(building, reasons=("opened",)) == ("Radar images show it too, so this change is "
                                                   "confirmed at once.")
    assert says(forest) == ("Several images together make it nearly certain that the trees are "
                            "gone, so this change is now confirmed.")
    assert says(forest, confidence="provisional", reasons=("opened",)) == (
        "First sighting. It is confirmed once several images together make it nearly certain that "
        "the trees are gone.")
    assert says(alerting.Proof(1), reasons=("opened",)) is None


def test_a_large_change_beside_a_small_known_one_does_not_wait(con):
    site = Site(con, needed=2)
    small, large = (np.s_[0:4, 0:4], 5.0), (np.s_[10:40, 0:30], 5.0)
    site.see("2025-01-01", site.scene(small))
    site.see("2025-01-06", site.scene(small))
    assert site.see("2025-01-11", site.scene(small, large)) == [("grew", "provisional")]
    assert "seen once so far" in alerting.lead(site.last[0], alerting.Proof(2))
    assert _told(con, 1, db.now()) == ("opened", True)
    assert site.see("2025-01-16", site.scene(small, large)) == [("confirmed", "confirmed")]
    later = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    assert _told(con, 1, later) == ("confirmed", True)
    assert site.see("2025-01-21", site.scene(small, large)) == []


@pytest.fixture
def busy(monkeypatch):
    """A site with a past: something new on each of twenty dates, ever stronger."""
    past = [{"at": f"2024-{1 + i // 2:02d}-01T00:00:00Z", "score": 3.05 + i / 10,
             "area_m2": 1e9} for i in range(20)]
    monkeypatch.setattr(alerting, "history", lambda *a: past)


def test_only_a_step_to_high_severity_is_news(con, busy):
    site = Site(con)
    assert site.see("2025-01-01", site.scene((HERE, 3.5))) == [("opened", "confirmed")]
    assert site.last[0].severity == "low"
    assert site.see("2025-01-06", site.scene((HERE, 4.9))) == []
    assert site.last[0].severity == "medium"
    assert site.see("2025-01-11", site.scene((HERE, 9.0))) == [("stronger", "confirmed")]


@pytest.fixture
def looked_back(monkeypatch):
    """Says how many dates before the change there are to compare it with."""
    past = []
    monkeypatch.setattr(alerting, "history", lambda *a: past)

    def now(n, area_m2=1000.0):
        past[:] = [{"at": f"2023-{1 + i % 12:02d}-{1 + i // 12:02d}T00:00:00Z", "score": 3.1,
                    "area_m2": area_m2} for i in range(n)]
    now(3)
    return now


def test_a_look_back_does_not_make_a_change_worse_than_it_was(con, looked_back):
    """Everybody heard "change is now high severity" on the night after they had asked for a
    look at earlier years, about a clearing that had lain there unchanged for weeks."""
    site, clearing = Site(con), (HERE, 5.0)
    assert site.see("2025-01-01", site.scene(clearing)) == [("opened", "confirmed")]
    assert site.last[0].severity == "medium", "2.8% of the site"
    looked_back(100)
    assert site.see("2025-01-06", site.scene(clearing)) == []
    assert site.see("2025-01-11", site.scene((HERE, 4.9))) == []
    assert site.last[0].severity == "high", "but the next news about it will say so"


def test_a_change_that_does_get_worse_is_news_after_a_look_back_as_well(con, looked_back):
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 3.05)))
    looked_back(100, area_m2=1e9)
    assert site.see("2025-01-06", site.scene((HERE, 3.05))) == []
    assert site.see("2025-01-11", site.scene((HERE, 9.0))) == [("stronger", "confirmed")]
    assert alerting.lead(site.last[0], alerting.Proof(1)) == (
        "This event is now more severe than before.")


def test_what_nobody_was_told_because_little_was_known_is_told_after_a_look_back(
        con, looked_back, setting):
    """Somebody wants to hear of what is severe. With three images to compare it with nobody
    could say that it is."""
    setting("notify_min_severity", "high")
    site, clearing = Site(con), (HERE, 5.0)
    site.see("2025-01-01", site.scene(clearing))
    assert _told(con, 1, db.now()) == ("below the high severity you asked for", False)
    looked_back(100)
    assert site.see("2025-01-06", site.scene(clearing)) == [("stronger", "confirmed")]
    assert alerting.lead(site.last[0], alerting.Proof(1)) == (
        "With more images to compare it with, this change is more unusual than it seemed at "
        "first.")
    assert _told(con, 1, db.now()) == ("opened", True)


def test_a_step_past_the_bar_somebody_set_is_news_too(con, busy, setting):
    """"Tell me from medium severity on" has to hold for a change that starts out low."""
    setting("notify_min_severity", "medium")
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 3.5)))
    assert _told(con, 1, db.now()) == ("below the medium severity you asked for", False)
    assert site.see("2025-01-06", site.scene((HERE, 4.9))) == [("stronger", "confirmed")]
    assert _told(con, 1, db.now()) == ("opened", True)
    assert site.see("2025-01-11", site.scene((HERE, 4.9))) == []


def test_what_becomes_unusual_before_it_is_confirmed_does_not_wait(con, busy):
    site = Site(con, needed=3)
    site.see("2025-01-01", site.scene((HERE, 3.5)))
    assert _told(con, 1, db.now()) == ("not confirmed yet", False)
    assert site.see("2025-01-06", site.scene((HERE, 4.9))) == [("stronger", "provisional")]
    assert _told(con, 1, db.now()) == ("opened", True)


@pytest.mark.parametrize("seed", range(4))
def test_a_change_that_stays_as_it_is_never_becomes_more_severe(con, seed):
    """From the tenth image on a site is judged by its past. A clearing that was there before
    must not turn into something unusual that day, only because it is compared with its own
    quiet weeks."""
    rng = np.random.default_rng(seed)
    site, raised = Site(con, needed=2), []
    for n in range(24):
        score = rng.normal(0, 0.5, SHAPE).astype("float32")
        if n >= 2:
            score[HERE] = 20 * rng.normal(1, 0.01) + rng.normal(0, 0.3, (10, 10))
        raised += site.see(f"2025-{1 + n // 5:02d}-{1 + 5 * (n % 5):02d}", score)
    assert [r for r, _ in raised] == ["opened", "confirmed"]
    assert "only 2 images from before this change" in site.last[0].severity_basis


def test_an_edge_that_flickers_by_a_pixel_is_not_growth(con):
    site = Site(con, mmu=300)
    site.see("2025-01-01", site.scene((np.s_[10:30, 10:30], 5.0)))
    assert site.see("2025-01-06", site.scene((np.s_[9:31, 9:31], 5.0))) == []


def test_an_event_closes_after_its_ground_looked_normal_for_the_cooldown(con):
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-20", site.scene())
    assert site.events()[0]["state"] == "open"
    site.see("2025-02-16", site.scene())
    assert site.events()[0]["state"] == "closed"
    assert site.see("2025-03-01", site.scene((HERE, 5.0))) == [("opened", "confirmed")]
    assert len(site.events()) == 2


def _weeks(site, first, n, *patches, orbits=(None,), every=6):
    """The same picture on ``n`` dates, ``every`` so many days, the orbits taking turns."""
    raised, day = [], datetime.fromisoformat(first)
    for i in range(n):
        raised.append((f"{day:%Y-%m-%d}", site.see(
            f"{day:%Y-%m-%d}", site.scene(*patches), orbit=orbits[i % len(orbits)])))
        day += timedelta(days=every)
    return raised


@pytest.mark.parametrize("frost,quiet", [(1, 2), (3, 8)])
def test_what_looks_normal_again_does_not_hide_what_happens_there_next(con, frost, quiet):
    """Frost marks the whole site on one image, or on three. A block that was destroyed
    meanwhile keeps the event open. Everything around it looks normal again for as long as it
    takes to end an event, and then a second block is destroyed."""
    site = Site(con, needed=2)
    everywhere, first = (np.s_[:, :], 5.0), (np.s_[2:12, 2:12], 5.0)
    second = np.s_[48:58, 48:58], 5.0
    _weeks(site, "2025-01-01", frost, everywhere)
    _weeks(site, "2025-02-01", quiet, first)
    assert [e["state"] for e in site.events()] == ["open"]
    assert site.see("2025-04-01", site.scene(first, second)) == [("opened", "provisional")]
    assert site.see("2025-04-07", site.scene(first, second)) == [("confirmed", "confirmed")]
    assert site.see("2025-04-13", site.scene(first, second)) == []
    assert [round(s.area_m2) for s in site.last] == [10_000, 10_000]
    assert [r.event.confidence for r in _rehearse(site)] == ["confirmed"] * 2


def test_but_ground_that_was_only_hidden_stays_in_its_event(con):
    site = Site(con, needed=2)
    both = [(HERE, 5.0), (np.s_[10:20, 24:34], 5.0)]
    _weeks(site, "2025-01-01", 2, *both)
    for day in ("2025-01-20", "2025-02-10", "2025-03-01"):
        site.see(day, site.scene(both[0], hidden=[both[1][0]]))
    assert site.see("2025-03-20", site.scene(*both)) == []
    assert alerting.quiet_reason(site.last, True) == "continuing"


def test_nor_does_ground_leave_that_has_only_faded(con):
    """Regrowth or rain on the rubble: still above the lower bar."""
    site = Site(con, needed=2)
    beside = np.s_[10:20, 24:34]
    _weeks(site, "2025-01-01", 2, (HERE, 5.0), (beside, 5.0))
    _weeks(site, "2025-01-13", 10, (HERE, 5.0), (beside, 2.5))
    assert site.see("2025-03-20", site.scene((HERE, 5.0), (beside, 5.0))) == []


def test_ground_that_changes_a_second_time_has_to_be_confirmed_again(con):
    """It was rebuilt and is destroyed again, on the very date that would have let it go."""
    site = Site(con, needed=2)
    both = [(HERE, 5.0), (np.s_[10:20, 24:34], 5.0)]
    _weeks(site, "2025-01-01", 2, *both)
    _weeks(site, "2025-01-13", 8, both[0])                      # normal from 13 January on
    assert site.last[0].event.settled.sum() == 200
    assert site.see("2025-03-02", site.scene(*both)) == [("grew", "provisional")]
    assert site.last[0].event.over.sum() == 100
    assert site.see("2025-03-08", site.scene(*both)) == [("confirmed", "confirmed")]
    assert site.see("2025-03-14", site.scene(*both)) == []
    assert len(site.events()) == 1


def test_a_verdict_does_not_silence_ground_that_has_left_its_event(con):
    site = Site(con, needed=2)
    everywhere, first, beside = (np.s_[:, :], 5.0), (HERE, 5.0), (np.s_[10:20, 26:36], 5.0)
    site.see("2025-01-01", site.scene(everywhere))
    _weeks(site, "2025-01-07", 3, first)
    alerting.decide(con, [_alerts(con)[-1]], "true")
    assert site.see("2025-02-01", site.scene(first, beside)) == []
    assert site.see("2025-02-07", site.scene(first, beside)) == [("grew", "confirmed")]
    assert site.events()[0]["user_status"] == "new"


def test_a_first_sighting_that_does_not_last_closes_soon(con):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-06", site.scene())
    site.see("2025-01-11", site.scene(hidden=[HERE]))
    assert site.events()[0]["state"] == "open"
    site.see("2025-01-16", site.scene())
    assert site.events()[0]["state"] == "closed"
    # One that was confirmed was real, and is watched for longer.
    for day in ("2025-02-01", "2025-02-06"):
        site.see(day, site.scene((THERE, 5.0)))
    for day in ("2025-02-11", "2025-02-16", "2025-02-21"):
        site.see(day, site.scene())
    assert [e["state"] for e in site.events()] == ["closed", "open"]


def test_a_rehearsal_looks_as_far_back_as_monitoring_does(con):
    """A change seen in January and again in March, under cloud in between, is confirmed."""
    site = Site(con, needed=2)
    days = ["2025-01-01", *(f"2025-02-{d:02d}" for d in range(1, 13)), "2025-03-01"]
    for day in days:
        clear = day in (days[0], days[-1])
        site.see(day, site.scene((HERE, 5.0)) if clear else site.scene(hidden=[HERE]))
    assert con.execute("SELECT reason FROM alert ORDER BY id DESC").fetchone()[0] == "confirmed"
    only, = _rehearse(site)
    assert only.event.confidence == "confirmed" and len(only.told) == 2


def test_months_of_cloud_never_close_an_event(con):
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    for month in range(2, 8):
        site.see(f"2025-{month:02d}-01", site.scene(hidden=[np.s_[:, :]]))
    assert site.events()[0]["state"] == "open"


def test_an_image_that_arrives_late_joins_the_event_it_belongs_to(con):
    """Tiles are sometimes published days after a newer one was already scored."""
    site = Site(con, needed=2)
    site.see("2025-01-11", site.scene((HERE, 5.0)))
    assert site.see("2025-01-06", site.scene((HERE, 5.0))) == [("confirmed", "confirmed")]
    assert len(site.events()) == 1
    assert site.events()[0]["opened_at"].startswith("2025-01-06")
    # and one from before it began says nothing about it at all
    site.see("2025-01-01", site.scene())
    assert con.execute("SELECT COUNT(*) n FROM sighting").fetchone()["n"] == 2


def test_an_event_keeps_its_worst_severity_and_explains_it_with_the_numbers_of_that_day(con):
    """The explanation stands beside the size of the change. It must not quote an older one
    while the severity is the same, nor today's when today is less severe."""
    site = Site(con, needed=2)
    small, large = np.s_[10:30, 10:30], np.s_[10:50, 10:50]     # 11.1% and 44.4%: both high
    site.see("2026-06-01", site.scene((small, 5.0)))
    site.see("2026-06-02", site.scene((large, 5.0)))
    assert site.last[0].severity == "high" and "44.4%" in site.last[0].severity_basis
    site.see("2026-06-03", site.scene((large, 4.0)))
    assert "44.4%" in site.last[0].severity_basis and site.last[0].confidence == "confirmed"
    site.see("2026-06-04", site.scene((np.s_[10:16, 10:20], 5.0)))          # 1.7%: low
    assert site.last[0].severity == "high" and "44.4%" in site.last[0].severity_basis


def test_what_one_image_claimed_does_not_make_the_confirmed_part_severe(con):
    """One wet image marks the whole site. A single block of it was really destroyed."""
    site = Site(con, needed=2)
    everywhere, block = (np.s_[:, :], 5.0), (np.s_[10:16, 10:20], 5.0)
    assert site.see("2025-01-01", site.scene(everywhere)) == [("opened", "provisional")]
    assert site.last[0].severity == "high"
    assert site.see("2025-01-13", site.scene(block)) == [("confirmed", "confirmed")]
    assert site.last[0].severity == "low" and "1.7%" in site.last[0].severity_basis


def test_the_shadow_beside_a_clearing_does_not_stick_to_it(con):
    """A small clearing is confirmed. One image shows ten times as much, and the next one the
    clearing again. It is as large and as severe as it was."""
    site = Site(con, needed=2)
    small, shadow = (np.s_[10:14, 10:14], 5.0), (np.s_[10:50, 16:30], 5.0)
    site.see("2025-01-01", site.scene(small))
    site.see("2025-01-06", site.scene(small))
    assert site.see("2025-01-11", site.scene(small, shadow)) == [("grew", "provisional")]
    first = alerting.alerts(con, 1)[0]
    assert (first["reason"], first["severity"]) == ("grew,stronger", "high")
    assert alerting.certainty(con, first)["label"] == "growth not confirmed yet"
    # A cloud says nothing about it, a clear look does.
    site.see("2025-01-16", site.scene(hidden=[np.s_[:, :]]))
    assert alerting.alerts(con, 1)[0]["id"] == first["id"]
    assert site.see("2025-01-21", site.scene(small)) == []
    assert site.last[0].severity == "low"
    first = alerting.alerts(con, 1)[0]
    assert (first["reason"], first["changed_area_m2"]) == ("confirmed", 1600)
    assert alerting.certainty(con, first)["label"] == "confirmed"


def test_growth_that_is_still_there_goes_on_speaking_for_the_event(con):
    site = Site(con, needed=3)
    small, large = (np.s_[10:14, 10:14], 5.0), (np.s_[10:50, 16:30], 5.0)
    for day in ("2025-01-01", "2025-01-06", "2025-01-11"):
        site.see(day, site.scene(small))
    assert site.see("2025-01-16", site.scene(small, large)) == [("grew", "provisional")]
    assert site.see("2025-01-21", site.scene(small, large)) == []
    first = alerting.alerts(con, 1)[0]
    assert (first["reason"], first["severity"]) == ("grew,stronger", "high")
    assert site.see("2025-01-26", site.scene(small, large)) == [("confirmed", "confirmed")]
    first = alerting.alerts(con, 1)[0]
    assert (first["reason"], first["severity"]) == ("confirmed,stronger", "high")


def test_what_one_image_adds_does_not_make_a_confirmed_change_more_severe(con):
    """Less than a doubling, so it waits for a second look, and so does what it means for
    the severity."""
    site = Site(con, needed=2)
    known, more = (np.s_[10:20, 10:30], 5.0), (np.s_[10:20, 34:53], 5.0)   # 5.6% and 5.3%
    site.see("2025-01-01", site.scene(known))
    assert site.see("2025-01-06", site.scene(known)) == [("confirmed", "confirmed")]
    assert site.see("2025-01-11", site.scene(known, more)) == []
    assert site.last[0].severity == "medium"
    assert site.see("2025-01-16", site.scene(known, more)) == [("grew", "confirmed")]
    assert site.last[0].severity == "high" and "10.8%" in site.last[0].severity_basis


# --- the same rules, played over stored scores -----------------------------------------

def _rehearse(site, threshold=None, needed=None):
    """What the scores this site has seen would have led to with other settings."""
    level = float(alerting.strength(threshold or site.threshold, site.polarity))
    leave = alerting.exit_level(threshold or site.threshold, site.exit_ratio, site.polarity)
    bars = {"level": level, "exit_at": float(alerting.strength(leave, site.polarity)),
            "smallest": alerting.min_pixels(site.mmu, 100.0)}
    return alerting.rehearse(
        ((at, {"power": site.scores[at], "side": site.orbit_of[at], **bars})
         for at in sorted(site.scores)),
        alerting.history(site.con, site.methodology, "9999"), needed=needed or site.needed,
        polarity=site.polarity, transform=GRID, watched_m2=AOI_M2, **site.orbits)


@pytest.mark.parametrize("seed", range(16))
def test_a_rehearsal_finds_exactly_what_monitoring_reported(con, seed):
    """Both apply the same rules, one to live images and one to stored scores. If they ever
    differ, the settings page promises something that monitoring does not do."""
    rng = np.random.default_rng(seed)
    orbits = [64, 137, 35][:1 + seed % 3] if seed >= 8 else []
    site = Site(con, needed=1 + seed % 3, orbits=bool(orbits))
    # Four places, far enough apart to be four events. Each comes, grows, shifts about,
    # fades and goes, and then comes back after its event is over.
    corners = [(4, 4), (4, 40), (40, 4), (40, 40)]
    starts, lasts = rng.integers(0, 6, 4), rng.integers(3, 12, 4)
    day = datetime(2025, 1, 1, 10, tzinfo=timezone.utc)
    for n in range(45):
        there = []
        for (y, x), start, last in zip(corners, starts, lasts):
            age = int(n - start) % 26
            if n >= start and age < last:
                size, shift = 5 + min(5, age // 2), int(rng.choice([0, 0, 6]))
                there.append((np.s_[y:y + size, x + shift:x + shift + size],
                              rng.choice([5.0, 5.0, 8.0, 2.5, 0.0])))
        cloud = [np.s_[:, 30:]] if rng.random() < 0.2 else []
        if orbits and rng.random() < 0.04:                      # frost
            there.append((np.s_[:, :], 4.0))
        site.see(f"{day:%Y-%m-%dT%H:%M:%SZ}", site.scene(*there, hidden=cloud),
                 orbit=orbits[n % len(orbits)] if orbits else None)
        day += timedelta(days=5) if not orbits else timedelta(hours=int(rng.choice([12, 96])))
    found = _rehearse(site)
    alerts = con.execute("SELECT incident_id, sensed_at, confidence FROM alert").fetchall()
    assert len(found) == len(site.events()) > (1 if orbits else 4)
    assert sum(r.event.confidence == "confirmed" for r in found) == len(
        {a["incident_id"] for a in alerts if a["confidence"] == "confirmed"})
    assert sorted(at for r in found for at in r.told) == sorted(a["sensed_at"] for a in alerts)


def test_a_rehearsal_shows_what_other_settings_would_have_done(con):
    site = Site(con, needed=2)
    for n in range(4):
        site.see(f"2025-01-{1 + 5 * n:02d}", site.scene((HERE, 4.0), (THERE, 9.0)))
    before = con.total_changes
    assert [r.event.confidence for r in _rehearse(site)] == ["confirmed"] * 2
    only, = _rehearse(site, threshold=6.0)
    assert only.event.ground[THERE].all() and not only.event.ground[HERE].any()
    assert only.told == ["2025-01-01T10:30:00Z", "2025-01-06T10:30:00Z"]
    assert {r.event.confidence for r in _rehearse(site, needed=5)} == {"provisional"}
    assert con.total_changes == before, "a rehearsal writes nothing"


# --- rule 6: severity ------------------------------------------------------------------

@pytest.mark.parametrize("polarity,strong,weak", [(HIGHER, 9.0, 1.0), (LOWER, 1e-9, 0.5)])
def test_severity_ranks_the_strongest_change_highest(polarity, strong, weak):
    past = [{"score": weak, "area_m2": 100.0}] * 20
    level, why = alerting.severity(strong, 50.0, AOI_M2, past, polarity)
    assert level == "high" and why.startswith("Stronger than anything new on the 20 images")
    past = [{"score": strong, "area_m2": 100.0}] * 20
    level, why = alerting.severity(weak, 50.0, AOI_M2, past, polarity)
    assert level == "low" and why.startswith("Neither stronger nor larger than what was new")


def test_severity_without_history_is_judged_by_size_and_says_so():
    level, why = alerting.severity(4.0, AOI_M2 * 0.2, AOI_M2, [], HIGHER)
    assert level == "high" and "no image from before" in why and "20.0%" in why
    level, why = alerting.severity(4.0, AOI_M2 * 0.0001, AOI_M2, [], HIGHER)
    assert level == "low" and why.endswith("less than 0.1% of the ground that is watched.")


def test_the_reason_for_a_severity_says_when_it_speaks_of_the_confirmed_part_only(con):
    """The alert said "199 hectares (22.2% of the site)" and below it "21.0% of the ground that is
    watched". Both were right."""
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-06", site.scene((HERE, 5.0), (np.s_[10:20, 20:30], 5.0)))
    first, second = con.execute("SELECT * FROM alert ORDER BY id").fetchall()
    assert first["severity_basis"].count("confirmed part") == 0
    assert second["confidence"] == "confirmed"
    assert "size alone decides: its confirmed part is" in second["severity_basis"]


# --- re-scoring -----------------------------------------------------------------------

def test_rescoring_a_history_changes_nothing_when_the_settings_are_the_same(con):
    site = Site(con, needed=2)
    days = [("2025-01-01", 5.0), ("2025-01-06", 5.0), ("2025-01-11", 0.0)]
    first = [site.see(d, site.scene((HERE, v))) for d, v in days]
    con.execute("UPDATE incident SET user_status='true', user_note='logging road'")
    alerting.mark_told(con, site.events()[0]["id"], "email", db.now())
    again = [site.see(d, site.scene((HERE, v)), kind="reanalysis") for d, v in days]
    assert again == first
    live = con.execute(f"SELECT * FROM alert WHERE {db.live_alert()}").fetchall()
    assert len(live) == 2 and {a["user_status"] for a in live} == {"true"}
    event = site.events()[-1]
    assert (event["user_status"], event["user_note"]) == ("true", "logging road")
    # Nobody is told again about what they know, and re-scoring is not news either.
    con.execute("UPDATE incident SET user_status='new'")
    assert _told(con, event["id"], db.now()) == ("nothing new since the last message", False)


def _again(site, days):
    """Score these dates again, as ``reanalyse`` does it."""
    for day, score in days:
        site.see(day, score, kind="reanalysis")
    site.con.execute("UPDATE incident SET state='superseded' WHERE NOT EXISTS (SELECT 1 FROM"
                     f" alert WHERE incident_id=incident.id AND {db.live_alert()})")
    return site.events()[-1]


def test_a_verdict_survives_what_was_there_when_it_was_given(con):
    """The clearing had grown before somebody judged it. Scoring those images again finds the
    growth again, and that is no reason to ask again."""
    site = Site(con)
    days = [("2025-01-01", site.scene((HERE, 5.0))),
            ("2025-01-06", site.scene((np.s_[10:20, 10:40], 5.0)))]
    for day in days:
        site.see(*day)
    alerting.decide(con, [_alerts(con)[-1]], "false", "Planned felling")
    event = _again(site, days)
    assert (event["user_status"], event["user_note"]) == ("false", "Planned felling")
    # What came after the verdict asks again, then as now.
    con.execute("UPDATE incident SET decided_at='2025-01-03T00:00:00+00:00'")
    assert _again(site, days)["user_status"] == "new"


def test_a_note_without_a_verdict_survives_too(con):
    site = Site(con)
    days = [("2025-01-01", site.scene((HERE, 5.0)))]
    site.see(*days[0])
    first = con.execute("SELECT uuid FROM alert").fetchone()["uuid"]
    alerting.decide(con, [first], note="Asked the forester on Monday")
    assert site.events()[0]["decided_at"] is None, "a note is not a decision"
    event = _again(site, days)
    assert (event["user_status"], event["user_note"]) == ("new", "Asked the forester on Monday")


def test_the_last_word_on_an_event_is_the_one_that_carries_over(con):
    site = Site(con)
    days = [("2025-01-01", site.scene((HERE, 5.0)))]
    site.see(*days[0])
    for verdict in ("false", "true"):
        newest = con.execute("SELECT uuid FROM alert ORDER BY id DESC").fetchone()["uuid"]
        alerting.decide(con, [newest], verdict)
        assert _again(site, days)["user_status"] == verdict


def test_what_waits_to_be_told_is_told_about_the_event_that_takes_its_place(con):
    """The mail server is down, and meanwhile somebody changes a setting and has the past
    scored again. The event that was to be told does not exist any more."""
    site = Site(con)
    days = [("2025-01-01", site.scene((HERE, 5.0)))]
    site.see(*days[0])
    old = site.events()[0]["id"]
    notify.queue(con, site.project, [old], attempt=2)
    new = _again(site, days)["id"]
    assert notify.awaited(con, site.project) == {old, new}
    assert _told(con, old, db.now()) == ("replaced by a newer result", False)
    assert _told(con, new, db.now()) == ("opened", True)


def test_growth_that_waits_to_be_told_is_not_lost_when_the_past_is_scored_again(con):
    """Told on Monday, grown on Tuesday, and the next message may go out on Wednesday."""
    site = Site(con)
    days = [("2025-01-01", site.scene((HERE, 5.0))),
            ("2025-01-06", site.scene((np.s_[10:20, 10:40], 5.0)))]
    site.see(*days[0])
    assert _told(con, 1, "2025-01-01T11:00:00+00:00") == ("opened", True)
    site.see(*days[1])
    new = _again(site, days)["id"]
    assert _told(con, new, "2025-01-01T12:00:00+00:00")[0] == "too soon after the last message"
    assert _told(con, new, "2025-01-06T12:00:00+00:00") == ("grew", True)
    # Everything is known now, however often it is scored.
    assert _told(con, _again(site, days)["id"], db.now())[0] == "nothing new since the last message"


def test_history_counts_each_date_once_however_often_it_was_scored(con):
    site = Site(con)
    for _ in range(3):
        site.see("2025-01-01", site.scene((HERE, 2.0)), kind="reanalysis")
    assert len(alerting.history(con, site.methodology, "2025-02-01")) == 1


def test_history_leaves_out_what_an_earlier_version_measured_on_another_scale(con):
    """With version 2.1 nothing but the start-up had changed, and the severity of a change was
    judged by its size alone once more, beside a hundred dates to compare it with."""
    site, now = Site(con), types.SimpleNamespace(id="d", version="1.2")
    for n in range(1, 6):
        site.see(f"2025-01-0{n}", site.scene((HERE, 2.0)))
    con.execute("UPDATE run SET detector_version='0.9' WHERE sensed_at<'2025-01-03'")
    con.execute("UPDATE run SET detector_version='1.1' WHERE sensed_at LIKE '2025-01-03%'")
    known = alerting.history(con, site.methodology, "2025-02-01", now)
    assert [h["at"][:10] for h in known] == ["2025-01-03", "2025-01-04", "2025-01-05"]
    assert len(alerting.history(con, site.methodology, "2025-02-01")) == 5


# --- rule 5: telling someone --------------------------------------------------------------

def _told(con, incident, now, channel="email"):
    d = alerting.worth_telling(con, incident, channel, now)
    if d["alert"]:
        alerting.mark_told(con, incident, channel, now)
    return d["reason"], bool(d["alert"])


def test_one_message_per_thing_worth_knowing(con):
    site = Site(con, needed=2)
    now = datetime.now(timezone.utc)
    later = lambda h: (now + timedelta(hours=h)).isoformat(timespec="seconds")
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    event = site.events()[0]["id"]
    assert _told(con, event, later(0)) == ("opened", True)
    assert _told(con, event, later(1)) == ("nothing new since the last message", False)
    site.see("2025-01-06", site.scene((HERE, 5.0)))
    d = alerting.worth_telling(con, event, "email", later(2))
    assert d["alert"] is None and d["retry_at"] == later(24), "wait out the cooldown"
    assert _told(con, event, later(25)) == ("confirmed", True)


def test_a_channel_that_was_down_catches_up_without_the_others_repeating(con):
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    event = site.events()[0]["id"]
    assert _told(con, event, db.now(), "email") == ("opened", True)
    assert _told(con, event, db.now(), "slack") == ("opened", True)
    assert _told(con, event, db.now(), "email")[1] is False


def test_what_is_sent_is_the_alert_that_carries_the_news(con):
    """A corner of a clearing is seen beside a cloud. Then an older image comes in, on which
    all of it can be seen. The corner has been sent already."""
    site = Site(con, needed=2)
    now = datetime.now(timezone.utc)
    for n in range(3):
        at = (now + timedelta(days=n)).isoformat()
        if n == 0:
            site.see("2025-01-01", site.scene((HERE, 5.0)))
        elif n == 1:
            assert site.see("2025-01-11", site.scene((HERE, 5.0), hidden=[np.s_[10:17, :]])) \
                == [("confirmed", "confirmed")]
        else:
            assert site.see("2025-01-06", site.scene((HERE, 5.0))) == \
                [("confirmed", "confirmed")]
        news = alerting.worth_telling(con, 1, "email", at)
        alerting.mark_told(con, 1, "email", at)
    assert news["reason"] == "confirmed" and news["alert"]["changed_area_m2"] == 10_000
    assert alerting.worth_telling(con, 1, "slack", at)["reason"] == "opened"


def test_growth_nobody_was_told_about_is_called_growth_when_it_is_confirmed(con):
    """At first sight it was too small to mention."""
    site = Site(con, needed=2, mmu=300)
    small, more = (np.s_[10:13, 10:13], 5.0), (np.s_[10:13, 16:20], 5.0)
    site.see("2025-01-01", site.scene(small))
    site.see("2025-01-06", site.scene(small))
    now = datetime.now(timezone.utc)
    assert _told(con, 1, now.isoformat()) == ("opened", True)
    later = (now + timedelta(days=2)).isoformat()
    assert site.see("2025-01-11", site.scene(small, more)) == [("grew", "provisional")]
    assert _told(con, 1, later) == ("nothing new since the last message", False)
    assert site.see("2025-01-16", site.scene(small, more)) == [("confirmed", "confirmed")]
    assert _told(con, 1, later) == ("grew", True)
    assert _told(con, 1, (now + timedelta(days=9)).isoformat())[1] is False


def test_a_reviewed_event_stays_quiet_until_it_grows(con):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    event = site.events()[0]["id"]
    con.execute("UPDATE incident SET user_status='acknowledged'")
    site.see("2025-01-06", site.scene((HERE, 5.0)))
    assert _told(con, event, db.now()) == ("already reviewed", False)
    site.see("2025-01-11", site.scene((np.s_[10:20, 10:40], 5.0)))
    assert site.events()[0]["user_status"] == "new"
    assert _told(con, event, db.now())[1]


@pytest.fixture
def setting(monkeypatch):
    def to(name, value):
        monkeypatch.setenv(f"SNITCH_ALERTS__{name.upper()}", value)
        config.config.cache_clear()
    yield to
    monkeypatch.undo()
    config.config.cache_clear()


def test_the_reader_decides_how_much_they_want_to_hear(con, setting):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    event = site.events()[0]["id"]
    con.execute("UPDATE alert SET severity='medium'")
    setting("notify_first_sighting", "never")
    assert _told(con, event, db.now()) == ("not confirmed yet", False)
    setting("notify_first_sighting", "low")
    setting("notify_min_severity", "high")
    assert _told(con, event, db.now()) == ("below the high severity you asked for", False)
    setting("notify_min_severity", "medium")
    assert _told(con, event, db.now()) == ("opened", True)


def test_a_small_change_seen_once_waits_for_a_second_look(con):
    """About half of the small ones are gone on the next image. A large one is worth being
    told about twice."""
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    event = site.events()[0]["id"]
    con.execute("UPDATE alert SET severity='low'")
    assert _told(con, event, db.now()) == ("not confirmed yet", False)
    con.execute("UPDATE alert SET severity='high'")
    assert alerting.worth_telling(con, event, "email", db.now())["reason"] == "opened"
    con.execute("UPDATE alert SET severity='low'")
    site.see("2025-01-06", site.scene((HERE, 5.0)))
    con.execute("UPDATE alert SET severity='low'")
    assert _told(con, event, db.now()) == ("opened", True), "confirmed, and never mentioned"


def test_not_sure_yet_means_ask_me_again_when_you_know_more(con):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    first = con.execute("SELECT uuid FROM alert").fetchone()["uuid"]
    assert alerting.decide(con, [first], "unclear", "could be shade") == (1, [])
    assert site.events()[0]["decided_at"]
    site.see("2025-01-06", site.scene((HERE, 5.0)))
    event = site.events()[0]
    assert (event["user_status"], event["user_note"]) == ("new", "could be shade")


@pytest.mark.parametrize("verdict,after", [("false", "new"), ("true", "true"),
                                           ("acknowledged", "acknowledged")])
def test_a_false_alarm_that_another_image_confirms_is_asked_about_once_more(con, verdict, after):
    """Whoever judged it had one image to go by, and rain can look like rubble. That it was
    real, on the other hand, is not news to somebody who knows it."""
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    alerting.decide(con, _alerts(con), verdict)
    site.see("2025-01-06", site.scene((HERE, 5.0)))
    assert site.events()[0]["user_status"] == after
    alerting.decide(con, _alerts(con), verdict)
    for day in ("2025-01-11", "2025-01-16", "2025-01-21"):
        site.see(day, site.scene((HERE, 5.0)))
    assert site.events()[0]["user_status"] == verdict, "but only once"


# --- a verdict from a page that has been open for a while ------------------------

BIGGER = np.s_[10:20, 10:40]


def _alerts(con) -> list[str]:
    return [r["uuid"] for r in con.execute("SELECT uuid FROM alert ORDER BY id")]


def test_a_verdict_does_not_cover_growth_that_the_reader_has_not_seen(con):
    """The list was opened in the evening, the clearing doubled over night, and in the morning
    somebody presses "False alarm" on what the list still shows."""
    site = Site(con)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-06", site.scene((BIGGER, 5.0)))
    old, new = _alerts(con)
    for verdict in ("false", "true", "unclear"):
        assert alerting.decide(con, [old], verdict) == (0, [old])
        assert site.events()[0]["user_status"] == "new"
    # Taking a verdict back, and a note, hide nothing.
    assert alerting.decide(con, [old], "new") == (1, [])
    assert alerting.decide(con, [old], note="Ask the forester") == (1, [])
    # Whoever names the newest alert has seen it, whatever else they name.
    assert alerting.decide(con, [old, new], "false") == (1, [])
    event = site.events()[0]
    assert (event["user_status"], event["user_note"]) == ("false", "Ask the forester")


def test_a_confirmation_makes_a_list_old_unless_the_change_was_known_to_be_real(con):
    site = Site(con, needed=2)
    site.see("2025-01-01", site.scene((HERE, 5.0)))
    site.see("2025-01-06", site.scene((HERE, 5.0)))
    first, confirmed = _alerts(con)
    for verdict in ("unclear", "false"):
        assert alerting.decide(con, [first], verdict) == (0, [first]), "there is more to see now"
    assert alerting.decide(con, [first], "true") == (1, [])
    assert site.events()[0]["user_status"] == "true"
    assert alerting.decide(con, [confirmed], "false") == (1, [])


def test_a_verdict_on_what_the_page_shows_always_counts(con):
    """One image showed twice the size, and the next one did not. The page shows the event as
    it is, by an alert that is not the newest, and nobody could ever decide it."""
    site = Site(con, needed=2)
    for day, where in (("01-01", HERE), ("01-06", HERE), ("01-11", BIGGER), ("01-16", HERE)):
        site.see(f"2025-{day}", site.scene((where, 5.0)))
    shown = con.execute("SELECT id, uuid FROM alert ORDER BY " + alerting.speaks_first()
                        ).fetchone()
    newest = con.execute("SELECT id, reason FROM alert ORDER BY id DESC").fetchone()
    assert shown["id"] < newest["id"] and "grew" in newest["reason"]
    assert alerting.decide(con, [shown["uuid"]], "false") == (1, [])
    assert site.events()[0]["user_status"] == "false"


def test_a_verdict_reaches_the_event_that_took_the_place_of_the_one_on_the_page(con):
    """The list is from before the past was scored again."""
    site = Site(con)
    days = [("2025-01-01", site.scene((HERE, 5.0)))]
    site.see(*days[0])
    old, = _alerts(con)
    _again(site, days)
    for verdict in ("false", "true"):               # and changing one's mind works as well
        assert alerting.decide(con, [old], verdict, "Planned") == (1, [])
        now = site.events()[-1]
        assert (now["user_status"], now["user_note"]) == (verdict, "Planned")
        assert {r["user_status"] for r in con.execute("SELECT * FROM alert")} == {verdict}


def test_but_not_if_that_one_has_grown_since(con):
    site = Site(con)
    first = ("2025-01-01", site.scene((HERE, 5.0)))
    site.see(*first)
    old, = _alerts(con)
    _again(site, [first])
    site.see("2025-01-06", site.scene((BIGGER, 5.0)))
    assert alerting.decide(con, [old], "false") == (0, [old])
    assert site.events()[-1]["user_status"] == "new"
