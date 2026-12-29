"""Evidence bundles (spec §15): everything needed to check a claim without Snitch."""
from __future__ import annotations
import hashlib
import json
import os
import subprocess
import tempfile
import time
import zipfile

from . import artifacts, config, db
from .detectors import REGISTRY as DETECTORS
from .recipes import PARAMS, REGISTRY as RECIPES, changes_since

SCHEMA_VERSION = "2.0"
MAX_RASTER_BYTES = 200 * 1024 * 1024

#: What decides which ground was looked at, when the method in the recipe does not.
MASK_SOURCES = {
    "clear_sky": "Clouds, haze and shadows are found by comparing each image with this "
                 "site's own clear-weather appearance, after Zhu & Woodcock (2014), "
                 "<https://doi.org/10.1016/j.rse.2014.06.012>, and Hagolle et al. (2010), "
                 "<https://doi.org/10.1016/j.rse.2010.03.002>.",
    "scl_shadow": "Sentinel-2's own scene classification (ESA Sen2Cor) marks clouds, "
                  "shadows and snow.",
    "snow": "Snow is left out.",
    "slope": "Steep ground is left out, from the Copernicus elevation model.",
    "hand": "Ground too high above the nearest stream to flood is left out, from the "
            "Copernicus elevation model.",
    "water_permanent": "Permanent water is left out.",
    "built_up": "Only ground that was built up in the year before the fighting is judged, by "
                "the land cover map of Impact Observatory, Esri and Microsoft (CC BY 4.0).",
    "reference": "Ground that too few images from before the fighting show from the same angle "
                 "is left out.",
    "trees": "Only ground with trees on it the year before is judged, by the land cover map of "
             "Impact Observatory, Esri and Microsoft (CC BY 4.0).",
}

SOURCES = {"calibrated": "chosen by looking at what it would have reported on past images "
                         "of this site",
           "manual": "set by hand", "default": "the default of the method"}


def _readme(scope: str) -> str:
    return f"""# Snitch evidence bundle

A self-contained record of {scope}. Start with **method.md**: what was claimed, how it was
measured, how the threshold was chosen, and what the method cannot tell.

- `method.md`: the claim and the method, in plain language, with citations.
- `site.json`, `runs.json`, `alerts.json`, `events.json`: settings and results as recorded.
  A run with `replaced_by` was scored again later; the newer result is the one that counts.
- `observations.json`, `sources.json`: the satellite images, with catalogue entries and
  addresses.
- `recipes.json`: the full definition of each method.
- `diagnostics.json`: problems that were noted on the way.
- `rasters/`: score and visible-ground rasters (GeoTIFF).
- `chips/`: before, after and outlined pictures of each change, all in the same colours.
- `photographs/`: for changes that radar found, clear photographs of the place from before
  and after. They are for the eye; nothing was measured on them. `alerts.json` names the
  images they come from.
- `pictures/`: the whole site as each image showed it, clouds included.
- `manifest.json`: SHA-256 of every file here, to show that nothing was changed since.

Scores are in the units given in `method.md`. They are not percentages of certainty.
Descriptions written by a language model, if any, are left out on purpose.
"""


def _commit() -> str | None:
    """The code that made this. An image has no repository, so there it is built in."""
    try:
        return os.environ.get("SNITCH_COMMIT") or subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=config.ROOT,
            timeout=5).stdout.strip() or None
    except Exception:  # noqa: BLE001 - no git, or no repository
        return None


def _value(key: str, value) -> str:
    unit = PARAMS[key].unit if key in PARAMS else ""
    text = f"{value:,}" if isinstance(value, int) and not isinstance(value, bool) else str(value)
    return f"{text} {unit}".strip()


def _method(recipe: dict, params: dict, detector: str, version: str) -> list[str]:
    spec = DETECTORS[recipe["detector"]].spec
    note = " ".join(step["note"] for step in changes_since(
        recipe, version if detector == recipe["detector"] else "0", of="detector"))
    earlier = [] if version == spec.version else [
        f"**This result was made by version {version}. What follows describes version "
        f"{spec.version}.**" + (f" What changed since: {note}" if note else ""), ""]
    prov = params.get("threshold_provenance") or {"source": "default"}
    source = SOURCES.get(prov.get("source"), prov.get("source"))
    kind = prov.get("default_kind") or (recipe.get("default_provenance", {}).get("threshold")
                                        if prov.get("source") == "default" else None)
    return [
        f"## {recipe['display_name']}", "", *earlier,
        f"**Question asked:** {recipe['plain_question']}", "", recipe["how"], "",
        f"- Recipe `{recipe['id']}`, version {recipe['version']}; detector `{detector}` "
        f"version {version}",
        f"- Sensor {recipe['sensor']} at {recipe.get('resolution_m', '?')} m, bands "
        f"{', '.join(recipe['bands'])}",
        f"- Scores are in: {spec.score_units}"
        + (" (lower means more change)" if spec.score_polarity.startswith("lower") else ""),
        "", "### Citation", "", f"> {recipe['reference']['citation']}", "",
        f"<{recipe['reference']['url']}>", "", recipe["reference"].get("note", ""), "",
        "### Ground that was left out", "",
        *[f"- {MASK_SOURCES.get(m, m)}" for m in recipe["mask_chain"]], "",
        "### Threshold and how it was chosen", "",
        f"- Threshold: **{params.get('threshold')}**, {source}"
        + (f" ({kind})" if kind else "") + (f", on {prov['at'][:10]}" if prov.get("at") else ""),
        f"- {spec.threshold_semantics}", "",
        "### All settings", "",
        *[f"- {PARAMS[k].label} (`{k}`): {_value(k, params.get(k, v))}"
          for k, v in recipe["defaults"].items() if k in PARAMS], "",
        "### Stated limitations of this method", "",
        *[f"- {x}" for x in recipe["limitations"]], ""]


