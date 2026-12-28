"""Settings: built-in defaults, then config.yaml, then SNITCH_ environment variables.

``SETTINGS`` is the one definition of every setting: its default, its type and what it
does. The Settings page is generated from it, so a key cannot exist without an
explanation, and an installation whose config.yaml predates a key still sees it.

Credentials are read from the environment by name and never stored in, or returned from,
this module."""
from __future__ import annotations
import copy
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PATH = os.environ.get("SNITCH_CONFIG", os.path.join(ROOT, "config.yaml"))


@dataclass(frozen=True)
class Setting:
    default: Any
    help: str
    #: Needed only when the default is None and so says nothing about the type.
    kind: str | None = None
    choices: tuple = ()
    secret: bool = False
    #: Takes effect only when the processes start again.
    restart: bool = False
    minimum: float | None = None
    #: Alert data and sometimes credentials are sent here, so it must be https.
    outbound: bool = False
    env_only: bool = False

    @property
    def type(self) -> str:
        return self.kind or kind_of(self.default)


def kind_of(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, list):
        return "list"
    return "str"


SETTINGS: dict[str, Setting] = {
    "alerts.notify_min_severity": Setting(
        "low", "Only send notifications for changes at or above this severity. Quieter "
               "changes still appear in Snitch.", choices=("low", "medium", "high")),
    "alerts.notify_first_sighting": Setting(
        "medium", "When a change has been seen only once, send a message straight away if it "
                  "is at least this severe. Smaller ones wait until they are confirmed. "
                  "\"never\" waits for every one.",
        choices=("low", "medium", "high", "never")),
    "alerts.notification_cooldown_hours": Setting(
        24, "Least time between two notifications about the same event.", minimum=0),
    "alerts.notify_problems": Setting(
        True, "Also send a message when a site has gone unwatched: no usable image for "
              "weeks, a source that is down, a check that keeps failing."),
    "alerts.cooldown_days": Setting(
        45, "An event stays open until the site has been seen without it for this many "
            "days. A new sighting on the same ground joins the open event.", minimum=1),

    "notifications.email.enabled": Setting(False, "Send alerts by email."),
    "notifications.email.to": Setting([], "Who receives them: one address per line."),
    "notifications.email.from": Setting(None, "Address the email is sent from.", "str"),
    "notifications.email.smtp_host": Setting(None, "Mail server, e.g. smtp.example.org.",
                                             "str"),
    "notifications.email.smtp_port": Setting(
        587, "587 for STARTTLS, 465 for TLS from the first byte.", minimum=1),
    "notifications.email.smtp_user": Setting(
        None, "Login name on the mail server, if it is not the sending address. The "
              "password is read from the SMTP_PASSWORD environment variable.", "str"),
    "notifications.slack.enabled": Setting(False, "Post alerts to a Slack channel."),
    "notifications.slack.webhook_url": Setting(
        None, "Slack incoming-webhook address. Anyone who has it can post to your "
              "channel, so it is never shown again once saved.", "str", secret=True,
        outbound=True),
    "notifications.webhook.enabled": Setting(
        False, "POST every alert as JSON to an address of your own."),
    "notifications.webhook.url": Setting(None, "Where to POST it.", "str", outbound=True),
    "notifications.matrix.enabled": Setting(False, "Post alerts to a Matrix room."),
    "notifications.matrix.homeserver": Setting(
        None, "Homeserver address, e.g. https://matrix.org.", "str", outbound=True),
    "notifications.matrix.room_id": Setting(None, "Room id, e.g. !abc:matrix.org.", "str"),
    "notifications.matrix.token_env": Setting(
        "MATRIX_TOKEN", "Name of the environment variable holding the access token."),
    "notifications.desktop.enabled": Setting(
        False, "Show a notification on the computer the worker runs on (macOS, or Linux "
               "with notify-send)."),

    "scheduler.poll_jitter_minutes": Setting(
        30, "Random delay added to each scheduled check, so installations do not all ask "
            "the catalogues at the same minute.", minimum=0),

    "adapters.cdse.enabled": Setting(
        True, "Use the Copernicus Data Space for optical scenes when its credentials are "
              "set. Off means Earth Search only."),
    "adapters.earthsearch.enabled": Setting(
        True, "Use Earth Search, the open Sentinel-2 archive that needs no account."),
    "adapters.planetary.enabled": Setting(
        True, "Use Microsoft Planetary Computer, the only source of radar scenes here."),
    "adapters.timeout_s": Setting(60, "How long to wait for a catalogue to answer, in "
                                      "seconds.", minimum=1),
    "adapters.max_pixels": Setting(
        50_000_000, "Largest area one project may cover, in 10 m pixels (50 million is "
                    "about 5,000 km²). Beyond it the worker would run out of memory.",
        minimum=1),
    "adapters.gee.enabled": Setting(
        False, "Allow projects to use Google Earth Engine for baselines and backtests."),
    "adapters.gee.project_id": Setting(None, "Google Cloud project billed for it.", "str"),
    "adapters.gee.service_account_json": Setting(
        None, "Read from the GEE_SERVICE_ACCOUNT_JSON environment variable.", "str",
        secret=True, env_only=True),
    "adapters.gee.monthly_eecu_budget": Setting(
        100, "Compute (EECU-hours) allowed per month before jobs are refused.", minimum=0),
    "adapters.gee.daily_eecu_cap": Setting(
        10, "Compute (EECU-hours) allowed per day. Match the cap in your Cloud console.",
        minimum=0),
    "adapters.gee.batch_export_eecu": Setting(
        1.0, "Jobs estimated at or above this go through a batch export, which needs the "
             "bucket below.", minimum=0),
    "adapters.gee.export_bucket": Setting(None, "Cloud Storage bucket for batch exports.",
                                          "str"),
    "adapters.gee.eecu_per_megapixel": Setting(
        0.0008, "Cost model used to estimate a job before it is submitted.", minimum=0),

    "explanations.vlm_enabled": Setting(
        False, "Ask a vision model to describe each before/after pair. Its text is marked "
               "as unverified and never influences whether an alert fires."),
    "explanations.vlm_endpoint": Setting(
        None, "OpenAI-compatible chat endpoint of that model.", "str", outbound=True),
    "explanations.vlm_model": Setting(None, "Model name to ask for.", "str"),

    "storage.data_dir": Setting(
        "./data", "Where the database, imagery and logs live. Existing files do not move.",
        restart=True),
    "storage.max_artifact_gb": Setting(
        50, "Warn when stored imagery grows past this. Nothing is deleted.", minimum=1),
    "storage.gc_enabled": Setting(
        False, "Allow deleting stored files that nothing refers to any more, from this "
               "page."),

    "ui.base_url": Setting(
        None, "Address people use to open Snitch, for the links inside notifications. "
              "Without it links point to http://localhost:8000.", "str"),
    "ui.password": Setting(
        None, "Shared password for this installation. Never shown; leave blank to keep "
              "the current one.", "str", secret=True),
    "ui.trust_local": Setting(
        True, "Let this computer in without the password. Turn off on a server, where "
              "every visitor arrives through a proxy on the same machine."),
}


