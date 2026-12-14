"""Uninstall telegram-chat-mcp with every trace; the archive and the model only if you say so.

  tgchat-uninstall          — show the plan, ask, then remove
  tgchat-uninstall --yes    — no questions: the archive and the Whisper model are kept

The program itself (uv tool) is removed by uninstall.sh after this command: a program does not
remove itself while running.

Order matters: first read where the archive is and what is connected, then log out of Telegram
(needs the keys and the session), and only then delete the config folder.
"""

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

from tgchat import __version__, archive, config, speech, window
from tgchat import client as tg
from tgchat import setup_ui

RULE_PREFIX = f"mcp__{setup_ui.MCP_NAME}__"


def _size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file() and not f.is_symlink())


def _human(size: int) -> str:
    for unit, step in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if size >= step:
            return f"{size / step:.1f} {unit}".replace(".0 ", " ")
    return f"{size} B"


def _ask(question: str, default: bool) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    try:
        answer = input(f"{question} {hint} ").strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    return answer[0] in ("y", "д")


# --- steps ---

def remove_timer() -> str:
    units = archive._units_dir()
    timer = units / f"{archive.UNIT}.timer"
    service = units / f"{archive.UNIT}.service"
    if not timer.exists() and not service.exists():
        return "there was no archive timer"
    if shutil.which("systemctl"):
        archive._systemctl("disable", "--now", f"{archive.UNIT}.timer")
    timer.unlink(missing_ok=True)
    service.unlink(missing_ok=True)
    if shutil.which("systemctl"):
        archive._systemctl("daemon-reload")
    return "archive timer disabled and removed"


