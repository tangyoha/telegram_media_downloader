"""Downloads media from telegram."""
import asyncio
import errno
import logging
import os
import shutil
import signal
import threading
import stat
import sys
import tempfile
import time
from functools import partial
from pathlib import Path
from typing import List, Optional, Tuple, Union

from module import first_run
from module.pyrogram_compat import pyrogram
from loguru import logger
from pyrogram.types import Audio, Document, Photo, Video, VideoNote, Voice
from rich.logging import RichHandler

from module.app import Application, ChatDownloadConfig, DownloadStatus, TaskNode
from module.config_yaml import ConfigError
from module.bot import quiesce_bot, start_download_bot, stop_download_bot
from module.pipeline import DownloadScan, needs_caption
from module.progress import Progress, configured_progress
from module.download_results import begin_history, receipt
from module.download_paths import media_format, media_paths, text_path
from module.forum_topics import prepare_topic
from module.download_stat import begin_bot_attachment, update_download_status
from module.language import _t
from module.pyrogram_extension import (
    fetch_message,
    filename_extension,
    get_extension,
    record_download_status,
    report_bot_status,
    update_cloud_upload_stat,
)
from module.user_client import LoginRequired, RustUserClient, delivery_feedback, user_problem
from module.user_message import UserMessage
from module.web import init_web
from module.web_transfers import WebTransfers, bot_download, wait_for_bot_limit, wait_for_transfer
from utils.log import LogFilter
from utils.meta import print_meta

logging.basicConfig(
    level=logging.INFO,
    format="%(message)s",
    datefmt="[%X]",
    handlers=[RichHandler()],
)

_CONFIG_DIR = os.environ.get("TMD_CONFIG_DIR", "")
_DESKTOP = sys.platform == "win32" and getattr(sys, "frozen", False)
CONFIG_NAME = os.path.join(_CONFIG_DIR, "config.yaml")
DATA_FILE_NAME = os.path.join(_CONFIG_DIR, "data.yaml")
APPLICATION_NAME = "media_downloader"
app = Application(CONFIG_NAME, DATA_FILE_NAME, APPLICATION_NAME)

queue: asyncio.Queue = asyncio.Queue(maxsize=100)
RETRY_TIME_OUT = 3
BOT_FLOOD_WAITS = (pyrogram.errors.FloodWait, pyrogram.errors.FloodPremiumWait)

logging.getLogger("pyrogram.session.session").addFilter(LogFilter())
logging.getLogger("pyrogram.client").addFilter(LogFilter())

logging.getLogger("pyrogram").setLevel(logging.WARNING)


def _check_download_finish(media_size: int, download_path: str, ui_file_name: str):
    """Check download task if finish

    Parameters
    ----------
    media_size: int
        The size of the downloaded resource
    download_path: str
        Resource download hold path
    ui_file_name: str
        Really show file name

    """
    download_size = os.path.getsize(download_path)
    if media_size != download_size:
        logger.warning(
            f"{_t('Media downloaded with wrong size')}: "
            f"{download_size}, {_t('actual')}: "
            f"{media_size}, {_t('file name')}: {ui_file_name}"
        )
        os.remove(download_path)
        raise pyrogram.errors.exceptions.bad_request_400.BadRequest()


_SHARED_VOLUME = "temporary and destination"


def _attachment_volume(directory: Path) -> tuple[Path, int] | None:
    """Find the nearest existing directory without creating any output."""
    for parent in (directory, *directory.parents):
        try:
            info = parent.stat()
        except FileNotFoundError:
            continue
        except Exception:
            return None
        return (parent, info.st_dev) if stat.S_ISDIR(info.st_mode) else None
    return None


def _attachment_space(staging: Path, destination: Path) -> dict[str, int]:
    """Sample free space once per volume, without reserving any bytes."""
    temporary = _attachment_volume(staging)
    target = _attachment_volume(destination)
    volumes = {"temporary": temporary, "destination": target}
    if temporary and target and temporary[1] == target[1]:
        volumes = {_SHARED_VOLUME: temporary}

    available = {}
    for role, volume in volumes.items():
        if volume is None:
            continue
        try:
            free = shutil.disk_usage(volume[0]).free
        except Exception:
            # The other volume may still be accessible.
            continue
        if type(free) is int:
            available[role] = free
    return available


def _warn_attachment_space(role: str, size: int, free: int) -> None:
    logger.warning(
        "Low disk space for Bot attachment ({}). "
        "{} bytes needed, estimated {} bytes available",
        role,
        size,
        free,
    )


