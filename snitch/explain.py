"""Deterministic explanation. Always present, never optional (spec §12.1)."""
from __future__ import annotations
import math

# Stable diagnostic metadata. Call sites still supply the event-specific message, while
# this registry keeps severity and recovery advice consistent across API and UI.
#: Per code: how bad it is at least, what to call it, and what to do about it.
DIAGNOSTICS = {
    "NO_ACQUISITION": ("info", "No image taken lately",
                       "Nothing to do. The satellites skip a pass now and then."),
    "ACQUISITION_OVERDUE": ("warning", "Nobody has seen this site for a while",
                            "If clouds are the cause, add a radar method: radar sees through "
                            "them. Otherwise check the image sources under Settings."),
    "LOW_VALID_FRACTION": ("info", "Last image too cloudy",
                           "Nothing to do. The next image is scored as usual."),
    "PERSISTENT_OCCLUSION": ("warning", "Several cloudy images in a row",
                             "Add a radar method to this site: radar sees through clouds."),
    "MISREGISTRATION": ("warning", "Image slightly out of place",
                        "Look at the edges of the change first. The image was shifted back "
                        "into place where that improved the match."),
    "ORBIT_MISMATCH": ("error", "No radar images from the chosen orbit",
                       "The satellite may no longer pass here on this orbit. Choose another "
                       "orbit in the settings of this site."),
    "BASELINE_TOO_SHORT": ("error", "Too few clear images to learn from",
                           "Snitch tries again by itself. A radar method needs no clear sky."),
    "BASELINE_SPANS_CONSTELLATION_EVENT": (
        "warning", "Learned from images of different satellites",
        "Learn again once a full year has passed since the change."),
    "ADAPTER_FALLBACK": ("warning", "Images came from the second source",
                         "Nothing to do. If this keeps happening, check the image sources "
                         "under Settings."),
    "PROVENANCE_DISCONTINUITY": ("warning", "Images now come from another source",
                                 "Learn again what is normal here before trusting small "
                                 "changes."),
    "SATURATION": ("warning", "Overexposed image",
                   "Check the change on the next image before relying on it."),
    "DETECTOR_ASSUMPTION": ("warning", "The method is less sure than usual",
                            "Read the note before relying on this result."),
    "QUOTA_LOW": ("warning", "Earth Engine budget nearly used up",
                  "Raise the budget under Settings, or let the work run on this computer."),
    "QUOTA_EXHAUSTED": ("error", "Earth Engine budget used up",
                        "Turn Earth Engine off for this site, or wait until the budget "
                        "renews."),
    "SOURCE_UNREACHABLE": ("error", "Image source not reachable",
                           "Check the internet connection and the credentials under "
                           "Settings. Snitch keeps trying."),
    "RUN_FAILED": ("error", "An image could not be scored",
                   "It is tried again at the next check. If it keeps failing, the message "
                   "above says why."),
    "NOTIFICATION_FAILED": ("error", "Messages are not getting through",
                            "Check this channel under Settings and send a test message. The "
                            "alerts themselves are safe in Snitch."),
    "WORKER_DOWN": ("error", "The background worker is not running",
                    "Start it again: `docker compose up -d worker`, or the worker command "
                    "from the README. Everything that was waiting is picked up."),
    "WORKER_STUCK": ("error", "The background worker is stuck",
                     "Restart the worker. The job goes back in the queue."),
    "SCHEDULER_DOWN": ("error", "The Snitch server is not running",
                       "Start it again. Checks that were missed are made up for."),
    "SCHEDULE_INVALID": ("error", "The schedule cannot be read",
                         "Set the schedule of this site again."),
    "AREA_EXCLUDED": ("warning", "Part of the site is left out",
                      "Changes on that ground are never reported. Raise the slope or height "
                      "limit of the method, or use a method without a terrain rule."),
    "DISK_LOW": ("error", "Almost out of disk space",
                 "Free some space. Without it new images cannot be stored and monitoring "
                 "stops."),
    "MASK_UNAVAILABLE": ("warning", "A cloud mask is missing",
                         "Look at the image itself before relying on a change near clouds."),
    "CLOUD_MASK_SUBSTITUTED": ("info", "Simpler cloud mask in use",
                               "Sentinel-2's own scene classification masks clouds, shadows "
                               "and cirrus, but misses thin haze and small clouds more often "
                               "than the layers this method prefers."),
    "METHOD_UPDATED": ("info", "Method improved",
                       "Nothing to do. To compare old dates with new ones, use \"Score past "
                       "images again\" in the settings of this site."),
    "SLOW_BACKTEST": ("info", "Looking back takes long here",
                      "Let it finish. New images go first in the meantime."),
}


