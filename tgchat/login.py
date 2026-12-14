"""Terminal login to Telegram and managing the list of allowed chats (run by a person, not Claude).

  tgchat-login                   — log in: phone number, code from Telegram, cloud password (if set)
  tgchat-login --find John       — find a chat ID by name among your dialogs
  tgchat-login --add john 123    — allow a chat under an alias
  tgchat-login --remove john     — remove a chat from the allowed list
  tgchat-login --logout          — end the session in Telegram and delete the session file
"""

import argparse
import asyncio
import sys

from telethon import TelegramClient

from tgchat import __version__
from tgchat import client as tg
from tgchat import config


async def _login(client: TelegramClient) -> None:
    await client.start()  # asks for the phone number, code and cloud password in the terminal
    tg.protect_session_file()
    me = await client.get_me()
    # Load dialogs into the session cache so the server can find chats by ID.
    await client.get_dialogs(limit=None)
    print(f"Logged in: {me.first_name or ''} (@{me.username or '—'}), id {me.id}.")
    print("In Telegram → Settings → Devices this session is called telegram-chat-mcp.")


async def _find(client: TelegramClient, text: str) -> None:
    needle = text.lower()
    found = 0
    async for dialog in client.iter_dialogs():
        if needle in (dialog.name or "").lower():
            print(f"{dialog.id}\t{dialog.name}")
            found += 1
    print(f"Found: {found}.")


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
    print(f"Chat \"{alias}\" allowed: {name}, id {chat_id}.")


async def _logout(client: TelegramClient) -> None:
    await client.log_out()  # Telegram ends the session, Telethon deletes the file
    print("Session ended and deleted.")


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
    parser.add_argument("--find", metavar="NAME", help="find a chat ID by name")
    parser.add_argument("--add", nargs=2, metavar=("ALIAS", "ID"), help="allow a chat")
    parser.add_argument("--remove", metavar="ALIAS", help="remove a chat from the allowed list")
    parser.add_argument("--logout", action="store_true", help="end and delete the session")
    args = parser.parse_args()
    try:
        if args.remove:
            chats = config.load_chats()
            chats.pop(args.remove, None)
            config.save_chats(chats)
            print(f"Chat \"{args.remove}\" removed. Left: {', '.join(chats) or 'none'}.")
            return
        sys.exit(asyncio.run(_run(args)))
    except config.ConfigError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
