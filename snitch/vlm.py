"""Optional, isolated vision-language explanation layer, for a model people run themselves.

This module can only add prose after an alert decision and never receives authority to
change the run, severity, confidence, geometry, or notification decision.
"""
from __future__ import annotations
import base64
import time

import httpx

from . import artifacts, config, db
from .fetch import why
from .log import log

#: Seconds until a model that did not answer is asked again. One night can bring many alerts,
#: and none of them should have to wait for it.
ASK_AGAIN = 1800
#: (address, model) -> not before then.
_not_before: dict[tuple, float] = {}


def _data_url(blob: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(blob).decode("ascii")


def describe(con, chip_ids: dict, deterministic_summary: str) -> str | None:
    """What the model sees on the pictures of a change, or None. If it cannot be asked, or
    does not answer, that is a problem on the page and holds up nothing."""
    if not config.get("explanations.vlm_enabled", False):
        db.resolve(con, None, "VISION_MODEL")
        return None
    endpoint = config.get("explanations.vlm_endpoint")
    model = config.get("explanations.vlm_model")
    ids = [chip_ids.get(k) for k in ("before", "after", "overlay")]
    # config.yaml is not checked when it is saved.
    unfit = ("no address is filled in" if not endpoint else "no name is filled in" if not model
             else "its address must be https, or in your own network"
             if not config.nobody_listens(endpoint) else None)
    if unfit:
        _problem(con, unfit)
        return None
    if not all(ids) or time.monotonic() < _not_before.get((endpoint, model), 0.0):
        return None
    try:
        text = _ask(endpoint, model, [artifacts.read(con, i) for i in ids],
                    deterministic_summary)
    except Exception as e:  # noqa: BLE001 - optional prose is never in the way of an alert
        _not_before[endpoint, model] = time.monotonic() + ASK_AGAIN
        _problem(con, why(e))
        return None
    db.resolve(con, None, "VISION_MODEL")
    return text


def _problem(con, reason: str) -> None:
    log.warning("no description by the vision model", extra={"extra": {"error": reason}})
    db.condition(con, "VISION_MODEL", "warning",
                 f"The vision model does not describe any changes: {reason}.")


def _ask(endpoint: str, model: str, pictures: list[bytes], deterministic_summary: str) -> str:
    content = [{"type": "text", "text": (
        "Describe only visually apparent differences that support or qualify this "
        "deterministic satellite-change summary. Do not assign confidence, severity, "
        "or decide whether change occurred. State uncertainty plainly. Summary: "
        + deterministic_summary)}]
    for label, png in zip(("Before", "After", "Change overlay"), pictures):
        content += [{"type": "text", "text": label},
                    {"type": "image_url",
                     "image_url": {"url": _data_url(png), "detail": "low"}}]
    with httpx.Client(timeout=45) as client:
        response = client.post(endpoint, json={
            "model": model, "temperature": 0,
            "messages": [{"role": "user", "content": content}]})
        response.raise_for_status()
    try:
        return response.json()["choices"][0]["message"]["content"].strip()
    except (ValueError, LookupError, TypeError, AttributeError):
        raise ValueError("what answers at its address is no such model") from None