def _publish_attachment(source: Path, target: Path):
    """Do not replace a destination created while Telegram was downloading."""
    if os.name == "nt":
        # Windows rename fails when the target already exists.
        os.rename(source, target)
    else:
        os.link(source, target, follow_symlinks=False)
        source.unlink()


def _move_to_download_path(
    temp_download_path: str, download_path: str, *, shared_free: int | None = None
) -> None:
    """Publish only a complete Bot attachment, including across filesystems."""
    source = Path(temp_download_path)
    target = Path(download_path)
    info = source.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("unsafe_attachment")
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        _publish_attachment(source, target)
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise
        # Bind mounts can share st_dev but require two copies. Reuse the
        # preflight estimate without blocking publication on a new probe.
        if shared_free is not None and info.st_size <= shared_free < 2 * info.st_size:
            _warn_attachment_space("destination copy", info.st_size, shared_free - info.st_size)
        # Copy out of view first. Never expose partial data at the final name.
        with tempfile.TemporaryDirectory(dir=target.parent, prefix=".tmd-") as folder:
            staged = Path(folder) / "attachment"
            shutil.copyfile(source, staged)
            if staged.stat().st_size != info.st_size:
                raise ValueError("incomplete_attachment")
            _publish_attachment(staged, target)
        source.unlink()


def _check_timeout(retry: int, _: int):
    """Check if message download timeout, then add message id into failed_ids

    Parameters
    ----------
    retry: int
        Retry download message times

    message_id: int
        Try to download message 's id

    """
    if retry == 2:
        return True
    return False


# The file name is authoritative for extension rules. MIME subtypes remain
# valid for existing configurations, even when the file has another suffix.
_FORMAT_ALIASES = {
    ("audio", "mpeg"): "mp3",
    ("audio", "mp4"): "m4a",
    ("audio", "x-wav"): "wav",
    ("text", "plain"): "txt",
    ("video", "quicktime"): "mov",
    ("video", "x-matroska"): "mkv",
    ("video", "x-msvideo"): "avi",
    ("application", "x-iso9660-image"): "iso",
    ("application", "x-7z-compressed"): "7z",
    ("application", "x-rar-compressed"): "rar",
    ("application", "vnd.rar"): "rar",
}


def _can_download(
    _type: str, file_formats: dict, file_format: Optional[str], media=None
) -> bool:
    """Match the original Telegram filename, never the generated output name."""
    if _type not in ("audio", "document", "video"):
        return True
    allowed = {item.strip().lower().lstrip(".") for item in file_formats[_type]}
    if "all" in allowed:
        return True
    extension = filename_extension(media)
    if extension and extension in allowed:
        return True
    subtype = (file_format or "").split(";", 1)[0].strip().lower()
    if subtype and subtype in allowed:
        return True
    if extension or not subtype:
        return False
    mime = getattr(media, "mime_type", None) or ""
    family = mime.partition("/")[0].lower() if isinstance(mime, str) else ""
    return _FORMAT_ALIASES.get((family, subtype)) in allowed


def _is_exist(file_path: str) -> bool:
    """
    Check if a file exists and it is not a directory.

    Parameters
    ----------
    file_path: str
        Absolute path of the file to be checked.

    Returns
    -------
    bool
        True if the file exists else False.
    """
    try:
        entry = os.lstat(file_path)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(entry.st_mode) and entry.st_nlink == 1


# pylint: disable = R0912


async def _get_media_meta(
    chat_id: Union[int, str],
    message: pyrogram.types.Message,
    media_obj: Union[Audio, Document, Photo, Video, VideoNote, Voice],
    _type: str,
) -> Tuple[str, str, Optional[str]]:
    """Extract file name and file id from media object.

    Parameters
    ----------
    media_obj: Union[Audio, Document, Photo, Video, VideoNote, Voice]
        Media object to be extracted.
    _type: str
        Type of media object.

    Returns
    -------
    Tuple[str, str, Optional[str]]
        file_name, file_format
    """
    file_name, temp_file_name, file_format = media_paths(
        app, chat_id, message, media_obj, _type, extension=get_extension
    )
    if not isinstance(message, UserMessage):
        # Direct Bot attachments have no Rust output guard.
        for output, base in (
            (file_name, app.save_path),
            (temp_file_name, app.temp_save_path),
        ):
            Path(output).resolve().relative_to(Path(base).resolve())
            try:
                entry = Path(output).lstat()
            except FileNotFoundError:
                continue
            if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
                raise ValueError("unsafe_path")
    return file_name, temp_file_name, file_format


