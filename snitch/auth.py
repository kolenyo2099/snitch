"""Who may use the API: this computer, or whoever knows the shared password.

* On a desk nothing is set up. Only the computer Snitch runs on gets in, and nothing is
  exposed.
* On a server ``ui.password`` is set, and everybody needs it, whatever address they seem to
  come from: behind a proxy on the same computer all of them seem to come from here. Signing
  in buys a cookie, because pictures, the map and download links cannot send headers."""
from __future__ import annotations
import functools
import hmac
import math
import os
import secrets
import threading
import time
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from . import config

V1 = "/api/v1"
COOKIE = "snitch_session"
_HERE = {"127.0.0.1", "::1", "localhost"}
#: Headers a proxy adds. What comes through one came from somewhere else.
_FORWARDED = ("x-forwarded-for", "x-forwarded-host", "x-real-ip", "forwarded")

#: Wrong passwords before a wait, and how long that wait is. It grows with every further one.
FREE_ATTEMPTS, WAIT_S, FORGET_S = 5, 60, 600
#: The same for all addresses together, because behind some proxies a visitor can claim any
#: address, and a new one for every attempt. It also bounds what has to be remembered.
ALL_ATTEMPTS = 100
#: client -> (wrong passwords in a row, when the last one came). In memory: this slows
#: guessing down, and a restart may forget it.
_wrong: dict[str, tuple[int, float]] = {}
_counting = threading.Lock()

router = APIRouter(prefix=V1)


def password() -> str | None:
    """A space before or after it is a slip of the hand, and gets lost in a header."""
    return str(config.get("ui.password") or "").strip() or None


@functools.lru_cache(maxsize=1)
def _key() -> bytes:
    """A secret of this installation, kept so that a restart signs nobody out."""
    path = os.path.join(config.data_dir(), "session.key")
    try:
        with open(path, "rb") as f:
            key = f.read()
        if len(key) == 32:
            return key
    except FileNotFoundError:
        pass
    key = secrets.token_bytes(32)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:
        f.write(key)
    return key


def _token(pw: str) -> str:
    """What the cookie holds. It depends on the password, so a leaked one is worthless once
    that changes, and on a secret. Without the secret anybody could work out the cookie for
    a guess and see whether it fits, as often as they like."""
    return hmac.new(_key(), b"snitch-session\0" + pw.encode(), "sha256").hexdigest()


def _sent(value: str | None) -> bytes:
    # Header values arrive as latin-1; turning them back gives the bytes that were sent.
    return (value or "").encode("latin-1", "replace")


def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


def _is_here(address: str | None) -> bool:
    return (urlsplit(f"//{address}").hostname or "") in _HERE if address else False


def _looks_local(request: Request) -> bool:
    """Whether everything about this request says that a page of Snitch itself sent it, opened
    on the computer Snitch runs on.

    The address of the caller is not enough. Any website can make a visitor's browser call
    localhost, or a name of its own that points there, so what the browser says about the
    page and the address it used must fit too. A proxy that says nothing about its visitors
    still passes on which page sent them, or speaks a version of HTTP that no browser does."""
    if not _is_here(_client(request)) or request.scope.get("http_version") == "1.0" \
            or any(h in request.headers for h in _FORWARDED):
        return False
    pages = (request.headers.get(h) for h in ("origin", "referer"))
    return _is_here(request.headers.get("host")) and all(
        page is None or _is_here(urlsplit(page).netloc) for page in pages)


def _here_is_enough(chosen: bool | None, pw: str | None) -> bool:
    """Whether this computer gets in without a password. Unless somebody has said so, only as
    long as there is none."""
    return pw is None if chosen is None else chosen


def from_here(request: Request) -> bool:
    """Lets a page in because of where it was opened."""
    return _here_is_enough(config.get("ui.trust_local"), password()) and _looks_local(request)


def _wait(who: str, now: float) -> float:
    """Seconds until this address may try a password again."""
    for client, (_, at) in list(_wrong.items()):
        if now - at > FORGET_S:
            del _wrong[client]
    count, last = _wrong.get(who, (0, 0.0))
    until = 0.0
    if count >= FREE_ATTEMPTS:
        until = last + min(WAIT_S * (count - FREE_ATTEMPTS + 1), FORGET_S)
    if sum(n for n, _ in _wrong.values()) >= ALL_ATTEMPTS:
        until = max(until, min(at for _, at in _wrong.values()) + FORGET_S)
    return until - now


