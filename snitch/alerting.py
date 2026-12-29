"""From a scored date to "tell someone", in the order given in spec §10.

A threshold crossing is not an alert. What a person wants to know is that something
happened *at a place*, once, and then again only if there is more to say. So the unit here
is the event (an ``incident`` row): a place where the ground changed, in one patch or in
several close together. Every scored date is compared with the events already open, and
each of them was, on that date, one of

    seen     a patch above the threshold stands on its ground
    faint    below the threshold, but above the lower bar for calling it over
    hidden   too much of its ground was masked to say anything
    gone     its ground was visible and looked normal

An alert is raised when an event opens, is confirmed, grows by enough to matter or becomes
severe. Any other sighting is recorded and stays quiet.

Everything is scoped to one methodology: two of them measure different quantities on
different scales, and pooling them would make every comparison below meaningless."""
from __future__ import annotations
import json
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from functools import cached_property
from typing import Callable, Iterable

import numpy as np

from . import config, db, geo
from .explain import area, share_of

LOWER = "lower_is_more_change"
LEVELS = {"low": 0, "medium": 1, "high": 2}

#: Edges flicker by a pixel or two between dates: sub-pixel shifts, mixed pixels, haze.
#: Ground this close to a known event is that event, not news.
EDGE_PX = 2
#: Patches with less than this between them are one place: a clearing and the track that
#: leads to it, a building site and its yard.
PLACE_M = 250.0
#: More new places than this on one date are one widespread event. Nobody reads forty
#: alerts, and what happens everywhere at once usually has one cause.
MAX_PLACES = 8
#: An event has to grow by this share of what was reported before that is news again.
GROWTH = 0.10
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
    # Only around what is there: an event is a small spot on a large image.
    box = tuple(slice(max(int(at[0]) - pixels, 0), int(at[-1]) + pixels + 1)
                for at in (np.flatnonzero(mask.any(1)), np.flatnonzero(mask.any(0))))
    out = np.zeros_like(mask)
    out[box] = binary_dilation(mask[box], structure=np.ones((3, 3), bool),
                               iterations=pixels)
    return out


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
            "SELECT sensed_at, summary_json FROM run WHERE methodology_id=? AND"
            f" status='ok' AND sensed_at<? AND {db.live_run()}", (methodology_id, before)):
        s = json.loads(r["summary_json"] or "{}")
        # Results from before patch scores existed hold a single-pixel extreme, which is
        # not comparable with a patch.
        score = s.get("score_new", s.get("score_patch"))
        if score is not None:
            out.append({"at": r["sensed_at"], "score": score,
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
                       f"{share_of(area_m2, aoi_area_m2)} of the site.")
    weaker = sum(1 for h in past
                 if (h["score"] > score if polarity == LOWER else h["score"] < score))
    smaller = sum(1 for h in past if h["area_m2"] < area_m2)
    rank = max(weaker, smaller) / n
    level = "high" if rank >= 0.99 else "medium" if rank >= 0.90 else "low"
    word = "Stronger" if weaker >= smaller else "Larger"
    if rank == 0:
        return level, f"Neither stronger nor larger than on any of the {n} earlier dates here."
    if rank == 1:
        return level, f"{word} than anything on the {n} earlier dates at this site."
    return level, f"{word} than {int(rank * 100)}% of the {n} earlier dates at this site."


# --- events ----------------------------------------------------------------

@dataclass
class Event:
    """An open incident, as it stood just before the date being judged."""
    id: int
    ground: np.ndarray                      #: all that was reported for it
    settled: np.ndarray                     #: the part of that which was confirmed
    confidence: str
    severity: str
    severity_basis: str
    opened_at: str

    @cached_property
    def near(self) -> np.ndarray:
        """Its ground, and the edge around it that flickers from date to date."""
        return widen(self.ground)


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
        ground, settled = np.zeros(shape, bool), np.zeros(shape, bool)
        for a in rows:
            shown = geo.rasterise(json.loads(a["geometry_geojson"]), crs, transform, shape)
            ground |= shown
            if a["confidence"] == "confirmed":
                settled |= shown
        if not ground.any():
            continue
        # The latest of the worst: its explanation speaks of the change as it is now.
        worst = max(reversed(rows), key=lambda a: LEVELS.get(a["severity"], 0))
        out.append(Event(
            id=incident_id, ground=ground, settled=settled,
            opened_at=rows[0]["opened_at"],
            confidence=("confirmed" if any(a["confidence"] == "confirmed" for a in rows)
                        else "provisional"),
            severity=worst["severity"], severity_basis=worst["severity_basis"] or ""))
    return out


def stood(today: np.ndarray, level: float, exit_at: float, smallest: int,
          looks: Iterable[np.ndarray], enough: int) -> np.ndarray:
    """Rule 3. For each changed pixel of a date: on how many of the dates next to it, in a
    row, had that same ground changed? ``looks`` are their scores, nearest first; counting
    stops at ``enough``.

    It is the ground that has to be seen again. Two different patches of noise in the same
    corner of a site do not confirm each other. Only a date that looked at the ground and
    found it normal breaks the row; a cloudy date, or one where the change was still
    faintly there, says nothing either way."""
    count = np.zeros(today.shape, "int16")
    unbroken = today.copy()
    for power in looks:
        count[unbroken & widen(patches(power >= level, smallest)[0] > 0)] += 1
        unbroken &= widen(patches(power >= exit_at, smallest)[0] > 0) | ~np.isfinite(power)
        if not unbroken.any() or int(count.max()) >= enough:
            break
    return count


def _own(labels: np.ndarray, n: int, events: list[Event], near: list[np.ndarray],
         reach: int) -> np.ndarray:
    """Rule 4. The owner of each patch: a position in ``events``, or a number from
    ``len(events)`` up for a new place. Entry 0, the background, is -1.

    A patch belongs to the event it overlaps most, else to the nearest one in the same
    place, else it is somewhere new."""
    owner = np.full(n + 1, -1)
    if n and events:
        overlap = np.stack([np.bincount(labels[g], minlength=n + 1) for g in near])
        owner = np.where(overlap.max(axis=0) > 0, overlap.argmax(axis=0), -1)
        owner[0] = -1
    free = [j for j in range(1, n + 1) if owner[j] < 0]
    if not free:
        return owner

    from scipy.ndimage import distance_transform_edt, label
    cell = max(1, reach // 8)               # distances need no finer detail than this

    def coarse(mask):
        out = np.zeros(tuple(-(-size // cell) for size in mask.shape), bool)
        ys, xs = np.nonzero(mask)
        out[ys // cell, xs // cell] = True
        return out
    grounds = [coarse(e.ground) for e in events]
    changed = np.any([coarse(labels), *grounds], axis=0)
    # Two things are in one place when the land within half the reach of each touches.
    place, _ = label(distance_transform_edt(~changed) * cell <= reach / 2,
                     structure=np.ones((3, 3)))
    ys, xs = np.nonzero(labels)
    patch, ys, xs = labels[ys, xs], ys // cell, xs // cell
    place_of = np.zeros(n + 1, int)
    place_of[patch] = place[ys, xs]
    distance = np.full((len(events) + 1, n + 1), np.inf)
    for i, ground in enumerate(grounds):
        np.minimum.at(distance[i], patch, distance_transform_edt(~ground)[ys, xs])
        distance[i, ~np.isin(place_of, np.unique(place[ground]))] = np.inf
    new: dict[int, int] = {}
    for j in free:
        if np.isfinite(distance[:, j]).any():
            owner[j] = distance[:, j].argmin()
        else:
            owner[j] = len(events) + new.setdefault(place_of[j], len(new))
    if len(new) > MAX_PLACES:
        owner[owner >= len(events)] = len(events)
    return owner


def judge(events: list[Event], sensed_at: str, *, power: np.ndarray, level: float,
          exit_at: float, smallest: int, transform, needed: int, aoi_area_m2: float,
          past: list[dict], polarity: str,
          confirms: Callable[[np.ndarray], bool | None] = lambda mask: None,
          before: Iterable[np.ndarray] = (), after: Iterable[np.ndarray] = ()
          ) -> list[Sighting]:
    """Compare one scored date with the open events (rules 1 to 4 and 6). Stores nothing.

    ``power``, ``level`` and ``exit_at`` run upwards towards more change; see
    :func:`strength`. So do ``before`` and ``after``, the scores of the neighbouring dates,
    nearest first; there is something after this date only when its image came late.
    ``confirms`` lets a method decide confirmation by its own published rule for a given
    footprint; None leaves it to counting dates."""
    px = geo.pixel_area_m2(transform)
    labels, sizes = patches(power >= level, smallest)
    n = len(sizes)
    faint = patches(power >= exit_at, smallest)[0] > 0 if events else None
    near = [e.near for e in events]
    owner = _own(labels, n, events, near, max(1, round(PLACE_M / px ** 0.5)))
    of_pixel = owner[labels]
    dates = np.zeros(power.shape, "int16")
    if n:
        today = labels > 0
        dates[today] = 1
        if needed > 1:
            dates += stood(today, level, exit_at, smallest, before, needed - 1)
            dates += stood(today, level, exit_at, smallest, after, needed - 1)

    out = []
    for i in range(max(len(events), int(owner.max()) + 1)):
        event, mine = events[i] if i < len(events) else None, of_pixel == i
        if not mine.any():
            # A date from before the event began cannot say that it is over.
            if event is not None and event.opened_at <= sensed_at:
                out.append(_not_seen(event, near[i], labels > 0, faint, power, px))
            continue
        s = Sighting("seen", event, mask=mine,
                     areas=[float(size) * px for size, o in zip(sizes, owner[1:])
                            if o == i],
                     streak=int(dates[mine].max()))
        best = patch_score(np.where(mine, power, -np.inf), smallest)
        s.score = in_units(best, polarity)
        s.severity, s.severity_basis = severity(s.score, s.area_m2, aoi_area_m2, past,
                                                polarity)
        own_rule = confirms(mine)
        firm = (mine if own_rule else np.zeros_like(mine) if own_rule is False
                else mine & (dates >= needed))
        _news(s, firm, near[i] if event else None, smallest, px)
        out.append(s)
    return out


def _news(s: Sighting, firm: np.ndarray, reported: np.ndarray | None, smallest: int,
          px: float) -> None:
    """What is there to tell about an event that was seen? ``firm`` is the ground that has
    been changed for long enough, ``reported`` what people already know about."""
    event = s.event
    if event is None:
        s.new_area_m2, s.reasons = s.area_m2, ["opened"]
        s.confidence = "confirmed" if int(firm.sum()) >= smallest else "provisional"
        return

    def matters(ground, known, share) -> bool:
        return int(ground.sum()) >= max(smallest, share * int(known.sum()))
    fresh = patches(s.mask & ~reported, smallest)[0] > 0
    settling = patches(firm & ~widen(event.settled), smallest)[0] > 0
    s.new_area_m2 = float(fresh.sum()) * px
    s.confidence = event.confidence
    if matters(fresh, event.ground, 1.0) and int((fresh & firm).sum()) < fresh.sum() / 2:
        # Seen only once, but at least as large as everything known so far. That does not
        # wait for a second look because a small thing nearby was known already.
        s.reasons, s.confidence = ["grew"], "provisional"
    elif matters(settling, event.settled, GROWTH):
        grew = matters(fresh, event.ground, GROWTH)
        if event.confidence != "confirmed" or not grew:
            s.reasons.append("confirmed")
        if grew:
            s.reasons.append("grew")
        s.confidence = "confirmed"
    was = LEVELS.get(event.severity, 0)
    if LEVELS[s.severity] < was:            # an event keeps the worst it has been
        s.severity, s.severity_basis = event.severity, event.severity_basis
    elif LEVELS[s.severity] > was and s.severity == "high":
        s.reasons.append("stronger")


def _not_seen(event: Event, near: np.ndarray, kept: np.ndarray, faint: np.ndarray,
              power: np.ndarray, px: float) -> Sighting:
    """An open event with no patch of its own on this date: why not?"""
    if (kept & near).any():                 # its patch now belongs to a larger event
        return Sighting("seen", event, areas=[float((kept & near).sum()) * px])
    if (faint & near).any():
        return Sighting("faint", event, areas=[float((faint & near).sum()) * px])
    visible = float(np.isfinite(power[event.ground]).mean())
    return Sighting("hidden" if visible < MIN_VISIBLE else "gone", event)


def _over(sensed_at: str, last: str | None, gone: int, confirmed: bool,
          needed: int) -> bool:
    """Has the ground of an event looked normal for long enough? ``gone`` is on how many
    dates in a row.

    One that was never confirmed has less to lose: as many normal dates in a row as it
    would have taken to confirm it, and it was nothing, or it is over."""
    days = float(config.get("alerts.cooldown_days", 45))
    return bool(last) and _dt(sensed_at) - _dt(last) >= timedelta(days=days) or (
        not confirmed and gone >= max(2, needed))


@dataclass
class Rehearsed:
    """An event as it would have been."""
    event: Event
    last: str
    #: The dates on which there would have been something to tell.
    told: list[str] = field(default_factory=list)
    gone: int = 0


def rehearse(dates: Iterable[tuple[str, dict]], past: list[dict], *, needed: int,
             **rules) -> list[Rehearsed]:
    """What would have been reported on these dates, oldest first: the same rules played
    over scores that exist already, with nothing stored and nobody told. ``dates`` pairs
    each date with what :func:`judge` has to know about it."""
    found: list[Rehearsed] = []
    going: dict[int, Rehearsed] = {}
    before: deque = deque(maxlen=needed + 5)
    for at, date in dates:
        for s in judge([r.event for r in going.values()], at, before=before, needed=needed,
                       past=[h for h in past if h["at"] < at], **date, **rules):
            if s.event is None:
                blank = np.zeros_like(s.mask)
                r = Rehearsed(Event(len(found), blank, blank, s.confidence, s.severity,
                                    s.severity_basis, opened_at=at), last=at)
                found.append(r)
                going[r.event.id] = r
            else:
                r = going[s.event.id]
            if s.reasons:
                e, firm = r.event, s.confidence == "confirmed"
                r.told.append(at)
                r.event = replace(
                    e, ground=e.ground | s.mask, settled=e.settled | s.mask if firm else
                    e.settled, confidence="confirmed" if firm else e.confidence,
                    severity=s.severity, severity_basis=s.severity_basis)
            if s.state in ("seen", "faint"):
                r.last, r.gone = at, 0
            elif s.state == "gone":
                r.gone += 1
                if _over(at, r.last, r.gone, r.event.confidence == "confirmed", needed):
                    del going[r.event.id]
        before.appendleft(date["power"])
    return found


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
        known = " and is now confirmed" if "confirmed" in s.reasons else ""
        once = ("" if s.confidence == "confirmed" else
                " The new part has been seen once so far.")
        return f"This event has grown{known}: {area(s.new_area_m2)} of it are new.{once}"
    if "confirmed" in s.reasons:
        return (f"Seen on {s.streak} clear dates in a row, so this change is now confirmed."
                if s.streak > 1 else "This change is now confirmed.")
    if "stronger" in s.reasons:
        return "This event is now more severe than before."
    if s.confidence == "provisional":
        return ("First sighting. It stays provisional until "
                + (f"{needed} clear dates in a row show it." if needed > 1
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
           sightings: list[Sighting], drafts: dict[int, Draft], needed: int = 1,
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
        record(con, run_id, incident_id, s, sensed_at, polarity, needed)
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
            " i.decided_at, i.told_json FROM alert a"
            " JOIN incident i ON i.id=a.incident_id WHERE i.methodology_id=? AND i.id!=?"
            " AND (i.user_status!='new' OR i.told_json!='{}')",
            (methodology_id, incident_id)):
        gap = abs((_dt(r["sensed_at"]) - at).total_seconds()) / 86400
        if gap <= days and (best is None or gap < best[0]) and \
                geo.overlaps(json.loads(r["geometry_geojson"]), geometry):
            best = (gap, r)
    if best:
        r = best[1]
        con.execute("UPDATE incident SET user_status=?, user_note=?, decided_at=?,"
                    " told_json=? WHERE id=?",
                    (r["user_status"], r["user_note"], r["decided_at"], r["told_json"],
                     incident_id))


def record(con, run_id: int, incident_id: int, s: Sighting, sensed_at: str,
           polarity: str, needed: int = 1) -> None:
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
        if _over(sensed_at, last_seen(con, incident_id),
                 _gone_in_a_row(con, incident_id, sensed_at),
                 s.event.confidence == "confirmed", needed):
            con.execute("UPDATE incident SET state='closed', closed_at=? WHERE id=?",
                        (sensed_at, incident_id))


def _gone_in_a_row(con, incident_id: int, sensed_at: str) -> int:
    n = 0
    for r in con.execute(
            "SELECT s.state FROM sighting s JOIN run ON run.id=s.run_id WHERE"
            f" s.incident_id=? AND run.sensed_at<=? AND {db.live_run()}"
            " ORDER BY run.sensed_at DESC", (incident_id, sensed_at)):
        if r["state"] == "gone":
            n += 1
        elif r["state"] != "hidden":
            break
    return n


def last_seen(con, incident_id: int) -> str | None:
    return con.execute(
        "SELECT MAX(run.sensed_at) t FROM sighting s JOIN run ON run.id=s.run_id"
        " WHERE s.incident_id=? AND s.state IN ('seen','faint')"
        f" AND {db.live_run()}", (incident_id,)).fetchone()["t"]


def status_for_new_alert(con, incident_id: int, s: Sighting) -> str:
    """A verdict covers the ground it was given for. New ground needs a new look, and so
    does a confirmation of what somebody was not sure about; anything else about an event
    already judged stays judged."""
    verdict = con.execute("SELECT user_status FROM incident WHERE id=?",
                          (incident_id,)).fetchone()["user_status"]
    if "grew" in s.reasons or verdict == "unclear" and "confirmed" in s.reasons:
        con.execute("UPDATE incident SET user_status='new' WHERE id=?", (incident_id,))
        return "new"
    return verdict


VERDICTS = ("new", "acknowledged", "true", "false", "unclear")


def decide(con, uuids: list[str], verdict: str | None = None,
           note: str | None = None) -> int:
    """What somebody says about an alert they say about its event, so every alert of that
    event carries it. Returns how many events that were."""
    said = {**({"user_status": verdict} if verdict is not None else {}),
            **({"user_note": note.strip() or None} if note is not None else {})}
    if not said or not uuids:
        return 0
    marks = ",".join("?" * len(uuids))
    rows = con.execute(f"SELECT DISTINCT COALESCE(-incident_id, id) k, incident_id, id FROM"
                       f" alert WHERE uuid IN ({marks}) GROUP BY k", uuids).fetchall()
    sets, values = ",".join(f"{k}=?" for k in said), tuple(said.values())
    with db.transaction(con):
        for r in rows:
            if r["incident_id"] is None:        # from before alerts were grouped
                con.execute(f"UPDATE alert SET {sets} WHERE id=?", (*values, r["id"]))
                continue
            con.execute(f"UPDATE incident SET {sets}, decided_at=? WHERE id=?",
                        (*values, None if verdict == "new" else db.now(),
                         r["incident_id"]))
            con.execute(f"UPDATE alert SET {sets} WHERE incident_id=?",
                        (*values, r["incident_id"]))
    return len(rows)


# --- telling someone -------------------------------------------------------

def tell_at_first_sight(severity: str) -> bool:
    """Small changes seen once vanish again about as often as not. Large or unusual ones are
    worth a message before a second image confirms them."""
    bar = LEVELS.get(config.get("alerts.notify_first_sighting", "medium"))
    return bar is not None and LEVELS.get(severity, 0) >= bar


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
    alerts = [a for a in alerts
              if a["confidence"] == "confirmed" or tell_at_first_sight(a["severity"])]
    if not alerts:
        return {**no, "reason": "seen once, waiting for confirmation"}
    level = max((a["severity"] for a in alerts), key=lambda x: LEVELS.get(x, 0))
    floor = config.get("alerts.notify_min_severity", "low")
    if LEVELS.get(level, 0) < LEVELS.get(floor, 0):
        return {**no, "reason": f"below the {floor} severity you asked for"}

    told = json.loads(event["told_json"]).get(channel)
    if told is None:
        return {"alert": alerts[-1], "retry_at": None, "reason": "opened"}
    # Re-scoring writes the old dates down again; that is not the event growing.
    news = {r for a in alerts if a["id"] > told["alert"] and a["kind"] == "forward"
            for r in a["reason"].split(",")}
    if told["confidence"] != "confirmed" and \
            any(a["confidence"] == "confirmed" for a in alerts):
        why = "confirmed"
    elif "grew" in news:
        why = "grew"
    elif "confirmed" in news:
        why = "confirmed"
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
