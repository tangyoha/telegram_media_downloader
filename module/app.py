"""Application module"""

import asyncio
import copy
import os
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Callable, List, Optional, Union

from loguru import logger
from ruamel import yaml

from module.cloud_drive import CloudDrive, CloudDriveConfig
from module.filter import Filter
from module.forum_topics import FORMATS
from module.language import Language, _t, set_language
from module.mounted_yaml import read_yaml_bytes
from module.state_files import atomic_yaml
from module.config_store import ConfigStore
from utils.format import replace_date_time, validate_title
from utils.meta_data import MetaData

from module.config_yaml import (
    ConfigError,
    chat_rules,
    checked_media,
    checked_rows,
    config_yaml,
    configured_proxy,
    peer_key,
    retry_ids,
    runtime_peer,
)

_yaml = config_yaml()
# pylint: disable = R0902


class DownloadStatus(Enum):
    """Download status"""

    SkipDownload = 1
    SuccessDownload = 2
    FailedDownload = 3
    Downloading = 4


class ForwardStatus(Enum):
    """Forward status"""

    SkipForward = 1
    SuccessForward = 2
    FailedForward = 3
    Forwarding = 4
    StopForward = 5
    CacheForward = 6


class TaskType(Enum):
    """Task Type"""

    Download = 1
    Forward = 2
    ListenForward = 3


class QueryHandler(Enum):
    """Query handler"""

    StopDownload = 1
    StopForward = 2
    StopListenForward = 3


@dataclass
class UploadProgressStat:
    """Upload task"""

    file_name: str
    total_size: int
    upload_size: int
    start_time: float
    last_stat_time: float
    upload_speed: float


@dataclass
class CloudDriveUploadStat:
    """Cloud drive upload task"""

    file_name: str
    transferred: str
    total: str
    percentage: str
    speed: str
    eta: str


class QueryHandlerStr:
    """Query handler"""

    _strMap = {
        QueryHandler.StopDownload.value: "stop_download",
        QueryHandler.StopForward.value: "stop_forward",
        QueryHandler.StopListenForward.value: "stop_listen_forward",
    }

    @staticmethod
    def get_str(value):
        """
        Get the string value associated with the given value.

        Parameters:
            value (any): The value for which to retrieve the string value.

        Returns:
            str: The string value associated with the given value.
        """
        return QueryHandlerStr._strMap[value]