def _wrong_password(request: Request, given: bytes, pw: str) -> HTTPException | None:
    """Try a password: None if it is the right one. Every way to send one leads through
    here. Were only one of them slowed down, guessing would take another."""
    who, now = _client(request), time.time()
    with _counting:
        wait = _wait(who, now)
        if wait > 0:
            wait = math.ceil(wait)
            return HTTPException(429, f"Too many attempts. Try again in {wait} seconds.",
                                 headers={"Retry-After": str(wait)})
        if hmac.compare_digest(given, pw.encode()):
            _wrong.pop(who, None)
            return None
        _wrong[who] = (_wrong.get(who, (0, 0.0))[0] + 1, now)
    return HTTPException(401, "That is not the password.")


def _refusal(request: Request) -> HTTPException | None:
    """Why this request does not get in, or None if it does."""
    if from_here(request):
        return None
    pw = password()
    if pw is None:
        return HTTPException(403, (
            "No password is set, so Snitch only answers on the computer it runs on. Set one "
            "there under Settings, or with SNITCH_UI__PASSWORD."
            if _here_is_enough(config.get("ui.trust_local"), pw) else
            "No password is set, so nobody can sign in. Set SNITCH_UI__PASSWORD (with Docker: "
            "in the file .env) and start Snitch again."))
    if hmac.compare_digest(_sent(request.cookies.get(COOKIE)), _token(pw).encode()):
        return None
    if "x-snitch-password" in request.headers:
        return _wrong_password(request, _sent(request.headers["x-snitch-password"]), pw)
    return HTTPException(401, "Sign in first.")


def shuts_out(request: Request, changes: dict) -> dict[str, str]:
    """Which of these settings would leave nobody able to get in, or not the person who is
    changing them, and why. What a click has locked, only the settings file can open."""
    mine = [k for k in ("ui.password", "ui.trust_local") if k in changes]
    pw, local = (changes.get(k, config.get(k)) for k in ("ui.password", "ui.trust_local"))
    enough = _here_is_enough(local, None)
    if not mine or pw or (enough and _looks_local(request)):
        return {}
    why = ("Without a password only the computer Snitch runs on gets in, and this is another "
           "one." if enough else "Nobody could get in any more. Set a password first.")
    return dict.fromkeys(mine, why)


def _give_cookie(response: Response, request: Request, pw: str) -> None:
    response.set_cookie(COOKIE, _token(pw), httponly=True, samesite="lax", path="/",
                        secure=request.url.scheme == "https", max_age=30 * 24 * 3600)


def stay_in(request: Request, response: Response) -> None:
    """A new password signs everybody out, but not the person who has just set it."""
    pw = password()
    if pw:
        _give_cookie(response, request, pw)


def _path(request: Request) -> str:
    """The path as the routes see it. Started with ``--root-path``, a server puts that in
    front of every path, and "/snitch/api/…" does not start with "/api"."""
    path, root = request.scope["path"], request.scope.get("root_path", "").rstrip("/")
    return path[len(root):] if root and path.startswith(f"{root}/") else path


async def gate(request: Request, call_next):
    """Everything under /api needs one of the two. The page itself holds no data."""
    path = _path(request)
    why = _refusal(request) if (path.startswith("/api") and
                                not path.startswith(f"{V1}/auth/")) else None
    if why is None:
        out = await call_next(request)
    elif path == f"{V1}/health":
        # Uptime probes cannot sign in. They learn that the server is up, and no more.
        out = JSONResponse({"ok": True})
    else:
        out = JSONResponse({"detail": why.detail}, status_code=why.status_code,
                           headers=why.headers)
    # Another page must not show this one inside itself and collect the clicks.
    out.headers["X-Frame-Options"] = "DENY"
    out.headers["Content-Security-Policy"] = "frame-ancestors 'none'"
    out.headers["X-Content-Type-Options"] = "nosniff"
    return out


class LoginIn(BaseModel):
    password: str


@router.post("/auth/login")
def login(body: LoginIn, request: Request):
    pw = password()
    if pw is None:
        raise HTTPException(400, "No password is set on this installation.")
    wrong = _wrong_password(request, body.password.strip().encode(), pw)
    if wrong:
        raise wrong
    out = JSONResponse({"ok": True})
    _give_cookie(out, request, pw)
    return out


@router.get("/auth/status")
def session(request: Request):
    """Whether this browser is in, what it can do if not, and whether signing out would
    mean anything."""
    why = _refusal(request)
    return {"in": why is None, "password_set": password() is not None,
            "local": from_here(request), "why": why.detail if why else None}


@router.post("/auth/logout")
def logout():
    out = JSONResponse({"ok": True})
    out.delete_cookie(COOKIE, path="/")
    return out
