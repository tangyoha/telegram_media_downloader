"""A typed, patch-only view of the YAML document. Never serialize app.__dict__."""

import copy
import io
import re
from pathlib import PurePosixPath, PureWindowsPath

from ruamel.yaml.comments import CommentedSeq

from module.app import Application
from module.forum_topics import FORMATS, PARTS, archive_spec
from module.cloud_drive import aligo_available
from module.config_yaml import (
    FILE_TYPES,
    MEDIA_TYPES,
    ConfigError,
    chat_rules,
    config_yaml,
    configured_proxy,
    local_proxy,
    peer_key,
)

DIRECT = {"scheme": "direct", "hostname": "", "port": "", "auth": False}
COLUMNS = {
    "id": "chat_id",
    "from": "last_read_message_id",
    "to": "end_message_id",
    "limit": "limit",
    "filter": "download_filter",
    "dest": "upload_telegram_chat_id",
    "keep": "keep_downloading",
}
STRINGS = {
    "save": "save_path",
    "date": "date_format",
    "sep": "file_name_prefix_split",
    "host": "web_host",
    "lang": "language",
    "mode": "telegram_forward_mode",
}
FLAGS = {
    "txt": "enable_download_txt",
    "msgTime": "use_message_time",
    "web": "enable_web",
}
DRIVE = {
    "drive": "enable_upload_file",
    "adapter": "upload_adapter",
    "remote": "remote_dir",
    "zip": "before_upload_file_zip",
    "clean": "after_upload_file_delete",
}
SECRETS = {
    "apiHash": "api_hash",
    "botToken": "bot_token",
    "webSecret": "web_login_secret",
}
WRITABLE = (
    set(STRINGS)
    | set(FLAGS)
    | set(DRIVE)
    | set(SECRETS)
    | {
        "types",
        "formats",
        "dir",
        "topicMode",
        "name",
        "proxy",
        "allow",
        "appId",
        "bind",
        "webPort",
        "interval",
        "bot",
        "chats",
        "botFilter",
        "botFinal",
    }
)
LANGUAGES = ("ZH", "EN", "RU", "UA")
BAD = "invalid_settings"


def require(ok, reason=BAD):
    if not ok:
        raise ConfigError(reason)


def text(value, limit=255, empty=False):
    require(
        isinstance(value, str)
        and len(value) <= limit
        and (empty or value.strip())
        and not any(ord(c) < 32 for c in value)
    )
    return value


def integer(value, maximum=2**31 - 1, minimum=1):
    require(
        isinstance(value, (str, int))
        and re.fullmatch("[0-9]{1,19}", str(value))
        and minimum <= int(value) <= maximum
    )
    return int(value)


def peer(value):
    s = text(str(value) if type(value) is int else value, 64).strip()
    if s.lower() in ("me", "self"):
        return s.lower()
    if re.fullmatch("-?[1-9][0-9]{0,17}", s):
        require(abs(int(s)) < 2**63)
        return int(s)
    require(re.fullmatch("@?[a-zA-Z][a-zA-Z_0-9]{3,31}", s))
    return s


def unique_strings(items, options, *, allow_empty=False):
    require(
        isinstance(items, list)
        and (allow_empty or items)
        and all(isinstance(s, str) and s in options for s in items)
        and len(set(items)) == len(items)
    )
    return items


def _channel(row):
    values = {name: str(row.get(key) or "") for name, key in COLUMNS.items()}
    return dict(values, keep=bool(row.get("keep_downloading")))


def _view(doc):
    app = Application("", "", runtime=False)
    app.assign_config(doc)
    proxy = app.proxy
    archive = archive_spec(app)
    p = dict(DIRECT)
    if proxy:
        p.update(
            scheme=proxy["scheme"],
            hostname=proxy["hostname"],
            port=str(proxy["port"]),
            auth=bool(proxy.get("username")),
        )
    view = dict(
        lang=app.language.name,
        aligoAvailable=aligo_available(),
        # The Web UI formats these read-only limits in the browser's language.
        # Keep the original display string for older clients.
        prefetchLimit=app.max_download_task,
        connectionLimit=app.max_concurrent_transmissions,
        limits=(
            f"同时下载 1 个文件，每个任务最多预取 {app.max_download_task} 个文件，"
            f"连接上限 {app.max_concurrent_transmissions}"
        ),
        autoSchedule=not bool(
            {"max_concurrent_transmissions", "max_download_task", "telegram_schedule"}
            & set(doc)
        ),
        proxy=p,
        save=doc.get("save_path") or "./downloads",
        types=list(app.media_types),
        formats={k: ", ".join(app.file_formats.get(k) or ["all"]) for k in FILE_TYPES},
        txt=app.enable_download_txt,
        msgTime=app.use_message_time,
        dir=archive["order"],
        topicMode=archive["mode"],
        name=list(app.file_name_prefix),
        sep=app.file_name_prefix_split,
        date=app.date_format,
        bot=bool(app.bot_token),
        botFilter=doc.get("bot_download_filter") or "",
        botFinal=app.bot_download_notifications == "final",
        allow=", ".join(str(n) for n in app.allowed_user_ids),
        bind=str(app.telegram_user_id or ""),
        appId=str(app.api_id or ""),
        chats=[_channel(c) for c in chat_rules(doc)],
        interval=str(app.check_interval),
        web=app.enable_web,
        host=app.web_host,
        webPort=str(app.web_port),
        mode=app.telegram_forward_mode,
        hasApiHash=bool(app.api_hash),
        hasBotToken=bool(app.bot_token),
        hasWebSecret=bool(app.web_login_secret),
    )
    view.update({k: getattr(app.cloud_drive_config, v) for k, v in DRIVE.items()})
    return view


