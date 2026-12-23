"""Select the bundle directory before importing modules that remember paths."""

import os
import sys
from pathlib import Path


def working_directory(executable, cwd, env):
    if env.get("TMD_CONFIG_DIR"):
        return cwd
    home = executable.resolve().parent
    if home != cwd.resolve() and any(
        os.path.lexists(cwd / name)
        for name in ("config.yaml", "data.yaml", "bot.yaml", "sessions")
    ):
        raise SystemExit(
            "Found an installation in the working directory. Start from the tdl folder "
            "or set TMD_CONFIG_DIR explicitly to use your existing configuration."
        )
    return home


def launch():
    if len(sys.argv) == 1:
        os.chdir(working_directory(Path(sys.executable), Path.cwd(), os.environ))
    from media_downloader import cli

    cli()


if __name__ == "__main__":
    try:
        launch()
    except (SystemExit, OSError) as exc:
        # Double clicking otherwise closes the console before the error is visible.
        if (
            len(sys.argv) == 1
            and sys.stdin
            and sys.stdin.isatty()
            and (not isinstance(exc, SystemExit) or exc.code)
        ):
            if isinstance(exc, OSError) or isinstance(exc.code, str):
                print(str(exc), file=sys.stderr)
            try:
                input("Startup failed. Press Enter to close.")
            except EOFError:
                pass
        raise
