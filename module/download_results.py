"""Capture outcomes at the producer and consumer, without changing queue accounting."""

from datetime import datetime

from module.app import Application, DownloadStatus, TaskNode
from module.download_paths import relative_output
from module.pyrogram_compat import pyrogram
from module.user_message import UserMessage


_REASONS = {
    "file_size": "size",
    "media_type": "type",
    "file_extension": "format",
    "caption": "keyword",
    "message_caption": "keyword",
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


def record(node, message, status, reason, detail="", *, size=0):
    job = getattr(node, "web_job", None)
    if not job or not getattr(job, "history", None):
        return
    try:
        media = getattr(message, "media_info", None)
        size = getattr(media, "file_size", None) or size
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


def failed_clause(app: Application, expression: str | None) -> str:
    """The part of the rule that refused a message. The next check, of any task, replaces it."""
    return app.download_filter.filter.failed_clause or expression or ""


def rejected(
    app: Application, node: TaskNode, message: UserMessage | pyrogram.types.Message, reason: str, clause: str
) -> None:
    # These messages never enter the transfer queue. Increasing total_download_task
    # would let is_finish() complete too early or wait forever.
    node.filtered_before_queue += 1
    detail = ""
    if reason == "filter":
        detail = clause
        # OR comparisons on different fields have no single failure reason.
        fields = app.download_filter.fields(detail) if detail else set()
        reasons = {_REASONS.get(field, "filter") for field in fields}
        if len(reasons) == 1:
            reason = reasons.pop()
    record(node, message, "filtered", reason, detail)


def receipt(
    app: Application,
    node: TaskNode,
    message: UserMessage | pyrogram.types.Message,
    status: DownloadStatus,
    filename: str | None = None,
    size: int = 0,
) -> None:
    """Settle one queued result after text, media and cloud operations."""
    if status is DownloadStatus.CancelledDownload:
        return
    if node.scan:
        node.scan.settle(message.id, status is not DownloadStatus.FailedDownload)
    if status is DownloadStatus.SuccessDownload and node.web_origin == "config":
        app.total_download_task += 1
    if app.is_running:
        node.stat(status)
        node.total_download_byte += size
    # Closing the app is not a failure of the file.
    stopped = status is DownloadStatus.FailedDownload and not app.is_running
    if not node.web_job or stopped:
        return
    if status is DownloadStatus.SuccessDownload:
        record(node, message, "saved", "saved", size=size)
    elif status is DownloadStatus.SkipDownload and (
        filename or getattr(getattr(message, "receipt", None), "skipped", False)
    ):
        node.web_job.confirmed_skip = True
        record(node, message, "existing", "exists", size=size)
    elif status is DownloadStatus.SkipDownload and getattr(message, "filter_reason", None):
        node.web_job.confirmed_skip = True
        record(node, message, "filtered", message.filter_reason)
    else:
        record(node, message, "failed", "failed")
