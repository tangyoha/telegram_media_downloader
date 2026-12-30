"""Bot for media downloader"""

import asyncio
import os
import re
import sqlite3
import secrets
import time
from dataclasses import dataclass
from weakref import WeakValueDictionary
from contextlib import closing
from pathlib import Path
from typing import Callable, List, Union

from module.pyrogram_compat import pyrogram
from loguru import logger
from pyrogram import types
from pyrogram.handlers import CallbackQueryHandler, MessageHandler
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from module.config_yaml import config_yaml, peer_key

import utils
from module.app import (
    Application,
    ChatDownloadConfig,
    DownloadStatus,
    QueryHandler,
    QueryHandlerStr,
    TaskNode,
    TaskType,
)
from module.download_results import begin_history, failed_clause, receipt, rejected
from module.forum_topics import prepare_topic
from module.filter import Filter
from module.language import Language, _t
from module.pipeline import RoundOver, single_caption, single_refusal
from module.state_files import atomic_yaml
from module.user_client import RustUserClient, delivery_feedback, operator_can_access, user_problem
from module.user_delivery import forward_range
from module.user_listeners import ListenerStore
from module.user_message import UserMessage
from module.topic_scope import batch_link, resolve_topic, scope_label
from module.pyrogram_extension import (
    parse_link,
    report_bot_status,
    retry,
    set_meta_data,
)
from utils.format import replace_date_time
from utils.meta_data import MetaData

# pylint: disable = C0301, R0902


def check_bot_profile(app):
    """Never open a cached user or test session as the Bot transport."""
    ident, sep, secret = str(app.bot_token).partition(":")
    if not ident.isdigit() or not sep or not secret or not 0 < int(ident) < 2**63:
        raise ValueError("invalid_bot_token")
    path = Path(app.session_file_path) / (app.application_name + "_bot.session")
    if path.exists():
        with closing(
            sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True)
        ) as db:
            rows = db.execute(
                "SELECT user_id,is_bot,test_mode FROM sessions"
            ).fetchall()
            for uid, is_bot, test in rows:
                if test or (uid is not None and (not is_bot or uid != int(ident))):
                    raise ValueError("bot_identity_mismatch")


