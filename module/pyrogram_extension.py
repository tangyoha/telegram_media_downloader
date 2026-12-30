"""Pyrogram ext"""

import asyncio
import os
import struct
from functools import wraps
from io import BytesIO, StringIO
from mimetypes import MimeTypes
from typing import Callable, List, Optional

from module.pyrogram_compat import pyrogram
from loguru import logger
from pyrogram.file_id import (
    FILE_REFERENCE_FLAG,
    PHOTO_TYPES,
    WEB_LOCATION_FLAG,
    FileType,
    b64_decode,
    rle_decode,
)
from pyrogram.mime_types import mime_types

from module.app import (
    CloudDriveUploadStat,
    DownloadStatus,
    TaskNode,
)
from module.download_stat import bot_progress, get_download_result
from module.language import _t
from module.user_client import RustUserClient
from utils.format import (
    create_progress_bar,
    extract_info_from_link,
    format_byte,
    truncate_filename,
)
from utils.meta_data import MetaData

_mimetypes = MimeTypes()
_mimetypes.readfp(StringIO(mime_types))
_download_cache = set()


def reset_download_cache():
    """Reset download cache"""
    _download_cache.clear()


def _guess_extension(mime_type: str) -> Optional[str]:
    """Guess extension"""
    return _mimetypes.guess_extension(mime_type)


def get_utf16_length(text: str) -> int:
    """
    Returns the length of UTF-16 units for the string text.

    Notes:
      - Using 'utf-16-le' encoding (without BOM), dividing the number of bytes by 2 gives the number of UTF-16 units in the string.
      - This correctly counts both regular characters (1 unit) and emoji characters outside the BMP (2 units).
    """
    # After encoding to utf-16-le, every 2 bytes represent 1 UTF-16 unit
    return len(text.encode("utf-16-le")) // 2


def _get_file_type(file_id: str):
    """Get file type"""
    decoded = rle_decode(b64_decode(file_id))

    # File id versioning. Major versions lower than 4 don't have a minor version
    major = decoded[-1]

    if major < 4:
        buffer = BytesIO(decoded[:-1])
    else:
        buffer = BytesIO(decoded[:-2])

    file_type, _ = struct.unpack("<ii", buffer.read(8))

    file_type &= ~WEB_LOCATION_FLAG
    file_type &= ~FILE_REFERENCE_FLAG

    try:
        file_type = FileType(file_type)
    except ValueError as exc:
        raise ValueError(f"Unknown file_type {file_type} of file_id {file_id}") from exc

    return file_type


def get_extension(file_id: str, mime_type: str, dot: bool = True) -> str:
    """Get extension"""

    if not file_id:
        if dot:
            return ".unknown"
        return "unknown"

    file_type = _get_file_type(file_id)

    guessed_extension = _guess_extension(mime_type)

    if file_type in PHOTO_TYPES:
        extension = "jpg"
    elif file_type == FileType.VOICE:
        extension = guessed_extension or "ogg"
    elif file_type in (FileType.VIDEO, FileType.ANIMATION, FileType.VIDEO_NOTE):
        extension = guessed_extension or "mp4"
    elif file_type == FileType.DOCUMENT:
        extension = guessed_extension or "zip"
    elif file_type == FileType.STICKER:
        extension = guessed_extension or "webp"
    elif file_type == FileType.AUDIO:
        extension = guessed_extension or "mp3"
    else:
        extension = "unknown"

    if dot:
        extension = "." + extension
    return extension


def record_download_status(func):
    """Record download status"""

    @wraps(func)
    async def inner(
        client: pyrogram.client.Client,
        message: pyrogram.types.Message,
        media_types: List[str],
        file_formats: dict,
        node: TaskNode,
    ):
        # User v2 downloads serialize inside the SDK. A second caller has to
        # wait for its own verified receipt, even if the file already exists.
        if isinstance(client, RustUserClient):
            return await func(client, message, media_types, file_formats, node)
        key = (id(client), node.chat_id, message.id)
        if key in _download_cache:
            return DownloadStatus.Downloading, None

        _download_cache.add(key)
        # A final byte count still precedes validation and publication.
        try:
            with bot_progress(node, message.id) as attempt:
                result = await func(client, message, media_types, file_formats, node)
                if result[0] is DownloadStatus.SuccessDownload:
                    attempt.finish("completed", 0)
                elif result[0] is DownloadStatus.CancelledDownload:
                    attempt.finish("cancelled")
                    if node.web_origin == "config":
                        # A config checkpoint still needs a retryable result.
                        return DownloadStatus.FailedDownload, None
                elif result[0] is DownloadStatus.FailedDownload:
                    attempt.finish("failed")
                return result
        finally:
            _download_cache.discard(key)

    return inner


