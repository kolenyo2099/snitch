"""The settings page, the channels, and the files that are served."""
import os

import pytest
import yaml

from snitch import config, db, notify

V1 = "/api/v1"


@pytest.fixture
def path(tmp_path, monkeypatch):
    p = tmp_path / "config.yaml"
    p.write_text("# mine\nalerts:\n  cooldown_days: 30   # a month\n")
    monkeypatch.setattr(config, "PATH", str(p))
    config.config.cache_clear()
    yield p
    config.config.cache_clear()


def put(client, **values):
    values = {k.replace("__", "."): v for k, v in values.items()}
    return client.put(f"{V1}/config", json={"values": values}).json()


def test_every_setting_is_shown_with_an_explanation_whatever_the_file_holds(client, path):
    keys = client.get(f"{V1}/config").json()["keys"]
    assert set(keys) == set(config.SETTINGS)
    assert all(k["help"] and k["type"] for k in keys.values())
    assert keys["alerts.cooldown_days"]["value"] == 30
    assert keys["alerts.notify_first_sighting"]["choices"] == ["low", "medium", "high", "never"]


def test_a_change_touches_one_line_and_nothing_else(client, path):
    assert put(client, alerts__cooldown_days=20)["applied"] == {"alerts.cooldown_days": "live"}
    assert path.read_text() == "# mine\nalerts:\n  cooldown_days: 20   # a month\n"
    assert config.get("alerts.cooldown_days") == 20


def test_values_that_would_break_something_are_refused(client, path):
    out = put(client, alerts__notify_min_severity="huge", alerts__cooldown_days=0,
              scheduler__poll_jitter_minutes=1.5, notifications__email__enabled="yes",
              notifications__webhook__url="http://example.org/x",
              notifications__slack__webhook_url="ftp://example.org",
              storage__data_dir="", adapters__gee__service_account_json="{}")
    assert out["applied"] == {} and len(out["rejected"]) == 8
    assert "low, medium, high" in out["rejected"]["alerts.notify_min_severity"]
    assert "cooldown_days: 30" in path.read_text()
    assert put(client, notifications__webhook__url="http://localhost:9000/x")["rejected"] == {}


def test_a_password_from_the_environment_never_reaches_the_file(client, path, monkeypatch):
    monkeypatch.setenv("SNITCH_UI__PASSWORD", "from the environment")
    config.config.cache_clear()
    put(client, alerts__cooldown_days=20)
    assert "from the environment" not in path.read_text()
    out = put(client, ui__password="mine")
    assert "SNITCH_UI__PASSWORD" in out["rejected"]["ui.password"]


def test_credentials_go_in_and_never_come_out(client, path):
    secret = "https://hooks.slack.example/T0/B0/xyz"
    put(client, notifications__slack__webhook_url=secret)
    r = client.get(f"{V1}/config")
    assert "xyz" not in r.text
    assert r.json()["keys"]["notifications.slack.webhook_url"]["set"] is True
    put(client, notifications__slack__webhook_url="  ")
    assert config.get("notifications.slack.webhook_url") == secret, "empty means keep"


def test_a_list_can_be_typed_line_by_line(client, path):
    put(client, notifications__email__to="a@example.org\n b@example.org ,\n")
    assert config.get("notifications.email.to") == ["a@example.org", "b@example.org"]


def test_a_file_that_cannot_be_written_is_said_not_swallowed(client, path, monkeypatch):
    def full(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(config, "_write", full)
    r = client.put(f"{V1}/config", json={"values": {"alerts.cooldown_days": 20}})
    assert r.status_code == 500 and "No space left" in r.json()["detail"]
    assert config.get("alerts.cooldown_days") == 30


def test_the_settings_file_that_ships_only_holds_settings_that_exist():
    with open(os.path.join(config.ROOT, "config.yaml")) as f:
        names = {name for name, _ in config.leaves(yaml.safe_load(f))}
    assert names <= set(config.SETTINGS)


# --- channels ------------------------------------------------------------------

def test_a_channel_can_be_tried_before_it_matters(client, path, monkeypatch):
    got = []
    monkeypatch.setitem(notify.CHANNELS, "slack", lambda m, cfg: got.append(m.title))
    assert client.post(f"{V1}/notifications/slack/test").json() == {"ok": True, "error": None}
    assert got == ["Test message"]

    r = client.post(f"{V1}/notifications/webhook/test").json()
    assert r == {"ok": False, "error": "not filled in: Address"}
    assert client.post(f"{V1}/notifications/pigeon/test").status_code == 404


def test_a_corrected_channel_gets_what_was_waiting_for_it_at_once(client, path, records):
    """Not in up to twelve hours, when the next try would have been due."""
    later = "2999-01-01T00:00:00+00:00"
    db.enqueue(records.con, "notify", {"incident_ids": [1], "attempt": 4}, available_at=later)
    db.enqueue(records.con, "notify", {"incident_ids": [2], "attempt": 0}, available_at=later)

    def waits():
        return [r["available_at"] == later for r in
                records.con.execute("SELECT available_at FROM job ORDER BY id")]
    put(client, alerts__notify_min_severity="medium")
    assert waits() == [True, True]
    put(client, notifications__email__to=["a@example.org"])
    assert waits() == [False, True], "the second was put off on purpose"


def test_the_list_of_channels_says_how_the_last_message_went(client, path, records):
    put(client, notifications__email__enabled=True)
    records.alert(records.site(), "2025-05-01")
    for status, error in (("sent", None), ("skipped", None), ("failed", "refused")):
        records.con.execute("INSERT INTO notification(alert_id,channel,status,error,at)"
                            " VALUES (1,'email',?,?,'2025-05-02')", (status, error))
    items = {c["id"]: c for c in client.get(f"{V1}/notifications").json()["items"]}
    assert set(items) == set(notify.CHANNELS)
    assert items["email"]["enabled"] and items["email"]["last"]["error"] == "refused"
    assert items["slack"] == {"id": "slack", "enabled": False, "last": None}


# --- files -----------------------------------------------------------------------

def test_a_picture_is_kept_but_always_asked_about(client):
    from snitch import artifacts, db
    con = db.connect()
    aid = artifacts.put_bytes(con, b"\x89PNG", "image/png")
    r = client.get(f"{V1}/artifacts/{aid}/raw")
    tag = {"if-none-match": r.headers["etag"]}
    again = client.get(f"{V1}/artifacts/{aid}/raw", headers=tag)
    assert again.status_code == 304 and not again.content
    # The number is free again, and goes to another file.
    con.execute("DELETE FROM artifact")
    assert artifacts.put_bytes(con, b"\x89PNG other", "image/png") == aid
    con.close()
    assert client.get(f"{V1}/artifacts/{aid}/raw", headers=tag).content == b"\x89PNG other"


def test_a_missing_script_is_missing_and_a_screen_is_found(client, monkeypatch, tmp_path):
    from snitch import api
    (tmp_path / "index.html").write_text("<html>the page</html>")
    monkeypatch.setattr(api, "_DIST", str(tmp_path))
    for screen in ("/alerts/123", "/projects/1/settings", "/events"):
        r = client.get(screen)
        assert r.status_code == 200 and "the page" in r.text, screen
        assert r.headers["cache-control"] == "no-cache"
    for gone in ("/assets/index-old.js", "/favicon.xyz", f"{V1}/nothing"):
        assert client.get(gone).status_code == 404, gone
