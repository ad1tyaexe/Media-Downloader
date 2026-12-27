"""Download requests: one description of a download, shared by every interface.

A ``DownloadRequest`` is a small JSON-safe description (kind, URL and the
user's choices). The queue stores requests, history stores them for retries,
and the download functions use them to record results. Only known option
names are accepted, so credentials (cookies, passwords, tokens, headers) can
never be stored.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from . import audio as audio_core
from . import engine, metadata, subtitles as subtitles_core, video as video_core
from .errors import MediaError

KINDS = ("video", "audio", "playlist", "subtitles")

# Option names each kind may carry. Anything else is rejected.
ALLOWED_PARAMS: dict[str, tuple[str, ...]] = {
    "video": (
        "height", "format_id", "filename", "container", "codec", "output_dir", "template",
        "embed_metadata", "embed_thumbnail", "subtitles", "auto_subtitles", "subtitle_format", "resume",
    ),
    "audio": (
        "fmt", "quality", "filename", "output_dir", "template", "embed_metadata", "embed_thumbnail",
    ),
    "playlist": (
        "audio", "fmt", "quality", "height", "items", "output_dir", "container", "codec",
        "skip_existing", "embed_metadata", "embed_thumbnail", "subtitles", "auto_subtitles",
        "subtitle_format", "resume",
    ),
    "subtitles": ("languages", "fmt", "automatic", "filename", "template", "output_dir"),
}


@dataclass
class DownloadRequest:
    kind: str
    url: str
    params: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(
            {"kind": self.kind, "url": self.url, "params": self.params},
            sort_keys=True,
            ensure_ascii=False,
        )


def ensure_request(request: DownloadRequest | dict[str, Any]) -> DownloadRequest:
    """Turn a dictionary (for example loaded from SQLite) into a validated request."""
    if isinstance(request, DownloadRequest):
        # Work on a copy so validation never changes the caller's object.
        clean = DownloadRequest(request.kind, request.url, dict(request.params))
    elif isinstance(request, dict):
        clean = DownloadRequest(str(request.get("kind", "")), str(request.get("url", "")), dict(request.get("params") or {}))
    else:
        raise MediaError("That is not a valid download request.")
    if clean.kind not in KINDS:
        raise MediaError(f"Unknown download type '{clean.kind}'. Use one of: {', '.join(KINDS)}.")
    clean.url = metadata.validate_url(clean.url)
    unknown = [key for key in clean.params if key not in ALLOWED_PARAMS[clean.kind]]
    if unknown:
        raise MediaError(
            f"Unsupported option(s) for a {clean.kind} request: {', '.join(sorted(unknown))}. "
            "Cookies, passwords and tokens are never stored."
        )
    return clean


def download_request_from_json(text: str) -> DownloadRequest:
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise MediaError("The stored download request is damaged and cannot be retried.") from None
    if not isinstance(data, dict):
        raise MediaError("The stored download request is damaged and cannot be retried.")
    return ensure_request(data)


# --------------------------------------------------------------------------
# Builders (validate choices before anything is saved or downloaded)
# --------------------------------------------------------------------------

def _path_text(value: str | Any | None) -> str | None:
    if value is None or str(value).strip() == "":
        return None
    expanded = engine.expand_path(str(value))
    return str(expanded)


def _common_output(filename: str | None, template: str | None, output_dir: Any) -> dict[str, Any]:
    if filename and template:
        raise MediaError("Choose either a custom filename or a filename template, not both.")
    params: dict[str, Any] = {}
    if template:
        params["template"] = engine.validate_template(template)
    elif filename:
        params["filename"] = engine.safe_filename(filename)
    if output_dir is not None and str(output_dir).strip():
        params["output_dir"] = _path_text(output_dir)
    return params


def make_video_request(
    url: str,
    *,
    height: int | str | None = None,
    format_id: str | None = None,
    filename: str | None = None,
    template: str | None = None,
    output_dir: Any = None,
    container: str = "mp4",
    codec: str = "any",
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
    subtitles: list[str] | None = None,
    auto_subtitles: bool = False,
    subtitle_format: str = "srt",
    resume: bool = True,
) -> DownloadRequest:
    url = metadata.validate_url(url)
    container = video_core.normalize_container(container)
    codec = video_core.normalize_codec(codec)
    if embed_thumbnail and container == "auto":
        raise MediaError(
            "Thumbnail embedding needs an MP4 or MKV file. Choose MP4 or MKV, or turn thumbnail embedding off."
        )
    parsed_height = engine.parse_resolution(height)
    params: dict[str, Any] = {
        "height": parsed_height,
        "format_id": str(format_id) if format_id else None,
        "container": container,
        "codec": codec,
        "embed_metadata": bool(embed_metadata),
        "embed_thumbnail": bool(embed_thumbnail),
        "resume": bool(resume),
    }
    params.update(_common_output(filename, template, output_dir))
    if subtitles:
        langs = subtitles_core.normalize_languages(subtitles)
        params["subtitles"] = langs
        params["auto_subtitles"] = bool(auto_subtitles)
        params["subtitle_format"] = subtitles_core.normalize_format(subtitle_format)
    return DownloadRequest("video", url, params)


def make_audio_request(
    url: str,
    *,
    fmt: str = audio_core.DEFAULT_FORMAT,
    quality: str = audio_core.DEFAULT_QUALITY,
    filename: str | None = None,
    template: str | None = None,
    output_dir: Any = None,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
) -> DownloadRequest:
    url = metadata.validate_url(url)
    fmt, quality = audio_core.check_choices(fmt, quality)
    audio_core.audio_options(fmt, quality, embed_metadata=embed_metadata, embed_thumbnail=embed_thumbnail)
    params: dict[str, Any] = {
        "fmt": fmt,
        "quality": quality,
        "embed_metadata": bool(embed_metadata),
        "embed_thumbnail": bool(embed_thumbnail),
    }
    params.update(_common_output(filename, template, output_dir))
    return DownloadRequest("audio", url, params)


def make_playlist_request(
    url: str,
    *,
    audio: bool = False,
    fmt: str = audio_core.DEFAULT_FORMAT,
    quality: str = audio_core.DEFAULT_QUALITY,
    height: int | str | None = None,
    items: list[int] | None = None,
    output_dir: Any = None,
    container: str = "mp4",
    codec: str = "any",
    skip_existing: bool = True,
    embed_metadata: bool = False,
    embed_thumbnail: bool = False,
    subtitles: list[str] | None = None,
    auto_subtitles: bool = False,
    subtitle_format: str = "srt",
    resume: bool = True,
) -> DownloadRequest:
    url = metadata.validate_url(url)
    params: dict[str, Any] = {
        "audio": bool(audio),
        "skip_existing": bool(skip_existing),
        "embed_metadata": bool(embed_metadata),
        "embed_thumbnail": bool(embed_thumbnail),
        "resume": bool(resume),
    }
    if items:
        chosen = sorted({int(item) for item in items})
        if any(item < 1 for item in chosen):
            raise MediaError("Playlist numbers start at 1.")
        params["items"] = chosen
    if audio:
        fmt, quality = audio_core.check_choices(fmt, quality)
        audio_core.audio_options(fmt, quality, embed_metadata=embed_metadata, embed_thumbnail=embed_thumbnail)
        params["fmt"] = fmt
        params["quality"] = quality
    else:
        container = video_core.normalize_container(container)
        codec = video_core.normalize_codec(codec)
        if embed_thumbnail and container == "auto":
            raise MediaError(
                "Thumbnail embedding needs MP4 or MKV files. Choose MP4 or MKV, or turn thumbnail embedding off."
            )
        params["height"] = engine.parse_resolution(height)
        params["container"] = container
        params["codec"] = codec
    if subtitles:
        params["subtitles"] = subtitles_core.normalize_languages(subtitles)
        params["auto_subtitles"] = bool(auto_subtitles)
        params["subtitle_format"] = subtitles_core.normalize_format(subtitle_format)
    if output_dir is not None and str(output_dir).strip():
        params["output_dir"] = _path_text(output_dir)
    return DownloadRequest("playlist", url, params)


def make_subtitles_request(
    url: str,
    languages: list[str] | str,
    *,
    fmt: str = "srt",
    automatic: bool = False,
    filename: str | None = None,
    template: str | None = None,
    output_dir: Any = None,
) -> DownloadRequest:
    url = metadata.validate_url(url)
    params: dict[str, Any] = {
        "languages": subtitles_core.normalize_languages(languages),
        "fmt": subtitles_core.normalize_format(fmt),
        "automatic": bool(automatic),
    }
    params.update(_common_output(filename, template, output_dir))
    return DownloadRequest("subtitles", url, params)


# --------------------------------------------------------------------------
# Display helpers
# --------------------------------------------------------------------------

def format_summary(request: DownloadRequest) -> str:
    """Short human-readable description of the chosen format and options."""
    request = ensure_request(request)
    p = request.params
    parts: list[str] = []
    if request.kind == "video":
        parts.append(str(p.get("container", "mp4")).upper())
        if p.get("format_id"):
            parts.append(f"format {p['format_id']}")
        elif p.get("height"):
            parts.append(f"up to {p['height']}p")
        else:
            parts.append("best quality")
        if p.get("codec") and p.get("codec") != "any":
            parts.append(str(p["codec"]))
    elif request.kind == "audio":
        fmt = str(p.get("fmt", "mp3"))
        if fmt in audio_core.LOSSY_FORMATS:
            parts.append(f"{fmt.upper()} {p.get('quality', audio_core.DEFAULT_QUALITY)} kbps")
        else:
            parts.append(fmt.upper() if fmt != "original" else "original audio")
    elif request.kind == "playlist":
        if p.get("audio"):
            fmt = str(p.get("fmt", "mp3"))
            if fmt in audio_core.LOSSY_FORMATS:
                parts.append(f"audio {fmt.upper()} {p.get('quality', audio_core.DEFAULT_QUALITY)} kbps")
            else:
                parts.append(f"audio {fmt.upper()}")
        else:
            parts.append(f"video {str(p.get('container', 'mp4')).upper()}")
            parts.append(f"up to {p['height']}p" if p.get("height") else "best quality")
        if p.get("items"):
            parts.append("items " + ",".join(str(i) for i in p["items"]))
    else:
        lang_label = ", ".join(p.get("languages") or [])
        parts.append(f"{str(p.get('fmt', 'srt')).upper()} subtitles")
        parts.append(f"{'auto captions' if p.get('automatic') else 'manual'} ({lang_label})")
    extras: list[str] = []
    if p.get("embed_metadata"):
        extras.append("metadata")
    if p.get("embed_thumbnail"):
        extras.append("thumbnail")
    if p.get("subtitles"):
        extras.append("subtitles " + ",".join(p["subtitles"]))
    if request.kind in ("video", "playlist") and not p.get("audio", False) and p.get("resume") is False:
        extras.append("no resume")
    if extras:
        parts.append(", ".join(extras))
    return " · ".join(parts)


# --------------------------------------------------------------------------
# Execution
# --------------------------------------------------------------------------

def execute(
    request: DownloadRequest,
    *,
    console: Any = None,
    info: dict[str, Any] | None = None,
    monitor: Any = None,
    control: Any = None,
) -> engine.DownloadResult:
    """Run one download request through the shared download functions.

    Successful and skipped results are recorded in the history by the download
    functions; a failure is recorded here before the error is raised again.
    """
    from . import audio as audio_module, history, playlist as playlist_module
    from . import subtitles as subtitles_module, video as video_module

    request = ensure_request(request)
    p = request.params
    history_request = request
    title = str((info or {}).get("title") or "") or None
    try:
        if request.kind == "video":
            return video_module.download_video(
                request.url,
                height=p.get("height"),
                format_id=p.get("format_id"),
                filename=p.get("filename"),
                info=info,
                console=console,
                container=p.get("container", "mp4"),
                codec=p.get("codec", "any"),
                output_dir=p.get("output_dir"),
                template=p.get("template"),
                embed_metadata=bool(p.get("embed_metadata")),
                embed_thumbnail=bool(p.get("embed_thumbnail")),
                subtitles=p.get("subtitles"),
                auto_subtitles=bool(p.get("auto_subtitles")),
                subtitle_format=p.get("subtitle_format", "srt"),
                resume=bool(p.get("resume", True)),
                monitor=monitor,
                control=control,
                history_request=history_request,
            )
        if request.kind == "audio":
            return audio_module.download_audio(
                request.url,
                fmt=p.get("fmt", audio_core.DEFAULT_FORMAT),
                quality=p.get("quality", audio_core.DEFAULT_QUALITY),
                filename=p.get("filename"),
                info=info,
                console=console,
                output_dir=p.get("output_dir"),
                template=p.get("template"),
                embed_metadata=bool(p.get("embed_metadata")),
                embed_thumbnail=bool(p.get("embed_thumbnail")),
                monitor=monitor,
                control=control,
                history_request=history_request,
            )
        if request.kind == "playlist":
            return playlist_module.download_playlist(
                request.url,
                audio=bool(p.get("audio")),
                fmt=p.get("fmt", audio_core.DEFAULT_FORMAT),
                quality=p.get("quality", audio_core.DEFAULT_QUALITY),
                height=p.get("height"),
                items=p.get("items"),
                info=info,
                console=console,
                output_dir=p.get("output_dir"),
                container=p.get("container", "mp4"),
                codec=p.get("codec", "any"),
                skip_existing=bool(p.get("skip_existing", True)),
                embed_metadata=bool(p.get("embed_metadata")),
                embed_thumbnail=bool(p.get("embed_thumbnail")),
                subtitles=p.get("subtitles"),
                auto_subtitles=bool(p.get("auto_subtitles")),
                subtitle_format=p.get("subtitle_format", "srt"),
                resume=bool(p.get("resume", True)),
                monitor=monitor,
                control=control,
                history_request=history_request,
            )
        return subtitles_module.download_subtitles(
            request.url,
            p.get("languages") or [],
            fmt=p.get("fmt", "srt"),
            automatic=bool(p.get("automatic")),
            info=info,
            console=console,
            filename=p.get("filename"),
            template=p.get("template"),
            output_dir=p.get("output_dir"),
            monitor=monitor,
            control=control,
            history_request=history_request,
        )
    except MediaError as exc:
        try:
            history.record_failure(request, title=title, error=str(exc))
        except MediaError:
            pass
        raise
