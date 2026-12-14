"""Archive of allowed chats: appended with new messages, runs on a schedule.

  tgchat-archive          — update the archive of every chat with archiving enabled
  tgchat-archive <alias>  — only this chat

The format is the Telegram Desktop export (result.json + photos/, files/, voice_messages/,
video_files/), so tgchat-search and the chat_search tool can read it.

Where things live (paths — see config.py, XDG standard):
  <config>/archive.json        — settings (folder, schedule, retention, chats)
  <config>/archive-state.json  — result of the last run
  <archive folder>/<alias>/    — result.json and attachments; default folder is Documents/telegram-archive
  <state>/archive.log          — log of scheduled runs
"""

import argparse
import asyncio
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

from telethon import TelegramClient
from telethon.tl.custom.message import Message

from tgchat import __version__
from tgchat import client as tg
from tgchat import config, speech

log = logging.getLogger(__name__)

MEDIA_NONE, MEDIA_PHOTOS, MEDIA_ALL = "none", "photos", "all"
DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
UNIT = "tgchat-archive"
LOCK_WAIT_SECONDS = 120
SAVE_EVERY_MESSAGES = 300     # save result.json along the way — an interrupted run loses nothing
SAVE_EVERY_SECONDS = 60
PROGRESS_EVERY_SECONDS = 0.5

# Progress: {"chat", "index", "count", "processed", "expected", "files", "bytes", "voices", "stage"};
# stage: start → voice (transcribing previously saved voice messages) → chat → chat-done.
Progress = Callable[[dict[str, Any]], None]

DEFAULT_CHAT = {"enabled": True, "media": MEDIA_PHOTOS, "maxFileMb": 20}


# --- settings ---

def load_settings() -> dict[str, Any]:
    """Archive settings; chats are the allowed ones (config.json), new ones get defaults."""
    data = config.load_json(config.ARCHIVE_SETTINGS_FILE, {})
    allowed = config.load_chats() if config.CHATS_FILE.exists() else {}
    stored = data.get("chats", {})
    return {
        "dir": data.get("dir") or config.default_archive_dir(),
        "schedule": {
            "enabled": bool(data.get("schedule", {}).get("enabled", False)),
            "days": [d for d in data.get("schedule", {}).get("days", list(DAYS)) if d in DAYS],
            "times": data.get("schedule", {}).get("times", ["21:00"]),
        },
        "retentionDays": int(data.get("retentionDays", 0)),
        "chats": {alias: {**DEFAULT_CHAT, **stored.get(alias, {})} for alias in allowed},
    }


def save_settings(new: dict[str, Any]) -> dict[str, Any]:
    """Validates and saves settings, recreates the systemd timer."""
    directory = str(new.get("dir", "")).strip() or config.default_archive_dir()
    if not (directory.startswith("/") or directory.startswith("~")):
        raise config.ConfigError("The archive folder must be a full path: /… or ~/…")
    schedule = new.get("schedule", {})
    days = [d for d in schedule.get("days", []) if d in DAYS]
    times = [_check_time(t) for t in schedule.get("times", []) if str(t).strip()]
    enabled = bool(schedule.get("enabled", False))
    if enabled and (not days or not times):
        raise config.ConfigError("For a schedule, pick at least one day and one time.")
    retention = int(new.get("retentionDays", 0))
    if retention < 0:
        raise config.ConfigError("Retention cannot be negative.")
    allowed = config.load_chats()
    chats: dict[str, Any] = {}
    for alias, item in (new.get("chats") or {}).items():
        if alias not in allowed:
            continue
        media = item.get("media", MEDIA_PHOTOS)
        if media not in (MEDIA_NONE, MEDIA_PHOTOS, MEDIA_ALL):
            raise config.ConfigError(f"Chat \"{alias}\": unknown attachment mode.")
        chats[alias] = {"enabled": bool(item.get("enabled", True)), "media": media,
                        "maxFileMb": max(1, min(int(item.get("maxFileMb", 20)), 2000))}
    data = {"dir": directory, "schedule": {"enabled": enabled, "days": days, "times": times},
            "retentionDays": retention, "chats": chats}
    config.save_json(config.ARCHIVE_SETTINGS_FILE, data)
    install_timer(data)
    return load_settings()


