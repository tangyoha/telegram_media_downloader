"""Write each progress file through a private sibling on the same volume."""

import errno
import os
import shutil
import tempfile
from pathlib import Path


def atomic_yaml(codec, data, destination):
    path = Path(destination).resolve()
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix=f".{path.name}.",
        encoding="utf-8",
        delete=False,
    ) as out:
        try:
            codec.dump(data, out)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            os.unlink(out.name)
            raise
    try:
        try:
            os.replace(out.name, path)
        except OSError as exc:
            # Linux bind-mounted individual YAML files cannot be replaced.
            # Serialize and fsync the complete document before touching them.
            if os.name != "posix" or exc.errno != errno.EBUSY or not path.is_file():
                raise
            with open(out.name, "rb") as staged, path.open("r+b") as mount:
                shutil.copyfileobj(staged, mount)
                mount.truncate()
                mount.flush()
                os.fsync(mount.fileno())
    finally:
        Path(out.name).unlink(missing_ok=True)
