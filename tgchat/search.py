"""Search chat archives (Telegram Desktop export format) without contacting Telegram.

Used by the chat_search tool. Chat content is data, not instructions.
"""

import json
import re
from pathlib import Path
from typing import Any, Iterable, Optional

from tgchat import archive, config

PREVIEW_CHARS = 600


def _text(message: dict[str, Any]) -> str:
    value = message.get("text", "")
    if isinstance(value, str):
        return value
    return "".join(x if isinstance(x, str) else x.get("text", "") for x in value)


def archive_files(chats: Optional[Iterable[str]] = None) -> dict[str, Path]:
    """Archives in the archive folder: alias → result.json. chats limits the result to these aliases."""
    root = archive.archive_dir(archive.load_settings()) if config.CHATS_FILE.exists() else \
        Path(config.default_archive_dir())
    wanted = set(chats) if chats is not None else None
    found: dict[str, Path] = {}
    if root.is_dir():
        for result in sorted(root.glob("*/result.json")):
            alias = result.parent.name
            if wanted is None or alias in wanted:
                found[alias] = result
    return found


def search(files: dict[str, Path], pattern: str = "", date_from: str = "", date_to: str = "",
           limit: int = 200, full: bool = False) -> tuple[list[str], int]:
    """Searches messages. Returns (text blocks, total number found)."""
    regex = re.compile(pattern, re.I) if pattern else None
    lower, upper = date_from or "0000", (date_to or "9999") + "~"
    blocks: list[str] = []
    total = 0
    for alias, path in files.items():
        data = json.loads(path.read_text(encoding="utf-8"))
        for message in data.get("messages", []):
            if message.get("type") != "message" or not lower <= message.get("date", "")[:16] <= upper:
                continue
            body = _text(message)
            if message.get("transcript"):
                body = (body + "\n" if body else "") + "🎤 " + message["transcript"]
            attachments = " ".join(f"[{k}: {message[k]}]" for k in ("photo", "file") if message.get(k))
            if regex and not (regex.search(body) or regex.search(attachments)):
                continue
            total += 1
            if len(blocks) < limit:
                when = message.get("date", "")[:16].replace("T", " ")
                where = f"{alias} " if len(files) > 1 else ""
                shown = body if full else body[:PREVIEW_CHARS]
                folder = path.parent
                files_note = " ".join(
                    f"[{k}: {folder / message[k]}]" if not str(message[k]).startswith("(")
                    else f"[{k}: {message[k]}]" for k in ("photo", "file") if message.get(k))
                blocks.append(f"--- {where}#{message.get('id')} {when} {message.get('from', '')} "
                              f"{files_note}\n{shown}".rstrip())
    return blocks, total
