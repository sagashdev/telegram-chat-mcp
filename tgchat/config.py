"""Пути, ключи и список разрешённых чатов.

Пути — по стандарту XDG, у любого пользователя: XDG_CONFIG_HOME (~/.config), XDG_DATA_HOME
(~/.local/share), XDG_STATE_HOME (~/.local/state); каждую папку можно переопределить переменной
TGCHAT_*_DIR. Папки создаются при первой записи.

Секретное лежит в <конфиг>/telegram-chat-mcp/ (права 700/600):
  credentials.env  — TG_API_ID, TG_API_HASH с my.telegram.org;
  config.json      — разрешённые чаты: {"chats": {"псевдоним": id}};
  telegram.session — сессия Telethon (ключ от аккаунта!);
  state.json       — до какого сообщения уже прочитано (для chat_new).
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

def _xdg(var: str, fallback: str) -> Path:
    """Базовая папка XDG: переменная окружения (только абсолютный путь) или значение по умолчанию."""
    value = os.environ.get(var, "")
    return Path(value) if value and Path(value).is_absolute() else Path(fallback).expanduser()


def _dir(override_var: str, base: Path) -> Path:
    value = os.environ.get(override_var, "")
    return Path(value).expanduser() if value else base / "telegram-chat-mcp"


CONFIG_DIR = _dir("TGCHAT_CONFIG_DIR", _xdg("XDG_CONFIG_HOME", "~/.config"))
DATA_DIR = _dir("TGCHAT_DATA_DIR", _xdg("XDG_DATA_HOME", "~/.local/share"))
LOG_DIR = _dir("TGCHAT_LOG_DIR", _xdg("XDG_STATE_HOME", "~/.local/state"))
CREDENTIALS_FILE = CONFIG_DIR / "credentials.env"
CHATS_FILE = CONFIG_DIR / "config.json"
SESSION_FILE = CONFIG_DIR / "telegram"  # Telethon сам добавит .session
STATE_FILE = CONFIG_DIR / "state.json"
LOCK_FILE = CONFIG_DIR / "session.lock"
MEDIA_DIR = Path(os.environ["TGCHAT_MEDIA_DIR"]).expanduser() if os.environ.get(
    "TGCHAT_MEDIA_DIR") else DATA_DIR / "media"
ARCHIVE_SETTINGS_FILE = CONFIG_DIR / "archive.json"
ARCHIVE_STATE_FILE = CONFIG_DIR / "archive-state.json"
VOICE_SETTINGS_FILE = CONFIG_DIR / "voice.json"


def default_archive_dir() -> str:
    """Папка архива по умолчанию: «Документы» пользователя, если есть, иначе папка данных.

    Имя «Документов» зависит от языка системы (Documents, Документы…) — берём у xdg-user-dir.
    """
    documents = ""
    if shutil.which("xdg-user-dir"):
        try:
            documents = subprocess.run(["xdg-user-dir", "DOCUMENTS"], capture_output=True,
                                       text=True, timeout=5, check=False).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            documents = ""
    home = Path.home()
    candidates = [Path(documents)] if documents else []
    candidates.append(home / "Documents")
    for folder in candidates:
        # xdg-user-dir без настроенных папок возвращает сам $HOME — такой ответ не годится.
        if folder.is_dir() and folder != home:
            return str(folder / "telegram-archive")
    return str(DATA_DIR / "archive")


def load_json(path: Path, default: dict) -> dict:
    """JSON-файл конфига или значение по умолчанию."""
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    """Сохраняет JSON в папку конфига с правами 600."""
    _write_private(path, json.dumps(data, ensure_ascii=False, indent=2))


class ConfigError(ToolError):
    """Ожидаемая ошибка: её текст доходит до модели и объясняет, что сделать."""


def load_credentials() -> tuple[int, str]:
    """Читает api_id и api_hash из credentials.env."""
    if not CREDENTIALS_FILE.exists():
        raise ConfigError(f"Нет файла {CREDENTIALS_FILE}: положите туда TG_API_ID и TG_API_HASH.")
    values: dict[str, str] = {}
    for line in CREDENTIALS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    api_id, api_hash = values.get("TG_API_ID", ""), values.get("TG_API_HASH", "")
    if not api_id.isdigit() or len(api_hash) != 32:
        raise ConfigError(
            f"В {CREDENTIALS_FILE} не заполнены TG_API_ID (число) и TG_API_HASH (32 символа).")
    return int(api_id), api_hash


def save_credentials(api_id: int, api_hash: str) -> None:
    """Сохраняет api_id и api_hash в credentials.env (права 600)."""
    _write_private(CREDENTIALS_FILE, (
        "# Ключи приложения с my.telegram.org → API development tools.\n"
        "# Файл только для вас (права 600). В репозиторий и в чат не копировать.\n"
        f"TG_API_ID={api_id}\nTG_API_HASH={api_hash}\n"))


def has_credentials() -> bool:
    """Заполнены ли ключи."""
    try:
        load_credentials()
        return True
    except ConfigError:
        return False


def load_chats() -> dict[str, int]:
    """Разрешённые чаты: псевдоним → ID. Других чатов сервер не знает."""
    if not CHATS_FILE.exists():
        raise ConfigError(f"Нет файла {CHATS_FILE}: добавьте чат командой tgchat-login --add.")
    data = json.loads(CHATS_FILE.read_text(encoding="utf-8"))
    chats = {str(k): int(v) for k, v in data.get("chats", {}).items()}
    if not chats:
        raise ConfigError(f"В {CHATS_FILE} нет ни одного разрешённого чата.")
    return chats


def save_chats(chats: dict[str, int]) -> None:
    """Сохраняет список разрешённых чатов."""
    _write_private(CHATS_FILE, json.dumps({"chats": chats}, ensure_ascii=False, indent=2))


def load_state() -> dict[str, int]:
    """Последний прочитанный ID сообщения по каждому чату."""
    if not STATE_FILE.exists():
        return {}
    return {str(k): int(v) for k, v in json.loads(STATE_FILE.read_text(encoding="utf-8")).items()}


def save_state(state: dict[str, int]) -> None:
    """Сохраняет отметки «прочитано до»."""
    _write_private(STATE_FILE, json.dumps(state, indent=2))


def ensure_private_dir() -> None:
    """Создаёт папку конфига с правами 700."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_DIR.chmod(0o700)


def _write_private(path: Path, text: str) -> None:
    ensure_private_dir()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)