def problem_title(code: str) -> str:
    return DIAGNOSTICS[code][1] if code in DIAGNOSTICS else code.replace("_", " ").capitalize()

#: What to keep in mind about an alert: a label for lists, and the sentence behind it.
CAVEATS = {
    "LOW_VALID_FRACTION": ("Partly hidden", "Part of the area was obscured on the target date, "
                           "so the change footprint may be incomplete."),
    "PERSISTENT_OCCLUSION": ("Hidden before", "This site has been obscured for several "
                             "consecutive acquisitions, so this change may have begun earlier "
                             "than the date shown."),
    "MISREGISTRATION": ("Image out of place", "The target image is slightly misaligned with the "
                        "baseline; edges of features may register as false change."),
    "BASELINE_TOO_SHORT": ("Short history", "The baseline has fewer observations than this "
                           "method needs, so the score scale is less reliable than usual."),
    "BASELINE_SPANS_CONSTELLATION_EVENT": (
        "Satellites changed", "The baseline spans a known change in the satellite "
        "constellation, which can shift measured values independently of the ground."),
    "PROVENANCE_DISCONTINUITY": ("Mixed sources", "The baseline and this observation came from "
                                 "different data sources or processing levels."),
    "ADAPTER_FALLBACK": ("Second source", "The primary data source was unavailable; a fallback "
                         "source served this observation."),
    "SATURATION": ("Overexposed", "A large share of pixels sit at the index's extreme value, "
                   "which compresses the measured difference."),
    "DETECTOR_ASSUMPTION": ("Less sure than usual", "The detection method reported an "
                            "assumption it could not fully verify."),
    "ORBIT_MISMATCH": ("Different radar angle", "Radar geometry differs from the baseline; "
                       "backscatter is geometry-dependent and this comparison is unreliable."),
    "CLOUD_NEARBY": ("Cloud nearby", "There was cloud or cloud shadow within 200 m of this "
                     "change on that date. A thin edge the cloud mask missed can look like a "
                     "change."),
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
     "a pattern consistent with vegetation removal or burning"),
    (lambda d: d.get("ndvi", 0) < -0.05,
     "a pattern consistent with loss of green vegetation"),
    (lambda d: d.get("ndvi", 0) > 0.05,
     "a pattern consistent with vegetation growth or regrowth"),
    (lambda d: d.get("mndwi", 0) > 0.05, "a pattern consistent with water spreading"),
    (lambda d: d.get("mndwi", 0) < -0.05, "a pattern consistent with water receding"),
    (lambda d: d.get("ndbi", 0) > 0.05,
     "a pattern consistent with new hard or bare surfaces"),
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


def _share(part: float, whole: float) -> str:
    pct = 100 * part / whole if whole else 0.0
    return "less than 0.1%" if 0 < pct < 0.1 else f"{pct:.1f}%"


def _ordinal_history(score: float, history: list[float],
                     polarity: str = "higher_is_more_change") -> str:
    """Where this date sits among the earlier ones. "Strongest" follows the method: for a
    probability of no change, the smallest number is the strongest evidence."""
    if not history:
        return "This is the first scored date at this site."
    n = len(history) + 1
    if polarity == "lower_is_more_change":
        rank = sum(1 for h in history if h <= score) + 1
    else:
        rank = sum(1 for h in history if h >= score) + 1
    if rank == 1:
        return f"This is the strongest change in {n} scored dates at this site."
    return f"This is the {_ordinal(rank)} strongest of {n} scored dates at this site."


