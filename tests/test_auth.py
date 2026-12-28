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
])
def test_being_reached_from_this_computer_is_not_enough(client, headers, why):
    assert client.get(SITES, headers=headers).status_code == 403, why


def test_the_page_itself_and_its_development_server_do_get_in(client):
    for origin in ("http://localhost:8000", "http://localhost:5173", "http://127.0.0.1:8000"):
        assert client.get(SITES, headers={"origin": origin}).status_code == 200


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
    """Only the settings file on the server could undo it."""
    visitor.post("/api/v1/auth/login", json={"password": "first"})
    out = put(visitor, ui__password=None, alerts__cooldown_days=20)
    assert "another" in out["rejected"]["ui.password"], "it would shut out this visitor"
    assert out["applied"] == {"alerts.cooldown_days": "live"}, "the rest still counts"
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