async def report_bot_status(
    client: pyrogram.Client,
    node: TaskNode,
    immediate_reply: bool = False,
) -> bool:
    """Skip redundant progress edits, but always serialize forced updates."""
    if not immediate_reply and (node.is_stop_transmission or node.reply_lock.locked()):
        return False
    try:
        async with node.reply_lock:
            await _report_bot_status(client, node, immediate_reply)
        return True
    except Exception as e:
        logger.debug("Bot status update failed ({})", type(e).__name__)
        return False


async def _report_bot_status(
    client: pyrogram.Client,
    node: TaskNode,
    immediate_reply: bool = False,
) -> None:
    """
    Sends a message with the current status of the download bot.

    Parameters:
        client (pyrogram.Client): The client instance.
        node (TaskNode): The download task node.
        immediate_reply(bool): Immediate reply

    Returns:
        None
    """
    if not node.bot:
        return
    # Without a progress reply, the request gets one answer when it is finished.
    if not node.reply_message_id and not (node.request_message_id and node.is_finish()):
        return

    if immediate_reply or node.can_reply():
        if node.upload_telegram_chat_id:
            node.forward_msg_detail_str = (
                f"\n🔄 {_t('Forward')}\n"
                f"├─ 📁 {_t('Total')}: {node.total_forward_task}\n"
                f"├─ ✅ {_t('Success')}: {node.success_forward_task}\n"
                f"├─ ❌ {_t('Failed')}: {node.failed_forward_task}\n"
                f"└─ ⏩ {_t('Skipped')}: {node.skip_forward_task}\n"
            )

        upload_msg_detail_str: str = ""

        if node.upload_success_count:
            upload_msg_detail_str = (
                f"\n☁️ {_t('Upload')}\n"
                f"└─ ✅ {_t('Success')}: {node.upload_success_count}\n"
            )

        for idx, value in node.cloud_drive_upload_stat_dict.items():
            if value.transferred == value.total:
                continue

            temp_file_name = truncate_filename(os.path.basename(value.file_name), 10)
            upload_msg_detail_str += (
                f" ├─ 🆔 {_t('Message ID')}: {idx}\n"
                f" │   ├─ 📁 : {temp_file_name}\n"
                f" │   ├─ 📏 : {value.total}\n"
                f" │   ├─ ⏫ : {value.speed}\n"
                f" │   └─ 📊 : ["
                f'{create_progress_bar(int(value.percentage.split("%")[0]))}]'
                f" ({value.percentage})%\n"
            )

        download_result_str = ""
        download_result = get_download_result(node.chat_id, active_task=node.task_id)
        if node.chat_id in download_result:
            messages = download_result[node.chat_id]
            for idx, value in messages.items():
                temp_file_name = truncate_filename(
                    os.path.basename(value["file_name"]), 10
                )
                progress = min(99, int(value["down_byte"] / value["total_size"] * 100))
                download_result_str += (
                    f" ├─ 🆔 {_t('Message ID')}: {idx}\n"
                    f" │   ├─ 📁 : {temp_file_name}\n"
                    f" │   ├─ 📏 : {format_byte(value['total_size'])}\n"
                    f" │   ├─ ⏬ File progress: {format_byte(value['download_speed'])}/s\n"
                    f" │   └─ 📊 : [{create_progress_bar(progress)}]"
                    f" ({progress}%)\n"
                )

            if download_result_str:
                download_result_str = (
                    f"\n📥 {_t('Download Progresses')}:\n" + download_result_str
                )

        upload_result_str = ""
        for idx, value in node.upload_stat_dict.items():
            if value.total_size == value.upload_size:
                continue

            temp_file_name = truncate_filename(os.path.basename(value.file_name), 10)
            progress = int(value.upload_size / value.total_size * 100)
            upload_result_str += (
                f" ├─ 🆔 {_t('Message ID')}: {idx}\n"
                f" │   ├─ 📁 : {temp_file_name}\n"
                f" │   ├─ 📏 : {format_byte(value.total_size)}\n"
                f" │   ├─ ⏫ : {format_byte(value.upload_speed)}/s\n"
                f" │   └─ 📊 : [{create_progress_bar(progress)}]"
                f" ({progress}%)\n"
            )

        if upload_result_str:
            upload_result_str = f"\n📤 {_t('Upload Progresses')}:\n" + upload_result_str

        new_msg_str = (
            f"`\n"
            f"🆔 task id: {node.task_id}\n"
            f"📥 {_t('Downloading')}: {format_byte(node.total_download_byte)}\n"
            f"├─ 📁 {_t('Total')}: {node.total_download_task + node.filtered_before_queue}\n"
            f"├─ ✅ {_t('Success')}: {node.success_download_task}\n"
            f"├─ ❌ {_t('Failed')}: {node.failed_download_task}\n"
            f"└─ ⏩ {_t('Skipped')}: {node.skip_download_task + node.filtered_before_queue}\n"
            f"{node.forward_msg_detail_str}"
            f"{upload_msg_detail_str}"
            f"{upload_result_str}"
            f"{download_result_str}\n`{node.note}"
        )

        if node.scan_error:
            new_msg_str += f"\n{_t('Error type')} ({node.scan_error})"
        if new_msg_str != node.last_edit_msg:
            reply = node.reply_message_id
            try:
                if reply:
                    await client.edit_message_text(
                        node.from_user_id,
                        reply,
                        new_msg_str,
                        parse_mode=pyrogram.enums.ParseMode.MARKDOWN,
                    )
                else:
                    sent = await client.send_message(
                        node.from_user_id,
                        new_msg_str,
                        reply_to_message_id=node.request_message_id,
                        parse_mode=pyrogram.enums.ParseMode.MARKDOWN,
                    )
                    node.reply_message_id = reply = sent.id
            except pyrogram.errors.BadRequest:
                if not reply:
                    raise  # The only result message. The caller retries and logs it.
                # It already shows this, or the user deleted it. Repeating cannot help.
            if node.reply_message_id == reply:
                node.last_edit_msg = new_msg_str


