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
from typing import Callable, Collection, Iterable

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
#: On how many other images the ground of a change is looked for at most. The search ends
#: with the first that shows it, so this only counts where clouds hide it for months.
MAX_LOOKS = 40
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
            f" {db.judged_run()} AND sensed_at<? AND {db.live_run()}", (methodology_id, before)):
        s = json.loads(r["summary_json"] or "{}")
        # Results from before patch scores existed hold a single-pixel extreme, which is
        # not comparable with a patch.
        score = s.get("score_new", s.get("score_patch"))
        if score is not None:
            out.append({"at": r["sensed_at"], "score": score,
                        "area_m2": s.get("new_area_m2", s.get("changed_area_m2")) or 0.0})
    return out


def severity(score: float, area_m2: float, watched_m2: float, past: list[dict],
             polarity: str) -> tuple[str, str]:
    """Rule 6. How unusual this is *for this site*, by strength or by size, whichever is
    more unusual, and a sentence saying what it was compared with. ``past`` are the dates
    before the change began: compared with its own later dates, one that stays as it is
    would become more or less unusual all the time."""
    n = len(past)
    if n < MIN_HISTORY:
        share = area_m2 / watched_m2 if watched_m2 else 0.0
        level = "high" if share >= 0.10 else "medium" if share >= 0.02 else "low"
        images = f"only {n} image{'s' * (n > 1)}" if n else "no image"
        return level, (f"With {images} from before this change to compare with, size alone "
                       f"decides: {share_of(area_m2, watched_m2)} of the ground that is "
                       "watched.")
    weaker = sum(1 for h in past
                 if (h["score"] > score if polarity == LOWER else h["score"] < score))
    smaller = sum(1 for h in past if h["area_m2"] < area_m2)
    rank = max(weaker, smaller) / n
    level = "high" if rank >= 0.99 else "medium" if rank >= 0.90 else "low"
    word = "Stronger" if weaker >= smaller else "Larger"
    before = f"the {n} images from before this change"
    if rank == 0:
        return level, f"Neither stronger nor larger than what was new on any of {before}."
    if rank == 1:
        return level, f"{word} than anything new on {before}."
    return level, f"{word} than what was new on {int(rank * 100)}% of {before}."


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

    @cached_property
    def near_settled(self) -> np.ndarray:
        return widen(self.settled)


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
        # The latest of the worst: its explanation speaks of the change as it is now. What
        # one image claimed about a change that others confirmed does not stick to it.
        sure = [a for a in rows if a["confidence"] == "confirmed"]
        worst = max(reversed(sure or rows), key=lambda a: LEVELS.get(a["severity"], 0))
        out.append(Event(
            id=incident_id, ground=ground, settled=settled,
            opened_at=rows[0]["opened_at"],
            confidence="confirmed" if sure else "provisional",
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
    faintly there, says nothing either way. Each piece of ground looks back for itself: an
    old clearing that every date shows must not cut the search short for a new one that was
    under a cloud last time."""
    count = np.zeros(today.shape, "int16")
    open_question = today.copy()
    for power in looks:
        count[open_question & widen(patches(power >= level, smallest)[0] > 0)] += 1
        open_question &= (count < enough) & (
            widen(patches(power >= exit_at, smallest)[0] > 0) | ~np.isfinite(power))
        if not open_question.any():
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
          exit_at: float, smallest: int, transform, needed: int, watched_m2: float,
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
        own_rule = confirms(mine)
        firm = (mine if own_rule else np.zeros_like(mine) if own_rule is False
                else mine & (dates >= needed))
        _news(s, firm, smallest, px)

        def score_of(ground: np.ndarray) -> float:
            return in_units(patch_score(np.where(ground, power, -np.inf), smallest), polarity)
        s.score = score_of(mine)
        weighed, by = mine, s.score
        if event and s.confidence == "confirmed":
            # New ground that one image shows does not make a confirmed change worse yet.
            sure = patches(mine & (firm | event.near_settled), smallest)[0] > 0
            if sure.any() and int(sure.sum()) < int(mine.sum()):
                weighed, by = sure, score_of(sure)
        s.severity, s.severity_basis = severity(
            by, float(weighed.sum()) * px, watched_m2,
            [h for h in past if h["at"] < event.opened_at] if event else past, polarity)
        if event:
            _worst_so_far(s)
        out.append(s)
    return out


def _news(s: Sighting, firm: np.ndarray, smallest: int, px: float) -> None:
    """What is there to tell about an event that was seen? ``firm`` is the ground that has
    been changed for long enough."""
    event = s.event
    if event is None:
        s.new_area_m2, s.reasons = s.area_m2, ["opened"]
        s.confidence = "confirmed" if int(firm.sum()) >= smallest else "provisional"
        return

    def matters(ground, known, share) -> bool:
        return int(ground.sum()) >= max(smallest, share * int(known.sum()))
    fresh = patches(s.mask & ~event.near, smallest)[0] > 0
    settling = patches(firm & ~event.near_settled, smallest)[0] > 0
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


def _worst_so_far(s: Sighting) -> None:
    """An event keeps the worst it has been."""
    event, was = s.event, LEVELS.get(s.event.severity, 0)
    if LEVELS[s.severity] < was:
        s.severity, s.severity_basis = event.severity, event.severity_basis
        return
    # A step to the top is news, and so is one past a bar that kept this event from being
    # told so far.
    bars = ["high", config.get("alerts.notify_min_severity", "low")]
    if s.confidence != "confirmed":
        bars.append(config.get("alerts.notify_first_sighting", "medium"))
    if any(was < LEVELS.get(bar, 0) <= LEVELS[s.severity] for bar in bars):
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
    before: deque = deque(maxlen=MAX_LOOKS)         # as they were stored: half the size
    for at, date in dates:
        for s in judge([r.event for r in going.values()], at, needed=needed,
                       before=(power.astype("float64") for power in before),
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
                    e.settled, confidence="confirmed" if firm else e.confidence)
                if firm or e.confidence != "confirmed":
                    r.event.severity, r.event.severity_basis = s.severity, s.severity_basis
            if s.state in ("seen", "faint"):
                r.last, r.gone = at, 0
            elif s.state == "gone":
                r.gone += 1
                if _over(at, r.last, r.gone, r.event.confidence == "confirmed", needed):
                    del going[r.event.id]
        before.appendleft(date["power"].astype("float32"))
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
        return (f"Seen on {s.streak} clear images in a row, so this change is now confirmed."
                if s.streak > 1 else "This change is now confirmed.")
    if "stronger" in s.reasons:
        return "This event is now more severe than before."
    if s.confidence == "provisional":
        return f"First sighting. {_still_needed(needed)}"
    return None


def _still_needed(needed: int) -> str:
    return (f"It takes {needed} clear images in a row to confirm it." if needed > 1 else
            "A later image has to confirm it.")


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
           awaited: Collection[int] | None = None) -> list[dict]:
    """Write what this date showed. ``drafts`` holds one entry for each sighting that has
    something to tell, by its position. Call it in the transaction that stores the run.

    ``awaited`` is given when past images are scored again: the events somebody still has
    to be told about, so that those which take their place are not forgotten."""
    raised, replay = [], awaited is not None
    for i, s in enumerate(sightings):
        instead_of: list[int] = []
        if s.event:
            incident_id = s.event.id
        else:
            incident_id = open_event(con, project_id, methodology_id, s, sensed_at, title)
            if replay:
                instead_of = _inherit(con, incident_id, methodology_id, drafts[i].geometry,
                                      sensed_at, awaited)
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
                 json.dumps(d.caveats),
                 status_for_new_alert(con, incident_id, s, sensed_at, replay)))
            raised.append({"alert": uuid, "incident_id": incident_id,
                           "severity": s.severity, "confidence": s.confidence,
                           "reason": s.reasons[0], "instead_of": instead_of})
        record(con, run_id, incident_id, s, sensed_at, polarity, needed)
    return raised


def open_event(con, project_id: int, methodology_id: int, s: Sighting, sensed_at: str,
               title: str) -> int:
    """Rule 4: a change on ground no open event covers starts a new one."""
    return con.execute(
        "INSERT INTO incident(uuid,project_id,methodology_id,opened_at,state,peak_score,"
        "cumulative_area_m2,title) VALUES (?,?,?,?,'open',?,?,?)",
        (db.new_uuid(), project_id, methodology_id, sensed_at, s.score, s.area_m2,
         title)).lastrowid


def _inherit(con, incident_id: int, methodology_id: int, geometry: dict,
             sensed_at: str, awaited: Collection[int]) -> list[int]:
    """Re-scoring rebuilds events from scratch. What a person already said about this
    ground at this time, and what they were already told, carries over. Returns those of the
    events it takes the place of that somebody still has to be told about (``awaited``)."""
    days = float(config.get("alerts.cooldown_days", 45))
    at, before = _dt(sensed_at), []
    for r in con.execute(
            "SELECT a.geometry_geojson, a.sensed_at, i.* FROM alert a JOIN incident i"
            " ON i.id=a.incident_id WHERE i.methodology_id=? AND i.id!=? AND"
            " (i.user_status!='new' OR i.user_note IS NOT NULL OR i.told_json!='{}' OR"
            "  i.id IN (SELECT value FROM json_each(?)))",
            (methodology_id, incident_id, json.dumps(list(awaited)))):
        gap = abs((_dt(r["sensed_at"]) - at).total_seconds()) / 86400
        if gap <= days and geo.overlaps(json.loads(r["geometry_geojson"]), geometry):
            # One that had been replaced before says less than one that counted until now.
            before.append(((r["state"] == "superseded", gap, -r["id"]), r))
    if before:
        r = min(before, key=lambda x: x[0])[1]
        con.execute("UPDATE incident SET user_status=?, user_note=?, decided_at=?,"
                    " told_json=? WHERE id=?",
                    (r["user_status"], r["user_note"], r["decided_at"], r["told_json"],
                     incident_id))
    return sorted({r["id"] for _, r in before} & set(awaited))


def retire(con, methodology_id: int, began: str) -> None:
    """The end of scoring the past again: events nothing is left of have been replaced. What
    somebody said about one of them since that ``began`` came too late to be passed on, so
    now it is."""
    gone = ("NOT EXISTS (SELECT 1 FROM alert WHERE incident_id=incident.id AND"
            f" {db.live_alert()})")
    with db.transaction(con):
        for old in con.execute(
                "SELECT * FROM incident WHERE methodology_id=? AND state!='superseded' AND"
                f" decided_at>=? AND {gone} ORDER BY decided_at",
                (methodology_id, began)).fetchall():
            said = {k: old[k] for k in ("user_status", "user_note")}
            for new in _successors(con, old["id"], old["decided_at"]):
                _write(con, "incident", {**said, "decided_at": old["decided_at"]}, "id", new)
                _write(con, "alert", said, "incident_id", new)
        con.execute(f"UPDATE incident SET state='superseded' WHERE methodology_id=? AND {gone}",
                    (methodology_id,))


def _successors(con, old: int, decided_at: str) -> list[int]:
    """The events that cover the ground of this one, at its time, in its place, and that nobody
    has said anything about since."""
    days = float(config.get("alerts.cooldown_days", 45))
    shapes = [(_dt(r["sensed_at"]), json.loads(r["geometry_geojson"])) for r in con.execute(
        "SELECT sensed_at, geometry_geojson FROM alert WHERE incident_id=?", (old,))]
    return sorted({r["incident_id"] for r in con.execute(
        "SELECT alert.incident_id, alert.sensed_at, alert.geometry_geojson FROM alert"
        " JOIN incident i ON i.id=alert.incident_id WHERE i.id>?"
        " AND i.methodology_id=(SELECT methodology_id FROM incident WHERE id=?)"
        f" AND (i.decided_at IS NULL OR i.decided_at<=?) AND {db.live_alert()}",
        (old, old, decided_at))
        if any(abs(_dt(r["sensed_at"]) - at) <= timedelta(days=days)
               and geo.overlaps(json.loads(r["geometry_geojson"]), shape)
               for at, shape in shapes)})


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


def status_for_new_alert(con, incident_id: int, s: Sighting, sensed_at: str,
                         replay: bool = False) -> str:
    """A verdict covers the ground it was given for. New ground needs a new look, and so
    does a confirmation of what somebody was not sure about; anything else about an event
    already judged stays judged. So does what an old image shows when it is scored again:
    it was there when they made up their mind."""
    verdict, decided = con.execute("SELECT user_status, decided_at FROM incident WHERE id=?",
                                   (incident_id,)).fetchone()
    old_news = replay and (not decided or _dt(sensed_at) <= _dt(decided))
    if not old_news and _needs_a_new_look(s.reasons, verdict):
        con.execute("UPDATE incident SET user_status='new' WHERE id=?", (incident_id,))
        return "new"
    return verdict


def _needs_a_new_look(reasons: Collection[str], verdict: str) -> bool:
    return "grew" in reasons or verdict == "unclear" and "confirmed" in reasons


VERDICTS = ("new", "acknowledged", "true", "false", "unclear")


def decide(con, uuids: list[str], verdict: str | None = None,
           note: str | None = None) -> tuple[int, list[str]]:
    """What somebody says about an alert they say about its event, so every alert of that
    event carries it. If the past has been scored again since, the event that took its place
    carries it too. Returns how many events that were, and those of the alerts that are old
    news: their event was left alone, because it needs another look."""
    said = {**({"user_status": verdict} if verdict is not None else {}),
            **({"user_note": note.strip() or None} if note is not None else {})}
    if not said or not uuids:
        return 0, []
    marks, now = ",".join("?" * len(uuids)), db.now()
    rows = con.execute("SELECT COALESCE(-incident_id, id) k, incident_id, MAX(id) id, uuid,"
                       f" sensed_at FROM alert WHERE uuid IN ({marks}) GROUP BY k",
                       uuids).fetchall()
    when = {} if verdict is None else {"decided_at": None if verdict == "new" else now}
    old_news = []
    with db.transaction(con):
        for r in rows:
            if r["incident_id"] is None:        # from before alerts were grouped
                _write(con, "alert", said, "id", r["id"])
                continue
            speaks = con.execute(
                f"SELECT id FROM alert WHERE incident_id=? AND {db.live_alert()}"
                f" ORDER BY {speaks_first()} LIMIT 1", (r["incident_id"],)).fetchone()
            heirs = [] if speaks else _successors(con, r["incident_id"], now)
            if not (speaks and speaks["id"] <= r["id"]) and _unseen(con, r, heirs, verdict):
                old_news.append(r["uuid"])
                continue
            for event in (r["incident_id"], *heirs):
                _write(con, "incident", {**said, **when}, "id", event)
                _write(con, "alert", said, "incident_id", event)
    return len(rows) - len(old_news), old_news


def _write(con, table: str, values: dict, key: str, value) -> None:
    con.execute(f"UPDATE {table} SET {','.join(f'{k}=?' for k in values)} WHERE {key}=?",
                (*values.values(), value))


def _unseen(con, alert, heirs: list[int], verdict: str | None) -> bool:
    """Whether something came after this alert that a verdict on it does not cover. Somebody who
    has yesterday's list in front of them and presses "false alarm" does not know that the
    clearing has doubled over night, and nobody would tell them any more."""
    return verdict not in (None, "new") and any(
        _needs_a_new_look(r["reason"].split(","), verdict) for r in con.execute(
            f"SELECT reason FROM alert WHERE {db.live_alert()} AND (incident_id=? AND id>? OR"
            " incident_id IN (SELECT value FROM json_each(?)) AND sensed_at>?)",
            (alert["incident_id"], alert["id"], json.dumps(heirs), alert["sensed_at"])))


# --- the event as it stands now ----------------------------------------------

def speaks_first() -> str:
    """SQL that puts the alerts of an event in order: the first one stands for the event as
    it is now, with its size, its pictures and its severity.

    That is the newest, unless it rests on a single image and has been overtaken since: by
    another image that showed much less of it, or by one that came late and confirmed what
    was there. The shadow of a cloud beside a clearing doubles it for one image, and that
    must not be what is said about the clearing from then on."""
    return ("alert.confidence!='confirmed' AND (EXISTS (SELECT 1 FROM alert sure WHERE"
            " sure.incident_id=alert.incident_id AND sure.id>alert.id"
            f" AND sure.confidence='confirmed' AND {db.live_alert('sure')})"
            " OR EXISTS (SELECT 1 FROM sighting s JOIN run later ON later.id=s.run_id WHERE"
            " s.incident_id=alert.incident_id AND s.state!='hidden'"
            " AND later.sensed_at>alert.sensed_at AND COALESCE(s.area_m2, 0)"
            " < alert.changed_area_m2-COALESCE(alert.new_area_m2, 0)/2"
            f" AND {db.live_run('later')})),"
            " alert.sensed_at DESC, alert.id DESC")


def alerts(con, incident_id: int) -> list:
    """The alerts of an event that count, the one that stands for it first."""
    return con.execute(
        "SELECT alert.*, run.kind FROM alert JOIN run ON run.id=alert.run_id WHERE"
        f" alert.incident_id=? AND {db.live_alert()} ORDER BY {speaks_first()}",
        (incident_id,)).fetchall()


def certainty(con, alert) -> dict:
    """How sure it is that a change is real, as its event stands now: a few words, and a
    sentence about what that rests on. ``alert`` is the one that stands for the event."""
    r = con.execute(
        "SELECT (SELECT COUNT(*) FROM alert WHERE incident_id=:event AND"
        f" confidence='confirmed' AND {db.live_alert()}) sure,"
        " (SELECT COUNT(*) FROM sighting s JOIN run ON run.id=s.run_id WHERE"
        f" s.incident_id=:event AND s.state='seen' AND {db.live_run()}) seen,"
        " (SELECT params_json FROM project_methodology WHERE id=:method) params",
        {"event": alert["incident_id"], "method": alert["methodology_id"]}).fetchone()
    needed = int(json.loads(r["params"] or "{}").get("consecutive_confirmations") or 1)
    if alert["confidence"] == "confirmed":
        return {"label": "confirmed", "text": "Enough clear images in a row show it."
                if needed > 1 else "One clear image is enough for this method."}
    if r["sure"]:
        return {"label": "growth not confirmed yet", "text":
                "The change itself is confirmed. That it has grown was seen once so far."}
    often = {0: "once", 1: "once", 2: "twice"}.get(r["seen"], f"{r['seen']} times")
    return {"label": f"seen {often}", "text": _still_needed(needed)}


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
    everything = alerts(con, incident_id)
    if not event or not everything:
        return {**no, "reason": "replaced by a newer result"}
    if event["user_status"] != "new":
        return {**no, "reason": "already reviewed"}
    sure = _sure_enough(everything)
    if event["state"] != "open":
        sure = [a for a in sure if a["confidence"] == "confirmed"]
    if not sure:
        return {**no, "reason": "not confirmed yet" if event["state"] == "open"
                else "it was gone before it was confirmed"}
    floor = config.get("alerts.notify_min_severity", "low")
    wanted = [a for a in sure if LEVELS.get(a["severity"], 0) >= LEVELS.get(floor, 0)]
    if not wanted:
        return {**no, "reason": f"below the {floor} severity you asked for"}

    told = json.loads(event["told_json"]).get(channel)
    if told is None:
        return {"alert": wanted[0], "retry_at": None, "reason": "opened"}

    # What is sent is the alert that carries the news. The newest may show less: a corner
    # of a clearing that a late image confirms as a whole.
    def news(reason: str, of: list) -> list:
        # Scoring the past again writes the old dates down once more. That is not the event
        # growing, unless it did so after what they have heard.
        return [a for a in of if a["id"] > told["alert"] and reason in a["reason"].split(",")
                and (a["kind"] == "forward" or a["sensed_at"] > told.get("sensed_at", "9"))]
    confirmed = [a for a in wanted if a["confidence"] == "confirmed"]
    if told["confidence"] != "confirmed" and confirmed:
        why, which = "confirmed", confirmed
    elif found := news("grew", wanted):
        why, which = "grew", found
    elif found := news("confirmed", wanted):
        # Of growth that was too small to mention at first sight, the reader hears now.
        why, which = "grew" if news("grew", everything) else "confirmed", found
    elif found := [a for a in wanted
                   if LEVELS.get(a["severity"], 0) > LEVELS.get(told["severity"], 0)]:
        why, which = "stronger", found
    else:
        return {**no, "reason": "nothing new since the last message"}
    due = _dt(told["at"]) + timedelta(
        hours=float(config.get("alerts.notification_cooldown_hours", 24)))
    if _dt(now_iso) < due:
        return {"alert": None, "retry_at": due.isoformat(timespec="seconds"),
                "reason": "too soon after the last message"}
    return {"alert": which[0], "retry_at": None, "reason": why}


def _sure_enough(found: list) -> list:
    """Of these alerts, those worth a message on what is known about them."""
    return [a for a in found
            if a["confidence"] == "confirmed" or tell_at_first_sight(a["severity"])]


def mark_told(con, incident_id: int, channel: str, now_iso: str) -> None:
    """This channel knows how things are now, except for what nobody mentions yet."""
    known = _sure_enough(alerts(con, incident_id))
    told = {"at": now_iso, "alert": max((a["id"] for a in known), default=0),
            "sensed_at": max((a["sensed_at"] for a in known), default=""),
            "confidence": ("confirmed" if any(a["confidence"] == "confirmed"
                                              for a in known) else "provisional"),
            "severity": max((a["severity"] for a in known),
                            key=lambda x: LEVELS.get(x, 0), default="low")}
    con.execute("UPDATE incident SET told_json=json_set(told_json, ?, json(?)) WHERE id=?",
                (f"$.{channel}", json.dumps(told), incident_id))


def _dt(iso: str) -> datetime:
    d = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
