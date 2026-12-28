"""Recipe registry: YAML files under recipes/, loaded once at startup."""
import glob
import json
import os

import yaml

from . import masks

ROOT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "recipes")
REQUIRED = {"id", "version", "display_name", "plain_question", "sensor",
            "detector", "bands", "mask_chain", "defaults", "reference",
            "limitations"}


def load() -> dict:
    out = {}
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
        unknown = set(r["mask_chain"]) - set(masks.KNOWN)
        if unknown:
            raise ValueError(f"{path}: unknown masks {sorted(unknown)}")
        shown = r.get("display_bands", r["bands"][:3])
        if "display_bands" in r and (len(shown) != 3 or set(shown) - set(r["bands"])):
            raise ValueError(f"{path}: display_bands must be three of the recipe's bands")
        unknown = set(r.get("upgrade", {}).get("reset", ())) - set(r["defaults"])
        if unknown:
            raise ValueError(f"{path}: upgrade resets unknown settings {sorted(unknown)}")
        if any(v not in {"literature", "statistical", "heuristic"}
               for v in provenance.values()):
            raise ValueError(f"{path}: default provenance must be literature, "
                             "statistical, or heuristic")
        out[r["id"]] = r
    return out


REGISTRY = load()


def upgrade(con) -> int:
    """Move monitors that were set up with another version of a recipe to this one.

    Settings that somebody chose are kept, except those whose numbers mean something else now
    (``upgrade: reset`` in the recipe). Scores already on record stay as they are, with the
    version that produced them. Returns how many monitors moved."""
    from . import db
    moved = 0
    for m in con.execute("SELECT * FROM project_methodology").fetchall():
        recipe = REGISTRY.get(m["recipe_id"])
        if recipe is None or m["recipe_version"] == recipe["version"]:
            continue
        reset = set(recipe.get("upgrade", {}).get("reset", ()))
        if "threshold" in reset:
            reset.add("threshold_provenance")
        old = json.loads(m["params_json"])
        params = {**recipe["defaults"], **{
            k: v for k, v in old.items() if k not in reset
            and (k in recipe["defaults"] or k.startswith("_")
                 or k == "threshold_provenance")}}
        con.execute("UPDATE project_methodology SET recipe_version=?, params_json=?,"
                    " updated_at=? WHERE id=?",
                    (recipe["version"], json.dumps(params), db.now(), m["id"]))
        moved += 1
        note = recipe.get("upgrade", {}).get("note")
        if note:
            lost = [k for k in sorted(reset & set(old)) if old[k] != params.get(k)
                    and k != "threshold_provenance"]
            db.diagnostic(
                con, "METHOD_UPDATED", "info",
                f"{recipe['display_name']} works differently since version "
                f"{recipe['version']}. {note} Scores from before the update are not "
                "comparable with new ones; re-score the history to compare them."
                + (f" Set back to the new default: {', '.join(lost)}." if lost else ""),
                project_id=m["project_id"],
                detail={"recipe": recipe["id"], "from": m["recipe_version"],
                        "to": recipe["version"], "before": {k: old[k] for k in lost}})
    return moved


def verify_references(timeout: float = 20.0) -> dict:
    """Build-time check (spec §19): a citation that does not resolve is worse than no
    citation. Run via `python -m snitch.recipes`; non-zero exit fails the build."""
    import httpx
    out = {}
    with httpx.Client(timeout=timeout, follow_redirects=True) as c:
        for rid, r in REGISTRY.items():
            url = r["reference"]["url"]
            try:
                resp = c.head(url)
                if resp.status_code >= 400:
                    resp = c.get(url)
                # Some journal hosts return 403 to non-browser clients after doi.org
                # has successfully resolved the DOI. That proves the citation target
                # exists; treating the publisher's bot policy as a broken reference
                # makes otherwise reproducible Docker builds randomly fail.
                doi_resolved = (url.startswith("https://doi.org/") and
                                any(300 <= h.status_code < 400 for h in resp.history))
                out[rid] = {"url": url, "status": resp.status_code,
                            "ok": resp.status_code < 400 or doi_resolved}
                if doi_resolved and resp.status_code >= 400:
                    out[rid]["note"] = "DOI resolved; publisher blocks automated clients"
            except Exception as e:  # noqa: BLE001
                out[rid] = {"url": url, "ok": False, "error": str(e)}
    return out


if __name__ == "__main__":
    import sys
    res = verify_references()
    print(json.dumps(res, indent=2))
    sys.exit(0 if all(v["ok"] for v in res.values()) else 1)
