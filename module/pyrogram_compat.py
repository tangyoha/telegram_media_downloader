"""Import the Bot library with a loop on CPython 3.14 and later."""
import asyncio
import atexit


def _prepare_loop():
    # Pyrogram's sync wrappers capture a loop while importing. Newer CPython
    # raises if no loop has been registered for this thread yet.
    try:
        asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        atexit.register(loop.close)


_prepare_loop()
import pyrogram as pyrogram  # noqa: E402
