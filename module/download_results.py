"""Capture outcomes at the producer and consumer, without changing queue accounting."""

import re
from datetime import datetime

from module.app import DownloadStatus
from module.download_paths import relative_output
from module.forum_topics import prepare_topic
from module.pyrogram_extension import set_meta_data
from module.topic_scope import eligible
from module.user_message import UserMessage
from utils.meta_data import MetaData


_REASONS = {
    "file_size": "size",
    "media_type": "type",
    "file_extension": "format",
    "caption": "keyword",
    "file_name": "name",
    "message_date": "date",
    "media_duration": "duration",
    "topic_id": "topic",
    "message_thread_id": "topic",
    "id": "id",
}


def begin_history(node, chat, expression, scope):
    """Only record an authenticated user-session source, never a Bot inbox."""
    job = getattr(node, "web_job", None)
    if not job or getattr(job, "history", None):
        return
    job.channel = (
        getattr(chat, "title", "") or getattr(chat, "username", "") or str(chat.id)
    )
    job.expression = expression or ""
    job.scope = scope
    job.forum = bool(getattr(chat, "is_forum", False))
    if not getattr(job, "ledger", None):
        return
    try:
        job.ledger.start(
            job.id,
            str(node.chat_id),
            job.channel,
            job.source,
            job.expression,
            scope,
            chat_id=chat.id,
            forum=job.forum,
            archive=node.archive,
        )
        job.history = job.id
    except Exception as exc:
        job.history_error(exc)


def record(node, message, status, reason, detail=""):
    job = getattr(node, "web_job", None)
    if not job or not getattr(job, "history", None):
        return
    try:
        media = getattr(message, "media_info", None)
        size = getattr(media, "file_size", 0) or 0
        stamp = getattr(message, "date", None)
        name = getattr(media, "file_name", None)
        if not name and media:
            name = f"{media.kind}_{message.id}.{media.extension}"
        if not name and getattr(message, "text", None):
            name = f"{message.id}.txt"
        job.ledger.record(
            job.history,
            message.id,
            status,
            reason,
            name or "",
            size,
            int(stamp.timestamp()) if isinstance(stamp, datetime) else 0,
            detail,
            topic_id=message.message_thread_id
            if getattr(message.chat, "is_forum", False)
            else None,
            topic_name=getattr(message, "topic_name", ""),
            path=relative_output(job.ledger.app, node, message, status),
        )
        job.results_dirty = True
    except Exception as exc:
        job.history_error(exc)


def rejected(node, message, reason, expression="", engine=None):
    # These messages never enter the transfer queue. Increasing total_download_task
    # would let is_finish() complete too early or wait forever.
    if node.web_origin != "config":
        node.record_download(message.id, DownloadStatus.SkipDownload)
    node.filtered_before_queue += 1
    detail = ""
    if reason == "filter":
        detail = (
            getattr(getattr(engine, "filter", None), "failed_clause", "") or expression
        )
        # OR comparisons on different fields have no single failure reason.
        fields = set(re.findall(r"\b([a-z_]+)\s*(?=[=!<>])", detail))
        if len(fields) == 1:
            reason = _REASONS.get(fields.pop(), "filter")
    record(node, message, "filtered", reason, detail)


def receipt(app, node, message, status, filename=None, size=0):
    """Settle one queued result after text, media and cloud operations."""
    if node.web_origin == "config":
        app.set_download_id(node, message.id, status)
        if status is DownloadStatus.FailedDownload:
            app.download_failed = True
    else:
        node.record_download(message.id, status)
    if app.is_running:
        node.stat(status)
        node.total_download_byte += size
    if not node.web_job:
        return
    if status is DownloadStatus.SuccessDownload:
        record(node, message, "saved", "saved")
    elif status is DownloadStatus.SkipDownload and (
        filename or getattr(getattr(message, "receipt", None), "skipped", False)
    ):
        node.web_job.confirmed_skip = True
        record(node, message, "existing", "exists")
    elif status is DownloadStatus.SkipDownload and getattr(message, "filter_reason", None):
        node.web_job.confirmed_skip = True
        record(node, message, "filtered", message.filter_reason)
    else:
        record(node, message, "failed", "failed")


async def single_caption(client, app, node, message, expression):
    """Use a verified sibling for filtering and naming, never a prior task's cache."""
    message.download_caption = message.caption
    if (
        message.media_group_id
        and not message.caption
        and (
            "caption" in getattr(app, "file_name_prefix", ())
            or re.search(r"\bcaption\b", re.sub(r"'[^']*'", "", expression or ""))
        )
        and eligible(node, message)
    ):
        from module.user_delivery import album_context

        provider = await album_context(client, node, [message], local_download=True)
        if provider:
            message.download_caption = provider.caption
    return message.download_caption


async def single_allowed(client, app, node, message, expression):
    """Apply an explicit Web rule with the same album caption as a channel scan."""
    await prepare_topic(client, app, node, message)
    if isinstance(message, UserMessage):
        await single_caption(client, app, node, message, expression)
    if not expression:
        return True
    if not isinstance(message, UserMessage) or not eligible(node, message):
        rejected(node, message, "unsupported")
        return False
    metadata = MetaData()
    set_meta_data(metadata, message, message.download_caption)
    engine = app.download_filter
    engine.set_meta_data(metadata)
    if engine.exec(expression):
        return True
    rejected(node, message, "filter", expression, engine)
    return False
