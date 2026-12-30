"""Deterministic explanation. Always present, never optional (spec §12.1)."""
from __future__ import annotations
import math

#: Problems, per code: what to call it, and what to do about it. How bad it is depends on
#: what has happened, so that is said by whoever reports it.
DIAGNOSTICS = {
    "NO_ACQUISITION": ("No image taken lately",
                       "Nothing to do. The satellites skip a pass now and then."),
    "ACQUISITION_OVERDUE": ("Nobody has seen this site for a while",
                            "If clouds are the cause, add a radar method: radar sees through "
                            "them. Otherwise check the image sources under Settings."),
    "LOW_VALID_FRACTION": ("Last image too cloudy",
                           "Nothing to do. The next image is scored as usual."),
    "PERSISTENT_OCCLUSION": ("Several cloudy images in a row",
                             "Add a radar method to this site: radar sees through clouds."),
    "MISREGISTRATION": ("Image slightly out of place",
                        "Look at the edges of the change first. The image was shifted back "
                        "into place where that improved the match."),
    "NOT_WATCHED": ("Not watched for a while",
                    "To see what happened then, look back at earlier years in the settings of "
                    "this site."),
    "ORBIT_MISMATCH": ("No radar images from the chosen orbit",
                       "The satellite may no longer pass here on this orbit. Choose another "
                       "orbit in the settings of this site."),
    "BASELINE_TOO_SHORT": ("Few images to learn from",
                           "Snitch tries again by itself. A radar method needs no clear sky."),
    "BASELINE_SPANS_CONSTELLATION_EVENT": (
        "Learned from images of different satellites",
        "Learn again once a full year has passed since the change."),
    "ADAPTER_FALLBACK": ("Images came from the second source",
                         "Nothing to do. Archives have a bad day now and then."),
    "PROVENANCE_DISCONTINUITY": ("Images now come from another source",
                                 "Learn again what is normal here before trusting small "
                                 "changes."),
    "SATURATION": ("Overexposed image",
                   "Check the change on the next image before relying on it."),
    "DETECTOR_ASSUMPTION": ("The method is less sure than usual",
                            "Read the note before relying on this result."),
    "SOURCE_UNREACHABLE": ("Image source not reachable",
                           "Check the internet connection of the computer Snitch runs on. If "
                           "that works, the archive itself is down. Snitch keeps trying."),
    "RADAR_MISSING": ("Radar images are missing",
                      "Nothing to do. Snitch tries again by itself."),
    "RUN_FAILED": ("An image could not be scored",
                   "It is tried again by itself. If it keeps failing, the message above says "
                   "why."),
    "NOTIFICATION_FAILED": ("Messages are not getting through",
                            "Check this channel under Settings and send a test message. The "
                            "alerts themselves are safe in Snitch."),
    "VISION_MODEL": ("Changes are not described",
                     "Check the model address and name under Settings, or switch the "
                     "descriptions off there. Alerts do not depend on them."),
    "WORKER_DOWN": ("The background worker is not running",
                    "Start it again: `docker compose up -d worker`, or the worker command "
                    "from the README. Everything that was waiting is picked up."),
    "WORKER_STUCK": ("The background worker is stuck",
                     "Restart the worker. The job goes back in the queue."),
    "SERVER_DOWN": ("The Snitch server is not running",
                    "Start it again: `docker compose up -d api`, or the server command from "
                    "the README."),
    "SCHEDULE_INVALID": ("The schedule cannot be read",
                         "Set the schedule of this site again."),
    "WHOLE_FOREST": ("The whole forest looks different",
                     "Look at a photograph of the site, for example with \"Vegetation loss\". If "
                     "the trees are gone, this method has nothing left to watch there. If they "
                     "still stand, this note goes away by itself."),
    "TOO_DARK_TO_TELL": ("Frost, drought or a large flood",
                         "Look at the weather there, at a photograph or at the news. In a flood "
                         "much of the water may not be marked, and an alert can stay away. This "
                         "note goes away by itself once an image looks normal again."),
    "AREA_EXCLUDED": ("Part of the site is left out",
                      "Changes on that ground are never reported. Raise the slope or height "
                      "limit of the method, or use a method without a terrain rule."),
    "DISK_LOW": ("Almost out of disk space",
                 "Free some space. Without it new images cannot be stored and monitoring "
                 "stops."),
    "MASK_UNAVAILABLE": ("A cloud mask is missing",
                         "Look at the image itself before relying on a change near clouds."),
    "METHOD_UPDATED": ("Method improved",
                       "Nothing to do. To have past images judged the new way as well, use "
                       "\"Score past images again\" in the settings of this site."),
}


