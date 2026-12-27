"""Audio-only downloads (MP3, M4A, WAV, FLAC, OPUS or the original format)."""

from __future__ import annotations

import importlib.util
import subprocess
from functools import lru_cache
from pathlib import Path
from typing import Any

from rich.console import Console

from .engine import DownloadResult, output_template, resolve_output_dir, run_download
from .errors import MediaError
from .metadata import load_media, validate_url

AUDIO_FORMATS = ("mp3", "m4a", "wav", "flac", "opus", "original")
LOSSY_FORMATS = ("mp3", "m4a", "opus")
LOSSLESS_FORMATS = ("wav", "flac")
# Formats whose container can hold embedded cover art.
THUMBNAIL_FORMATS = ("mp3", "m4a", "flac", "opus")
AUDIO_QUALITIES = ("128", "192", "256", "320")  # kbps
DEFAULT_FORMAT = "mp3"
DEFAULT_QUALITY = "192"

# FFmpeg encoder needed for each converted output format
_ENCODERS = {
    "mp3": "libmp3lame",
    "m4a": "aac",
    "wav": "pcm_s16le",
    "flac": "flac",
    "opus": "libopus",
}
# Formats that need the optional 'mutagen' package to embed cover art (via yt-dlp).
_MUTAGEN_FORMATS = ("flac", "opus")


@lru_cache(maxsize=1)
def _available_encoders() -> frozenset[str]:
    try:
        output = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"],
            capture_output=True, text=True, timeout=30, check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return frozenset()  # cannot tell; let FFmpeg report problems if any
    return frozenset(line.split()[1] for line in output.splitlines() if len(line.split()) > 1)


@lru_cache(maxsize=1)
def supported_formats() -> tuple[str, ...]:
    """Audio formats this machine's FFmpeg can actually produce (plus 'original')."""
    encoders = _available_encoders()
    if not encoders:
        return AUDIO_FORMATS  # cannot tell; let FFmpeg report problems if any
    formats = [fmt for fmt in AUDIO_FORMATS if fmt == "original" or _ENCODERS[fmt] in encoders]
    return tuple(formats)


def normalize_format(fmt: str) -> str:
    value = (fmt or "").lower().strip()
    if value in ("best", "bestaudio", "original"):
        return "original"
    return value


def check_choices(fmt: str, quality: str) -> tuple[str, str]:
    """Validate audio format and bitrate. Returns the normalised pair."""
    fmt = normalize_format(fmt)
    quality = str(quality).lower().strip().removesuffix("k")
    if fmt not in AUDIO_FORMATS:
        raise MediaError(f"Unsupported audio format '{fmt}'. Choose from: {', '.join(AUDIO_FORMATS)}.")
    if fmt != "original" and fmt not in supported_formats():
        raise MediaError(f"Your FFmpeg build cannot create {fmt.upper()} files (encoder {_ENCODERS[fmt]} missing).")
    if quality not in AUDIO_QUALITIES:
        raise MediaError(f"Unsupported audio quality '{quality}'. Choose from: {', '.join(AUDIO_QUALITIES)} (kbps).")
    return fmt, quality


def audio_options(
    fmt: str = DEFAULT_FORMAT,
    quality: str = DEFAULT_QUALITY,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
) -> dict[str, Any]:
    """yt-dlp options that download the best audio and convert it with FFmpeg."""
    fmt, quality = check_choices(fmt, quality)
    options: dict[str, Any] = {"format": "bestaudio/best"}
    postprocessors: list[dict[str, Any]] = []

    if fmt == "original":
        if embed_thumbnail:
            raise MediaError(
                "The original audio format keeps the source container, which may not support cover art. "
                "Choose MP3, M4A, FLAC or OPUS to embed a thumbnail."
            )
    else:
        extract: dict[str, Any] = {"key": "FFmpegExtractAudio", "preferredcodec": fmt}
        if fmt not in LOSSLESS_FORMATS:  # WAV and FLAC are lossless, so bitrate does not apply
            extract["preferredquality"] = quality
        postprocessors.append(extract)

    if embed_thumbnail:
        if fmt == "wav":
            raise MediaError("WAV files cannot hold embedded cover art. Choose MP3, M4A, FLAC or OPUS.")
        if fmt in _MUTAGEN_FORMATS and importlib.util.find_spec("mutagen") is None:
            raise MediaError(
                f"Embedding cover art in {fmt.upper()} needs the 'mutagen' package. "
                "Install dependencies from the Dependency Manager or choose MP3 or M4A."
            )
        options["writethumbnail"] = True

    if embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
    if embed_thumbnail:
        postprocessors.append({"key": "EmbedThumbnail"})

    if postprocessors:
        options["postprocessors"] = postprocessors
    return options


def prepare_audio(
    url: str,
    fmt: str = DEFAULT_FORMAT,
    quality: str = DEFAULT_QUALITY,
    filename: str | None = None,
    info: dict[str, Any] | None = None,
    *,
    output_dir: str | Path | None = None,
    template: str | None = None,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Validate choices and build yt-dlp options. Returns (url, options, info)."""
    url = validate_url(url)
    options = audio_options(fmt, quality, embed_metadata=embed_metadata, embed_thumbnail=embed_thumbnail)
    output_template(filename, template)  # validate naming before any network access
    if info is None:
        info = load_media(url)
    options["outtmpl"] = output_template(filename, template)
    if output_dir is not None:
        options["paths"] = {"home": str(resolve_output_dir(output_dir))}
    return url, options, info


def download_audio(
    url: str,
    fmt: str = DEFAULT_FORMAT,
    quality: str = DEFAULT_QUALITY,
    filename: str | None = None,
    info: dict[str, Any] | None = None,
    console: Console | None = None,
    *,
    output_dir: str | Path | None = None,
    template: str | None = None,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
    monitor: Any = None,
    control: Any = None,
    show_progress: bool | None = None,
    history_request: Any = None,
) -> DownloadResult:
    """Download only the audio of a video to the output folder."""
    url, options, info = prepare_audio(
        url,
        fmt=fmt,
        quality=quality,
        filename=filename,
        info=info,
        output_dir=output_dir,
        template=template,
        embed_metadata=embed_metadata,
        embed_thumbnail=embed_thumbnail,
    )
    result = run_download(
        url, options, console, monitor=monitor, control=control, show_progress=show_progress
    )
    if history_request is not None:
        from . import history

        history.record_result(history_request, result, title=result.info.get("title") or info.get("title"))
    return result
