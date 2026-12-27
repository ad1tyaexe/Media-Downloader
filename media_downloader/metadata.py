"""URL validation, media information extraction and formatting helpers."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from urllib.parse import urlparse

import yt_dlp
from yt_dlp.extractor import gen_extractor_classes

from .errors import MediaError, QuietLogger, media_errors


# --------------------------------------------------------------------------
# URLs and extraction
# --------------------------------------------------------------------------

def validate_url(url: str) -> str:
    """Return the cleaned URL or raise MediaError."""
    url = (url or "").strip()
    if not url:
        raise MediaError("No URL was entered.")
    if any(char.isspace() for char in url):
        raise MediaError("A URL cannot contain spaces.")
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise MediaError(
            "That does not look like a valid URL. It must start with http:// or https://"
        )
    if parsed.username is not None or parsed.password is not None:
        # The link is stored in the history and the queue database, so credentials
        # must never be part of it.
        raise MediaError(
            "The URL contains a user name or password. Remove them from the link; "
            "this tool does not store credentials."
        )
    return url


def has_site_extractor(url: str) -> bool:
    """True if yt-dlp has an extractor made for this website (not just the generic one)."""
    if not url:
        return False
    for extractor in gen_extractor_classes():
        if extractor.ie_key() != "Generic" and extractor.suitable(url):
            return True
    return False


def is_playlist(info: dict[str, Any]) -> bool:
    return info.get("_type") in ("playlist", "multi_video") or info.get("entries") is not None


def fetch_info(url: str, allow_playlist: bool = False) -> dict[str, Any]:
    """Extract media information without downloading anything."""
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": not allow_playlist,
        "extract_flat": "in_playlist",
        "socket_timeout": 30,
        "logger": QuietLogger(),
    }
    with media_errors(), yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
        if info is None:
            raise MediaError("No media information could be found at this link.")
        return ydl.sanitize_info(info)


def load_media(url: str, allow_playlist: bool = False) -> dict[str, Any]:
    """Validate the URL, check site support and return the media information."""
    url = validate_url(url)
    info = fetch_info(url, allow_playlist)
    if is_playlist(info) and not allow_playlist:
        raise MediaError(
            "This link is a playlist, not a single video. Use the playlist option instead."
        )
    return info


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------

def format_duration(seconds: float | int | None) -> str:
    if not seconds:
        return "unknown"
    seconds = int(seconds)
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(size: float | int | None, approximate: bool = True) -> str:
    if not size:
        return "-"
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            text = f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
            return f"~{text}" if approximate else text
        value /= 1024
    return "-"


def format_date(value: Any) -> str:
    """Turn a yt-dlp upload_date ('YYYYMMDD') or timestamp into 'YYYY-MM-DD'."""
    if value in (None, ""):
        return "unknown"
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value).strftime("%Y-%m-%d")
        except (OverflowError, OSError, ValueError):
            return "unknown"
    text = str(value).strip()
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:8]}"
    return text


def website_label(info: dict[str, Any]) -> str:
    return str(info.get("extractor_key") or info.get("extractor") or "unknown")


def _size_of(fmt: dict[str, Any]) -> int | None:
    return fmt.get("filesize") or fmt.get("filesize_approx")


# --------------------------------------------------------------------------
# Formats, resolutions, codecs, audio streams and subtitles
# --------------------------------------------------------------------------

def _codec_name(value: str | None) -> str:
    if not value or value == "none":
        return "-"
    return value.split(".")[0]


def video_resolutions(info: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per available video height, highest first."""
    formats = info.get("formats") or []
    audio_sizes = [
        _size_of(fmt) or 0
        for fmt in formats
        if fmt.get("vcodec") == "none" and fmt.get("acodec") not in (None, "none")
    ]
    audio_size = max(audio_sizes, default=0)

    by_height: dict[int, list[dict[str, Any]]] = {}
    for fmt in formats:
        if fmt.get("vcodec") == "none" or not fmt.get("height"):
            continue
        by_height.setdefault(int(fmt["height"]), []).append(fmt)

    rows: list[dict[str, Any]] = []
    for height in sorted(by_height, reverse=True):
        group = by_height[height]
        best = max(group, key=lambda fmt: fmt.get("tbr") or 0)
        size = _size_of(best)
        if size and best.get("acodec") in (None, "none"):
            size += audio_size  # video-only stream: it gets merged with audio
        rows.append(
            {
                "height": height,
                "fps": max((fmt.get("fps") or 0 for fmt in group), default=0) or None,
                "containers": sorted({fmt.get("ext") for fmt in group if fmt.get("ext")}),
                "codec": _codec_name(best.get("vcodec")),
                "codecs": sorted({_codec_name(fmt.get("vcodec")) for fmt in group} - {"-"}),
                "size": size,
            }
        )
    return rows


