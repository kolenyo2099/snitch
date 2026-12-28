"""From a scored date to "tell someone", in the order given in spec §10.

A threshold crossing is not an alert. What a person wants to know is that something
happened *at a place*, once, and then again only if there is more to say. So the unit here
is the event (an ``incident`` row): a piece of ground that changed. Every scored date is
compared with the events already open, and each of them was, on that date, one of

    seen     a patch above the threshold stands on its ground
    faint    below the threshold, but above the lower bar for calling it over
    hidden   too much of its ground was masked to say anything
    gone     its ground was visible and looked normal

An alert is raised when an event opens, is confirmed, covers new ground or becomes more
severe. Any other sighting is recorded and stays quiet.

Everything is scoped to one methodology: two of them measure different quantities on
different scales, and pooling them would make every comparison below meaningless."""
from __future__ import annotations
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

import numpy as np

from . import config, db, geo

LOWER = "lower_is_more_change"
LEVELS = {"low": 0, "medium": 1, "high": 2}

#: Edges flicker by a pixel or two between dates: sub-pixel shifts, mixed pixels, haze.
#: Ground this close to a known event is that event, not news.
EDGE_PX = 2
#: Below this share of visible ground, an event that was not seen was not looked at.
MIN_VISIBLE = 0.5
#: Fewer earlier dates than this say nothing about what is unusual.
MIN_HISTORY = 10


# --- one scored raster -----------------------------------------------------

def strength(values, polarity: str):
    """Scores turned so that larger always means more change. For a probability of "no
    change" that is its negative; unscored pixels are the weakest possible."""
    a = np.asarray(values, dtype="float64")
    return np.where(np.isfinite(a), -a if polarity == LOWER else a, -np.inf)


def in_units(power: float | None, polarity: str) -> float | None:
    """Back from :func:`strength` to the method's own units."""
    if power is None:
        return None
    return -power if polarity == LOWER else power


def min_pixels(mmu_m2: float, pixel_area_m2: float) -> int:
    return max(1, int(np.ceil(mmu_m2 / pixel_area_m2 - 1e-9)))


def patches(crossing: np.ndarray, smallest: int) -> tuple[np.ndarray, np.ndarray]:
    """Rule 1. Connected patches of at least ``smallest`` pixels, as a label image (0 is
    background) and the pixel count of each label, largest first."""
    from scipy import ndimage
    labels, n = ndimage.label(crossing)
    if not n:
        return labels, np.array([], int)
    sizes = np.bincount(labels.ravel(), minlength=n + 1)
    sizes[0] = 0
    order = np.argsort(-sizes, kind="stable")
    order = order[sizes[order] >= smallest]
    renumber = np.zeros(n + 1, dtype=labels.dtype)
    renumber[order] = np.arange(1, len(order) + 1)
    return renumber[labels], sizes[order]


def patch_score(power: np.ndarray, smallest: int) -> float | None:
    """The highest level at which a patch big enough to matter still stands.

    This is the number a date is judged by. The most extreme single pixel is not: one
    glinting roof would outrank a hectare of cleared forest, and a chart of it would cross
    the threshold on dates that raised nothing. A date alerts exactly when this value is
    past the threshold, because a patch that stands at one level stands at every lower
    one. None when the scored ground is too fragmented to hold a patch at all."""
    from scipy import ndimage
    scored = np.isfinite(power)
    if int(scored.sum()) < smallest:
        return None
    rows, cols = np.flatnonzero(scored.any(1)), np.flatnonzero(scored.any(0))
    power = power[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]
    ordered = np.sort(power[np.isfinite(power)])

    def stands(level: float) -> bool:
        labels, n = ndimage.label(power >= level)
        return bool(n) and int(np.bincount(labels.ravel())[1:].max()) >= smallest

    if not stands(ordered[0]):
        return None
    lo, hi = 0, ordered.size - smallest      # a patch of k needs k values this high
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if stands(ordered[mid]):
            lo = mid
        else:
            hi = mid - 1
    return float(ordered[lo])


def widen(mask: np.ndarray, pixels: int = EDGE_PX) -> np.ndarray:
    from scipy.ndimage import binary_dilation
    if not mask.any():
        return mask
    return binary_dilation(mask, structure=np.ones((3, 3), bool), iterations=pixels)