def problem_title(code: str) -> str:
    return DIAGNOSTICS[code][0] if code in DIAGNOSTICS else code.replace("_", " ").capitalize()

#: What to keep in mind about an alert: a label for lists, and the sentence behind it.
CAVEATS = {
    "LOW_VALID_FRACTION": ("Partly hidden", "Part of the site was hidden that day, so the "
                           "change may be larger than shown."),
    "PERSISTENT_OCCLUSION": ("Hidden before", "The site was hidden on several images in a row "
                             "before this one, so the change may have begun earlier than the "
                             "date shown."),
    "MISREGISTRATION": ("Image out of place", "This image did not lie exactly where the others "
                        "do. The edges of fields and roofs can then look like changes."),
    "BASELINE_TOO_SHORT": ("Short history", "There were fewer past images to learn from than "
                           "this method needs, so it is less certain what is normal here."),
    "BASELINE_SPANS_CONSTELLATION_EVENT": (
        "Satellites changed", "What is normal here was learned from images of different "
        "satellites, which can shift the numbers a little without any change on the ground."),
    "PROVENANCE_DISCONTINUITY": ("Mixed sources", "This image comes from another source than "
                                 "those it was compared with, which can shift the numbers a "
                                 "little without any change on the ground."),
    "ADAPTER_FALLBACK": ("Second source", "The usual image source did not answer. This image "
                         "comes from the next one."),
    "SATURATION": ("Overexposed", "Much of this image is as bright or as dark as it can be "
                   "recorded, so the numbers understate the change."),
    "DETECTOR_ASSUMPTION": ("Less sure than usual", "The method itself had doubts about this "
                            "result."),
    "METHOD_UPDATED": ("New version of the method", "A new version of this method has judged "
                       "this ground for the first time, and it sees things that the earlier one "
                       "did not. What it reports may have been there for longer."),
    "ORBIT_MISMATCH": ("Different radar angle", "The radar looked from another angle than "
                       "before, which makes this comparison unreliable."),
    "CLOUD_NEARBY": ("Cloud nearby", "There was cloud or cloud shadow within 200 m of this "
                     "change on that date. A thin edge the cloud mask missed can look like a "
                     "change."),
    # Only on alerts from earlier versions.
    "CLOUD_MASK_SUBSTITUTED": ("Simpler cloud mask", "The preferred cloud layer was not "
                               "available, so clouds were masked with Sentinel-2's coarser "
                               "scene classification; a thin cloud may still be in the "
                               "picture."),
}


def caveats(codes: list[str]) -> list[dict]:
    out = []
    for code in codes:
        label, text = CAVEATS.get(code, (code.replace("_", " ").capitalize(), ""))
        out.append({"code": code, "label": label, "text": text})
    return out

DIRECTION_READINGS = [
    (lambda d: d.get("ndvi", 0) < -0.05 and d.get("nbr", 0) < -0.05,
     "vegetation that was cut down, burnt or dried up"),
    (lambda d: d.get("ndvi", 0) < -0.05, "less green vegetation"),
    (lambda d: d.get("ndvi", 0) > 0.05, "more green vegetation"),
    (lambda d: d.get("mndwi", 0) > 0.05, "water that has spread"),
    (lambda d: d.get("mndwi", 0) < -0.05, "water that has receded"),
    (lambda d: d.get("ndbi", 0) > 0.05, "new hard or bare ground"),
]


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


def area(m2: float) -> str:
    """Hectares where they read naturally, square metres below one."""
    if m2 < 10_000:
        return f"{m2:,.0f} m²"
    return f"{m2 / 10_000:,.{0 if m2 >= 1_000_000 else 1}f} hectares"


def percent(share: float) -> str:
    """How much of a site could be seen, rounded down: 69.7% must not read as the 70% it falls
    short of, and 100% means all of it."""
    return "under 1%" if 0 < share < 0.01 else f"{math.floor(share * 100 + 1e-9)}%"


