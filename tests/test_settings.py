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


@pytest.fixture
def saved(tmp_path):
    """What the page stores, in the data directory."""
    return tmp_path / "settings.yaml"


def put(client, **values):
    values = {k.replace("__", "."): v for k, v in values.items()}
    return client.put(f"{V1}/config", json={"values": values}).json()


def test_every_setting_is_shown_with_an_explanation_whatever_the_file_holds(client, path):
    keys = client.get(f"{V1}/config").json()["keys"]
    assert set(keys) == set(config.SETTINGS)
    assert all(k["help"] and k["type"] for k in keys.values())
    assert keys["alerts.cooldown_days"]["value"] == 30
    assert keys["alerts.notify_first_sighting"]["choices"] == ["low", "medium", "high", "never"]


def test_the_page_leaves_the_file_of_the_program_alone(client, path, saved):
    """That one is under version control. A password written into it would be published
    with the next commit, and the next update would stumble over it."""
    before = path.read_text()
    assert put(client, alerts__cooldown_days=20)["applied"] == ["alerts.cooldown_days"]
    put(client, ui__password="mine")
    assert path.read_text() == before
    assert yaml.safe_load(saved.read_text()) == {"alerts": {"cooldown_days": 20},
                                                 "ui": {"password": "mine"}}
    assert saved.stat().st_mode & 0o777 == 0o600, "others on this computer cannot read it"
    assert client.get(f"{V1}/config").json()["path"] == str(saved)


def test_the_page_wins_over_the_file_and_the_environment_over_both(
        client, path, saved, monkeypatch):
    put(client, alerts__cooldown_days=20)
    path.write_text("alerts:\n  cooldown_days: 10\n  sign_of_life_days: 3\n")
    assert config.get("alerts.cooldown_days") == 20
    assert config.get("alerts.sign_of_life_days") == 3, "nobody entered this on the page"
    monkeypatch.setenv("SNITCH_ALERTS__COOLDOWN_DAYS", "5")
    config.config.cache_clear()
    assert config.get("alerts.cooldown_days") == 5


def test_what_the_file_says_can_be_removed_on_the_page(client, path):
    path.write_text("notifications:\n  slack: {enabled: true, webhook_url: 'https://a.b/c'}\n")
    assert config.get("notifications.slack.webhook_url") == "https://a.b/c"
    refused = put(client, notifications__slack__webhook_url=None)["rejected"]
    assert refused == {"notifications.slack.webhook_url": "is needed to send anything"}
    assert put(client, notifications__slack__webhook_url=None,
               notifications__slack__enabled=False)["rejected"] == {}
    assert config.get("notifications.slack.webhook_url") is None
    assert config.get("notifications.slack.enabled") is False


@pytest.mark.parametrize("which", ["path", "saved"])
def test_a_file_with_a_mistake_does_not_stop_a_running_monitor(client, path, saved, which):
    put(client, alerts__sign_of_life_days=3)
    broken = {"path": path, "saved": saved}[which]
    good = broken.read_text()
    for text in ("alerts: [", "just a sentence"):
        broken.write_text(text)
        assert config.get("alerts.cooldown_days") == 30
        assert config.get("alerts.sign_of_life_days") == 3
    broken.write_text(good.replace("30", "31").replace("3\n", "4\n"))
    assert (config.get("alerts.cooldown_days"), config.get("alerts.sign_of_life_days")) in (
        (31, 3), (30, 4)), "and it counts again once it is corrected"


def test_a_mistake_is_repaired_by_the_next_change_on_the_page(client, path, saved):
    put(client, alerts__sign_of_life_days=3)
    saved.write_text("alerts: [")
    put(client, alerts__cooldown_days=20)
    assert yaml.safe_load(saved.read_text()) == {"alerts": {"sign_of_life_days": 3,
                                                            "cooldown_days": 20}}


def test_the_data_folder_is_shown_as_it_is_and_no_click_changes_it(
        client, path, tmp_path, monkeypatch):
    """What the page stores is in there. After a click it would look somewhere else, find
    no sites and start over."""
    def shown():
        return client.get(f"{V1}/config").json()["keys"]["storage.data_dir"]
    k = shown()
    assert (k["value"], k["env"], k["readOnly"]) == (str(tmp_path), "SNITCH_DATA_DIR", True)
    out = put(client, storage__data_dir="/elsewhere")
    assert "SNITCH_DATA_DIR" in out["rejected"]["storage.data_dir"]

    monkeypatch.delenv("SNITCH_DATA_DIR")
    path.write_text(f"storage:\n  data_dir: {tmp_path / 'mine'}\n")
    k = shown()
    assert (k["value"], k["env"], k["readOnly"]) == (str(tmp_path / "mine"), None, True)
    out = put(client, storage__data_dir="/elsewhere")
    assert "config.yaml" in out["rejected"]["storage.data_dir"]


