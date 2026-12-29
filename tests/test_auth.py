"""Who gets in. The API holds the places somebody is watching and the addresses of the
people they tell, so the way in is tested from the outside."""
import pytest

from snitch import auth, config

SITES = "/api/v1/projects"
PASSWORD = "contraseña segura"


@pytest.fixture
def locked(monkeypatch):
    """A server: a password, and nobody trusted for where they are."""
    monkeypatch.setenv("SNITCH_UI__PASSWORD", PASSWORD)
    monkeypatch.setenv("SNITCH_UI__TRUST_LOCAL", "false")
    config.config.cache_clear()


def test_without_a_password_only_this_computer_gets_in(client, visitor):
    assert client.get(SITES).status_code == 200
    r = visitor.get(SITES)
    assert r.status_code == 403 and "password" in r.json()["detail"]
    assert visitor.get("/api/v1/health").json() == {"ok": True}, "a probe learns no more"


def test_a_server_without_a_password_says_what_is_missing(client, monkeypatch):
    """Even at the computer it runs on: with Docker, everybody arrives from there."""
    monkeypatch.setenv("SNITCH_UI__TRUST_LOCAL", "false")
    config.config.cache_clear()
    r = client.get(SITES)
    assert r.status_code == 403 and ".env" in r.json()["detail"]
    assert client.get("/api/v1/auth/status").json()["why"] == r.json()["detail"]


@pytest.mark.parametrize("headers, why", [
    ({"origin": "https://evil.example"}, "another website is calling localhost"),
    ({"host": "evil.example"}, "a name that was pointed at this computer"),
    ({"x-forwarded-for": "203.0.113.7"}, "somebody behind a proxy on this computer"),
    ({"x-forwarded-for": "127.0.0.1"}, "somebody who says they are here"),
    ({"referer": "https://snitch.example.org/events"}, "a proxy that says nothing about them"),
])
def test_being_reached_from_this_computer_is_not_enough(client, headers, why):
    assert client.get(SITES, headers=headers).status_code == 403, why


def test_no_browser_speaks_the_first_version_of_http(client, monkeypatch):
    """A proxy that is not told otherwise does."""
    real = auth.gate.__globals__["_looks_local"]

    def old(request):
        request.scope["http_version"] = "1.0"
        return real(request)
    monkeypatch.setattr(auth, "_looks_local", old)
    assert client.get(SITES).status_code == 403


def test_the_page_itself_and_its_development_server_do_get_in(client):
    for page in ("http://localhost:8000", "http://localhost:5173", "http://127.0.0.1:8000"):
        for header in ("origin", "referer"):
            assert client.get(SITES, headers={header: page}).status_code == 200


@pytest.mark.parametrize("chosen, status", [(None, 401), ("true", 200), ("false", 401)])
def test_once_there_is_a_password_this_computer_needs_it_too(client, monkeypatch, chosen, status):
    """Behind a proxy on the same computer every visitor seems to come from here. So that has to
    be somebody's decision, and not what happens when nobody thinks of it."""
    monkeypatch.setenv("SNITCH_UI__PASSWORD", PASSWORD)
    if chosen:
        monkeypatch.setenv("SNITCH_UI__TRUST_LOCAL", chosen)
    config.config.cache_clear()
    assert client.get(SITES).status_code == status


@pytest.mark.parametrize("root", ["", "/snitch"])
def test_every_way_in_asks_for_the_password(server, locked, root):
    """Whatever prefix the server puts in front of its paths."""
    from fastapi.routing import APIRoute
    from fastapi.testclient import TestClient
    routes = [r for r in server.routes if isinstance(r, APIRoute)
              and not r.path.startswith("/api/v1/auth/") and r.path != "/api/v1/health"]
    assert len(routes) > 40
    with TestClient(server, base_url="http://localhost:8000", client=("127.0.0.1", 5),
                    root_path=root) as c:
        assert c.get(f"{root}/api/v1/health").json() == {"ok": True}
        for r in routes:
            for how in r.methods:
                for path in {r.path, root + r.path}:
                    got = c.request(how, path.replace("{", "").replace("}", ""))
                    assert got.status_code == 401, f"{how} {path}"
        assert c.post(f"{root}/api/v1/auth/login",
                      json={"password": PASSWORD}).status_code == 200