def _check_time(value: Any) -> str:
    text = str(value).strip()
    try:
        parsed = datetime.strptime(text, "%H:%M")
    except ValueError as exc:
        raise config.ConfigError(f"Time \"{text}\" must be HH:MM.") from exc
    return parsed.strftime("%H:%M")


def archive_dir(settings: dict[str, Any]) -> Path:
    return Path(settings["dir"]).expanduser()


# --- archiving ---

def _sender_name(message: Message, me_name: str, me_id: int) -> str:
    if message.sender_id == me_id:
        return me_name
    sender = message.sender
    if sender is None:
        return "?"
    first = getattr(sender, "first_name", None) or getattr(sender, "title", None) or ""
    last = getattr(sender, "last_name", None) or ""
    return (first + " " + last).strip() or "?"


def _media_kind(message: Message) -> tuple[str, str]:
    """(folder, media_type as in the Desktop export)."""
    if message.photo:
        return "photos", ""
    if message.voice:
        return "voice_messages", "voice_message"
    if message.video_note:
        return "round_video_messages", "video_message"
    if message.audio:
        return "files", "audio_file"
    if message.video:
        return "video_files", "video_file"
    if message.sticker:
        return "stickers", "sticker"
    return "files", ""


async def _transcribe_into(record: dict[str, Any], message: Message, file: Optional[Path],
                           transcriber: Optional["speech.Transcriber"]) -> bool:
    """Voice transcript into record["transcript"]. A file not kept in the archive is downloaded to
    a temporary file and deleted. Errors do not stop archiving: the next run retries."""
    if transcriber is None or not speech.is_transcribable(message):
        return False
    temp: Optional[Path] = None
    try:
        if file is None or not file.exists():
            with tempfile.NamedTemporaryFile(prefix="tgchat-voice-", delete=False) as handle:
                temp = Path(handle.name)
            if not await message.download_media(file=str(temp)):
                return False
            file = temp
        record["transcript"] = await asyncio.to_thread(transcriber.transcribe, file)
        return True
    except speech.SpeechError as exc:
        log.warning("%s", exc)
        return False
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


async def _to_record(message: Message, chat_dir: Path, chat_cfg: dict[str, Any],
                     me_name: str, me_id: int,
                     transcriber: Optional["speech.Transcriber"] = None) -> tuple[dict[str, Any], int]:
    """Message → (record in Telegram Desktop export format, bytes downloaded)."""
    local = message.date.astimezone()
    record: dict[str, Any] = {
        "id": message.id,
        "type": "message",
        "date": local.strftime("%Y-%m-%dT%H:%M:%S"),
        "date_unixtime": str(int(message.date.timestamp())),
        "from": _sender_name(message, me_name, me_id),
        "from_id": f"user{message.sender_id}" if message.sender_id else "",
        "text": message.message or "",
    }
    if message.edit_date:
        record["edited"] = message.edit_date.astimezone().strftime("%Y-%m-%dT%H:%M:%S")
    if message.reply_to and message.reply_to.reply_to_msg_id:
        record["reply_to_message_id"] = message.reply_to.reply_to_msg_id
    if message.fwd_from:
        record["forwarded_from"] = getattr(message.fwd_from, "from_name", None) or "forwarded"
    # Nothing to download: a link (including one without a built preview), location, contact, poll.
    if not message.media or message.web_preview or message.file is None:
        return record, 0

    folder, media_type = _media_kind(message)
    if media_type:
        record["media_type"] = media_type
    key = "photo" if message.photo else "file"
    size = message.file.size if message.file and message.file.size else 0
    if message.file and message.file.name:
        record["file_name"] = message.file.name
    want = (chat_cfg["media"] == MEDIA_ALL
            or (chat_cfg["media"] == MEDIA_PHOTOS and message.photo))
    too_big = size > chat_cfg["maxFileMb"] * 1024 * 1024
    if not want or too_big:
        record[key] = "(not downloaded: " + ("over the size limit" if want else "off in settings") + ")"
        await _transcribe_into(record, message, None, transcriber)
        return record, 0
    ext = message.file.ext if message.file and message.file.ext else ""
    name = f"{message.id}{ext}" if message.photo or not (message.file and message.file.name) \
        else f"{message.id}_{message.file.name}"
    target = chat_dir / folder / name
    downloaded = 0
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        # Download to a temporary file first: an interrupted download leaves no broken file behind.
        partial = target.with_name(target.name + ".part")
        saved = await message.download_media(file=str(partial))
        if not saved or not partial.exists():
            record[key] = "(not downloaded: Telegram returned no file)"
            return record, 0
        partial.replace(target)
        downloaded = target.stat().st_size
    record[key] = f"{folder}/{name}"
    if size:
        record["file_size" if key == "file" else "photo_file_size"] = size
    await _transcribe_into(record, message, target, transcriber)
    return record, downloaded


