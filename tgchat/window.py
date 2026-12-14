"""The setup window as an app: its own window without tabs or address bar, a menu shortcut, one instance.

The window is Chrome/Chromium/Edge/Brave in app mode (--app) with a separate profile: its own taskbar
icon, not mixed with the regular browser. Without such a browser — a regular tab.
"""

import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from importlib import resources
from pathlib import Path
from typing import Optional

from tgchat import config

APP_ID = "telegram-chat-mcp"
WM_CLASS = "tgchat-setup"  # ties the window to the shortcut: the taskbar shows our icon, not the browser's
INSTANCE_FILE = config.CONFIG_DIR / "setup-instance.json"  # address of the running instance (with token) — mode 600

LINUX_BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                  "microsoft-edge", "microsoft-edge-stable", "brave-browser", "vivaldi-stable")
MAC_BROWSERS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser")


def _app_browser() -> Optional[str]:
    """A Chromium-based browser able to open a page as a separate window (--app)."""
    if platform.system() == "Darwin":
        return next((b for b in MAC_BROWSERS if os.path.exists(b)), None)
    return next((found for name in LINUX_BROWSERS if (found := shutil.which(name))), None)


def open_window(url: str) -> str:
    """Opens the page as an app window; returns how it was opened."""
    browser = _app_browser()
    if browser is None:
        webbrowser.open(url)
        return "in a browser tab (Chrome/Chromium not found — no separate window)"
    args = [browser, f"--app={url}", "--no-first-run", "--no-default-browser-check",
            "--window-size=900,1000"]
    # A snap browser cannot see hidden folders in home — no separate profile with it.
    if not os.path.realpath(browser).startswith("/snap/"):
        profile = config.DATA_DIR / "window-profile"
        profile.mkdir(parents=True, exist_ok=True)
        args += [f"--user-data-dir={profile}", f"--class={WM_CLASS}"]
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return "as a separate window"


# --- single instance ---

def running_instance() -> Optional[str]:
    """Address of the already running setup window, or None."""
    try:
        data = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        os.kill(int(data["pid"]), 0)
        base = data["url"].split("/?", 1)[0]
        with urllib.request.urlopen(base + "/", timeout=2) as response:
            return data["url"] if response.status == 200 else None
    except (OSError, ValueError, KeyError):
        return None


def register_instance(url: str) -> None:
    config.save_json(INSTANCE_FILE, {"pid": os.getpid(), "url": url})


def unregister_instance() -> None:
    INSTANCE_FILE.unlink(missing_ok=True)


# --- application menu shortcut (Linux, freedesktop) ---

def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def _desktop_file() -> Path:
    return _data_home() / "applications" / f"{APP_ID}.desktop"


def _icon_file() -> Path:
    return _data_home() / "icons/hicolor/scalable/apps" / f"{APP_ID}.svg"


SHORTCUT_OFF_FILE = config.CONFIG_DIR / "no-shortcut"  # the user removed the shortcut — do not bring it back


def ensure_shortcut() -> None:
    """On start: create the shortcut if missing (installed without install.sh) and not removed by the user."""
    if platform.system() == "Linux" and not _desktop_file().exists() and not SHORTCUT_OFF_FILE.exists():
        try:
            install_shortcut()
        except OSError:
            pass  # the shortcut is a convenience; everything works without it


def install_shortcut() -> str:
    SHORTCUT_OFF_FILE.unlink(missing_ok=True)
    if platform.system() != "Linux":
        return "The menu shortcut is Linux-only; start with the tgchat-setup command."
    command = Path(sys.argv[0]).absolute()  # path of the tgchat-setup that was run
    icon = _icon_file()
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes(resources.files("tgchat").joinpath("icon.svg").read_bytes())
    desktop = _desktop_file()
    desktop.parent.mkdir(parents=True, exist_ok=True)
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Telegram Chat MCP\n"
        "GenericName=Claude access to Telegram\n"
        "Comment=Chats, permissions, archive and voice messages for Claude Code\n"
        f"Exec=\"{command}\"\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Development;\n"  # shown as "Programming" in Linux Mint
        "Keywords=telegram;claude;mcp;archive;\n"
        f"StartupWMClass={WM_CLASS}\n"
        "Actions=uninstall;\n"
        "\n"
        # Right-click item on the icon: opens the uninstall screen in the window.
        "[Desktop Action uninstall]\n"
        "Name=Uninstall Telegram Chat MCP completely\n"
        f"Exec=\"{command}\" --uninstall\n",
        encoding="utf-8")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(desktop.parent)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return f"Shortcut \"Telegram Chat MCP\" added to the application menu ({desktop})."


def remove_shortcut() -> str:
    SHORTCUT_OFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    SHORTCUT_OFF_FILE.touch()
    removed = [p for p in (_desktop_file(), _icon_file()) if p.exists()]
    for path in removed:
        path.unlink()
    return "Shortcut removed from the menu." if removed else "There was no shortcut in the menu."


def notify(text: str) -> None:
    """A message to the user when started from the menu without a terminal."""
    print(text, file=sys.stderr, flush=True)
    if not sys.stderr.isatty() and shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "Telegram Chat MCP", "Telegram Chat MCP", text],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