def _method_md(site, parts: list[tuple[dict, dict, str, str]], alert=None) -> str:
    lines = [f"# {site['name']}: what was measured, and how", ""]
    if alert is not None:
        caveats = ", ".join(json.loads(alert["caveats_json"])) or "none"
        lines += ["## What was claimed", "", alert["explanation_text"], "",
                  f"- Image taken: {alert['sensed_at']}",
                  f"- {alert['confidence'].capitalize()}, {alert['severity']} severity"
                  + (f" ({alert['severity_basis']})" if alert["severity_basis"] else ""),
                  f"- Caveats recorded: {caveats}", ""]
    for part in parts:
        lines += _method(*part)
    lines += ["## Reproducing this", "",
              "`runs.json` holds the settings each date was scored with, and the ids of the "
              "images that defined what is normal (`reference_observation_ids`). "
              "`sources.json` holds the catalogue entry and address of every one of them. The "
              "same version of the detector with the same settings on the same images gives "
              "the same `rasters/<run>_score.tif`.", ""]
    return "\n".join(lines)


def _rows(con, sql: str, ids) -> list[dict]:
    """Rows by id, however many ids there are."""
    ids, out = sorted(ids), []
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        out += [dict(r) for r in con.execute(sql % ",".join("?" * len(part)), part)]
    return out


def _collect(con, project_uuid, run_uuid, alert_uuid) -> tuple:
    alert = run = None
    if alert_uuid:
        alert = con.execute("SELECT * FROM alert WHERE uuid=?", (alert_uuid,)).fetchone()
        run = alert and con.execute("SELECT * FROM run WHERE id=?",
                                    (alert["run_id"],)).fetchone()
    elif run_uuid:
        run = con.execute("SELECT * FROM run WHERE uuid=?", (run_uuid,)).fetchone()
    site = con.execute("SELECT * FROM project WHERE id=?" if run else
                       "SELECT * FROM project WHERE uuid=?",
                       (run["project_id"] if run else project_uuid,)).fetchone()
    if site is None:
        raise KeyError("nothing to export under that id")
    pid = site["id"]
    runs = [dict(run)] if run else [dict(r) for r in con.execute(
        "SELECT * FROM run WHERE project_id=? ORDER BY COALESCE(sensed_at, started_at), id",
        (pid,))]
    for r in runs:
        newer = con.execute("SELECT uuid FROM run WHERE methodology_id=? AND scene_id=? AND"
                            " id>? AND status IN ('ok','skipped') ORDER BY id DESC LIMIT 1",
                            (r["methodology_id"], r["scene_id"], r["id"])).fetchone()
        r["replaced_by"] = newer["uuid"] if newer else None
    alerts = [dict(a) for a in con.execute(
        "SELECT * FROM alert WHERE " + ("id=?" if alert else "run_id=?" if run else
                                        "project_id=?") + " ORDER BY sensed_at, id",
        (alert["id"] if alert else run["id"] if run else pid,))]
    return site, alert, run, runs, alerts


