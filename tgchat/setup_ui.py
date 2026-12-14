"""Setup window: a local web page for keys, login, chats, archive and voice messages.

  tgchat-setup                    — open the setup window (already open — show it)
  tgchat-setup --browser          — in a regular browser tab instead of a separate window
  tgchat-setup --no-open          — only print the address
  tgchat-setup --install-shortcut — add "Telegram Chat MCP" to the application menu (Linux)
  tgchat-setup --remove-shortcut  — remove it from the menu
  tgchat-setup --uninstall        — open the window straight on the uninstall screen

Page security:
  - listens on 127.0.0.1 only, random port;
  - every API request needs the one-time token from the address (other sites and processes
    get nothing without it); the tab keeps the token in sessionStorage, so a reload keeps it;
  - the Host header is checked (DNS rebinding protection);
  - while the window is open, the Telegram session is locked for the MCP server; the program exits
    with the "Done" button or by itself a few minutes after the window closes (the window pings),
    but not while archiving or downloading the model.
"""

import argparse
import asyncio
import json
import secrets
import os
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from telethon import TelegramClient
from telethon.errors import (FloodWaitError, PasswordHashInvalidError, PhoneCodeExpiredError,
                             PhoneCodeInvalidError, PhoneNumberInvalidError, RPCError,
                             SessionPasswordNeededError)

from tgchat import __version__, archive, speech, window
from tgchat import client as tg
from tgchat import config

# The window pings every 20 s; longer silence means it is closed. With a margin, since browsers
# throttle background tab timers down to once a minute.
IDLE_TIMEOUT_SECONDS = 3 * 60
DIALOG_LIMIT = 300


class SetupError(Exception):
    """An error shown to the user as is."""


