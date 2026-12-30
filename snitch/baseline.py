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
    arrays are read from disk as they are touched.

    ``packed`` stores reflectance the way the satellite's own files do, as whole
    ten-thousandths, in half the space."""

    GAP = -32768

    def __init__(self, bands, packed: bool = False):
        self.days: list[float] = []
        self.shape: tuple | None = None
        self.packed = packed
        self._files = {b: tempfile.TemporaryFile() for b in bands}

    def __len__(self) -> int:
        return len(self.days)

    def __contains__(self, band: str) -> bool:
        return band in self._files

    def _pack(self, plane: np.ndarray) -> np.ndarray:
        if not self.packed:
            return plane
        whole = np.round(np.clip(plane, -3.2, 3.2) * 10000)
        return np.where(np.isfinite(plane), whole, self.GAP).astype("int16")

    def _unpack(self, stored: np.ndarray) -> np.ndarray:
        if not self.packed:
            return stored
        return np.where(stored == self.GAP, np.nan, stored * np.float32(1e-4)) \
            .astype("float32")

    def _open(self, band: str, mode: str = "r") -> np.memmap:
        f = self._files[band]
        f.flush()
        return np.memmap(f, "int16" if self.packed else "float32", mode,
                         shape=(len(self), *self.shape))

    def add(self, day: float, data: dict) -> None:
        for band, f in self._files.items():
            plane = np.asarray(data[band], "float32")
            if self.shape not in (None, plane.shape):
                raise ValueError(f"scene grid {plane.shape} does not match {self.shape}")
            self.shape = plane.shape
            f.write(self._pack(plane).tobytes())
        self.days.append(day)

    def order(self) -> list[int]:
        """Positions of the scenes, oldest first. They may have been added in any order."""
        return [int(i) for i in np.argsort(self.days, kind="stable")]

    def scene(self, i: int) -> dict:
        """All bands of one scene, whole."""
        return {b: self._unpack(np.array(self._open(b)[i])) for b in self._files}

    def blank(self, i: int, where: np.ndarray) -> None:
        """Take ground out of one scene, as if it had never been seen."""
        for band in self._files:
            plane = self._open(band, "r+")
            plane[i][where] = self.GAP if self.packed else np.nan
            plane.flush()

    def read(self, rows: slice = slice(None), only=None) -> list[tuple[float, dict]]:
        planes = {b: self._unpack(self._open(b)[:, rows]) for b in only or self._files}
        return [(self.days[i], {b: v[i] for b, v in planes.items()}) for i in self.order()]

    def sample(self, where: np.ndarray | None = None, block: int = 5,
               most: int = 40_000) -> list[tuple[float, dict]]:
        """Every scene in coarse, as the means of blocks of pixels: enough to judge scenes
        as a whole. Blocks and not single pixels, which are mostly noise in a radar image. On
        a large site only every n-th block is used. ``where`` leaves all other ground out."""
        rows, cols = (max(1, n // block) for n in self.shape)
        high, wide = min(block, self.shape[0]), min(block, self.shape[1])
        step = max(1, int(np.ceil(np.sqrt(rows * cols / most))))
        out = []
        for i in self.order():
            coarse = {}
            for band, plane in self.scene(i).items():
                if where is not None:
                    plane = np.where(where, plane, np.nan)
                blocks = plane[:rows * high, :cols * wide].reshape(rows, high, cols, wide)
                blocks = blocks[::step, :, ::step]
                seen = np.isfinite(blocks)
                with np.errstate(invalid="ignore", divide="ignore"):
                    coarse[band] = (np.where(seen, blocks, 0).sum(axis=(1, 3))
                                    / seen.sum(axis=(1, 3))).astype("float32")
            out.append((self.days[i], coarse))
        return out

    def close(self) -> None:
        for f in self._files.values():
            f.close()


def fit(fitter, stack: Stack, budget: int = 128 << 20, only=None, reach: int = 0) -> dict:
    """Run ``fitter(scenes)`` over the stack, a strip of rows at a time.

    Methods learn each pixel on its own, so strips give the same answer as the whole. One
    that also looks at the surroundings says how many pixels far with ``reach``, and one that
    needs something about whole scenes takes it from ``stack.sample()`` beforehand.
    ``only`` names the bands it needs, if not all."""
    height, width = stack.shape
    row_bytes = len(stack) * width * 4 * len(only or stack._files)
    step = max(1, budget // row_bytes)
    parts = []
    for top in range(0, height, step):
        above = min(reach, top)
        part = fitter(stack.read(slice(top - above, top + step + reach), only))
        rows = slice(above, above + step)
        for group in ("coef", "sigma"):
            part[group] = {name: plane[..., rows, :] for name, plane in part[group].items()}
        parts.append(part)
    out = dict(parts[0])
    for group in ("coef", "sigma"):
        out[group] = {name: np.concatenate([p[group].pop(name) for p in parts], axis=-2)
                      for name in [*out[group]]}
    return out


SKY = "sky."


def save(con, baseline: dict, crs: str, transform, observation_ids: list[int],
         date_range: tuple[str, str], detector_id: str, detector_version: str,
         adapter: str | None = None, settings: dict | None = None, **notes) -> int:
    """``notes`` is whatever else the method that learned it wants to remember about it."""
    names, planes = [], []
    # The site's look in clear weather travels with the baseline, under names of its own.
    for prefix, part in (("", baseline), (SKY, baseline.get("sky"))):
        if part is None:
            continue
        for idx in sorted(part["coef"]):
            for k, plane in enumerate(part["coef"][idx]):
                names.append(f"{prefix}{idx}:coef{k}")
                planes.append(plane)
        for idx in sorted(part["sigma"]):
            names.append(f"{prefix}{idx}:sigma")
            planes.append(part["sigma"][idx])
    meta = {"bands": names, "n_obs": baseline["n_obs"], "day0": baseline["day0"],
            "observation_ids": observation_ids,
            "fitted_from": date_range[0], "fitted_to": date_range[1],
            "detector_id": detector_id, "detector_version": detector_version,
            # Those that shaped it. Whatever is compared with it has to use the same.
            "settings": settings or {},
            # What the method knows about whole images, and not of each place.
            "darkest": baseline.get("darkest"),
            # The serving adapter: compared against each run's adapter so a run fed
            # by a different source than its baseline is flagged
            # (PROVENANCE_DISCONTINUITY). Baselines fitted before this field existed
            # read as unknown, which matches every adapter rather than failing.
            "adapter": adapter, **{k: v for k, v in notes.items() if v is not None}}
    return artifacts.put_cog(con, planes, crs, transform, meta=meta)


def meta(con, artifact_id: int | None) -> dict | None:
    """What is known about a baseline, without the numbers themselves."""
    row = con.execute("SELECT meta_json FROM artifact WHERE id=?", (artifact_id,)).fetchone()
    return json.loads(row["meta_json"]) if row else None


def outdated(spec, about: dict) -> bool:
    """Learned by an earlier version of the method, which described normal in other terms."""
    return (about.get("detector_id"), about.get("detector_version")) != (spec.id, spec.version)


def load(con, artifact_id: int) -> dict:
    import rasterio
    row = con.execute("SELECT meta_json FROM artifact WHERE id=?",
                      (artifact_id,)).fetchone()
    meta = json.loads(row["meta_json"])
    out = {"n_obs": meta["n_obs"], "day0": meta["day0"], "coef": {}, "sigma": {}, "sky": None,
           "meta": meta}
    if meta.get("darkest") is not None:
        out["darkest"] = meta["darkest"]
    sky = {"coef": {}, "sigma": {}}
    coefs: dict[str, list[int]] = {}
    with rasterio.open(artifacts.local_path(con, artifact_id)) as src:
        for n, name in enumerate(meta["bands"], 1):
            idx, part = name.split(":")
            if part == "sigma":
                (sky if idx.startswith(SKY) else out)["sigma"][idx.removeprefix(SKY)] = \
                    src.read(n)
            else:
                coefs.setdefault(idx, []).append(n)
        for idx, planes in coefs.items():
            (sky if idx.startswith(SKY) else out)["coef"][idx.removeprefix(SKY)] = \
                src.read(planes)
    if sky["coef"]:
        out["sky"] = sky
    return out
