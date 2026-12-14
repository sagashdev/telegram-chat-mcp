#!/usr/bin/env bash
# Установка telegram-chat-mcp одной командой: ./install.sh
#
# Что делает:
#   1. ставит uv (менеджер Python-программ), если его нет — без sudo, в домашнюю папку;
#   2. ставит telegram-chat-mcp из этой папки (повторный запуск — обновление);
#   3. добавляет ~/.local/bin в PATH, если его там нет;
#   4. добавляет «Telegram Chat MCP» в меню приложений (Linux);
#   5. открывает окно настройки.
#
# Ключи: --no-setup — не открывать окно настройки в конце.
set -euo pipefail

say()  { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

RUN_SETUP=1
for arg in "$@"; do
  case "$arg" in
    --no-setup) RUN_SETUP=0 ;;
    -h|--help) sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) fail "Неизвестный ключ: $arg (есть только --no-setup)" ;;
  esac
done

# Папка проекта — та, где лежит этот скрипт.
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
[ -f "$PROJECT_DIR/pyproject.toml" ] || fail "Запустите скрипт из папки проекта: cd telegram-chat-mcp && ./install.sh"

case "$(uname -s)" in
  Linux)  ;;
  Darwin) say "macOS: всё, кроме расписания архива (архив — кнопкой «Архивировать сейчас»)." ;;
  *)      fail "Поддерживаются Linux и macOS." ;;
esac

# 1. uv
if ! command -v uv >/dev/null 2>&1; then
  say "Ставлю uv (https://docs.astral.sh/uv/)…"
  command -v curl >/dev/null 2>&1 || fail "Нужен curl: установите его (sudo apt install curl) и повторите."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
  command -v uv >/dev/null 2>&1 || fail "uv не найден после установки — откройте новый терминал и повторите."
fi
ok "uv $(uv --version | awk '{print $2}')"

# 2. Программа (--reinstall: повторный запуск ставит свежую версию из папки)
say "Ставлю telegram-chat-mcp…"
uv tool install --reinstall --quiet "$PROJECT_DIR"
BIN_DIR="$(uv tool dir --bin)"
ok "Команды установлены в $BIN_DIR: tgchat-setup, tgchat-archive, tgchat-search, tgchat-login, tgchat-mcp"

# 3. PATH
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *)
    uv tool update-shell >/dev/null 2>&1 || true
    export PATH="$BIN_DIR:$PATH"
    say "Папка $BIN_DIR добавлена в PATH — в новых терминалах команды будут доступны сразу."
    ;;
esac

# 4. Ярлык в меню приложений
if [ "$(uname -s)" = Linux ]; then
  "$BIN_DIR/tgchat-setup" --install-shortcut >/dev/null && ok "В меню приложений: «Telegram Chat MCP»"
fi

# 5. Окно настройки
if [ "$RUN_SETUP" = 1 ]; then
  say "Открываю окно настройки. Если окно не появилось — откройте ссылку ниже в браузере."
  exec "$BIN_DIR/tgchat-setup"
fi
ok "Готово. Окно настройки: «Telegram Chat MCP» в меню или tgchat-setup"