class DownloadBot:
    """Download bot"""

    def __init__(self, *, downloads_only=False):
        self.downloads_only = downloads_only
        self.completed_commands = 0
        self.failed_commands = 0
        self.bot = None
        self.client = None
        self.add_download_task: Callable = None
        self.download_chat_task: Callable = None
        self.app = None
        self.listen_forward_chat: dict = {}
        self.config: dict = {}
        self._yaml = config_yaml()
        self.config_path = os.environ.get("TMD_BOT_CONFIG", os.path.abspath("bot.yaml"))
        self.download_command: dict = {}
        self.filter = Filter()
        self.bot_info = None
        self.admin_id = None
        self.config_loaded = False
        self.loaded_filter = []
        self.task_node: dict = {}
        self.is_running = True
        self.allowed_user_ids: List[Union[int, str]] = []
        self.monitor_task = None
        self.stop_menus: dict[str, StopMenu] = {}
        self.listeners = None
        self.producers = set()

        self.download_filter: List[str] = []
        self.task_id: int = 0
        self.reply_task = None

    def message_handler(self, callback, filters):

        async def guarded(client, message):
            if (
                not self.is_running
                or not message.from_user
                or message.from_user.id not in self.allowed_user_ids
                or message.chat.id != message.from_user.id
            ):
                return
            if self.downloads_only and callback not in (
                help_command,
                get_info,
                download_from_bot,
                download_from_link,
                download_forward_media,
                download_forwarded_post,
                stop,
                set_language,
                add_filter,
            ):
                await client.send_message(message.from_user.id, "当前实例只开放查询和下载，未开启转发。")
                return
            task = asyncio.create_task(callback(client, message))
            self.producers.add(task)
            try:
                await task
                self.completed_commands += 1
            except asyncio.CancelledError:
                if self.is_running:
                    raise
            except Exception as exc:
                self.failed_commands += 1
                logger.warning("Bot command failed ({})", user_problem(exc))
                if self.is_running:
                    await client.send_message(
                        message.from_user.id, f"Command failed ({user_problem(exc)})"
                    )
            finally:
                self.producers.discard(task)

        return MessageHandler(guarded, filters=pyrogram.filters.private & filters)

    def download_rule(self, source, link_peer=None, command_filter=None):
        """Combine limits for this request without borrowing a history cursor."""
        filters = [self.app.bot_download_filter]
        if source is not None:
            peers = {
                peer_key(peer)
                for peer in (source.id, source.username, link_peer)
                if peer is not None
            }
            filters.extend(
                rule.download_filter
                for peer, rule in self.app.chat_download_config.items()
                if peer_key(peer) in peers
            )
        filters.append(command_filter)
        rule = ChatDownloadConfig()
        rule.download_filter = " && ".join(f"({expr})" for expr in filters if expr)
        return rule

    async def may_read(self, chat, caller):
        if caller in self.allowed_user_ids and operator_can_access(
            chat.id, caller, self.admin_id
        ):
            return True
        await self.bot.send_message(
            caller, "This chat is unavailable for Bot commands."
        )
        return False

    def gen_task_id(self) -> int:
        """Gen task id"""
        self.task_id += 1
        return self.task_id

    async def announce_download(self, node: TaskNode, request_id: int) -> None:
        """Feedback is best effort. A rate limit must not reject the download."""
        node.request_message_id = request_id
        if self.app.bot_download_notifications == "final":
            return
        try:
            reply = await self.bot.send_message(
                node.from_user_id, node.reply_message, reply_to_message_id=request_id
            )
            node.reply_message_id = reply.id
        except Exception as exc:
            logger.warning("Bot download reply failed ({})", type(exc).__name__)

    def add_task_node(self, node: TaskNode):
        """Add task node"""
        self.task_node[node.task_id] = node
        if getattr(getattr(self, "app", None), "task_registry", None):
            self.app.task_registry.attach(node, "bot")

    def remove_task_node(self, task_id: int):
        """Remove task node"""
        self.task_node.pop(task_id, None)

    def discard_task_node(self, node: TaskNode) -> None:
        """Withdraw a node that never ran, including its entry in the Web list."""
        self.remove_task_node(node.task_id)
        if getattr(getattr(self, "app", None), "task_registry", None):
            self.app.task_registry.detach(node)

    def run_producer(self, rule, node):
        async def run():
            try:
                await self.download_chat_task(self.client, rule, node)
            except Exception as exc:
                if node.is_stop_transmission or not self.app.is_running:
                    return
                # A failed page ends discovery. Workers still own accepted files.
                node.scan_failed(user_problem(exc))
                logger.warning("Bot history failed ({})", node.scan_error)
                await report_bot_status(self.bot, node, immediate_reply=True)
            finally:
                node.is_running = True

        task = self.app.loop.create_task(run())
        self.producers.add(task)
        task.add_done_callback(self.producers.discard)

    def forget_listener(self, node):
        if self.listeners is not None:
            key = self.listeners.key(node)
            if self.listen_forward_chat.get(key) is node:
                self.listeners.remove(node)
                self.listen_forward_chat.pop(key, None)
        else:
            self.listen_forward_chat.pop(node.chat_id, None)
        node.stop_transmission()

    def monitor(self):
        if self.listen_forward_chat and (
            not self.monitor_task or self.monitor_task.done()
        ):
            self.monitor_task = self.app.loop.create_task(start_message_monitor())

    def stop_task(self, task_id: str):
        """Stop task"""
        if task_id == "all":
            for value in self.task_node.values():
                value.stop_transmission()
        else:
            try:
                task = self.task_node.get(int(task_id))
                if task:
                    task.stop_transmission()
            except Exception:
                return

    async def update_reply_message(self):
        """Update reply message"""
        while self.is_running:
            for key, value in self.task_node.copy().items():
                # Only remove tasks already finished when the update began.
                # A task completing during an edit still needs its final reply.
                finished = value.is_finish()
                if (
                    value.is_running and not value.is_stop_transmission
                    and not value.listener_blocked and not value.listener_needs_check
                ):
                    updated = await report_bot_status(
                        self.bot, value, immediate_reply=finished
                    )
                    if finished and not updated:
                        # Retry on later polls without delaying other tasks.
                        value.final_reply_failures += 1
                        if value.final_reply_failures < 3:
                            continue
                        logger.warning("Final Bot status unavailable for task {}", key)
                if finished:
                    self.remove_task_node(key)
            await asyncio.sleep(3)

    def assign_config(self, _config: dict):
        """assign config from str.

        Parameters
        ----------
        _config: dict
            application config dict

        Returns
        -------
        bool
        """

        self.download_filter = _config.get("download_filter", self.download_filter)

        return True

    def update_config(self):
        """Update config from str."""
        self.config["download_filter"] = self.download_filter

        atomic_yaml(self._yaml, self.config, self.config_path)

    async def start(
        self,
        app: Application,
        client: pyrogram.Client,
        add_download_task: Callable,
        download_chat_task: Callable,
    ):
        """Start bot"""
        if not isinstance(client, RustUserClient):
            raise ValueError("rust_user_required")
        check_bot_profile(app)
        self.bot = pyrogram.Client(
            app.application_name + "_bot",
            api_hash=app.api_hash,
            api_id=app.api_id,
            bot_token=app.bot_token,
            workdir=app.session_file_path,
            proxy=app.proxy,
        )

        # Command list
        commands = [
            types.BotCommand("help", _t("Help")),
            types.BotCommand(
                "get_info", _t("Get group and user info from message link")
            ),
            types.BotCommand(
                "download",
                _t(
                    "To download the video, use the method to directly enter /download to view"
                ),
            ),
            types.BotCommand(
                "forward",
                _t("Forward video, use the method to directly enter /forward to view"),
            ),
            types.BotCommand(
                "listen_forward",
                _t(
                    "Listen forward, use the method to directly enter /listen_forward to view"
                ),
            ),
            types.BotCommand(
                "add_filter",
                _t("Check a filter for one command"),
            ),
            types.BotCommand("set_language", _t("Set language")),
            types.BotCommand("stop", _t("Stop bot download or forward")),
        ]

        self.app = app
        self.client = client
        self.add_download_task = add_download_task
        self.download_chat_task = download_chat_task

        # load config
        self.config_loaded = False
        self.admin_id = None
        self.is_running = True
        self.allowed_user_ids.clear()
        self.task_node.clear()
        self.listen_forward_chat.clear()
        self.listeners = None
        self.config = {}
        self.download_filter = []
        if os.path.exists(self.config_path):
            with open(self.config_path, encoding="utf-8") as f:
                config = self._yaml.load(f.read())
                if config:
                    self.config = config
                    self.assign_config(self.config)

        await self.bot.start()

        self.bot_info = await self.bot.get_me()
        if (
            not self.bot_info.is_bot
            or str(self.bot_info.id) != str(app.bot_token).partition(":")[0]
        ):
            raise ValueError("bot_identity_mismatch")

        for allowed_user_id in () if self.downloads_only else self.app.allowed_user_ids:
            try:
                if (
                    type(allowed_user_id) in (str, int)
                    and str(allowed_user_id).isdigit()
                ):
                    uid = int(allowed_user_id)
                    if not 0 < uid < 2**63:
                        raise ValueError("invalid_operator")
                    self.allowed_user_ids.append(uid)
                    continue
                chat = await self.client.configured_chat(
                    allowed_user_id, "operator"
                )
                if chat.id <= 0 or chat.is_bot:
                    raise ValueError("invalid_operator")
                self.allowed_user_ids.append(chat.id)
            except Exception as e:
                logger.warning("Operator grant ignored ({})", user_problem(e))

        admin = await self.client.get_me()
        self.admin_id = admin.id
        self.allowed_user_ids.append(admin.id)
        if not self.downloads_only:
            self.listeners = ListenerStore(client, self.bot_info.id)
            for node in self.listeners.restore(self):
                self.listen_forward_chat[self.listeners.key(node)] = node
                self.add_task_node(node)
        self.loaded_filter = list(self.download_filter)
        self.config_loaded = True

        if not self.downloads_only:
            await self.bot.set_bot_commands(commands)

        self.bot.add_handler(
            self.message_handler(
                download_from_bot,
                filters=pyrogram.filters.command(["download"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                forward_messages,
                filters=pyrogram.filters.command(["forward"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                download_forward_media,
                filters=pyrogram.filters.media
                & ~pyrogram.filters.web_page
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                download_from_link,
                filters=pyrogram.filters.regex(
                    r"^(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/"
                )
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                set_listen_forward_msg,
                filters=pyrogram.filters.command(["listen_forward"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                help_command,
                filters=pyrogram.filters.command(["help"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                get_info,
                filters=pyrogram.filters.command(["get_info"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                help_command,
                filters=pyrogram.filters.command(["start"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                set_language,
                filters=pyrogram.filters.command(["set_language"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        self.bot.add_handler(
            self.message_handler(
                add_filter,
                filters=pyrogram.filters.command(["add_filter"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )

        self.bot.add_handler(
            self.message_handler(
                stop,
                filters=pyrogram.filters.command(["stop"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )

        self.bot.add_handler(
            CallbackQueryHandler(
                on_query_handler, filters=pyrogram.filters.user(self.allowed_user_ids)
            )
        )

        if not self.downloads_only:
            try:
                await send_help_str(self.bot, admin.id)
            except Exception:
                pass

        self.reply_task = self.app.loop.create_task(self.update_reply_message())
        self.monitor()

        self.bot.add_handler(
            self.message_handler(
                forward_to_comments,
                filters=pyrogram.filters.command(["forward_to_comments"])
                & pyrogram.filters.user(self.allowed_user_ids),
            )
        )
        # Keep commands and links ahead of this fallback, even for forwarded text.
        self.bot.add_handler(
            self.message_handler(
                download_forwarded_post,
                filters=pyrogram.filters.user(self.allowed_user_ids)
                & pyrogram.filters.forwarded
                & pyrogram.filters.create(_unsupported_media),
            )
        )
        if self.downloads_only:
            self.bot.add_handler(
                self.message_handler(
                    help_command,
                    filters=pyrogram.filters.text
                    & pyrogram.filters.user(self.allowed_user_ids),
                )
            )


_bot = DownloadBot()


async def start_download_bot(
    app: Application,
    client: pyrogram.Client,
    add_download_task: Callable,
    download_chat_task: Callable,
):
    """Start download bot"""
    await _bot.start(app, client, add_download_task, download_chat_task)


def quiesce_bot():
    """Prevent new Bot work; keep the journal live while IPC drains."""
    _bot.is_running = False
    _bot.stop_menus.clear()
    _bot.stop_task("all")


async def stop_download_bot():
    """Stop download bot"""
    quiesce_bot()
    tasks = [t for t in (_bot.reply_task, _bot.monitor_task, *_bot.producers) if t]
    _bot.reply_task = _bot.monitor_task = None
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _bot.producers.clear()
    try:
        if _bot.bot and _bot.bot.is_connected:
            await _bot.bot.stop()
    finally:
        if _bot.config_loaded and _bot.loaded_filter != _bot.download_filter:
            _bot.update_config()
        _bot.config_loaded = False


async def send_help_str(client: pyrogram.Client, chat_id):
    """
    Sends a help string to the specified chat ID using the provided client.

    Parameters:
        client (pyrogram.Client): The Pyrogram client used to send the message.
        chat_id: The ID of the chat to which the message will be sent.

    Returns:
        str: The help string that was sent.

    Note:
        The help string includes information about the Telegram Media Downloader bot,
        its version, and the available commands.
    """

    if _bot.downloads_only:
        await client.send_message(
            chat_id,
            "下载器已连接 · Rust IPC v2\n\n"
            "直接发一条 Telegram 消息链接或媒体附件即可下载到电脑。\n\n"
            "查询消息\n/get_info https://t.me/telegram/459\n\n"
            "下载指定范围（含首尾）\n/download https://t.me/telegram 459 459\n\n"
            "批量任务用论坛链接可限定来源话题。\n"
            "/add_filter 检查筛选条件，使用时写在本次命令末尾。\n\n"
            "/stop 停止下载任务\n/help 查看帮助\n\n"
            "仅限账号本人私聊。此实例不转发消息。",
            disable_web_page_preview=True,
        )
        return
    update_keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    "Github",
                    url="https://github.com/tangyoha/telegram_media_downloader/releases",
                ),
                InlineKeyboardButton(
                    "Join us", url="https://t.me/TeegramMediaDownload"
                ),
            ]
        ]
    )
    latest_release_str = ""
    # try:
    #     latest_release = get_latest_release(_bot.app.proxy)

    #     latest_release_str = (
    #         f"{_t('New Version')}: [{latest_release['name']}]({latest_release['html_url']})\an"
    #         if latest_release
    #         else ""
    #     )
    # except Exception:
    #     latest_release_str = ""

    msg = (
        f"`\n🤖 {_t('Telegram Media Downloader')}\n"
        f"🌐 {_t('Version')}: {utils.__version__}`\n"
        f"{latest_release_str}\n"
        f"{_t('Available commands:')}\n"
        f"/help - {_t('Show available commands')}\n"
        f"/get_info - {_t('Get group and user info from message link')}\n"
        f"/download - {_t('Download messages')}\n"
        f"/add_filter - {_t('Check a filter for one command')}\n"
        f"/forward - {_t('Forward messages')}\n"
        f"/listen_forward - {_t('Listen for forwarded messages')}\n"
        f"/forward_to_comments - {_t('Forward a specific media to a comment section')}\n"
        f"/set_language - {_t('Set language')}\n"
        f"/stop - {_t('Stop bot download or forward')}\n\n"
        # f"/add_replace_ad - {_t('Add replace advertisement filter')}\n"
        # f"/remove_replace_ad - {_t('Remove replace advertisement filter')}\n"
        # f"/add_filter_ad - {_t('Add filter advertisement filter')}\n"
        # f"/remove_filter_ad - {_t('Remove filter advertisement filter')}\n\n"
        # f"/set_add_ad - {_t('Set add advertisement')}\n\n"
        f"{_t('**Note**: 1 means the start of the entire chat')},"
        f"{_t('0 means the end of the entire chat')}\n"
        f"`[` `]` {_t('means optional, not required')}\n"
    )

    await client.send_message(chat_id, msg, reply_markup=update_keyboard)


async def help_command(client: pyrogram.Client, message: pyrogram.types.Message):
    """
    Sends a message with the available commands and their usage.

    Parameters:
        client (pyrogram.Client): The client instance.
        message (pyrogram.types.Message): The message object.

    Returns:
        None
    """

    await send_help_str(client, message.chat.id)


async def set_language(client: pyrogram.Client, message: pyrogram.types.Message):
    """
    Set the language of the bot.

    Parameters:
        client (pyrogram.Client): The pyrogram client.
        message (pyrogram.types.Message): The message containing the command.

    Returns:
        None
    """

    if len(message.text.split()) != 2:
        await client.send_message(
            message.from_user.id,
            _t("Invalid command format. Please use /set_language en/ru/zh/ua"),
        )
        return

    language = message.text.split()[1]

    try:
        language = Language[language.upper()]
        _bot.app.set_language(language)
        await client.send_message(
            message.from_user.id, f"{_t('Language set to')} {language.name}"
        )
    except KeyError:
        await client.send_message(
            message.from_user.id,
            _t("Invalid command format. Please use /set_language en/ru/zh/ua"),
        )


async def get_info(client: pyrogram.Client, message: pyrogram.types.Message):
    """
    Async function that retrieves information from a group message link.
    """

    msg = _t("Invalid command format. Please use /get_info group_message_link")

    args = message.text.split()
    if len(args) != 2:
        await client.send_message(
            message.from_user.id,
            msg,
        )
        return

    chat_id, message_id, _ = await parse_link(_bot.client, args[1])

    entity = None
    if chat_id:
        entity = await _bot.client.get_chat(chat_id)

    if entity:
        if not await _bot.may_read(entity, message.from_user.id):
            return
        if message_id:
            _message = await retry(
                _bot.client.get_messages, args=(entity.id, message_id)
            )
            if _message:
                meta_data = MetaData()
                set_meta_data(meta_data, _message)
                msg = (
                    f"`\n"
                    f"{_t('Group/Channel')}\n"
                    f"├─ {_t('id')}: {entity.id}\n"
                    f"├─ {_t('first name')}: {entity.first_name}\n"
                    f"├─ {_t('last name')}: {entity.last_name}\n"
                    f"└─ {_t('name')}: {entity.username}\n"
                    f"{_t('Message')}\n"
                )

                for key, value in meta_data.data().items():
                    if key == "send_name":
                        msg += f"└─ {key}: {value or None}\n"
                    else:
                        msg += f"├─ {key}: {value or None}\n"

                msg += "`"
    await client.send_message(
        message.from_user.id,
        msg,
    )


async def add_filter(client: pyrogram.Client, message: pyrogram.types.Message):
    """Validate only. Never change another task or operator's defaults."""
    args = message.text.split(maxsplit=1)
    example = "file_size > 1MB"
    if len(args) == 2:
        example = args[1]
        ok, error = _bot.filter.validate_rule(replace_date_time(example))
        if not ok:
            await client.send_message(
                message.from_user.id, error, parse_mode=pyrogram.enums.ParseMode.DISABLED
            )
            return
    await client.send_message(
        message.from_user.id,
        _t("Filters are not saved. Append the condition to the command.")
        + f"\n/download https://t.me/telegram 1 100 {example}",
        disable_web_page_preview=True,
        parse_mode=pyrogram.enums.ParseMode.DISABLED,
    )


def _attachment_identity(message: pyrogram.types.Message) -> tuple:
    """Pin the inbox copy and file, allowing Telegram to renew its file reference."""
    kind = message.media.value
    media = getattr(message, kind)
    return (
        getattr(getattr(message, "chat", None), "id", None),
        message.id,
        message.from_user.id,
        getattr(getattr(message, "forward_from_chat", None), "id", None),
        getattr(message, "forward_from_message_id", None),
        kind,
        getattr(media, "file_unique_id", None) or getattr(media, "file_id", None),
        getattr(media, "file_name", None),
        getattr(media, "file_size", None),
        getattr(media, "mime_type", None),
    )


def _direct_metadata(message: pyrogram.types.Message) -> MetaData:
    """Match history filters without changing the message used for transfer."""
    metadata = MetaData()
    set_meta_data(metadata, message)
    if getattr(message, "forward_from_chat", None):
        # Telegram assigns a new ID and date to the copy in the Bot's inbox.
        metadata.message_id = getattr(message, "forward_from_message_id", None)
        metadata.message_date = getattr(message, "forward_date", None)
    return metadata


async def direct_download(
    download_bot: DownloadBot,
    chat_id: Union[str, int],
    message: pyrogram.types.Message,
    download_message: pyrogram.types.Message,
    client: pyrogram.Client = None,
    *,
    source=None,
    link_peer=None,
):
    """Direct Download"""

    # A forwarded Bot inbox copy has its own ID, even when it names a channel.
    # Only a message resolved through the signed-in account can be reopened.
    linked = (
        link_peer is not None
        and client is None
        and isinstance(download_message, UserMessage)
        and source is not None
        and download_message.chat.id == source.id == chat_id
    )
    rule = download_bot.download_rule(source, link_peer)
    node = TaskNode(
        chat_id=chat_id,
        from_user_id=message.from_user.id,
        limit=1,
        bot=download_bot.bot,
    )
    node.client = client
    registry = getattr(download_bot.app, "task_registry", None) if linked else None
    if linked:
        node.source_id = source.id
        node.start_offset_id = node.end_offset_id = download_message.id
        # History attaches after the filter. Resolve the topic before the
        # parser runs so recording a rejection needs no intervening await.
        try:
            await prepare_topic(
                download_bot.client, download_bot.app, node, download_message,
                track_history=bool(getattr(registry, "ledger", None)),
            )
            await single_caption(
                download_bot.client, download_bot.app, node, download_message, rule.download_filter
            )
        except Exception as exc:
            if not download_bot.is_running or not download_bot.app.is_running:
                return
            # This verified message will never reach a worker. Settle it once
            # without allocating a Bot task number or sending a progress reply.
            code = user_problem(exc)
            if registry:
                registry.attach(node, "bot")
                begin_history(node, source, rule.download_filter, "one")
                node.total_task = 1
                receipt(
                    download_bot.app, node, download_message, DownloadStatus.FailedDownload
                )
                node.scan_failed(code)
                node.is_running = True
            await download_bot.bot.send_message(
                message.from_user.id, f"Download failed ({code})",
                reply_to_message_id=message.id,
            )
            return

    why = None
    if linked:
        why = single_refusal(download_bot.app, node, download_message, rule.download_filter, link_peer)
    elif rule.download_filter and not download_bot.app.exec_filter(rule, _direct_metadata(download_message)):
        why = "filter", failed_clause(download_bot.app, rule.download_filter)
    if why:
        # Preserve the Bot's single reply and its task numbering.
        if registry:
            registry.attach(node, "bot")
            begin_history(node, source, rule.download_filter, "one")
            rejected(download_bot.app, node, download_message, *why)
            node.is_running = True
        await download_bot.bot.send_message(
            message.from_user.id,
            _t("Skipped by download filter"),
            reply_to_message_id=message.id,
        )
        return

    if client is not None:
        # Keep the request's combined rule, including its visible forward source.
        identity = _attachment_identity(download_message)

        def check_attachment(fresh: pyrogram.types.Message) -> bool:
            if not fresh or fresh.empty or not fresh.media:
                return False
            if _attachment_identity(fresh) != identity:
                return False
            return not rule.download_filter or download_bot.app.exec_filter(
                rule, _direct_metadata(fresh)
            )

        node.attachment_check = check_attachment

    replay_message = "Direct download..."
    if more := getattr(download_message, "more_files", 0):
        node.note = f"\n{_t('Only the main file is downloaded. Other files in this post')}: {more}"
        replay_message += node.note
    node.reply_message = replay_message
    node.task_id = download_bot.gen_task_id()
    await download_bot.announce_download(node, message.id)
    download_bot.add_task_node(node)
    if linked:
        begin_history(node, source, rule.download_filter, "one")

    await download_bot.add_download_task(
        download_message,
        node,
    )

    node.is_running = True


async def _unsupported_media(_, __, message: pyrogram.types.Message) -> bool:
    # Pyrogram leaves the unsupported marker on the raw message only.
    return isinstance(message.raw.media, pyrogram.raw.types.MessageMediaUnsupported)


async def download_forwarded_post(
    client: pyrogram.Client, message: pyrogram.types.Message
) -> None:
    """The Bot library cannot read rich messages. The signed-in account reads the original post."""
    source, post = message.forward_from_chat, None
    if source and message.forward_from_message_id:
        try:
            source = await _bot.client.get_chat(source.id)
            if not await _bot.may_read(source, message.from_user.id):
                return
            post = await _bot.client.get_messages(source.id, message.forward_from_message_id)
        except Exception as exc:
            if user_problem(exc) not in ("peer_not_resolved", "channel_private"):
                raise
    if post and post.media:
        await direct_download(
            _bot, source.id, message, post, source=source, link_peer=source.id
        )
        return
    await client.send_message(
        message.from_user.id,
        _t(
            "I can't read the media in this forwarded message. "
            "Please send the link to the original post, or send the file separately."
        ),
        reply_to_message_id=message.id,
    )


async def download_forward_media(
    client: pyrogram.Client, message: pyrogram.types.Message
):
    """
    Downloads the media from a forwarded message.

    Parameters:
        client (pyrogram.Client): The client instance.
        message (pyrogram.types.Message): The message object.

    Returns:
        None
    """

    if message.media and getattr(message, message.media.value):
        await direct_download(
            _bot, message.from_user.id, message, message, client,
            source=getattr(message, "forward_from_chat", None),
        )
        return

    await client.send_message(
        message.from_user.id,
        f"1. {_t('Direct download, directly forward the message to your robot')}\n\n",
        parse_mode=pyrogram.enums.ParseMode.HTML,
    )


async def download_from_link(client: pyrogram.Client, message: pyrogram.types.Message):
    """
    Downloads a single message from a Telegram link.

    Parameters:
        client (pyrogram.Client): The pyrogram client.
        message (pyrogram.types.Message): The message containing the Telegram link.

    Returns:
        None
    """

    if not message.text:
        return

    msg = (
        f"1. {_t('Directly download a single message')}\n"
        "<i>https://t.me/12000000/1</i>\n\n"
    )

    text = message.text.split()
    if len(text) != 1:
        await client.send_message(
            message.from_user.id, msg, parse_mode=pyrogram.enums.ParseMode.HTML
        )
        return

    link = text[0]
    if link.startswith(("t.me/", "telegram.me/", "www.t.me/", "www.telegram.me/")):
        link = "https://" + link
    chat_id, message_id, topic = await parse_link(_bot.client, link)

    entity = None
    if chat_id:
        entity = await _bot.client.get_chat(chat_id)
    if entity:
        if not await _bot.may_read(entity, message.from_user.id):
            return
        if message_id:
            download_message = await retry(
                _bot.client.get_messages, args=(entity.id, message_id)
            )
            if (
                isinstance(download_message, UserMessage)
                and download_message.chat.id == entity.id
                and download_message.id == message_id
                # In an ordinary group the link only names a reply thread.
                and (topic is None or entity.is_forum == download_message.chat.is_forum and (
                    not entity.is_forum or download_message.message_thread_id == topic
                ))
            ):
                await direct_download(
                    _bot, entity.id, message, download_message,
                    source=entity, link_peer=chat_id,
                )
            else:
                await client.send_message(
                    message.from_user.id,
                    f"{_t('From')} {entity.title} {_t('download')} {message_id} {_t('error')}!",
                    reply_to_message_id=message.id,
                )
        return

    await client.send_message(
        message.from_user.id, msg, parse_mode=pyrogram.enums.ParseMode.HTML
    )


# pylint: disable = R0912, R0915,R0914


async def download_from_bot(client: pyrogram.Client, message: pyrogram.types.Message):
    """Download from bot"""

    msg = (
        f"{_t('Parameter error, please enter according to the reference format')}:\n\n"
        f"1. {_t('Download all messages of common group')}\n"
        "<i>/download https://t.me/fkdhlg 1 0</i>\n\n"
        f"{_t('The private group (channel) link is a random group message link')}\n\n"
        f"2. {_t('The download starts from the N message to the end of the M message')}. "
        f"{_t('When M is 0, it means the last message. The filter is optional')}\n"
        f"<i>/download https://t.me/12000000 N M [filter]</i>\n\n"
    )

    args = (message.text or "").split(maxsplit=4)
    if not message.text or len(args) < 4:
        await client.send_message(
            message.from_user.id, msg, parse_mode=pyrogram.enums.ParseMode.HTML
        )
        return

    url = args[1]
    try:
        start_offset_id = int(args[2])
        end_offset_id = int(args[3])
        if not (0 <= start_offset_id < 2**31 and 0 <= end_offset_id < 2**31) or (
            end_offset_id and end_offset_id < start_offset_id
        ):
            raise ValueError("invalid_range")
    except Exception:
        await client.send_message(
            message.from_user.id, msg, parse_mode=pyrogram.enums.ParseMode.HTML
        )
        return

    limit = end_offset_id - max(start_offset_id, 1) + 1 if end_offset_id else 0

    download_filter = args[4] if len(args) > 4 else None

    if download_filter:
        download_filter = replace_date_time(download_filter)
        res, err = _bot.filter.validate_rule(download_filter)
        if not res:
            await client.send_message(
                message.from_user.id, err, reply_to_message_id=message.id
            )
            return
    try:
        source = batch_link(
            url, _bot.client, message.from_user.id, _bot.admin_id, _bot.allowed_user_ids
        )
        entity = await _bot.client.get_chat(source.group_id)
        if entity:
            if not await _bot.may_read(entity, message.from_user.id):
                return
            source_topic = await resolve_topic(_bot.client, entity, source)
            reply_message = f"from {entity.title} · {_t('Source topic')} {scope_label(source_topic)}\n"
            chat_download_config = _bot.download_rule(
                entity, source.group_id, download_filter
            )
            chat_download_config.last_read_message_id = start_offset_id
            reply_message += (
                f"download message id = {start_offset_id} - {end_offset_id} !"
            )
            node = TaskNode(
                chat_id=entity.id,
                from_user_id=message.from_user.id,
                replay_message=reply_message,
                limit=limit,
                start_offset_id=start_offset_id,
                end_offset_id=end_offset_id,
                bot=_bot.bot,
                task_id=_bot.gen_task_id(),
            )
            node.source_topic_id = source_topic
            await _bot.announce_download(node, message.id)
            _bot.add_task_node(node)
            _bot.run_producer(chat_download_config, node)
    except Exception as e:
        await client.send_message(
            message.from_user.id,
            f"{_t('chat input error, please enter the channel or group link')}\n\n"
            f"{_t('Error type')} ({user_problem(e)})",
        )
        return


async def get_forward_task_node(
    client: pyrogram.Client,
    message: pyrogram.types.Message,
    task_type: TaskType,
    src_chat_link: str,
    dst_chat_link: str,
    offset_id: int = 0,
    end_offset_id: int = 0,
    download_filter: str = None,
    reply_comment: bool = False,
):
    """Get task node"""
    limit: int = 0

    if end_offset_id:
        if end_offset_id < offset_id:
            await client.send_message(
                message.from_user.id,
                f" end_offset_id({end_offset_id}) < start_offset_id({offset_id}),"
                f" end_offset_id{_t('must be greater than')} offset_id",
            )
            return None

        limit = end_offset_id - max(offset_id, 1) + 1

    try:
        actor = (_bot.client, message.from_user.id, _bot.admin_id, _bot.allowed_user_ids)
        source = batch_link(src_chat_link, *actor)
        target = batch_link(dst_chat_link, *actor)
        src_chat_id, dst_chat_id = source.group_id, target.group_id
        target_msg_id = target.post_id
        if reply_comment and (not target_msg_id or target.topic_id is not None):
            raise ValueError("invalid_discussion_target")
    except ValueError:
        await client.send_message(
            message.from_user.id,
            _t("Invalid chat link"),
            reply_to_message_id=message.id,
        )
        return None

    if not (0 <= offset_id < 2**31 and 0 <= end_offset_id < 2**31):
        await client.send_message(
            message.from_user.id,
            _t("Invalid chat link"),
            reply_to_message_id=message.id,
        )
        return None
    if download_filter:
        download_filter = replace_date_time(download_filter)
        res, err = _bot.filter.validate_rule(download_filter)
        if not res:
            await client.send_message(
                message.from_user.id, err, reply_to_message_id=message.id
            )
            return None

    try:
        src_chat = await _bot.client.get_chat(src_chat_id)
        dst_chat = await _bot.client.get_chat(dst_chat_id)
    except Exception as e:
        await client.send_message(
            message.from_user.id,
            f"{_t('Invalid chat link')} ({user_problem(e)})",
            reply_to_message_id=message.id,
        )
        logger.warning("Chat resolution failed ({})", user_problem(e))
        return None

    if not await _bot.may_read(src_chat, message.from_user.id):
        return None
    if (
        dst_chat.is_bot
        or not operator_can_access(dst_chat.id, message.from_user.id, _bot.admin_id)
    ):
        await client.send_message(
            message.from_user.id, "This destination is unavailable for Bot commands."
        )
        return None
    if (
        src_chat.has_protected_content
        or (not reply_comment and src_chat.id == dst_chat.id and not end_offset_id)
    ):
        await client.send_message(
            message.from_user.id,
            "Source content is protected."
            if src_chat.has_protected_content
            else "Cannot listen and send to the same chat.",
            reply_to_message_id=message.id,
        )
        return None
    me = await client.get_me()
    if dst_chat.id == me.id:
        # TODO: when bot receive message judge if download
        await client.send_message(
            message.from_user.id,
            _t("Cannot be forwarded to this bot, will cause an infinite loop"),
            reply_to_message_id=message.id,
        )
        return None

    try:
        source_topic = await resolve_topic(_bot.client, src_chat, source)
        if task_type == TaskType.ListenForward and source_topic is not None:
            await client.send_message(
                message.from_user.id,
                _t("Topic listeners cannot be restored safely. No listener was added."),
            )
            return None
        topic_id = None if reply_comment else await resolve_topic(
            _bot.client, dst_chat, target, destination=True
        )
    except Exception as exc:
        await client.send_message(
            message.from_user.id,
            f"{_t('Invalid chat link')} ({user_problem(exc)})",
            reply_to_message_id=message.id,
        )
        return None

    last_reply_message = await client.send_message(
        message.from_user.id,
        f"{_t('Source topic')} {scope_label(source_topic)}",
        reply_to_message_id=message.id,
    )

    node = TaskNode(
        chat_id=src_chat.id,
        from_user_id=message.from_user.id,
        upload_telegram_chat_id=dst_chat.id,
        reply_message_id=last_reply_message.id,
        replay_message=last_reply_message.text,
        has_protected_content=src_chat.has_protected_content,
        download_filter=download_filter,
        limit=limit,
        start_offset_id=offset_id,
        end_offset_id=end_offset_id,
        bot=_bot.bot,
        task_id=_bot.gen_task_id(),
        task_type=task_type,
        topic_id=topic_id,
    )
    node.source_topic_id = source_topic

    if target_msg_id and reply_comment:
        try:
            node.reply_to_message = await _bot.client.get_discussion_message(
                dst_chat.id, target_msg_id
            )
            if node.reply_to_message.chat.is_bot or not operator_can_access(
                node.reply_to_message.chat.id, message.from_user.id, _bot.admin_id
            ):
                raise ValueError("invalid_discussion_target")
            if (
                node.reply_to_message.chat.id in (src_chat.id, me.id)
                and not end_offset_id
            ):
                raise ValueError("invalid_discussion_target")
            if node.reply_to_message.chat.is_forum:
                discussion_topic = node.reply_to_message.message_thread_id
                node.topic_id = None if discussion_topic == 1 else discussion_topic
        except Exception as exc:
            await client.edit_message_text(
                message.from_user.id,
                last_reply_message.id,
                f"Discussion unavailable ({user_problem(exc)})",
            )
            return None

    _bot.add_task_node(node)

    node.source_id = src_chat.id
    node.upload_user = _bot.client
    return node


# pylint: disable = R0914
async def forward_message_impl(
    client: pyrogram.Client, message: pyrogram.types.Message, reply_comment: bool
):
    """
    Forward message
    """

    async def report_error(client: pyrogram.Client, message: pyrogram.types.Message):
        """Report error"""

        await client.send_message(
            message.from_user.id,
            f"{_t('Invalid command format')}."
            f"{_t('Please use')} "
            "/forward https://t.me/c/src_chat https://t.me/c/dst_chat "
            f"1 400 `[`{_t('Filter')}`]`\n",
        )

    args = message.text.split(maxsplit=5)
    if len(args) < 5:
        await report_error(client, message)
        return

    src_chat_link = args[1]
    dst_chat_link = args[2]

    try:
        offset_id = int(args[3])
        end_offset_id = int(args[4])
    except Exception:
        await report_error(client, message)
        return

    download_filter = args[5] if len(args) > 5 else None

    node = await get_forward_task_node(
        client,
        message,
        TaskType.Forward,
        src_chat_link,
        dst_chat_link,
        offset_id,
        end_offset_id,
        download_filter,
        reply_comment,
    )

    if not node:
        return

    try:
        source = await _bot.client.get_chat(node.source_id)
        await forward_range(_bot.client, _bot.app, node, source, _bot.app.telegram_forward_mode)
    except Exception as exc:
        if node.web_job:
            node.web_job.error = user_problem(exc)
        feedback = delivery_feedback(exc)
        # The reply may not arrive, and nothing else keeps these IDs.
        logger.warning(
            "Forward task {} ended early: {}. Unfinished messages: {}",
            node.task_id, feedback, sorted(node.pending_retry_ids),
        )
        if node.pending_retry_ids:
            ids = ", ".join(f"#{mid}" for mid in sorted(node.pending_retry_ids)[:20])
            if (more := len(node.pending_retry_ids) - 20) > 0:
                ids += f" +{more}"
            feedback += f"\n{_t('Unfinished messages')} {ids}"
        await client.edit_message_text(
            message.from_user.id,
            node.reply_message_id,
            f"{_t('Error forwarding message')} {feedback}",
        )
    else:
        node.web_done = not node.is_stop_transmission
        await report_bot_status(client, node, immediate_reply=True)
    finally:
        node.stop_transmission()
        _bot.remove_task_node(node.task_id)
    return



async def forward_messages(client: pyrogram.Client, message: pyrogram.types.Message):
    """
    Forwards messages from one chat to another.

    Parameters:
        client (pyrogram.Client): The pyrogram client.
        message (pyrogram.types.Message): The message containing the command.

    Returns:
        None
    """
    return await forward_message_impl(client, message, False)


async def check_new_messages(client: RustUserClient, node: TaskNode) -> None:
    """One round of a listener. Its position and unfinished messages are saved."""
    if _bot.listeners is None or node.listener_cursor is None:
        raise ValueError("uninitialized_listener")
    if node.from_user_id not in _bot.allowed_user_ids:
        return
    source = None if node.listener_blocked else await client.get_chat(node.source_id)
    if node.listener_needs_check and not node.listener_blocked:
        target = await client.get_chat(node.upload_telegram_chat_id)
        # Old rows never kept the source link. Only an explicit
        # registration in this process confirms a whole forum.
        node.listener_blocked = (
            source.is_forum
            or source.has_protected_content
            or (bool(node.topic_id) and not target.is_forum)
            or target.is_bot
            or target.id == _bot.bot_info.id
            or not operator_can_access(source.id, node.from_user_id, _bot.admin_id)
            or not operator_can_access(target.id, node.from_user_id, _bot.admin_id)
        )
        node.listener_needs_check = False
    if node.listener_blocked:
        if not node.listener_pause_notified and not node.is_stop_transmission:
            try:
                await _bot.bot.edit_message_text(
                    node.from_user_id,
                    node.reply_message_id,
                    _t("Listener paused. Position saved. Check the source before registering again or use /stop."),
                )
            except pyrogram.errors.BadRequest:
                pass  # It already shows this, or the user deleted it.
            node.listener_pause_notified = True
        return
    node.scan.skip = frozenset(_bot.app.skipped_ids(source))
    error = None
    try:
        await node.scan.once()
    except RoundOver as exc:
        error = exc
        logger.warning("Listener round ended early ({})", exc)
    finally:
        node.listener_cursor = node.scan.progress.next - 1
    node.scan_error = node.scan.problem()
    if node.web_job:
        node.web_job.notice = node.scan.notice(error)
    await report_bot_status(_bot.bot, node)


async def start_message_monitor():
    """Poll independently. A paused or slow listener still owns its cursor."""
    owner = _bot
    pending = {}

    def ready(key, node):
        return (
            owner.is_running
            and owner.listen_forward_chat.get(key) is node
            and node.is_running
            and not node.is_stop_transmission
            and not node.is_paused
        )

    async def poll(key, node: TaskNode) -> None:
        try:
            # A pause or replacement can race the first event-loop turn.
            if ready(key, node):
                await check_new_messages(owner.client, node)
        except Exception as exc:
            logger.warning("Listener poll failed ({})", user_problem(exc))
            if node.web_job and node.scan and not node.is_stop_transmission:
                node.web_job.notice = node.scan.notice(exc)

    try:
        while owner.is_running:
            for key, (node, task) in list(pending.items()):
                if task.done():
                    del pending[key]
                elif node.is_stop_transmission or owner.listen_forward_chat.get(key) is not node:
                    # Keep the slot until the old poll has really exited. Never
                    # await a single listener's cleanup in the scheduler.
                    if not task.cancelling():
                        task.cancel()
            for key, node in list(owner.listen_forward_chat.items()):
                if key not in pending and ready(key, node):
                    pending[key] = (node, asyncio.create_task(poll(key, node)))
            await asyncio.sleep(60)
    finally:
        tasks = [task for _, task in pending.values()]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def set_listen_forward_msg(
    client: pyrogram.Client, message: pyrogram.types.Message
):
    """
    Set the chat to listen for forwarded messages.
    """
    args = message.text.split(maxsplit=3)

    if len(args) < 3:
        await client.send_message(
            message.from_user.id,
            f"{_t('Invalid command format')}. {_t('Please use')} /listen_forward "
            f"https://t.me/c/src_chat https://t.me/c/dst_chat [{_t('Filter')}]\n",
        )
        return

    src_chat_link = args[1]
    dst_chat_link = args[2]
    download_filter = args[3] if len(args) > 3 else None

    node = await get_forward_task_node(
        client,
        message,
        TaskType.ListenForward,
        src_chat_link,
        dst_chat_link,
        download_filter=download_filter,
    )

    if not node:
        return

    if _bot.listeners is None:
        _bot.discard_task_node(node)
        raise ValueError("uninitialized_listener")
    try:
        cursor = 0
        async for row in _bot.client.history(
            node.source_id, ascending=False, limit=1
        ):
            cursor = row.id
        if node.is_stop_transmission or not _bot.is_running:
            _bot.discard_task_node(node)
            return
        _bot.listeners.register(node, cursor)
        key = _bot.listeners.key(node)
    except Exception as exc:
        _bot.discard_task_node(node)
        await client.edit_message_text(
            message.from_user.id,
            node.reply_message_id,
            f"Listener setup failed ({user_problem(exc)})",
        )
        return
    previous = _bot.listen_forward_chat.get(key)
    if previous and not previous.is_stop_transmission and not previous.listener_blocked:
        # The same rule is already running. Replacing it would discard a read
        # in progress and the album members it is about to report.
        previous.reply_message_id, previous.last_edit_msg = node.reply_message_id, ""
        previous.listener_needs_check = False
        previous.pause(False)
        _bot.discard_task_node(node)
        _bot.monitor()
        return
    if previous:
        if previous.scan:
            previous.scan.progress.closed = True
        previous.stop_transmission()
        _bot.remove_task_node(previous.task_id)

    node.is_running = True
    _bot.listen_forward_chat[key] = node
    _bot.monitor()


async def stop(client: pyrogram.Client, message: pyrogram.types.Message):
    """Stops listening for forwarded messages."""

    if _bot.downloads_only:
        await client.send_message(
            message.chat.id,
            _t("Please select:"),
            reply_markup=InlineKeyboardMarkup(
                [
                    [
                        InlineKeyboardButton(
                            _t("Stop Download"), callback_data="stop_download"
                        )
                    ]
                ]
            ),
        )
        return

    await client.send_message(
        message.chat.id,
        _t("Please select:"),
        reply_markup=InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(
                        _t("Stop Download"), callback_data="stop_download"
                    ),
                    InlineKeyboardButton(
                        _t("Stop Forward"), callback_data="stop_forward"
                    ),
                ],
                [  # Second row
                    InlineKeyboardButton(
                        _t("Stop Listen Forward"), callback_data="stop_listen_forward"
                    )
                ],
            ]
        ),
    )


CALLBACK_TIMEOUT = 2.0


def _can_stop(caller, task_type):
    return (
        _bot.is_running
        and caller in _bot.allowed_user_ids
        and (not _bot.downloads_only or task_type is TaskType.Download)
    )


@dataclass(frozen=True)
class StopMenu:
    caller: int
    message: int
    command: str
    expires: float
    tasks: WeakValueDictionary


MENU_TTL = 600
MENU_LIMIT = 128


def _stop_menu(caller: int, message: int, command: str, choices: dict) -> str:
    now = time.monotonic()
    menus = _bot.stop_menus
    for token, menu in list(menus.items()):
        if menu.expires <= now or (menu.caller, menu.message) == (caller, message):
            del menus[token]
    if len(menus) >= MENU_LIMIT:
        del menus[next(iter(menus))]
    token = secrets.token_urlsafe(12)
    menus[token] = StopMenu(
        caller, message, command, now + MENU_TTL, WeakValueDictionary(choices)
    )
    return token


async def stop_task(
    client: pyrogram.Client,
    query: pyrogram.types.CallbackQuery,
    queryHandler: str,
    task_type: TaskType,
):
    """Bind the visible task numbers to the exact instances shown in this menu."""
    caller, message = query.from_user.id, query.message.id
    if query.message.chat.id != caller or not _can_stop(caller, task_type):
        return
    choices = {
        key: node
        for key, node in _bot.task_node.items()
        if not node.is_finish()
        and node.task_type is task_type
        and (caller == _bot.admin_id or node.from_user_id == caller)
    }
    label = f"{_t('Stop')} {_t(task_type.name)}..."
    if query.data == queryHandler:
        if not choices:
            await client.edit_message_text(caller, message, _t("No Task"))
            return
        token = _stop_menu(caller, message, queryHandler, choices)

        def button(text: str, number: str) -> InlineKeyboardButton:
            data = f"{queryHandler} task {number} {token}"
            if len(data.encode()) > 64:
                raise ValueError("invalid_task_number")
            return InlineKeyboardButton(text, callback_data=data)

        items = [button(str(key), str(key)) for key in choices]
        buttons = [[button(_t("all"), "all")]]
        buttons.extend(items[i:i + 3] for i in range(0, len(items), 3))
        await client.edit_message_text(
            caller, message, label, reply_markup=InlineKeyboardMarkup(buttons)
        )
        return

    parts = query.data.split()
    # Old keyboards get an answer but cannot act on a recycled task number.
    if len(parts) != 4 or parts[:2] != [queryHandler, "task"]:
        return
    number, token = parts[2:]
    menu = _bot.stop_menus.get(token)
    if (
        not menu
        or menu.expires <= time.monotonic()
        or (menu.caller, menu.message, menu.command) != (caller, message, queryHandler)
    ):
        return
    selected = [
        node for key, node in choices.items()
        if number in ("all", str(key)) and menu.tasks.get(key) is node
    ]
    if not selected:
        return
    # No await between the live ownership check, consumption and stop.
    del _bot.stop_menus[token]
    for node in selected:
        if node.task_type == TaskType.ListenForward:
            _bot.forget_listener(node)
        else:
            node.stop_transmission()
    await client.edit_message_text(caller, message, label)


async def on_query_handler(
    client: pyrogram.Client, query: pyrogram.types.CallbackQuery
):
    """
    Asynchronous function that handles query callbacks.

    Parameters:
        client (pyrogram.Client): The Pyrogram client object.
        query (pyrogram.types.CallbackQuery): The callback query object.

    Returns:
        None
    """

    if not query.from_user or not isinstance(query.data, str) or not query.message:
        return
    if (
        not _bot.is_running or query.message.chat.id != query.from_user.id
    ):
        return
    for it in QueryHandler:
        command = QueryHandlerStr.get_str(it.value)
        if not re.fullmatch(
            rf"{command}(?: task (?:all|[0-9]{{1,20}})(?: [A-Za-z0-9_-]{{16}})?)?",
            query.data,
        ):
            continue
        task_type = TaskType(it.value)
        if not _can_stop(query.from_user.id, task_type):
            return
        # Telegram expects a separate callback answer even when we edit the menu.
        # A stale button can be acknowledged without disclosing any task details.
        try:
            async with asyncio.timeout(CALLBACK_TIMEOUT):
                await query.answer()
        except Exception as exc:
            logger.warning("Stop callback answer failed ({})", type(exc).__name__)
        # Recheck authorization and live ownership after the network await.
        try:
            await stop_task(client, query, command, task_type)
        except pyrogram.errors.MessageNotModified:
            pass  # Concurrent clicks may have already applied this menu edit.
        return


async def forward_to_comments(client: pyrogram.Client, message: pyrogram.types.Message):
    """
    Forwards specified media to a designated comment section.

    Usage: /forward_to_comments <source_chat_link> <destination_chat_link> <msg_start_id> <msg_end_id>

    Parameters:
        client (pyrogram.Client): The pyrogram client.
        message (pyrogram.types.Message): The message containing the command.
    """
    return await forward_message_impl(client, message, True)
