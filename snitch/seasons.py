"""What a piece of ground normally looks like on a given day of the year.

One smooth yearly curve per pixel, fitted to the dates on which the pixel was seen, and how
far those dates normally stray from it. Medians per calendar month would rest on one or two
images each, and would call the next one a change."""
from __future__ import annotations

import numpy as np

YEAR = 365.25
#: Fewer clear dates than this say nothing about what is normal.
MIN_DATES = 5


def basis(days) -> np.ndarray:
    turn = 2 * np.pi * np.asarray(days, "float64") / YEAR
    return np.stack([np.ones_like(turn), np.cos(turn), np.sin(turn)], axis=1)


def quantile(values: np.ndarray, q: float) -> np.ndarray:
    """Along the dates, ignoring gaps. NumPy's own version does this one pixel at a time."""
    ordered = np.sort(values, axis=0)               # gaps go last
    count = np.isfinite(values).sum(axis=0)
    at = np.clip(np.round(q * (count - 1)).astype(int), 0, None)
    return np.take_along_axis(ordered, at[None], axis=0)[0]


def curves(X: np.ndarray, series: list[np.ndarray], keep: np.ndarray) -> np.ndarray:
    """One yearly curve per pixel and series, over the dates in ``keep``: coefficients as
    (series, terms, pixels)."""
    terms, used = X.shape[1], keep.astype("float32")
    squares = np.einsum("ti,tj->ijt", X, X).reshape(terms * terms, -1).astype("float32")
    left = (squares @ used).T.reshape(-1, terms, terms)
    # The seasonal terms stay near zero unless enough dates speak for them: a site only ever
    # seen in summer says nothing about its winter.
    left = left + np.diag([1e-6, 0.5, 0.5]).astype("float32")
    right = np.stack([X.T.astype("float32") @ np.where(keep, y, 0) for y in series], -1)
    return np.linalg.solve(left, right.transpose(1, 0, 2)).transpose(2, 1, 0)


def learn(days, values: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The curve of one quantity, and its normal spread around it. ``values`` is (dates,
    rows, columns) with gaps as NaN. NaN where a pixel was seen too rarely."""
    X, shape = basis(days), values.shape[1:]
    y = values.reshape(len(values), -1).astype("float32")
    seen = keep = np.isfinite(y)
    for _ in range(3):
        coef = curves(X, [y], keep)[0]
        with np.errstate(invalid="ignore"):
            off = np.abs(y - X.astype("float32") @ coef)
            # Few dates lie closer to a curve that was fitted to them than the next will.
            dates = keep.sum(axis=0)
            spread = (1.4826 * quantile(np.where(seen, off, np.nan), 0.5)
                      * np.sqrt(dates / np.maximum(dates - 3, 1)))
            keep = seen & (off <= 3 * spread + 1e-6)    # an odd date must not bend it
    unknown = keep.sum(axis=0) < MIN_DATES
    coef[:, unknown], spread[unknown] = np.nan, np.nan
    return (coef.reshape(-1, *shape).astype("float32"),
            spread.reshape(shape).astype("float32"))


def expected(coef: np.ndarray, day: float) -> np.ndarray:
    return np.einsum("i,ihw->hw", basis([day])[0].astype("float32"), coef)
