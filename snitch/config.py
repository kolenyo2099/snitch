"""Settings: built-in defaults, then config.yaml, then what was entered on the Settings page,
then SNITCH_ environment variables. The later one wins.

``SETTINGS`` is the one definition of every setting: its default, its type and what it
does. The Settings page is generated from it, so a key cannot exist without an
explanation, and an installation whose config.yaml predates a key still sees it.

config.yaml comes with the program and is only read. What the page stores can contain the
password and webhook addresses, so it goes to the data directory: an update does not collide
with it, and nobody publishes it together with the program by accident.

Credentials for other services are read from the environment by name and never stored in, or
returned from, this module."""
from __future__ import annotations
import copy
import ipaddress
import os
import re
import threading
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def read_env_files(paths: str) -> None:
    """Put what these files say into the environment, the way Docker Compose does with .env.
    Without this, passwords entered there would be ignored without a word by an installation
    that runs without Docker. What is set already wins, and then the file named first."""
    for path in filter(None, paths.split(os.pathsep)):
        try:
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            found = re.fullmatch(r"\s*(?:export\s+)?([A-Za-z_]\w*)\s*=\s*(.*?)\s*", line)
            if not found:
                continue
            name, value = found.groups()
            quoted = re.fullmatch(r"""(["'])(.*)\1""", value)
            value = quoted[2] if quoted else re.sub(r"(^|\s+)#.*", "", value)
            if value:
                os.environ.setdefault(name, value)


read_env_files(os.environ.get("SNITCH_ENV_FILES", os.pathsep.join(
    os.path.join(ROOT, name) for name in (".env.local", ".env"))))
PATH = os.environ.get("SNITCH_CONFIG", os.path.join(ROOT, "config.yaml"))


