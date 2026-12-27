"""Playlist information, selection and downloading."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.console import Console

from .audio import DEFAULT_FORMAT, DEFAULT_QUALITY, audio_options
from .engine import DownloadResult, resolve_output_dir, run_download
from .errors import MediaError
from .metadata import fetch_info, is_playlist, validate_url
from .subtitles import add_subtitle_options
from .video import normalize_codec, normalize_container, video_options

# One folder per playlist; each entry gets its own numbered file.
# The video ID keeps names unique when two entries share a title.
PLAYLIST_TEMPLATE = "%(playlist_title|Playlist).100B/%(playlist_index)s - %(title).150B [%(id)s].%(ext)s"
ARCHIVE_FILENAME = ".media-downloader-archive.txt"


def archive_path_for(output_dir: str | Path) -> Path:
    return Path(output_dir) / ARCHIVE_FILENAME


def load_playlist(url: str) -> dict[str, Any]:
    """Validate the URL and return playlist information (entries are not resolved)."""
    url = validate_url(url)
    info = fetch_info(url, allow_playlist=True)
    if not is_playlist(info):
        raise MediaError(
            "This link is a single video, not a playlist. Use the Video Downloader instead."
        )
    if not playlist_entries(info):
        raise MediaError("This playlist is empty or none of its videos are available.")
    return info


def _archive_id(entry: dict[str, Any]) -> str | None:
    """The key yt-dlp writes into its download archive for this entry."""
    extractor = entry.get("extractor_key") or entry.get("ie_key")
    video_id = entry.get("id")
    if not extractor or not video_id:
        return None
    from yt_dlp.utils import make_archive_id

    try:
        return make_archive_id(extractor, video_id)
    except Exception:
        return None


def playlist_entries(info: dict[str, Any]) -> list[dict[str, Any]]:
    """Numbered entries: [{'index', 'title', 'duration', 'id'}, ...] (1-based)."""
    entries = []
    for index, entry in enumerate(info.get("entries") or [], start=1):
        if not entry:
            continue
        entries.append(
            {
                "index": index,
                "title": entry.get("title") or entry.get("id") or f"Video {index}",
                "duration": entry.get("duration"),
                "id": entry.get("id"),
                "archive_id": _archive_id(entry),
            }
        )
    return entries


def playlist_summary(info: dict[str, Any]) -> dict[str, Any]:
    entries = playlist_entries(info)
    durations = [e["duration"] for e in entries if e["duration"]]
    return {
        "title": info.get("title") or "Untitled playlist",
        "uploader": info.get("uploader") or info.get("channel") or "unknown",
        "count": len(entries),
        "total_duration": sum(durations) if durations else None,
        "complete_duration": len(durations) == len(entries),
    }


def parse_selection(text: str, count: int) -> list[int]:
    """Parse '1,3,5-7' into [1, 3, 5, 6, 7], checking every number against the playlist size."""
    chosen: set[int] = set()
    for part in str(text).replace(" ", "").split(","):
        if not part:
            continue
        start_text, dash, end_text = part.partition("-")
        if not start_text.isdigit() or (dash and not end_text.isdigit()):
            raise MediaError(f"'{part}' is not a valid selection. Use numbers like 1,3,5-7.")
        start, end = int(start_text), int(end_text) if dash else int(start_text)
        if start > end:
            raise MediaError(f"'{part}' is a backwards range.")
        if start < 1 or end > count:
            raise MediaError(f"'{part}' is outside the playlist (it has {count} videos).")
        chosen.update(range(start, end + 1))
    if not chosen:
        raise MediaError("No videos selected.")
    return sorted(chosen)


def archived_count(info: dict[str, Any], items: list[int] | None, archive_path: Path) -> int:
    """How many selected entries are already recorded in the download archive."""
    try:
        lines = archive_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return 0
    archived = {line.strip() for line in lines if line.strip()}
    if not archived:
        return 0
    selected = set(items) if items else None
    count = 0
    for entry in playlist_entries(info):
        if selected is not None and entry["index"] not in selected:
            continue
        if entry["archive_id"] and entry["archive_id"] in archived:
            count += 1
    return count


def prepare_playlist(
    url: str,
    audio: bool = False,
    fmt: str = DEFAULT_FORMAT,
    quality: str = DEFAULT_QUALITY,
    height: int | None = None,
    items: list[int] | None = None,
    info: dict[str, Any] | None = None,
    *,
    output_dir: str | Path | None = None,
    container: str = "mp4",
    codec: str = "any",
    skip_existing: bool = True,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
    subtitles: list[str] | None = None,
    auto_subtitles: bool = False,
    subtitle_format: str = "srt",
    resume: bool = True,
) -> tuple[str, dict[str, Any], dict[str, Any], int, int]:
    """Validate choices and build yt-dlp options.

    Returns (url, options, info, wanted, skipped) where ``wanted`` is the number
    of selected entries and ``skipped`` the number already in the archive.
    """
    url = validate_url(url)
    if audio:
        options = audio_options(fmt, quality, embed_metadata=embed_metadata, embed_thumbnail=embed_thumbnail)
    else:
        container = normalize_container(container)
        codec = normalize_codec(codec)
        if embed_thumbnail and container == "auto":
            raise MediaError(
                "Thumbnail embedding needs MP4 or MKV files. Choose MP4 or MKV, or turn thumbnail embedding off."
            )
        options = video_options(info=None, height=height, container=container, codec=codec)
        postprocessors = options.setdefault("postprocessors", [])
        if embed_metadata:
            postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
        if embed_thumbnail:
            options["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})

    if subtitles:
        add_subtitle_options(options, subtitles, subtitle_format, automatic=auto_subtitles)

    if info is None:
        info = load_playlist(url)
    entries = playlist_entries(info)
    count = len(entries)
    selected: list[int] | None = None
    if items:
        if any(i < 1 or i > count for i in items):
            raise MediaError(f"Selection is outside the playlist (it has {count} videos).")
        selected = sorted(set(items))

    folder = resolve_output_dir(output_dir)
    archive = archive_path_for(folder)
    options.update(
        {
            "noplaylist": False,
            "ignoreerrors": "only_download",  # one unavailable video must not stop the rest
            "outtmpl": PLAYLIST_TEMPLATE,
            "overwrites": False,  # never overwrite an existing file
            "continuedl": bool(resume),
            "paths": {"home": str(folder)},
        }
    )
    if skip_existing:
        options["download_archive"] = str(archive)
    if selected:
        options["playlist_items"] = ",".join(str(i) for i in selected)

    wanted = len(selected) if selected else count
    # Count already-downloaded entries before this run writes new lines to the archive.
    skipped = archived_count(info, selected, archive) if skip_existing else 0
    return url, options, info, wanted, skipped


def download_playlist(
    url: str,
    audio: bool = False,
    fmt: str = DEFAULT_FORMAT,
    quality: str = DEFAULT_QUALITY,
    height: int | None = None,
    items: list[int] | None = None,
    info: dict[str, Any] | None = None,
    console: Console | None = None,
    *,
    output_dir: str | Path | None = None,
    container: str = "mp4",
    codec: str = "any",
    skip_existing: bool = True,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
    subtitles: list[str] | None = None,
    auto_subtitles: bool = False,
    subtitle_format: str = "srt",
    resume: bool = True,
    monitor: Any = None,
    control: Any = None,
    show_progress: bool | None = None,
    history_request: Any = None,
) -> DownloadResult:
    """Download a whole playlist, or only the numbered ``items``, as video or audio."""
    url, options, info, wanted, skipped = prepare_playlist(
        url,
        audio=audio,
        fmt=fmt,
        quality=quality,
        height=height,
        items=items,
        info=info,
        output_dir=output_dir,
        container=container,
        codec=codec,
        skip_existing=skip_existing,
        embed_metadata=embed_metadata,
        embed_thumbnail=embed_thumbnail,
        subtitles=subtitles,
        auto_subtitles=auto_subtitles,
        subtitle_format=subtitle_format,
        resume=resume,
    )
    result = run_download(
        url, options, console, overall_total=wanted, monitor=monitor, control=control,
        show_progress=show_progress,
    )
    result.skipped = skipped
    if len(result.files) + skipped < wanted and not result.errors:
        result.errors.append(
            f"Only {len(result.files)} of {wanted} videos were saved; "
            f"{wanted - len(result.files)} were already present or not downloaded."
        )
    if history_request is not None:
        from . import history

        history.record_result(history_request, result, title=result.info.get("title") or info.get("title"))
    return result
