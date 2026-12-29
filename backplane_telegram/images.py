"""In-memory Telegram and data/1 picture transfers. Paths stay opaque."""

import base64
import binascii
import re
from dataclasses import dataclass

from telegram.error import TelegramError

from .access import check_access

MAX_COUNT = 4
MAX_BYTES = 8 << 20
MAX_TOTAL = 24 << 20
EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp"}


class ImageError(Exception):
    """No user-controlled filenames, URLs or API error details."""


def check_size(size):
    if type(size) is not int or not 0 < size <= MAX_BYTES:
        raise ImageError("Each image must have a known size of at most 8 MiB.")


def validate(data, mime):
    """Check container signatures without decompressing untrusted pixels."""
    check_size(len(data))
    if len(data) >= 45 and data.startswith(b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR") and data.endswith(
            b"\0\0\0\0IEND\xaeB\x60\x82"):
        actual = "image/png"
    elif len(data) >= 20 and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        actual = "image/jpeg"
    elif len(data) >= 14 and data.startswith((b"GIF87a", b"GIF89a")) and data.endswith(b";"):
        actual = "image/gif"
    elif (len(data) >= 20 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"
          and data[12:16] in (b"VP8 ", b"VP8L", b"VP8X")
          and int.from_bytes(data[4:8], "little") == len(data) - 8):
        actual = "image/webp"
    else:
        raise ImageError("Unsupported or damaged image. Use PNG, JPEG, GIF or WebP.")
    if mime != actual:
        raise ImageError("Image type does not match the file.")
    return EXTENSIONS[actual]


async def download(bot, messages):
    if len(messages) > MAX_COUNT:
        raise ImageError("Send up to four images at once.")
    files = []
    total = 0
    for msg in messages:
        if msg.photo:
            file = max(msg.photo, key=lambda p: p.width * p.height)
            mime = "image/jpeg"
        elif msg.document and msg.document.mime_type in EXTENSIONS and not msg.animation:
            file, mime = msg.document, msg.document.mime_type
        else:
            raise ImageError("Send photos or PNG, JPEG, GIF or WebP documents only.")
        check_size(file.file_size)
        total += file.file_size
        if total > MAX_TOTAL:
            raise ImageError("Albums are limited to 24 MiB.")
        files.append((file, mime))

    result = []
    for index, (file, mime) in enumerate(files, 1):
        try:
            check_access()
            remote = await bot.get_file(file.file_id)
            path = remote.file_path or ""
            prefix = bot.base_file_url + "/"
            if (not path.startswith(prefix) or not re.fullmatch(r"[\w/-]+\.\w+", path[len(prefix):])
                    or remote.file_size != file.file_size):
                raise ImageError("Telegram file metadata unavailable.")
            check_access()
            data = await remote.download_as_bytearray()
        except TelegramError:
            raise ImageError("Telegram download failed. Nothing sent to Backplane.") from None
        if len(data) != file.file_size:
            raise ImageError("Incomplete image download.")
        ext = validate(data, mime)
        result.append({"name": f"image-{index}.{ext}", "mime": mime,
                       "data": base64.b64encode(data).decode("ascii")})
    return result


@dataclass(frozen=True, repr=False)
class Picture:
    data: bytes
    filename: str


def decode(result, index):
    encoded = result.get("data")
    if not isinstance(encoded, str) or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
        raise ImageError("Missing or oversized Hub image.")
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error):
        raise ImageError("Invalid Hub image.") from None
    ext = validate(data, result.get("mime"))
    if result.get("bytes", len(data)) != len(data):
        raise ImageError("Incomplete Hub image.")
    return Picture(data, f"reply-{index}.{ext}")
