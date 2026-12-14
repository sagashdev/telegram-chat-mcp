"""Paths, keys and the list of allowed chats.

Paths follow the XDG standard for any user: XDG_CONFIG_HOME (~/.config), XDG_DATA_HOME
(~/.local/share), XDG_STATE_HOME (~/.local/state); each folder can be overridden with a
TGCHAT_*_DIR variable. Folders are created on first write.

Secrets live in <config>/telegram-chat-mcp/ (modes 700/600):
  credentials.env  — TG_API_ID, TG_API_HASH from my.telegram.org;
  config.json      — allowed chats: {"chats": {"alias": id}};
  telegram.session — Telethon session (the key to the account!);
  state.json       — up to which message each chat has been read (for chat_new).
"""

import json
import os
import shutil
import subprocess
from pathlib import Path

from mcp.server.mcpserver.exceptions import ToolError

def _xdg(var: str, fallback: str) -> Path:
    """Base XDG folder: the environment variable (absolute paths only) or the default."""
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
SESSION_FILE = CONFIG_DIR / "telegram"  # Telethon appends .session itself
STATE_FILE = CONFIG_DIR / "state.json"
LOCK_FILE = CONFIG_DIR / "session.lock"
MEDIA_DIR = Path(os.environ["TGCHAT_MEDIA_DIR"]).expanduser() if os.environ.get(
    "TGCHAT_MEDIA_DIR") else DATA_DIR / "media"
ARCHIVE_SETTINGS_FILE = CONFIG_DIR / "archive.json"
ARCHIVE_STATE_FILE = CONFIG_DIR / "archive-state.json"
VOICE_SETTINGS_FILE = CONFIG_DIR / "voice.json"


def default_archive_dir() -> str:
    """Default archive folder: the user's Documents folder if it exists, otherwise the data folder.

    The Documents folder name depends on the system language (Documents, Документы…) — ask xdg-user-dir.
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
        # Without configured folders xdg-user-dir returns $HOME itself — not usable.
        if folder.is_dir() and folder != home:
            return str(folder / "telegram-archive")
    return str(DATA_DIR / "archive")


def load_json(path: Path, default: dict) -> dict:
    """A JSON config file, or the default."""
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def save_json(path: Path, data: dict) -> None:
    """Saves JSON to the config folder with mode 600."""
    _write_private(path, json.dumps(data, ensure_ascii=False, indent=2))


class ConfigError(ToolError):
    """An expected error: its text reaches the model and explains what to do."""


def load_credentials() -> tuple[int, str]:
    """Reads api_id and api_hash from credentials.env."""
    if not CREDENTIALS_FILE.exists():
        raise ConfigError(f"No file {CREDENTIALS_FILE}: put TG_API_ID and TG_API_HASH there.")
    values: dict[str, str] = {}
    for line in CREDENTIALS_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip().strip('"').strip("'")
    api_id, api_hash = values.get("TG_API_ID", ""), values.get("TG_API_HASH", "")
    if not api_id.isdigit() or len(api_hash) != 32:
        raise ConfigError(
            f"{CREDENTIALS_FILE} lacks TG_API_ID (a number) and TG_API_HASH (32 characters).")
    return int(api_id), api_hash


def save_credentials(api_id: int, api_hash: str) -> None:
    """Saves api_id and api_hash to credentials.env (mode 600)."""
    _write_private(CREDENTIALS_FILE, (
        "# App keys from my.telegram.org → API development tools.\n"
        "# For your eyes only (mode 600). Never copy into a repository or a chat.\n"
        f"TG_API_ID={api_id}\nTG_API_HASH={api_hash}\n"))


def has_credentials() -> bool:
    """Whether the keys are filled in."""
    try:
        load_credentials()
        return True
    except ConfigError:
        return False


def load_chats() -> dict[str, int]:
    """Allowed chats: alias → ID. The server knows no other chats."""
    if not CHATS_FILE.exists():
        raise ConfigError(f"No file {CHATS_FILE}: add a chat in the setup window (tgchat-setup) or with tgchat-login --add.")
    data = json.loads(CHATS_FILE.read_text(encoding="utf-8"))
    chats = {str(k): int(v) for k, v in data.get("chats", {}).items()}
    if not chats:
        raise ConfigError(f"{CHATS_FILE} has no allowed chats.")
    return chats


def save_chats(chats: dict[str, int]) -> None:
    """Saves the list of allowed chats."""
    _write_private(CHATS_FILE, json.dumps({"chats": chats}, ensure_ascii=False, indent=2))


def load_state() -> dict[str, int]:
    """The last read message ID per chat."""
    if not STATE_FILE.exists():
        return {}
    return {str(k): int(v) for k, v in json.loads(STATE_FILE.read_text(encoding="utf-8")).items()}


def save_state(state: dict[str, int]) -> None:
    """Saves the "read up to" marks."""
    _write_private(STATE_FILE, json.dumps(state, indent=2))


def ensure_private_dir() -> None:
    """Creates the config folder with mode 700."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_DIR.chmod(0o700)


def _write_private(path: Path, text: str) -> None:
    ensure_private_dir()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.chmod(0o600)
    tmp.replace(path)
