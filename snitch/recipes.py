"""Recipe registry: YAML files under recipes/, loaded once at startup."""
from __future__ import annotations
import glob
import json
import os
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

import yaml

from . import masks

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "recipes")
REQUIRED = {"id", "version", "display_name", "plain_question", "how", "sensor",
            "detector", "bands", "mask_chain", "defaults", "reference",
            "limitations"}


@dataclass(frozen=True)
class Param:
    """One setting of a method: what it is called, what it does, what it may be. The settings
    form is generated from this, so no setting can exist without an explanation."""
    label: str
    help: str
    kind: str = "number"                #: number, integer, choice, date or list
    unit: str = ""
    least: float | None = None
    most: float | None = None
    choices: tuple = ()
    #: One that people without a remote-sensing background can judge. The rest is folded away.
    everyday: bool = False


PARAMS: dict[str, Param] = {
    "threshold": Param(
        "Alert threshold", "How far from normal the ground must be.", least=0, everyday=True),
    "min_mapping_unit_m2": Param(
        "Smallest change to report", "Patches smaller than this are ignored. One image pixel "
        "is 100 m².", unit="m²", least=100, everyday=True),
    "consecutive_confirmations": Param(
        "Images needed to confirm", "How many clear images in a row must show the same change "
        "before it counts as confirmed. 1 confirms at first sight.", "integer", least=1,
        most=10, everyday=True),
    "exit_ratio": Param(
        "Closing level", "An event stays open while its ground still scores above this share "
        "of the threshold. Lower keeps events open longer.", least=0.05, most=1),
    "harmonics": Param(
        "Seasonal detail", "How closely the seasonal curve follows the ground: 1 is a plain "
        "yearly wave, 3 follows two harvests a year.", "integer", least=1, most=3),
    "water_index": Param(
        "Water cutoff", "Pixels with a water index (MNDWI) above this count as water.",
        least=-1, most=1),
    "severity_breaks": Param(
        "Severity classes", "Limits between the burn severity classes, in dNBR.", "list"),
    "optical_z_threshold": Param(
        "Optical limit", "How many normal spreads the optical signal must be off.", least=0),
    "radar_z_threshold": Param(
        "Radar limit", "How many normal spreads the radar signal must be off.", least=0),
    "enl": Param(
        "Equivalent number of looks", "How much averaging the radar product already had. 4.4 "
        "fits the Sentinel-1 images used here.", least=1, most=100),
    "threshold_mode": Param(
        "How the threshold is set", "\"fixed\" uses the threshold above. \"otsu\" derives one "
        "from each image, which suits floods that cover a large part of the site.", "choice",
        choices=("fixed", "otsu")),
    "polarisation": Param(
        "Polarisation", "VH sees flooded ground best; VV copes better with wind on open "
        "water.", "choice", choices=("VH", "VV")),
    "max_slope_deg": Param(
        "Steepest slope", "Steeper ground is left out: radar cannot be trusted there.",
        unit="°", least=0, most=90),
    "max_hand_m": Param(
        "Highest ground above the river", "Ground further above the nearest stream than this "
        "cannot flood and is left out.", unit="m", least=0, most=1000),
    "hand_drainage_area_m2": Param(
        "Smallest stream", "Land that must drain through a point before it counts as a "
        "stream.", unit="m²", least=10_000),
    "confirmation_probability": Param(
        "Certainty to confirm", "How likely it has to be that the trees are gone before it counts "
        "as confirmed. One image alone never makes it likelier than 0.84.", least=0.5,
        most=0.999, everyday=True),
    "war_start": Param(
        "Start of the fighting", "Images from before this date show the undamaged town. After an "
        "earthquake, a fire or an explosion: the day it happened.", "date", everyday=True),
    "pre_interval": Param(
        "Reference period", "Months before that date whose images show what the town looked "
        "like.", unit="months", least=1, most=60),
    "min_scenes_per_orbit": Param(
        "Fewest images per orbit", "Radar orbits with fewer images from the reference period "
        "than this are left out.", "integer", least=2, most=100),
}


def _show(value) -> str:
    return f"{value:g}" if isinstance(value, (int, float)) else str(value)


def _check_one(key: str, value, low=None, high=None):
    """``value`` in the type its setting calls for, or a ValueError that names the setting."""
    p = PARAMS[key]
    low, high = p.least if low is None else low, p.most if high is None else high

    def no(wanted: str):
        raise ValueError(f"{p.label} must be {wanted}")
    if p.kind == "choice":
        if value not in p.choices:
            no("one of " + ", ".join(p.choices))
        return value
    if p.kind == "date":
        try:
            day = date.fromisoformat(str(value)[:10])
        except ValueError:
            no("a date like 2024-02-24")
        # East of here it can be tomorrow already.
        if day > datetime.now(timezone.utc).date() + timedelta(days=1):
            no("a day that has already come")
        return day.isoformat()
    if p.kind == "list":
        if not isinstance(value, list) or not all(
                isinstance(x, (int, float)) and not isinstance(x, bool) for x in value) \
                or sorted(set(value)) != value:
            no("a rising list of numbers")
        return value
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != value \
            or abs(value) == float("inf"):
        no("a number")
    if p.kind == "integer":
        if value != int(value):
            no("a whole number")
        value = int(value)
    if low is not None and value < low or high is not None and value > high:
        no(f"between {_show(low)} and {_show(high)}" if None not in (low, high) else
           f"at least {_show(low)}" if high is None else f"at most {_show(high)}")
    return value