class TaskNode:
    """Task node"""

    # pylint: disable = R0913
    def __init__(
        self,
        chat_id: Union[int, str],
        from_user_id: Union[int, str] = None,
        reply_message_id: int = 0,
        replay_message: str = None,
        upload_telegram_chat_id: Union[int, str] = None,
        has_protected_content: bool = False,
        download_filter: str = None,
        limit: int = 0,
        start_offset_id: int = 0,
        end_offset_id: int = 0,
        bot=None,
        task_type: TaskType = TaskType.Download,
        task_id: int = 0,
        topic_id: int = 0,
    ):
        self.chat_id = chat_id
        self.from_user_id = from_user_id
        self.upload_telegram_chat_id = upload_telegram_chat_id
        self.reply_message_id = reply_message_id
        self.reply_message = replay_message
        self.has_protected_content = has_protected_content
        self.download_filter = download_filter
        self.limit = limit
        self.history_exhausted = False
        self.start_offset_id = start_offset_id
        self.end_offset_id = end_offset_id
        self.bot = bot
        self.task_id = task_id
        self.task_type = task_type
        self.total_task = 0
        self.total_download_task = 0
        self.failed_download_task = 0
        self.success_download_task = 0
        self.skip_download_task = 0
        self.filtered_before_queue = 0
        self.pending_retry_ids: set[int] = set()
        self.last_reply_time = time.time()
        self.last_edit_msg: str = ""
        self.total_download_byte = 0
        self.forward_msg_detail_str: str = ""
        self.total_forward_task: int = 0
        self.success_forward_task: int = 0
        self.failed_forward_task: int = 0
        self.skip_forward_task: int = 0
        self.is_running: bool = False
        self.client = None
        self.upload_user = None
        self.upload_success_count: int = 0
        self.web_job = None
        self.web_origin = "config" if bot is None else "bot"
        self.web_done = False
        self.is_paused = False
        self._resume = asyncio.Event()
        self.on_pause = None
        self.paused = asyncio.Event()
        self._resume.set()
        self.is_stop_transmission = False
        self.download_status: dict = {}
        self._recent_status = OrderedDict()
        self.upload_stat_dict: dict = {}
        self.topic_id = topic_id
        # The destination topic (above) is independent of the read scope.
        self.source_topic_id = None
        self.archive = None
        self.reply_to_message = None
        self.source_id = None
        self.listener_cursor = None
        self.before_delivery = None
        self.listener_pending = False
        self.listener_polling = False
        self.listener_album = None
        self.listener_mode = None
        self.listener_needs_check = False
        self.listener_blocked = False
        self.listener_pause_notified = False
        self.cloud_drive_upload_stat_dict: dict = {}

    def is_finish(self):
        """If is finish"""
        return self.is_stop_transmission or (
            self.is_running
            and self.task_type != TaskType.ListenForward
            and self.total_task == self.total_download_task
        )

    async def wait_resume(self):
        while self.is_paused and not self.is_stop_transmission:
            await self._resume.wait()

    def pause(self, flag):
        self.is_paused = flag
        if flag:
            self._resume.clear()
            self.paused.set()
        else:
            self._resume.set()
            self.paused.clear()
        if self.on_pause:
            self.on_pause(self)

    def stop_transmission(self):
        """Stop task"""
        self.is_stop_transmission = True
        self.pause(False)

    def scan_failed(self, code):
        if not self.web_job:
            return
        # A producer may fail between pages. Files already accepted by the
        # workers must still be pausable until their final receipts arrive.
        if self.task_type == TaskType.Download and not self.upload_telegram_chat_id and (
            self.total_task > self.total_download_task
        ):
            self.web_job.scan_error = code
            self.is_running = True
        else:
            self.web_job.error = code

    def record_download(self, mid: int, status: DownloadStatus):
        """Only config tasks use this map to checkpoint and rebuild retry lists."""
        self.download_status[mid] = status
        if self.web_origin == "config":
            return
        self._recent_status.pop(mid, None)
        if status is not DownloadStatus.Downloading:
            self._recent_status[mid] = None
            if len(self._recent_status) > 256:
                expired, _ = self._recent_status.popitem(last=False)
                self.download_status.pop(expired, None)

    def stat(self, status: DownloadStatus):
        """
        Updates the download status of the task.

        Args:
            status (DownloadStatus): The status of the download task.

        Returns:
            None
        """
        self.total_download_task += 1
        if status is DownloadStatus.SuccessDownload:
            self.success_download_task += 1
        elif status is DownloadStatus.SkipDownload:
            self.skip_download_task += 1
        else:
            self.failed_download_task += 1

    def stat_forward(self, status: ForwardStatus, count: int = 1):
        """Stat upload"""
        if self.web_job:
            self.web_job.activity = time.time()
        self.total_forward_task += count
        if status is ForwardStatus.SuccessForward:
            self.success_forward_task += count
        elif status is ForwardStatus.SkipForward:
            self.skip_forward_task += count
        else:
            self.failed_forward_task += count

    def can_reply(self):
        """
        Checks if the bot can reply to a message
            based on the time elapsed since the last reply.

        Returns:
            True if the time elapsed since
                the last reply is greater than 1 second, False otherwise.
        """
        cur_time = time.time()
        if cur_time - self.last_reply_time > 1.0:
            self.last_reply_time = cur_time
            return True

        return False


class LimitCall:
    """Limit call"""

    def __init__(
        self,
        max_limit_call_times: int = 0,
        limit_call_times: int = 0,
        last_call_time: float = 0,
    ):
        """
        Initializes the object with the given parameters.

        Args:
            max_limit_call_times (int): The maximum limit of call times allowed.
            limit_call_times (int): The current limit of call times.
            last_call_time (int): The time of the last call.

        Returns:
            None
        """
        self.max_limit_call_times = max_limit_call_times
        self.limit_call_times = limit_call_times
        self.last_call_time = last_call_time

    async def wait(self, node: TaskNode):
        """
        Wait for a certain period of time before continuing execution.

        This function does not take any parameters.

        This function does not return anything.
        """
        while True:
            now = time.time()
            time_span = now - self.last_call_time
            if node.is_stop_transmission:
                break

            if time_span > 60:
                self.limit_call_times = 0
                self.last_call_time = now

            if self.limit_call_times + 1 <= self.max_limit_call_times:
                self.limit_call_times += 1
                break

            # logger.debug("Waiting for 10 seconds...")
            await asyncio.sleep(1)