@dataclass(frozen=True)
class Setting:
    label: str
    default: Any
    help: str
    #: Needed only when the default is None and so says nothing about the type.
    kind: str | None = None
    choices: tuple = ()
    secret: bool = False
    minimum: float | None = None
    maximum: float | None = None
    #: What text has to look like, and how to say so.
    pattern: tuple[str, str] | None = None
    #: Alert data and sometimes credentials are sent here, so it must be https.
    outbound: bool = False
    #: Shown on the page, but changed in config.yaml or by the environment only.
    by_hand: bool = False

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
        "Lowest severity to send", "low",
        "Quieter changes are not sent. They still appear in Snitch.",
        choices=("low", "medium", "high")),
    "alerts.notify_first_sighting": Setting(
        "Send at first sight from", "medium",
        "A change that only one image shows is sent straight away if it is at least this "
        "severe. Smaller ones wait until more images confirm them.",
        choices=("low", "medium", "high", "never")),
    "alerts.notification_cooldown_hours": Setting(
        "Hours between messages", 24, "Least time between two messages about the same event.",
        minimum=0, maximum=8760),
    "alerts.notify_problems": Setting(
        "Tell me when a site is not being watched", True,
        "Also send a message when nobody would notice a change: no usable image for weeks, a "
        "source that is down, a check that keeps failing."),
    "alerts.sign_of_life_days": Setting(
        "Days between signs of life", 7,
        "A short message that the watch goes on and how many changes wait for you. If it stays "
        "away, Snitch or its computer has stopped. 0 turns it off.", minimum=0, maximum=365),
    "alerts.cooldown_days": Setting(
        "Days until an event ends", 45,
        "An event ends once the site has been seen without it for this many days. Until then, "
        "a new sighting on the same ground belongs to the same event.", minimum=1, maximum=3650),

    "notifications.ntfy.enabled": Setting(
        "Phone", False, "Send alerts to phones with the free app ntfy. Nobody needs an account "
                        "for it."),
    "notifications.ntfy.topic": Setting(
        "Topic", None, "The name under which the app finds your messages. Whoever knows it can "
                       "read them too, so keep it long and impossible to guess.", "str",
        pattern=(r"[-_A-Za-z0-9]{1,64}", "can only have letters, digits, - and _, and no more "
                                         "than 64 of them")),
    "notifications.ntfy.server": Setting(
        "Server", "https://ntfy.sh",
        "The messages wait there for the phones, usually for 12 hours, and their pictures for 3. "
        "ntfy.sh is open to everybody.", outbound=True,
        # The server would take a path for the topic, and say that all went well.
        pattern=(r"https?://[^/?#\s]+/*", "must be the address of the server alone, such as "
                                          "https://ntfy.sh. The topic has a field of its own")),
    "notifications.email.enabled": Setting(
        "Email", False, "Send alerts from an email address of yours."),
    "notifications.email.to": Setting("Recipients", [], "One address per line."),
    "notifications.email.from": Setting("Sender", None, "Address the email is sent from.",
                                        "str"),
    "notifications.email.smtp_host": Setting("Mail server", None, "For example "
                                             "smtp.example.org.", "str"),
    "notifications.email.smtp_port": Setting(
        "Port", 587, "587 for STARTTLS, 465 for TLS from the first byte.",
        minimum=1, maximum=65535),
    "notifications.email.smtp_user": Setting(
        "Login name", None, "If it is not the sender's address. The password is read from the "
                            "environment variable SMTP_PASSWORD.", "str"),
    "notifications.slack.enabled": Setting("Slack", False, "Post alerts to a Slack channel."),
    "notifications.slack.webhook_url": Setting(
        "Incoming webhook", None, "Anyone who has this address can post to your channel, so it "
                                  "is never shown again once saved.", "str", secret=True,
        outbound=True),
    "notifications.webhook.enabled": Setting(
        "Webhook", False, "Post every alert as JSON to an address of your own."),
    "notifications.webhook.url": Setting(
        "Address", None, "It has to be https, except in your own network.", "str",
        outbound=True),
    "notifications.matrix.enabled": Setting("Matrix", False, "Post alerts to a Matrix room."),
    "notifications.matrix.homeserver": Setting(
        "Homeserver", None, "For example https://matrix.org.", "str", outbound=True),
    "notifications.matrix.room_id": Setting("Room", None, "For example !abc:matrix.org.", "str"),
    "notifications.matrix.token_env": Setting(
        "Token variable", "MATRIX_TOKEN",
        "Name of the environment variable that holds the access token."),
    "notifications.desktop.enabled": Setting(
        "Desktop", False, "Show a notification on the computer Snitch runs on (macOS, or Linux "
                          "with notify-send)."),

    "scheduler.poll_jitter_minutes": Setting(
        "Random delay of checks, in minutes", 30,
        "Added to each scheduled check, so that installations do not all ask the image "
        "sources in the same minute.", minimum=0, maximum=240),

    "adapters.earthsearch.enabled": Setting(
        "Earth Search", True, "Photographs by Sentinel-2, from the open archive on Amazon's "
                              "servers. Asked first."),
    "adapters.planetary.enabled": Setting(
        "Planetary Computer", True,
        "Radar images by Sentinel-1, from Microsoft's open archive, which nobody else offers "
        "ready to use. It also has the photographs, for when Earth Search does not answer."),
    "adapters.timeout_s": Setting("Seconds to wait for a source", 60,
                                  "Then the next source is asked.", minimum=1, maximum=3600),
    "adapters.max_pixels": Setting(
        "Largest site, in pixels", 50_000_000,
        "50 million pixels of 10 m are about 5,000 km². For every 1,000 km² the worker needs "
        "about 5 GB of memory.", minimum=1, maximum=1000000000),

    "explanations.vlm_enabled": Setting(
        "Describe pictures with a vision model", False,
        "Its text is marked as unverified and never influences whether an alert is raised."),
    "explanations.vlm_endpoint": Setting(
        "Model address", None,
        "A model you run yourself, for example with Ollama: "
        "`http://localhost:11434/v1/chat/completions`. If Snitch runs with Docker, this computer "
        "is called `host.docker.internal` instead of `localhost`. Pictures of your sites are sent "
        "there.",
        "str", outbound=True),
    "explanations.vlm_model": Setting("Model name", None, "The model to ask for.", "str"),

    "storage.data_dir": Setting(
        "Data folder", "./data",
        "Holds the database, images, logs and these settings. To move it, stop Snitch, move the "
        "folder and enter the new place in config.yaml.", by_hand=True),
    "storage.max_artifact_gb": Setting(
        "Warn above, in GB", 50, "When stored images take up more than this. Nothing is "
                                 "deleted.", minimum=1, maximum=1000000),
    "storage.gc_enabled": Setting(
        "Allow cleaning up", False, "Lets this page delete stored files that nothing refers to "
                                    "any more."),

    "ui.base_url": Setting(
        "Address of this installation", None,
        "What people type to open Snitch. The links in messages point there; without it they "
        "point to http://localhost:8000.", "str"),
    "ui.password": Setting(
        "Password", None, "Shared by everybody who uses this installation. Without one only the "
                          "computer Snitch runs on gets in. Changing it signs everybody out.",
        "str", secret=True),
    "ui.trust_local": Setting(
        "No password on this computer", None,
        "The computer Snitch runs on gets in even though a password is set. Never turn this on "
        "behind a proxy: there every visitor seems to come from this computer.", "bool"),
}