def exit_level(threshold: float, ratio: float, polarity: str) -> float:
    """Rule 2. The bar for staying in an event is lower than the bar for opening one."""
    ratio = min(max(float(ratio), 1e-6), 1.0)
    return threshold / ratio if polarity == LOWER else threshold * ratio


# --- history and severity --------------------------------------------------

def history(con, methodology_id: int, before: str) -> list[dict]:
    """What earlier dates at this site looked like: the ``score`` and ``area_m2`` of the
    change that was new on each of them.

    New, because a clearing stays cleared. If every later date counted the same clearing
    again, the next one would look ordinary beside it."""
    out = []
    for r in con.execute(
            "SELECT summary_json FROM run WHERE methodology_id=? AND status='ok'"
            f" AND sensed_at<? AND {db.live_run()}", (methodology_id, before)):
        s = json.loads(r["summary_json"] or "{}")
        # Results from before patch scores existed hold a single-pixel extreme, which is
        # not comparable with a patch.
        score = s.get("score_new", s.get("score_patch"))
        if score is not None:
            out.append({"score": score,
                        "area_m2": s.get("new_area_m2", s.get("changed_area_m2")) or 0.0})
    return out


def severity(score: float, area_m2: float, aoi_area_m2: float, past: list[dict],
             polarity: str) -> tuple[str, str]:
    """Rule 6. How unusual this is *for this site*, by strength or by size, whichever is
    more unusual, and a sentence saying what it was compared with."""
    n = len(past)
    if n < MIN_HISTORY:
        share = area_m2 / aoi_area_m2 if aoi_area_m2 else 0.0
        level = "high" if share >= 0.10 else "medium" if share >= 0.02 else "low"
        dates = "no earlier dates" if not n else f"only {n} earlier date{'s' * (n > 1)}"
        return level, (f"With {dates} to compare with, this is judged by size alone: "
                       f"{share:.1%} of the area.")
    weaker = sum(1 for h in past
                 if (h["score"] > score if polarity == LOWER else h["score"] < score))
    smaller = sum(1 for h in past if h["area_m2"] < area_m2)
    rank = max(weaker, smaller) / n
    level = "high" if rank >= 0.99 else "medium" if rank >= 0.90 else "low"
    word = "Stronger" if weaker >= smaller else "Larger"
    if rank == 1:
        return level, f"{word} than anything on the {n} earlier dates at this site."
    return level, f"{word} than {int(rank * 100)}% of the {n} earlier dates at this site."


# --- events ----------------------------------------------------------------

@dataclass
class Event:
    """An open incident, as it stood just before the date being judged."""
    id: int
    ground: np.ndarray
    confidence: str
    severity: str
    severity_basis: str
    opened_at: str


@dataclass
class Sighting:
    state: str                              # seen, faint, hidden, gone
    event: Event | None = None              # None: this date opens a new one
    mask: np.ndarray | None = None
    areas: list[float] = field(default_factory=list)
    score: float | None = None
    new_area_m2: float = 0.0
    confidence: str = "provisional"
    severity: str = "low"
    severity_basis: str = ""
    streak: int = 0
    #: What there is to tell: opened, confirmed, grew, stronger. Empty means nothing new.
    reasons: list[str] = field(default_factory=list)

    @property
    def area_m2(self) -> float:
        return float(sum(self.areas))