def _nested(flat: dict[str, Any]) -> dict:
    out: dict = {}
    for dotted, value in flat.items():
        set_path(out, dotted, copy.deepcopy(value))
    return out


def set_path(doc: dict, dotted: str, value: Any) -> None:
    *parents, leaf = dotted.split(".")
    for p in parents:
        if not isinstance(doc.get(p), dict):
            doc[p] = {}
        doc = doc[p]
    doc[leaf] = value


def _merge(base: dict, over: dict) -> dict:
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def env_name(dotted: str) -> str:
    return "SNITCH_" + dotted.replace(".", "__").upper()


def _from_text(name: str, raw: str, dotted: str, current: Any) -> Any:
    """An environment variable is text. What it stands for is decided by the setting it
    overrides, not guessed from its characters: a password of 12345678 is not a number,
    and one that starts with @ is not a syntax error."""
    kind = SETTINGS[dotted].type if dotted in SETTINGS else (
        kind_of(current) if current is not None else None)
    text = raw.strip()
    try:
        if kind == "bool":
            low = text.lower()
            if low in ("true", "1", "yes", "on"):
                return True
            if low in ("false", "0", "no", "off"):
                return False
            raise ValueError
        if kind == "int":
            return int(text)
        if kind == "float":
            return float(text)
    except ValueError:
        wanted = {"bool": "true or false", "int": "a whole number",
                  "float": "a number"}[kind]
        raise ValueError(f"{name} must be {wanted}, not {raw!r}") from None
    if kind == "list":
        parsed = yaml.safe_load(text) if text.startswith("[") else text.split(",")
        return [str(x).strip() for x in parsed if str(x).strip()]
    if kind == "str":
        return raw
    if any(s in dotted for s in ("password", "token", "secret", "key")):
        return raw
    try:
        return yaml.safe_load(raw)
    except yaml.YAMLError:
        return raw


