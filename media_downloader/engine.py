"""Shared download engine: output handling and yt-dlp runs with progress.

Video, audio, playlist and subtitle downloads all go through ``run_download``.
``run_download`` can draw its own Rich progress display (direct commands and
interactive flows) or report structured monitor events (download queue).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yt_dlp
from rich.console import Console
from rich.markup import escape
from rich.progress import (
    BarColumn,
    DownloadColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
    TransferSpeedColumn,
)
from rich.table import Column

from .console import get_console, spinner_name, symbol
from .errors import MediaError, QuietLogger, media_errors
from .metadata import load_media, validate_url

# Extensions people may type at the end of a custom filename; yt-dlp adds the real one.
_KNOWN_EXTENSIONS = {
    ".mp4", ".mkv", ".webm", ".mov", ".mp3", ".m4a", ".wav", ".flac", ".opus", ".srt", ".vtt",
}

DEFAULT_TEMPLATE = "%(title).180B.%(ext)s"

_PROCESSING_LABELS = {
    "Merger": "Merging video and audio",
    "ExtractAudio": "Converting audio",
    "FFmpegExtractAudio": "Converting audio",
    "SubtitlesConvertor": "Converting subtitles",
    "FFmpegSubtitlesConvertor": "Converting subtitles",
    "VideoRemuxer": "Remuxing video",
    "FFmpegVideoRemuxer": "Remuxing video",
    "VideoConvertor": "Converting video",
    "FFmpegVideoConvertor": "Converting video",
    "Metadata": "Embedding metadata",
    "FFmpegMetadata": "Embedding metadata",
    "EmbedThumbnail": "Embedding thumbnail",
    "EmbedSubtitle": "Embedding subtitles",
    "FFmpegEmbedSubtitle": "Embedding subtitles",
    "ThumbnailsConvertor": "Converting thumbnail",
}

_ALREADY_REPORTED = {"MoveFiles"}

# monitor(event) receives dictionaries like:
#   {"event": "progress", "status": "downloading", "title": ..., "label": ...,
#    "index": 2, "count": 5, "downloaded": 100, "total": 500, "percent": 20.0,
#    "speed": 50.0, "eta": 8.0}
#   {"event": "stage", "stage": "Merging video and audio", "status": "started"}
#   {"event": "entry_done", "title": ..., "index": 2, "count": 5}
Monitor = Callable[[dict[str, Any]], None]
# control() is called often during a download; it raises DownloadPaused or
# DownloadCancelled when the user stops the download.
Control = Callable[[], None]


@dataclass
class DownloadResult:
    files: list[Path] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)
    skipped: int = 0  # entries that were already downloaded (playlist archive)


# --------------------------------------------------------------------------
# Paths, filenames and templates
# --------------------------------------------------------------------------

def default_output_dir() -> Path:
    """The configured default download folder (``~/Downloads`` by default)."""
    from . import settings

    configured = settings.get("default_download_dir") or "~/Downloads"
    path = Path(os.path.expandvars(configured)).expanduser()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise MediaError(f"Could not create the download folder '{path}': {exc}") from exc
    return path


# Name used by V1; kept for compatibility.
downloads_dir = default_output_dir


def expand_path(value: str | Path) -> Path:
    """Expand ~ and environment variables in a user-supplied path."""
    text = str(value).strip()
    if not text:
        raise MediaError("No folder was entered.")
    if "\x00" in text:
        raise MediaError("That path is not valid.")
    return Path(os.path.expandvars(text)).expanduser()


def resolve_output_dir(path: str | Path | None = None) -> Path:
    """Validate an output folder and create it when needed."""
    if path is None or str(path).strip() == "":
        return default_output_dir()
    folder = expand_path(path)
    try:
        if folder.exists():
            if not folder.is_dir():
                raise MediaError(f"'{folder}' is a file, not a folder. Choose another output folder.")
        else:
            folder.mkdir(parents=True, exist_ok=True)
    except MediaError:
        raise
    except OSError as exc:
        raise MediaError(f"Could not create the output folder '{folder}': {exc}") from exc
    if not os.access(folder, os.W_OK | os.X_OK):
        raise MediaError(f"You do not have write permission for '{folder}'. Choose another output folder.")
    return folder.resolve()


def safe_filename(name: str | None) -> str | None:
    """Make a user-typed filename safe: no folders, no template codes, no extension."""
    if name is None or not name.strip():
        return None
    cleaned = yt_dlp.utils.sanitize_filename(name.strip())
    cleaned = cleaned.strip(" .")
    for extension in _KNOWN_EXTENSIONS:
        if cleaned.lower().endswith(extension):
            cleaned = cleaned[: -len(extension)].rstrip(" .")
            break
    if not cleaned:
        raise MediaError("The filename you entered is not valid.")
    return cleaned.replace("%", "%%")  # '%' would be read as a yt-dlp template code


def validate_template(template: str) -> str:
    """Validate a yt-dlp output template typed by the user."""
    text = (template or "").strip()
    if not text:
        raise MediaError("The filename template is empty.")
    if "\x00" in text:
        raise MediaError("The filename template contains an invalid character.")
    if "%(" not in text or ")" not in text:
        raise MediaError(
            "A template needs at least one yt-dlp field, for example %(title)s.%(ext)s"
        )
    if text.startswith(("/", "~")):
        raise MediaError("A template must be relative to the output folder, not an absolute path.")
    parts = text.replace("\\", "/").split("/")
    if any(part == ".." for part in parts):
        raise MediaError("A template cannot use '..' to leave the output folder.")
    if "%(ext)" not in text:
        text = f"{text}.%(ext)s"
    return text


def output_template(filename: str | None = None, template: str | None = None) -> str:
    """yt-dlp output template from a custom filename or a user template."""
    if filename and template:
        raise MediaError("Choose either a custom filename or a filename template, not both.")
    if template:
        return validate_template(template)
    safe = safe_filename(filename)
    return f"{safe}.%(ext)s" if safe else DEFAULT_TEMPLATE


def parse_resolution(value: str | int | None) -> int | None:
    """'best' / None -> None (best quality); '720', '720p' or 720 -> 720."""
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in ("", "best", "auto"):
        return None
    text = text.removesuffix("p")
    if not text.isdigit() or int(text) <= 0:
        raise MediaError(f"'{value}' is not a valid resolution. Use 'best' or a number like 720.")
    return int(text)


def collect_files(info: dict[str, Any]) -> list[Path]:
    """Final file paths of everything yt-dlp downloaded (single item or playlist)."""
    items = info.get("entries") if info.get("entries") is not None else [info]
    files: list[Path] = []
    for item in items:
        for download in (item or {}).get("requested_downloads") or []:
            filepath = download.get("filepath")
            if filepath and Path(filepath) not in files:
                files.append(Path(filepath))
    return files


# --------------------------------------------------------------------------
# Progress display
# --------------------------------------------------------------------------

def _progress_columns(console: Console) -> list[Any]:
    width = console.width
    if width >= 92:
        description_width = min(44, max(16, width - 64))
        extra = [DownloadColumn(), TransferSpeedColumn(), TimeRemainingColumn()]
    elif width >= 64:
        description_width = min(36, max(14, width - 40))
        extra = [TransferSpeedColumn()]
    else:
        description_width = max(10, width - 26)
        extra = []
    columns: list[Any] = [
        SpinnerColumn(spinner_name=spinner_name(), style="brand"),
        TextColumn(
            "[bold]{task.description}",
            table_column=Column(width=description_width, no_wrap=True, overflow="ellipsis"),
        ),
        BarColumn(
            bar_width=None,
            complete_style="bar.complete",
            finished_style="bar.finished",
            pulse_style="bar.pulse",
        ),
        TaskProgressColumn(),
        *extra,
    ]
    return columns


def _task_label(info: dict[str, Any]) -> str:
    title = escape(str(info.get("title") or info.get("id") or "media"))
    index, count = info.get("playlist_index"), info.get("n_entries")
    return f"[{index}/{count}] {title}" if index and count else title


def _progress_event(data: dict[str, Any]) -> dict[str, Any]:
    info = data.get("info_dict") or {}
    status = data.get("status")
    total = data.get("total_bytes") or data.get("total_bytes_estimate")
    done = data.get("downloaded_bytes") or (total if status == "finished" else 0) or 0
    speed = data.get("speed")
    eta = data.get("eta")
    if status == "finished":
        total = total or done
        speed = None
        eta = 0.0
    if eta is None and total and speed and total >= done:
        eta = (total - done) / speed
    percent = None
    if total:
        percent = min(100.0, max(0.0, done * 100.0 / total))
    index, count = info.get("playlist_index"), info.get("n_entries")
    return {
        "event": "progress",
        "status": status or "downloading",
        "title": str(info.get("title") or info.get("id") or "media"),
        "label": _task_label(info) if info else "media",
        "index": index,
        "count": count,
        "downloaded": int(done or 0),
        "total": int(total) if total else None,
        "percent": percent,
        "speed": float(speed) if speed else None,
        "eta": float(eta) if eta is not None else None,
    }


def run_download(
    url: str,
    options: dict[str, Any],
    console: Console | None = None,
    overall_total: int | None = None,
    *,
    monitor: Monitor | None = None,
    control: Control | None = None,
    show_progress: bool | None = None,
) -> DownloadResult:
    """Run yt-dlp. Shared by every download type.

    With ``monitor`` set, structured events are sent to the callback instead of
    drawing a Rich progress bar (the download queue draws one combined view).
    ``control`` is polled during the download to pause or cancel it.
    """
    if show_progress is None:
        show_progress = monitor is None
    if show_progress:
        console = console or get_console()
    logger = QuietLogger()
    progress: Progress | None = None
    transfers: dict[str, TaskID] = {}
    overall: TaskID | None = None

    if show_progress:
        progress = Progress(*_progress_columns(console), console=console, transient=False, expand=True)
        if overall_total:
            overall = progress.add_task("Playlist progress", total=overall_total)

    def emit(event: dict[str, Any]) -> None:
        if monitor is not None:
            try:
                monitor(event)
            except Exception:  # a monitor must never break a download
                pass

    def check_control() -> None:
        if control is not None:
            control()

    def on_progress(data: dict[str, Any]) -> None:
        check_control()
        event = _progress_event(data)
        emit(event)
        status = data.get("status")
        key = data.get("filename") or ""
        if status == "downloading":
            total = data.get("total_bytes") or data.get("total_bytes_estimate")
            done = data.get("downloaded_bytes") or 0
            if progress is not None:
                if key not in transfers:
                    transfers[key] = progress.add_task(
                        _task_label(data.get("info_dict") or {}), total=total
                    )
                progress.update(transfers[key], completed=done, total=total)
        elif status == "finished":
            emit({**event, "status": "finished"})
            if progress is not None and key in transfers:
                size = data.get("total_bytes") or data.get("downloaded_bytes")
                progress.update(transfers[key], completed=size, total=size, visible=False)

    def on_postprocess(data: dict[str, Any]) -> None:
        check_control()
        name = data.get("postprocessor", "")
        info = data.get("info_dict") or {}
        index, count = info.get("playlist_index"), info.get("n_entries")
        title = str(info.get("title") or info.get("id") or "")
        if name in _ALREADY_REPORTED or name == "MoveFiles":
            if data.get("status") == "finished":
                emit({"event": "entry_done", "title": title, "index": index, "count": count})
                if show_progress and console is not None:
                    console.print(f"[ok]{symbol('ok')}[/] {escape(title or 'done')}")
                if progress is not None and overall is not None:
                    progress.advance(overall, 1)
            return
        label = _PROCESSING_LABELS.get(name)
        if not label:
            return
        if data.get("status") == "started":
            emit({"event": "stage", "stage": label, "status": "started", "index": index, "count": count})
            if show_progress and console is not None:
                console.print(f"[brand]{symbol('arrow')}[/] {label}{symbol('ellipsis')}")
        elif data.get("status") == "finished":
            emit({"event": "stage", "stage": label, "status": "finished", "index": index, "count": count})

    merged: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "logger": logger,
        "noplaylist": True,
        "retries": 5,
        "fragment_retries": 5,
        "socket_timeout": 30,
        "continuedl": True,
        **options,
        "progress_hooks": [on_progress],
        "postprocessor_hooks": [on_postprocess],
    }
    if "paths" not in options:
        # Only touch the configured default folder when the caller gave no folder.
        merged["paths"] = {"home": str(default_output_dir())}

    try:
        if progress is not None:
            progress.start()
        with media_errors(), yt_dlp.YoutubeDL(merged) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                raise MediaError("Nothing was downloaded.")
            info = ydl.sanitize_info(info)
    finally:
        if progress is not None:
            progress.stop()

    return DownloadResult(files=collect_files(info), errors=logger.errors, info=info)


def prepare_media(url: str, info: dict[str, Any] | None) -> tuple[str, dict[str, Any]]:
    """Validate the URL and load media information when it was not passed in."""
    url = validate_url(url)
    if info is None:
        info = load_media(url)
    return url, info