def _write_json_keep_mode(real: Path, data: dict[str, Any]) -> None:
    """Atomic write keeping the mode; symlinks to the file survive (we write to the real file)."""
    mode = real.stat().st_mode & 0o777
    tmp = real.with_name(real.name + ".tgchat.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.chmod(mode)
    tmp.replace(real)


def remove_from_claude() -> list[str]:
    done: list[str] = []
    claude = shutil.which("claude")
    for profile in setup_ui._claude_profiles():
        if not profile["connected"]:
            continue
        removed = False
        if claude:
            env = dict(os.environ)
            env.pop("CLAUDE_CONFIG_DIR", None)
            if profile["configDir"]:
                env["CLAUDE_CONFIG_DIR"] = profile["configDir"]
            run = subprocess.run([claude, "mcp", "remove", "--scope", "user", setup_ui.MCP_NAME],
                                 env=env, capture_output=True, text=True, timeout=60, check=False)
            removed = run.returncode == 0
        if not removed:  # no claude in PATH or it failed — edit .claude.json ourselves
            folder = Path(profile["configDir"]) if profile["configDir"] else None
            file = (folder / ".claude.json") if folder else Path.home() / ".claude.json"
            real = file.resolve()
            data = json.loads(real.read_text(encoding="utf-8"))
            (data.get("mcpServers") or {}).pop(setup_ui.MCP_NAME, None)
            _write_json_keep_mode(real, data)
        done.append(f"server removed from Claude profile \"{profile['label']}\"")

    home = Path.home()
    for group in setup_ui._settings_groups():
        real = Path(group["file"].replace("~", str(home), 1))
        if not real.is_file():
            continue
        data = json.loads(real.read_text(encoding="utf-8"))
        rules = (data.get("permissions") or {}).get("allow") or []
        kept = [r for r in rules if not str(r).startswith(RULE_PREFIX)]
        if len(kept) != len(rules):
            data["permissions"]["allow"] = kept
            _write_json_keep_mode(real, data)
            done.append(f"permissions removed from {group['file']} ({len(rules) - len(kept)})")
    return done or ["no server or permissions in Claude profiles"]


async def _log_out() -> str:
    if not config.has_credentials() or not Path(f"{config.SESSION_FILE}.session").exists():
        return "was not logged in to Telegram"
    tg.acquire_session_lock()
    client = tg.make_client()
    try:
        await client.connect()
        if await client.is_user_authorized():
            await client.log_out()  # the device disappears from Telegram's Devices
            return "logged out of Telegram — the device is removed from the list"
        return "the session was no longer valid"
    finally:
        if client.is_connected():
            await client.disconnect()
        tg.release_session_lock()


def log_out() -> str:
    try:
        return asyncio.run(_log_out())
    except Exception as exc:  # noqa: BLE001 — no network etc.: the session is deleted anyway
        return (f"could not log out of Telegram ({type(exc).__name__}) — the session file is deleted, "
                "but remove the \"telegram-chat-mcp\" device manually: Telegram → Settings → Devices")


def _whisper_repos() -> list[Path]:
    hub = Path(os.environ.get("HF_HUB_CACHE") or
               Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface") / "hub")
    return [hub / f"models--Systran--faster-whisper-{m}" for m in speech.MODELS
            if (hub / f"models--Systran--faster-whisper-{m}").is_dir()]


def _model_files(repo: Path) -> set[Path]:
    """The model's real files: in the Hugging Face cache these are symlinks to blobs (sometimes shared)."""
    return {Path(os.path.realpath(p)) for p in repo.rglob("*") if p.is_symlink() or p.is_file()}


def remove_models(repos: list[Path]) -> str:
    hub = repos[0].parent
    ours = set().union(*(_model_files(r) for r in repos))
    # A file another cached model also points to is left alone.
    others = set().union(*(_model_files(r) for r in hub.glob("models--*") if r not in repos))
    for path in ours - others:
        if path.is_file():
            path.unlink()
    for repo in repos:
        shutil.rmtree(repo, ignore_errors=True)
    return "Whisper models removed"


def remove_local_data(archive_path: Optional[Path], keep_archive: bool) -> list[str]:
    done: list[str] = []
    done.append(window.remove_shortcut())  # before deleting the config: it writes a marker there
    for folder in (config.CONFIG_DIR, config.LOG_DIR):
        if folder.exists():
            shutil.rmtree(folder)
            done.append(f"removed: {folder}")
    if config.DATA_DIR.exists():
        # The archive may live inside the data folder (when there is no Documents) — leave it.
        for item in config.DATA_DIR.iterdir():
            if keep_archive and archive_path and (item == archive_path or archive_path.is_relative_to(item)):
                continue
            shutil.rmtree(item) if item.is_dir() else item.unlink()
        if not any(config.DATA_DIR.iterdir()):
            config.DATA_DIR.rmdir()
        done.append(f"removed: {config.DATA_DIR} (attachments, window profile)")
    if config.MEDIA_DIR.exists() and not config.MEDIA_DIR.is_relative_to(config.DATA_DIR):
        shutil.rmtree(config.MEDIA_DIR)
    if not keep_archive and archive_path and archive_path.exists():
        shutil.rmtree(archive_path)
        done.append(f"chat archive removed: {archive_path}")
    return done


def _uv() -> Optional[str]:
    found = shutil.which("uv")
    if found:
        return found
    for candidate in (Path.home() / ".local/bin/uv", Path.home() / ".cargo/bin/uv"):
        if candidate.exists():
            return str(candidate)
    return None


def installed_as_tool() -> bool:
    """The program is installed with uv tool (install.sh), not a developer environment."""
    uv = _uv()
    if not uv:
        return False
    run = subprocess.run([uv, "tool", "dir"], capture_output=True, text=True, timeout=30, check=False)
    tools = Path(run.stdout.strip()) if run.returncode == 0 else None
    return bool(tools) and Path(sys.prefix).resolve().is_relative_to(tools.resolve())


def schedule_program_removal() -> str:
    """Removes the program itself after this process exits (for the button in the window)."""
    if not installed_as_tool():
        return (f"running from a developer environment ({sys.prefix}) — delete it yourself "
                "together with the project folder")
    subprocess.Popen(["sh", "-c", f'sleep 3; "{_uv()}" tool uninstall telegram-chat-mcp'],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return "the program will be removed in a few seconds, after the window closes"


def plan() -> dict[str, Any]:
    """What is on the computer: the archive and models — for the questions before uninstalling."""
    archive_path: Optional[Path] = None
    if config.ARCHIVE_SETTINGS_FILE.exists():
        archive_path = archive.archive_dir(archive.load_settings())
    elif Path(config.default_archive_dir()).exists():
        archive_path = Path(config.default_archive_dir())
    has_archive = bool(archive_path and archive_path.exists() and any(archive_path.iterdir()))
    repos = _whisper_repos()
    return {
        "archivePath": archive_path,
        "hasArchive": has_archive,
        "archiveSize": _human(_size(archive_path)) if has_archive else "",
        "models": repos,
        "modelsSize": _human(sum(_size(Path(p)) for r in repos for p in _model_files(r))) if repos else "",
        "modelsDir": str(repos[0].parent) if repos else "",
    }


def run(info: dict[str, Any], delete_archive: bool, delete_models: bool,
        log_out_step: Optional[Callable[[], str]] = None) -> tuple[list[str], bool]:
    """Runs the uninstall. Returns (report lines, whether anything failed). Steps are independent."""
    steps: list[tuple[str, Callable[[], Any]]] = [
        ("Archive timer", remove_timer),
        ("Claude Code", remove_from_claude),
        ("Telegram", log_out_step or log_out),
        ("Program files", lambda: remove_local_data(info["archivePath"], not delete_archive)),
    ]
    if delete_models and info["models"]:
        steps.append(("Whisper model", lambda: remove_models(info["models"])))
    lines: list[str] = []
    failed = False
    for title, step in steps:
        try:
            result = step()
            lines += [f"✓ {title}: {line}" for line in (result if isinstance(result, list) else [result])]
        except Exception as exc:  # noqa: BLE001 — the remaining steps still run
            failed = True
            lines.append(f"✗ {title}: {type(exc).__name__}: {exc}")
    if info["hasArchive"] and not delete_archive:
        lines.append(f"Chat archive kept: {info['archivePath']}")
    if info["models"] and not delete_models:
        lines.append(f"Whisper model kept: {info['modelsDir']} (shared Hugging Face cache)")
    return lines, failed


SUMMARY = ("the archive timer, the server and permissions in Claude Code profiles, the Telegram login "
           "(the device leaves the list), keys and settings, the menu shortcut, attachments, the window "
           "profile, the program itself")


def main() -> None:
    parser = argparse.ArgumentParser(prog="tgchat-uninstall", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--yes", action="store_true",
                        help="do not ask; the archive and the Whisper model are kept")
    args = parser.parse_args()

    if window.running_instance():
        sys.exit("The setup window is open — close it with \"Done\" and try again.")
    info = plan()
    print(f"Will be removed: {SUMMARY}.")
    if not args.yes and not _ask("Uninstall telegram-chat-mcp?", default=False):
        sys.exit("Cancelled, nothing removed.")
    delete_archive = False
    if info["hasArchive"] and not args.yes:
        delete_archive = _ask(f"Also delete the chat archive ({info['archivePath']}, {info['archiveSize']})? "
                              "It is a copy of your conversations with attachments; it cannot be restored.",
                              default=False)
    delete_models = False
    if info["models"] and not args.yes:
        delete_models = _ask(f"Delete the Whisper speech recognition model ({info['modelsSize']})? Other "
                             "programs using it will download it again on their next voice message.",
                             default=False)
    lines, failed = run(info, delete_archive, delete_models)
    print("\n".join(lines))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
