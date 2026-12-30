"""Radar images of a place, as the experiments keep them: read once from the archive, then used
again and again. One file per place in ``data/``, which is not part of the repository."""
from __future__ import annotations

import fcntl
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from affine import Affine

HERE = Path(__file__).resolve().parent
DATA, RESULTS = HERE / "data", HERE / "results"
sys.path.insert(0, str(HERE.parent))        # Snitch itself

BANDS = ("VV", "VH")
#: No data, in the files.
NOTHING = -32768


@dataclass
class Place:
    name: str
    at: list[datetime]
    orbit: np.ndarray
    ids: list[str]
    #: Echo in thousandths of the decimal logarithm of its power, by band: image, row, column.
    stored: dict[str, np.ndarray]
    transform: Affine
    crs: str
    area: dict
    #: The day the fighting began. In a quiet town, the day that is taken for it.
    change: datetime

    @classmethod
    def load(cls, name: str, faults: bool = False) -> "Place":
        """Without the images that Snitch leaves out, unless their ``faults`` are what it is
        about."""
        z = np.load(DATA / f"{name}.npz")
        at, ids = [moment(a) for a in z["at"]], [str(i) for i in z["ids"]]
        use = [i for i in range(len(at)) if faults or not fault(ids[i], at[i])]
        return cls(name, [at[i] for i in use], z["orbit"].astype(int)[use],
                   [ids[i] for i in use], {b: z[b][use] for b in BANDS},
                   Affine(*z["T"]), str(z["crs"]), json.loads(str(z["aoi"])),
                   moment(str(z["war"])[:10]))

    def power(self, band: str, i: int) -> np.ndarray:
        """One image as Snitch reads it: linear power, NaN where nothing was recorded."""
        stored = self.stored[band][i]
        power = np.where(stored == NOTHING, np.nan, 10 ** (stored.astype("float32") / 1000))
        power[power < 1e-4] = np.nan        # weaker than the radar can measure
        return power.astype("float32")

    def satellite(self, i: int) -> str:
        return self.ids[i][:3]


def fault(scene_id: str, at: datetime) -> bool:
    """Whether the clock of that satellite is known to have been wrong just then."""
    from snitch import constellation    # not before replay.py has settled which copy of Snitch
    return constellation.fault(SimpleNamespace(scene_id=scene_id, at=at)) is not None


def moment(text) -> datetime:
    at = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    return at if at.tzinfo else at.replace(tzinfo=timezone.utc)


def write_result(name: str, key: str, value) -> None:
    """Add one entry to a file of results, so that every number in the log can be looked up.
    Several experiments may do that at the same time."""
    RESULTS.mkdir(exist_ok=True)
    path, lock = RESULTS / name, os.open(RESULTS, os.O_RDONLY)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        known = json.loads(path.read_text()) if path.exists() else {}
        known[key] = value
        path.write_text(json.dumps(dict(sorted(known.items())), indent=1) + "\n")
    finally:
        os.close(lock)
