"""Content-addressed artifact store. Immutable once written."""
import hashlib, json, os, shutil, tempfile
from datetime import datetime, timedelta, timezone

import numpy as np

from .config import data_dir
from .db import now


#: Below this, new images can no longer be stored.
MIN_FREE_BYTES = 1_000_000_000


def _root() -> str:
    return os.path.join(data_dir(), "artifacts")


def path_for(sha: str) -> str:
    return os.path.join(_root(), sha[:2], sha[2:4], sha + ".bin")


def put_bytes(con, blob: bytes, media_type: str, meta: dict | None = None) -> int:
    sha = hashlib.sha256(blob).hexdigest()
    dest = path_for(sha)
    row = con.execute("SELECT id FROM artifact WHERE sha256=?", (sha,)).fetchone()
    if row and os.path.exists(dest) and os.path.getsize(dest) == len(blob):
        return row["id"]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(dest))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())    # or a power cut leaves a record of an empty file
        os.replace(tmp, dest)       # atomic; artifacts are never edited in place
    except BaseException:           # a full disk must not fill up with halves as well
        os.unlink(tmp)
        raise
    if row:
        return row["id"]
    return con.execute(
        "INSERT INTO artifact(sha256, path, media_type, bytes, meta_json, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (sha, dest, media_type, len(blob), json.dumps(meta or {}), now())).lastrowid


def put_file(con, src: str, media_type: str, meta: dict | None = None) -> int:
    with open(src, "rb") as f:
        return put_bytes(con, f.read(), media_type, meta)


def put_cog(con, array: np.ndarray, crs: str, transform, meta: dict | None = None,
            nodata=np.nan) -> int:
    """Write a float32 GeoTIFF, one band or several, and store it.

    What it is goes into the file as well (tag ``snitch``). A raster copied out of the store
    then still says what it shows, and two baselines that happen to hold the same numbers are
    not taken for one, with the description of whichever came first."""
    import rasterio
    from rasterio.io import MemoryFile

    a = np.asarray(array)
    profile = dict(driver="GTiff", height=a.shape[-2], width=a.shape[-1],
                   count=1 if a.ndim == 2 else a.shape[0],
                   dtype="float32" if a.dtype != bool else "uint8",
                   crs=crs, transform=transform, tiled=True,
                   blockxsize=256, blockysize=256, compress="deflate")
    if a.dtype != bool:
        profile["nodata"] = nodata
    with MemoryFile() as mem:
        with mem.open(**profile) as dst:
            dst.write(a.astype(profile["dtype"]) if a.ndim == 3
                      else a.astype(profile["dtype"])[None])
            if meta:
                dst.update_tags(snitch=json.dumps(meta, sort_keys=True, default=str))
            dst.build_overviews([2, 4, 8], rasterio.enums.Resampling.average)
        blob = mem.read()
    return put_bytes(con, blob, "image/tiff; application=geotiff", meta)


def local_path(con, artifact_id: int) -> str | None:
    """Where this artifact lives *on this machine*.

    The store is content-addressed, so the path is a pure function of the digest and
    the current data directory. The `path` column records where it was first written
    — inside a container that is an absolute `/data/...` which does not resolve on
    the host, and vice versa. Deriving it instead keeps one database usable from
    both, and is what every reader must use.
    """
    row = con.execute("SELECT sha256 FROM artifact WHERE id=?", (artifact_id,)).fetchone()
    return path_for(row["sha256"]) if row else None


def read(con, artifact_id: int) -> bytes:
    return open(local_path(con, artifact_id), "rb").read()


def link_project(con, artifact_id: int, project_id: int, directory: str,
                 filename: str) -> str:
    """Expose an immutable artifact in the human-browsable per-project layout."""
    src = local_path(con, artifact_id)
    if not src:
        raise KeyError(f"artifact {artifact_id}")
    target_dir = os.path.join(data_dir(), "projects", str(project_id), directory)
    os.makedirs(target_dir, exist_ok=True)
    safe = "".join(c if c.isalnum() or c in "._-" else "_" for c in filename)
    target = os.path.join(target_dir, safe)
    if not os.path.exists(target):
        try:
            os.link(src, target)
        except OSError:
            shutil.copyfile(src, target)
    return target


def usage(con) -> dict:
    total = con.execute("SELECT COALESCE(SUM(bytes), 0) n FROM artifact").fetchone()["n"]
    return {"artifact_bytes": total, "disk_free_bytes": _free()}


def _free() -> int:
    return shutil.disk_usage(data_dir()).free if os.path.isdir(data_dir()) else 0


def too_little_room() -> str | None:
    """What to say when the disk is all but full."""
    free = _free()
    return (None if free >= MIN_FREE_BYTES else
            f"Only {free / 1e9:.1f} GB of disk space is left where Snitch keeps its data.")


#: Where records keep the ids of artifacts.
_REFERENCES = {
    "project": ("baseline_artifact_id",),
    "project_methodology": ("baseline_artifact_id", "backtest_baseline_id"),
    "run": ("score_raster_id", "mask_raster_id"),
    "alert": ("before_chip_id", "after_chip_id", "overlay_chip_id")}
_IN_JSON = {"project": ("params_json",), "project_methodology": ("params_json",),
            "run": ("params_json", "summary_json"), "observation": ("picture_json",),
            "alert": ("photographs_json",)}


def _ids(value, named: bool = False):
    """Artifact ids inside a JSON document: anything under a key that says it is one."""
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _ids(v, named or k.endswith("artifact_id")
                            or k in ("calibration_chips", "mask_layers"))
    elif isinstance(value, list):
        for v in value:
            yield from _ids(v, named)
    elif named and isinstance(value, int) and not isinstance(value, bool):
        yield value


def gc(con, dry_run: bool = True) -> dict:
    """Delete artifacts referenced by zero records. User-invoked only (spec §3.2)."""
    refs = set()
    for table, columns in _REFERENCES.items():
        for c in columns:
            refs |= {r[0] for r in con.execute(
                f"SELECT {c} FROM {table} WHERE {c} IS NOT NULL")}
    for table, columns in _IN_JSON.items():
        for c in columns:
            for row in con.execute(f"SELECT {c} FROM {table} WHERE {c} IS NOT NULL"):
                refs.update(_ids(json.loads(row[0])))
    # Files are stored before the record that refers to them is written: a baseline while
    # it is being fitted, pictures while the model describes them. Leave the last day alone.
    cutoff = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    orphans = [r for r in con.execute(
        "SELECT id, sha256, bytes FROM artifact WHERE created_at < ?", (cutoff,)).fetchall()
        if r["id"] not in refs]
    if not dry_run:
        links = _links()
        for r in orphans:
            path = path_for(r["sha256"])
            con.execute("DELETE FROM artifact WHERE id=?", (r["id"],))
            if os.path.exists(path):
                at = os.stat(path)
                # The per-project folders hold the same file under another name, and it
                # takes up its space until the last name is gone.
                for name in (path, *links.get((at.st_dev, at.st_ino), ())):
                    os.remove(name)
    return {"dry_run": dry_run, "count": len(orphans),
            "bytes": sum(r["bytes"] for r in orphans)}


def _links() -> dict[tuple, list[str]]:
    out: dict[tuple, list[str]] = {}
    for folder, _, names in os.walk(os.path.join(data_dir(), "projects")):
        for name in names:
            path = os.path.join(folder, name)
            at = os.stat(path)
            if at.st_nlink > 1:
                out.setdefault((at.st_dev, at.st_ino), []).append(path)
    return out