def test_no_other_page_can_show_this_one_inside_itself(client, visitor):
    """And lay a harmless button over "Delete this site"."""
    for r in (client.get(SITES), visitor.get(SITES), client.get("/"), client.get("/nowhere")):
        assert r.headers["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_a_space_around_the_password_is_a_slip(visitor, monkeypatch, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("ui:\n  password: ' open sesame '\n")
    monkeypatch.setattr(config, "PATH", str(path))
    config.config.cache_clear()
    for typed in ("open sesame", " open sesame ", "open sesame "):
        visitor.cookies.clear()
        assert visitor.post("/api/v1/auth/login", json={"password": typed}).status_code == 200
        assert visitor.get(SITES).status_code == 200
    assert visitor.post("/api/v1/auth/login", json={"password": "opensesame"}).status_code == 401


def test_whoever_sets_the_first_password_is_not_thrown_out(client, visitor):
    assert put(client, ui__password="first")["rejected"] == {}
    assert client.get(SITES).status_code == 200
    client.cookies.clear()
    assert client.get(SITES).status_code == 401 and visitor.get(SITES).status_code == 401


def test_signing_in_and_out(visitor, locked):
    assert visitor.get(SITES).status_code == 401
    assert visitor.get("/api/v1/auth/status").json() == {
        "in": False, "password_set": True, "local": False, "why": "Sign in first."}
    assert visitor.post("/api/v1/auth/login", json={"password": "x"}).status_code == 401
    assert visitor.post("/api/v1/auth/login", json={"password": PASSWORD}).status_code == 200
    assert visitor.get(SITES).status_code == 200, "the cookie alone has to do for pictures"
    visitor.post("/api/v1/auth/logout")
    assert visitor.get(SITES).status_code == 401


def test_a_script_can_send_the_password_along(visitor, locked):
    sent = {"x-snitch-password": PASSWORD.encode()}
    assert visitor.get(SITES, headers=sent).status_code == 200
    assert visitor.get(SITES, headers={"x-snitch-password": "wrong"}).status_code == 401


def test_a_new_password_ends_every_old_session(visitor, locked, monkeypatch):
    visitor.post("/api/v1/auth/login", json={"password": PASSWORD})
    monkeypatch.setenv("SNITCH_UI__PASSWORD", "another")
    config.config.cache_clear()
    assert visitor.get(SITES).status_code == 401


def put(who, **values):
    values = {k.replace("__", "."): v for k, v in values.items()}
    return who.put("/api/v1/config", json={"values": values}).json()


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """A settings file that may be written to."""
    path = tmp_path / "config.yaml"
    path.write_text("ui:\n  password: first\n  trust_local: true\n")
    monkeypatch.setattr(config, "PATH", str(path))
    config.config.cache_clear()
    yield path
    config.config.cache_clear()


def test_whoever_sets_a_new_password_stays_in_and_everybody_else_is_out(
        server, visitor, settings):
    from fastapi.testclient import TestClient
    with TestClient(server, base_url="http://snitch.example.org",
                    client=("203.0.113.9", 1)) as other:
        for who in (visitor, other):
            who.post("/api/v1/auth/login", json={"password": "first"})
        assert put(visitor, ui__password="second")["rejected"] == {}
        assert visitor.get(SITES).status_code == 200
        assert other.get(SITES).status_code == 401


def test_no_click_can_lock_everybody_out(client, visitor, settings):
    """Only somebody with access to the files on the server could undo it."""
    visitor.post("/api/v1/auth/login", json={"password": "first"})
    out = put(visitor, ui__password=None, alerts__cooldown_days=20)
    assert "another" in out["rejected"]["ui.password"], "it would shut out this visitor"
    assert out["applied"] == ["alerts.cooldown_days"], "the rest still counts"
    assert visitor.get(SITES).status_code == 200

    out = put(client, ui__password=None, ui__trust_local=False)
    assert set(out["rejected"]) == {"ui.password", "ui.trust_local"}
    assert put(client, ui__password=None)["rejected"] == {}, "from here it is safe"
    assert "ui.trust_local" in put(client, ui__trust_local=False)["rejected"]
    assert client.get(SITES).status_code == 200
    assert put(client, ui__password="new", ui__trust_local=False)["rejected"] == {}


def test_guessing_gets_slower_and_slower(visitor, locked, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])

    def attempt(password):
        return visitor.post("/api/v1/auth/login", json={"password": password})
    for _ in range(auth.FREE_ATTEMPTS):
        assert attempt("guess").status_code == 401
    held = attempt(PASSWORD)
    assert held.status_code == 429 and "60 seconds" in held.json()["detail"]
    now[0] += 61
    assert attempt("guess").status_code == 401
    now[0] += 61
    assert attempt(PASSWORD).status_code == 429, "the second wait is longer"
    now[0] += 61
    assert attempt(PASSWORD).status_code == 200


