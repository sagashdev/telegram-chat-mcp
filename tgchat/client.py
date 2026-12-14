"""Подключение к Telegram под аккаунтом пользователя (Telethon) и форматирование сообщений."""

import fcntl
import time
from datetime import datetime
from typing import IO, Optional

from telethon import TelegramClient
from telethon.tl.custom.message import Message

from tgchat import __version__, config

# Как сервер выглядит в «Настройки → Устройства» Telegram.
DEVICE_MODEL = "telegram-chat-mcp"
APP_VERSION = __version__

LOCK_WAIT_SECONDS = 20

_lock_handle: Optional[IO[str]] = None


def acquire_session_lock() -> None:
    """Не даёт двум процессам одновременно работать с одной сессией.

    Telegram сбрасывает ключ сессии, если её используют параллельно, а SQLite-файл
    Telethon не любит двух писателей. Второй процесс получает понятную ошибку.
    """
    global _lock_handle
    if _lock_handle is not None:
        return
    config.ensure_private_dir()
    handle = open(config.LOCK_FILE, "w", encoding="utf-8")
    # Чужой вызов обычно длится секунду-две — подождать, а не падать сразу.
    deadline = time.monotonic() + LOCK_WAIT_SECONDS
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError as exc:
            if time.monotonic() >= deadline:
                handle.close()
                raise config.ConfigError(
                    "Сессия Telegram занята другим процессом (другая сессия Claude или "
                    "tgchat-login). Повторите позже.") from exc
            time.sleep(0.3)
    _lock_handle = handle


def release_session_lock() -> None:
    """Освобождает сессию для других процессов."""
    global _lock_handle
    if _lock_handle is not None:
        fcntl.flock(_lock_handle, fcntl.LOCK_UN)
        _lock_handle.close()
        _lock_handle = None


def make_client() -> TelegramClient:
    """Создаёт клиента Telethon на файле сессии из папки конфига."""
    api_id, api_hash = config.load_credentials()
    config.ensure_private_dir()
    return TelegramClient(
        str(config.SESSION_FILE), api_id, api_hash,
        device_model=DEVICE_MODEL, app_version=APP_VERSION, system_version="Linux")


def protect_session_file() -> None:
    """Права 600 на файл сессии — это ключ от аккаунта."""
    session_path = config.SESSION_FILE.with_suffix(".session")
    if session_path.exists():
        session_path.chmod(0o600)


def media_label(message: Message) -> str:
    """Короткая метка вложения: [фото], [файл: имя], [голосовое 0:12] и т.п."""
    if message.photo:
        return "[фото]"
    if message.voice:
        duration = int(message.file.duration or 0) if message.file else 0
        return f"[голосовое {duration // 60}:{duration % 60:02d}]"
    if message.video_note:
        return "[видеокружок]"
    if message.video:
        return "[видео]"
    if message.sticker:
        return "[стикер]"
    if message.document:
        name = message.file.name if message.file and message.file.name else "без имени"
        return f"[файл: {name}]"
    if message.media:
        return "[вложение]"
    return ""


def format_message(message: Message, me_id: int, names: dict[int, str]) -> str:
    """Одна строка-шапка + текст. ID нужен, чтобы скачать вложение или ответить."""
    when = message.date.astimezone().strftime("%Y-%m-%d %H:%M") if message.date else "?"
    sender = "я" if message.sender_id == me_id else names.get(message.sender_id or 0, "собеседник")
    parts = [f"#{message.id} {when} {sender}"]
    if message.reply_to and message.reply_to.reply_to_msg_id:
        parts.append(f"(ответ на #{message.reply_to.reply_to_msg_id})")
    if message.fwd_from:
        parts.append("(переслано)")
    label = media_label(message)
    if label:
        parts.append(label)
    header = " ".join(parts)
    text = message.message or ""
    return f"{header}\n{text}" if text else header


def parse_date(value: str) -> datetime:
    """ГГГГ-ММ-ДД или ГГГГ-ММ-ДДTЧЧ:ММ в локальном времени."""
    return datetime.fromisoformat(value).astimezone()