async def add_download_task(
    message: pyrogram.types.Message,
    node: TaskNode,
):
    """Add Download task"""
    if message.empty or node.is_stop_transmission:
        return False
    transfers = getattr(app, "web_transfers", None)
    if transfers is not None:
        if not await transfers.put((message, node)):
            return False
    else:
        await queue.put((message, node))
    node.total_task += 1
    return True


def _matches_existing(target: Path, sizes, matches) -> bool:
    """Check the bytes of one stable, regular file without following links."""
    before = target.lstat()
    if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
        return False
    if before.st_size not in sizes:
        return False

    def open_existing(name, flags):
        # Do not follow a replaced link or block on a substituted FIFO.
        return os.open(
            name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        )

    with open(target, "rb", opener=open_existing) as stream:
        opened = os.fstat(stream.fileno())
        if not os.path.samestat(before, opened) or opened.st_nlink != 1:
            return False
        if not matches(stream, before.st_size):
            return False
        after = target.lstat()
        return (
            os.path.samestat(opened, after)
            and after.st_nlink == 1
            and after.st_size == before.st_size
            and after.st_mtime_ns == before.st_mtime_ns
        )


def _same_message_text(target: Path, payload: bytes) -> bool:
    """Accept only the exact UTF-8 file or the previous Windows writer's output."""
    variants = (payload, payload.replace(b"\n", b"\r\n"))
    return _matches_existing(
        target, {len(blob) for blob in variants},
        lambda stream, size: stream.read(size + 1) in variants,
    )


def _same_attachment(target: Path, partial: Path, size: int) -> bool:
    """Bot metadata does not authenticate an existing file. Compare in bounded chunks."""
    def matches(stream, remaining):
        with partial.open("rb") as source:
            while remaining:
                chunk = source.read(min(remaining, 1024 * 1024))
                if not chunk or stream.read(len(chunk)) != chunk:
                    return False
                remaining -= len(chunk)
            return not source.read(1) and not stream.read(1)

    return _matches_existing(target, {size}, matches)


async def save_msg_to_file(
    app, chat_id: Union[int, str], message: pyrogram.types.Message, *, web_job=None
):
    """Write message text into file"""
    output = text_path(app, chat_id, message)
    if isinstance(message, UserMessage):
        message.download_target = output
    # Text output has no transfer receipt. Never overwrite an existing file.
    folder = output.parent.resolve()
    folder.relative_to(Path(app.save_path).resolve())
    target = folder / output.name
    if web_job:
        web_job.pin_output(target)
    folder.mkdir(parents=True, exist_ok=True)
    if target.is_symlink():
        raise ValueError("unsafe_path")
    payload = (message.text or "").encode("utf-8")
    try:
        if target.exists():
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
        # Keep partial writes off the final path, even if flush or close fails.
        with tempfile.TemporaryDirectory(dir=folder, prefix=".tmd-") as staging:
            pending = Path(staging) / "message.txt"
            with pending.open("xb") as stream:
                if stream.write(payload) != len(payload):
                    raise OSError(errno.EIO, "Incomplete message text")
                stream.flush()
                os.fsync(stream.fileno())
            _publish_attachment(pending, target)
    except FileExistsError:
        if _same_message_text(target, payload):
            return DownloadStatus.SkipDownload, str(target)
        raise
    return DownloadStatus.SuccessDownload, str(target)

async def download_task(
    client: pyrogram.Client, message: pyrogram.types.Message, node: TaskNode
):
    """Download and Forward media"""

    download_status, file_name = await download_media(
        client, message, app.media_types, app.file_formats, node
    )

    if (
        download_status is DownloadStatus.SkipDownload
        and app.enable_download_txt
        and message.text
        and not message.media
    ):
        # Reserving a forum folder can await Telegram after the dequeue check.
        await wait_for_transfer(node)
        if not app.is_running or node.is_stop_transmission:
            return
        download_status, file_name = await save_msg_to_file(
            app, node.chat_id, message, web_job=node.web_job
        )

    file_size = os.path.getsize(file_name) if file_name else 0

    if download_status is DownloadStatus.SuccessDownload:
        # Before the cloud upload, which checks that the file did not change.
        app.set_file_time(message, file_name)

    if node.upload_telegram_chat_id:
        # User delivery is batched by run_upload_history, never by a worker.
        raise RuntimeError("unexpected_user_delivery_route")

    # Only a verified local result is eligible for a cloud retry. Rust
    # supplies its own receipt. Bot attachments and text return the path.
    cloud = app.cloud_drive_config.enable_upload_file
    if (
        cloud and not file_name and download_status is DownloadStatus.SkipDownload
        and isinstance(client, RustUserClient) and message.receipt
        and message.receipt.skipped
    ):
        file_name = str(message.receipt.path)
    if cloud and file_name and download_status in (
        DownloadStatus.SuccessDownload, DownloadStatus.SkipDownload
    ):
        ui_file_name = file_name
        if app.hide_file_name:
            ui_file_name = f"****{os.path.splitext(file_name)[-1]}"

        def cancelled() -> bool:
            return not app.is_running or node.is_stop_transmission

        try:
            if cancelled():
                return
            uploaded = await app.upload_file(
                file_name, update_cloud_upload_stat, (node, message.id, ui_file_name),
                cancelled=cancelled,
            )
            if cancelled():
                return
            if uploaded:
                node.upload_success_count += 1
            else:
                download_status = DownloadStatus.FailedDownload
        finally:
            node.cloud_drive_upload_stat_dict.pop(message.id, None)

    receipt(app, node, message, download_status, file_name, file_size)