def test_values_that_would_break_something_are_refused(client, path):
    out = put(client, alerts__notify_min_severity="huge", alerts__cooldown_days=0,
              scheduler__poll_jitter_minutes=1.5, notifications__email__enabled="yes",
              notifications__webhook__url="http://example.org/x",
              notifications__slack__webhook_url="ftp://example.org",
              storage__data_dir="", adapters__timeout_s=0)
    assert out["applied"] == [] and len(out["rejected"]) == 8
    assert "low, medium, high" in out["rejected"]["alerts.notify_min_severity"]
    assert "cooldown_days: 30" in path.read_text()
    assert put(client, notifications__webhook__url="http://localhost:9000/x")["rejected"] == {}


@pytest.mark.parametrize("address, taken", [
    ("https://hooks.example.org/x", True), ("https://1.1.1.1/x", True),
    ("http://127.0.0.1:9000/x", True), ("http://[::1]:9000", True),
    ("http://192.168.1.20:8123/x", True), ("http://ntfy:80", True),
    ("http://100.101.102.103/x", True),             # a private network over the internet
    ("http://nas.local/x", True), ("http://host.docker.internal:11434", True),
    ("http://example.org/x", False), ("http://1.1.1.1/x", False),
    ("http://169.254.169.254/latest", False), ("http://", False), ("ftp://nas/x", False),
    ("nas.local", False), ("http://[::1", False)])
def test_only_what_stays_in_the_house_may_be_sent_unencrypted(client, address, taken):
    for key in ("notifications.webhook.url", "explanations.vlm_endpoint"):
        assert (put(client, **{key.replace(".", "__"): address})["rejected"] == {}) == taken


@pytest.mark.parametrize("address, taken", [
    ("https://ntfy.sh", True), ("https://ntfy.sh/", True), ("http://192.168.1.20:8080", True),
    ("http://ntfy:80", True), ("https://ntfy.sh/a-topic", False), ("https://ntfy.sh/?a", False),
    ("https://ntfy.sh#a", False), ("ntfy.sh", False), ("http://ntfy.example.org", False)])
def test_a_server_for_phones_is_entered_without_a_topic(client, address, taken):
    """A browser shows both as one address. With the path in it, every message would go to
    somebody else's topic, and the server would say that all is well."""
    key = "notifications.ntfy.server"
    out = put(client, notifications__ntfy__server=address)
    assert (out["applied"], key in out["rejected"]) == (([key], False) if taken else ([], True))


def test_a_channel_is_saved_as_a_whole_or_not_at_all(client, saved, monkeypatch):
    """Somebody enters a server of their own because nobody else may read along. If that is
    refused and the rest is not, the alerts go to the public one."""
    went = []
    monkeypatch.setattr(notify, "hurry", lambda con: went.append(notify.enabled()))
    new = {"notifications__ntfy__enabled": True, "notifications__ntfy__topic": "mine",
           "notifications__ntfy__server": "http://ntfy.example.org"}
    out = put(client, **new, alerts__cooldown_days=20)
    assert out["applied"] == ["alerts.cooldown_days"], "the rest of the page can be saved"
    assert out["rejected"].keys() == {"notifications.ntfy.server", "notifications.ntfy.enabled"}
    assert "https" in out["rejected"]["notifications.ntfy.server"]
    assert out["waiting"] == ["notifications.ntfy.topic"], "nothing is wrong with it"
    assert not went and not notify.enabled()

    ours = {**new, "notifications__ntfy__server": "https://ntfy.example.org"}
    out = put(client, **ours)
    assert (len(out["applied"]), out["rejected"], out["waiting"]) == (3, {}, [])
    # The same when it is on already: a topic of the new server means nothing to the old one.
    out = put(client, notifications__ntfy__topic="other", notifications__ntfy__server="nas")
    assert out["applied"] == [] and out["waiting"] == ["notifications.ntfy.topic"]
    assert went == [notify.enabled()] and notify.enabled()["ntfy"]["topic"] == "mine"
    # Whatever else is wrong, off is off.
    out = put(client, notifications__ntfy__enabled=False, notifications__ntfy__server="nas")
    assert out["applied"] == ["notifications.ntfy.enabled"] and not notify.enabled()


