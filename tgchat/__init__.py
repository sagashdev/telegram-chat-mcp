"""telegram-chat-mcp: read, search and send messages in allowed Telegram chats."""

from importlib.metadata import PackageNotFoundError, version

try:
    # The single source of the version number is pyproject.toml.
    __version__ = version("telegram-chat-mcp")
except PackageNotFoundError:  # running from sources without installation
    __version__ = "0.0.0+dev"