def _attachment_unavailable(node: TaskNode) -> tuple[DownloadStatus, None]:
    if node.is_stop_transmission:
        return DownloadStatus.CancelledDownload, None
    return DownloadStatus.FailedDownload, None


async def _fetch_attachment(
    client: pyrogram.Client, message: pyrogram.types.Message, node: TaskNode
) -> pyrogram.types.Message | None:
    """Apply the queued identity and rule on every Bot file reference refresh."""
    for _ in range(3):
        await wait_for_transfer(node)
        if node.is_stop_transmission:
            return None
        try:
            with bot_download(node):
                fresh = await fetch_message(client, message)
            break
        except BOT_FLOOD_WAITS as wait_err:
            await wait_for_bot_limit(node, wait_err.value)
        except Exception:
            # A late RPC failure must not turn a stopped refresh into a failed file.
            if node.is_stop_transmission:
                return None
            raise
    else:
        return None
    if node.is_stop_transmission:
        return None
    if node.attachment_check and not node.attachment_check(fresh):
        logger.warning("Bot attachment changed or no longer matches the download rule")
        return None
    return fresh


# pylint: disable = R0915,R0914


@record_download_status
async def download_media(
    client: pyrogram.client.Client,
    message: pyrogram.types.Message,
    media_types: List[str],
    file_formats: dict,
    node: TaskNode,
):
    """
    Download media from Telegram.

    Each of the files to download are retried 3 times with a
    delay of 5 seconds each.

    Parameters
    ----------
    client: pyrogram.client.Client
        Client to interact with Telegram APIs.
    message: pyrogram.types.Message
        Message object retrieved from telegram.
    media_types: list
        List of strings of media types to be downloaded.
        Ex : `["audio", "photo"]`
        Supported formats:
            * audio
            * document
            * photo
            * video
            * voice
    file_formats: dict
        Dictionary containing the list of file_formats
        to be downloaded for `audio`, `document` & `video`
        media types.

    Returns
    -------
    int
        Current message id.
    """

    # pylint: disable = R0912

    file_name: str = ""
    ui_file_name: str = ""
    task_start_time: float = time.time()
    media_size = 0
    _media = None
    reading_for_upload = False
    try:
        if isinstance(message, UserMessage) != isinstance(client, RustUserClient):
            raise ValueError("wrong_user_client")
        rust = client if isinstance(client, RustUserClient) else None
        if rust is None and (not node.bot or node.bot is not client or node.client is not client):
            raise ValueError("bot_attachment_required")
        media_id = rust.identify(client, message, media_types) if rust else None
        if media_id is None:
            if rust:
                if app.enable_download_txt and message.text and not message.media:
                    await prepare_topic(client, app, node, message, reserve=True)
                else:
                    message.filter_reason = "type"
                return DownloadStatus.SkipDownload, None
            message = await _fetch_attachment(client, message, node)
            if message is None:
                return _attachment_unavailable(node)
        for _type in media_types:
            _media = getattr(message, _type, None)
            if _media is None:
                continue
            if rust:
                # Filter on the original file before claiming a durable topic name.
                if not _can_download(_type, file_formats, media_format(_media, _type), _media):
                    message.filter_reason = "format"
                    return DownloadStatus.SkipDownload, None
                reading_for_upload = bool(node.upload_telegram_chat_id)
                if reading_for_upload and message.has_protected_content:
                    # It may not be sent, so do not download it either.
                    raise ValueError("content_protected")
                await prepare_topic(client, app, node, message, reserve=True)
            file_name, temp_file_name, file_format = await _get_media_meta(
                node.chat_id, message, _media, _type
            )
            if rust:
                message.download_target = file_name
            media_size = getattr(_media, "file_size", 0)

            ui_file_name = file_name
            if app.hide_file_name:
                ui_file_name = f"****{os.path.splitext(file_name)[-1]}"

            if rust or _can_download(_type, file_formats, file_format, _media):
                if media_id is not None:
                    # The wheel owns verification, publication and the retry budget.
                    # Never start a second download after a Rust error.
                    if node.web_job:
                        node.web_job.pin_output(file_name)
                    return await rust.download(
                        message,
                        media_id,
                        media_size,
                        file_name,
                        ui_file_name,
                        node,
                        app.save_path,
                    )
                # A rejected destination must supersede the last successful row.
                attempt = begin_bot_attachment(
                    node, message.id, ui_file_name, media_size, task_start_time
                )
                exists = _is_exist(file_name)
                if not exists and os.path.lexists(file_name):
                    raise ValueError("unsafe_path")
                if exists and os.path.getsize(file_name) != media_size:
                    logger.error(
                        "Existing file size mismatch for message {}", message.id
                    )
                    return DownloadStatus.FailedDownload, None
            else:
                return DownloadStatus.SkipDownload, None

            break
    except Exception as e:
        if isinstance(client, RustUserClient):
            # The config uploader must distinguish a vanished source from
            # an unverified output. This is still before any send attempt.
            if reading_for_upload:
                raise
            from tmd_grammers import DownloadCancelled

            if (
                isinstance(e, DownloadCancelled)
                and node.is_stop_transmission
                and node.web_origin != "config"
            ):
                return DownloadStatus.CancelledDownload, None
            logger.error("User download failed ({})", user_problem(e))
            return DownloadStatus.FailedDownload, None
        logger.error("Bot attachment metadata failed ({})", type(e).__name__)
        return DownloadStatus.FailedDownload, None
    if _media is None:
        return DownloadStatus.SkipDownload, None

    available: dict[str, int] = {}
    message_id = message.id

    for retry in range(3):
        await wait_for_transfer(node)
        if (
            retry == 0
            and not node.is_stop_transmission
            and type(media_size) is int
            and media_size > 0
        ):
            # EXDEV can trigger a copy before publication detects an existing target.
            try:
                # A stalled mount must not hold the queue for an advisory probe.
                async with asyncio.timeout(0.5):
                    available = await asyncio.to_thread(
                        _attachment_space,
                        Path(temp_file_name).parent,
                        Path(file_name).parent,
                    )
            except Exception:
                # Ignore probe or scheduling errors, but propagate cancellation.
                pass
            # A fast executor result can resume inline before the loop runs
            # pause or stop callbacks queued during the filesystem query.
            await asyncio.sleep(0)
            await wait_for_transfer(node)
            for role, free in available.items():
                if not node.is_stop_transmission and free < media_size:
                    _warn_attachment_space(role, media_size, free)
        if node.is_stop_transmission:
            return DownloadStatus.CancelledDownload, None
        try:
            # The Bot library may replace its temporary file on completion.
            # Give every attempt a private, short, unpredictable directory.
            staging = Path(temp_file_name).parent.resolve()
            staging.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=staging, prefix=".tmd-") as folder:
                partial = Path(folder) / "attachment.bin"
                with bot_download(node):
                    downloaded = await client.download_media(
                        message,
                        file_name=str(partial),
                        progress=update_download_status,
                        progress_args=(message_id, ui_file_name, task_start_time, node, client),
                    )
                # Pyrogram can return None on stop, or finish without a callback.
                if node.is_stop_transmission:
                    return DownloadStatus.CancelledDownload, None
                if not downloaded:
                    continue
                if Path(downloaded) != partial:
                    raise ValueError("unexpected_attachment_path")
                _check_download_finish(media_size, str(partial), ui_file_name)
                try:
                    await asyncio.to_thread(
                        _move_to_download_path,
                        str(partial),
                        file_name,
                        shared_free=available.get(_SHARED_VOLUME),
                    )
                except FileExistsError:
                    if await asyncio.to_thread(_same_attachment, Path(file_name), partial, media_size):
                        # The full attachment was transferred to staging, not reused.
                        attempt.finish("verified_skip", 0)
                        if app.cloud_drive_config.enable_upload_file:
                            return DownloadStatus.SkipDownload, file_name
                        return DownloadStatus.SkipDownload, None
                    logger.error("Existing file content mismatch for message {}", message.id)
                    return DownloadStatus.FailedDownload, None
                logger.success(f"{_t('Successfully downloaded')} - {ui_file_name}")
                return DownloadStatus.SuccessDownload, file_name
        except pyrogram.errors.exceptions.bad_request_400.BadRequest:
            logger.warning(
                f"Message[{message.id}]: {_t('file reference expired, refetching')}..."
            )
            await node.wait_retry(RETRY_TIME_OUT)
            await wait_for_transfer(node)
            if node.is_stop_transmission:
                return DownloadStatus.CancelledDownload, None
            message = await _fetch_attachment(client, message, node)
            if message is None:
                return _attachment_unavailable(node)
            if _check_timeout(retry, message.id):
                # pylint: disable = C0301
                logger.error(
                    f"Message[{message.id}]: "
                    f"{_t('file reference expired for 3 retries, download skipped.')}"
                )
        except BOT_FLOOD_WAITS as wait_err:
            logger.warning("Message[{}]: FlowWait {}", message.id, wait_err.value)
            await wait_for_bot_limit(node, wait_err.value)
            if node.is_stop_transmission:
                return DownloadStatus.CancelledDownload, None
        except TypeError:
            # pylint: disable = C0301
            logger.warning(
                f"{_t('Timeout Error occurred when downloading Message')}[{message.id}], "
                f"{_t('retrying after')} {RETRY_TIME_OUT} {_t('seconds')}"
            )
            await node.wait_retry(RETRY_TIME_OUT)
            if node.is_stop_transmission:
                return DownloadStatus.CancelledDownload, None
            if _check_timeout(retry, message.id):
                logger.error(
                    f"Message[{message.id}]: {_t('Timing out after 3 reties, download skipped.')}"
                )
        except Exception as e:
            logger.error("Bot attachment download failed ({})", type(e).__name__)
            break

    return DownloadStatus.FailedDownload, None


