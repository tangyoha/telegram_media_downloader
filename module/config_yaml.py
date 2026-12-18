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
    return yaml


def local_proxy(proxy):
    """Normalize a loopback port for both Bot and Rust before opening a session."""
    if proxy is None or (isinstance(proxy, dict) and not proxy):
        return {}
    error = ConfigError(
        "Configure a loopback SOCKS5 or mixed proxy in config.yaml, "
        "without credentials and with a port from 1 to 65535"
    )
    if not isinstance(proxy, dict):
        raise error
    port = proxy.get("port")
    if isinstance(port, str) and port.isascii() and port.isdecimal() and len(port) <= 5:
        port = int(port)
    if (
        proxy.get("hostname") not in ("localhost", "127.0.0.1")
        or proxy.get("scheme") not in ("http", "socks5")
        or set(proxy) - {"hostname", "port", "scheme"}
        or type(port) is not int
        or not 0 < port <= 65535
    ):
        raise error
    return {"scheme": str(proxy["scheme"]), "hostname": "127.0.0.1", "port": port}


def checked_media(config):
    """Resolve format rules before starting any workers or advancing cursors."""
    media = config.get("media_types")
    if not isinstance(media, list) or any(
        not isinstance(name, str) or not name.strip() for name in media
    ):
        raise ConfigError("media_types must be a list of media names")
    formats = config.get("file_formats", {})
    if not isinstance(formats, dict):
        raise ConfigError("file_formats must be a mapping of media names to lists")
    for name in ("audio", "video", "document"):
        if name not in media:
            continue
        items = formats.get(name)
        if not isinstance(items, list) or not items or any(
            not isinstance(item, str) or not item.strip() for item in items
        ):
            raise ConfigError(
                f"file_formats.{name} must be a non-empty list of formats. "
                "Use [all] to allow every format."
            )
    return media, formats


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