def test_guessing_is_no_faster_in_a_header(visitor, locked, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])

    def attempt(password):
        return visitor.get(SITES, headers={"x-snitch-password": password.encode()})
    assert {attempt("guess").status_code for _ in range(auth.FREE_ATTEMPTS)} == {401}
    held = attempt(PASSWORD)
    assert held.status_code == 429 and held.headers["retry-after"] == "60"
    assert visitor.post("/api/v1/auth/login", json={"password": PASSWORD}).status_code == 429
    assert visitor.get("/api/v1/health").json() == {"ok": True}
    now[0] += 61
    assert attempt(PASSWORD).status_code == 200


def test_a_pause_does_not_reach_whoever_is_already_in(visitor, locked):
    """Somebody guessing from the same office must not end the watch of the others."""
    assert visitor.post("/api/v1/auth/login", json={"password": PASSWORD}).status_code == 200
    cookies = dict(visitor.cookies)
    visitor.cookies.clear()
    for _ in range(auth.FREE_ATTEMPTS + 1):
        last = visitor.post("/api/v1/auth/login", json={"password": "guess"})
    assert last.status_code == 429
    visitor.cookies.update(cookies)
    assert visitor.get(SITES).status_code == 200


def test_a_new_address_for_every_attempt_does_not_help(visitor, locked, monkeypatch):
    now, n = [1000.0], [0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])

    def address(_request):
        n[0] += 1
        return f"198.51.100.{n[0]}"
    monkeypatch.setattr(auth, "_client", address)
    answers = [visitor.post("/api/v1/auth/login", json={"password": "guess"}).status_code
               for _ in range(auth.ALL_ATTEMPTS + 5)]
    assert answers == [401] * auth.ALL_ATTEMPTS + [429] * 5
    now[0] += auth.FORGET_S + 1
    assert visitor.post("/api/v1/auth/login", json={"password": PASSWORD}).status_code == 200


def test_a_cookie_cannot_be_worked_out_from_a_guess(visitor, locked, tmp_path):
    """Knowing the password and this program is not enough, or guesses could be tried as
    cookies, where nothing slows them down."""
    visitor.post("/api/v1/auth/login", json={"password": PASSWORD})
    mine = visitor.cookies[auth.COOKIE]
    key = tmp_path / "session.key"
    assert key.stat().st_mode & 0o777 == 0o600 and len(key.read_bytes()) == 32
    auth._key.cache_clear()
    assert auth._token(PASSWORD) == mine, "a restart signs nobody out"
    key.unlink()
    auth._key.cache_clear()
    assert auth._token(PASSWORD) != mine, "another installation makes another cookie"
    assert visitor.get(SITES).status_code == 401


def test_a_password_of_digits_in_the_settings_file_is_still_a_password(
        visitor, monkeypatch, tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("ui:\n  password: 12345678\n")
    monkeypatch.setattr(config, "PATH", str(path))
    config.config.cache_clear()
    assert visitor.post("/api/v1/auth/login", json={"password": "12345678"}).status_code == 200


def test_over_https_the_cookie_never_travels_in_the_clear(server, locked):
    from fastapi.testclient import TestClient
    for scheme, secure in (("https", True), ("http", False)):
        with TestClient(server, base_url=f"{scheme}://snitch.example.org") as c:
            r = c.post("/api/v1/auth/login", json={"password": PASSWORD})
            assert ("secure" in r.headers["set-cookie"].lower()) is secure
            assert "httponly" in r.headers["set-cookie"].lower()