#: Settings that belong together: how their names begin, and what the switch among them,
#: ``enabled``, cannot do without.
GROUPS = {
    "notifications.ntfy.": ("topic", "server"),
    "notifications.email.": ("to", "from", "smtp_host"),
    "notifications.slack.": ("webhook_url",),
    "notifications.webhook.": ("url",),
    "notifications.matrix.": ("homeserver", "room_id"),
    "notifications.desktop.": (),
    "explanations.vlm_": ("endpoint", "model"),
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
    names = [env_name(dotted)]
    if dotted == "storage.data_dir":
        names.insert(0, "SNITCH_DATA_DIR")      # what it was called first
    return next((n for n in names if (os.environ.get(n) or "").strip()), None)


def saved_path() -> str:
    """Where the Settings page keeps what was entered there."""
    return os.path.join(data_dir(), "settings.yaml")


#: path -> (when it last changed, what it says)
_files: dict[str, tuple] = {}


def _read(path: str) -> dict:
    """The settings in one file, which need not exist. The same object until the file
    changes, so it is not to be modified."""
    try:
        st = os.stat(path)
        stamp = st.st_mtime_ns, st.st_size
    except OSError:
        stamp = None
    known = _files.get(path)
    if known and known[0] == stamp:
        return known[1]
    doc = {}
    if stamp:
        try:
            with open(path, encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
            if not isinstance(doc, dict):
                raise ValueError(f"{path} must contain settings, not a {type(doc).__name__}")
        except (OSError, yaml.YAMLError, ValueError):
            if not known:
                raise
            _keeping(os.path.basename(path))
            doc = known[1]
    _files[path] = stamp, doc
    return doc


def _keeping(what: str) -> None:
    """A half-saved file must not take down a running monitor. It goes on with the last
    settings that worked, and looks again when the file next changes."""
    import logging
    logging.getLogger("snitch").exception(f"{what} could not be read; keeping the previous "
                                          "settings")


#: What the files said, and the settings that made. One value, because threads share it.
_cache: tuple[tuple, dict] | None = None


def config() -> dict:
    """The effective settings. Re-read whenever a file changes, so a change made on the
    Settings page reaches the worker, which is a different process."""
    global _cache
    files, cache = (_read(PATH), _read(saved_path())), _cache
    if cache and all(a is b for a, b in zip(files, cache[0])):
        return cache[1]
    try:
        doc = _together(files)
    except ValueError:
        if not cache:
            raise
        _keeping("The settings")
        doc = cache[1]
    _cache = files, doc
    return doc


def _together(files) -> dict:
    doc = _nested({k: s.default for k, s in SETTINGS.items()})
    for f in files:
        _merge(doc, copy.deepcopy(f))
    doc = _apply_env(doc)
    set_path(doc, "storage.data_dir", data_dir())
    for name, s in SETTINGS.items():
        if s.choices:                   # "High" is no mystery, but "hihg" must not pass for "low"
            given = _lookup(doc, name)
            meant = str(given).strip().lower()
            if meant not in s.choices:
                raise ValueError(f"{overridden(name) or name} must be one of "
                                 f"{', '.join(s.choices)}, not {given!r}")
            set_path(doc, name, meant)
    return doc


def _cache_clear() -> None:
    global _cache
    _cache = None
    _files.clear()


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

def check(dotted: str, value: Any) -> Any:
    """``value`` as this setting takes it. Raises ValueError with what it wants instead."""
    s = SETTINGS.get(dotted)
    if s is None:
        raise ValueError("unknown setting")
    if overridden(dotted):
        raise ValueError(f"overridden by the environment variable {overridden(dotted)}")
    if s.by_hand:
        raise ValueError("this can only be changed in config.yaml")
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
            raise ValueError(f"must be at least {s.minimum:,g}")
        if s.maximum is not None and value > s.maximum:
            raise ValueError(f"must be at most {s.maximum:,.0f}")
    elif s.type == "list":
        value = re.split(r"[\n,;]", value) if isinstance(value, str) else value
        if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
            raise ValueError("must be a list")
        value = [x.strip() for x in value if x.strip()]
    elif not isinstance(value, str):
        raise ValueError("must be text")
    if s.choices and value not in s.choices:
        raise ValueError("must be one of " + ", ".join(s.choices))
    if s.pattern and not re.fullmatch(s.pattern[0], value):
        raise ValueError(s.pattern[1])
    if s.outbound and not nobody_listens(value):
        raise ValueError("must be an https address, or one in your own network")
    return value


def whole(good: dict[str, Any], rejected: dict[str, str]) -> list[str]:
    """What belongs together is saved together or not at all. If only a new server were refused,
    alerts would go to the one it was to replace. And something that is on and cannot work looks
    like something that has had nothing to do. Moves what is missing from ``good`` to
    ``rejected``, takes out what has to wait for the rest, and returns the names of that."""
    waiting = []
    for start, needs in GROUPS.items():
        mine = [k for k in good if k.startswith(start)]
        wrong = [k for k in rejected if k.startswith(start)]
        switch = f"{start}enabled"
        if not (mine or wrong) or not good.get(switch, get(switch)):
            continue                    # whatever else is wrong, off is off
        lacking = [k for k in (start + x for x in needs)
                   if k not in rejected and not good.get(k, get(k))]
        if not (lacking or wrong):
            continue
        rejected |= dict.fromkeys(lacking, "is needed to " + (
            "send" if start.startswith("notifications.") else "describe") + " anything")
        if switch in good:
            rejected[switch] = "Not switched on yet: something below is missing or wrong."
        waiting += [k for k in mine if k not in rejected]
        for k in mine:
            del good[k]
    return waiting


def nobody_listens(url: str) -> bool:
    """Whether alerts, pictures and passwords can be sent there without strangers reading
    along: encrypted, or without leaving this computer and its own network."""
    try:
        u = urlsplit(url)
        host = u.hostname or ""
    except ValueError:                  # half an IPv6 address
        return False
    if u.scheme != "http" or not host:
        return bool(host) and u.scheme == "https"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:                  # a name, and one without a dot is no name on the internet
        return "." not in host or host.endswith((".local", ".lan", ".internal", ".home.arpa"))
    return not ip.is_global and not ip.is_link_local


def save(updates: dict[str, Any]) -> None:
    """Keep what was entered on the Settings page, and only that: the values of config.yaml
    and of the environment stay where they are."""
    path = saved_path()
    with _saving:
        doc = copy.deepcopy(_read(path))
        for dotted, value in updates.items():
            set_path(doc, dotted, value)
        tmp = path + ".tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                       encoding="utf-8") as f:
            f.write("# Entered on the Settings page of Snitch. This wins over config.yaml.\n"
                    + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        _files.pop(path, None)  # two changes within a moment can look the same from outside
        _read(path)


#: Two people who save at the same moment must not lose what the other one changed.
_saving = threading.Lock()


def credential_status() -> dict:
    """Presence only. Never values — see spec §16."""
    wanted = {}
    if get("notifications.email.enabled"):
        wanted["email"] = ["SMTP_PASSWORD"]
    if get("notifications.matrix.enabled"):
        wanted["matrix"] = [get("notifications.matrix.token_env") or "MATRIX_TOKEN"]
    return {name: {e: bool(os.environ.get(e)) for e in envs}
            for name, envs in wanted.items()}


def data_dir() -> str:
    """Where Snitch keeps everything. The Settings page cannot change it, because what is
    entered there is kept in this very folder."""
    name = "storage.data_dir"
    variable = overridden(name)
    d = os.environ[variable] if variable else \
        _lookup(_read(PATH), name) or SETTINGS[name].default
    return os.path.abspath(os.path.join(ROOT, d))
