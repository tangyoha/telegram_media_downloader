"""Write each progress file through a private sibling on the same volume."""

import errno
import os
import shutil
import tempfile
from pathlib import Path

from module.mounted_yaml import mounted_write, read_yaml_bytes


def atomic_yaml(codec, data, destination):
    path = Path(destination).resolve()
    # Keep existing BOM and CRLF conventions. Parse comments with normalized
    # newlines and apply platform translation once when serializing.
    encoding, newline = "utf-8", None
    original = read_yaml_bytes(path) if path.is_file() else None
    if original is not None:
        head = original[:8192]
        if head.startswith(b"\xef\xbb\xbf"):
            encoding = "utf-8-sig"
        if b"\n" in head:
            newline = "\r\n" if b"\r\n" in head else "\n"
    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=path.parent,
        prefix=f".{path.name}.",
        encoding=encoding,
        newline=newline,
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
            if os.name != "posix" or exc.errno != errno.EBUSY or original is None:
                raise
            with open(out.name, "rb") as staged:
                with mounted_write(path, original, staged.read()) as mount:
                    staged.seek(0)
                    shutil.copyfileobj(staged, mount)
    finally:
        Path(out.name).unlink(missing_ok=True)
