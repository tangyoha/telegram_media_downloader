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
    return configured_proxy({"proxy": proxy})


def configured_proxy(config):
    if all(config.get(key) in (None, {}) for key in ("proxy", "py_proxy")):
        return {}
    try:
        from tmd_grammers.user import proxy_from_config

        return proxy_from_config(config) or {}
    except ImportError:
        raise ConfigError("Install the matching tmd-grammers wheel first") from None
    except (ValueError, TypeError) as exc:
        if str(exc) == "conflicting_proxy":
            raise ConfigError("Conflicting proxy settings") from None
        raise ConfigError("Invalid proxy scheme, hostname, port or credentials") from None


def checked_media(config):
    """Resolve format rules before starting any workers or advancing cursors."""
    # An omitted setting takes its runtime default. An explicit empty or
    # malformed list for an enabled type must still stop before any download.
    media = config.get("media_types", list(MEDIA_TYPES))
    if not isinstance(media, list) or any(
        not isinstance(name, str) or not name.strip() for name in media
    ):
        raise ConfigError("media_types must be a list of media names")
    if any(name not in MEDIA_TYPES for name in media):
        raise ConfigError("Unsupported media_types entry. Choose from " + ", ".join(MEDIA_TYPES))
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


def peer_key(value: str | int) -> str:
    """Compare Telegram aliases without rewriting the user's source spelling."""
    key = str(value).casefold()
    if key in ("self", "me"):
        return "me"
    if key in ("@self", "@me"):
        return key
    return key.removeprefix("@")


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
            or peer_key(peer) in seen
        ):
            raise ConfigError("Each chat requires a unique chat_id")
        seen.add(peer_key(peer))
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
        "skip_message_ids",
        "keep_downloading",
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


def retry_ids(value: object, name: str = "ids_to_retry") -> set[int]:
    if not isinstance(value, list) or any(
        type(k) is not int or not 0 < k < 2**31 for k in value
    ):
        raise ConfigError(f"{name} must list positive message IDs")
    return set(value)
