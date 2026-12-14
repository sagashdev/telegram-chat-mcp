"""Окно настройки как приложение: своё окно без вкладок и адресной строки, ярлык в меню, одна копия.

Окно — Chrome/Chromium/Edge/Brave в режиме приложения (--app) с отдельным профилем: своя иконка
в панели задач, не смешивается с обычным браузером. Нет такого браузера — обычная вкладка.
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
WM_CLASS = "tgchat-setup"  # связывает окно с ярлыком: иконка в панели — наша, а не браузера
INSTANCE_FILE = config.CONFIG_DIR / "setup-instance.json"  # адрес работающей копии (с токеном) — 600

LINUX_BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                  "microsoft-edge", "microsoft-edge-stable", "brave-browser", "vivaldi-stable")
MAC_BROWSERS = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                "/Applications/Chromium.app/Contents/MacOS/Chromium",
                "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser")


def _app_browser() -> Optional[str]:
    """Браузер на Chromium, умеющий открывать страницу отдельным окном (--app)."""
    if platform.system() == "Darwin":
        return next((b for b in MAC_BROWSERS if os.path.exists(b)), None)
    return next((found for name in LINUX_BROWSERS if (found := shutil.which(name))), None)


def open_window(url: str) -> str:
    """Открывает страницу окном приложения; возвращает, чем открыта."""
    browser = _app_browser()
    if browser is None:
        webbrowser.open(url)
        return "вкладкой браузера (Chrome/Chromium не найден — отдельное окно недоступно)"
    args = [browser, f"--app={url}", "--no-first-run", "--no-default-browser-check",
            "--window-size=900,1000"]
    # Snap-браузер не видит скрытые папки в домашней — с ним без отдельного профиля.
    if not os.path.realpath(browser).startswith("/snap/"):
        profile = config.DATA_DIR / "window-profile"
        profile.mkdir(parents=True, exist_ok=True)
        args += [f"--user-data-dir={profile}", f"--class={WM_CLASS}"]
    subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True)
    return "отдельным окном"


# --- одна копия ---

def running_instance() -> Optional[str]:
    """Адрес уже работающего окна настройки или None."""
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


# --- ярлык в меню приложений (Linux, freedesktop) ---

def _data_home() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")


def _desktop_file() -> Path:
    return _data_home() / "applications" / f"{APP_ID}.desktop"


def _icon_file() -> Path:
    return _data_home() / "icons/hicolor/scalable/apps" / f"{APP_ID}.svg"


SHORTCUT_OFF_FILE = config.CONFIG_DIR / "no-shortcut"  # пользователь сам убрал ярлык — не возвращать


def ensure_shortcut() -> None:
    """При запуске: создать ярлык, если его нет (установка без install.sh) и его не убирали."""
    if platform.system() == "Linux" and not _desktop_file().exists() and not SHORTCUT_OFF_FILE.exists():
        try:
            install_shortcut()
        except OSError:
            pass  # ярлык — удобство, без него всё работает


def install_shortcut() -> str:
    SHORTCUT_OFF_FILE.unlink(missing_ok=True)
    if platform.system() != "Linux":
        return "Ярлык в меню создаётся только на Linux; запуск — командой tgchat-setup."
    command = Path(sys.argv[0]).absolute()  # путь к tgchat-setup, которым запустили
    icon = _icon_file()
    icon.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes(resources.files("tgchat").joinpath("icon.svg").read_bytes())
    desktop = _desktop_file()
    desktop.parent.mkdir(parents=True, exist_ok=True)
    desktop.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Telegram Chat MCP\n"
        "GenericName=Настройка доступа Claude к Telegram\n"
        "Comment=Чаты, разрешения, архив и голосовые для Claude Code\n"
        f"Exec=\"{command}\"\n"
        f"Icon={icon}\n"
        "Terminal=false\n"
        "Categories=Development;\n"  # в Mint — группа «Программирование»
        "Keywords=telegram;claude;mcp;архив;\n"
        f"StartupWMClass={WM_CLASS}\n"
        "Actions=uninstall;\n"
        "\n"
        # Пункт по правой кнопке на иконке: открывает в окне экран удаления.
        "[Desktop Action uninstall]\n"
        "Name=Удалить Telegram Chat MCP полностью\n"
        f"Exec=\"{command}\" --uninstall\n",
        encoding="utf-8")
    if shutil.which("update-desktop-database"):
        subprocess.run(["update-desktop-database", str(desktop.parent)],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    return f"Ярлык «Telegram Chat MCP» добавлен в меню приложений ({desktop})."


def remove_shortcut() -> str:
    SHORTCUT_OFF_FILE.parent.mkdir(parents=True, exist_ok=True)
    SHORTCUT_OFF_FILE.touch()
    removed = [p for p in (_desktop_file(), _icon_file()) if p.exists()]
    for path in removed:
        path.unlink()
    return "Ярлык удалён из меню." if removed else "Ярлыка в меню не было."


def notify(text: str) -> None:
    """Сообщение пользователю, когда программа запущена из меню и терминала нет."""
    print(text, file=sys.stderr, flush=True)
    if not sys.stderr.isatty() and shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "Telegram Chat MCP", "Telegram Chat MCP", text],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
