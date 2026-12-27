"""Subtitle downloading: manual subtitles and automatic captions.

Subtitles can be downloaded on their own (SRT or VTT) or as sidecar files
next to a video or audio download.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from rich.console import Console

from .engine import (
    DownloadResult,
    output_template,
    resolve_output_dir,
    run_download,
)
from .errors import MediaError
from .metadata import list_subtitles, load_media, validate_url

SUBTITLE_FORMATS = ("srt", "vtt")


def normalize_format(fmt: str) -> str:
    value = (fmt or "").lower().strip().lstrip(".")
    if value not in SUBTITLE_FORMATS:
        raise MediaError(f"Unsupported subtitle format '{fmt}'. Choose SRT or VTT.")
    return value


def normalize_languages(languages: list[str] | tuple[str, ...] | str) -> list[str]:
    if isinstance(languages, str):
        languages = [part for part in re.split(r"[,\s]+", languages) if part]
    cleaned: list[str] = []
    for lang in languages:
        code = str(lang).strip()
        if code and code not in cleaned:
            cleaned.append(code)
    if not cleaned:
        raise MediaError("Choose at least one subtitle language.")
    return cleaned


def add_subtitle_options(
    options: dict[str, Any],
    languages: list[str],
    fmt: str = "srt",
    automatic: bool = False,
) -> dict[str, Any]:
    """Add sidecar subtitle options to an existing yt-dlp option dictionary."""
    fmt = normalize_format(fmt)
    languages = normalize_languages(languages)
    options["writesubtitles"] = not automatic
    options["writeautomaticsub"] = automatic
    # yt-dlp reads these as regular expressions, so match each code literally
    options["subtitleslangs"] = [re.escape(lang) for lang in languages]
    options["subtitlesformat"] = f"{fmt}/best"
    convert = {"key": "FFmpegSubtitlesConvertor", "format": fmt, "when": "before_dl"}
    postprocessors = options.setdefault("postprocessors", [])
    if convert not in postprocessors:
        postprocessors.append(convert)
    return options


def subtitle_options(languages: list[str], fmt: str = "srt", automatic: bool = False) -> dict[str, Any]:
    """yt-dlp options that fetch only subtitles (the video is not downloaded)."""
    options: dict[str, Any] = {"skip_download": True, "outtmpl": "%(title).180B.%(ext)s"}
    return add_subtitle_options(options, languages, fmt, automatic)


def subtitle_languages(info: dict[str, Any], automatic: bool = False) -> list[str]:
    return sorted(list_subtitles(info)["auto" if automatic else "manual"])


def validate_languages(info: dict[str, Any], languages: list[str], automatic: bool = False) -> list[str]:
    """Check the requested languages against what the media offers."""
    languages = normalize_languages(languages)
    subs = list_subtitles(info)
    available = subs["auto" if automatic else "manual"]
    kind = "automatic captions" if automatic else "manual subtitles"
    if not available:
        other_exists = bool(subs["manual" if automatic else "auto"])
        raise MediaError(f"This media has no {kind}." + (" Try the other type." if other_exists else ""))
    unknown = [lang for lang in languages if lang not in available]
    if unknown:
        raise MediaError(
            f"No {kind} in: {', '.join(unknown)}. Available: {', '.join(sorted(available))}"
        )
    return languages


def download_subtitles(
    url: str,
    languages: list[str],
    fmt: str = "srt",
    automatic: bool = False,
    info: dict[str, Any] | None = None,
    console: Console | None = None,
    *,
    filename: str | None = None,
    template: str | None = None,
    output_dir: str | Path | None = None,
    monitor: Any = None,
    control: Any = None,
    show_progress: bool | None = None,
    history_request: Any = None,
) -> DownloadResult:
    """Download subtitles in the given languages.

    With ``automatic=False`` only subtitles written by people are used; with
    ``automatic=True`` only automatic captions are used.
    """
    url = validate_url(url)
    fmt = normalize_format(fmt)
    languages = normalize_languages(languages)
    options = {"skip_download": True, "outtmpl": output_template(filename, template)}
    add_subtitle_options(options, languages, fmt, automatic)
    if output_dir is not None:
        options["paths"] = {"home": str(resolve_output_dir(output_dir))}
    if info is None:
        info = load_media(url)
    validate_languages(info, languages, automatic)

    result = run_download(
        url, options, console, monitor=monitor, control=control, show_progress=show_progress
    )
    result.files = _subtitle_files(result.info)
    if not result.files:
        raise MediaError("The subtitles could not be downloaded.")
    if history_request is not None:
        from . import history

        history.record_result(history_request, result, title=result.info.get("title") or info.get("title"))
    return result


def _subtitle_files(info: dict[str, Any]) -> list[Path]:
    files = []
    for sub in (info.get("requested_subtitles") or {}).values():
        if sub.get("filepath") and Path(sub["filepath"]).exists():
            files.append(Path(sub["filepath"]))
    return files