def open_events(con, methodology_id: int, sensed_at: str, crs: str, transform,
                shape: tuple, late: bool = False) -> list[Event]:
    """Events this date could belong to, each with the ground already reported for it.

    Only what was known *before* this date counts, and only results that have not been
    replaced since. That is what makes re-scoring a whole history come out the same as
    having used the new settings all along.

    ``late`` is for live monitoring, where an image can be published after a newer one was
    already scored. What the newer one reported is then known too, or the same clearing
    would be announced twice."""
    known = "" if late else " AND a.sensed_at<:at"
    alerts: dict[int, list] = {}
    for a in con.execute(
            "SELECT a.incident_id, a.geometry_geojson, a.confidence, a.severity,"
            " a.severity_basis, i.opened_at FROM alert a"
            " JOIN incident i ON i.id=a.incident_id"
            " WHERE i.methodology_id=:m AND (i.closed_at IS NULL OR i.closed_at>:at)"
            f"{known} AND {db.live_alert('a')} ORDER BY a.sensed_at, a.id",
            {"m": methodology_id, "at": sensed_at}):
        alerts.setdefault(a["incident_id"], []).append(a)
    out = []
    for incident_id, rows in alerts.items():
        ground = np.zeros(shape, bool)
        for a in rows:
            ground |= geo.rasterise(json.loads(a["geometry_geojson"]), crs, transform, shape)
        if not ground.any():
            continue
        worst = max(rows, key=lambda a: LEVELS.get(a["severity"], 0))
        out.append(Event(
            id=incident_id, ground=ground, opened_at=rows[0]["opened_at"],
            confidence=("confirmed" if any(a["confidence"] == "confirmed" for a in rows)
                        else "provisional"),
            severity=worst["severity"], severity_basis=worst["severity_basis"] or ""))
    return out


def streak(con, methodology_id: int, incident_id: int, at: str,
           late: bool = False) -> int:
    """Rule 3. On how many dates in a row around this one was the event seen, not counting
    this one? Later dates are only asked about when the image arrived ``late``.

    Only a date that looked at the ground and found it normal breaks the row. A cloudy
    date, or one where the change was still faintly there, says nothing either way."""
    n = 0
    for side, order in (("<", "DESC"), (">", "ASC")) if late else (("<", "DESC"),):
        for r in con.execute(
                "SELECT s.state FROM sighting s JOIN run ON run.id=s.run_id"
                " WHERE s.incident_id=? AND run.methodology_id=? AND run.status='ok'"
                f" AND run.sensed_at{side}? AND {db.live_run()}"
                f" ORDER BY run.sensed_at {order}", (incident_id, methodology_id, at)):
            if r["state"] == "seen":
                n += 1
            elif r["state"] == "gone":
                break
    return n


def judge(con, methodology_id: int, sensed_at: str, *, power: np.ndarray,
          level: float, exit_at: float, smallest: int, crs: str, transform,
          needed: int, aoi_area_m2: float, past: list[dict], polarity: str,
          confirms: Callable[[np.ndarray], bool | None] = lambda mask: None,
          late: bool = False) -> list[Sighting]:
    """Compare one scored date with the open events (rules 1 to 4 and 6). Reads only.

    ``power``, ``level`` and ``exit_at`` run upwards towards more change; see
    :func:`strength`. ``confirms`` lets a method decide confirmation by its own published
    rule for a given footprint; None leaves it to counting dates."""
    px = geo.pixel_area_m2(transform)
    events = open_events(con, methodology_id, sensed_at, crs, transform, power.shape, late)
    labels, sizes = patches(power >= level, smallest)
    faint = patches(power >= exit_at, smallest)[0] > 0 if events else None
    near = [widen(e.ground) for e in events]

    # Each patch belongs to the event it overlaps most; the rest are new, and are one new
    # event together, because they were discovered together.
    n = len(sizes)
    owner = np.full(n + 1, -1)
    if n and events:
        overlap = np.stack([np.bincount(labels[g], minlength=n + 1) for g in near])
        owner = np.where(overlap.max(axis=0) > 0, overlap.argmax(axis=0), -1)
    owner[0] = -2                           # background
    of_pixel = owner[labels]

    out = []
    for i, event in enumerate([*events, None]):
        me = i if event else -1
        mine = of_pixel == me
        if not mine.any():
            # A date from before the event began cannot say that it is over.
            if event is not None and event.opened_at <= sensed_at:
                out.append(_not_seen(event, near[i], labels > 0, faint, power, px))
            continue
        s = Sighting("seen", event, mask=mine,
                     areas=[float(size) * px for size, o in zip(sizes, owner[1:])
                            if o == me])
        best = patch_score(np.where(mine, power, -np.inf), smallest)
        s.score = in_units(best, polarity)
        s.severity, s.severity_basis = severity(s.score, s.area_m2, aoi_area_m2, past,
                                                polarity)
        s.streak = 1 + (streak(con, methodology_id, event.id, sensed_at, late)
                        if event else 0)
        own_rule = confirms(mine)
        confirmed = (event is not None and event.confidence == "confirmed") or (
            own_rule if own_rule is not None else s.streak >= needed)
        s.confidence = "confirmed" if confirmed else "provisional"
        if event is None:
            s.new_area_m2, s.reasons = s.area_m2, ["opened"]
        else:
            s.new_area_m2 = float(patches(mine & ~near[i], smallest)[1].sum()) * px
            if confirmed and event.confidence != "confirmed":
                s.reasons.append("confirmed")
            if s.new_area_m2:
                s.reasons.append("grew")
            if LEVELS[s.severity] > LEVELS.get(event.severity, 0):
                s.reasons.append("stronger")
            else:                           # an event keeps the worst it has been
                s.severity, s.severity_basis = event.severity, event.severity_basis
        out.append(s)
    return out


