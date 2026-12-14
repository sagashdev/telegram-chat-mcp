#!/usr/bin/env bash
# Uninstall telegram-chat-mcp: ./uninstall.sh
#
# What it does (shows the plan and asks first):
#   1. disables and removes the archive timer;
#   2. removes the server and permissions from Claude Code profiles;
#   3. logs out of Telegram (the device leaves the list) and deletes keys, session, settings;
#   4. removes the menu shortcut, attachments, the window profile and the program itself.
# The chat archive and the speech recognition model only if you answer "yes".
#
# Options: --yes — no questions (the archive and the model are kept).
set -euo pipefail

say()  { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

case "${1:-}" in
  ""|--yes) ;;
  -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) fail "Unknown option: $1 (only --yes)" ;;
esac

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
UNINSTALL=""
if command -v tgchat-uninstall >/dev/null 2>&1; then
  UNINSTALL="$(command -v tgchat-uninstall)"
elif command -v uv >/dev/null 2>&1 && [ -x "$(uv tool dir --bin 2>/dev/null)/tgchat-uninstall" ]; then
  UNINSTALL="$(uv tool dir --bin)/tgchat-uninstall"
elif [ -x "$PROJECT_DIR/.venv/bin/tgchat-uninstall" ]; then
  UNINSTALL="$PROJECT_DIR/.venv/bin/tgchat-uninstall"
fi
[ -n "$UNINSTALL" ] || fail "telegram-chat-mcp is not installed (no tgchat-uninstall command)."

# 1–4: everything but the program itself. On refusal or error the program stays.
"$UNINSTALL" "$@" || fail "Uninstall stopped — the program is kept; you can run ./uninstall.sh again"

# The program itself
if command -v uv >/dev/null 2>&1 && uv tool list 2>/dev/null | grep -q '^telegram-chat-mcp '; then
  uv tool uninstall telegram-chat-mcp >/dev/null
  ok "Program removed"
fi
if [ -d "$PROJECT_DIR/.venv" ] && [ "$UNINSTALL" = "$PROJECT_DIR/.venv/bin/tgchat-uninstall" ]; then
  say "Developer environment $PROJECT_DIR/.venv is kept — delete the project folder yourself if not needed."
fi
ok "telegram-chat-mcp is uninstalled"
