"""Constellation status awareness (spec §4.4). The JSON file is user-editable."""
import json, os

PATH = os.environ.get("SNITCH_CONSTELLATION_EVENTS",
                      os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "constellation_events.json"))


def events(sensor: str | None = None) -> list[dict]:
    doc = json.load(open(PATH))
    return [e for e in doc["events"] if sensor is None or e["sensor"] == sensor]


def spans_event(start: str, end: str, sensor: str | None = None) -> list[dict]:
    """Events that divide [start, end]: something about the satellites was different at
    one end of the period than at the other. A period that lies wholly before, after or
    inside an event was measured one way throughout. Empty list means no caveat."""
    s, e = start[:10], end[:10]
    return [ev for ev in events(sensor)
            if s < ev["start"] <= e or s <= ev["end"] < e]


def last_change(crossed: list[dict], end: str) -> tuple[str, str]:
    """The day since which nothing has changed any more, of events that divide a period up to
    ``end``, and what changed then."""
    return max((ev["end"] if ev["end"] < end[:10] else ev["start"], ev["title"])
               for ev in crossed)