async def fetch_message(client: pyrogram.Client, message: pyrogram.types.Message):
    """Fetch just the attachment, leaving FloodWait handling to the file queue."""
    get_messages = client.get_messages
    sdk = getattr(get_messages, "__self__", client)
    if not isinstance(sdk, pyrogram.Client):
        return await get_messages(chat_id=message.chat.id, message_ids=message.id)

    # Pyrogram's get_messages hardcodes sleep_threshold=-1, including for
    # replies. Use the same RPC with a per-request threshold and no reply walk.
    raw = pyrogram.raw
    peer = await sdk.resolve_peer(message.chat.id)
    ids = [raw.types.InputMessageID(id=message.id)]
    if isinstance(peer, raw.types.InputPeerChannel):
        query = raw.functions.channels.GetMessages(channel=peer, id=ids)
    else:
        query = raw.functions.messages.GetMessages(id=ids)
    result = await sdk.invoke(query, sleep_threshold=0)
    messages = await pyrogram.utils.parse_messages(sdk, result, replies=0)
    return messages[0] if messages else None


async def retry(func: Callable, args: tuple = (), max_attempts=3, wait_second=15):
    """
    Asynchronously retries the provided function
    a specified number of times with a specified wait time between retries.

    :param func: The function to be retried.
    :param args: The arguments to be passed to the function.
    :param max_attempts: The maximum number of attempts to retry the function.
        Defaults to 3.
    :param wait_second: The wait time in seconds between each retry attempt.
        Defaults to 15.

    :return: The result of the function
    if it succeeds within the maximum number of attempts, otherwise None.
    """

    if isinstance(getattr(func, "__self__", None), RustUserClient):
        return await func(*args)
    for _ in range(1, max_attempts + 1):
        try:
            return await func(*args)
        except pyrogram.errors.exceptions.flood_420.FloodWait as wait_err:
            logger.warning("bad call retry: FlowWait {}", wait_err.value)
            await asyncio.sleep(wait_err.value)
        except Exception as e:
            logger.warning("Bot call failed ({})", type(e).__name__)
            await asyncio.sleep(wait_second)

    logger.error("Failed after {} attempts", max_attempts)
    return None


