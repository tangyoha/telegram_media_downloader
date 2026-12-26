"""Resolve a batch source once. Keep its topic separate from any send target."""

from module.user_client import RustUserClient, operator_can_access
from module.user_message import SUPPORTED, UserMessage
from utils.format import extract_info_from_link


def batch_link(text, client, caller, owner, allowed):
    """A comment link changes chats. Only single-message handlers may follow it."""
    link = extract_info_from_link(text)
    if not link.group_id or link.comment_id is not None:
        raise ValueError("invalid_batch_link")
    key = str(link.group_id)
    if (
        caller not in allowed
        or (
            key.lstrip("-").isdigit()
            and not operator_can_access(int(key), caller, owner)
        )
        or (key.lstrip("@").lower() in ("me", "self") and caller != owner)
    ):
        raise ValueError("unavailable_peer")
    return link


async def resolve_topic(client, chat, link, *, destination=False):
    """Called only after the operator is allowed to read the resolved peer."""
    if link.post_id is None:
        return None
    forum = getattr(chat, "is_forum", None)
    if not isinstance(client,RustUserClient):
        raise ValueError("rust_user_required")
    if not forum:
        if link.topic_id is not None:
            raise ValueError("thread_outside_forum")
        return None

    topic = link.topic_id
    if topic is None:
        if link.post_id == 1:
            topic = 1
        else:
            anchor = await client.get_messages(chat.id, link.post_id)
            if (
                not isinstance(anchor, UserMessage)
                or anchor.id != link.post_id
                or anchor.chat.id != chat.id
                or not anchor.chat.is_forum
                or (anchor.service and not anchor.topic_created)
            ):
                raise ValueError("unknown_topic")
            topic = anchor.id if anchor.topic_created else anchor.message_thread_id
    if type(topic) is not int or not 0 < topic < 2**31:
        raise ValueError("invalid_topic")
    # General is a real filter on reads, but has no top_msg_id on writes.
    return None if destination and topic == 1 else topic


def in_source(node, row):
    """A false result is a known exclusion. Unknown metadata stops the batch."""
    if isinstance(row, UserMessage) and row.chat.id != (node.source_id or node.chat_id):
        raise ValueError("wrong_peer")
    if node.source_topic_id is None:
        return True
    if (
        not isinstance(row, UserMessage)
        or not row.chat.is_forum
        or type(row.message_thread_id) is not int
    ):
        raise ValueError("source_forum_changed")
    return row.message_thread_id == node.source_topic_id


def eligible(node, row):
    """Check IPC identity, topic and usable content before any caption lookup."""
    if not isinstance(row, UserMessage):
        raise ValueError("wrong_peer")
    if not in_source(node, row) or row.service or row.unsupported:
        return False
    if row.media_info:
        return row.media_info.kind in SUPPORTED
    return bool(row.text)


def caption_key(chat_id, row):
    if isinstance(row, UserMessage) and row.chat.is_forum:
        return (row.chat.id, row.message_thread_id)
    return chat_id


def album_key(row: UserMessage) -> tuple[int, str]:
    """Telegram may reuse an album number in another topic of the same forum."""
    return (row.message_thread_id or 0) if row.chat.is_forum else 0, row.media_group_id or ""


def scope_label(topic):
    if topic == 1:
        return "General (1)"
    return str(topic) if topic is not None else "all"
