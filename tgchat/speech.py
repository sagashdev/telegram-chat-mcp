"""Local voice transcription with faster-whisper: no external APIs, audio never leaves the computer.

Settings live in voice.json in the config folder; enabled on the "Voice" tab of the setup window.
The model is downloaded from Hugging Face on first use into the shared cache (~/.cache/huggingface),
the same one other faster-whisper programs use — it is not downloaded twice.
"""

import logging
import os
import threading
from pathlib import Path
from typing import Any, Optional

from tgchat import config

log = logging.getLogger(__name__)


# Model → (size shown in the window, description).
MODELS = {
    "base": ("~150 MB", "fast, more mistakes"),
    "small": ("~460 MB", "the sweet spot: good accuracy, a voice message takes seconds"),
    "medium": ("~1.5 GB", "more accurate, 2–3 times slower"),
}
LANGUAGES = {"": "detect automatically", "en": "English", "ru": "Russian", "kk": "Kazakh",
             "de": "German", "fr": "French", "es": "Spanish", "uk": "Ukrainian", "tr": "Turkish"}
DEFAULTS: dict[str, Any] = {"enabled": False, "model": "small", "language": "", "prompt": ""}

# A sample sentence in the speech language helps Whisper with punctuation; the user's words are appended.
BASE_PROMPTS = {"en": "Hi. This is a voice message from a Telegram chat.",
                "ru": "Привет. Это голосовое сообщение из переписки в Telegram."}
MAX_PROMPT_CHARS = 400


class SpeechError(config.ConfigError):
    """A transcription error — its text goes to the user and to Claude."""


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
        raise SpeechError(f"Unknown model \"{model}\". Available: {', '.join(MODELS)}.")
    if language not in LANGUAGES:
        raise SpeechError(f"Unknown language \"{language}\".")
    settings = {"enabled": bool(raw.get("enabled")), "model": model, "language": language,
                "prompt": " ".join(str(raw.get("prompt", "")).split())[:MAX_PROMPT_CHARS]}
    config.save_json(config.VOICE_SETTINGS_FILE, settings)
    return settings


def is_enabled() -> bool:
    return load_settings()["enabled"]


def _repo(model: str) -> str:
    return f"Systran/faster-whisper-{model}"


def model_cached(model: str) -> bool:
    """Whether the model is downloaded (present in the Hugging Face cache)."""
    try:
        from huggingface_hub import try_to_load_from_cache
    except ImportError:
        return False
    found = try_to_load_from_cache(_repo(model), "model.bin")
    return isinstance(found, str) and os.path.exists(found)


def is_transcribable(message: Any) -> bool:
    """A voice message, video message or audio file."""
    return bool(message.voice or message.video_note or message.audio)


class Transcriber:
    """Loads the model lazily on first transcription and keeps it in process memory."""

    def __init__(self, settings: Optional[dict[str, Any]] = None) -> None:
        self.settings = settings or load_settings()
        self._model = None
        self._lock = threading.Lock()  # the model is not thread-safe — one file at a time

    def load(self) -> None:
        """Loads the model (downloads it on first call)."""
        with self._lock:
            self._load()

    def _load(self):
        if self._model is None:
            try:
                from faster_whisper import WhisperModel
            except ImportError as exc:
                raise SpeechError("faster-whisper is not installed — reinstall the program: ./install.sh") from exc
            threads = max(1, (os.cpu_count() or 2) // 2)
            log.info("Loading Whisper model %s…", self.settings["model"])
            try:
                self._model = WhisperModel(self.settings["model"], device="cpu", compute_type="int8",
                                           cpu_threads=threads)
            except Exception as exc:  # noqa: BLE001 — network, disk, Hugging Face
                raise SpeechError(f"Could not load Whisper model \"{self.settings['model']}\": "
                                  f"{type(exc).__name__}: {exc}") from exc
        return self._model

    def transcribe(self, path: Path) -> str:
        """Text from audio or video (its sound track). An empty string means no speech."""
        prompt = " ".join(p for p in (BASE_PROMPTS.get(self.settings["language"], ""),
                                     self.settings["prompt"]) if p) or None
        with self._lock:
            model = self._load()
            try:
                segments, _ = model.transcribe(str(path), language=self.settings["language"] or None,
                                               beam_size=5, vad_filter=True, initial_prompt=prompt)
                return " ".join(s.text.strip() for s in segments).strip()
            except Exception as exc:  # noqa: BLE001 — broken file, unknown format
                raise SpeechError(f"Could not transcribe {path.name}: {type(exc).__name__}: {exc}") from exc


class ModelDownload:
    """Background model download from the setup window, so the first transcription does not wait."""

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
            except Exception as exc:  # noqa: BLE001 — shown in the window
                self.state, self.error = "error", str(exc)

        self._thread = threading.Thread(target=job, name="whisper-download", daemon=True)
        self._thread.start()


def info(download: Optional[ModelDownload] = None) -> dict[str, Any]:
    """State for the setup window."""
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