def list_formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    """All downloadable formats, as simple dictionaries for display."""
    rows: list[dict[str, Any]] = []
    for fmt in info.get("formats") or []:
        vcodec, acodec = fmt.get("vcodec"), fmt.get("acodec")
        if vcodec == "none" and acodec == "none":
            continue  # storyboards and other non-media entries
        if vcodec == "none":
            resolution = "audio only"
        elif fmt.get("height"):
            resolution = f"{fmt.get('width') or '?'}x{fmt['height']}"
        else:
            resolution = fmt.get("resolution") or "-"
        rows.append(
            {
                "id": str(fmt.get("format_id", "")),
                "ext": fmt.get("ext") or "-",
                "resolution": resolution,
                "fps": fmt.get("fps"),
                "vcodec": _codec_name(vcodec),
                "acodec": _codec_name(acodec),
                "size": _size_of(fmt),
                "note": fmt.get("format_note") or "",
                "has_video": vcodec != "none",
                "has_audio": acodec != "none",
            }
        )
    return rows


def list_audio_streams(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Audio-only formats (the streams an audio download can start from)."""
    rows: list[dict[str, Any]] = []
    for fmt in info.get("formats") or []:
        if fmt.get("vcodec") != "none" or fmt.get("acodec") in (None, "none"):
            continue
        rows.append(
            {
                "id": str(fmt.get("format_id", "")),
                "ext": fmt.get("ext") or "-",
                "codec": _codec_name(fmt.get("acodec")),
                "bitrate": fmt.get("abr") or fmt.get("tbr"),
                "sample_rate": fmt.get("asr"),
                "channels": fmt.get("audio_channels") or fmt.get("channels"),
                "size": _size_of(fmt),
                "note": fmt.get("format_note") or "",
            }
        )
    return rows


def list_codecs(info: dict[str, Any]) -> dict[str, list[str]]:
    """Codec families available for video and audio streams."""
    video: set[str] = set()
    audio: set[str] = set()
    for fmt in info.get("formats") or []:
        vcodec, acodec = _codec_name(fmt.get("vcodec")), _codec_name(fmt.get("acodec"))
        if vcodec != "-":
            video.add(vcodec)
        if acodec != "-":
            audio.add(acodec)
    if not video and info.get("vcodec"):
        video.add(_codec_name(info.get("vcodec")))
    if not audio and info.get("acodec"):
        audio.add(_codec_name(info.get("acodec")))
    return {"video": sorted(video), "audio": sorted(audio)}


def list_subtitles(info: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    """Subtitles split into {"manual": {...}, "auto": {...}}, keyed by language code."""

    def collect(source: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for lang, entries in (source or {}).items():
            if lang == "live_chat" or not entries:
                continue
            result[lang] = {
                "name": next((e.get("name") for e in entries if e.get("name")), ""),
                "exts": sorted({e.get("ext") for e in entries if e.get("ext")}),
            }
        return result

    return {
        "manual": collect(info.get("subtitles")),
        "auto": collect(info.get("automatic_captions")),
    }


def description(info: dict[str, Any], limit: int = 900) -> tuple[str, bool]:
    """Return (description, truncated)."""
    text = str(info.get("description") or "").strip()
    if not text:
        return "No description.", False
    if len(text) > limit:
        return text[:limit].rstrip() + " …", True
    return text, False