def _apply_retention(messages: list[dict[str, Any]], chat_dir: Path, days: int) -> int:
    """Deletes messages older than the retention period and their files. Returns how many."""
    if days <= 0:
        return 0
    border = time.time() - days * 86400
    keep, removed = [], 0
    for record in messages:
        if int(record.get("date_unixtime", "0")) < border:
            removed += 1
            for key in ("photo", "file"):
                path = record.get(key, "")
                if path and not path.startswith("("):
                    (chat_dir / path).unlink(missing_ok=True)
        else:
            keep.append(record)
    messages[:] = keep
    return removed


def _save(result_file: Path, header: dict[str, Any], messages: list[dict[str, Any]]) -> None:
    """Writes result.json atomically."""
    tmp = result_file.with_suffix(".tmp")
    tmp.write_text(json.dumps({**header, "messages": messages}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    tmp.replace(result_file)


TRANSCRIBABLE_TYPES = ("voice_message", "video_message", "audio_file")


async def _backfill_transcripts(messages: list[dict[str, Any]], chat_dir: Path,
                                transcriber: "speech.Transcriber", state: dict[str, Any],
                                progress: Progress) -> int:
    """Transcribes voice messages saved earlier without a transcript (the file is already archived)."""
    todo = [m for m in messages if m.get("media_type") in TRANSCRIBABLE_TYPES and "transcript" not in m
            and isinstance(m.get("file"), str) and (chat_dir / m["file"]).exists()]
    if not todo:
        return 0
    state.update(stage="voice", processed=0, expected=len(todo))
    done = 0
    for number, message in enumerate(todo, start=1):
        try:
            message["transcript"] = await asyncio.to_thread(transcriber.transcribe, chat_dir / message["file"])
            done += 1
            state["voices"] += 1
        except speech.SpeechError as exc:
            log.warning("%s", exc)
        state["processed"] = number
        progress(dict(state))
    return done


async def archive_chat(client: TelegramClient, alias: str, chat_id: int, settings: dict[str, Any],
                       progress: Progress, index: int = 1, count: int = 1,
                       transcriber: Optional["speech.Transcriber"] = None) -> dict[str, Any]:
    """Appends messages newer than the last saved one to the chat archive.

    result.json is saved along the way: an interrupted run resumes from the last saved message.
    """
    chat_cfg = settings["chats"][alias]
    chat_dir = archive_dir(settings) / alias
    chat_dir.mkdir(parents=True, exist_ok=True)
    result_file = chat_dir / "result.json"
    data = json.loads(result_file.read_text(encoding="utf-8")) if result_file.exists() else {}
    messages: list[dict[str, Any]] = data.get("messages", [])
    last_id = max((m["id"] for m in messages), default=0)

    try:
        entity = await client.get_entity(chat_id)
    except ValueError:
        await client.get_dialogs(limit=None)
        entity = await client.get_entity(chat_id)
    me = await client.get_me()
    me_name = " ".join(x for x in (me.first_name, me.last_name) if x) or "me"
    name = getattr(entity, "title", None) or " ".join(
        x for x in (getattr(entity, "first_name", None), getattr(entity, "last_name", None)) if x)

    header = {"name": name or alias, "id": chat_id,
              "type": "personal_chat" if getattr(entity, "first_name", None) is not None else "group"}

    # How much to expect: Telegram reports the chat's message count; minus saved ones — approximate.
    try:
        in_chat = (await client.get_messages(entity, limit=0)).total or 0
        expected: Optional[int] = max(in_chat - len(messages), 0)
    except Exception:  # noqa: BLE001 — without an estimate the bar is indeterminate
        expected = None
    state = {"chat": alias, "index": index, "count": count, "processed": 0, "expected": expected,
             "files": 0, "bytes": 0, "voices": 0, "stage": "chat"}
    backfilled = 0
    if transcriber is not None:
        backfilled = await _backfill_transcripts(messages, chat_dir, transcriber, state, progress)
        if backfilled:
            _save(result_file, header, messages)
        state.update(stage="chat", processed=0, expected=expected)
    progress(dict(state))

    added = 0
    last_save = last_progress = time.monotonic()
    since_save = 0
    try:
        async for message in client.iter_messages(entity, min_id=last_id, reverse=True):
            state["processed"] += 1
            if message.action is None:  # service messages (calls, pins) are not saved
                record, downloaded = await _to_record(message, chat_dir, chat_cfg, me_name, me.id,
                                                      transcriber)
                if "transcript" in record:
                    state["voices"] += 1
                messages.append(record)
                added += 1
                since_save += 1
                if downloaded:
                    state["files"] += 1
                    state["bytes"] += downloaded
            now = time.monotonic()
            if now - last_progress >= PROGRESS_EVERY_SECONDS:
                progress(dict(state))
                last_progress = now
            if since_save >= SAVE_EVERY_MESSAGES or (
                    since_save and now - last_save >= SAVE_EVERY_SECONDS):
                _save(result_file, header, messages)
                since_save, last_save = 0, now
    finally:
        # Lost connection, error, stop — save everything received so far.
        if since_save:
            _save(result_file, header, messages)
    removed = _apply_retention(messages, chat_dir, settings["retentionDays"])
    _save(result_file, header, messages)
    progress({**state, "stage": "chat-done"})
    return {"added": added, "removed": removed, "total": len(messages),
            "files": state["files"], "bytes": state["bytes"], "transcribed": state["voices"]}


async def run_archive(client: TelegramClient, only: Optional[list[str]],
                      progress: Progress) -> dict[str, Any]:
    """Archives enabled chats (or the given ones). One chat failing does not stop the others."""
    settings = load_settings()
    allowed = config.load_chats()
    targets = [a for a, c in settings["chats"].items()
               if (only and a in only) or (not only and c["enabled"])]
    report: dict[str, Any] = {"startedAt": datetime.now().astimezone().isoformat(timespec="seconds"),
                              "chats": {}}
    # Voice transcription — if enabled on the Voice tab; one model for the whole run.
    transcriber = speech.Transcriber() if speech.is_enabled() else None
    for number, alias in enumerate(targets, start=1):
        progress({"chat": alias, "index": number, "count": len(targets), "processed": 0,
                  "expected": None, "files": 0, "bytes": 0, "voices": 0, "stage": "start"})
        try:
            report["chats"][alias] = await archive_chat(client, alias, allowed[alias], settings,
                                                        progress, number, len(targets), transcriber)
        except Exception as exc:  # noqa: BLE001 — into the report, move on to the next chat
            report["chats"][alias] = {"error": f"{type(exc).__name__}: {exc}"}
    report["finishedAt"] = datetime.now().astimezone().isoformat(timespec="seconds")
    config.save_json(config.ARCHIVE_STATE_FILE, report)
    return report


# --- schedule (systemd --user) ---

def _units_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME", "~/.config")).expanduser() / "systemd" / "user"


def _systemctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                          timeout=30, check=False)


def install_timer(data: dict[str, Any]) -> None:
    """Writes service/timer units for the schedule and enables them; without a schedule disables the timer."""
    if not shutil.which("systemctl"):
        if data["schedule"]["enabled"]:
            raise config.ConfigError("systemctl not found — no schedule available, manual runs only.")
        return
    units = _units_dir()
    timer_file = units / f"{UNIT}.timer"
    if not data["schedule"]["enabled"]:
        if timer_file.exists():
            _systemctl("disable", "--now", f"{UNIT}.timer")
            timer_file.unlink()
            (units / f"{UNIT}.service").unlink(missing_ok=True)
            _systemctl("daemon-reload")
        return
    units.mkdir(parents=True, exist_ok=True)
    exe = Path(sys.executable).parent / "tgchat-archive"
    env = "".join(f"Environment={k}={os.environ[k]}\n" for k in ("TGCHAT_CONFIG_DIR",)
                  if k in os.environ)
    (units / f"{UNIT}.service").write_text(
        "[Unit]\nDescription=Telegram chat archive (telegram-chat-mcp)\n"
        "After=network-online.target\n\n"
        f"[Service]\nType=oneshot\nExecStart={exe} --log\n{env}", encoding="utf-8")
    days = ",".join(data["schedule"]["days"])
    calendars = "".join(f"OnCalendar={days} *-*-* {t}:00\n" for t in data["schedule"]["times"])
    timer_file.write_text(
        "[Unit]\nDescription=Telegram chat archive schedule\n\n"
        f"[Timer]\n{calendars}Persistent=true\n\n[Install]\nWantedBy=timers.target\n",
        encoding="utf-8")
    _systemctl("daemon-reload")
    run = _systemctl("enable", "--now", f"{UNIT}.timer")
    if run.returncode != 0:
        raise config.ConfigError(f"Could not enable the timer: {run.stderr.strip()}")
    _systemctl("restart", f"{UNIT}.timer")


def timer_status() -> dict[str, Any]:
    """Whether the timer is enabled and when the next run is."""
    if not shutil.which("systemctl"):
        return {"available": False, "active": False, "next": ""}
    run = _systemctl("show", f"{UNIT}.timer", "-p", "ActiveState", "-p", "NextElapseUSecRealtime")
    props = dict(line.split("=", 1) for line in run.stdout.splitlines() if "=" in line)
    return {"available": True, "active": props.get("ActiveState") == "active",
            "next": props.get("NextElapseUSecRealtime", "")}


def last_report() -> dict[str, Any]:
    return config.load_json(config.ARCHIVE_STATE_FILE, {})


# --- command line ---

def _log(line: str, to_file: bool) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} {line}", flush=True)
    if to_file:
        config.LOG_DIR.mkdir(parents=True, exist_ok=True)
        log_file = config.LOG_DIR / "archive.log"
        with open(log_file, "a", encoding="utf-8") as handle:
            handle.write(f"{stamp} {line}\n")


