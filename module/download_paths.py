"""One naming policy for actual downloads and task-detail path previews."""

import os
from pathlib import Path
from typing import Optional

from module.pyrogram_extension import get_extension
from module.topic_scope import caption_key
from module.user_message import UserMessage
from utils.format import truncate_filename, validate_title


def text_path(app, chat_id, message):
    dirname = validate_title(
        message.chat.title if message.chat and message.chat.title else str(chat_id)
    )
    dirname = dirname.rstrip(". ") or str(chat_id)
    datetime_dir_name = message.date.strftime(app.date_format) if message.date else "0"

    options = {"message": message} if getattr(message, "archive", None) else {}
    file_save_path = app.get_file_save_path(
        "msg", dirname, datetime_dir_name, **options
    )
    return Path(file_save_path) / f"{message.id}.txt"


def media_format(media_obj, kind: str) -> Optional[str]:
    """Read the original MIME subtype before assigning any output directory."""
    if kind not in ("audio", "document", "video", "voice", "video_note"):
        return None
    mime = getattr(media_obj, "mime_type", None) or ""
    return mime.rsplit("/", 1)[-1] or {"voice": "ogg", "video_note": "mp4"}.get(kind)


def media_paths(
    app, chat_id, message, media_obj, _type, *, extension=get_extension, preview=False
):
    file_format = media_format(media_obj, _type)

    file_name = None
    temp_file_name = None
    dirname = validate_title(f"{chat_id}")
    if message.chat and message.chat.title:
        dirname = validate_title(f"{message.chat.title}")
    dirname = dirname.rstrip(". ") or str(chat_id)

    if message.date:
        datetime_dir_name = message.date.strftime(app.date_format)
    else:
        datetime_dir_name = "0"

    if _type in ["voice", "video_note"]:
        # pylint: disable = C0209
        file_save_path = app.get_file_save_path(
            _type, dirname, datetime_dir_name, message=message
        )
        file_name = "{} - {}_{}.{}".format(
            message.id,
            _type,
            media_obj.date.isoformat(),  # type: ignore
            file_format,
        )
        file_name = validate_title(file_name)
        temp_file_name = os.path.join(app.temp_save_path, dirname, file_name)

        file_name = os.path.join(file_save_path, file_name)
    else:
        file_name = getattr(media_obj, "file_name", None)
        caption = getattr(message, "caption", None)

        file_name_suffix = ".unknown"
        ipc_extension = getattr(media_obj, "extension", None)
        if not file_name:
            file_name_suffix = (
                f".{ipc_extension}"
                if ipc_extension
                else extension(media_obj.file_id, getattr(media_obj, "mime_type", ""))
            )
        else:
            # file_name = file_name.split(".")[0]
            _, file_name_without_suffix = os.path.split(os.path.normpath(file_name))
            file_name, file_name_suffix = os.path.splitext(file_name_without_suffix)
            if not file_name_suffix:
                file_name_suffix = (
                    f".{ipc_extension}"
                    if ipc_extension
                    else extension(
                        media_obj.file_id, getattr(media_obj, "mime_type", "")
                    )
                )

        cache = caption_key(chat_id, message)
        if caption:
            caption = validate_title(caption)
            if not preview:
                app.set_caption_name(cache, message.media_group_id, caption)
                app.set_caption_entities(
                    cache, message.media_group_id, message.caption_entities
                )
        elif isinstance(message, UserMessage) and hasattr(message, "download_caption"):
            # The batch may already have checked an album with no usable caption.
            caption = message.download_caption
        else:
            caption = app.get_caption_name(cache, message.media_group_id)

        if not file_name and message.photo:
            file_name = f"{message.photo.file_unique_id}"

        gen_file_name = validate_title(
            app.get_file_name(message.id, file_name, caption) + file_name_suffix
        )

        file_save_path = app.get_file_save_path(
            _type, dirname, datetime_dir_name, message=message
        )

        temp_file_name = os.path.join(app.temp_save_path, dirname, gen_file_name)

        file_name = os.path.join(file_save_path, gen_file_name)
    custom_prefix = app.file_name_prefix[:1] != ["message_id"]
    file_name = truncate_filename(file_name, distinguish=custom_prefix)
    temp_file_name = truncate_filename(temp_file_name, distinguish=custom_prefix)
    return file_name, temp_file_name, file_format


def relative_output(app, node, message, status):
    """Record effective targets for receipts and projected paths for skipped files."""
    if getattr(app, "hide_file_name", False) or not isinstance(message, UserMessage):
        return ""
    try:
        target = getattr(message, "download_target", None)
        if status in ("saved", "existing"):
            target = getattr(message.receipt, "path", None) or target
        elif not target and message.media_info:
            target = media_paths(
                app,
                node.chat_id,
                message,
                message.media_info,
                message.media_info.kind,
                preview=True,
            )[0]
        elif not target and message.text:
            target = text_path(app, node.chat_id, message)
        if target:
            return (
                Path(target)
                .absolute()
                .relative_to(Path(app.save_path).absolute())
                .as_posix()
            )
    except (ValueError, TypeError, AttributeError, OSError, KeyError):
        pass
    return ""
