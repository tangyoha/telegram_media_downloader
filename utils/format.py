"""util format"""

import hashlib
import math
import os
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Union
from urllib.parse import parse_qs, urlparse


@dataclass
class Link:
    """Telegram Link"""

    group_id: Union[str, int, None] = None
    post_id: Optional[int] = None
    comment_id: Optional[int] = None
    topic_id: Optional[int] = None


def format_byte(size: float, dot=2):
    """format byte"""

    # pylint: disable = R0912
    if 0 <= size < 1:
        human_size = str(round(size / 0.125, dot)) + "b"
    elif 1 <= size < 1024:
        human_size = str(round(size, dot)) + "B"
    elif math.pow(1024, 1) <= size < math.pow(1024, 2):
        human_size = str(round(size / math.pow(1024, 1), dot)) + "KB"
    elif math.pow(1024, 2) <= size < math.pow(1024, 3):
        human_size = str(round(size / math.pow(1024, 2), dot)) + "MB"
    elif math.pow(1024, 3) <= size < math.pow(1024, 4):
        human_size = str(round(size / math.pow(1024, 3), dot)) + "GB"
    elif math.pow(1024, 4) <= size < math.pow(1024, 5):
        human_size = str(round(size / math.pow(1024, 4), dot)) + "TB"
    elif math.pow(1024, 5) <= size < math.pow(1024, 6):
        human_size = str(round(size / math.pow(1024, 5), dot)) + "PB"
    elif math.pow(1024, 6) <= size < math.pow(1024, 7):
        human_size = str(round(size / math.pow(1024, 6), dot)) + "EB"
    elif math.pow(1024, 7) <= size < math.pow(1024, 8):
        human_size = str(round(size / math.pow(1024, 7), dot)) + "ZB"
    elif math.pow(1024, 8) <= size < math.pow(1024, 9):
        human_size = str(round(size / math.pow(1024, 8), dot)) + "YB"
    elif math.pow(1024, 9) <= size < math.pow(1024, 10):
        human_size = str(round(size / math.pow(1024, 9), dot)) + "BB"
    elif math.pow(1024, 10) <= size < math.pow(1024, 11):
        human_size = str(round(size / math.pow(1024, 10), dot)) + "NB"
    elif math.pow(1024, 11) <= size < math.pow(1024, 12):
        human_size = str(round(size / math.pow(1024, 11), dot)) + "DB"
    elif math.pow(1024, 12) <= size:
        human_size = str(round(size / math.pow(1024, 12), dot)) + "CB"
    else:
        raise ValueError(
            f'format_byte() takes number than or equal to 0, " \
            " but less than 0 given. {size}'
        )
    return human_size


class SearchDateTimeResult:
    """search result for datetime"""

    def __init__(
        self,
        value: str = "",
        right_str: str = "",
        left_str: str = "",
        match: bool = False,
    ):
        self.value = value
        self.right_str = right_str
        self.left_str = left_str
        self.match = match


def get_date_time(text: str, fmt: str) -> SearchDateTimeResult:
    """Get first of date time,and split two part

    Parameters
    ----------
    text: str
        ready to search text

    Returns
    -------
    SearchDateTimeResult

    """
    res = SearchDateTimeResult()
    search_text = re.sub(r"\s+", " ", text)
    regex_list = [
        # 2013.8.15 22:46:21
        r"\d{4}[-/\.]{1}\d{1,2}[-/\.]{1}\d{1,2}[ ]{1,}\d{1,2}:\d{1,2}:\d{1,2}",
        # "2013.8.15 22:46"
        r"\d{4}[-/\.]{1}\d{1,2}[-/\.]{1}\d{1,2}[ ]{1,}\d{1,2}:\d{1,2}",
        # "2014.5.11"
        r"\d{4}[-/\.]{1}\d{1,2}[-/\.]{1}\d{1,2}",
        # "2014.5"
        r"\d{4}[-/\.]{1}\d{1,2}",
    ]

    format_list = [
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%Y-%m",
    ]

    for i, value in enumerate(regex_list):
        search_res = re.search(value, search_text)
        if search_res:
            time_str = search_res.group(0)
            try:
                res.value = datetime.strptime(
                    time_str.replace("/", "-").replace(".", "-").strip(), format_list[i]
                ).strftime(fmt)
            except Exception:
                break
            if search_res.start() != 0:
                res.left_str = search_text[0 : search_res.start()]
            if search_res.end() + 1 <= len(search_text):
                res.right_str = search_text[search_res.end() :]
            res.match = True
            return res

    return res