def _not_seen(event: Event, near: np.ndarray, kept: np.ndarray, faint: np.ndarray,
              power: np.ndarray, px: float) -> Sighting:
    """An open event with no patch of its own on this date: why not?"""
    if (kept & near).any():                 # its patch now belongs to a larger event
        return Sighting("seen", event, areas=[float((kept & near).sum()) * px])
    if (faint & near).any():
        return Sighting("faint", event, areas=[float((faint & near).sum()) * px])
    visible = float(np.isfinite(power[event.ground]).mean())
    return Sighting("hidden" if visible < MIN_VISIBLE else "gone", event)


def quiet_reason(sightings: list[Sighting], any_crossing: bool) -> str | None:
    """Why this date raised nothing. None if it did raise something."""
    if any(s.reasons for s in sightings):
        return None
    seen = [s for s in sightings if s.state == "seen"]
    if seen:
        waiting = any(s.mask is not None and s.confidence == "provisional" for s in seen)
        return "awaiting_confirmation" if waiting else "continuing"
    if any(s.state == "faint" for s in sightings):
        return "hysteresis"
    return "below_mmu" if any_crossing else "below_threshold"


def lead(s: Sighting, needed: int) -> str | None:
    """The opening line of an alert: what is new about this event."""
    if "grew" in s.reasons:
        from .explain import area
        known = " and is now confirmed" if "confirmed" in s.reasons else ""
        return (f"This event has grown{known}: {area(s.new_area_m2)} changed since it was "
                "last reported.")
    if "confirmed" in s.reasons:
        return (f"Seen on {s.streak} usable dates in a row, so this change is now confirmed."
                if s.streak > 1 else "This change is now confirmed.")
    if "stronger" in s.reasons:
        return "This event is now more severe than when it was last reported."
    if s.confidence == "provisional":
        return ("First sighting. It stays provisional until "
                + (f"{needed} usable dates in a row show it." if needed > 1
                   else "a later date supports it."))
    return None


# --- writing ---------------------------------------------------------------

@dataclass
class Draft:
    """The slow parts of an alert, prepared before anything is written."""
    geometry: dict
    text: str
    direction: dict | None = None
    chips: dict = field(default_factory=dict)
    llm: str | None = None
    caveats: list[str] = field(default_factory=list)