async def _main_async(only: list[str], to_file: bool) -> int:
    old_wait = tg.LOCK_WAIT_SECONDS
    tg.LOCK_WAIT_SECONDS = LOCK_WAIT_SECONDS
    try:
        tg.acquire_session_lock()
    finally:
        tg.LOCK_WAIT_SECONDS = old_wait
    client = tg.make_client()
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise config.ConfigError("Not logged in to Telegram: run tgchat-setup.")
        logged: dict[str, int] = {}

        def progress(p: dict[str, Any]) -> None:
            if p["stage"] == "start":
                _log(f"{p['chat']}: starting ({p['index']} of {p['count']})", to_file)
            elif p["stage"] == "voice" and p["processed"] == 1:
                _log(f"{p['chat']}: transcribing previously saved voice messages: {p['expected']}", to_file)
            elif p["stage"] == "chat" and p["processed"] - logged.get(p["chat"], 0) >= 500:
                logged[p["chat"]] = p["processed"]
                _log(f"{p['chat']}: {p['processed']} messages, {p['files']} files", to_file)

        report = await run_archive(client, only or None, progress)
    finally:
        if client.is_connected():
            await client.disconnect()
        tg.protect_session_file()
        tg.release_session_lock()
    failed = 0
    for alias, item in report["chats"].items():
        if "error" in item:
            failed += 1
            _log(f"{alias}: ERROR {item['error']}", to_file)
        else:
            voices = f", voice messages transcribed {item['transcribed']}" if item.get("transcribed") else ""
            _log(f"{alias}: +{item['added']}, removed by retention {item['removed']}, "
                 f"total {item['total']}{voices}", to_file)
    if not report["chats"]:
        _log("no chats with archiving enabled", to_file)
    return 1 if failed else 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="tgchat-archive", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("chats", nargs="*", help="chat aliases (default — all enabled)")
    parser.add_argument("--log", action="store_true", help="write the log to archive.log")
    args = parser.parse_args()
    try:
        sys.exit(asyncio.run(_main_async(args.chats, args.log)))
    except config.ConfigError as exc:
        _log(f"ERROR {exc}", args.log)
        sys.exit(2)


if __name__ == "__main__":
    main()
