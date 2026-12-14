"""Расшифровка голосовых локально через faster-whisper: без внешних API, звук не покидает компьютер.

Настройки — voice.json в папке конфига; включаются во вкладке «Голосовые» окна настройки.
Модель скачивается с Hugging Face при первом использовании в общий кеш (~/.cache/huggingface),
тот же, что у других программ на faster-whisper — повторно не качается.
"""

import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

from tgchat import config

log = logging.getLogger(__name__)


# Модель → (размер для подсказки в окне, описание).
MODELS = {
    "base": ("~150 МБ", "быстрая, ошибается чаще"),
    "small": ("~460 МБ", "оптимум: хорошо понимает речь, голосовое — за несколько секунд"),
    "medium": ("~1,5 ГБ", "точнее, в 2–3 раза медленнее"),
}
LANGUAGES = {"ru": "русский", "kk": "казахский", "en": "английский", "": "определять сам"}
DEFAULTS: dict[str, Any] = {"enabled": False, "model": "small", "language": "ru", "prompt": ""}

# Образец текста для Whisper: с ним модель ставит знаки препинания. Слова пользователя дописываются.
BASE_PROMPT = "Привет. Это голосовое сообщение из переписки в Telegram."
MAX_PROMPT_CHARS = 400


class SpeechError(config.ConfigError):
    """Ошибка расшифровки — текст уходит пользователю и Claude."""


def load_settings() -> dict[str, Any]:
    data = config.load_json(config.VOICE_SETTINGS_FILE, {})
    settings = {**DEFAULTS, **{k: v for k, v in data.items() if k in DEFAULTS}}
    if settings["model"] not in MODELS:
        settings["model"] = DEFAULTS["model"]
    if settings["language"] not in LANGUAGES:
        settings["language"] = DEFAULTS["language"]
    return settings


def save_settings(raw: dict[str, Any]) -> dict[str, Any]:
    model = str(raw.get("model", DEFAULTS["model"]))
    language = str(raw.get("language", DEFAULTS["language"]))
    if model not in MODELS:
        raise SpeechError(f"Неизвестная модель «{model}». Есть: {', '.join(MODELS)}.")
    if language not in LANGUAGES:
        raise SpeechError(f"Неизвестный язык «{language}».")
    settings = {"enabled": bool(raw.get("enabled")), "model": model, "language": language,
                "prompt": " ".join(str(raw.get("prompt", "")).split())[:MAX_PROMPT_CHARS]}
    config.save_json(config.VOICE_SETTINGS_FILE, settings)
    return settings


def is_enabled() -> bool:
    return load_settings()["enabled"]


def _repo(model: str) -> str:
    return f"Systran/faster-whisper-{model}"


def model_cached(model: str) -> bool:
    """Скачана ли модель (есть в кеше Hugging Face)."""
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    found = try_to_load_from_cache(_repo(model), "model.bin")
    return isinstance(found, str) and os.path.exists(found)


def is_transcribable(message: Any) -> bool:
    """Голосовое, кружочек или аудиофайл."""
    return bool(message.voice or message.video_note or message.audio)


class Transcriber:
    """Лениво загружает модель при первой расшифровке и держит её в памяти процесса."""

    def __init__(self, settings: Optional[dict[str, Any]] = None) -> None:
        self.settings = settings or load_settings()
        self._model = None
        self._lock = threading.Lock()  # модель не потокобезопасна — по одному файлу

    def load(self) -> None:
        """Загружает модель (при первом вызове — скачивает)."""
        with self._lock:
            self._load()

    def _load(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise SpeechError("Не установлен faster-whisper — переустановите программу: ./install.sh") from exc
            threads = max(1, (os.cpu_count() or 2) // 2)
            log.info("Загружаю модель Whisper %s…", self.settings["model"])
            try:
                self._model = WhisperModel(self.settings["model"], device="cpu", compute_type="int8",
                                           cpu_threads=threads)
            except Exception as exc:  # noqa: BLE001 — сеть, диск, Hugging Face
                raise SpeechError(f"Не удалось загрузить модель Whisper «{self.settings['model']}»: "
                                  f"{type(exc).__name__}: {exc}") from exc
        return self._model

    def transcribe(self, path: Path) -> str:
        """Текст из аудио или видео (берётся звуковая дорожка). Пустая строка — речи нет."""
        prompt = BASE_PROMPT + (" " + self.settings["prompt"] if self.settings["prompt"] else "")
        with self._lock:
            model = self._load()
            try:
                segments, _ = model.transcribe(str(path), language=self.settings["language"] or None,
                                               beam_size=5, vad_filter=True, initial_prompt=prompt)
                return " ".join(s.text.strip() for s in segments).strip()
            except Exception as exc:  # noqa: BLE001 — битый файл, неизвестный формат
                raise SpeechError(f"Не удалось расшифровать {path.name}: {type(exc).__name__}: {exc}") from exc


class ModelDownload:
    """Фоновая загрузка модели из окна настройки, чтобы первая расшифровка не ждала скачивания."""

    def __init__(self) -> None:
        self.state = ""      # "" | "running" | "done" | "error"
        self.model = ""
        self.error = ""
        self._thread: Optional[threading.Thread] = None

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self, settings: dict[str, Any]) -> None:
        if self.running() or model_cached(settings["model"]):
            return
        self.state, self.model, self.error = "running", settings["model"], ""

        def job() -> None:
            try:
                Transcriber(settings).load()
                self.state = "done"
            except Exception as exc:  # noqa: BLE001 — показать в окне
                self.state, self.error = "error", str(exc)

        self._thread = threading.Thread(target=job, name="whisper-download", daemon=True)
        self._thread.start()


def info(download: Optional[ModelDownload] = None) -> dict[str, Any]:
    """Состояние для окна настройки."""
    settings = load_settings()
    try:
        import faster_whisper  # noqa: F401
        installed = True
    except ImportError:
        installed = False
    return {
        "settings": settings,
        "installed": installed,
        "cached": {m: model_cached(m) for m in MODELS},
        "models": {m: {"size": s, "about": a} for m, (s, a) in MODELS.items()},
        "languages": LANGUAGES,
        "download": {"state": download.state, "model": download.model, "error": download.error}
        if download else {"state": ""},
    }
