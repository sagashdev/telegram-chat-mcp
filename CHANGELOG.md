# Changelog

Format — [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), versions —
[Semantic Versioning](https://semver.org/): `MAJOR.MINOR.PATCH`.
While the version is `0.x`, incompatible changes may come in any minor version — they are noted here.

## [Unreleased]

## [0.6.0] — 2026-12-14

### Removed

- The "Keep messages" (retention) setting on the Archive tab: the program never deletes anything
  from the archive now. A retention value saved earlier is ignored.

## [0.5.0] — 2026-12-14

### Removed

- The `tgchat-search` and `tgchat-login` commands. Claude searches the archive with the `chat_search`
  tool (same code), and logging in and choosing chats is done in the setup window.

## [0.4.0] — 2026-12-14

### Changed

- **The project is in English**: the setup window, messages, tool descriptions for Claude,
  command help, scripts, README and this changelog.
- Voice transcription: the default speech language is now auto-detect (it was Russian); more
  languages to choose from; the punctuation hint for Whisper matches the chosen language.

## [0.3.1] — 2026-12-14

### Fixed

- A chat added on the Chats tab did not appear on the Archive tab until the window was reopened:
  the Archive tab now refreshes after saving chats and every time it is opened.

### Changed

- README uses the repository address instead of a placeholder:
  `git clone https://github.com/sagashdev/telegram-chat-mcp.git`.

## [0.3.0] — 2026-12-14

### Added

- **The setup window as an app**: a separate window without tabs or address bar (Chrome, Chromium,
  Edge or Brave in app mode, with its own profile), "Telegram Chat MCP" in the application menu with
  its own icon in the Development category — added by `install.sh` or the first `tgchat-setup` run;
  `--remove-shortcut` removes it for good. `--browser` opens a tab as before.
- **Uninstall** from the window (Account tab), by right-clicking the menu icon ("Uninstall Telegram
  Chat MCP completely") or with `./uninstall.sh` / `tgchat-uninstall`: the archive timer, the server
  and permissions in Claude Code profiles, logging out of Telegram and removing the device, keys,
  settings, the shortcut, attachments, the window profile, the program. The chat archive and the
  Whisper model only if you say so, kept by default; cache files shared with other models are left alone.
- Starting again does not create a second instance; it shows the window of the running one
  (for example, during archiving).

### Changed

- After the window closes, the program exits in ~3 minutes (was 30 minutes) and releases the
  Telegram session for MCP; it keeps running while archiving or downloading the model.

## [0.2.0] — 2026-12-14

### Added

- **Voice transcription** (Voice tab): voice messages, video messages and audio are turned into text
  locally with faster-whisper. `chat_media` gives Claude the transcript; the archive stores it in a
  `transcript` field and search covers it; voice messages saved earlier are transcribed on the next
  archive run. Choice of model (`base` / `small` / `medium`), language, hint words.
- Archiving progress bar: the current chat ("chat 1 of 3"), "1,450 of ~6,209 messages · 23%", the
  number of downloaded files and megabytes; an indeterminate bar when the message count is unknown.

### Fixed

- On `tgchat-setup` start an empty setup wizard flashed for 1–2 seconds while the program checked
  the Telegram login; it now shows "Loading…" meanwhile.
- A link without a preview built by Telegram is no longer taken for an attachment (the archive used
  to get a link to a nonexistent file, and archiving could stop).
- An interrupted archive run (lost connection, stop) no longer loses work: the archive is saved
  along the way (every 300 messages or every minute) and on error; the next run continues.
- An attachment is downloaded to a temporary `.part` file first — a broken download leaves no broken file.

## [0.1.0] — 2026-12-14

First release.

### Added

- **MCP server** for Claude Code: `chat_list`, `chat_read`, `chat_new`, `chat_media`, `chat_search`,
  `chat_send` — allowed chats only; no deleting, editing, forwarding or listing all dialogs.
- **Setup window** `tgchat-setup` (127.0.0.1, access token): keys, login, choosing chats, connecting
  Claude Code profiles with a button, Claude permissions; after setup — the Chats, Permissions,
  Archive, Connection and Account tabs.
- **Permissions**: reading "without asking" with one button; sending without confirmation — a
  separate switch, after a warning about the risks.
- **Chat archive** `tgchat-archive`: Telegram Desktop export format, appended with new messages,
  attachments per chat (text / text + photos / everything) with a size limit, retention, a schedule
  via a systemd user timer.
- **Archive search** `tgchat-search` and the `chat_search` tool: regex, period, any Telegram Desktop
  export via `--file`.
- **Installer** `install.sh`: uv, the program, PATH, the setup window — one command.
- XDG paths; the default archive folder is the user's Documents.
- `--version` on every command, the version in the setup window.

[Unreleased]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.6.0...HEAD
[0.6.0]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/sagashdev/telegram-chat-mcp/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/sagashdev/telegram-chat-mcp/releases/tag/v0.1.0
