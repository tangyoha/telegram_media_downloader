"""Give Pyrogram's import-time sync wrappers a usable event loop."""

import asyncio
import atexit
import sys
import threading
import warnings


def _registered_loop():
    if (
        sys.version_info >= (3, 14)
        or threading.current_thread() is not threading.main_thread()
    ):
        return asyncio.get_event_loop()

    # Older policies may create a loop on lookup. Turn only the warning emitted
    # before that allocation into a signal to create and own the loop ourselves.
    with warnings.catch_warnings():
        warnings.filterwarnings(
            "error",
            message=r"^There is no current event loop$",
            category=DeprecationWarning,
        )
        try:
            return asyncio.get_event_loop()
        except DeprecationWarning as exc:
            if str(exc) != "There is no current event loop":
                raise
            return None


def _close_owned_loop(loop):
    if not loop.is_running() and not loop.is_closed():
        loop.close()


def _prepare_loop():
    try:
        asyncio.get_running_loop()
        return
    except RuntimeError:
        pass
    try:
        loop = _registered_loop()
    except RuntimeError:
        loop = None
    if loop is None or loop.is_closed():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        atexit.register(_close_owned_loop, loop)


_prepare_loop()
import pyrogram as pyrogram  # noqa: E402