class ChatDownloadConfig:
    """Chat Message Download Status"""

    # The inclusive cursor one past the last possible Telegram message is a
    # local checkpoint only. Never submit this value as a 32-bit IPC ID.
    HISTORY_END = 2**31

    def __init__(self):
        # need storage
        self.download_filter: str = None
        self.ids_to_retry: list = []
        # A vanished member must not turn a pending upload into a partial album.
        # Telegram album IDs are strings. Legacy member lists use the first
        # numeric message ID until the album can be identified on a retry.
        self.retry_albums: dict[str | int, tuple[int, ...]] = {}
        self.retry_route: tuple[int, int | None] | None = None
        self.last_read_message_id = 0
        self.end_message_id = 0
        self.limit = 0
        self.finish_task: int = 0
        self.upload_telegram_chat_id: Union[int, str] = None
        self.node: TaskNode = TaskNode(0)

    def load_retry_context(self, row):
        """Check saved identities without expanding the list of retryable messages."""
        def valid_peer(value):
            return type(value) is int and 0 < abs(value) < 2**63

        route = row.get("retry_route")
        if "retry_route" in row and (
            not isinstance(route, list) or len(route) != 2
            or not valid_peer(route[0]) or route[0] == route[1]
            or (route[1] is not None and not valid_peer(route[1]))
        ):
            raise ConfigError("Invalid pending retry route")
        self.retry_route = tuple(route) if route else None
        groups = row.get("retry_albums", [])
        if not isinstance(groups, list):
            raise ConfigError("Invalid pending album list")
        remaining = set(self.ids_to_retry)
        self.retry_albums.clear()
        for item in groups:
            legacy = isinstance(item, list)
            if not legacy and not (
                isinstance(item, dict) and set(item) == {"group_id", "ids"}
                and isinstance(item["group_id"], str) and item["group_id"]
            ):
                raise ConfigError("Invalid pending album")
            group = item if legacy else item["ids"]
            ids = retry_ids(group)
            minimum = 2 if legacy else 1
            if not minimum <= len(ids) <= 10 or sorted(ids) != group or not ids <= remaining:
                raise ConfigError("Invalid pending album members")
            key = group[0] if legacy else item["group_id"]
            if key in self.retry_albums or (route and route[1] is None):
                raise ConfigError("Invalid pending album identity")
            remaining.difference_update(ids)
            self.retry_albums[key] = tuple(group)

    async def candidates(self, client, node: TaskNode, *, on_retry_page=None):
        """One ordered stream, with a fixed cursor even if a worker checkpoints."""
        source = node.source_id or node.chat_id
        target = node.upload_telegram_chat_id
        route = (source, target or None)
        # Only a plain legacy retry list may inherit the current destination.
        # A known pending upload must never turn into a download or change peers.
        if self.ids_to_retry and (
            (self.retry_route and self.retry_route != route)
            or (self.retry_albums and not self.retry_route)
        ):
            node.pending_retry_ids.update(self.ids_to_retry)
            logger.warning("Pending retries paused. Check retry_route in data.yaml before resuming.")
            raise ValueError("retry_route_mismatch")
        self.retry_route = route
        cursor = self.last_read_message_id
        retries = set(self.ids_to_retry)
        older = sorted(mid for mid in retries if mid < cursor)
        if older:
            logger.info("{}...", _t("Downloading files failed during last run"))
        for start in range(0, len(older), 128):
            requested = older[start : start + 128]
            found = await client.get_messages(source, requested)
            node.pending_retry_ids.update(set(requested) - {row.id for row in found})
            if on_retry_page:
                on_retry_page(found)
            for row in found:
                yield row
        if cursor == self.HISTORY_END:
            node.history_exhausted = True
            return
        # IDs at or above the cursor are retried by this ordered scan. A
        # deleted message leaves a gap instead of returning a lookup error.
        unseen = {
            mid for mid in retries
            if mid >= cursor
            and (not node.end_offset_id or mid <= node.end_offset_id)
        }
        count = last = 0
        async for row in client.history(
            source,
            cursor=cursor,
            end=node.end_offset_id,
            limit=node.limit,
            ascending=True,
        ):
            count += 1
            last = row.id
            unseen.discard(last)
            yield row
        # Do not count IDs beyond a truncated page as missing.
        if node.limit and count >= node.limit:
            unseen = {mid for mid in unseen if mid <= last}
        else:
            node.history_exhausted = True
        node.pending_retry_ids.update(unseen)


def get_config(config, key, default=None, val_type=str, verbose=True):
    """
    Retrieves a configuration value from the given `config` dictionary
    based on the specified `key`.

    Args:
        config (dict): A dictionary containing the configuration values.
        key (str): The key of the configuration value to retrieve.
        default (Any, optional): The default value to be returned
            if the `key` is not found.
        val_type (type, optional): The data type of the configuration value.
        verbose (bool, optional): A flag indicating whether to print
            a warning message if the `key` is not found.

    Returns:
        The configuration value associated with the specified `key`,
         converted to the specified `type`. If the `key` is not found,
         the `default` value is returned.
    """
    val = config.get(key, default)
    if isinstance(val, val_type):
        return val

    if verbose:
        logger.warning(f"{key} is not {val_type.__name__}")

    return default