def _load_config():
    """Load config"""
    app.load_config()


def _check_config() -> bool:
    """Check config"""
    logger.remove()
    if sys.stderr:
        logger.add(sys.stderr, diagnose=False)
    print_meta(logger)
    try:
        _load_config()
        logger.add(
            os.path.join(app.log_file_path, "tdl.log"),
            rotation="10 MB",
            retention="10 days",
            level=app.log_level,
            diagnose=False,
        )
    except ConfigError as exc:
        logger.error("Configuration error ({})", str(exc))
        return False
    except FileNotFoundError:
        logger.error("Missing configuration. Copy the example YAML files into your working directory.")
        return False
    except Exception as e:
        logger.error("Configuration error ({})", user_problem(e))
        return False

    return True


async def consume_download(client, message, node):
    """Publish exactly one final result, including text and cloud operations."""
    try:
        await wait_for_transfer(node)
        if not app.is_running or node.is_stop_transmission:
            return
        await download_task(node.client or client, message, node)
    except Exception as e:
        receipt(app, node, message, DownloadStatus.FailedDownload)
        logger.error("Download task failed ({})", user_problem(e))
    if app.is_running and not node.is_stop_transmission:
        transfers = getattr(app, "web_transfers", None)
        if transfers is None:
            await report_bot_status(node.bot, node)
        else:
            transfers.report_progress(node)
    # Cancellation exits before here. During drain, IPC errors can resemble a
    # regular failure, so settlement also checks the application lifecycle.
    if node.web_job and node.web_origin == "web":
        node.web_job.finish_download()