def preview(doc):
    """Reconstruct a public subset. Do not retain YAML anchors, tags or comments."""
    view = _view(doc)
    public = {}
    allowed = (
        set(STRINGS.values())
        | set(FLAGS.values())
        | {
            "web_port",
            "check_interval_minutes",
            "media_types",
            "file_path_prefix",
            "topic_folder_format",
            "file_name_prefix",
            "allowed_user_ids",
            "bot_download_filter",
            "bot_download_notifications",
            "telegram_user_id",
            "api_id",
            "max_download_task",
            "max_concurrent_transmissions",
            "telegram_schedule",
        }
    )
    for k in doc:
        v = doc[k]
        if k in SECRETS.values() and v:
            public[k] = "***"
        elif k in allowed:
            if type(v) in (int, bool) or isinstance(v, str):
                public[k] = str(v) if isinstance(v, str) else v
            elif isinstance(v, list):
                public[k] = [
                    str(i) if isinstance(i, str) else i
                    for i in v
                    if isinstance(i, (str, int))
                ]
        elif k == "file_formats":
            public[k] = {
                name: [str(t) for t in v[name] if isinstance(t, str)]
                for name in FILE_TYPES
                if isinstance(v.get(name), list)
            }
        elif k in ("proxy", "py_proxy") and view["proxy"]["scheme"] != "direct":
            public[k] = {
                key: (
                    "***"
                    if key in ("username", "password")
                    else str(value)
                    if isinstance(value, str)
                    else value
                )
                for key, value in configured_proxy(doc).items()
            }
        elif k == "upload_drive" and v:
            public[k] = {
                key: str(d) if isinstance(d, str) else d
                for key, d in v.items()
                if key in DRIVE.values() and isinstance(d, (str, bool))
            }
        elif k in ("chat", "chat_id"):
            public["chat"] = [
                {
                    key: str(d) if isinstance(d, str) else d
                    for key, d in row.items()
                    if key in COLUMNS.values() and isinstance(d, (int, str))
                }
                for row in chat_rules(doc)
            ]
    out = io.StringIO()
    config_yaml().dump(public, out)
    return out.getvalue()


def _proxy(doc, p):
    require(
        isinstance(p, dict) and set(p) <= set(DIRECT) | {"username", "password"},
        "invalid_proxy",
    )
    old = configured_proxy(doc)
    if p.get("scheme") == "direct":
        doc.pop("proxy", None)
        doc.pop("py_proxy", None)
        return
    require(type(p.get("auth")) is bool, "invalid_proxy")
    route = local_proxy({k: p.get(k) for k in ("scheme", "hostname", "port")})
    if p["auth"]:
        # Never forward stored credentials to an edited upstream.
        same = all(route[k] == old.get(k) for k in route)
        same_user = not p.get("username") or p.get("username") == old.get("username")
        for k in ("username", "password"):
            if p.get(k):
                route[k] = text(p[k])
            elif same and same_user and old.get(k):
                route[k] = old[k]
        require(route.get("username"), "proxy_credentials_required")
        if (
            route["scheme"] == "socks5" or (same and old.get("password"))
        ) and not route.get("password"):
            require(route["scheme"] == "socks4", "proxy_credentials_required")
    normalized = local_proxy(route)
    if normalized != old:
        doc.pop("py_proxy", None)
        doc["proxy"] = normalized


