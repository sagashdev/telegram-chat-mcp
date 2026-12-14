"""Вход в Telegram и управление списком разрешённых чатов (запускает человек, не Claude).

  tgchat-login                   — вход: номер, код из Telegram, облачный пароль (если есть)
  tgchat-login --find Иван       — найти ID чата по имени среди ваших диалогов
  tgchat-login --add ivan 123    — разрешить чат под псевдонимом
  tgchat-login --remove ivan     — убрать чат из разрешённых
  tgchat-login --logout          — завершить сессию в Telegram и удалить файл сессии
"""

import argparse
import asyncio
import sys

from telethon import TelegramClient

from tgchat import __version__
from tgchat import client as tg
from tgchat import config


async def _login(client: TelegramClient) -> None:
    await client.start()  # спросит номер, код и облачный пароль в терминале
    tg.protect_session_file()
    me = await client.get_me()
    # Подгрузить диалоги в кэш сессии, чтобы сервер находил чаты по ID.
    await client.get_dialogs(limit=None)
    print(f"Вход выполнен: {me.first_name or ''} (@{me.username or '—'}), id {me.id}.")
    print("Сессия в «Настройки → Устройства» называется telegram-chat-mcp.")


async def _find(client: TelegramClient, text: str) -> None:
    needle = text.lower()
    found = 0
    async for dialog in client.iter_dialogs():
        if needle in (dialog.name or "").lower():
            print(f"{dialog.id}\t{dialog.name}")
            found += 1
    print(f"Найдено: {found}.")


async def _add(client: TelegramClient, alias: str, chat_id: int) -> None:
    try:
        entity = await client.get_entity(chat_id)
    except ValueError:
        await client.get_dialogs(limit=None)
        entity = await client.get_entity(chat_id)
    name = getattr(entity, "first_name", None) or getattr(entity, "title", None) or "?"
    chats = config.load_chats() if config.CHATS_FILE.exists() else {}
    chats[alias] = chat_id
    config.save_chats(chats)
    print(f"Разрешён чат «{alias}»: {name}, id {chat_id}.")


async def _logout(client: TelegramClient) -> None:
    await client.log_out()  # Telegram завершает сессию, Telethon удаляет файл
    print("Сессия завершена и удалена.")


async def _run(args: argparse.Namespace) -> int:
    tg.acquire_session_lock()
    client = tg.make_client()
    await client.connect()
    try:
        if args.logout:
            await _logout(client)
            return 0
        if not await client.is_user_authorized() or not (args.find or args.add):
            await _login(client)
        if args.find:
            await _find(client, args.find)
        if args.add:
            await _add(client, args.add[0], int(args.add[1]))
        return 0
    finally:
        if client.is_connected():
            await client.disconnect()
        tg.protect_session_file()


def main() -> None:
    parser = argparse.ArgumentParser(prog="tgchat-login", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--find", metavar="ИМЯ", help="найти ID чата по имени")
    parser.add_argument("--add", nargs=2, metavar=("ПСЕВДОНИМ", "ID"), help="разрешить чат")
    parser.add_argument("--remove", metavar="ПСЕВДОНИМ", help="убрать чат из разрешённых")
    parser.add_argument("--logout", action="store_true", help="завершить и удалить сессию")
    args = parser.parse_args()
    try:
        if args.remove:
            chats = config.load_chats()
            chats.pop(args.remove, None)
            config.save_chats(chats)
            print(f"Чат «{args.remove}» убран. Осталось: {', '.join(chats) or 'ничего'}.")
            return
        sys.exit(asyncio.run(_run(args)))
    except config.ConfigError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