def _limits(recipe: dict, key: str) -> tuple:
    """What this method itself says about one of its settings."""
    from .detectors import REGISTRY as DETECTORS
    own = DETECTORS[recipe["detector"]].spec.param_schema.get(key, {})
    return own.get("minimum"), own.get("maximum")


def check(recipe: dict, params: dict, area_m2: float | None = None) -> dict:
    """The given settings for this recipe, checked. Raises ValueError in words for people."""
    unknown = sorted(set(params) - set(recipe["defaults"]))
    if unknown:
        raise ValueError(f"{recipe['display_name']} has no setting called "
                         f"{', '.join(unknown)}")
    out = {}
    for key, value in params.items():
        if value is None:
            raise ValueError(f"{PARAMS[key].label} ({key}) is needed for "
                             f"{recipe['display_name']}")
        out[key] = _check_one(key, value, *_limits(recipe, key))
    smallest = out.get("min_mapping_unit_m2")
    if smallest and area_m2 and smallest > area_m2:
        raise ValueError(f"{PARAMS['min_mapping_unit_m2'].label} ({smallest:,.0f} m²) is "
                         f"larger than the site itself ({area_m2:,.0f} m²), so nothing would "
                         "ever be reported")
    return out


def settings(recipe: dict) -> list[dict]:
    """The settings form of a recipe, everyday ones first."""
    from .detectors import REGISTRY as DETECTORS
    spec = DETECTORS[recipe["detector"]].spec
    out = []
    for key, default in recipe["defaults"].items():
        p = PARAMS[key]
        low, high = _limits(recipe, key)
        out.append({
            "key": key, "label": p.label, "kind": p.kind, "unit": p.unit,
            "help": f"{p.help} {spec.threshold_semantics}" if key == "threshold" else p.help,
            "least": p.least if low is None else low, "most": p.most if high is None else high,
            "choices": list(p.choices), "everyday": p.everyday, "default": default,
            "origin": recipe.get("default_provenance", {}).get(key),
            "relearn": bool(spec.param_schema.get(key, {}).get("refit"))})
    return sorted(out, key=lambda x: not x["everyday"])


class NoRecipe(LookupError):
    """A site watches for something, and nothing says any more how that is done."""


class _Registry(dict):
    def __missing__(self, name):
        raise NoRecipe(f"The recipe \"{name}\" is not in the folder recipes any more, so nobody "
                       "looks for this change. Put its file back and start Snitch again, or "
                       "switch the method off.")


def needs_orbit(recipe: dict) -> bool:
    """Whether it compares radar images of the one orbit that was chosen for the site."""
    from .detectors import REGISTRY as DETECTORS
    return "S1" in (recipe["sensor"], recipe.get("secondary_sensor")) and \
        not DETECTORS[recipe["detector"]].spec.every_orbit


def margin(recipe: dict, project) -> int:
    """How many pixels are read around this site. A method may look at the surroundings too, and
    a radar image may have to be moved."""
    from . import adapters, registration
    from .detectors import REGISTRY as DETECTORS
    spec = DETECTORS[recipe["detector"]].spec
    around = max(spec.kernel_radius_px, spec.surroundings_px)
    if "S1" not in (recipe["sensor"], recipe.get("secondary_sensor")):
        return around
    _, height, width = adapters.analysis_grid(
        json.loads(project["aoi_geojson"]), project["analysis_crs"],
        float(recipe.get("resolution_m") or 10))
    return registration.margin(height, width, around)


def load() -> dict:
    out = _Registry()
    for path in sorted(glob.glob(os.path.join(ROOT, "*.yaml"))):
        r = yaml.safe_load(open(path))
        missing = REQUIRED - r.keys()
        if missing:
            raise ValueError(f"{path}: missing keys {sorted(missing)}")
        if not str(r["reference"].get("url", "")).startswith("http"):
            raise ValueError(f"{path}: reference.url must be resolvable")
        provenance = r.get("default_provenance", {})
        missing_provenance = set(r["defaults"]) - set(provenance)
        if missing_provenance:
            raise ValueError(f"{path}: defaults missing provenance for "
                             f"{sorted(missing_provenance)}")
        unknown = set(r["defaults"]) - set(PARAMS)
        if unknown:
            raise ValueError(f"{path}: settings without an explanation {sorted(unknown)}")
        unknown = set(r["mask_chain"]) - set(masks.KNOWN)
        if unknown:
            raise ValueError(f"{path}: unknown masks {sorted(unknown)}")
        shown = r.get("display_bands", r["bands"][:3])
        if "display_bands" in r and (len(shown) != 3 or set(shown) - set(r["bands"])):
            raise ValueError(f"{path}: display_bands must be three of the recipe's bands")
        for step in r.get("upgrade", []):
            unknown = set(step.get("reset", ())) - set(r["defaults"])
            if unknown or _number(step["to"]) > _number(r["version"]):
                raise ValueError(f"{path}: upgrade to {step['to']} is to a version that does not "
                                 f"exist, or resets unknown settings {sorted(unknown)}")
        if any(v not in {"literature", "statistical", "heuristic"}
               for v in provenance.values()):
            raise ValueError(f"{path}: default provenance must be literature, "
                             "statistical, or heuristic")
        out[r["id"]] = r
    return out