def share_of(part: float, whole: float) -> str:
    pct = 100 * part / whole if whole else 0.0
    return "less than 0.1%" if 0 < pct < 0.1 else f"{pct:.1f}%"


def _ordinal_history(score: float, history: list[float],
                     polarity: str = "higher_is_more_change") -> str:
    """Where this date sits among the earlier ones. "Strongest" follows the method: for a
    probability of no change, the smallest number is the strongest evidence."""
    if not history:
        return "This is the first date scored at this site."
    n = len(history) + 1
    if polarity == "lower_is_more_change":
        rank = sum(1 for h in history if h <= score) + 1
    else:
        rank = sum(1 for h in history if h >= score) + 1
    if rank in (1, n):
        return (f"This is the {'strongest' if rank == 1 else 'weakest'} change on {n} dates at "
                "this site.")
    return f"This is the {_ordinal(rank)} strongest on {n} dates at this site."


_INDEX_LABEL = {"ndvi": "NDVI", "nbr": "NBR", "ndbi": "NDBI", "mndwi": "MNDWI",
                "brightness": "visible brightness"}


def _by(echoes: dict[str, float]) -> str:
    """How the echo changed in each polarisation: "fell by 2.2 dB (VV) and 2.4 dB (VH)"."""
    out, last = [], None
    for band, v in echoes.items():
        verb = "fell" if v < 0 else "rose"
        out.append(f"{'' if verb == last else f'{verb} by '}{abs(v):.1f} dB ({band})")
        last = verb
    return " and ".join(out)


def _direction(direction: dict) -> str:
    """What it looks like, and the numbers that say so. Detectors report different kinds of
    thing here (an index difference, decibels, a named trend), and each needs its own words; a
    kind nobody has written words for is left out, never guessed."""
    def reads(numbers: str, looks: str | None) -> str:
        return (f"It looks like {looks}: {numbers}." if looks else
                f"{numbers[0].upper()}{numbers[1:]}.")
    parts = []
    deltas = {k: v for k, v in direction.items()
              if k in _INDEX_LABEL and isinstance(v, (int, float)) and abs(v) >= 0.005}
    if deltas:
        text = ", ".join(f"{_INDEX_LABEL[k]} {'fell' if v < 0 else 'rose'} by {abs(v):.2f}"
                         for k, v in deltas.items())
        if isinstance(direction.get("green"), (int, float)):
            text = f"{min(-direction['green'], 1):.0%} of its usual green is gone, {text}"
        parts.append(reads(text, next((looks for fits, looks in DIRECTION_READINGS
                                       if fits(deltas)), None)))
    for key in ("vh_db", "vv_db"):
        if isinstance(direction.get(key), (int, float)):
            v = direction[key]
            parts.append(reads(
                f"the radar echo ({key[:2].upper()}) {'fell' if v < 0 else 'rose'} by "
                f"{abs(v):.1f} dB",
                "open water, or ground that has turned smooth" if v < -1 else None))
    town = {k[:2].upper(): direction[k] for k in ("vv_town_db", "vh_town_db")
            if isinstance(direction.get(k), (int, float))}
    if town and max(map(abs, town.values())) < 1:       # half of it up, and half of it down
        parts.append("In some spots the radar echo rose, in others it fell. Destruction can do "
                     "both: rubble throws more of the beam back, missing walls throw back less.")
    elif town:
        parts.append(f"The radar echo {_by(town)}. Destruction can do either: rubble throws more "
                     "of the beam back, missing walls throw back less.")
    if town:                                            # experiments/README.md, section 14
        parts.append("So can building work, frost or a rainy season. In a test, quiet towns "
                     "brought about as many alerts as destroyed ones, so this alone is no proof.")
    forest = {k[:2].upper(): direction[k] for k in ("vv_forest_db", "vh_forest_db")
              if isinstance(direction.get(k), (int, float))}
    if forest:
        parts.append(reads(f"the radar echo {_by(forest)}",
                           "felled trees" if sum(forest.values()) <= -2 else None))
    elif direction.get("backscatter") == "decrease":        # on results of the first version
        parts.append(reads("the radar echo fell to what this method expects of disturbed "
                           "ground", "felled trees"))
    water = {"increase": "larger than", "decrease": "smaller than"}.get(
        direction.get("water_extent"))
    if water:
        size = direction.get("fraction")
        amount = f"{abs(size):.0%} " if isinstance(size, (int, float)) else ""
        parts.append(f"The water surface is {amount}{water} usual at this time of year.")
    elif direction.get("water_extent") == "same":
        parts.append("In total the water surface is as large as usual for this time of year.")
    if direction.get("loewner"):
        parts.append({
            "increase": "The radar echo grew in both channels on most of that ground, as it "
                        "does when buildings, vehicles or rough ground appear.",
            "decrease": "The radar echo shrank in both channels on most of that ground, as it "
                        "does when buildings or vegetation go, or when ground turns smooth or "
                        "wet.",
        }.get(direction["loewner"], "The two radar channels did not move together, so it "
                                    "stays open what kind of change this is."))
    return " ".join(parts)


