"""IPC v2 user client shared by all command and configuration paths."""
import hashlib
import os
import re
import sys
import time
from collections.abc import Callable, Iterable
from pathlib import Path

from loguru import logger

from module.app import DownloadStatus
from module.mounted_yaml import RecoveryError
from module.language import CHAT_NOT_FOUND, CHAT_PRIVATE, DELIVERY_CONFLICT, TELEGRAM_TIMEOUT, _t
from module.config_yaml import ConfigError, local_proxy, runtime_peer
from module.engine_contract import ENGINE_VERSION, matches_engine
from module.download_stat import (
    DownloadState,
    begin_download,
    get_download_state,
    record_download_progress,
)
from module.user_message import Chat, UserMessage, SUPPORTED


# Receives a whole verified page and the ID that history continues from.
PageObserver = Callable[[list[UserMessage], "int | None"], None]


_MESSAGE_ID_ERRORS = ("message_ids_empty", "message_id_invalid")


def engine_proxy(proxy):
    """None is explicit direct transport. A mapping goes through private IPC."""
    return local_proxy(proxy) or None


class StartupError(RuntimeError):
    """A user-facing message which never contains configuration values."""


class LoginRequired(StartupError):
    """Only a missing, previously unbound profile can request a terminal login."""


def configured_peer_pin(db, key, purpose, *, bind=None):
    """Read or establish a username binding inside the account journal transaction."""
    selector = hashlib.sha256(
        (purpose + "|" + key.lstrip("@").casefold()).encode()
    ).hexdigest()
    if bind is not None:
        db.execute(
            "CREATE TABLE IF NOT EXISTS peer_pins(selector TEXT PRIMARY KEY, peer INTEGER NOT NULL)"
        )
        db.execute("INSERT OR IGNORE INTO peer_pins VALUES(?,?)", (selector, bind))
    elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='peer_pins'").fetchone():
        return None
    row = db.execute("SELECT peer FROM peer_pins WHERE selector=?", (selector,)).fetchone()
    return row[0] if row else None


def operator_can_access(peer_id, caller, owner):
    """Private peers are owner-only. Telegram login messages stay out of Bot flows."""
    return (
        type(peer_id) is int
        and peer_id not in (0, 777000)
        and (peer_id < 0 or caller == owner)
    )


class Unfinished(ValueError):
    """A task ended with messages left over. Its text is a code from user_problem()."""


def user_problem(exc):
    """Do not format library exceptions that may contain private data."""
    if isinstance(exc, (StartupError, ConfigError, RecoveryError, Unfinished)):
        return str(exc)
    if (
        type(exc).__module__.startswith("tmd_grammers.") or isinstance(exc, ValueError)
    ) and re.fullmatch(r"[a-z][a-z_]{1,55}", str(exc)):
        return str(exc)
    return type(exc).__name__


_ADVICE = {
    "operation_payload_mismatch": DELIVERY_CONFLICT,
    "peer_not_resolved": CHAT_NOT_FOUND,
    "channel_private": CHAT_PRIVATE,
    "timeout": TELEGRAM_TIMEOUT,
}


def delivery_feedback(exc):
    """Add advice to human-facing messages, never to the Web error code."""
    code = user_problem(exc)
    advice = _ADVICE.get(code)
    return f"({code}) {_t(advice)}" if advice else f"({code})"


def _sdk():
    try:
        from importlib.metadata import version
        from tmd_grammers import Journal, UserClient, UserError
        from tmd_grammers.login import login

        if version("tmd-grammers") != ENGINE_VERSION:
            raise ImportError("incompatible worker")
    except ImportError:
        raise StartupError(
            f"Install the tmd-grammers {ENGINE_VERSION} platform wheel for rust_ipc"
        ) from None
    return Journal, UserClient, UserError, login