class SetupState:
    """The Telethon client lives in its own asyncio loop in a separate thread for the whole setup."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        self.client: Optional[TelegramClient] = None
        self.phone = ""
        self.phone_code_hash = ""
        self.last_activity = time.monotonic()
        self.stop = threading.Event()
        self.archive_task: Optional[asyncio.Task] = None
        self.archive_progress: dict[str, Any] = {}
        self.voice_download = speech.ModelDownload()
        self.uninstalled = False  # after uninstalling — exit once the window gets the reply

    def run(self, coro: Any, timeout: float = 90) -> Any:
        """Run a coroutine in the Telethon thread and wait for the result."""
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def get_client(self) -> TelegramClient:
        if self.client is None:
            self.client = tg.make_client()
        if not self.client.is_connected():
            await self.client.connect()
        return self.client

    async def drop_client(self) -> None:
        if self.client is not None and self.client.is_connected():
            await self.client.disconnect()
        self.client = None
        tg.protect_session_file()

    # --- steps ---

    async def status(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "credentials": config.has_credentials(),
            "authorized": False,
            "me": None,
            "chats": config.load_chats() if config.CHATS_FILE.exists() else {},
            "mcpCommand": _mcp_command(),
            "claudeProfiles": _claude_profiles(),
            "permissions": _settings_groups(),
            "archive": self.archive_info(),
            "version": __version__,
            "voice": speech.info(self.voice_download),
        }
        if result["credentials"]:
            client = await self.get_client()
            if await client.is_user_authorized():
                me = await client.get_me()
                result["authorized"] = True
                result["me"] = {
                    "name": " ".join(x for x in (me.first_name, me.last_name) if x),
                    "username": me.username or "",
                    "id": me.id,
                }
        return result

    async def save_credentials(self, api_id: str, api_hash: str) -> None:
        api_id, api_hash = api_id.strip(), api_hash.strip()
        if not api_id.isdigit():
            raise SetupError("api_id is a number.")
        if len(api_hash) != 32 or any(c not in "0123456789abcdef" for c in api_hash.lower()):
            raise SetupError("api_hash is 32 characters of 0–9 and a–f.")
        await self.drop_client()
        config.save_credentials(int(api_id), api_hash.lower())

    async def login_start(self, phone: str) -> None:
        phone = "".join(c for c in phone if c.isdigit() or c == "+")
        if len(phone) < 8:
            raise SetupError("Enter the full number with the country code, e.g. +44…")
        client = await self.get_client()
        sent = await client.send_code_request(phone)
        self.phone, self.phone_code_hash = phone, sent.phone_code_hash

    async def login_code(self, code: str) -> bool:
        """True — logged in; False — the cloud password is needed."""
        if not self.phone_code_hash:
            raise SetupError("Request the code first.")
        client = await self.get_client()
        try:
            await client.sign_in(self.phone, code.strip(), phone_code_hash=self.phone_code_hash)
        except SessionPasswordNeededError:
            return False
        await self._after_login(client)
        return True

    async def login_password(self, password: str) -> None:
        client = await self.get_client()
        await client.sign_in(password=password)
        await self._after_login(client)

    async def _after_login(self, client: TelegramClient) -> None:
        tg.protect_session_file()
        self.phone_code_hash = ""
        # Entity cache: later the MCP server finds chats by ID without extra requests.
        await client.get_dialogs(limit=None)

    async def dialogs(self, query: str) -> list[dict[str, Any]]:
        client = await self.get_client()
        needle = query.strip().lower()
        result: list[dict[str, Any]] = []
        async for dialog in client.iter_dialogs(limit=None if needle else DIALOG_LIMIT):
            if needle and needle not in (dialog.name or "").lower():
                continue
            kind = "private" if dialog.is_user else "group" if dialog.is_group else "channel"
            result.append({"id": dialog.id, "name": dialog.name or "unnamed", "kind": kind})
            if len(result) >= DIALOG_LIMIT:
                break
        return result

    async def save_chats(self, chats: dict[str, Any]) -> dict[str, int]:
        clean: dict[str, int] = {}
        for alias, chat_id in chats.items():
            alias = str(alias).strip()
            if not alias or not alias.replace("-", "").replace("_", "").isalnum():
                raise SetupError(f"Alias \"{alias}\": letters, digits, - and _ only.")
            clean[alias] = int(chat_id)
        config.save_chats(clean)
        return clean

    def archive_info(self) -> dict[str, Any]:
        settings = archive.load_settings() if config.CHATS_FILE.exists() else None
        return {
            "settings": settings,
            "path": str(archive.archive_dir(settings)) if settings else "",
            "timer": archive.timer_status(),
            "report": archive.last_report(),
            "running": self.archive_task is not None and not self.archive_task.done(),
            "progress": self.archive_progress,
        }

    async def archive_start(self, only: list[str]) -> None:
        """Starts archiving in the background on the setup window's client (we already hold the session)."""
        if self.archive_task is not None and not self.archive_task.done():
            raise SetupError("Archiving is already running.")
        client = await self.get_client()
        if not await client.is_user_authorized():
            raise SetupError("Log in to Telegram first.")

        def progress(item: dict[str, Any]) -> None:
            self.archive_progress = item
            self.last_activity = time.monotonic()

        async def job() -> None:
            try:
                await archive.run_archive(client, only or None, progress)
                self.archive_progress = {"stage": "done"}
            except Exception as exc:  # noqa: BLE001 — shown in the window
                self.archive_progress = {"stage": "error", "message": _friendly(exc)}

        self.archive_progress = {"stage": "start", "chat": "", "index": 0, "count": 0,
                                 "processed": 0, "expected": None, "files": 0, "bytes": 0}
        self.archive_task = asyncio.ensure_future(job())

    async def logout(self) -> None:
        client = await self.get_client()
        if await client.is_user_authorized():
            await client.log_out()
        await self.drop_client()

    def uninstall(self, delete_archive: bool, delete_models: bool) -> dict[str, Any]:
        """Uninstall from the window: same as tgchat-uninstall, but logging out uses our client
        (this process already holds the session lock). After the reply the window and program exit."""
        from tgchat import uninstall
        if self.archive_task is not None and not self.archive_task.done():
            raise SetupError("Archiving is running — wait for it to finish, then uninstall.")

        def log_out_step() -> str:
            if not config.has_credentials():
                return "was not logged in to Telegram"
            try:
                self.run(self.logout(), timeout=60)
                return "logged out of Telegram — the device is removed from the list"
            except Exception as exc:  # noqa: BLE001 — no network: the session is deleted anyway
                return (f"could not log out of Telegram ({_friendly(exc)}) — remove the \"telegram-chat-mcp\" "
                        "device manually: Telegram → Settings → Devices")

        lines, failed = uninstall.run(uninstall.plan(), delete_archive, delete_models, log_out_step)
        lines.append("✓ Program: " + uninstall.schedule_program_removal())
        self.uninstalled = True
        return {"lines": lines, "failed": failed}


def _mcp_command() -> str:
    """The command connecting this installation to Claude Code."""
    return f"claude mcp add --scope user {MCP_NAME} -- {_server_path()}"


def _venv_bin(name: str) -> str:
    return str(Path(sys.executable).parent / name)


MCP_NAME = "telegram-chat"


def _server_path() -> str:
    """Path to this installation's tgchat-mcp."""
    return shutil.which("tgchat-mcp") or _venv_bin("tgchat-mcp")