def test_a_vision_model_without_an_address_describes_nothing(client):
    on, where, model = (f"explanations.vlm_{x}" for x in ("enabled", "endpoint", "model"))
    out = put(client, explanations__vlm_enabled=True, explanations__vlm_model="llava")
    assert out["rejected"].keys() == {on, where} and out["waiting"] == [model]
    out = put(client, explanations__vlm_enabled=True, explanations__vlm_model="llava",
              explanations__vlm_endpoint="http://localhost:11434/v1/chat/completions")
    assert out["applied"] == sorted([on, where, model])


def test_a_corrected_vision_model_is_no_problem_any_more(client, records):
    """Whether this one answers, the next alert shows."""
    def open_problems():
        return [d["code"] for d in client.get(f"{V1}/overview").json()["problems"]]
    db.condition(records.con, "VISION_MODEL", "warning", "It did not answer.")
    assert open_problems() == ["VISION_MODEL"]
    put(client, alerts__cooldown_days=20)
    assert open_problems() == ["VISION_MODEL"]
    put(client, explanations__vlm_model="llava")
    assert open_problems() == []


def test_a_topic_is_one_that_the_server_takes(client):
    name = "notifications.ntfy.topic"
    for bad in ("two words", "a/b", "é", "x" * 65):
        out = put(client, notifications__ntfy__topic=bad)["rejected"]
        assert "letters, digits" in out[name]
    assert put(client, notifications__ntfy__topic="snitch-x_7")["applied"] == [name]
    on = {"notifications__ntfy__topic": "", "notifications__ntfy__enabled": True}
    assert put(client, **on)["rejected"].keys() == {name, "notifications.ntfy.enabled"}


def test_settings_of_services_that_are_no_longer_used_are_passed_over(
        client, path, saved, monkeypatch):
    """Files and variables of an earlier version still name Copernicus and Earth Engine."""
    old = "adapters:\n  cdse: {enabled: true}\n  gee: {enabled: true, monthly_eecu_budget: 5}\n"
    path.write_text(old)
    saved.write_text(old)
    for name, value in (("ADAPTERS__GEE__ENABLED", "true"), ("ADAPTERS__GEE__PROJECT_ID", "1:x"),
                        ("ADAPTERS__CDSE__ENABLED", "yes")):
        monkeypatch.setenv(f"SNITCH_{name}", value)
    config.config.cache_clear()
    keys = client.get(f"{V1}/config").json()["keys"]
    assert not [k for k in keys if "gee" in k or "cdse" in k]
    assert put(client, alerts__cooldown_days=20)["applied"] == ["alerts.cooldown_days"]
    assert client.get(f"{V1}/health").json()["ok"]


def test_a_password_from_the_environment_never_reaches_a_file(client, path, saved, monkeypatch):
    monkeypatch.setenv("SNITCH_UI__PASSWORD", "from the environment")
    config.config.cache_clear()
    client.post("/api/v1/auth/login", json={"password": "from the environment"})
    put(client, alerts__cooldown_days=20)
    assert "from the environment" not in path.read_text() + saved.read_text()
    out = put(client, ui__password="mine")
    assert "SNITCH_UI__PASSWORD" in out["rejected"]["ui.password"]


def test_what_is_entered_in_env_files_counts_without_docker_too(tmp_path, monkeypatch):
    names = ("T_PLAIN", "T_NOTE", "T_HASH", "T_SPACES", "T_JSON", "T_EMPTY", "T_SET", "T_BOTH")
    for name in names:
        monkeypatch.setenv(name, "x")           # so that it is put back afterwards
        monkeypatch.delenv(name)
    monkeypatch.setenv("T_SET", "from the shell")
    mine, shared = tmp_path / ".env.local", tmp_path / ".env"
    mine.write_text("export T_BOTH=mine\n")
    shared.write_text("# passwords\n\nT_PLAIN=a=b\nT_NOTE=value   # what it is\nT_HASH=pa#ss\n"
                      "T_SPACES=' two words # and more '\nT_JSON={\"key\": \"-----BEGIN\"}\n"
                      "T_EMPTY=\nT_SET=from the file\nT_BOTH=shared\nnot a setting\n")
    config.read_env_files(os.pathsep.join(map(str, (mine, tmp_path / "none", shared))))
    assert {n: os.environ.get(n) for n in names} == {
        "T_PLAIN": "a=b", "T_NOTE": "value", "T_HASH": "pa#ss",
        "T_SPACES": " two words # and more ", "T_JSON": '{"key": "-----BEGIN"}',
        "T_EMPTY": None, "T_SET": "from the shell", "T_BOTH": "mine"}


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
    monkeypatch.setattr(config.os, "replace", full)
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