class RustUserClient:
    """Owns the app journal. User authorization stays in the Rust profile."""

    def __init__(self, app):
        self.app = app
        self.me = None
        self.engine = None
        self.journal = None
        self.is_connected = False

    async def start(self):
        if self.is_connected:
            return self
        app = self.app
        # Never load, rewrite or import a pre-v3 user session.
        folder=Path(app.session_file_path)
        for suffix in ("","-wal","-shm","-journal"):
            if os.path.lexists(folder/("media_downloader.session"+suffix)):
                raise StartupError(
                    "Old media_downloader.session found. Stop the old client, back up and move its user session files, then sign in with Rust."
                )
        Journal, UserClient, UserError, _ = _sdk()
        self._user_error = UserError
        proxy = engine_proxy(app.proxy)
        self.journal = Journal(Path(app.session_file_path) / "user-v2.db")
        try:
            pinned = self.journal.account
            configured = app.telegram_user_id
            if pinned is not None and configured is not None and pinned != configured:
                raise UserError("account_mismatch")

            self.engine = UserClient(
                app.save_path,
                proxy=proxy,
                user_id=pinned or configured,
                binding=self.journal.binding,
                api_id=int(app.api_id) if app.api_id else None,
                start_timeout=app.start_timeout,
                connections=app.max_concurrent_transmissions,
                schedule=app.telegram_schedule,
            )

            try:
                info = await self.engine.start()
            except UserError as exc:
                if str(exc) not in ("missing_profile", "missing_session"):
                    raise
                await self.engine.close()
                self.engine = None
                if pinned is not None:
                    raise StartupError(
                        "Saved Rust authorization is missing. Restore the original profile or explicitly log in to the same account."
                    ) from None
                if not app.enable_web and (not sys.stdin or not sys.stdin.isatty()):
                    raise StartupError(
                        "Rust first login required. Run python -m tmd_grammers.login "
                        "--config config.yaml in a terminal or enable the secure Web UI."
                    ) from None
                raise LoginRequired("Rust first login required") from None
            me = Chat.decode(info)
            if me.is_bot or me.id <= 0 or (pinned or configured) not in (None, me.id):
                raise UserError("identity_mismatch")
            status = await self.engine.status(restart=False)
            if not matches_engine(status, app.telegram_schedule):
                raise StartupError("Unexpected Rust download engine. Check the installed wheel.")
            self.journal.bind(me.id, self.engine.binding)
            self.me, self.app.account_id = me, me.id
            self.is_connected = True
            count = sum(1 for _ in self.journal.unresolved())
            if count:
                logger.warning("{} unfinished Telegram operations in user-v2.db", count)
            return self
        except BaseException:
            await self.stop()
            raise

    def first_login(self):
        """Called by the console entrypoint with the event loop and worker stopped."""
        login = _sdk()[-1]
        proxy = engine_proxy(self.app.proxy)
        if self.engine or self.journal:
            raise StartupError("First login requires a stopped client")
        config = (
            Path(self.app.config_file)
            if self.app.api_id and self.app.api_hash
            else None
        )
        try:
            login(
                config=config,
                proxy=proxy,
                expected_user_id=self.app.telegram_user_id,
            )
        except Exception as err:
            raise StartupError(f"Rust login failed ({user_problem(err)})") from None

    async def drain(self):
        """Let the IPC pump complete writes while the journal is still open."""
        if self.engine:
            await self.engine.close()

    async def stop(self):
        try:
            await self.drain()
        finally:
            self.is_connected = False
            self.engine = None
            if self.journal:
                self.journal.close()
                self.journal = None

    async def get_me(self):
        if not self.me or not self.is_connected:
            raise RuntimeError("user_session_closed")
        return self.me

    async def get_chat(self, chat_id, *, linked=False):
        chat_id = runtime_peer(chat_id)
        chat = Chat.decode(await self.engine.resolve_chat(chat_id, linked=linked))
        if (
            isinstance(chat_id, int) or str(chat_id).lstrip("-").isdigit()
        ) and chat.id != int(chat_id):
            raise ValueError("wrong_peer")
        if str(chat_id).lower() in ("self", "me") and chat.id != self.me.id:
            raise ValueError("wrong_peer")
        return chat

    async def _pin(self, chat_id):
        if type(chat_id) is int:
            return chat_id
        return (await self.get_chat(chat_id)).id

    async def configured_chat(
        self, key: int | str, purpose: str, *, topic_source: int | None = None
    ) -> Chat:
        """A reassigned username must not inherit an operator grant or a cursor."""
        key = runtime_peer(key)
        chat = await self.get_chat(key)
        # A stale picker must not establish the first pin for the new owner.
        if topic_source is not None and (chat.id != topic_source or not chat.is_forum):
            raise ValueError("topic_source_changed")
        if type(key) is not str or key.lstrip("-").isdigit():
            return chat
        with self.journal.transaction():
            if configured_peer_pin(self.journal.db, key, purpose, bind=chat.id) != chat.id:
                raise ValueError("configured_peer_changed")
        return chat

    def missing_read(self, exc: Exception, *, album: bool = False) -> bool:
        """Recognize explicit source misses only at an idempotent read boundary."""
        if not isinstance(exc, self._user_error):
            return False
        code = str(exc).lower()
        return code in _MESSAGE_ID_ERRORS or code == "no_message" or (
            album and code == "no_album"
        )

    async def _read_ids(self, chat_id: int, ids: list[int]) -> list[UserMessage]:
        """Read what exists. One unusable ID must not hide the others."""
        try:
            rows = await self.engine.messages(chat_id, ids)
        except self._user_error as exc:
            if str(exc).lower() not in _MESSAGE_ID_ERRORS:
                raise
            if len(ids) == 1:
                return []
            mid = len(ids) // 2
            return await self._read_ids(chat_id, ids[:mid]) + await self._read_ids(chat_id, ids[mid:])
        messages = [UserMessage(row) for row in rows if row is not None]
        if any(row.chat.id != chat_id for row in messages):
            raise ValueError("wrong_peer")
        found = [row.id for row in messages]
        if len(found) != len(set(found)) or not set(found).issubset(ids):
            raise ValueError("source_changed")
        return messages

    async def get_messages(
        self, chat_id: str | int, message_ids: int | Iterable[int]
    ) -> UserMessage | list[UserMessage] | None:
        chat_id = await self._pin(chat_id)
        if isinstance(message_ids, int):
            rows = await self.engine.messages(chat_id, [message_ids])
            if not rows or rows[0] is None:
                return None
            message = UserMessage(rows[0])
            if message.chat.id != chat_id:
                raise ValueError("wrong_peer")
            return message

        identifiers = list(message_ids)
        result = []
        # Retain the caller's delivery boundary while admitting smaller SDK reads.
        for pos in range(0, len(identifiers), 32):
            result.extend(await self._read_ids(chat_id, identifiers[pos : pos + 32]))
        return result

    async def history(
        self, chat_id, *, cursor=0, end=0, ascending=True, limit=0,
        observe: PageObserver | None = None,
    ):
        """Yield rows in order. observe gets each whole page before its first row."""
        # Resolve a mutable username once, and pin subsequent pages to its id.
        peer = await self._pin(chat_id)

        def decode(row):
            message = UserMessage(row)
            if message.chat.id != peer:
                raise ValueError("wrong_peer")
            return message

        page: dict[int, UserMessage] = {}
        options = {}
        if observe is not None:
            def received(rows, following):
                page.clear()
                page.update((row["id"], decode(row)) for row in rows)
                observe(list(page.values()), following)

            options["observe"] = received
        async for row in self.engine.history(
            peer, cursor=cursor, end=end, ascending=ascending, limit=limit, **options
        ):
            # Reuse the observed object: later steps attach a caption and receipt.
            yield page.get(row["id"]) or decode(row)

    async def get_media_group(self, chat_id, message_id):
        chat_id = await self._pin(chat_id)
        rows = await self.engine.album(chat_id, message_id)
        items = [UserMessage(row) for row in rows]
        if (
            not 1 <= len(items) <= 10
            or not items[0].media_group_id
            or not any(row.id == message_id for row in items)
            or any(
                row.chat.id != chat_id or row.media_group_id != items[0].media_group_id
                for row in items
            )
        ):
            raise ValueError("invalid_album")
        return items

    async def get_discussion_message(self, chat_id, message_id):
        source = await self.get_chat(chat_id, linked=True)
        if not source.linked_chat:
            raise ValueError("no_discussion")
        discussion = UserMessage(await self.engine.discussion(source.id, message_id))
        if discussion.chat.id != source.linked_chat.id:
            raise ValueError("wrong_peer")
        return discussion

    async def permissions(self, chat_id):
        return await self.engine.permissions(chat_id, "me")

    async def prepare_download(self, message):
        """Hint only after a single link passes the operator and file filters."""
        prepare = getattr(self.engine, "prepare_download", None)
        if (
            prepare is None
            or not self.is_connected
            or not self.app.is_running
            or get_download_state() == DownloadState.StopDownload
            or not isinstance(message, UserMessage)
            or message.unsupported
            or not message.media_info
            or message.media_info.kind not in SUPPORTED
        ):
            return
        media = message.media_info
        try:
            await prepare(message.chat.id, message.id, media.media_id, media.file_size)
        except (self._user_error, ValueError):
            # A missing hint must not veto or retry the real download.
            return

    async def download(self, message, media_id, size, path, ui_name, node, root):
        if (
            not isinstance(message, UserMessage)
            or not message.media_info
            or message.media_info.kind not in SUPPORTED
            or media_id != message.media_info.media_id
            or size != message.media_info.file_size
            or Path(os.path.abspath(root)) != self.engine.root
        ):
            raise ValueError("invalid_user_download")
        import asyncio
        from tmd_grammers import DownloadCancelled
        from module.web_transfers import current_gate, reserve_outputs, wait_for_transfer

        gate = current_gate()

        started = time.time()
        attempt = begin_download(node, message.id, ui_name, size, media_id)

        def progress(current, total):
            record_download_progress(current, total, message.id, ui_name, started, node, attempt)

        def cancelled():
            nonlocal pausing
            if node.is_stop_transmission or not self.app.is_running:
                return True
            if gate is not None and not gate.is_set():
                pausing = True
            return pausing

        def paused():
            return (
                (gate is None and node.is_paused)
                or get_download_state() == DownloadState.StopDownload
            )

        try:
            while True:
                pausing = False
                try:
                    async with reserve_outputs(self.app, node, [path]):
                        result = await self.engine.download(
                            message.chat.id,
                            message.id,
                            media_id,
                            size,
                            path,
                            progress=progress,
                            cancelled=cancelled,
                            paused=paused,
                        )
                    break
                except DownloadCancelled:
                    if not pausing or node.is_stop_transmission or not self.app.is_running:
                        raise
                    # The SDK has drained this request and released the output.
                    # Resume the same attempt only when this node wins a turn.
                    await wait_for_transfer(node)
                    if node.is_stop_transmission or not self.app.is_running:
                        raise
        except (asyncio.CancelledError, DownloadCancelled):
            if node.web_job and node.web_origin == "web":
                node.web_job.interrupted = True
            attempt.finish("cancelled")
            raise
        except Exception:
            attempt.finish("failed")
            raise
        message.receipt = result
        if result.skipped:
            attempt.finish("verified_skip", size)
            return DownloadStatus.SkipDownload, None
        attempt.finish("completed", getattr(result, "reused_bytes", None))
        return DownloadStatus.SuccessDownload, str(result.path)

    def identify(self, client, message, media_types):
        if client is not self or not isinstance(message, UserMessage):
            raise ValueError("wrong_user_client")
        media = message.media_info
        if not media or media.kind not in media_types or media.kind not in SUPPORTED:
            return None
        return media.media_id
