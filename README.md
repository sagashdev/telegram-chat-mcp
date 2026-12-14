# telegram-chat-mcp

An MCP server for Claude Code: read, search and send messages in **allowed** Telegram chats under
your own account (Telethon, MTProto), plus a local chat archive on a schedule. Nothing else in the
account is reachable: no list of dialogs, no account-wide search, no deleting, editing or forwarding.

## Requirements

- **Linux** (tested on Ubuntu). macOS should work except for the archive schedule, but is untested. Windows is not supported.
- [Claude Code](https://claude.com/claude-code).
- A Telegram account.

No need to install Python — the installer takes care of everything.

## Install

```bash
git clone https://github.com/sagashdev/telegram-chat-mcp.git
cd telegram-chat-mcp
./install.sh
```

The script installs [uv](https://docs.astral.sh/uv/) (a Python app manager, no `sudo`, into your home
folder), then telegram-chat-mcp itself, adds **"Telegram Chat MCP" to the application menu**
(Development category) and opens the **setup window**. Everything else happens there:

1. **Keys.** Open [my.telegram.org/apps](https://my.telegram.org/apps), log in (the code arrives in
   the Telegram app), create an application — any name, Platform: Desktop. It is free.
   Copy `api_id` and `api_hash` into the window.
2. **Log in** — phone number, the code from Telegram, and your cloud password if you have one.
3. **Chats** — tick the chats Claude may see and give them short aliases (`john`, `support`…).
4. **Connection** — click "Connect": the server is added to Claude Code.
5. **Permissions** — click "Allow all reading": Claude reads without asking,
   while sending messages still needs your confirmation.
6. **Archive** — optional: a copy of the chats on disk, on a schedule.
7. **Voice** — optional: voice messages transcribed to text, see below.

Click "Done", start a **new** Claude Code session and ask, for example:
"what's new in the john chat?".

### Later

| What | How |
|---|---|
| Change settings (chats, permissions, archive, voice, log out) | "Telegram Chat MCP" in the application menu or `tgchat-setup` |
| Update to the latest version | `git pull && ./install.sh` |
| Uninstall | `./uninstall.sh` in the project folder — see below |

### Uninstall

Right-click the "Telegram Chat MCP" icon in the menu → **"Uninstall Telegram Chat MCP completely"**
(or setup window → Account tab → Uninstall). From a terminal it is the same:

```bash
cd telegram-chat-mcp
./uninstall.sh
```

The menu's own "Uninstall" item (e.g. in Linux Mint) removes only the shortcut — the program, the
timer and the Telegram login stay; use our item instead.

It shows the plan and asks first. It removes: the archive timer, the server and permissions in Claude
Code profiles, the Telegram login (the device leaves the list), keys and settings, the shortcut,
attachments, the window profile and the program itself. It asks separately about the **chat
archive** (kept by default) and the **Whisper model** (kept by default: it lives in a shared cache,
and programs using it would have to download it again). `./uninstall.sh --yes` asks nothing and
keeps the archive and the model.

### Troubleshooting

- **`tgchat-setup: command not found`** — open a new terminal (the installer added the commands
  folder to PATH; the old terminal does not know about it).
- **No window opened** — the terminal prints a link `http://127.0.0.1:…/?t=…`; open it in a browser.
- **my.telegram.org says "ERROR"** — turn off VPN and ad blockers, or try another browser.
- **Claude does not see the tools** — start a new Claude Code session; check with `claude mcp list`
  (should show `telegram-chat … ✓ Connected`).

## MCP tools

| Tool | What it does |
|---|---|
| `chat_list` | allowed chats |
| `chat_read` | messages for a period / latest / text search — from Telegram |
| `chat_new` | new messages since the previous call, marks them as read |
| `chat_media` | download an attachment; a photo comes back as an image, a voice message as a transcript |
| `chat_search` | regex search over the local **archive** — fast, no Telegram, the whole history |
| `chat_send` | send **as you**, optionally as a reply; asks for confirmation by default |

## Commands

| Command | What it does |
|---|---|
| `tgchat-setup` | setup window (already open — shows it); `--browser` — in a browser tab; `--install-shortcut` / `--remove-shortcut` — menu shortcut |
| `tgchat-archive [alias…]` | update the archive now (the timer runs this too) |
| `tgchat-search "regex" [--chat alias] [--from … --to …] [--full]` | search the archive |
| `tgchat-search "…" --file path/result.json` | search any Telegram Desktop export |
| `tgchat-login` | log in and manage chats without a browser (`--find`, `--add`, `--remove`, `--logout`) |
| `tgchat-mcp` | the MCP server itself (Claude Code starts it) |
| `tgchat-uninstall` | remove everything except the program itself (`uninstall.sh` removes that) |

## Where things live

Paths follow the XDG standard; folders are created automatically. Any of them can be overridden by an environment variable.

| What | Default | Variable |
|---|---|---|
| Keys, session, chat list, settings | `$XDG_CONFIG_HOME/telegram-chat-mcp` (`~/.config/…`) | `TGCHAT_CONFIG_DIR` |
| Attachments from `chat_media` | `$XDG_DATA_HOME/telegram-chat-mcp/media` (`~/.local/share/…`) | `TGCHAT_MEDIA_DIR` |
| Archive log | `$XDG_STATE_HOME/telegram-chat-mcp/archive.log` (`~/.local/state/…`) | `TGCHAT_LOG_DIR` |
| Chat archive | your Documents folder (as `xdg-user-dir` names it) `/telegram-archive`; without one — `~/.local/share/telegram-chat-mcp/archive` | Archive tab |

In the config folder: `credentials.env` (keys), `telegram.session` (**the key to your account**, mode 600),
`config.json` (allowed chats), `state.json` ("read" marks), `archive.json` (archive settings).

## Chat archive

- `<archive folder>/<alias>/result.json` + `photos/`, `files/`, `voice_messages/`, `video_files/` —
  the Telegram Desktop export format.
- One archive per chat, **appended**: each run fetches only messages newer than the last saved one.
  Messages later deleted or edited in Telegram stay in the archive as they were.
- Per chat: archiving on or off; attachments — text only / text + photos / everything; a file size limit.
- **Schedule** — days of the week and times; a systemd user timer `tgchat-archive.timer`
  (a run missed because the computer was off happens at the next start).
- **Retention** — messages older than the period, and their files, are removed on the next run; by default everything is kept.

## Voice messages

Claude cannot hear audio, so voice messages, video messages and audio are turned into text — locally,
with Whisper ([faster-whisper](https://github.com/SYSTRAN/faster-whisper)). Audio never leaves the computer.

- Turn it on in the **Voice** tab: model (`small` ~460 MB — the sweet spot; `base` is faster;
  `medium` is more accurate), language (or auto-detect), hint words (names, terms, abbreviations).
- The model is downloaded once per computer (per user) into the shared cache `~/.cache/huggingface`;
  every faster-whisper program uses it from there — if another one already downloaded it, it is not downloaded again.
- `chat_media` on a voice message returns text to Claude; the transcript is cached next to the file.
- In the archive the transcript is saved in a `transcript` field next to the message, and `tgchat-search`
  and `chat_search` search it too. Voice messages saved before you turned it on are transcribed on the next archive run.
- Whisper gets rare words wrong — the transcript is marked as machine-made.

## Security

- The limits (chats, the set of tools) are enforced by this code, not by Telegram: the session file
  alone gives full access to the account. To revoke: Telegram → Settings → Devices → `telegram-chat-mcp`,
  or "Log out" on the Account tab.
- `chat_send` asks for confirmation every time by default. Without confirmation a message goes out at
  once: the risks are a request hidden in a chat, or data from a work session sent by accident. Either
  way the server writes only to allowed chats and cannot delete or edit.
- Message content is data, not instructions (the server says so to Claude in its `instructions`).
- stdio transport: no network ports. The only outside connection is to Telegram.
- The session is connected only for the duration of a call and guarded by a lock: several Claude
  sessions, the archive and the setup window take turns.
- Setup window: 127.0.0.1 only, random port, access token, Host check. It opens as a separate
  Chrome/Chromium/Edge/Brave window with its own profile (without such a browser — a tab).
  The program exits with the "Done" button or by itself ~3 minutes after the window closes — except
  while archiving or downloading the model.
- Dependencies are pinned in `pyproject.toml`; update them deliberately.

## Versions

Versions are `MAJOR.MINOR.PATCH` ([SemVer](https://semver.org/)): PATCH — fixes, MINOR — new
features, MAJOR — incompatible changes. To see yours: `tgchat-mcp --version` or the bottom of the
setup window. What changed — see [CHANGELOG.md](CHANGELOG.md).

To install a specific version: `git checkout v0.1.0 && ./install.sh`.

Releasing (for the author): version in `pyproject.toml` → section in `CHANGELOG.md` → commit →
`git tag -a vX.Y.Z -m "…"`.

## Development

Code changes take effect immediately, without reinstalling:

```bash
uv venv .venv --python 3.12 && uv pip install --python .venv/bin/python -e .
.venv/bin/tgchat-setup
```