def filename_extension(media) -> str:
    """Normalize only the suffix Telegram supplied, never the generated path."""
    name = getattr(media, "file_name", None)
    if not isinstance(name, str):
        return ""
    return os.path.splitext(name)[1][1:].strip().lower()


def _filter_extension(media) -> str:
    suffix = filename_extension(media)
    if suffix:
        return suffix

    mime = getattr(media, "mime_type", None) or ""
    bare_mime = mime.partition(";")[0].strip().lower()
    # IPC may already have guessed a generic document suffix for a MIME
    # with parameters, e.g. text/plain; charset=utf-8.
    if bare_mime == "text/plain":
        return "txt"
    inferred = getattr(media, "extension", None) or get_extension(
        media.file_id, bare_mime, False
    )
    return inferred.lstrip(".").lower()


def set_meta_data(
    meta_data: MetaData, message: pyrogram.types.Message, caption: str = None
):
    """Get all meta data"""
    # message
    meta_data.message_date = getattr(message, "date", None)
    if caption:
        meta_data.message_caption = caption
    else:
        meta_data.message_caption = getattr(message, "caption", None) or ""
    meta_data.message_id = getattr(message, "id", None)

    from_user = getattr(message, "from_user")
    meta_data.sender_id = from_user.id if from_user else 0
    meta_data.sender_name = (from_user.username if from_user else "") or ""
    meta_data.reply_to_message_id = getattr(
        message, "reply_to_message_id", 1
    )  # 1 for General

    meta_data.message_thread_id = getattr(message, "message_thread_id", 1)
    # media
    for kind in meta_data.AVAILABLE_MEDIA:
        media_obj = getattr(message, kind, None)
        if media_obj is not None:
            meta_data.media_type = kind
            break
    else:
        return
    meta_data.media_file_name = getattr(media_obj, "file_name", None) or ""
    meta_data.media_file_size = getattr(media_obj, "file_size", None)
    meta_data.media_width = getattr(media_obj, "width", None)
    meta_data.media_height = getattr(media_obj, "height", None)
    meta_data.media_duration = getattr(media_obj, "duration", None)
    meta_data.file_extension = _filter_extension(media_obj)


async def parse_link(client: RustUserClient, link_str: str):
    """Parse link"""
    link = extract_info_from_link(link_str)
    if link.comment_id:
        chat = await client.get_chat(link.group_id, linked=True)
        if chat and chat.linked_chat:
            return chat.linked_chat.id, link.comment_id, link.topic_id
        return None, None, None

    return link.group_id, link.post_id, link.topic_id


async def update_cloud_upload_stat(
    transferred: str,
    total: str,
    percentage: str,
    speed: str,
    eta: str,
    node: TaskNode,
    message_id: int,
    file_name: str,
):
    """
    Update the cloud upload statistics with the given information.

    Args:
        transferred (str): The amount of data transferred.
        total (str): The total size of the file.
        percentage (str): The percentage of the file uploaded.
        speed (str): The upload speed.
        eta (str): The estimated time of arrival for the upload to complete.
        node (TaskNode): The task node associated with the upload.
        message_id (int): The ID of the message.
        file_name (str): The name of the file being uploaded.

    Returns:
        None
    """
    node.cloud_drive_upload_stat_dict[message_id] = CloudDriveUploadStat(
        file_name=file_name,
        transferred=transferred,
        total=total,
        percentage=percentage,
        speed=speed,
        eta=eta,
    )