def replace_date_time(text: str, fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    """Normalize dates outside the filter lexer's string and regex literals."""
    if not text:
        return text
    # get_date_time also collapses whitespace. Keep every quoted span intact,
    # including dates and repeated spaces inside a filename or a caption.
    parts = re.split(r"('[^']*')", text)
    for i in range(0, len(parts), 2):
        parts[i] = _format_dates(parts[i], fmt)
    return "".join(parts)


def _format_dates(text: str, fmt: str) -> str:
    res_str = ""
    res = get_date_time(text, fmt)
    if not res.match:
        return text
    if res.left_str:
        res_str += _format_dates(res.left_str, fmt)
    res_str += res.value
    if res.right_str:
        res_str += _format_dates(res.right_str, fmt)

    return res_str


_BYTE_UNIT = ["B", "KB", "MB", "GB", "TB"]


def get_byte_from_str(byte_str: str) -> Optional[int]:
    """Get byte from str

    Parameters
    ----------
    byte_str: str
        Include byte str

    Returns
    -------
    int
        Byte
    """
    search_res = re.match(r"(\d{1,})(B|KB|MB|GB|TB)", byte_str)
    if search_res:
        unit_str = search_res.group(2)
        unit: int = 1
        for it in _BYTE_UNIT:
            if it == unit_str:
                break
            unit *= 1024

        return int(search_res.group(1)) * unit

    return None


def truncate_filename(path: str, limit: int = 230, *, distinguish: bool = False) -> str:
    """Truncate filename to the max len.

    Parameters
    ----------
    path: str
        File name path

    limit: int
        limit file name len(utf-8 byte)

    Returns
    -------
    str
        if file name len more than limit then return truncate filename or return filename

    """
    folder, name = os.path.split(os.path.normpath(path))
    stem, suffix = os.path.splitext(name)
    stem_bytes = unicodedata.normalize("NFC", stem).encode("utf-8")
    suffix_bytes = suffix.encode("utf-8")
    available = limit - len(suffix_bytes)
    if len(stem_bytes) > available and available < min(16, limit // 4):
        # An oversized extension can erase the entire message ID. Give the
        # original name a stable discriminator instead of inventing a format
        # by cutting the extension at an arbitrary character.
        digest = hashlib.sha256(stem_bytes + suffix_bytes).hexdigest()
        suffix = "-" + digest[: min(12, limit // 3)]
        available = limit - len(suffix)
    elif distinguish and available >= 13 and len(stem_bytes) > available:
        # A custom template can put message_id at the very end of the stem.
        tag = hashlib.sha256(stem_bytes + suffix_bytes).hexdigest()[:12]
        suffix = "-" + tag + suffix
        available -= len(tag) + 1
    prefix = stem_bytes[:available].decode("utf-8", errors="ignore")
    return os.path.join(folder, prefix + suffix)


_CHANNEL_OFFSET = 1_000_000_000_000


def _channel_id(value: int) -> bool:
    # Grammers reserves a gap for other peer types.
    return 1 <= value <= 997_852_516_352 or 1_002_147_483_649 <= value <= 3_000_000_000_000


def private_message_link(chat_id: int, mid: int) -> str:
    internal = -chat_id - _CHANNEL_OFFSET
    return f"https://t.me/c/{internal}/{mid}" if _channel_id(internal) else ""


def extract_info_from_link(link: str) -> Link:
    """Extract info from link"""
    if link in ("me", "self"):
        return Link(group_id=link)

    try:
        u = urlparse(link)
        paths = [p for p in u.path.split("/") if p]
        query = parse_qs(u.query, keep_blank_values=True)
    except ValueError:
        return Link()

    result = Link()

    if (u.scheme or u.netloc) and (
        u.scheme not in ("https", "http")
        or u.hostname not in {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}
        or u.username is not None
        or ":" in u.netloc
    ):
        return Link()
    if not paths:
        return result
    if paths[0] == "c":
        if len(paths) < 2 or not re.fullmatch(r"[1-9][0-9]{0,12}", paths[1]):
            return Link()
        # Grammers PeerId::channel uses the Bot API offset for all widths.
        internal = int(paths[1])
        if not _channel_id(internal):
            return Link()
        result.group_id = -(_CHANNEL_OFFSET + internal)
        rest = paths[2:]
    else:
        if not re.fullmatch(
            r"@?[A-Za-z][A-Za-z0-9_]{0,31}|-?[1-9][0-9]{0,18}", paths[0]
        ):
            return Link()
        result.group_id = paths[0]
        rest = paths[1:]
    if len(rest) > 2 or any(
        not re.fullmatch(r"[1-9][0-9]{0,9}", p) or int(p) >= 2**31 for p in rest
    ):
        return Link()
    # Message links have two equivalent thread forms, in the path or query.
    # Do not let malformed constraints degrade into a whole-chat link.
    if len(rest) == 2:
        result.topic_id = int(rest[0])
    if "thread" in query:
        threads = query["thread"]
        if (
            not rest
            or len(threads) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,9}", threads[0])
            or int(threads[0]) >= 2**31
            or result.topic_id not in (None, int(threads[0]))
        ):
            return Link()
        result.topic_id = int(threads[0])
    if "comment" in query:
        comments = query["comment"]
        if (
            not rest
            or len(comments) != 1
            or not re.fullmatch(r"[1-9][0-9]{0,9}", comments[0])
            or int(comments[0]) >= 2**31
        ):
            return Link()
        result.comment_id = int(comments[0])
        # A comment is addressed in a different chat. Source thread IDs
        # never select a destination in its linked discussion group.
        result.topic_id = None
    elif rest:
        result.post_id = int(rest[-1])
    return result


def validate_title(title: str) -> str:
    """Fix if title validation fails

    Parameters
    ----------
    title: str
        Chat title

    """

    r_str = r"[/\\:*?\"<>|\n]"  # '/ \ : * ? " < > |'
    new_title = re.sub(r_str, "_", title)
    return new_title


def create_progress_bar(progress, total_bars=10):
    """
    example
    progress = 50
    progress_bar = create_progress_bar(progress)
    print(f'Progress: [{progress_bar}] ({progress}%)')
    """
    completed_bars = int(progress * total_bars / 100)
    remaining_bars = total_bars - completed_bars
    progress_bar = "█" * completed_bars + "░" * remaining_bars
    return progress_bar
