"""Deterministic explanation. Always present, never optional (spec §12.1)."""
from __future__ import annotations

# Stable diagnostic metadata. Call sites still supply the event-specific message, while
# this registry keeps severity and recovery advice consistent across API and UI.
DIAGNOSTICS = {
    "NO_ACQUISITION": ("info", "Wait for the next scheduled pass or verify the AOI and date range."),
    "ACQUISITION_OVERDUE": ("warning", "Check source health; if optical scenes stay obscured, add a radar monitor."),
    "LOW_VALID_FRACTION": ("info", "Nothing to do. The next image is scored as usual."),
    "PERSISTENT_OCCLUSION": ("warning", "Pair this optical monitor with a radar recipe that can observe through clouds."),
    "MISREGISTRATION": ("warning", "Look at the edges of the change first. The image was shifted back into place where automatic co-registration could improve the match."),
    "ORBIT_MISMATCH": ("error", "The satellite may no longer fly this orbit over the site. Create a monitor on an orbit that still has recent passes."),
    "BASELINE_TOO_SHORT": ("error", "Refit the baseline once more clear images exist, or add a radar method, which clouds do not affect."),
    "BASELINE_SPANS_CONSTELLATION_EVENT": ("warning", "Refit the baseline on one side of the constellation event when practical."),
    "ADAPTER_FALLBACK": ("warning", "No action is required; verify source health if fallback use persists."),
    "PROVENANCE_DISCONTINUITY": ("warning", "Refit the baseline with the current adapter before treating small changes as real."),
    "SATURATION": ("warning", "Inspect the source bands and use another acquisition if clipping is widespread."),
    "DETECTOR_ASSUMPTION": ("warning", "Review the detector note and adjust the recipe or baseline before relying on the result."),
    "QUOTA_LOW": ("warning", "Reduce the requested GEE workload or increase the configured quota budget."),
    "QUOTA_EXHAUSTED": ("error", "Use the local backend or wait for the GEE quota window to reset."),
    "SOURCE_UNREACHABLE": ("error", "Check network and source credentials, then retry; configured fallbacks are attempted automatically."),
    "RUN_FAILED": ("error", "Open the details for the recorded error. An image that could not be scored is tried again at the next check."),
    "NOTIFICATION_FAILED": ("error", "Check this channel under Settings and send a test message. The alerts themselves are safe in Snitch."),
    "WORKER_DOWN": ("error", "Start the worker again: `docker compose up -d worker`, or the worker command from the README. Everything that was waiting is picked up."),
    "WORKER_STUCK": ("error", "Restart the worker. The job goes back in the queue."),
    "SCHEDULER_DOWN": ("error", "Start the Snitch server again. Checks that were missed are made up for."),
    "SCHEDULE_INVALID": ("error", "Set the schedule of this site again."),
    "AREA_EXCLUDED": ("warning", "Changes on the excluded ground are never reported. Raise the slope or height limit of the method, or use a method without a terrain rule."),
    "DISK_LOW": ("error", "Free some space. Without it new images cannot be stored and monitoring stops."),
    "MASK_UNAVAILABLE": ("warning", "Inspect the run's mask breakdown and use a source that publishes the missing mask when needed."),
    "CLOUD_MASK_SUBSTITUTED": ("info", "Sentinel-2's own scene classification masks clouds, shadows and cirrus, but misses thin haze and small clouds more often than the layers this method prefers."),
    "METHOD_UPDATED": ("info", "Nothing to do. Re-score the history under Methods if you want to compare old dates with new ones."),
    "SLOW_BACKTEST": ("info", "Let the job finish, or shorten the date range to get results sooner."),
}

CAVEAT_SENTENCES = {
    "LOW_VALID_FRACTION": "Part of the area was obscured on the target date, so the "
                          "change footprint may be incomplete.",
    "PERSISTENT_OCCLUSION": "This site has been obscured for several consecutive "
                            "acquisitions, so this change may have begun earlier than "
                            "the date shown.",
    "MISREGISTRATION": "The target image is slightly misaligned with the baseline; "
                       "edges of features may register as false change.",
    "BASELINE_TOO_SHORT": "The baseline has fewer observations than this method needs, "
                          "so the score scale is less reliable than usual.",
    "BASELINE_SPANS_CONSTELLATION_EVENT": "The baseline spans a known change in the "
                                          "satellite constellation, which can shift "
                                          "measured values independently of the ground.",
    "PROVENANCE_DISCONTINUITY": "The baseline and this observation came from different "
                                "data sources or processing levels.",
    "ADAPTER_FALLBACK": "The primary data source was unavailable; a fallback source "
                        "served this observation.",
    "SATURATION": "A large share of pixels sit at the index's extreme value, which "
                  "compresses the measured difference.",
    "DETECTOR_ASSUMPTION": "The detection method reported an assumption it could not "
                           "fully verify.",
    "ORBIT_MISMATCH": "Radar geometry differs from the baseline; backscatter is "
                      "geometry-dependent and this comparison is unreliable.",
    "CLOUD_NEARBY": "There was cloud or cloud shadow within 200 m of this change on that "
                    "date. A thin edge the cloud mask missed can look like a change.",
    "CLOUD_MASK_SUBSTITUTED": "The preferred cloud layer was not available, so clouds were "
                              "masked with Sentinel-2's coarser scene classification; a "
                              "thin cloud may still be in the picture.",
}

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
    return f"{m2 / 10_000:,.1f} hectares" if m2 >= 10_000 else f"{m2:,.0f} m²"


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
    parts.append(f"{valid_fraction * 100:.0f}% of the area was usable on the target date.")
    for c in caveats:
        # The method's own words beat a sentence saying that it said something.
        if c == "DETECTOR_ASSUMPTION" and notes:
            parts += notes
        else:
            parts.append(CAVEAT_SENTENCES.get(c, f"Caveat: {c}."))
    return " ".join(p for p in parts if p)


NO_ALERT_REASONS = {
    "below_threshold": "Scored, but no pixel crossed the alerting threshold.",
    "below_mmu": "Pixels crossed the threshold but no patch was large enough to "
                 "meet the minimum mapping unit.",
    "awaiting_confirmation": "A change is visible, but this method asks to see it on more "
                             "dates in a row before calling it confirmed.",
    "continuing": "The same change as the event already reported, with little or no new "
                  "ground. Nothing new to tell.",
    "hysteresis": "The event already reported is still faintly visible, below the "
                  "threshold for a new alert.",
    "gated": "Not scored: too little of the area was usable on this date.",
    "baseline_missing": "Not scored: this method has no baseline to compare with yet.",
}


def no_alert_reason(reason: str) -> str:
    return NO_ALERT_REASONS.get(reason, reason)