def _channels(doc, rows):
    require(isinstance(rows, list) and len(rows) <= 500)
    old = {peer_key(c["chat_id"]): c for c in chat_rules(doc)}
    seen = set()
    result = []
    for edit in rows:
        require(isinstance(edit, dict) and set(edit) == set(COLUMNS))
        key = peer(edit["id"])
        norm = peer_key(key)
        require(norm not in seen, "duplicate_channel")
        seen.add(norm)
        row = copy.deepcopy(old.get(norm, {"chat_id": key}))
        before = _channel(row)
        for name, field in COLUMNS.items():
            v = edit[name]
            if name == "id" or before.get(name) == v:
                continue
            if name == "keep":
                require(type(v) is bool)
                v = v or None
            if v in ("", None):
                row.pop(field, None)
            elif name == "keep":
                row[field] = v
            elif name == "filter":
                row[field] = text(v, 2048)
            elif name == "dest":
                row[field] = peer(v)
                require(peer_key(row[field]) != norm)
            else:
                row[field] = integer(v, minimum=0)
        require(
            (before["from"] == edit["from"] and before["to"] == edit["to"])
            or not row.get("end_message_id")
            or row.get("last_read_message_id", 0) <= row["end_message_id"],
            "invalid_range",
        )
        result.append(row)
    if doc.get("chat_id") is not None:
        if len(result) == 1 and peer_key(doc["chat_id"]) == peer_key(
            result[0]["chat_id"]
        ):
            for k in COLUMNS.values():
                if k in result[0]:
                    doc[k] = result[0][k]
                else:
                    doc.pop(k, None)
            return
        for k in (*COLUMNS.values(), "skip_message_ids"):
            doc.pop(k, None)
    if doc.get("ids_to_retry"):
        require(
            list(old) == [peer_key(c["chat_id"]) for c in result], "pending_retries"
        )
    for key, info in old.items():
        if info.get("ids_to_retry"):
            require(
                any(peer_key(c["chat_id"]) == key for c in result), "pending_retries"
            )
    if isinstance(doc.get("chat"), CommentedSeq):
        current = doc["chat"]
        comments = {
            peer_key(row["chat_id"]): current.ca.items.get(i)
            for i, row in enumerate(current)
        }
        current[:] = result
        current.ca.items.clear()
        for i, row in enumerate(result):
            if (comment := comments.get(peer_key(row["chat_id"]))) is not None:
                current.ca.items[i] = comment
    else:
        doc["chat"] = result


def _formats(doc, patch):
    if "types" in patch:
        doc["media_types"] = unique_strings(patch["types"], MEDIA_TYPES)
    types = doc.get("media_types", list(MEDIA_TYPES))
    values = patch.get("formats", {})
    require(isinstance(values, dict) and set(values) <= set(FILE_TYPES))
    formats = doc.get("file_formats", {})
    for name in FILE_TYPES:
        current = ", ".join(formats.get(name) or ["all"])
        if name in values and values[name] != current:
            choices = [
                part.lower().lstrip(".")
                for part in re.split(r"[\s,，]+", text(values[name], 512).strip())
                if part
            ]
            require(
                choices
                and all(
                    re.fullmatch("[a-z0-9][a-z0-9_.+-]{0,19}", part) for part in choices
                )
                and ("all" not in choices or len(choices) == 1)
            )
            formats[name] = list(dict.fromkeys(choices))
        # Old inactive rows may carry empty lists. Re-enable with the
        # displayed all-formats choice but never materialize a missing default.
        if name in types and name in formats and not formats[name]:
            formats.pop(name)
    if formats:
        doc["file_formats"] = formats


def differences(doc, changes):
    """Only write keys the operator explicitly changed."""
    require(type(changes) is dict and set(changes) <= WRITABLE)
    before = _view(doc)
    patch = {
        k: v
        for k, v in changes.items()
        if (k in SECRETS and v != "")
        or (k not in SECRETS and (type(before[k]) is not type(v) or before[k] != v))
    }
    return before, patch


def _validate_remote(adapter, value):
    require(
        value and value == value.strip() and not value.startswith(("-", ":")),
        "invalid_remote",
    )
    if adapter == "rclone":
        remote, sep, folder = value.partition(":")
        require(
            sep and re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]+", remote),
            "invalid_remote",
        )
    else:
        folder = value
    require(
        ":" not in folder
        and "\\" not in folder
        and ".." not in PurePosixPath(folder).parts,
        "invalid_remote",
    )