async def worker(client: pyrogram.client.Client):
    """Acknowledge the item after any forwarding and uploads have completed."""
    while app.is_running:
        message, node = await queue.get()
        try:
            await consume_download(client, message, node)
        finally:
            queue.task_done()


async def download_chat_task(
    client: pyrogram.Client,
    chat_download_config: ChatDownloadConfig,
    node: TaskNode,
    *,
    source=None,
    progress: Progress | None = None,
):
    """Read a chat to its end. The same node goes on where its last pass stopped."""
    if node.bot:
        source = await client.get_chat(node.chat_id)
    else:
        # Web already checked and pinned the exact source before launching.
        if source is None:
            source = await client.configured_chat(node.chat_id, "source")
        if node.source_id is not None and source.id != node.source_id:
            raise ValueError("wrong_peer")
        node.has_protected_content = source.has_protected_content
    node.source_id = source.id
    skip = app.skipped_ids(source, node.chat_id)
    if node.upload_telegram_chat_id:
        from module.user_delivery import run_upload_history

        return await run_upload_history(
            client,
            app,
            node,
            chat_download_config,
            download_media,
            save_msg_to_file,
            skip,
        )
    expression = chat_download_config.download_filter
    begin_history(node, source, expression, "channel")
    configured = not node.bot and node.web_origin == "config"
    node.download_filter = expression
    if node.scan is None:
        if configured:
            progress = configured_progress(client, node, chat_download_config, skip=skip)
        DownloadScan(
            client, app, node,
            progress or Progress.temporary(chat_download_config.last_read_message_id),
            # Only captions need the whole album. Files are otherwise independent.
            grouped=needs_caption(app, expression),
            skip=skip,
            enqueue=add_download_task,
        )
    scan = node.scan
    scan.patient = node.follow
    # The limit of a rule applies to each pass.
    scan.count = 0
    if await scan.run():
        code = scan.problem()
        if configured or progress:
            # What cannot be read now stays on the list. That alone is no failure.
            app.download_failed |= configured and code is not None and not node.follow
        else:
            code = code or scan.unreadable()
        if code and (node.follow or not node.failed_download_task):
            node.scan_failed(code)
    if not scan.stopped():
        node.checks += 1
        node.checked, node.found = time.time(), scan.count
    node.is_running = True


