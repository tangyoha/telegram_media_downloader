"""An explicit read-only view of IPC metadata for naming, filtering and Bot UI.

There is no user session, access hash, Pyrogram file id or network method here.
The Pyrogram enums and entities are just the types expected by the existing UI.
"""
import mimetypes
from dataclasses import dataclass
from datetime import datetime
from types import SimpleNamespace
from typing import Optional

import module.pyrogram_compat  # noqa: F401
from module.config_yaml import MEDIA_TYPES
from pyrogram import enums, types

SUPPORTED = frozenset(MEDIA_TYPES)
EXTENSIONS = {
    "photo": "jpg",
    "video": "mp4",
    "video_note": "mp4",
    "audio": "mp3",
    "document": "zip",
    "voice": "ogg",
    "animation": "mp4",
    "sticker": "webp",
}


def identifier(value):
    if not isinstance(value, str) or not value or len(value) > 20:
        raise ValueError("invalid_identifier")
    number = int(value)
    if not number or not -(2**63) <= number < 2**63 or str(number) != value:
        raise ValueError("invalid_identifier")
    return number


@dataclass(frozen=True)
class Chat:
    id: int
    type: enums.ChatType
    title: Optional[str]
    username: Optional[str]
    has_protected_content: bool
    is_forum: bool
    is_premium: bool
    linked_chat: Optional[SimpleNamespace]

    @property
    def first_name(self):
        return (
            self.title
            if self.type in (enums.ChatType.PRIVATE, enums.ChatType.BOT)
            else None
        )

    last_name = None

    @property
    def is_bot(self):
        return self.type is enums.ChatType.BOT

    @classmethod
    def decode(cls, row):
        kind = enums.ChatType(row["kind"])
        user = kind in (enums.ChatType.PRIVATE, enums.ChatType.BOT)
        number = identifier(row["id"])
        if (number > 0) != user:
            raise ValueError("invalid_peer")
        # A channel may be a forum. Missing metadata must never mean all topics.
        if type(row.get("forum", False)) is not bool or (
            kind in (enums.ChatType.SUPERGROUP, enums.ChatType.CHANNEL)
            and "forum" not in row
        ):
            raise ValueError("invalid_forum_metadata")
        linked = row.get("linked_id")
        return cls(
            number,
            kind,
            row.get("title"),
            row.get("username"),
            bool(row.get("protected")),
            row.get("forum", False),
            bool(row.get("premium")),
            SimpleNamespace(id=identifier(linked)) if linked else None,
        )


def media_extension(kind, mime):
    if kind == "photo":
        return "jpg"
    guessed = mimetypes.guess_extension(mime or "", strict=False)
    if guessed:
        return guessed.lstrip(".")
    return EXTENSIONS.get(kind, "unknown")


class Media:
    def __init__(self, row):
        self.kind = row["kind"]
        self.media_id = row["id"]
        kind, value = self.media_id.split(":", 1)
        if self.kind not in EXTENSIONS or kind != (
            "photo" if self.kind == "photo" else "document"
        ):
            raise ValueError("invalid_media")
        self.file_unique_id = f"{kind}_{identifier(value)}"
        self.file_size = row["size"]
        self.mime_type = row.get("mime") or "application/octet-stream"
        self.file_name = row.get("name")
        self.date = datetime.fromtimestamp(row["date"])
        self.width = row.get("width")
        self.height = row.get("height")
        self.duration = row.get("duration")
        self.title = row.get("title")
        self.performer = row.get("performer")
        self.extension = media_extension(self.kind, self.mime_type)


def entity(row):
    kind = row["kind"]
    value = row.get("value")
    name = "BLOCKQUOTE" if kind == "expandable_blockquote" else kind.upper()
    return types.MessageEntity(
        type=enums.MessageEntityType[name],
        offset=row["offset"],
        length=row["length"],
        url=value if kind == "text_link" else None,
        language=value if kind == "pre" else None,
        user=types.User(id=identifier(value)) if kind == "text_mention" else None,
        custom_emoji_id=identifier(value) if kind == "custom_emoji" else None,
        expandable=kind == "expandable_blockquote",
    )


class UserMessage:
    """Projection shared by user downloads and forwarding, with no client object."""

    empty = False
    business_connection_id = None
    audio = document = photo = video = voice = video_note = animation = sticker = None

    def __init__(self, row):
        self.chat = Chat.decode(row["chat"])
        self.id = row["id"]
        if type(self.id) is not int or not 0 < self.id < 2**31:
            raise ValueError("invalid_message")
        self.date = datetime.fromtimestamp(row["date"])
        self.edit_timestamp = row.get("edit_date")
        self.service = bool(row.get("service"))
        self.topic_created = row.get("topic_created", False)
        self.unsupported = bool(row.get("unsupported"))
        self.has_protected_content = (
            bool(row.get("protected")) or self.chat.has_protected_content
        )
        self.media_group_id = row.get("group_id")
        self.message_thread_id = row.get("topic_id")
        if (
            type(self.topic_created) is not bool
            or (self.chat.is_forum and (
                "topic_created" not in row or type(row.get("service")) is not bool
                or self.message_thread_id is None
            ))
            or (self.message_thread_id is not None and (
                type(self.message_thread_id) is not int
                or not 0 < self.message_thread_id < 2**31
            ))
            or (self.topic_created and (
                not self.service or not self.chat.is_forum or self.message_thread_id != self.id
            ))
        ):
            raise ValueError("invalid_topic_metadata")
        self.reply_to_message_id = row.get("reply_id")
        sender = row.get("sender_id")
        self.from_user = (
            SimpleNamespace(id=identifier(sender), username=row.get("sender_username"))
            if sender
            else None
        )
        # Display defaults must not count as evidence of the original content.
        self.has_source_content = isinstance(row.get("text"), str) and isinstance(row.get("entities"), list)
        self.original_text = row.get("text") or ""
        self.raw_entities = row.get("entities") or []
        rendered = [entity(i) for i in self.raw_entities]
        self.media_info = Media(row["media"]) if row.get("media") else None
        self.media = None
        if self.media_info is not None:
            self.media = enums.MessageMediaType(self.media_info.kind)
            setattr(self, self.media.value, self.media_info)
        is_caption = self.media is not None or self.unsupported
        self.text = None if is_caption else self.original_text or None
        self.caption = (self.original_text or None) if is_caption else None
        self.caption_entities = rendered if is_caption else []
        self.entities = [] if is_caption else rendered
        self.receipt = None
        self.filter_reason = None