def _claude_profiles() -> list[dict[str, Any]]:
    """Claude Code profiles on this computer and whether the server is connected to them.

    The default profile — without CLAUDE_CONFIG_DIR, settings in ~/.claude.json.
    Extra ones — ~/.claude-<name>/ folders with their own .claude.json (run with CLAUDE_CONFIG_DIR).
    """
    home = Path.home()
    candidates: list[tuple[str, str, Optional[Path], Path]] = [
        ("default", "default (claude)", None, home / ".claude.json")]
    for folder in sorted(home.glob(".claude-*")):
        if (folder / ".claude.json").is_file():
            name = folder.name.removeprefix(".claude-")
            candidates.append((name, f"{name} (CLAUDE_CONFIG_DIR=~/{folder.name})", folder,
                               folder / ".claude.json"))
    result: list[dict[str, Any]] = []
    for key, label, config_dir, config_file in candidates:
        if not config_file.is_file():
            continue
        try:
            servers = json.loads(config_file.read_text(encoding="utf-8")).get("mcpServers") or {}
        except (OSError, ValueError):
            servers = {}
        result.append({"key": key, "label": label, "connected": MCP_NAME in servers,
                       "configDir": str(config_dir) if config_dir else ""})
    return result


def _connect_claude(keys: list[str]) -> list[dict[str, Any]]:
    """Runs `claude mcp add --scope user telegram-chat -- <tgchat-mcp>` in the chosen profiles."""
    claude = shutil.which("claude")
    if not claude:
        raise SetupError("The claude command is not in PATH — connect manually with the command below.")
    profiles = {p["key"]: p for p in _claude_profiles()}
    results: list[dict[str, Any]] = []
    for key in keys:
        profile = profiles.get(key)
        if profile is None:
            raise SetupError(f"Unknown profile \"{key}\".")
        if profile["connected"]:
            results.append({"key": key, "ok": True, "message": "already connected"})
            continue
        env = dict(os.environ)
        env.pop("CLAUDE_CONFIG_DIR", None)
        if profile["configDir"]:
            env["CLAUDE_CONFIG_DIR"] = profile["configDir"]
        run = subprocess.run(
            [claude, "mcp", "add", "--scope", "user", MCP_NAME, "--", _server_path()],
            env=env, capture_output=True, text=True, timeout=60, check=False)
        message = (run.stdout or run.stderr).strip().splitlines()
        results.append({"key": key, "ok": run.returncode == 0,
                        "message": message[-1] if message else f"exit code {run.returncode}"})
    return results


# Read tools: allowed "forever" with one button. chat_send separately, and only
# with an explicit risk confirmation (confirmSend): it sends as the user.
READ_TOOLS = ("chat_list", "chat_read", "chat_new", "chat_media", "chat_search")
SEND_TOOL = "chat_send"


def _rule(tool: str) -> str:
    """Claude Code permission rule for a server tool."""
    return f"mcp__{MCP_NAME}__{tool}"


def _settings_groups() -> list[dict[str, Any]]:
    """Profiles' settings.json grouped by real file (symlinks → one file).

    The group id is an index: the client never sends a path, the server writes only to files it found.
    """
    home = Path.home()
    by_file: dict[Path, list[str]] = {}
    for profile in _claude_profiles():
        folder = Path(profile["configDir"]) if profile["configDir"] else home / ".claude"
        real = (folder / "settings.json").resolve()
        by_file.setdefault(real, []).append(profile["key"])
    groups: list[dict[str, Any]] = []
    for index, (real, keys) in enumerate(sorted(by_file.items(), key=lambda x: str(x[0]))):
        allow: list[str] = []
        if real.is_file():
            try:
                data = json.loads(real.read_text(encoding="utf-8"))
                allow = list((data.get("permissions") or {}).get("allow") or [])
            except (OSError, ValueError):
                allow = []
        groups.append({
            "id": index,
            "file": str(real).replace(str(home), "~", 1),
            "profiles": keys,
            "tools": {tool: _rule(tool) in allow for tool in READ_TOOLS},
            "sendAllowed": _rule(SEND_TOOL) in allow,
        })
    return groups