async def download_all_chat(client: pyrogram.Client):
    """Each rule can discover its next file while other rules download or send."""

    async def scan(value):
        node, reported = value.node, 0
        if getattr(app, "task_registry", None):
            job = app.task_registry.attach(node, "config")
            if not value.upload_telegram_chat_id:
                job.again = partial(scan, value)
        while True:
            try:
                await download_chat_task(client, value, node)
            except Exception as e:
                node.scan_failed(user_problem(e))
                app.download_failed |= not node.follow
                logger.warning("History task failed {}", delivery_feedback(e))
            finally:
                count = len(node.pending_retry_ids)
                if count and count != reported:
                    logger.warning(
                        "{} messages are unfinished. Sends awaiting review stay paused. "
                        "Use skip_message_ids to skip unwanted messages.", count
                    )
                reported = count
                job = node.web_job
                if job and job.history:
                    try:
                        job.ledger.set_pending_retry(job.history, count)
                    except Exception as exc:
                        job.history_error(exc)
            if not await node.next_check(app):
                return

    async with asyncio.TaskGroup() as group:
        for key, value in app.chat_download_config.items():
            if not app.is_running:
                break
            value.node = TaskNode(
                chat_id=key,
                upload_telegram_chat_id=value.upload_telegram_chat_id,
                start_offset_id=value.last_read_message_id,
                end_offset_id=value.end_message_id,
                limit=value.limit,
            )
            value.node.follow = value.follow
            group.create_task(scan(value))


async def run_until_all_task_finish(producer=None):
    """A headless run ends after the producer and the transfer queue have drained."""
    while app.is_running and not app.restart_program:
        if producer is not None:
            if not producer.done():
                await asyncio.wait([producer], timeout=1)
                continue
            producer.result()
            producer = None
        if not getattr(app, "enable_web", False) and not app.bot_token:
            try:
                transfers = getattr(app, "web_transfers", None) or queue
                await asyncio.wait_for(transfers.join(), timeout=1)
            except asyncio.TimeoutError:
                # A paused queue may stay nonempty until the requested restart.
                continue
            return
        await asyncio.sleep(1)


def _run_tracked(coro, tasks):
    """Keep a handle if Ctrl+C interrupts run_until_complete."""
    task = app.loop.create_task(coro)
    tasks.append(task)
    app.loop.run_until_complete(task)


async def start_server(client: pyrogram.Client):
    """
    Start the server using the provided client.
    """
    await client.start()


async def _cancel_tasks(tasks):
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


async def stop_server(client: pyrogram.Client, workers=()):
    """Let the engine flush checkpoints before cancelling its callers."""
    await _cancel_tasks(workers)
    await client.stop()


async def _shutdown(client, control_tasks, workers, controller=None):
    try:
        try:
            if app.bot_token:
                quiesce_bot()
            await client.drain()
        finally:
            try:
                if controller:
                    await controller.close()
            finally:
                await _cancel_tasks(control_tasks)
                if app.bot_token:
                    await stop_download_bot()
    finally:
        await stop_server(client, workers)


def create_user_client():
    """Select the user account owner once. Startup failures never switch it."""
    return RustUserClient(app)


