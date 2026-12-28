"""Baselines: fitting without running out of memory, and storage as a multi-band COG plus
a JSON sidecar (spec §7.1)."""
import json
import tempfile

import numpy as np

from . import artifacts


class Stack:
    """The scenes a baseline is learned from, kept in temporary files.

    Two or three years over a large site is several gigabytes, more than a home server has
    to spare. Methods still see ordinary ``(day, {band: array})`` pairs, oldest first; the
    arrays are read from disk as they are touched."""

    def __init__(self, bands):
        self.days: list[float] = []
        self.shape: tuple | None = None
        self._files = {b: tempfile.TemporaryFile() for b in bands}

    def __len__(self) -> int:
        return len(self.days)

    def add(self, day: float, data: dict) -> None:
        for band, f in self._files.items():
            plane = np.asarray(data[band], "float32")
            if self.shape not in (None, plane.shape):
                raise ValueError(f"scene grid {plane.shape} does not match {self.shape}")
            self.shape = plane.shape
            f.write(plane.tobytes())
        self.days.append(day)

    def read(self, rows: slice = slice(None)) -> list[tuple[float, dict]]:
        planes = {}
        for band, f in self._files.items():
            f.flush()
            planes[band] = np.memmap(f, "float32", "r", shape=(len(self), *self.shape))
        return [(self.days[i], {b: v[i, rows] for b, v in planes.items()})
                for i in np.argsort(self.days, kind="stable")]

    def close(self) -> None:
        for f in self._files.values():
            f.close()


def fit(fitter, stack: Stack, budget: int = 128 << 20, by_pixel: bool = True) -> dict:
    """Run ``fitter(scenes)`` over the stack, a strip of rows at a time.

    Almost every method learns each pixel on its own, so strips give the same answer as the
    whole. One that looks at a scene as a whole must say so with ``by_pixel=False``."""
    height, width = stack.shape
    row_bytes = len(stack) * width * 4 * len(stack._files)
    step = max(1, budget // row_bytes) if by_pixel else height
    parts = [fitter(stack.read(slice(top, top + step))) for top in range(0, height, step)]
    out = parts[0]
    for group in ("coef", "sigma"):
        out[group] = {name: np.concatenate([p[group][name] for p in parts], axis=-2)
                      for name in out[group]}
    return out


def save(con, baseline: dict, crs: str, transform, observation_ids: list[int],
         date_range: tuple[str, str], detector_id: str, detector_version: str,
         adapter: str | None = None) -> int:
    names, planes = [], []
    for idx in sorted(baseline["coef"]):
        coef = baseline["coef"][idx]
        for k in range(coef.shape[0]):
            names.append(f"{idx}:coef{k}")
            planes.append(coef[k])
        names.append(f"{idx}:sigma")
        planes.append(baseline["sigma"][idx])
    meta = {"bands": names, "harmonics": baseline["harmonics"],
            "n_obs": baseline["n_obs"], "day0": baseline["day0"],
            "observation_ids": observation_ids,
            "fitted_from": date_range[0], "fitted_to": date_range[1],
            "detector_id": detector_id, "detector_version": detector_version,
            # The serving adapter: compared against each run's adapter so a run fed
            # by a different source than its baseline is flagged
            # (PROVENANCE_DISCONTINUITY). Baselines fitted before this field existed
            # read as unknown, which matches every adapter rather than failing.
            "adapter": adapter}
    return artifacts.put_cog(con, np.stack(planes).astype("float32"), crs, transform,
                             meta=meta)


def load(con, artifact_id: int) -> dict:
    import rasterio
    row = con.execute("SELECT meta_json FROM artifact WHERE id=?",
                      (artifact_id,)).fetchone()
    meta = json.loads(row["meta_json"])
    with rasterio.open(artifacts.local_path(con, artifact_id)) as src:
        stack = src.read().astype("float32")
    out = {"harmonics": meta["harmonics"], "n_obs": meta["n_obs"],
           "day0": meta["day0"], "coef": {}, "sigma": {}, "meta": meta}
    coefs: dict[str, list] = {}
    for name, plane in zip(meta["bands"], stack):
        idx, part = name.split(":")
        if part == "sigma":
            out["sigma"][idx] = plane
        else:
            coefs.setdefault(idx, []).append(plane)
    for idx, planes in coefs.items():
        out["coef"][idx] = np.stack(planes)
    return out