DEFAULT_WEB_HOST = "0.0.0.0"


class Application:
    """Application load config and update config."""

    def __init__(
        self,
        config_file: str,
        app_data_file: str,
        application_name: str = "UndefineApp",
        *,
        runtime=True,
    ):
        """
        Init and update telegram media downloader config

        Parameters
        ----------
        config_file: str
            Config file name

        app_data_file: str
            App data file

        application_name: str
            Application Name

        """
        self.config_file: str = config_file
        self.app_data_file: str = app_data_file
        self.application_name: str = application_name
        self.download_filter = Filter()
        self.bot_download_filter = ""
        self.is_running = True

        self.total_download_task = 0

        self.chat_download_config: dict = {}
        self._since_checkpoint = 0

        self.save_path = os.path.join(os.path.abspath("."), "downloads")
        self.temp_save_path = os.path.join(os.path.abspath("."), "temp")
        self.api_id: str = ""
        self.api_hash: str = ""
        self.bot_token: str = ""
        self.media_types: List[str] = []
        self.file_formats: dict = {}
        self.proxy: dict = {}
        self.restart_program = False
        self.config: dict = {}
        self.app_data: dict = {}
        self.topic_folder_format = "title_id"
        self.file_path_prefix: List[str] = ["chat_title", "media_datetime"]
        self.file_name_prefix: List[str] = ["message_id", "file_name"]
        self.file_name_prefix_split: str = " - "
        self.log_file_path = os.path.join(os.path.abspath("."), "log")
        self.session_file_path = os.path.join(os.path.abspath("."), "sessions")
        self.cloud_drive_config = CloudDriveConfig()
        self.hide_file_name = False
        self.caption_name_dict: dict = {}
        self.max_concurrent_transmissions: int = 8
        self.enable_web = False
        self.web_host: str = DEFAULT_WEB_HOST
        self.web_port: int = 5000
        self.max_download_task: int = 4
        self.telegram_backend = "rust_ipc"
        self.telegram_schedule = "priority"
        self.telegram_user_id = None
        self.telegram_forward_mode = "copy"
        self.download_failed = False
        self.language = Language.EN
        self.after_upload_telegram_delete: bool = False
        self.web_login_secret: str = ""
        self.debug_web: bool = False
        self.log_level: str = "INFO"
        self.start_timeout: int = 60
        self.allowed_user_ids: yaml.comments.CommentedSeq = yaml.comments.CommentedSeq(
            []
        )
        self.date_format: str = "%Y_%m"
        self.drop_no_audio_video: bool = False
        self.enable_download_txt: bool = False
        self.filter_advertisement_list: yaml.comments.CommentedSeq = (
            yaml.comments.CommentedSeq([])
        )
        self.replace_advertisement_list: yaml.comments.CommentedSeq = (
            yaml.comments.CommentedSeq([])
        )
        self.group_add_advertisement: dict = {}
        self.forward_limit_call = LimitCall(max_limit_call_times=33)

        self.store = ConfigStore()
        self.web_trusted_proxies = []
        self.web_public_origin = ""
        self.task_registry = None
        self._pending_language = None
        if not runtime:
            return
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)

        self.executor = ThreadPoolExecutor(
            min(32, (os.cpu_count() or 0) + 4), thread_name_prefix="multi_task"
        )

    def _checked_filter(self, expression, name):
        if expression is None:
            return ""
        if not isinstance(expression, str):
            raise ConfigError(f"Invalid {name}")
        expression = replace_date_time(expression)
        if expression and not self.download_filter.validate_rule(expression)[0]:
            raise ConfigError(f"Invalid {name}")
        return expression

    # pylint: disable = R0915
    def assign_config(self, _config: dict) -> bool:
        """assign config from str.

        Parameters
        ----------
        _config: dict
            application config dict

        Returns
        -------
        bool
        """
        # pylint: disable = R0912
        # TODO: judge the storage if enough,and provide more path
        if not isinstance(_config, dict):
            raise ConfigError("Expected a YAML mapping in config.yaml")
        for old in ("download_engine", "telegram_backend"):
            if old in _config and _config[old] not in (
                "rust_ipc",
                "rust",
                "pyrogram",
                "python",
            ):
                raise ConfigError(
                    "Remove download_engine and set telegram_backend: rust_ipc. Back up the old user session, then sign in once in a terminal."
                )
        schedule = _config.get("telegram_schedule", "priority")
        if schedule not in ("priority", "single"):
            raise ConfigError(
                "Use telegram_schedule: priority or single. "
                "Remove the legacy scheduler setting before restarting."
            )
        self.telegram_schedule = schedule
        if _config.get("save_path") is not None:
            if (
                not isinstance(_config["save_path"], str)
                or not _config["save_path"].strip()
            ):
                raise ConfigError("save_path must be a non-empty directory name")
            self.save_path = _config["save_path"]
        self.telegram_user_id = _config.get("telegram_user_id")
        if self.telegram_user_id is not None and (
            type(self.telegram_user_id) is not int
            or not 0 < self.telegram_user_id < 2**63
        ):
            raise ConfigError(
                "telegram_user_id requires rust_ipc and a positive integer"
            )
        self.telegram_forward_mode = _config.get("telegram_forward_mode", "copy")
        if self.telegram_forward_mode not in ("forward", "copy"):
            raise ConfigError("telegram_forward_mode must be copy or forward")
        self.api_id = _config.get("api_id")
        self.api_hash = _config.get("api_hash")
        self.bot_token = _config.get("bot_token", "")
        if self.api_id is not None and (
            isinstance(self.api_id, bool)
            or not str(self.api_id).isascii()
            or not str(self.api_id).isdecimal()
            or not 0 < int(self.api_id) < 2**31
        ):
            raise ConfigError("Invalid api_id")
        for key in (
            "max_download_task",
            "max_concurrent_transmissions",
            "start_timeout",
            "forward_limit",
        ):
            if key in _config and (
                type(_config[key]) is not int or _config[key] < 1
            ):
                raise ConfigError(f"{key} must be a positive integer")
        if self.bot_token and not _config.get("enable_web"):
            if not self.api_id or not self.api_hash:
                raise ConfigError("Pyrogram requires api_id and api_hash")

        self.media_types, self.file_formats = checked_media(_config)

        self.hide_file_name = _config.get("hide_file_name", False)

        # option
        self.proxy = configured_proxy(_config)
        if _config.get("restart_program"):
            self.restart_program = _config["restart_program"]
        self.topic_folder_format = _config.get("topic_folder_format", "title_id")
        if self.topic_folder_format not in FORMATS.values():
            raise ConfigError("topic_folder_format must be title_id, title or id")
        folders = _config.get("file_path_prefix")
        self.file_path_prefix = (
            ["chat_title", "media_datetime"] if folders is None else folders
        )
        self.file_name_prefix = _config.get("file_name_prefix") or [
            "message_id",
            "file_name",
        ]

        drive = _config.get("upload_drive") or {}
        if not isinstance(drive, dict):
            raise ConfigError("upload_drive must be a mapping")
        self.cloud_drive_config = CloudDriveConfig()
        for name in ("enable_upload_file", "before_upload_file_zip", "after_upload_file_delete"):
            if name in drive:
                if type(drive[name]) is not bool:
                    raise ConfigError(f"{name} must be true or false")
                setattr(self.cloud_drive_config, name, drive[name])
        for name in ("rclone_path", "remote_dir", "upload_adapter"):
            if drive.get(name):
                if not isinstance(drive[name], str):
                    raise ConfigError(f"Invalid {name}")
                setattr(self.cloud_drive_config, name, drive[name])
        if self.cloud_drive_config.enable_upload_file and (
            not self.cloud_drive_config.remote_dir
            or self.cloud_drive_config.upload_adapter not in ("rclone", "aligo")
        ):
            raise ConfigError("Set upload_drive.remote_dir and select rclone or aligo")

        self.file_name_prefix_split = _config.get(
            "file_name_prefix_split", self.file_name_prefix_split
        )
        self.web_host = _config.get("web_host", DEFAULT_WEB_HOST)
        self.web_port = _config.get("web_port", self.web_port)

        if type(self.web_port) is not int or not 1 <= self.web_port <= 65535:
            raise ConfigError("web_port must be an integer between 1 and 65535")
        if not isinstance(self.web_host, str) or not self.web_host.strip():
            raise ConfigError("web_host must be a hostname or IP address")

        # Preserve the per-task read-ahead cap independently of the file turn.
        slots = 1 if schedule == "single" else 4
        self.max_download_task = min(slots, _config.get("max_download_task", slots))

        # MTProto connections are independent of file scheduling.
        self.max_concurrent_transmissions = min(8, _config.get("max_concurrent_transmissions",8))

        language = _config.get("language", "EN")
        if not isinstance(language, str):
            raise ConfigError("language must be a string")

        try:
            self.language = Language[language.upper()]
        except KeyError:
            pass

        delete = _config.get("after_upload_telegram_delete", False)
        if type(delete) is not bool:
            raise ConfigError(
                "after_upload_telegram_delete must be true or false without quotes"
            )
        self.after_upload_telegram_delete = delete

        self.web_trusted_proxies = _config.get("web_trusted_proxies", [])
        self.web_public_origin = _config.get("web_public_origin", "")
        self.enable_web = _config.get("enable_web", False)
        self.web_login_secret = _config.get("web_login_secret", "")
        # Ignore legacy debug_web on every interface. Never enable the debugger.
        self.debug_web = False
        if type(self.enable_web) is not bool:
            raise ConfigError("Invalid Web options")
        if self.enable_web:
            if (
                not isinstance(self.web_login_secret, str)
                or not self.web_login_secret.strip()
                or self.web_login_secret == "REPLACE_WITH_A_RANDOM_PRIVATE_PASSWORD"
            ):
                raise ConfigError("Set web_login_secret before enabling the Web UI")
        self.log_level = _config.get("log_level", self.log_level)

        self.start_timeout = get_config(
            _config, "start_timeout", self.start_timeout, int
        )

        self.allowed_user_ids = get_config(
            _config,
            "allowed_user_ids",
            self.allowed_user_ids,
            yaml.comments.CommentedSeq,
        )

        self.allowed_user_ids = yaml.comments.CommentedSeq(
            [runtime_peer(uid) for uid in self.allowed_user_ids]
        )

        self.date_format = get_config(
            _config,
            "date_format",
            self.date_format,
            str,
        )

        self.drop_no_audio_video = get_config(
            _config, "drop_no_audio_video", self.drop_no_audio_video, bool
        )

        self.enable_download_txt = get_config(
            _config, "enable_download_txt", self.enable_download_txt, bool
        )

        self.filter_advertisement_list = get_config(
            _config,
            "filter_advertisement_list",
            self.filter_advertisement_list,
            yaml.comments.CommentedSeq,
        )

        self.replace_advertisement_list = get_config(
            _config,
            "replace_advertisement_list",
            self.replace_advertisement_list,
            yaml.comments.CommentedSeq,
        )

        if _config.get("group_add_advertisement"):
            self.group_add_advertisement = _config["group_add_advertisement"]
        try:
            date = datetime(2023, 10, 31)
            date.strftime(self.date_format)
        except Exception as e:
            logger.warning(f"config date format error: {e}")
            self.date_format = "%Y_%m"

        forward_limit = _config.get("forward_limit", None)
        if forward_limit:
            try:
                forward_limit = int(forward_limit)
                self.forward_limit_call.max_limit_call_times = forward_limit
            except ValueError:
                pass

        self.bot_download_filter = self._checked_filter(
            _config.get("bot_download_filter"), "bot_download_filter"
        )
        rows = chat_rules(_config)
        self.chat_download_config.clear()
        for item in rows:
            value = ChatDownloadConfig()
            value.last_read_message_id = item.get("last_read_message_id", 0)
            value.end_message_id = item.get("end_message_id", 0)
            value.limit = item.get("limit", 0)
            value.upload_telegram_chat_id = runtime_peer(item.get("upload_telegram_chat_id"))
            value.download_filter = self._checked_filter(
                item.get("download_filter"), "download_filter"
            )
            self.chat_download_config[runtime_peer(item["chat_id"])] = value
            if (
                type(value.last_read_message_id) is not int
                or not 0 <= value.last_read_message_id <= value.HISTORY_END
                or any(
                    type(i) is not int or not 0 <= i < 2**31
                    for i in (value.end_message_id, value.limit)
                )
            ):
                raise ConfigError("Invalid history range or limit")

        # Keep progress from either legacy location until data.yaml has been
        # successfully written. Do not mutate the caller's raw YAML on failure.
        self._merge_retries(_config, rows)
        self.config = copy.deepcopy(_config)
        self.store.bind(self.config_file, _config)
        return True

    def _merge_retries(self, document, rows):
        old = retry_ids(document.get("ids_to_retry", []))
        if old and len(self.chat_download_config) != 1:
            raise ConfigError("Move top-level ids_to_retry into the matching data.yaml chat entry")
        pending = {peer_key(row["chat_id"]): retry_ids(row.get("ids_to_retry", [])) for row in rows}
        for peer, rule in self.chat_download_config.items():
            ids = set(rule.ids_to_retry) | pending.get(peer_key(peer), set()) | old
            rule.ids_to_retry = sorted(ids)

    def assign_app_data(self, app_data: dict) -> bool:
        if not isinstance(app_data, dict):
            raise ConfigError("Expected a YAML mapping in data.yaml")
        rows = checked_rows(app_data.get("chat", []))
        self._merge_retries(app_data, rows)
        by_peer = {peer_key(row["chat_id"]): row for row in rows}
        for peer, rule in self.chat_download_config.items():
            row = by_peer.get(peer_key(peer), {})
            rule.load_retry_context(row)
        self.app_data = app_data
        return True

    async def upload_file(
        self,
        local_file_path: str,
        progress_callback: Callable = None,
        progress_args: tuple = (),
    ) -> bool:
        return await CloudDrive.upload_file(
            self.cloud_drive_config, self.save_path, local_file_path,
            progress_callback, progress_args,
        )

    def get_file_save_path(
        self, media_type: str, chat_title: str, media_datetime: str, *, message=None
    ) -> str:
        """Get file save path prefix.

        Parameters
        ----------
        media_type: str
            see config.yaml media_types

        chat_title: str
            see channel or group title

        media_datetime: str
            media datetime

        Returns
        -------
        str
            file save path prefix
        """

        res: str = self.save_path
        archive = getattr(message, "archive", None)
        order = archive["order"] if archive else self.file_path_prefix
        for prefix in order:
            if prefix == "topic" and (folder := getattr(message, "topic_folder", None)):
                res = os.path.join(res, folder)
            elif prefix == "chat_title":
                res = os.path.join(res, chat_title)
            elif prefix == "media_datetime":
                res = os.path.join(res, media_datetime)
            elif prefix == "media_type":
                res = os.path.join(res, media_type)
        return res

    def get_file_name(
        self, message_id: int, file_name: Optional[str], caption: Optional[str]
    ) -> str:
        """Get file save path prefix.

        Parameters
        ----------
        message_id: int
            Message id

        file_name: Optional[str]
            File name

        caption: Optional[str]
            Message caption

        Returns
        -------
        str
            File name
        """

        res: str = ""
        for prefix in self.file_name_prefix:
            if prefix == "message_id":
                if res != "":
                    res += self.file_name_prefix_split
                res += f"{message_id}"
            elif prefix == "file_name" and file_name:
                if res != "":
                    res += self.file_name_prefix_split
                res += f"{file_name}"
            elif prefix == "caption" and caption:
                if res != "":
                    res += self.file_name_prefix_split
                res += f"{caption}"
        if res == "":
            res = f"{message_id}"

        return validate_title(res)

    def exec_filter(self, download_config: ChatDownloadConfig, meta_data: MetaData):
        """
        Executes the filter on the given download configuration.

        Args:
            download_config (ChatDownloadConfig): The download configuration object.
            meta_data (MetaData): The meta data object.

        Returns:
            bool: The result of executing the filter.
        """
        if download_config.download_filter:
            self.download_filter.set_meta_data(meta_data)
            return self.download_filter.exec(download_config.download_filter)

        return True

    # pylint: disable = R0912
    def update_config(self, immediate: bool = True):
        """update config

        Parameters
        ----------
        immediate: bool
            If update config immediate,default True
        """
        # Match by chat, not by the previous position in config.yaml. Retain
        # retry state for temporarily disabled chats without restoring stale
        # entries over a newly updated cursor after a reorder.
        persisted = {
            peer_key(row["chat_id"]): row
            for row in (self.app_data.get("chat") or [])
            if isinstance(row, dict) and row.get("chat_id") is not None
        }
        active = []
        # pylint: disable = R1733
        cursors = {}
        for key, value in self.chat_download_config.items():
            # pylint: disable = W0201
            unfinished_ids = set(value.ids_to_retry)

            for mid, status in value.node.download_status.items():
                if status in (DownloadStatus.SuccessDownload, DownloadStatus.SkipDownload):
                    unfinished_ids.discard(mid)
                else:
                    unfinished_ids.add(mid)
            value.ids_to_retry = sorted(unfinished_ids)

            if value.finish_task:
                cursors[peer_key(key)] = value.last_read_message_id + 1
            row = persisted.pop(peer_key(key), {})
            row.setdefault("chat_id", key)
            row["ids_to_retry"] = value.ids_to_retry
            if unfinished_ids and value.retry_route:
                row["retry_route"] = list(value.retry_route)
            else:
                row.pop("retry_route", None)
            for album, group in list(value.retry_albums.items()):
                if not unfinished_ids.issuperset(group):
                    del value.retry_albums[album]
            if value.retry_albums:
                row["retry_albums"] = [
                    dict(group_id=album, ids=list(group)) if isinstance(album, str) else list(group)
                    for album, group in value.retry_albums.items()
                ]
            else:
                row.pop("retry_albums", None)
            active.append(row)
        self.app_data["chat"] = active + list(persisted.values())

        self.app_data.pop("ids_to_retry", None)
        with self.store.lock:
            if immediate:
                # The retry set must be durable before progress is published.
                atomic_yaml(_yaml, self.app_data, self.app_data_file)
            self.config = self.store.checkpoint(
                self.config_file,
                self.config,
                cursors,
                self._pending_language,
                immediate,
                lambda doc: atomic_yaml(_yaml, doc, self.config_file),
            )
        if immediate:
            self._pending_language = None
            self._since_checkpoint = 0
            for rule in self.chat_download_config.values():
                rule.node.download_status = {
                    mid: status
                    for mid, status in rule.node.download_status.items()
                    if status is DownloadStatus.Downloading
                }

    def set_language(self, language: Language):
        """Set Language"""
        self.language = language
        self._pending_language = language.name
        set_language(language)

    def load_config(self):
        """Load user config"""
        config, _ = self.store.read(self.config_file)
        self.assign_config(config)

        if os.path.isfile(self.app_data_file):
            app_data = _yaml.load(read_yaml_bytes(self.app_data_file).decode("utf-8-sig"))
            if app_data is not None:
                self.assign_app_data(app_data)

    def pre_run(self, *, prepare_cloud=True):
        """before run application do"""
        if prepare_cloud:
            try:
                self.cloud_drive_config.pre_run()
            except ImportError:
                if self.cloud_drive_config.upload_adapter != "aligo":
                    raise
                logger.error(
                    "Aligo unavailable. Install aligo or change upload_drive and restart. "
                    "Cloud uploads will fail and local files will be retained."
                )
                if not self.enable_web:
                    raise ConfigError("aligo_unavailable") from None
        if not os.path.exists(self.session_file_path):
            os.makedirs(self.session_file_path)
        set_language(self.language)

    def is_match_advertisement(self, caption) -> bool:
        """is match advertisement

        Parameters
        ----------
        caption: str
        """
        for ad in self.filter_advertisement_list:
            if ad in caption:
                return True

        return False

    def set_caption_name(
        self, chat_id: Union[int, str], media_group_id: Optional[str], caption: str
    ):
        """set caption name map

        Parameters
        ----------
        chat_id: str
            Unique identifier for this chat.

        media_group_id: Optional[str]
            The unique identifier of a media message group this message belongs to.

        caption: str
            Caption for the audio, document, photo, video or voice, 0-1024 characters.
        """
        if not media_group_id:
            return

        if chat_id in self.caption_name_dict:
            self.caption_name_dict[chat_id][media_group_id] = caption
        else:
            self.caption_name_dict[chat_id] = {media_group_id: caption}

    def get_caption_name(
        self, chat_id: Union[int, str], media_group_id: Optional[str]
    ) -> Optional[str]:
        """set caption name map
                media_group_id: Optional[str]
            The unique identifier of a media message group this message belongs to.

        caption: str
            Caption for the audio, document, photo, video or voice, 0-1024 characters.
        """

        if (
            not media_group_id
            or chat_id not in self.caption_name_dict
            or media_group_id not in self.caption_name_dict[chat_id]
        ):
            return None

        return str(self.caption_name_dict[chat_id][media_group_id])

    def set_download_id(
        self, node: TaskNode, message_id: int, download_status: DownloadStatus
    ):
        """Settle a configured result before advancing or flushing its cursor."""
        node.record_download(message_id, download_status)
        if download_status is DownloadStatus.SuccessDownload:
            self.total_download_task += 1

        if node.chat_id not in self.chat_download_config:
            return
        rule = self.chat_download_config[node.chat_id]
        # A retry before the initial inclusive cursor does not consume that cursor.
        if not rule.finish_task and message_id < rule.last_read_message_id:
            return
        rule.finish_task += 1
        rule.last_read_message_id = max(rule.last_read_message_id, message_id)
        if not node.upload_telegram_chat_id:
            self._since_checkpoint += 1
            if self._since_checkpoint >= 100:
                try:
                    self.update_config()
                except (OSError, ConfigError) as exc:
                    logger.error("Checkpoint failed ({})", type(exc).__name__)
                    self.download_failed = True
                    self.is_running = False
