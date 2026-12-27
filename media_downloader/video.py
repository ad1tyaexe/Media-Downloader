"""Video downloads: quality, codec, container, naming, subtitles and embedding."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.console import Console

from .engine import DownloadResult, output_template, resolve_output_dir, run_download
from .errors import MediaError
from .metadata import load_media, validate_url, video_resolutions
from .subtitles import add_subtitle_options

CONTAINERS = ("mp4", "mkv", "auto")
CODECS = ("any", "h264", "vp9", "av1", "hevc")

_CONTAINER_ALIASES = {
    "mp4": "mp4",
    "mkv": "mkv",
    "auto": "auto",
    "original": "auto",
    "best": "auto",
}
_CODEC_ALIASES = {
    "": "any",
    "any": "any",
    "auto": "any",
    "best": "any",
    "h264": "h264",
    "avc": "h264",
    "avc1": "h264",
    "vp9": "vp9",
    "av1": "av1",
    "hevc": "hevc",
    "h265": "hevc",
}
_CODEC_SORT = {
    "h264": "vcodec:h264",
    "vp9": "vcodec:vp9",
    "av1": "vcodec:av1",
    "hevc": "vcodec:hevc",
}


def normalize_container(value: str | None) -> str:
    text = (value or "mp4").strip().lower()
    if text not in _CONTAINER_ALIASES:
        raise MediaError(f"Unsupported container '{value}'. Choose mp4, mkv or auto.")
    return _CONTAINER_ALIASES[text]


def normalize_codec(value: str | None) -> str:
    text = (value or "any").strip().lower().replace("-", "").replace("_", "").replace(".", "")
    if text not in _CODEC_ALIASES:
        raise MediaError(f"Unsupported video codec '{value}'. Choose auto, h264, vp9, av1 or hevc.")
    return _CODEC_ALIASES[text]


def video_options(
    info: dict[str, Any] | None = None,
    height: int | None = None,
    format_id: str | None = None,
    container: str = "mp4",
    codec: str = "any",
) -> dict[str, Any]:
    """yt-dlp options for a video download (best quality, a height, or an exact format)."""
    container = normalize_container(container)
    codec = normalize_codec(codec)
    options: dict[str, Any] = {}

    if container in ("mp4", "mkv"):
        options["merge_output_format"] = container

    sort = ["res", "fps"]
    if codec != "any":
        sort.append(_CODEC_SORT[codec])
    if container == "mp4":
        # Prefer H.264/MP4 so the result plays almost everywhere.
        if codec == "any":
            sort.append("vcodec:h264")
        sort.append("ext:mp4:m4a")
    options["format_sort"] = sort

    audio_only_choice = False
    if format_id:
        chosen = next(
            (f for f in (info or {}).get("formats") or [] if str(f.get("format_id")) == str(format_id)),
            None,
        )
        if info is not None and chosen is None:
            raise MediaError(f"Format '{format_id}' does not exist for this media. Run 'info' to list formats.")
        video_only = chosen is not None and chosen.get("acodec") == "none" and chosen.get("vcodec") != "none"
        audio_only_choice = chosen is not None and chosen.get("vcodec") == "none"
        options["format"] = f"{format_id}+bestaudio/{format_id}" if video_only else str(format_id)
    elif height:
        available = [row["height"] for row in video_resolutions(info or {})]
        if available and min(available) > height:
            listing = ", ".join(f"{h}p" for h in available)
            raise MediaError(f"No stream at or below {height}p. Available resolutions: {listing}")
        options["format"] = f"bv*[height<={height}]+ba/b[height<={height}]"
    else:
        options["format"] = "bv*+ba/b"

    if container in ("mp4", "mkv") and not audio_only_choice:
        # Remux the final file into the requested container when the streams allow it
        # (for example when yt-dlp picked a muxed WebM file for an MP4 request).
        options["postprocessors"] = [{"key": "FFmpegVideoRemuxer", "preferedformat": container}]
    return options


def prepare_video(
    url: str,
    *,
    height: int | None = None,
    format_id: str | None = None,
    filename: str | None = None,
    info: dict[str, Any] | None = None,
    container: str = "mp4",
    codec: str = "any",
    output_dir: str | Path | None = None,
    template: str | None = None,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
    subtitles: list[str] | None = None,
    auto_subtitles: bool = False,
    subtitle_format: str = "srt",
    resume: bool = True,
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """Validate choices and build yt-dlp options. Returns (url, options, info)."""
    url = validate_url(url)
    container = normalize_container(container)
    codec = normalize_codec(codec)
    if embed_thumbnail and container == "auto":
        raise MediaError(
            "Thumbnail embedding needs an MP4 or MKV file. Choose MP4 or MKV, or turn thumbnail embedding off."
        )
    output_template(filename, template)  # validate naming before any network access
    if info is None:
        info = load_media(url)
    options = video_options(info, height, format_id, container=container, codec=codec)
    options["outtmpl"] = output_template(filename, template)
    if output_dir is not None:
        options["paths"] = {"home": str(resolve_output_dir(output_dir))}
    options["continuedl"] = bool(resume)

    postprocessors = options.setdefault("postprocessors", [])
    if embed_metadata:
        postprocessors.append({"key": "FFmpegMetadata", "add_metadata": True})
    if embed_thumbnail:
        options["writethumbnail"] = True
        postprocessors.append({"key": "EmbedThumbnail"})
    if subtitles:
        add_subtitle_options(options, subtitles, subtitle_format, automatic=auto_subtitles)
    return url, options, info


def download_video(
    url: str,
    height: int | None = None,
    format_id: str | None = None,
    filename: str | None = None,
    info: dict[str, Any] | None = None,
    console: Console | None = None,
    *,
    container: str = "mp4",
    codec: str = "any",
    output_dir: str | Path | None = None,
    template: str | None = None,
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
    """Download a single video, with optional subtitle files, metadata and cover art."""
    url, options, info = prepare_video(
        url,
        height=height,
        format_id=format_id,
        filename=filename,
        info=info,
        container=container,
        codec=codec,
        output_dir=output_dir,
        template=template,
        embed_metadata=embed_metadata,
        embed_thumbnail=embed_thumbnail,
        subtitles=subtitles,
        auto_subtitles=auto_subtitles,
        subtitle_format=subtitle_format,
        resume=resume,
    )
    result = run_download(
        url, options, console, monitor=monitor, control=control, show_progress=show_progress
    )
    if history_request is not None:
        from . import history

        history.record_result(history_request, result, title=result.info.get("title") or info.get("title"))
    return result