def _apply_env(cfg: dict) -> dict:
    # SNITCH_STORAGE__DATA_DIR=... overrides cfg['storage']['data_dir']
    for name, raw in os.environ.items():
        if not name.startswith("SNITCH_") or "__" not in name:
            continue
        # An empty override means "not set": compose passes password vars through
        # unconditionally, and an empty string must not clobber the configured one.
        if not raw.strip():
            continue
        dotted = name[len("SNITCH_"):].lower().replace("__", ".")
        set_path(cfg, dotted, _from_text(name, raw, dotted, _lookup(cfg, dotted)))
    return cfg


def overridden(dotted: str) -> str | None:
    """The environment variable that decides this setting, if one is set."""
    name = env_name(dotted)
    return name if (os.environ.get(name) or "").strip() else None


def from_file() -> dict:
    """What config.yaml itself says: no defaults, no environment."""
    if not os.path.exists(PATH):
        return {}
    with open(PATH, encoding="utf-8") as f:
        doc = yaml.safe_load(f)
    if doc is not None and not isinstance(doc, dict):
        raise ValueError(f"{PATH} must contain settings, not a {type(doc).__name__}")
    return doc or {}


_cache: dict | None = None
_stamp: tuple | None = None


def _file_stamp() -> tuple:
    try:
        st = os.stat(PATH)
        return PATH, st.st_mtime_ns, st.st_size
    except OSError:
        return PATH, None, None


def config() -> dict:
    """The effective settings. Re-read whenever config.yaml changes on disk, so a change
    made on the Settings page reaches the worker, which is a different process."""
    global _cache, _stamp
    stamp = _file_stamp()
    if _cache is not None and stamp == _stamp:
        return _cache
    try:
        doc = _apply_env(_merge(_nested({k: s.default for k, s in SETTINGS.items()}),
                                from_file()))
    except (yaml.YAMLError, ValueError):
        if _cache is None:
            raise
        # A half-saved file must not take down a running monitor: keep the last settings
        # that worked and look again when the file next changes.
        import logging
        logging.getLogger("snitch").exception("config.yaml could not be read; "
                                              "keeping the previous settings")
        doc = _cache
    _cache, _stamp = doc, stamp
    return doc


def _cache_clear() -> None:
    global _cache, _stamp
    _cache = _stamp = None


config.cache_clear = _cache_clear


def _lookup(doc: Any, dotted: str, default=None):
    for part in dotted.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return default
        doc = doc[part]
    return doc


def get(dotted: str, default=None):
    return _lookup(config(), dotted, default)


def leaves(doc: dict, prefix: str = ""):
    """(dotted name, value) for every setting in a nested document."""
    for k, v in (doc or {}).items():
        dotted = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            yield from leaves(v, dotted)
        else:
            yield dotted, v


# --- writing ---------------------------------------------------------------

def _edit_text(text: str, updates: dict[str, Any]) -> str:
    """Change only the values, leaving comments and layout as the owner wrote them."""
    root = yaml.compose(text)
    spans = []
    for dotted, value in updates.items():
        node = root
        for part in dotted.split("."):
            if not isinstance(node, yaml.MappingNode):
                raise KeyError(dotted)
            node = next((v for k, v in node.value if k.value == part), None)
            if node is None:
                raise KeyError(dotted)
        if value is None:
            new = "null"
        else:
            new = yaml.safe_dump(value, default_flow_style=True, width=10**9,
                                 allow_unicode=True).strip()
            new = new.removesuffix("...").strip()
        end = node.end_mark.index
        # A block list ends where the next key begins; keep the line break before it.
        while end > node.start_mark.index and text[end - 1].isspace():
            end -= 1
        spans.append((node.start_mark.index, end, new))
    for start, end, new in sorted(spans, reverse=True):
        text = text[:start] + new + text[end:]
    return text