def ground(scoreable: float) -> str:
    """What ``valid_fraction`` is a share of. Some ground is never judged, whatever the
    weather: for a method that watches buildings, everything else."""
    return "ground this method judges" if scoreable < 0.99 else "site"


def explain(*, compared: str, changed_area_m2: float, aoi_area_m2: float, n_components: int,
            largest_component_m2: float, direction: dict, score: float, history: list[float],
            valid_fraction: float, caveats: list[str],
            polarity: str = "higher_is_more_change", lead: str | None = None,
            notes: list[str] | None = None, scoreable: float = 1.0,
            beside_m2: float = 0.0) -> str:
    """The text of an alert, which is most of what a message says. What has changed comes
    first, then what it looks like, then what that rests on and how sure it is. ``beside_m2`` is
    ground next to the change that falls just short of it. The reader hears of it where it is a
    good part of the whole, because the size alone would then be taken for all there is."""
    where = ("in a single patch" if n_components == 1 else
             f"in {n_components} patches, the largest {area(largest_component_m2)}")
    parts = [lead] if lead else []
    parts.append(f"{area(changed_area_m2)} ({share_of(changed_area_m2, aoi_area_m2)} of the "
                 f"site) changed, {where}.")
    if beside_m2 >= changed_area_m2 / 4:
        them = "it" if n_components == 1 else "them"
        parts.append(f"Another {area(beside_m2)} right next to {them} lost nearly as much, so all "
                     "of it may be larger than the outline.")
    if direction:
        parts.append(_direction(direction))
    parts.append(f"Compared: {compared}.")
    parts.append(_ordinal_history(score, history, polarity))
    parts.append(f"{percent(valid_fraction).capitalize()} of the {ground(scoreable)} could be "
                 "seen that day.")
    for c in caveats:
        # The method's own words beat a sentence saying that it said something.
        if c == "DETECTOR_ASSUMPTION" and notes:
            parts += notes
        else:
            parts.append(CAVEATS[c][1] if c in CAVEATS else f"Caveat: {c}.")
    return " ".join(p for p in parts if p)


NO_ALERT_REASONS = {
    "below_threshold": "Nothing differed enough from normal to pass the threshold.",
    "below_mmu": "Some spots passed the threshold, but none was as large as the smallest "
                 "change to report.",
    "awaiting_confirmation": "A change is visible, but this method asks to see it on more "
                             "images before calling it confirmed.",
    "continuing": "The change that was known already is still there, with little or no "
                  "new ground.",
    "hysteresis": "The change that was known already is still faintly visible, below the "
                  "threshold.",
    "gated": "Not scored: too much of the site was hidden on this date.",
    "misplaced": "Left out: this image does not show the site.",
    "baseline_missing": "Not scored: this method had not learned yet what is normal here.",
}


def no_alert_reason(reason: str) -> str:
    return NO_ALERT_REASONS.get(reason, reason)


def other_ground(metres: float) -> str:
    """Why a radar image that shows the wrong place was left out."""
    return (f"This image shows ground {metres / 1000:.1f} km away from the site. Moved back by "
            "that much it fits the images before it, and as it is it does not. That happens when "
            "the clock of a satellite is wrong.")


def judged(summary: dict) -> bool:
    """Whether a result says anything about the ground. The first method for battle damage had
    nothing to compare an image with for two months, and stored that nothing differed."""
    return summary.get("valid_pixels") != 0


def quiet(summary: dict) -> str | None:
    """Why an image raised nothing."""
    if judged(summary):
        return summary.get("no_alert_reason_text")
    return " ".join(summary.get("notes") or ["There was nothing to compare this image with."])
