#!/usr/bin/env bash
# Install telegram-chat-mcp with one command: ./install.sh
#
# What it does:
#   1. installs uv (a Python app manager) if missing — no sudo, into your home folder;
#   2. installs telegram-chat-mcp from this folder (running it again updates);
#   3. adds ~/.local/bin to PATH if it is not there;
#   4. adds "Telegram Chat MCP" to the application menu (Linux);
#   5. opens the setup window.
#
# Options: --no-setup — do not open the setup window at the end.
set -euo pipefail

say()  { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

RUN_SETUP=1
for arg in "$@"; do
  case "$arg" in
    --no-setup) RUN_SETUP=0 ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) fail "Unknown option: $arg (only --no-setup)" ;;
  esac
done

# The project folder is where this script lives.
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -f "$PROJECT_DIR/pyproject.toml" ] || fail "Run the script from the project folder: cd telegram-chat-mcp && ./install.sh"

case "$(uname -s)" in
  Linux)  ;;
  Darwin) say "macOS: everything except the archive schedule (use the \"Archive now\" button)." ;;
  *)      fail "Only Linux and macOS are supported." ;;
esac

# 1. uv
if ! command -v uv >/dev/null 2>&1; then
  say "Installing uv (https://docs.astral.sh/uv/)…"
  command -v curl >/dev/null 2>&1 || fail "curl is needed: install it (sudo apt install curl) and try again."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null 2>&1 || fail "uv not found after installing — open a new terminal and try again."
fi
ok "uv $(uv --version | awk '{print $2}')"

# 2. The program (--reinstall: running again installs the fresh version from the folder)
say "Installing telegram-chat-mcp…"
uv tool install --reinstall --quiet "$PROJECT_DIR"
BIN_DIR="$(uv tool dir --bin)"
ok "Commands installed in $BIN_DIR: tgchat-setup, tgchat-archive, tgchat-search, tgchat-login, tgchat-mcp"

# 3. PATH
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    uv tool update-shell >/dev/null 2>&1 || true
    export PATH="$BIN_DIR:$PATH"
    say "$BIN_DIR added to PATH — the commands work right away in new terminals."
    ;;
esac

# 4. Application menu shortcut
if [ "$(uname -s)" = Linux ]; then
  "$BIN_DIR/tgchat-setup" --install-shortcut >/dev/null && ok "In the application menu: \"Telegram Chat MCP\""
fi

# 5. Setup window
if [ "$RUN_SETUP" = 1 ]; then
  say "Opening the setup window. If no window appears, open the link below in a browser."
  exec "$BIN_DIR/tgchat-setup"
fi
ok "Done. Setup window: \"Telegram Chat MCP\" in the menu or tgchat-setup"
