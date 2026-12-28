"""Asking servers that have bad days: files that break off, services that are overloaded.

A monitor runs for months. Whatever goes wrong with one request has to cost that request, not
the image, and must never be remembered as an answer."""
from __future__ import annotations
import random
import time

import httpx

#: For every file read over the network. A read that hangs would park the worker for good. GDAL
#: remembers what it has downloaded for as long as the process lives, be it half a file, "not
#: found" or "busy": without the last line an image that failed once fails until the next
#: restart, and no retry ever reaches the server.
GDAL_OPTIONS = {"GDAL_DISABLE_READDIR_ON_OPEN": "EMPTY_DIR", "GDAL_HTTP_TIMEOUT": 60,
                "GDAL_HTTP_CONNECTTIMEOUT": 20, "GDAL_HTTP_MAX_RETRY": 4,
                "GDAL_HTTP_RETRY_DELAY": 2,
                "CPL_VSIL_CURL_NON_CACHED": "/vsicurl/:/vsis3/:/vsigs/"}

#: Seconds until a file that could not be read is asked for once more.
SECOND_TRY = 2


def patiently(send, attempts: int = 4) -> httpx.Response:
    """What ``send()`` is answered, waiting out the moments when the other side is overloaded
    or the line is down. The waits differ a little, or everybody who was turned away would
    be back in the same instant."""
    for left in reversed(range(attempts)):
        wait = 2.0 ** (attempts - 1 - left)
        try:
            r = send()
            if r.status_code not in (429, 500, 502, 503, 504) or not left:
                return r
            asked = r.headers.get("Retry-After", "")
            wait = float(asked) if asked.isdigit() else wait
        except httpx.TransportError:
            if not left:
                raise
        time.sleep(min(wait, 30.0) + random.uniform(0, 0.5))
    raise ValueError("attempts must be at least 1")


def twice(read, what: str):
    """``read()``, and once more if that fails: downloads do break off. ``what`` is the file
    in the words of the message somebody gets if it fails again."""
    from rasterio.errors import RasterioError
    try:
        return read()
    except RasterioError:
        time.sleep(SECOND_TRY)
    try:
        return read()
    except RasterioError as e:
        raise RuntimeError(f"{what} could not be read: {why(e)}") from e


def why(e: BaseException) -> str:
    """What became of a request, for somebody who wants to know whom to blame."""
    if isinstance(e, httpx.HTTPStatusError):
        return f"answered {e.response.status_code} {e.response.reason_phrase}".rstrip()
    if isinstance(e, httpx.TimeoutException):
        return "no answer in time"
    if isinstance(e, httpx.TransportError):
        return "no connection"
    while (first := e.__cause__ or e.__context__) and type(e).__module__.startswith("rasterio"):
        e = first           # GDAL says what happened in the first of several
    return str(e) or type(e).__name__