def commit(con, run_id: int, *, project_id: int, methodology_id: int, sensed_at: str,
           polarity: str, threshold: float, aoi_area_m2: float, title: str,
           sightings: list[Sighting], drafts: dict[int, Draft],
           inherit: bool = False) -> list[dict]:
    """Write what this date showed. ``drafts`` holds one entry for each sighting that has
    something to tell, by its position. Call it in the transaction that stores the run."""
    raised = []
    for i, s in enumerate(sightings):
        incident_id = s.event.id if s.event else open_event(
            con, project_id, methodology_id, s, drafts[i].geometry, sensed_at, title,
            inherit)
        if s.reasons:
            d, uuid = drafts[i], db.new_uuid()
            con.execute(
                "INSERT INTO alert(uuid,project_id,methodology_id,run_id,incident_id,"
                "raised_at,sensed_at,severity,severity_basis,confidence,reason,score,"
                "threshold,changed_area_m2,new_area_m2,changed_fraction,n_components,"
                "largest_component_m2,geometry_geojson,direction_json,explanation_text,"
                "explanation_llm,before_chip_id,after_chip_id,overlay_chip_id,"
                "caveats_json,user_status)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (uuid, project_id, methodology_id, run_id, incident_id, db.now(),
                 sensed_at, s.severity, s.severity_basis, s.confidence,
                 ",".join(s.reasons), s.score, threshold, s.area_m2, s.new_area_m2,
                 s.area_m2 / aoi_area_m2, len(s.areas), max(s.areas),
                 json.dumps(d.geometry), json.dumps(d.direction), d.text, d.llm,
                 d.chips.get("before"), d.chips.get("after"), d.chips.get("overlay"),
                 json.dumps(d.caveats), status_for_new_alert(con, incident_id, s)))
            raised.append({"alert": uuid, "incident_id": incident_id,
                           "severity": s.severity, "confidence": s.confidence,
                           "reason": s.reasons[0]})
        record(con, run_id, incident_id, s, sensed_at, polarity)
    return raised


def open_event(con, project_id: int, methodology_id: int, s: Sighting, geometry: dict,
               sensed_at: str, title: str, inherit: bool = False) -> int:
    """Rule 4: a change on ground no open event covers starts a new one."""
    incident_id = con.execute(
        "INSERT INTO incident(uuid,project_id,methodology_id,opened_at,state,peak_score,"
        "cumulative_area_m2,title) VALUES (?,?,?,?,'open',?,?,?)",
        (db.new_uuid(), project_id, methodology_id, sensed_at, s.score, s.area_m2,
         title)).lastrowid
    if inherit:
        _inherit(con, incident_id, methodology_id, geometry, sensed_at)
    return incident_id


def _inherit(con, incident_id: int, methodology_id: int, geometry: dict,
             sensed_at: str) -> None:
    """Re-scoring rebuilds events from scratch. What a person already said about this
    ground at this time, and what they were already told, carries over."""
    days = float(config.get("alerts.cooldown_days", 45))
    at = _dt(sensed_at)
    best = None
    for r in con.execute(
            "SELECT a.geometry_geojson, a.sensed_at, i.id, i.user_status, i.user_note,"
            " i.told_json FROM alert a"
            " JOIN incident i ON i.id=a.incident_id WHERE i.methodology_id=? AND i.id!=?"
            " AND (i.user_status!='new' OR i.told_json!='{}')",
            (methodology_id, incident_id)):
        gap = abs((_dt(r["sensed_at"]) - at).total_seconds()) / 86400
        if gap <= days and (best is None or gap < best[0]) and \
                geo.overlaps(json.loads(r["geometry_geojson"]), geometry):
            best = (gap, r)
    if best:
        r = best[1]
        con.execute("UPDATE incident SET user_status=?, user_note=?, told_json=?"
                    " WHERE id=?",
                    (r["user_status"], r["user_note"], r["told_json"], incident_id))


def record(con, run_id: int, incident_id: int, s: Sighting, sensed_at: str,
           polarity: str) -> None:
    """Note what this date showed at the event's place, and close the event if its ground
    has now looked normal for long enough."""
    con.execute("INSERT OR REPLACE INTO sighting(incident_id,run_id,state,area_m2,score)"
                " VALUES (?,?,?,?,?)", (incident_id, run_id, s.state, s.area_m2, s.score))
    if s.state == "seen" and s.score is not None:
        pick = "MIN" if polarity == LOWER else "MAX"
        con.execute(f"UPDATE incident SET peak_score={pick}(peak_score,?),"
                    " cumulative_area_m2=MAX(cumulative_area_m2,?),"
                    " opened_at=MIN(opened_at,?) WHERE id=?",
                    (s.score, s.area_m2, sensed_at, incident_id))
    elif s.state == "gone":
        last = last_seen(con, incident_id)
        days = float(config.get("alerts.cooldown_days", 45))
        if last and _dt(sensed_at) - _dt(last) >= timedelta(days=days):
            con.execute("UPDATE incident SET state='closed', closed_at=? WHERE id=?",
                        (sensed_at, incident_id))