def apply_patch(doc, changes, *, effective=None):
    before, patch = differences(doc, changes)
    if effective:
        effective(set(patch))
    if not patch:
        return
    for k, name in STRINGS.items():
        if k in patch:
            val = text(patch[k], 512, k == "sep")
            if k == "lang":
                require(val in LANGUAGES)
            if k == "save":
                require(
                    not PureWindowsPath(val).drive
                    and not PureWindowsPath(val).root
                    and ".." not in PureWindowsPath(val).parts
                    and not PurePosixPath(val).is_absolute()
                    and bool(PureWindowsPath(val).parts),
                    "relative_folder_required",
                )
            if k in ("date", "sep"):
                require(not any(c in val for c in "/\\:") and ".." not in val)
            doc[name] = val
    for k, name in FLAGS.items():
        if k in patch:
            require(type(patch[k]) is bool)
            doc[name] = patch[k]
    for k, name in SECRETS.items():
        if k in patch:
            secret = text(patch[k], 1024)
            if k == "apiHash":
                require(re.fullmatch(r"[0-9a-fA-F]{32}", secret), "invalid_api_hash")
            if k == "botToken":
                require(
                    re.fullmatch(r"[1-9][0-9]{4,15}:[a-zA-Z0-9_-]{20,128}", secret),
                    "invalid_bot_token",
                )
            if k == "webSecret":
                require(len(secret) >= 8, "short_web_secret")
            doc[name] = secret
    if "appId" in patch:
        doc["api_id"] = integer(patch["appId"])
    if "bind" in patch:
        if patch["bind"] == "":
            doc.pop("telegram_user_id", None)
        else:
            doc["telegram_user_id"] = integer(patch["bind"], 2**63 - 1)
    if "webPort" in patch:
        doc["web_port"] = integer(patch["webPort"], 65535)
    if "interval" in patch:
        doc["check_interval_minutes"] = integer(patch["interval"], 1440)
    if "allow" in patch:
        ids = [
            integer(v, 2**63 - 1)
            for v in re.split(r"[\s,，]+", text(patch["allow"], 2048, True).strip())
            if v
        ]
        doc["allowed_user_ids"] = CommentedSeq(dict.fromkeys(ids))
    if "bot" in patch:
        require(type(patch["bot"]) is bool)
        if not patch["bot"]:
            doc.pop("bot_token", None)
        else:
            require(doc.get("bot_token"), "missing_bot_token")
    if "botFinal" in patch:
        require(type(patch["botFinal"]) is bool)
        if patch["botFinal"]:
            doc["bot_download_notifications"] = "final"
        else:
            doc.pop("bot_download_notifications", None)
    if "topicMode" in patch:
        require(patch["topicMode"] in tuple(FORMATS))
        doc["topic_folder_format"] = FORMATS[patch["topicMode"]]
    if "dir" in patch:
        doc["file_path_prefix"] = unique_strings(
            patch["dir"],
            PARTS,
            allow_empty=True,
        )
    if "name" in patch:
        doc["file_name_prefix"] = unique_strings(
            patch["name"],
            (
                "message_id",
                "file_name",
                "caption",
            ),
        )
    if "formats" in patch or "types" in patch:
        _formats(doc, patch)
    if "proxy" in patch:
        _proxy(doc, patch["proxy"])
    if "botFilter" in patch:
        value = text(patch["botFilter"], 2048, empty=True).strip()
        if value:
            doc["bot_download_filter"] = value
        else:
            doc.pop("bot_download_filter", None)
    if "chats" in patch:
        _channels(doc, patch["chats"])
    if set(DRIVE) & set(patch):
        if patch.get("adapter", before["adapter"]) == "aligo" and (
            "adapter" in patch or patch.get("drive")
        ):
            require(before["aligoAvailable"], "aligo_unavailable")
        drive = doc.get("upload_drive") or {}
        for k, name in DRIVE.items():
            if k in patch:
                value = patch[k]
                if k == "adapter":
                    require(value in ("aligo", "rclone"))
                elif k == "remote":
                    value = text(value, 512, empty=True).strip()
                    if not value and not patch.get("drive", before["drive"]):
                        drive.pop(name, None)
                        continue
                    require(value, "invalid_remote")
                else:
                    require(type(value) is bool)
                drive[name] = value
        # Existing trusted local configurations stay readable. Web edits to
        # this destination or adapter must not turn it into a local file path.
        if drive.get("remote_dir") and (
            {"remote", "adapter"} & set(patch) or patch.get("drive")
        ):
            _validate_remote(
                drive.get("upload_adapter") or before["adapter"], drive["remote_dir"]
            )
        doc["upload_drive"] = drive
    validate(doc)


def validate(doc):
    from module.web_security import policy, published_port

    validator = Application("", "", runtime=False)
    validator.assign_config(doc)
    if validator.enable_web:
        policy(validator)
        published_port(validator)
    return validator


def settings(app):
    doc, revision = app.store.read(app.config_file)
    return {"revision": revision, "settings": _view(doc), "yaml": preview(doc)}