def check(dotted: str, value: Any) -> Any:
    """``value`` as this setting takes it. Raises ValueError with what it wants instead."""
    s = SETTINGS.get(dotted)
    if s is None:
        raise ValueError("unknown setting")
    if s.env_only:
        raise ValueError("this is read from the environment, never from the settings file")
    if overridden(dotted):
        raise ValueError(f"overridden by the environment variable {env_name(dotted)}")
    if isinstance(value, str):
        value = value.strip()
    if value in (None, ""):
        if s.default is None:
            return None
        raise ValueError("cannot be empty")
    if s.type == "bool":
        if not isinstance(value, bool):
            raise ValueError("must be on or off")
    elif s.type in ("int", "float"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) \
                or value != value or abs(value) == float("inf"):
            raise ValueError("must be a number")
        if s.type == "int":
            if value != int(value):
                raise ValueError("must be a whole number")
            value = int(value)
        if s.minimum is not None and value < s.minimum:
            raise ValueError(f"must be at least {s.minimum:g}")
    elif s.type == "list":
        value = re.split(r"[\n,;]", value) if isinstance(value, str) else value
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError("must be a list")
        value = [x.strip() for x in value if x.strip()]
    elif not isinstance(value, str):
        raise ValueError("must be text")
    if s.choices and value not in s.choices:
        raise ValueError("must be one of " + ", ".join(s.choices))
    if s.outbound:
        # Alert data goes here, and sometimes a credential.
        u = urlsplit(value)
        if not u.hostname or u.scheme != "https" and u.hostname not in (
                "localhost", "127.0.0.1", "::1"):
            raise ValueError("must be an https address")
    return value


def save(updates: dict[str, Any]) -> None:
    """Write settings to config.yaml, and nothing else to it: values that come from the
    environment stay in the environment."""
    doc = from_file()
    for dotted, value in updates.items():
        set_path(doc, dotted, value)
    original = ""
    if os.path.exists(PATH):
        with open(PATH, encoding="utf-8") as f:
            original = f.read()
    try:
        text = _edit_text(original, updates)
        if yaml.safe_load(text) != doc:
            raise ValueError("edited text does not round-trip")
    except Exception:  # noqa: BLE001 - a key the file lacks, or a layout we cannot edit
        text = ("# Written by the Snitch settings page. The previous file is next to this "
                "one, as config.yaml.orig.\n"
                + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
    _backup(original)
    _write(text)
    _cache_clear()


def _backup(original: str) -> None:
    """Keep the file as it was before the page first touched it."""
    if not original:
        return
    for path in (PATH + ".orig", os.path.join(data_dir(), "config.yaml.orig")):
        if os.path.exists(path):
            return
    for path in (PATH + ".orig", os.path.join(data_dir(), "config.yaml.orig")):
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(original)
            return
        except OSError:
            continue        # e.g. a read-only image directory; try the data directory


def _write(text: str) -> None:
    tmp = PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, PATH)
        return
    except OSError:
        try:
            os.remove(tmp)
        except OSError:
            pass
    # A single file mounted into a container can be written but not replaced.
    with open(PATH, "w", encoding="utf-8") as f:
        f.write(text)


def credential_status() -> dict:
    """Presence only. Never values — see spec §16."""
    wanted = {"cdse": ["CDSE_CLIENT_ID", "CDSE_CLIENT_SECRET"]}
    if get("adapters.gee.enabled"):
        wanted["gee"] = ["GEE_SERVICE_ACCOUNT_JSON"]
    if get("notifications.email.enabled"):
        wanted["email"] = ["SMTP_PASSWORD"]
    if get("notifications.matrix.enabled"):
        wanted["matrix"] = [get("notifications.matrix.token_env") or "MATRIX_TOKEN"]
    if get("explanations.vlm_enabled"):
        wanted["vlm"] = ["SNITCH_VLM_API_KEY"]
    return {name: {e: bool(os.environ.get(e)) for e in envs}
            for name, envs in wanted.items()}


def data_dir() -> str:
    d = os.environ.get("SNITCH_DATA_DIR") or get("storage.data_dir") or "./data"
    return os.path.abspath(os.path.join(ROOT, d)) if not os.path.isabs(d) else d
