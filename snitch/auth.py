"""Who may use the API: this computer, or whoever knows the shared password.

* On a desk nothing is set up. Only the computer Snitch runs on gets in, and nothing is
  exposed.
* On a server ``ui.password`` is set and ``ui.trust_local`` is off. Signing in buys a
  cookie, because pictures, the map and download links cannot send headers."""
from __future__ import annotations
import hmac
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
#: client -> (wrong passwords in a row, when the last one came). In memory: this slows
#: guessing down, and a restart may forget it.
_wrong: dict[str, tuple[int, float]] = {}

router = APIRouter(prefix=V1)


def password() -> str | None:
    value = config.get("ui.password")
    return str(value) if value not in (None, "") else None


def _token(pw: str) -> str:
    # Derived from the password, so a leaked cookie is worthless once that changes.
    return hmac.new(pw.encode(), b"snitch-session-v1", "sha256").hexdigest()


def _same(given: str, wanted: str) -> bool:
    # Header values arrive as latin-1; turning them back gives the bytes that were sent.
    return hmac.compare_digest(given.encode("latin-1", "replace"), wanted.encode())


def _client(request: Request) -> str:
    return request.client.host if request.client else "?"


def _is_here(address: str | None) -> bool:
    return (urlsplit(f"//{address}").hostname or "") in _HERE if address else False


def from_here(request: Request) -> bool:
    """A page of Snitch itself, opened on the computer it runs on.

    The address of the caller is not enough. Any website can make a visitor's browser call
    localhost, or a name of its own that points there, so what the browser says about the
    page and the address it used must fit too."""
    if not config.get("ui.trust_local", True) or not _is_here(_client(request)):
        return False
    if any(h in request.headers for h in _FORWARDED):
        return False
    origin = request.headers.get("origin")
    return _is_here(request.headers.get("host")) and (
        origin is None or _is_here(urlsplit(origin).netloc))


def trusted(request: Request) -> bool:
    if from_here(request):
        return True
    pw = password()
    if not pw:
        return False
    return _same(request.headers.get("x-snitch-password") or "", pw) or \
        _same(request.cookies.get(COOKIE) or "", _token(pw))


def _refusal() -> tuple[int, str]:
    if password() is not None:
        return 401, "Sign in first."
    if config.get("ui.trust_local", True):
        return 403, ("No password is set, so Snitch only answers on the computer it runs on. "
                     "Set one there under Settings, or with SNITCH_UI__PASSWORD.")
    return 403, ("No password is set, so nobody can sign in. Set SNITCH_UI__PASSWORD (with "
                 "Docker: in the file .env) and start Snitch again.")


def shuts_out(request: Request, changes: dict) -> dict[str, str]:
    """Which of these settings would leave nobody able to get in, or not the person who is
    changing them, and why. What a click has locked, only the settings file can open."""
    mine = [k for k in ("ui.password", "ui.trust_local") if k in changes]
    pw, local = (changes.get(k, config.get(k)) for k in ("ui.password", "ui.trust_local"))
    if not mine or pw or (local and from_here(request)):
        return {}
    why = ("Without a password only the computer Snitch runs on gets in, and this is another "
           "one." if local else "Nobody could get in any more. Set a password first.")
    return dict.fromkeys(mine, why)


def _give_cookie(response: Response, request: Request, pw: str) -> None:
    response.set_cookie(COOKIE, _token(pw), httponly=True, samesite="lax", path="/",
                        secure=request.url.scheme == "https", max_age=30 * 24 * 3600)


def stay_in(request: Request, response: Response) -> None:
    """A new password signs everybody out, but not the person who has just set it."""
    pw = password()
    if pw and COOKIE in request.cookies:
        _give_cookie(response, request, pw)


async def gate(request: Request, call_next):
    """Everything under /api needs one of the two. The page itself holds no data."""
    path = request.url.path
    if not path.startswith("/api") or path.startswith(f"{V1}/auth/") or trusted(request):
        return await call_next(request)
    if path == f"{V1}/health":
        # Uptime probes cannot sign in. They learn that the server is up, and no more.
        return JSONResponse({"ok": True})
    status, why = _refusal()
    return JSONResponse({"detail": why}, status_code=status)


class LoginIn(BaseModel):
    password: str


@router.post("/auth/login")
def login(body: LoginIn, request: Request):
    pw = password()
    if pw is None:
        raise HTTPException(400, "No password is set on this installation.")
    who, now = _client(request), time.time()
    for client, (_, at) in list(_wrong.items()):
        if now - at > FORGET_S:
            del _wrong[client]
    count, last = _wrong.get(who, (0, 0.0))
    if count >= FREE_ATTEMPTS:
        wait = last + min(WAIT_S * (count - FREE_ATTEMPTS + 1), FORGET_S) - now
        if wait > 0:
            raise HTTPException(429, f"Too many attempts. Try again in {wait:.0f} seconds.",
                                headers={"Retry-After": f"{wait:.0f}"})
    if not hmac.compare_digest(body.password.encode(), pw.encode()):
        _wrong[who] = (count + 1, now)
        raise HTTPException(401, "That is not the password.")
    _wrong.pop(who, None)
    out = JSONResponse({"ok": True})
    _give_cookie(out, request, pw)
    return out


@router.get("/auth/status")
def session(request: Request):
    """Whether this browser is in, what it can do if not, and whether signing out would
    mean anything."""
    is_in = trusted(request)
    return {"in": is_in, "password_set": password() is not None, "local": from_here(request),
            "why": None if is_in else _refusal()[1]}


@router.post("/auth/logout")
def logout():
    out = JSONResponse({"ok": True})
    out.delete_cookie(COOKIE, path="/")
    return out