def build(con, *, project_uuid: str | None = None, run_uuid: str | None = None,
          alert_uuid: str | None = None) -> str:
    """Write a bundle and return its path. The caller owns the file."""
    site, alert, run, runs, alerts = _collect(con, project_uuid, run_uuid, alert_uuid)
    events = _rows(con, "SELECT * FROM incident WHERE id IN (%s)",
                   {a["incident_id"] for a in alerts if a["incident_id"]})
    for e in events:
        e["sightings"] = [dict(s) for s in con.execute(
            "SELECT run.uuid run, run.sensed_at, s.state, s.area_m2, s.score FROM sighting s"
            " JOIN run ON run.id=s.run_id WHERE s.incident_id=? ORDER BY run.sensed_at",
            (e["id"],))]
    seen = {r["target_observation_id"] for r in runs if r["target_observation_id"]}
    for r in runs:
        seen |= set(json.loads(r["reference_observation_ids"] or "[]"))
    observations = _rows(con, "SELECT * FROM observation WHERE id IN (%s)", seen)
    diagnostics = [dict(d) for d in con.execute(
        "SELECT * FROM diagnostic WHERE project_id=? ORDER BY occurred_at", (site["id"],))]
    parts = []
    for m in ([db.methodology(con, site["id"], run["methodology_id"])] if run else
              [m for m in db.ensure_methodologies(con, site["id"])
               if m["recipe_id"] in RECIPES]):
        # A date is described with the settings it was scored with, the site with today's.
        recipe = RECIPES[m["recipe_id"]]
        now = DETECTORS[recipe["detector"]].spec
        parts.append((recipe, json.loads(run["params_json"] if run else m["params_json"]),
                      *((run["detector_id"], run["detector_version"]) if run else
                        (now.id, now.version))))
    scope = (f"alert {alert_uuid}" if alert_uuid else f"the image scored in run {run_uuid}"
             if run_uuid else f"the site \"{site['name']}\"")

    folder = os.path.join(config.data_dir(), "exports")
    os.makedirs(folder, exist_ok=True)
    for name in os.listdir(folder):     # left behind when the process was killed
        old = os.path.join(folder, name)
        if name.startswith(".bundle_") and time.time() - os.path.getmtime(old) > 86400:
            os.remove(old)
    # Under a name of its own: two people may ask at once, and one may give up halfway.
    fd, path = tempfile.mkstemp(dir=folder, prefix=".bundle_", suffix=".zip")
    os.close(fd)
    try:
        _write(con, path, scope, site, alert, runs, alerts, events, observations,
               diagnostics, parts, whole_site=run is None)
    except BaseException:
        os.remove(path)
        raise
    return path


def _write(con, path, scope, site, alert, runs, alerts, events, observations, diagnostics,
           parts, whole_site: bool) -> None:
    files: dict[str, dict] = {}
    left_out: list[dict] = []
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:

        def add(name: str, content) -> None:
            blob = (content if isinstance(content, str) else
                    json.dumps(content, indent=2, ensure_ascii=False)).encode()
            z.writestr(name, blob)
            files[name] = {"sha256": hashlib.sha256(blob).hexdigest(), "bytes": len(blob)}

        def add_file(name: str, artifact_id: int) -> None:
            """A megabyte at a time: a site can have hundreds of rasters."""
            src = artifacts.local_path(con, artifact_id)
            size = os.path.getsize(src) if src and os.path.exists(src) else None
            if size is None or size > MAX_RASTER_BYTES:
                left_out.append({"name": name, "artifact_id": artifact_id, "bytes": size,
                                 "why": "no longer stored" if size is None else "too large"})
                return
            h = hashlib.sha256()
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            with z.open(info, "w", force_zip64=True) as dst, open(src, "rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
                    dst.write(chunk)
            files[name] = {"sha256": h.hexdigest(), "bytes": size}

        add("README.md", _readme(scope))
        add("method.md", _method_md(site, parts, alert))
        add("site.json", dict(site))
        add("runs.json", runs)
        add("alerts.json", alerts)
        add("events.json", events)
        add("observations.json", observations)
        add("diagnostics.json", diagnostics)
        add("recipes.json", [recipe for recipe, *_ in parts])
        add("sources.json", [
            {"scene_id": o["scene_id"], "source_uri": o["source_uri"],
             "adapter": o["adapter"], "stac_item": json.loads(o["stac_item_json"]),
             "note": "Pixels are read as HTTP range requests from the asset hrefs in the "
                     "STAC item; whole scenes are never downloaded."} for o in observations])
        raised = {a["run_id"] for a in alerts}
        for r in runs:
            if whole_site and r["id"] not in raised:
                continue                # each date can be exported from its own page
            for column, name in (("score_raster_id", "score"), ("mask_raster_id", "mask")):
                if r[column]:
                    add_file(f"rasters/{r['uuid']}_{name}.tif", r[column])
        for o in observations:
            if o["picture_json"]:
                add_file(f"pictures/{o['sensed_at'][:10]}_{o['scene_id']}.webp",
                         json.loads(o["picture_json"])["artifact_id"])
        for a in alerts:
            for column, name in (("before_chip_id", "before"), ("after_chip_id", "after"),
                                 ("overlay_chip_id", "overlay")):
                if a[column]:
                    add_file(f"chips/{a['uuid']}_{name}.png", a[column])
            found = json.loads(a["photographs_json"] or "{}")
            for name in ("before", "after", "overlay"):
                if found.get(name):
                    add_file(f"photographs/{a['uuid']}_{name}.png",
                             found[name]["artifact_id"])
        add("manifest.json", {
            "schema_version": SCHEMA_VERSION, "exported_at": db.now(),
            "git_commit": _commit(), "scope": scope, "site": site["uuid"], "files": dict(sorted(files.items())),
            "left_out": left_out,
            "rasters": "Dates that raised an alert. Every other date can be exported on its "
                       "own." if whole_site else "All of this date."})