FULL = {"notifications__email__to": ["a@example.org"], "notifications__email__from": "s@b.org",
        "notifications__email__smtp_host": "mail.b.org"}


def test_a_channel_that_cannot_send_anything_cannot_be_switched_on(client, path):
    """It looked like one that has had nothing to say, and the first screen stopped asking for
    a way to tell somebody."""
    def told():
        return client.get(f"{V1}/overview").json()["channels"]
    out = put(client, notifications__email__enabled=True, notifications__email__to=["a@b.org"])
    assert (out["applied"], out["waiting"]) == ([], ["notifications.email.to"])
    assert set(out["rejected"]) == {
        f"notifications.email.{k}" for k in ("enabled", "from", "smtp_host")}
    assert not config.get("notifications.email.enabled") and told() == []
    assert put(client, notifications__email__enabled=True, **FULL)["rejected"] == {}
    assert told() == ["email"]
    # What is on by other means, and not complete, does not count either.
    path.write_text("notifications:\n  matrix: {enabled: true}\n  desktop: {enabled: true}\n")
    assert told() == ["desktop", "email"] or sorted(told()) == ["desktop", "email"]
    r = client.post(f"{V1}/notifications/matrix/test").json()
    assert not r["ok"] and "not filled in" in r["error"].lower()


def test_the_list_of_channels_says_how_the_last_message_went(client, path, records):
    put(client, notifications__email__enabled=True, **FULL)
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


@pytest.mark.parametrize("where", ["environment", "file"])
def test_a_choice_is_understood_in_capitals_and_a_typing_error_is_not_swallowed(
        path, monkeypatch, where):
    """"High" used to count as "low"."""
    def say(value):
        config.config.cache_clear()
        if where == "environment":
            monkeypatch.setenv("SNITCH_ALERTS__NOTIFY_MIN_SEVERITY", value)
        else:
            path.write_text(f"alerts:\n  notify_min_severity: {value}\n")
    say("High")
    assert config.get("alerts.notify_min_severity") == "high"
    say("hihg")
    with pytest.raises(ValueError, match="must be one of .*high.*, not 'hihg'"):
        config.config()


def test_a_typing_error_does_not_take_down_a_running_monitor(path):
    path.write_text("alerts:\n  notify_min_severity: high\n")
    config.config.cache_clear()
    assert config.get("alerts.notify_min_severity") == "high"
    path.write_text("alerts:\n  notify_min_severity: hihg # not saved yet\n")
    assert config.get("alerts.notify_min_severity") == "high"
    path.write_text("alerts:\n  notify_min_severity: medium # there we are\n")
    assert config.get("alerts.notify_min_severity") == "medium"


def test_two_people_who_save_at_once_both_get_their_way(client, saved):
    from concurrent.futures import ThreadPoolExecutor
    names = ["alerts.cooldown_days", "storage.max_artifact_gb", "alerts.sign_of_life_days",
             "alerts.notification_cooldown_hours"]
    for value in range(2, 12):
        with ThreadPoolExecutor(len(names)) as pool:
            list(pool.map(lambda n: config.save({n: value}), names))
        assert [config.get(n) for n in names] == [value] * len(names)


def test_a_number_nobody_can_mean_is_refused(client, path):
    """A pause of a billion days was accepted, and from then on every image failed."""
    out = put(client, alerts__cooldown_days=10**9, alerts__sign_of_life_days=30)
    assert out["rejected"] == {"alerts.cooldown_days": "must be at most 3,650"}
    assert out["applied"] == ["alerts.sign_of_life_days"]
    for name, s in config.SETTINGS.items():
        if s.type in ("int", "float") and not s.by_hand:
            assert s.minimum is not None and s.minimum <= s.default <= s.maximum, name