def main():
    """Main function of the downloader."""
    control_tasks = []
    workers = []
    transfers = None
    client = create_user_client()
    ready = False
    web = None
    terminate = False
    sigterm_installed = False

    def request_stop():
        nonlocal terminate
        terminate = True
        app.is_running = False
        if web:
            web.controller.stopping = True
            web.controller.wake.set()

    app.download_failed = False
    try:
        if app.enable_web:
            app.pre_run(prepare_cloud=False)
            setup = first_run.desktop_setup(app, desktop=_DESKTOP)
            web = init_web(app, setup=setup)
            first_run.announce(app, desktop=_DESKTOP, setup=setup)
        else:
            app.pre_run()
            try:
                _run_tracked(start_server(client), control_tasks)
            except LoginRequired:
                client.first_login()
                _run_tracked(start_server(client), control_tasks)

        # Docker stops both batch and Web jobs with SIGTERM. Keep the normal
        # signal disposition during synchronous first login (loop not running).
        if os.name == "posix" and threading.current_thread() is threading.main_thread():
            app.loop.add_signal_handler(signal.SIGTERM, request_stop)
            sigterm_installed = True
        if web:
            _run_tracked(web.controller.connect(client), control_tasks)
            if terminate:
                raise asyncio.CancelledError
            app.pre_run()
        logger.success(_t("Successfully started (Press Ctrl+C to stop)"))

        if app.max_download_task < 1:
            raise ValueError("max_download_task must be positive")
        transfers = app.web_transfers = WebTransfers(
            app.max_download_task,
            lambda msg, node: consume_download(client, msg, node),
            running=lambda: app.is_running,
        )
        workers.append(app.loop.create_task(transfers.run()))
        if web:
            from module.web_tasks import TaskRegistry

            app.task_registry = TaskRegistry(
                app, client, add_download_task, download_chat_task
            )
        if app.bot_token:
            _run_tracked(
                start_download_bot(app, client, add_download_task, download_chat_task),
                control_tasks,
            )
        if web:
            _run_tracked(app.task_registry.start(), control_tasks)
            web.controller.ready(app.task_registry)
        ready = True
        producer = app.loop.create_task(download_all_chat(client))
        control_tasks.append(producer)
        _run_tracked(run_until_all_task_finish(producer), control_tasks)
    except KeyboardInterrupt:
        logger.info(_t("KeyboardInterrupt"))
    except asyncio.CancelledError:
        if not terminate:
            raise
    except Exception as e:
        app.download_failed = True
        logger.error("Startup or control task failed ({})", user_problem(e))
    finally:
        app.is_running = False
        if transfers is not None:
            transfers.close()
        if sigterm_installed:
            app.loop.remove_signal_handler(signal.SIGTERM)
        if web:
            try:
                web.close()
            except (Exception, asyncio.CancelledError) as exc:
                app.download_failed = True
                logger.error("Web shutdown failed ({})", type(exc).__name__)
        try:
            app.loop.run_until_complete(
                _shutdown(
                    client, control_tasks, workers, web.controller if web else None
                )
            )
        except (Exception, asyncio.CancelledError) as exc:
            app.download_failed = True
            logger.error("Shutdown failed ({})", type(exc).__name__)
        logger.info(_t("Stopped!"))
        # check_for_updates(app.proxy)
        if ready:
            logger.info(f"{_t('update config')}......")
            app.update_config()
            logger.success(
                f"{_t('total download')} {app.total_download_task}, "
                f"{_t('total upload file')} "
                f"{app.cloud_drive_config.total_upload_success_file_count}"
            )
    return (ready or terminate) and not app.download_failed


def cli():
    if sys.argv[1:2] == ["--reconcile-delivery"]:
        from tmd_grammers.reconcile import main as reconcile

        return reconcile(sys.argv[2:])
    if sys.argv[1:] in (["--check-runtime"], ["--check-runtime", "--volumes"]):
        from module.runtime_check import check

        check(volumes="--volumes" in sys.argv)
        return
    if sys.argv[1:]:
        raise SystemExit(
            "Usage: media_downloader.py [--check-runtime [--volumes] | --reconcile-delivery DATABASE ...]"
        )
    try:
        first_run.prepare(
            Path.cwd(), Path(CONFIG_NAME).absolute().parent, os.environ, desktop=_DESKTOP
        )
    except ConfigError as exc:
        raise SystemExit(str(exc)) from None
    except OSError:
        raise SystemExit(
            "Cannot create configuration. Use a writable folder and check for an existing installation."
        ) from None
    if not _check_config():
        raise SystemExit(2)
    if not main():
        raise SystemExit(1)


if __name__ == "__main__":
    cli()