def _set_permission(group_id: int, tool: str, allow: bool, confirm_send: bool = False) -> None:
    """Adds or removes the allow rule for a tool in the group's settings.json.

    chat_send without confirmation is enabled only with confirm_send — after the warning on the page.
    """
    if tool not in READ_TOOLS and tool != SEND_TOOL:
        raise SetupError(f"Unknown tool \"{tool}\".")
    if tool == SEND_TOOL and allow and not confirm_send:
        raise SetupError("Sending without confirmation can only be enabled after the warning.")
    home = Path.home()
    targets = {g["id"]: g for g in _settings_groups()}
    if group_id not in targets:
        raise SetupError("Unknown settings file.")
    real = Path(targets[group_id]["file"].replace("~", str(home), 1))
    data: dict[str, Any] = {}
    if real.is_file():
        data = json.loads(real.read_text(encoding="utf-8"))
    permissions = data.setdefault("permissions", {})
    rules: list[str] = list(permissions.get("allow") or [])
    rule = _rule(tool)
    if allow and rule not in rules:
        rules.append(rule)
    if not allow:
        rules = [r for r in rules if r != rule]
    permissions["allow"] = rules
    # Write to the real file (profile symlinks survive), atomically, keeping the mode.
    mode = real.stat().st_mode & 0o777 if real.exists() else 0o600
    real.parent.mkdir(parents=True, exist_ok=True)
    tmp = real.with_name(real.name + ".tgchat.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.chmod(mode)
    tmp.replace(real)


def _friendly(exc: BaseException) -> str:
    """Error text for a human."""
    if isinstance(exc, (SetupError, config.ConfigError)):
        return str(exc)
    if isinstance(exc, PhoneNumberInvalidError):
        return "Telegram rejected the number. Check the country code."
    if isinstance(exc, PhoneCodeInvalidError):
        return "Wrong code. Check the message from Telegram."
    if isinstance(exc, PhoneCodeExpiredError):
        return "The code has expired. Request a new one."
    if isinstance(exc, PasswordHashInvalidError):
        return "Wrong cloud password."
    if isinstance(exc, FloodWaitError):
        return f"Too many attempts. Telegram asks to wait {exc.seconds} s."
    if isinstance(exc, RPCError):
        return f"Telegram error: {exc}"
    if isinstance(exc, (ConnectionError, OSError, TimeoutError)):
        return f"No connection to Telegram: {exc}"
    return f"Unexpected error: {type(exc).__name__}"


def make_handler(state: SetupState, token: str, port_ref: list[int]) -> type:
    """HTTP handler with token and Host checks."""
    page = resources.files("tgchat").joinpath("setup_page.html").read_text(encoding="utf-8")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # no noise in the terminal
            return

        def _host_ok(self) -> bool:
            return self.headers.get("Host", "") == f"127.0.0.1:{port_ref[0]}"

        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; style-src 'unsafe-inline'; "
                             "script-src 'unsafe-inline'; img-src 'self' data:")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: Any) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")

        def do_GET(self) -> None:
            url = urlparse(self.path)
            if not self._host_ok():
                self._send(HTTPStatus.FORBIDDEN, b"forbidden", "text/plain")
                return
            if url.path == "/":
                # The page itself holds no secrets; all data goes through the token-protected API.
                # The page takes the token from the link and keeps it in the tab (survives reloads).
                self._send(HTTPStatus.OK, page.encode("utf-8"), "text/html; charset=utf-8")
                return
            self._send(HTTPStatus.NOT_FOUND, b"not found", "text/plain")

        def do_POST(self) -> None:
            if not self._host_ok() or self.headers.get("X-Token", "") != token:
                self._json(HTTPStatus.FORBIDDEN, {"error": "Access denied."})
                return
            state.last_activity = time.monotonic()
            length = min(int(self.headers.get("Content-Length", "0") or 0), 64 * 1024)
            try:
                body = json.loads(self.rfile.read(length) or b"{}")
                self._json(HTTPStatus.OK, self._dispatch(urlparse(self.path).path, body))
            except Exception as exc:  # noqa: BLE001 — any error goes to the window as text
                self._json(HTTPStatus.BAD_REQUEST, {"error": _friendly(exc)})

        def _dispatch(self, path: str, body: dict[str, Any]) -> Any:
            if path == "/api/ping":  # the window is alive (see IDLE_TIMEOUT_SECONDS)
                return {"ok": True}
            if path == "/api/status":
                return state.run(state.status())
            if path == "/api/credentials":
                state.run(state.save_credentials(str(body.get("apiId", "")),
                                                 str(body.get("apiHash", ""))))
                return {"ok": True}
            if path == "/api/login/start":
                state.run(state.login_start(str(body.get("phone", ""))))
                return {"ok": True}
            if path == "/api/login/code":
                return {"done": state.run(state.login_code(str(body.get("code", ""))))}
            if path == "/api/login/password":
                state.run(state.login_password(str(body.get("password", ""))))
                return {"ok": True}
            if path == "/api/dialogs":
                return state.run(state.dialogs(str(body.get("query", ""))))
            if path == "/api/chats":
                return state.run(state.save_chats(dict(body.get("chats", {}))))
            if path == "/api/claude/connect":
                return _connect_claude([str(k) for k in body.get("profiles", [])])
            if path == "/api/claude/permission":
                _set_permission(int(body.get("group", -1)), str(body.get("tool", "")),
                                bool(body.get("allow", False)),
                                confirm_send=body.get("confirmSend") is True)
                return _settings_groups()
            if path == "/api/archive/save":
                archive.save_settings(dict(body.get("settings", {})))
                return state.archive_info()
            if path == "/api/archive/run":
                state.run(state.archive_start([str(a) for a in body.get("chats", [])]))
                return state.archive_info()
            if path == "/api/archive/status":
                return state.archive_info()
            if path == "/api/voice/save":
                settings = speech.save_settings(dict(body.get("settings", {})))
                if settings["enabled"]:
                    state.voice_download.start(settings)  # download the model ahead of time, in the background
                return speech.info(state.voice_download)
            if path == "/api/voice/status":
                return speech.info(state.voice_download)
            if path == "/api/uninstall/plan":
                from tgchat import uninstall  # here, not at the top: uninstall itself imports setup_ui
                info = uninstall.plan()
                return {"summary": uninstall.SUMMARY, "hasArchive": info["hasArchive"],
                        "archivePath": str(info["archivePath"] or ""), "archiveSize": info["archiveSize"],
                        "hasModels": bool(info["models"]), "modelsSize": info["modelsSize"],
                        "devInstall": not uninstall.installed_as_tool()}
            if path == "/api/uninstall/run":
                return state.uninstall(bool(body.get("archive")), bool(body.get("models")))
            if path == "/api/logout":
                state.run(state.logout())
                return {"ok": True}
            if path == "/api/finish":
                if state.archive_task is not None and not state.archive_task.done():
                    raise SetupError("Archiving is running — wait for it to finish, then close.")
                if state.voice_download.running():
                    raise SetupError("The transcription model is downloading — wait for it to finish, then close.")
                state.stop.set()
                return {"ok": True}
            raise SetupError("Unknown request.")

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser(prog="tgchat-setup", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--no-open", action="store_true", help="do not open a window, only print the address")
    parser.add_argument("--browser", action="store_true", help="in a regular browser tab")
    parser.add_argument("--install-shortcut", action="store_true", help="add the application menu shortcut")
    parser.add_argument("--remove-shortcut", action="store_true", help="remove the menu shortcut")
    parser.add_argument("--uninstall", action="store_true", help="open the uninstall screen")
    args = parser.parse_args()
    config.ensure_private_dir()
    if args.install_shortcut:
        print(window.install_shortcut())
        return
    if args.remove_shortcut:
        print(window.remove_shortcut())
        return

    def show(url: str) -> None:
        if args.uninstall:
            url += "&view=uninstall"
        if args.no_open:
            return
        if args.browser:
            webbrowser.open(url)
        else:
            print(f"Opening {window.open_window(url)}.", flush=True)

    # Already running (e.g. the window was closed during archiving) — show the same instance.
    existing = window.running_instance()
    if existing:
        print(f"The setup window is already running: {existing}", flush=True)
        show(existing)
        return
    window.ensure_shortcut()
    try:
        tg.acquire_session_lock()
    except config.ConfigError as exc:
        window.notify(str(exc))
        sys.exit(1)

    state = SetupState()
    token = secrets.token_urlsafe(24)
    port_ref = [0]
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state, token, port_ref))
    port_ref[0] = server.server_address[1]
    url = f"http://127.0.0.1:{port_ref[0]}/?t={token}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    window.register_instance(url)
    print(f"Setup window: {url}", flush=True)
    print("Close: the \"Done\" button in the window or Ctrl+C.", flush=True)
    show(url)
    try:
        while not state.stop.wait(1):
            if state.uninstalled:
                time.sleep(1)  # let the window read the reply
                break
            busy_archive = (state.archive_task is not None and not state.archive_task.done()) \
                or state.voice_download.running()
            if not busy_archive and time.monotonic() - state.last_activity > IDLE_TIMEOUT_SECONDS:
                print("The window is closed — exiting.")
                break
    except KeyboardInterrupt:
        pass
    finally:
        window.unregister_instance()
        server.shutdown()
        try:
            state.run(state.drop_client(), timeout=10)
        except Exception:  # noqa: BLE001 — does not matter on exit
            pass
        tg.release_session_lock()
        print("Setup closed.")


if __name__ == "__main__":
    main()
