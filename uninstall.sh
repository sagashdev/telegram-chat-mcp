#!/usr/bin/env bash
# Удаление telegram-chat-mcp: ./uninstall.sh
#
# Что делает (сначала покажет план и спросит):
#   1. выключает и удаляет таймер архива;
#   2. убирает сервер и разрешения из профилей Claude Code;
#   3. выходит из Telegram (устройство пропадает из списка) и удаляет ключи, сессию, настройки;
#   4. удаляет ярлык в меню, вложения, профиль окна и саму программу.
# Архив переписки и модель распознавания речи — только если ответите «да».
#
# Ключи: --yes — без вопросов (архив и модель сохраняются).
set -euo pipefail

say()  { printf '\033[1;34m▸\033[0m %s\n' "$*"; }
ok()   { printf '\033[1;32m✓\033[0m %s\n' "$*"; }
fail() { printf '\033[1;31m✗\033[0m %s\n' "$*" >&2; exit 1; }

case "${1:-}" in
  ""|--yes) ;;
  -h|--help) sed -n '2,12p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  *) fail "Неизвестный ключ: $1 (есть только --yes)" ;;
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
[ -n "$UNINSTALL" ] || fail "telegram-chat-mcp не установлен (команда tgchat-uninstall не найдена)."

# 1–4: всё, кроме самой программы. Отказ или ошибка — программу не трогаем.
"$UNINSTALL" "$@" || fail "Удаление прервано — программа оставлена, можно повторить ./uninstall.sh"

# Сама программа
if command -v uv >/dev/null 2>&1 && uv tool list 2>/dev/null | grep -q '^telegram-chat-mcp '; then
  uv tool uninstall telegram-chat-mcp >/dev/null
  ok "Программа удалена"
fi
if [ -d "$PROJECT_DIR/.venv" ] && [ "$UNINSTALL" = "$PROJECT_DIR/.venv/bin/tgchat-uninstall" ]; then
  say "Окружение разработчика $PROJECT_DIR/.venv оставлено — удалите папку проекта сами, если не нужна."
fi
ok "telegram-chat-mcp удалён"