def last_seen(con, incident_id: int) -> str | None:
    return con.execute(
        "SELECT MAX(run.sensed_at) t FROM sighting s JOIN run ON run.id=s.run_id"
        " WHERE s.incident_id=? AND s.state IN ('seen','faint')"
        f" AND {db.live_run()}", (incident_id,)).fetchone()["t"]


def status_for_new_alert(con, incident_id: int, s: Sighting) -> str:
    """A verdict covers the ground it was given for. New ground needs a new look; anything
    else about an event already judged stays judged."""
    if "grew" in s.reasons:
        con.execute("UPDATE incident SET user_status='new' WHERE id=?", (incident_id,))
        return "new"
    return con.execute("SELECT user_status FROM incident WHERE id=?",
                       (incident_id,)).fetchone()["user_status"]


# --- telling someone -------------------------------------------------------

def worth_telling(con, incident_id: int, channel: str, now_iso: str) -> dict:
    """Rule 5. Is there something about this event that this channel has not said yet?

    Decided from the state of the event when the message is about to go out, not from the
    alert that asked for it. After a week offline that is one message saying "confirmed",
    not four saying how it got there. Asked per channel, so that one that was down catches
    up without the others repeating themselves. Returns ``alert`` (the row to send) or
    None, ``reason``, and ``retry_at`` when the answer is "not yet"."""
    no = {"alert": None, "retry_at": None}
    event = con.execute("SELECT * FROM incident WHERE id=?", (incident_id,)).fetchone()
    alerts = con.execute(
        "SELECT alert.*, run.kind FROM alert JOIN run ON run.id=alert.run_id"
        f" WHERE incident_id=? AND {db.live_alert()} ORDER BY alert.sensed_at, alert.id",
        (incident_id,)).fetchall()
    if not event or not alerts:
        return {**no, "reason": "replaced by a newer result"}
    if event["user_status"] != "new":
        return {**no, "reason": "already reviewed"}
    level = max((a["severity"] for a in alerts), key=lambda x: LEVELS.get(x, 0))
    confirmed = any(a["confidence"] == "confirmed" for a in alerts)
    floor = config.get("alerts.notify_min_severity", "low")
    if LEVELS.get(level, 0) < LEVELS.get(floor, 0):
        return {**no, "reason": f"below the {floor} severity you asked for"}
    if not confirmed and not config.get("alerts.notify_provisional", True):
        return {**no, "reason": "not confirmed yet"}

    told = json.loads(event["told_json"]).get(channel)
    if told is None:
        return {"alert": alerts[-1], "retry_at": None, "reason": "opened"}
    if confirmed and told["confidence"] != "confirmed":
        why = "confirmed"
    elif any((a["new_area_m2"] or 0) > 0 and a["id"] > told["alert"]
             and a["kind"] == "forward" for a in alerts):
        # Re-scoring writes the old dates down again; that is not the event growing.
        why = "grew"
    elif LEVELS.get(level, 0) > LEVELS.get(told["severity"], 0):
        why = "stronger"
    else:
        return {**no, "reason": "nothing new since the last message"}
    due = _dt(told["at"]) + timedelta(
        hours=float(config.get("alerts.notification_cooldown_hours", 24)))
    if _dt(now_iso) < due:
        return {"alert": None, "retry_at": due.isoformat(timespec="seconds"),
                "reason": "too soon after the last message"}
    return {"alert": alerts[-1], "retry_at": None, "reason": why}


def mark_told(con, incident_id: int, channel: str, now_iso: str) -> None:
    alerts = con.execute("SELECT id, severity, confidence FROM alert WHERE incident_id=?"
                         f" AND {db.live_alert()}", (incident_id,)).fetchall()
    told = {"at": now_iso, "alert": max((a["id"] for a in alerts), default=0),
            "confidence": ("confirmed" if any(a["confidence"] == "confirmed"
                                              for a in alerts) else "provisional"),
            "severity": max((a["severity"] for a in alerts),
                            key=lambda x: LEVELS.get(x, 0), default="low")}
    con.execute("UPDATE incident SET told_json=json_set(told_json, ?, json(?)) WHERE id=?",
                (f"$.{channel}", json.dumps(told), incident_id))


def _dt(iso: str) -> datetime:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
