"""Connecting to Telegram under the user's account (Telethon) and formatting messages."""

import fcntl
import time
from datetime import datetime
from typing import IO, Optional

from telethon import TelegramClient
from telethon.tl.custom.message import Message

from tgchat import __version__, config

# How the server appears in Telegram → Settings → Devices.
DEVICE_MODEL = "telegram-chat-mcp"
APP_VERSION = __version__

LOCK_WAIT_SECONDS = 20

_lock_handle: Optional[IO[str]] = None


def acquire_session_lock() -> None:
    """Prevents two processes from using the same session at once.

    Telegram resets the session key if it is used in parallel, and Telethon's SQLite file
    does not like two writers. The second process gets a clear error.
    """
    global _lock_handle
    if _lock_handle is not None:
        return
    config.ensure_private_dir()
    handle = open(config.LOCK_FILE, "w", encoding="utf-8")
    # Another call usually takes a second or two — wait instead of failing right away.
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError as exc:
            if time.monotonic() >= deadline:
                handle.close()
                raise config.ConfigError(
                    "The Telegram session is busy with another process (another Claude session, "
                    "the archive or the setup window). Try again later.") from exc
            time.sleep(0.3)
    _lock_handle = handle


def release_session_lock() -> None:
    """Releases the session for other processes."""
    global _lock_handle
    if _lock_handle is not None:
        fcntl.flock(_lock_handle, fcntl.LOCK_UN)
        _lock_handle.close()
        _lock_handle = None


def make_client() -> TelegramClient:
    """Creates a Telethon client on the session file in the config folder."""
    api_id, api_hash = config.load_credentials()
    config.ensure_private_dir()
    return TelegramClient(
        str(config.SESSION_FILE), api_id, api_hash,
        device_model=DEVICE_MODEL, app_version=APP_VERSION, system_version="Linux")


def protect_session_file() -> None:
    """Mode 600 on the session file — it is the key to the account."""
    session_path = config.SESSION_FILE.with_suffix(".session")
    if session_path.exists():
        session_path.chmod(0o600)


def media_label(message: Message) -> str:
    """Short attachment label: [photo], [file: name], [voice 0:12] etc."""
    if message.photo:
        return "[photo]"
    if message.voice:
        duration = int(message.file.duration or 0) if message.file else 0
        return f"[voice {duration // 60}:{duration % 60:02d}]"
    if message.video_note:
        return "[video message]"
    if message.video:
        return "[video]"
    if message.sticker:
        return "[sticker]"
    if message.document:
        name = message.file.name if message.file and message.file.name else "unnamed"
        return f"[file: {name}]"
    if message.media:
        return "[attachment]"
    return ""


def format_message(message: Message, me_id: int, names: dict[int, str]) -> str:
    """One header line + text. The ID is needed to download an attachment or reply."""
    when = message.date.astimezone().strftime("%Y-%m-%d %H:%M") if message.date else "?"
    sender = "me" if message.sender_id == me_id else names.get(message.sender_id or 0, "contact")
    parts = [f"#{message.id} {when} {sender}"]
    if message.reply_to and message.reply_to.reply_to_msg_id:
        parts.append(f"(reply to #{message.reply_to.reply_to_msg_id})")
    if message.fwd_from:
        parts.append("(forwarded)")
    label = media_label(message)
    if label:
        parts.append(label)
    header = " ".join(parts)
    text = message.message or ""
    return f"{header}\n{text}" if text else header


def parse_date(value: str) -> datetime:
    """YYYY-MM-DD or YYYY-MM-DDTHH:MM in local time."""
    return datetime.fromisoformat(value).astimezone()
