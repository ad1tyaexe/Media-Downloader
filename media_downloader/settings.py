"""Persistent user settings.

Settings are stored in ``settings.json`` in the user config directory
(``$XDG_CONFIG_HOME/media-downloader`` or ``~/.config/media-downloader``).
Every value is validated before it is saved. A damaged settings file never
stops the program: the defaults are used and a warning is available through
``last_warning()``.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from . import storage
from .errors import MediaError

FILENAME = "settings.json"

VIDEO_QUALITIES = "best or a height such as 720 or 1080"
VIDEO_FORMATS = ("mp4", "mkv", "auto")
AUDIO_FORMATS = ("mp3", "m4a", "wav", "flac", "opus", "original")
AUDIO_BITRATES = ("128", "192", "256", "320")
THEMES = ("default", "high-contrast", "mono")
MIN_CONCURRENCY = 1
MAX_CONCURRENCY = 8
DEFAULT_TEMPLATE = "%(title).180B.%(ext)s"

# Ordered: this order is used by the Settings manager and the documentation.
DEFAULTS: dict[str, Any] = {
    "default_download_dir": "~/Downloads",
    "default_video_quality": "best",
    "default_video_format": "mp4",
    "default_audio_format": "mp3",
    "default_audio_bitrate": "192",
    "preferred_subtitle_language": "en",
    "filename_template": DEFAULT_TEMPLATE,
    "terminal_theme": "default",
    "max_concurrent_downloads": 2,
    "playlist_skip_existing": True,
    "playlist_embed_metadata": True,
    "confirm_downloads": True,
}

DESCRIPTIONS: dict[str, str] = {
    "default_download_dir": "Default folder for downloads",
    "default_video_quality": "Default video quality (best or a height such as 720)",
    "default_video_format": "Default video container (mp4, mkv or auto)",
    "default_audio_format": "Default audio format (mp3, m4a, wav, flac, opus or original)",
    "default_audio_bitrate": "Default audio bitrate in kbps (128, 192, 256 or 320)",
    "preferred_subtitle_language": "Preferred subtitle language code (for example en)",
    "filename_template": "Default yt-dlp filename template",
    "terminal_theme": "Terminal colour theme (default, high-contrast or mono)",
    "max_concurrent_downloads": "Maximum number of downloads that run at the same time (1-8)",
    "playlist_skip_existing": "Skip playlist videos that were already downloaded (true/false)",
    "playlist_embed_metadata": "Embed metadata in playlist downloads by default (true/false)",
    "confirm_downloads": "Ask for confirmation before an interactive download starts (true/false)",
}

_KEYS = tuple(DEFAULTS)
_BOOL_KEYS = ("playlist_skip_existing", "playlist_embed_metadata", "confirm_downloads")

_warning: str | None = None


def settings_path() -> Path:
    return storage.config_dir() / FILENAME


def last_warning() -> str | None:
    """Warning from the most recent ``load`` call (for example a damaged file)."""
    return _warning


# --------------------------------------------------------------------------
# Validation
# --------------------------------------------------------------------------

def _validate_template(value: str) -> str:
    # Imported lazily: engine imports settings too.
    from .engine import DEFAULT_TEMPLATE as engine_default, validate_template

    text = str(value).strip()
    if text == DEFAULT_TEMPLATE:
        return engine_default
    return validate_template(text)


def validate(key: str, value: Any) -> Any:
    """Validate and normalise one setting. Raises MediaError for bad values."""
    if key not in DEFAULTS:
        raise MediaError(f"Unknown setting '{key}'. Valid settings: {', '.join(_KEYS)}.")
    if key in _BOOL_KEYS:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("true", "yes", "1", "on"):
            return True
        if text in ("false", "no", "0", "off"):
            return False
        raise MediaError(f"'{value}' is not a true/false value for {key}. Use true or false.")

    if key == "max_concurrent_downloads":
        if isinstance(value, bool):
            raise MediaError(f"{key} must be a whole number from {MIN_CONCURRENCY} to {MAX_CONCURRENCY}.")
        try:
            number = int(str(value).strip())
        except (TypeError, ValueError):
            raise MediaError(
                f"'{value}' is not a number for {key}. Use a number from {MIN_CONCURRENCY} to {MAX_CONCURRENCY}."
            ) from None
        if not MIN_CONCURRENCY <= number <= MAX_CONCURRENCY:
            raise MediaError(
                f"{key} must be from {MIN_CONCURRENCY} to {MAX_CONCURRENCY}. "
                "This prevents an unlimited number of simultaneous downloads."
            )
        return number

    text = str(value).strip()
    if key == "default_download_dir":
        if not text:
            raise MediaError("The default download folder cannot be empty.")
        if "\x00" in text:
            raise MediaError("That folder path is not valid.")
        expanded = Path(os.path.expandvars(text)).expanduser()
        if expanded.exists() and not expanded.is_dir():
            raise MediaError(f"'{expanded}' is a file, not a folder. Choose another folder.")
        return text
    if key == "default_video_quality":
        lowered = text.lower()
        if lowered in ("best", "auto", ""):
            return "best"
        number = lowered.removesuffix("p")
        if not number.isdigit() or not 16 <= int(number) <= 8640:
            raise MediaError(f"'{value}' is not a valid video quality. Use 'best' or a height such as 720.")
        return str(int(number))
    if key == "default_video_format":
        lowered = text.lower()
        if lowered not in VIDEO_FORMATS:
            raise MediaError(f"'{value}' is not a valid video format. Choose from: {', '.join(VIDEO_FORMATS)}.")
        return lowered
    if key == "default_audio_format":
        lowered = text.lower()
        if lowered not in AUDIO_FORMATS:
            raise MediaError(f"'{value}' is not a valid audio format. Choose from: {', '.join(AUDIO_FORMATS)}.")
        return lowered
    if key == "default_audio_bitrate":
        lowered = text.lower().removesuffix("k")
        if lowered not in AUDIO_BITRATES:
            raise MediaError(
                f"'{value}' is not a valid audio bitrate. Choose from: {', '.join(AUDIO_BITRATES)} (kbps)."
            )
        return lowered
    if key == "preferred_subtitle_language":
        if not text or any(char.isspace() or char == "," for char in text):
            raise MediaError("Enter one language code without spaces, for example en or en-US.")
        return text
    if key == "filename_template":
        return _validate_template(text)
    if key == "terminal_theme":
        lowered = text.lower()
        if lowered not in THEMES:
            raise MediaError(f"'{value}' is not a valid theme. Choose from: {', '.join(THEMES)}.")
        return lowered
    raise MediaError(f"Unknown setting '{key}'.")  # pragma: no cover - guarded above


def parse_value(key: str, value: str) -> Any:
    """Parse a value typed on the command line ('720p' -> '720', 'yes' -> True)."""
    return validate(key, value)


# --------------------------------------------------------------------------
# Reading and writing
# --------------------------------------------------------------------------

def load() -> dict[str, Any]:
    """All settings with defaults filled in. Never raises for a bad file."""
    global _warning
    _warning = None
    values = dict(DEFAULTS)
    path = settings_path()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return values
    except OSError as exc:
        _warning = f"Could not read the settings file '{path}': {exc}. Defaults are used."
        return values
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        _warning = f"The settings file '{path}' is damaged. Defaults are used; save a setting to repair it."
        return values
    if not isinstance(data, dict):
        _warning = f"The settings file '{path}' has the wrong format. Defaults are used."
        return values
    for key, value in data.items():
        if key not in DEFAULTS:
            continue
        try:
            values[key] = validate(key, value)
        except MediaError:
            _warning = f"The saved value for '{key}' is not valid. The default is used."
    return values


def get(key: str) -> Any:
    """The current value of one setting."""
    return load()[key]


def all_values() -> dict[str, Any]:
    return load()


def save(values: dict[str, Any]) -> None:
    """Write all settings atomically (unique temporary file, then rename)."""
    global _warning
    path = settings_path()
    temp_name: str | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(values, indent=2, sort_keys=False) + "\n"
        fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
        temp_name = None
    except OSError as exc:
        raise MediaError(f"Could not save settings to '{path}': {exc}") from exc
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
    _warning = None


def set_value(key: str, value: Any) -> Any:
    """Validate and save one setting. Returns the stored value."""
    clean = validate(key, value)
    values = load()
    values[key] = clean
    save(values)
    if key == "terminal_theme":
        _apply_console_theme()
    return clean


def update(changes: dict[str, Any]) -> dict[str, Any]:
    values = load()
    for key, value in changes.items():
        values[key] = validate(key, value)
    save(values)
    if "terminal_theme" in changes:
        _apply_console_theme()
    return values


def reset() -> dict[str, Any]:
    """Restore every setting to its default value."""
    values = dict(DEFAULTS)
    save(values)
    _apply_console_theme()
    return values


def is_default(key: str) -> bool:
    return load()[key] == DEFAULTS[key]


def _apply_console_theme() -> None:
    """Rebuild the shared console and prompt style after a theme change."""
    try:
        from . import console, prompts

        console.reset_console()
        prompts.reset_style()
    except Exception:  # pragma: no cover - the console is optional in tests
        pass
