"""Changes to the satellites themselves, and what they mean for what was learned."""
import json

import pytest

from snitch import adapters, pipeline, status
from snitch.constellation import fault, last_change, spans_event
from snitch.recipes import REGISTRY as RECIPES

RADAR = RECIPES["site_activity_radar"]


@pytest.mark.parametrize("start, end, since", [
    ("2024-12-28", "2025-12-28", None),
    ("2025-05-01", "2026-05-01", "2026-04-17"),         # the third satellite came
    ("2025-06-25", "2026-06-25", "2026-06-23"),         # one had been away for two weeks
    ("2025-12-28", "2026-12-28", "2026-07-01"),
    ("2026-05-20", "2026-06-05", None),                 # what is left out changes nothing
    ("2026-07-02", "2027-07-02", None)])
def test_what_has_changed_and_since_when(start, end, since):
    crossed = spans_event(start, end, "S1")
    assert bool(crossed) == bool(since)
    if since:
        assert last_change(crossed, end)[0] == since
    assert not spans_event(start, end, "S2")


def test_the_notice_names_the_last_change_and_when_learning_again_helps(client, records):
    """It named the first of four, from April, so somebody who followed its advice in the
    following spring would have learned from both kinds of images again."""
    site = records.site(recipe="site_activity_radar")
    pipeline._report_learned(records.con, site, RADAR, 40, 20, ("2025-12-28", "2026-12-28"))
    found, = status.problems(records.con)
    assert "the last on 2026-07-01: Final S1C/S1D configuration." in found["message"]
    assert found["remedy"].startswith("Learn again after 2027-07-02")
    assert len(json.loads(records.con.execute("SELECT detail_json d FROM diagnostic").fetchone()
                          ["d"])["events"]) == 4
    pipeline._report_learned(records.con, site, RADAR, 40, 20, ("2026-07-02", "2027-07-02"))
    assert not status.problems(records.con)


@pytest.mark.parametrize("name, taken, wrong", [
    ("S1D_IW_GRDH_1SDV", "2026-05-29T16:03:12+00:00", False),
    ("S1D_IW_GRDH_1SDV", "2026-05-29T17:15:00+00:00", True),
    ("S1D_IW_GRDH_1SDV", "2026-06-01T16:19:29.123456Z", True),
    ("S1D_IW_GRDH_1SDV", "2026-06-01T21:45:32+00:00", False),
    ("S1C_IW_GRDH_1SDV", "2026-05-31T10:00:00+00:00", False),
    ("S2B_MSIL2A", "2026-05-31T10:00:00+00:00", False)])
def test_the_days_on_which_the_clock_of_sentinel_1d_was_wrong(name, taken, wrong):
    scene = adapters.scene_ref({"id": name, "properties": {"datetime": taken}}, "planetary")
    assert bool(fault(scene)) == wrong
    if wrong:
        assert "1.2 km away" in fault(scene)["description"]