def _number(version: str) -> tuple[int, ...]:
    return tuple(int(n) for n in str(version).split("."))


def changes_since(recipe: dict, version: str, of: str = "to") -> list[dict]:
    """What is different from an earlier version of a recipe, oldest first. Or, with ``of`` set
    to "detector", from what an earlier version of its detector made: the two are not counted
    alike."""
    return [step for step in recipe.get("upgrade", [])
            if _number(step.get(of, step["to"])) > _number(version)]


REGISTRY = load()


def upgrade(con) -> int:
    """Move monitors that were set up with another version of a recipe to this one.

    Settings that somebody chose are kept, except those that are gone, and those whose numbers
    mean something else since a version they have not seen (``reset`` in the recipe). Scores
    already on record stay as they are, with the version that produced them. Returns how many
    monitors moved."""
    from . import db
    moved = 0
    for m in con.execute("SELECT * FROM project_methodology").fetchall():
        recipe = REGISTRY.get(m["recipe_id"])
        if recipe is None:
            continue
        newer = m["recipe_version"] != recipe["version"]
        steps = changes_since(recipe, m["recipe_version"])
        reset = {name for step in steps for name in step.get("reset", ())}
        if "threshold" in reset:
            reset.add("threshold_provenance")
        old = json.loads(m["params_json"])
        params = {**recipe["defaults"], **{
            k: v for k, v in old.items() if k not in reset
            and (k in recipe["defaults"] or k.startswith("_")
                 or k == "threshold_provenance")}}
        if not newer and params == old:
            continue
        con.execute("UPDATE project_methodology SET recipe_version=?, params_json=?,"
                    " updated_at=? WHERE id=?",
                    (recipe["version"], json.dumps(params), db.now(), m["id"]))
        if not newer:
            continue
        moved += 1
        note = " ".join(step["note"] for step in steps)
        if note:
            lost = [k for k in PARAMS if k in reset & set(old) and old[k] != params.get(k)]
            db.diagnostic(
                con, "METHOD_UPDATED", "info",
                f"{recipe['display_name']} works differently since version "
                f"{recipe['version']}. {note}"
                + (" Scores from before the update are not comparable with new ones."
                   if _number(m["recipe_version"])[0] < _number(recipe["version"])[0] else "")
                + (" These settings start again from the new default: "
                   f"{', '.join(PARAMS[k].label for k in lost)}." if lost else ""),
                project_id=m["project_id"],
                detail={"key": recipe["id"], "from": m["recipe_version"],
                        "to": recipe["version"], "before": {k: old[k] for k in lost}})
    return moved


def verify_references(timeout: float = 20.0) -> dict:
    """A citation that does not resolve is worse than none (spec §19). CI runs this with
    `python -m snitch.recipes`. Building the image does not: whether somebody can install a
    monitor must not depend on the web server of a publisher.

    ``ok`` is None where a server turns programs away or is out of order. That says nothing
    about the paper, and a check that fails for it is soon not looked at any more."""
    import httpx
    out = {}
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        for rid, r in REGISTRY.items():
            url = r["reference"]["url"]
            try:
                resp = c.head(url)
                if resp.status_code >= 400:
                    resp = c.get(url)
                # Some journals answer 403 to anything but a browser, after doi.org has
                # resolved the DOI. That proves the article exists.
                doi_resolved = (url.startswith("https://doi.org/") and
                                any(300 <= h.status_code < 400 for h in resp.history))
                out[rid] = {"url": url, "status": resp.status_code,
                            "ok": resp.status_code < 400 or doi_resolved}
                if doi_resolved and resp.status_code >= 400:
                    out[rid]["note"] = "DOI resolved; publisher blocks automated clients"
                elif resp.status_code >= 400 and resp.status_code not in (404, 410):
                    out[rid].update(ok=None, note="could not be checked: the server turns "
                                                  "programs away or is out of order")
            except httpx.TimeoutException as e:
                out[rid] = {"url": url, "ok": None, "error": str(e),
                            "note": "could not be checked: the server did not answer in time"}
            except Exception as e:  # noqa: BLE001
                out[rid] = {"url": url, "ok": False, "error": str(e)}
    return out


def references_hold(checked: dict) -> bool:
    """No reference leads nowhere, and at least one of them could be looked at."""
    found = [v["ok"] for v in checked.values()]
    return False not in found and True in found


if __name__ == "__main__":
    import sys
    res = verify_references()
    print(json.dumps(res, indent=2))
    sys.exit(0 if references_hold(res) else 1)
