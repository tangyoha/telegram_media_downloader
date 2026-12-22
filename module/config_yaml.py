"""Round-trip comments while keeping the IPC boundary strict about integers."""

from ruamel.yaml import YAML
from ruamel.yaml.constructor import RoundTripConstructor


class ConfigError(ValueError):
    """Safe migration guidance. Only fixed, credential-free messages belong here."""


class ConfigConstructor(RoundTripConstructor):
    def integer(self, node):
        # ruamel may turn e.g. a literal 0 into a ScalarInt on reload. Only
        # normalize YAML integers. In particular, bool is never a valid cursor.
        return int(self.construct_yaml_int(node))


ConfigConstructor.add_constructor("tag:yaml.org,2002:int", ConfigConstructor.integer)


def config_yaml():
    yaml = YAML()
    yaml.Constructor = ConfigConstructor
    yaml.preserve_quotes = True
    return yaml


MEDIA_TYPES = ("audio", "photo", "video", "document", "voice", "video_note")
FILE_TYPES = ("audio", "video", "document")


def local_proxy(proxy):
    """Normalize master and old Telethon proxy spellings, never a backup route."""
    if proxy is None or (isinstance(proxy, dict) and not proxy):
        return {}
    error = ConfigError("Invalid proxy scheme, hostname, port or credentials")
    if not isinstance(proxy, dict):
        raise error
    data = dict(proxy)
    for alias, key in (("proxy_type", "scheme"), ("addr", "hostname")):
        if alias in data:
            value = data.pop(alias)
            if key in data and str(value).lower() != str(data[key]).lower():
                raise ConfigError("Conflicting proxy fields")
            data[key] = value
    if "rdns" in data and type(data.pop("rdns")) is not bool:
        raise error
    scheme = data.get("scheme")
    if type(scheme) is int:
        scheme = {1: "socks4", 2: "socks5", 3: "http"}.get(scheme)
    if not isinstance(scheme, str):
        raise error
    data["scheme"] = scheme.lower()
    host = data.get("hostname")
    if isinstance(host, str):
        if host.startswith("[") and host.endswith("]") and ":" in host:
            host = host[1:-1]
        if host.lower() == "localhost":
            host = "127.0.0.1"
        data["hostname"] = host.lower()
    port = data.get("port")
    if isinstance(port, str) and port.isascii() and port.isdecimal() and len(port) <= 5:
        data["port"] = int(port)
    for key in ("username", "password"):
        if data.get(key) in (None, ""):
            data.pop(key, None)
    try:
        from tmd_grammers.user import checked_proxy

        return checked_proxy(data)
    except ImportError:
        raise ConfigError("Install the matching tmd-grammers wheel first") from None
    except (ValueError, TypeError):
        raise error from None


def configured_proxy(config):
    choices = [
        local_proxy(config[name]) for name in ("proxy", "py_proxy") if name in config
    ]
    if len(choices) > 1 and choices[0] != choices[1]:
        raise ConfigError("Conflicting proxy and py_proxy settings")
    return choices[0] if choices else {}


def checked_media(config):
    """Resolve format rules before starting any workers or advancing cursors."""
    # An omitted setting takes its runtime default. An explicit empty or
    # malformed list for an enabled type must still stop before any download.
    media = config.get("media_types", list(MEDIA_TYPES))
    if not isinstance(media, list) or any(
        not isinstance(name, str) or not name.strip() for name in media
    ):
        raise ConfigError("media_types must be a list of media names")
    formats = config.get("file_formats", {})
    if not isinstance(formats, dict):
        raise ConfigError("file_formats must be a mapping of media names to lists")
    formats = dict(formats)
    for name in FILE_TYPES:
        if name not in media:
            continue
        items = formats.setdefault(name, ["all"])
        if (
            not isinstance(items, list)
            or not items
            or any(not isinstance(item, str) or not item.strip() for item in items)
        ):
            raise ConfigError(
                f"file_formats.{name} must be a non-empty list of formats. "
                "Use [all] to allow every format."
            )
    return media, formats


def runtime_peer(value):
    """Remove YAML quoting metadata only at the runtime boundary."""
    return str(value) if isinstance(value, str) else value


def checked_rows(rows):
    """A retry row or a chat rule must identify exactly one configured source."""
    if not isinstance(rows, list):
        raise ConfigError("chat must be a list of entries with chat_id")
    seen = set()
    for row in rows:
        peer = row.get("chat_id") if isinstance(row, dict) else None
        if (
            not isinstance(peer, (str, int))
            or isinstance(peer, bool)
            or not peer
            or not str(peer).strip()
            or str(peer) in seen
        ):
            raise ConfigError("Each chat requires a unique chat_id")
        seen.add(str(peer))
    return rows


def chat_rules(config):
    """Preserve the filter, scope and delivery target of an old single-chat job."""
    rows = checked_rows(config.get("chat", []))
    peer = config.get("chat_id")
    scoped = (
        "last_read_message_id",
        "end_message_id",
        "limit",
        "upload_telegram_chat_id",
    )
    if peer is None:
        if any(name in config for name in scoped) or config.get("download_filter"):
            raise ConfigError(
                "Move history, filtering and forwarding options into each chat entry"
            )
        return rows
    if rows:
        raise ConfigError(
            "Choose one chat list. Remove the top-level chat_id after migrating its progress."
        )
    row = {"chat_id": peer, **{name: config[name] for name in scoped if name in config}}
    checked_rows([row])
    rule = config.get("download_filter")
    if isinstance(rule, dict):
        if rule and (len(rule) != 1 or str(next(iter(rule))) != str(peer)):
            raise ConfigError(
                "Move the matching download_filter into the selected chat entry"
            )
        rule = next(iter(rule.values()), None)
    if rule is not None:
        row["download_filter"] = rule
    return [row]


def retry_ids(value):
    if not isinstance(value, list) or any(
        type(k) is not int or not 0 < k < 2**31 for k in value
    ):
        raise ConfigError("ids_to_retry must list positive message IDs")
    return set(value)
