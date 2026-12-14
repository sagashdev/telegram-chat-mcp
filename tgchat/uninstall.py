"""Удаление telegram-chat-mcp со всеми следами; архив и модель — по вопросу.

  tgchat-uninstall          — показать план, спросить и удалить
  tgchat-uninstall --yes    — без вопросов: архив и модель Whisper сохраняются

Саму программу (uv tool) удаляет uninstall.sh после этой команды: программа не удаляет себя,
пока работает.

Порядок важен: сначала читаем, где архив и что подключено, потом выходим из Telegram (нужны
ключи и сессия), и только потом удаляем папку конфига.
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
    for unit, step in (("ГБ", 1 << 30), ("МБ", 1 << 20), ("КБ", 1 << 10)):
        if size >= step:
            return f"{size / step:.1f} {unit}".replace(".0 ", " ")
    return f"{size} Б"


def _ask(question: str, default: bool) -> bool:
    hint = "[Д/н]" if default else "[д/Н]"
    try:
        answer = input(f"{question} {hint} ").strip().lower()
    except EOFError:
        return default
    if not answer:
        return default
    return answer[0] in ("д", "y", "l")  # «l» — «д» в английской раскладке


# --- шаги ---

def remove_timer() -> str:
    units = archive._units_dir()
    timer = units / f"{archive.UNIT}.timer"
    service = units / f"{archive.UNIT}.service"
    if not timer.exists() and not service.exists():
        return "таймера архива не было"
    if shutil.which("systemctl"):
        archive._systemctl("disable", "--now", f"{archive.UNIT}.timer")
    timer.unlink(missing_ok=True)
    service.unlink(missing_ok=True)
    if shutil.which("systemctl"):
        archive._systemctl("daemon-reload")
    return "таймер архива выключен и удалён"


def _write_json_keep_mode(real: Path, data: dict[str, Any]) -> None:
    """Атомарная запись с прежними правами; симлинки на файл сохраняются (пишем в реальный)."""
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
        if not removed:  # нет claude в PATH или он не справился — правим .claude.json сами
            folder = Path(profile["configDir"]) if profile["configDir"] else None
            file = (folder / ".claude.json") if folder else Path.home() / ".claude.json"
            real = file.resolve()
            data = json.loads(real.read_text(encoding="utf-8"))
            (data.get("mcpServers") or {}).pop(setup_ui.MCP_NAME, None)
            _write_json_keep_mode(real, data)
        done.append(f"сервер убран из профиля Claude «{profile['label']}»")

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
            done.append(f"разрешения убраны из {group['file']} ({len(rules) - len(kept)})")
    return done or ["в профилях Claude сервера и разрешений не было"]


async def _log_out() -> str:
    if not config.has_credentials() or not Path(f"{config.SESSION_FILE}.session").exists():
        return "входа в Telegram не было"
    tg.acquire_session_lock()
    client = tg.make_client()
    try:
        await client.connect()
        if await client.is_user_authorized():
            await client.log_out()  # устройство пропадает из «Устройств» Telegram
            return "выход из Telegram выполнен — устройство удалено из списка"
        return "сессия уже не действовала"
    finally:
        if client.is_connected():
            await client.disconnect()
        tg.release_session_lock()


def log_out() -> str:
    try:
        return asyncio.run(_log_out())
    except Exception as exc:  # noqa: BLE001 — нет сети и т.п.: сессию всё равно удалим
        return (f"выйти из Telegram не удалось ({type(exc).__name__}) — файл сессии удалён, "
                "но устройство «telegram-chat-mcp» уберите вручную: Telegram → Настройки → Устройства")


def _whisper_repos() -> list[Path]:
    hub = Path(os.environ.get("HF_HUB_CACHE") or
               Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface") / "hub")
    return [hub / f"models--Systran--faster-whisper-{m}" for m in speech.MODELS
            if (hub / f"models--Systran--faster-whisper-{m}").is_dir()]


def _model_files(repo: Path) -> set[Path]:
    """Реальные файлы модели: в кеше Hugging Face это симлинки на blobs (иногда общие для кеша)."""
    return {Path(os.path.realpath(p)) for p in repo.rglob("*") if p.is_symlink() or p.is_file()}


def remove_models(repos: list[Path]) -> str:
    hub = repos[0].parent
    ours = set().union(*(_model_files(r) for r in repos))
    # Файл, на который ссылается ещё какая-то модель из кеша, не трогаем.
    others = set().union(*(_model_files(r) for r in hub.glob("models--*") if r not in repos))
    for path in ours - others:
        if path.is_file():
            path.unlink()
    for repo in repos:
        shutil.rmtree(repo, ignore_errors=True)
    return "модели Whisper удалены"


def remove_local_data(archive_path: Optional[Path], keep_archive: bool) -> list[str]:
    done: list[str] = []
    done.append(window.remove_shortcut())  # до удаления конфига: пишет туда отметку
    for folder in (config.CONFIG_DIR, config.LOG_DIR):
        if folder.exists():
            shutil.rmtree(folder)
            done.append(f"удалено: {folder}")
    if config.DATA_DIR.exists():
        # Архив может лежать внутри папки данных (если нет «Документов») — его не трогаем.
        for item in config.DATA_DIR.iterdir():
            if keep_archive and archive_path and (item == archive_path or archive_path.is_relative_to(item)):
                continue
            shutil.rmtree(item) if item.is_dir() else item.unlink()
        if not any(config.DATA_DIR.iterdir()):
            config.DATA_DIR.rmdir()
        done.append(f"удалено: {config.DATA_DIR} (вложения, профиль окна)")
    if config.MEDIA_DIR.exists() and not config.MEDIA_DIR.is_relative_to(config.DATA_DIR):
        shutil.rmtree(config.MEDIA_DIR)
    if not keep_archive and archive_path and archive_path.exists():
        shutil.rmtree(archive_path)
        done.append(f"удалён архив переписки: {archive_path}")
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
    """Программа поставлена через uv tool (install.sh), а не окружением разработчика."""
    uv = _uv()
    if not uv:
        return False
    run = subprocess.run([uv, "tool", "dir"], capture_output=True, text=True, timeout=30, check=False)
    tools = Path(run.stdout.strip()) if run.returncode == 0 else None
    return bool(tools) and Path(sys.prefix).resolve().is_relative_to(tools.resolve())


def schedule_program_removal() -> str:
    """Удаляет саму программу после выхода этого процесса (для кнопки в окне)."""
    if not installed_as_tool():
        return (f"программа запущена из окружения разработчика ({sys.prefix}) — его удалите сами "
                "вместе с папкой проекта")
    subprocess.Popen(["sh", "-c", f'sleep 3; "{_uv()}" tool uninstall telegram-chat-mcp'],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return "программа удалится через несколько секунд, после закрытия окна"


def plan() -> dict[str, Any]:
    """Что найдено на компьютере: архив и модели — для вопросов перед удалением."""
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
    """Выполняет удаление. Возвращает (строки отчёта, были ли ошибки). Шаги независимы."""
    steps: list[tuple[str, Callable[[], Any]]] = [
        ("Таймер архива", remove_timer),
        ("Claude Code", remove_from_claude),
        ("Telegram", log_out_step or log_out),
        ("Файлы программы", lambda: remove_local_data(info["archivePath"], not delete_archive)),
    ]
    if delete_models and info["models"]:
        steps.append(("Модель Whisper", lambda: remove_models(info["models"])))
    lines: list[str] = []
    failed = False
    for title, step in steps:
        try:
            result = step()
            lines += [f"✓ {title}: {line}" for line in (result if isinstance(result, list) else [result])]
        except Exception as exc:  # noqa: BLE001 — остальные шаги всё равно выполняем
            failed = True
            lines.append(f"✗ {title}: {type(exc).__name__}: {exc}")
    if info["hasArchive"] and not delete_archive:
        lines.append(f"Архив переписки сохранён: {info['archivePath']}")
    if info["models"] and not delete_models:
        lines.append(f"Модель Whisper оставлена: {info['modelsDir']} (общий кеш Hugging Face)")
    return lines, failed


SUMMARY = ("таймер архива, сервер и разрешения в профилях Claude Code, вход в Telegram (устройство "
           "пропадёт из списка), ключи и настройки, ярлык в меню, вложения, профиль окна, сама программа")


def main() -> None:
    parser = argparse.ArgumentParser(prog="tgchat-uninstall", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--yes", action="store_true",
                        help="не спрашивать; архив и модель Whisper сохраняются")
    args = parser.parse_args()

    if window.running_instance():
        sys.exit("Открыто окно настройки — закройте его кнопкой «Готово» и повторите.")
    info = plan()
    print(f"Будет удалено: {SUMMARY}.")
    if not args.yes and not _ask("Удалить telegram-chat-mcp?", default=False):
        sys.exit("Отменено, ничего не удалено.")
    delete_archive = False
    if info["hasArchive"] and not args.yes:
        delete_archive = _ask(f"Удалить и архив переписки ({info['archivePath']}, {info['archiveSize']})? "
                              "Это копия ваших переписок с вложениями, восстановить её будет нельзя.",
                              default=False)
    delete_models = False
    if info["models"] and not args.yes:
        delete_models = _ask(f"Удалить модель распознавания речи Whisper ({info['modelsSize']})? Если ею "
                             "пользуются другие программы, они скачают её "
                             "заново при следующем голосовом.", default=False)
    lines, failed = run(info, delete_archive, delete_models)
    print("\n".join(lines))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
