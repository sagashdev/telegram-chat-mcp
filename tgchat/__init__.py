"""telegram-chat-mcp: чтение, поиск и отправка сообщений в разрешённых чатах Telegram."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Единственный источник номера версии — pyproject.toml.
    __version__ = version("telegram-chat-mcp")
except PackageNotFoundError:  # запуск из исходников без установки
    __version__ = "0.0.0+dev"