_INDEX_LABEL = {"ndvi": "NDVI", "nbr": "NBR", "ndbi": "NDBI", "mndwi": "MNDWI",
                "brightness": "visible brightness"}


def _direction(direction: dict) -> str:
    """What changed, in the terms the method measured it. Detectors report different
    kinds of thing here (an index difference, decibels, a named trend), and each needs
    its own words; a kind nobody has written words for is left out, never guessed."""
    parts = []
    deltas = {k: v for k, v in direction.items()
              if k in _INDEX_LABEL and isinstance(v, (int, float))}
    if deltas:
        text = ", ".join(f"{_INDEX_LABEL[k]} {'fell' if v < 0 else 'rose'} by {abs(v):.2f}"
                         for k, v in deltas.items())
        reading = next((txt for pred, txt in DIRECTION_READINGS if pred(deltas)), None)
        parts.append(f"{text[0].upper()}{text[1:]} across the changed area"
                     + (f", {reading}." if reading else "."))
    for key in ("vh_db", "vv_db"):
        if isinstance(direction.get(key), (int, float)):
            v = direction[key]
            parts.append(
                f"Radar return ({key[:2].upper()}) {'fell' if v < 0 else 'rose'} by "
                f"{abs(v):.1f} dB across the changed area"
                + (", a pattern consistent with open water or another newly smooth "
                   "surface." if v < -1 else "."))
    if direction.get("backscatter") == "decrease":
        parts.append("Radar return dropped to the level this method associates with "
                     "disturbed ground, a pattern consistent with trees being removed.")
    water = {"increase": "larger than", "decrease": "smaller than"}.get(
        direction.get("water_extent"))
    if water:
        size = direction.get("fraction")
        amount = f"{abs(size):.0%} " if isinstance(size, (int, float)) else ""
        parts.append(f"The water surface is {amount}{water} its usual extent at this time "
                     "of year.")
    elif direction.get("water_extent") == "same":
        parts.append("In total the water surface is as large as usual for this time of year.")
    if direction.get("loewner"):
        parts.append({
            "increase": "Radar return rose in both channels over most of the changed area, "
                        "as it does when structures, vehicles or rough ground appear.",
            "decrease": "Radar return fell in both channels over most of the changed area, "
                        "as it does when structures or vegetation are removed, or a "
                        "surface becomes smooth or wet.",
        }.get(direction["loewner"], "The two radar channels did not move together, so the "
                                    "kind of change is unclear."))
    return " ".join(parts)


def explain(*, target_date: str, baseline_desc: str, changed_area_m2: float,
            aoi_area_m2: float, n_components: int, largest_component_m2: float,
            direction: dict, score: float, history: list[float],
            valid_fraction: float, caveats: list[str],
            recipe_name: str, polarity: str = "higher_is_more_change",
            lead: str | None = None, notes: list[str] | None = None) -> str:
    where = ("in a single patch." if n_components == 1 else
             f"across {n_components} patches, the largest being "
             f"{area(largest_component_m2)}.")
    parts = [lead] if lead else []
    parts.append(f"Comparing {target_date} against {baseline_desc}, "
                 f"{area(changed_area_m2)} ({_share(changed_area_m2, aoi_area_m2)} of the "
                 f"area) changed {where}")
    if direction:
        parts.append(_direction(direction))
    parts.append(_ordinal_history(score, history, polarity))
    parts.append(f"{percent(valid_fraction).capitalize()} of the area was usable on the target "
                 "date.")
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
                             "dates in a row before calling it confirmed.",
    "continuing": "The change that was already reported is still there, with little or no "
                  "new ground.",
    "hysteresis": "The change that was already reported is still faintly visible, below the "
                  "threshold.",
    "gated": "Not scored: too much of the site was hidden on this date.",
    "baseline_missing": "Not scored: this method had not learned yet what is normal here.",
}


def no_alert_reason(reason: str) -> str:
    return NO_ALERT_REASONS.get(reason, reason)
