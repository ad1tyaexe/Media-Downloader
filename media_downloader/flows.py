"""Interactive flows for every dashboard entry.

Each flow uses Questionary for questions and calls the same core functions
that the direct Typer commands use. A flow returns quietly to the dashboard
when a prompt is cancelled (``None``). Errors raise ``MediaError`` and are
shown by the dashboard loop.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from questionary import Choice, Separator
from rich.markup import escape

from . import audio as audio_core
from . import converter as converter_core
from . import dependency_manager
from . import engine
from . import history as history_core
from . import metadata
from . import playlist as playlist_core
from . import prompts, ui
from . import queue as queue_core
from . import requests as requests_core
from . import settings as settings_core
from . import video as video_core
from .console import get_console
from .errors import MediaError
from .metadata import format_duration, format_size, website_label

_CANCELLED = object()

# --------------------------------------------------------------------------
# Labels and reusable prompts
# --------------------------------------------------------------------------

AUDIO_FORMAT_LABELS = {
    "mp3": "MP3 — widely compatible, lossy",
    "m4a": "M4A (AAC) — efficient, lossy",
    "wav": "WAV — uncompressed, lossless",
    "flac": "FLAC — compressed, lossless",
    "opus": "OPUS — modern, efficient, lossy",
    "original": "Original audio format — keep the source, no conversion",
}
AUDIO_CODEC_LABELS = {
    "copy": "Copy source audio (no re-encode)",
    "aac": "AAC (recommended for MP4, MOV, MKV)",
    "opus": "Opus (recommended for WebM)",
    "mp3": "MP3",
    "flac": "FLAC (lossless)",
    "vorbis": "Vorbis",
}
VIDEO_CODEC_LABELS = {
    "copy": "Copy source video (fast, no re-encode)",
    "h264": "H.264 (libx264) — maximum compatibility",
    "hevc": "H.265 / HEVC (libx265) — smaller files",
    "vp9": "VP9 (libvpx-vp9) — open web codec",
    "av1": "AV1 — smallest files, slower to play",
}
VIDEO_FORMAT_LABELS = {
    "mp4": "MP4 — plays almost everywhere",
    "mkv": "MKV — keeps most codecs",
    "webm": "WebM — open web format",
    "mov": "MOV — Apple QuickTime",
}

NAMING_TEMPLATES = (
    ("Default — media title only", "%(title).180B.%(ext)s"),
    ("Title + upload date", "%(title).150B [%(upload_date>%Y-%m-%d)s].%(ext)s"),
    ("Uploader + title", "%(uploader).60B - %(title).120B.%(ext)s"),
    ("Playlist index + title", "%(playlist_index|1)s - %(title).150B.%(ext)s"),
)


def _load_media(url: str) -> dict[str, Any]:
    with ui.loading("Reading media information"):
        return metadata.load_media(url)


def _load_playlist(url: str) -> dict[str, Any]:
    with ui.loading("Reading playlist information"):
        return playlist_core.load_playlist(url)


def _meanwhile_loading(text: str):
    return ui.loading(text)


def _confirm_plan(title: str, rows: list[tuple[str, str]], action: str = "Start the download?") -> bool:
    ui.kv_panel(title, rows)
    if not settings_core.get("confirm_downloads"):
        return True  # confirmation is turned off in the settings
    answer = prompts.confirm(action, default=True)
    if not answer:
        get_console().print(f"[brand]{ui.symbol('bullet')}[/] Cancelled.")
        return False
    return True


def ask_container() -> str | None:
    default = settings_core.get("default_video_format")
    if default not in video_core.CONTAINERS:
        default = "mp4"
    return prompts.select(
        "Output container:",
        choices=[
            Choice("MP4 — plays almost everywhere (recommended)", value="mp4"),
            Choice("MKV — keeps most codecs", value="mkv"),
            Choice("Auto — best original streams", value="auto"),
        ],
        default=default,
    )


def ask_codec() -> str | None:
    return prompts.select(
        "Preferred video codec:",
        choices=[
            Choice("Automatic — best codec for the container", value="any"),
            Choice("H.264 — maximum compatibility", value="h264"),
            Choice("VP9 — efficient, web-friendly", value="vp9"),
            Choice("AV1 — smallest files, newer players", value="av1"),
            Choice("HEVC / H.265 — efficient, modern players", value="hevc"),
        ],
        default="any",
    )


def ask_naming() -> tuple[str | None, str | None] | None:
    """Returns (filename, template): (None, None) means use the media title."""
    configured = str(settings_core.get("filename_template") or engine.DEFAULT_TEMPLATE)
    custom_default = configured.strip() != engine.DEFAULT_TEMPLATE
    choices: list[Choice] = []
    if custom_default:
        choices.append(Choice(f"Use the configured template ({configured})", value="configured"))
    choices += [
        Choice("Use the media title" + ("" if custom_default else " (default)"), value="title"),
        Choice("Enter a custom filename", value="custom"),
        Choice("Use a filename template", value="template"),
    ]
    kind = prompts.select(
        "File naming:", choices=choices, default="configured" if custom_default else "title"
    )
    if kind is None:
        return None
    if kind == "configured":
        return None, configured
    if kind == "title":
        return None, None
    if kind == "custom":
        name = prompts.ask_filename()
        if name is None:
            return None
        return name, None
    preset = [Choice(label, value=template) for label, template in NAMING_TEMPLATES]
    if custom_default and all(template != configured for _, template in NAMING_TEMPLATES):
        preset.insert(0, Choice(f"Configured: {configured}", value=configured))
    preset.append(Choice("Enter a custom template", value="__custom__"))
    template = prompts.select("Filename template:", choices=preset)
    if template is None:
        return None
    if template == "__custom__":
        template = prompts.text(
            "yt-dlp output template:",
            default=configured,
            validate=prompts.validate_template_input,
            instruction="(fields like %(title)s and %(ext)s)",
        )
        if template is None:
            return None
    return None, template.strip()


def _naming_label(filename: str | None, template: str | None) -> str:
    if template:
        return f"template: {escape(template)}"
    if filename:
        return f"custom filename: {escape(filename)}"
    return "media title"


def ask_subtitle_choice(info: dict[str, Any]) -> tuple[list[str], bool, str] | None:
    """Returns (languages, automatic, format) or None when cancelled."""
    subs = metadata.list_subtitles(info)
    kinds: list[Choice] = []
    if subs["manual"]:
        kinds.append(Choice("Manual subtitles (written by people)", value="manual"))
    if subs["auto"]:
        kinds.append(Choice("Automatic captions (generated by the site)", value="auto"))
    if not kinds:
        raise MediaError("This media has no subtitles or captions.")
    kind = kinds[0].value if len(kinds) == 1 else prompts.select("Subtitle type:", kinds)
    if kind is None:
        return None

    available = subs[kind]
    preferred = str(settings_core.get("preferred_subtitle_language") or "").strip()
    choices = [
        Choice(
            f"{lang}" + (f"  {ui.symbol('dot')}  {data['name']}" if data["name"] else ""),
            value=lang,
            checked=(lang == preferred),
        )
        for lang, data in sorted(available.items())
    ]
    languages = prompts.checkbox(
        "Select subtitle languages (Space = toggle, Enter = confirm):",
        choices,
        validate=lambda selected: True if selected else "Select at least one language.",
    )
    if languages is None:
        return None
    fmt = prompts.select(
        "Subtitle format:",
        choices=[Choice("SRT — SubRip (.srt)", value="srt"), Choice("VTT — WebVTT (.vtt)", value="vtt")],
        default="srt",
    )
    if fmt is None:
        return None
    return list(languages), kind == "auto", fmt


def ask_download_options(
    info: dict[str, Any],
    *,
    allow_thumbnail: bool = True,
    allow_subtitles: bool = True,
    allow_resume: bool = True,
    default_metadata: bool = True,
) -> dict[str, bool] | None:
    subs = metadata.list_subtitles(info)
    has_subs = allow_subtitles and bool(subs["manual"] or subs["auto"])
    choices: list[Choice] = [
        Choice("Embed metadata (title, uploader, date ...)", value="metadata", checked=default_metadata),
    ]
    if allow_thumbnail:
        choices.append(Choice("Embed thumbnail / cover art", value="thumbnail"))
    if has_subs:
        choices.append(Choice("Download subtitle files (sidecar)", value="subtitles"))
    if allow_resume:
        choices.append(Choice("Resume interrupted downloads", value="resume", checked=True))
    selected = prompts.checkbox("Download options (Space = toggle, Enter = confirm):", choices)
    if selected is None:
        return None
    return {
        "embed_metadata": "metadata" in selected,
        "embed_thumbnail": "thumbnail" in selected,
        "subtitles": "subtitles" in selected,
        "resume": "resume" in selected,
    }


def choose_video_quality(info: dict[str, Any], rows: list[dict[str, Any]]) -> tuple[int | None, str | None] | None:
    """Returns (height, format_id) or None if cancelled."""
    choices: list[Choice] = [Choice("Best available quality", value=("best", None))]
    for row in rows:
        parts = [", ".join(row["containers"])]
        if row.get("codec") and row["codec"] != "-":
            parts.append(row["codec"])
        if row["size"]:
            parts.append(format_size(row["size"]))
        detail = f"  ({' · '.join(parts)})"
        choices.append(Choice(f"{row['height']}p{detail}", value=("height", row["height"])))
    if info.get("formats"):
        choices.append(Choice("Choose a specific format (advanced)", value=("format", None)))

    default_quality = engine.parse_resolution(settings_core.get("default_video_quality"))
    default_value: tuple[str, Any] = (
        ("height", default_quality)
        if default_quality and any(row["height"] == default_quality for row in rows)
        else ("best", None)
    )
    answer = prompts.select("Choose the video quality:", choices=choices, default=default_value)
    if answer is None:
        return None
    kind, value = answer
    if kind == "best":
        return None, None
    if kind == "height":
        return value, None

    formats = ui.show_formats(info)
    format_choices = [
        Choice(
            f"{row['id']}  -  {row['ext']}, {row['resolution']}"
            + (f", {row['vcodec']}" if row["has_video"] else "")
            + (f", {row['acodec']}" if row["has_audio"] else "")
            + (f", {format_size(row['size'])}" if row["size"] else ""),
            value=row["id"],
        )
        for row in formats
    ]
    if not format_choices:
        raise MediaError("No formats are listed for this media.")
    format_id = prompts.select("Choose a format:", choices=format_choices)
    return None if format_id is None else (None, format_id)


# --------------------------------------------------------------------------
# Video
# --------------------------------------------------------------------------

def video_flow() -> None:
    console = get_console()
    url = prompts.ask_url("Video URL (leave empty to go back):")
    if not url:
        return
    info = _load_media(url)
    ui.show_summary(info)
    rows = ui.show_resolutions(info)
    quality = choose_video_quality(info, rows)
    if quality is None:
        return
    height, format_id = quality

    container = ask_container()
    if container is None:
        return
    codec = "any" if format_id else ask_codec()
    if codec is None:
        return

    naming = ask_naming()
    if naming is None:
        return
    filename, template = naming
    folder = prompts.ask_output_folder()
    if folder is None:
        return

    options = ask_download_options(info, allow_thumbnail=(container != "auto"))
    if options is None:
        return
    languages: list[str] | None = None
    auto_subs, sub_fmt = False, "srt"
    if options["subtitles"]:
        chosen = ask_subtitle_choice(info)
        if chosen is None:
            return
        languages, auto_subs, sub_fmt = chosen

    quality_text = format_id if format_id else ("best available" if height is None else f"up to {height}p")
    plan_rows = [
        ("Title", escape(str(info.get("title") or "unknown"))),
        ("Website", escape(website_label(info))),
        ("Quality", escape(quality_text)),
        ("Container", escape(container if container != "auto" else "auto (original streams)")),
        ("Codec", escape("best for the container" if codec == "any" else codec)),
        ("Naming", _naming_label(filename, template)),
        ("Save to", escape(str(folder))),
        ("Metadata", "embed" if options["embed_metadata"] else "no"),
        ("Thumbnail", "embed" if options["embed_thumbnail"] else "no"),
        ("Subtitles", escape(f"{', '.join(languages)} ({'auto' if auto_subs else 'manual'}, {sub_fmt})") if languages else "no"),
        ("Resume", "yes" if options["resume"] else "no"),
    ]
    if not _confirm_plan("Download plan", plan_rows):
        return

    request = requests_core.make_video_request(
        url,
        height=height,
        format_id=format_id,
        filename=filename,
        template=template,
        output_dir=folder,
        container=container,
        codec=codec,
        embed_metadata=options["embed_metadata"],
        embed_thumbnail=options["embed_thumbnail"],
        subtitles=languages,
        auto_subtitles=auto_subs,
        subtitle_format=sub_fmt,
        resume=options["resume"],
    )
    result = requests_core.execute(request, console=console, info=info)
    ui.show_result(result)


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------

def _default_audio_quality() -> str:
    value = str(settings_core.get("default_audio_bitrate") or audio_core.DEFAULT_QUALITY)
    return value if value in audio_core.AUDIO_QUALITIES else audio_core.DEFAULT_QUALITY


def _default_audio_format(formats: tuple[str, ...]) -> str:
    configured = str(settings_core.get("default_audio_format") or audio_core.DEFAULT_FORMAT)
    if configured in formats:
        return configured
    return audio_core.DEFAULT_FORMAT if audio_core.DEFAULT_FORMAT in formats else formats[0]


def _ask_quality(default: str = audio_core.DEFAULT_QUALITY) -> str | None:
    return prompts.select(
        "Audio quality (bitrate):",
        choices=[Choice(f"{q} kbps", value=q) for q in audio_core.AUDIO_QUALITIES],
        default=default,
    )


def audio_flow() -> None:
    console = get_console()
    url = prompts.ask_url("Audio URL (leave empty to go back):")
    if not url:
        return
    info = _load_media(url)
    ui.show_summary(info)

    formats = audio_core.supported_formats()
    fmt = prompts.select(
        "Audio format:",
        choices=[Choice(AUDIO_FORMAT_LABELS[f], value=f) for f in formats],
        default=_default_audio_format(formats),
    )
    if fmt is None:
        return

    quality = _default_audio_quality()
    if fmt in audio_core.LOSSY_FORMATS:
        quality = _ask_quality(quality)
        if quality is None:
            return

    naming = ask_naming()
    if naming is None:
        return
    filename, template = naming
    folder = prompts.ask_output_folder()
    if folder is None:
        return

    allow_thumbnail = fmt in audio_core.THUMBNAIL_FORMATS
    options = ask_download_options(
        info, allow_thumbnail=allow_thumbnail, allow_subtitles=False, allow_resume=False
    )
    if options is None:
        return

    if fmt in audio_core.LOSSLESS_FORMATS or fmt == "original":
        quality_text = "lossless / no bitrate" if fmt in audio_core.LOSSLESS_FORMATS else "keep source quality"
    else:
        quality_text = f"{quality} kbps"
    plan_rows = [
        ("Title", escape(str(info.get("title") or "unknown"))),
        ("Website", escape(website_label(info))),
        ("Format", escape(fmt.upper() if fmt != "original" else "original audio format")),
        ("Quality", escape(quality_text)),
        ("Naming", _naming_label(filename, template)),
        ("Save to", escape(str(folder))),
        ("Metadata", "embed" if options["embed_metadata"] else "no"),
        ("Thumbnail", "embed" if options["embed_thumbnail"] else "no"),
    ]
    if not _confirm_plan("Download plan", plan_rows):
        return

    request = requests_core.make_audio_request(
        url,
        fmt=fmt,
        quality=quality,
        filename=filename,
        template=template,
        output_dir=folder,
        embed_metadata=options["embed_metadata"],
        embed_thumbnail=options["embed_thumbnail"],
    )
    result = requests_core.execute(request, console=console, info=info)
    ui.show_result(result)


# --------------------------------------------------------------------------
# Playlist
# --------------------------------------------------------------------------

def _ask_playlist_subtitles() -> tuple[list[str], bool, str] | None:
    kind = prompts.select(
        "Subtitle type for playlist entries:",
        choices=[
            Choice("Manual subtitles (when available)", value="manual"),
            Choice("Automatic captions (when available)", value="auto"),
        ],
        default="manual",
    )
    if kind is None:
        return None

    def check(value: str) -> bool | str:
        languages = [part.strip() for part in value.split(",") if part.strip()]
        return True if languages else "Enter at least one language code, for example en or en,es."

    preferred = str(settings_core.get("preferred_subtitle_language") or "en")
    answer = prompts.text("Subtitle languages, comma-separated:", default=preferred, validate=check)
    if answer is None:
        return None
    languages = [part.strip() for part in answer.split(",") if part.strip()]
    fmt = prompts.select(
        "Subtitle format:",
        choices=[Choice("SRT (.srt)", value="srt"), Choice("VTT (.vtt)", value="vtt")],
        default="srt",
    )
    if fmt is None:
        return None
    return languages, kind == "auto", fmt


def playlist_flow() -> None:
    console = get_console()
    url = prompts.ask_url("Playlist URL (leave empty to go back):")
    if not url:
        return
    info = _load_playlist(url)
    ui.show_playlist(info)
    entries = playlist_core.playlist_entries(info)

    scope = prompts.select(
        "What do you want to download?",
        choices=[
            Choice("The whole playlist", value="all"),
            Choice("Choose videos from a list", value="pick"),
            Choice("Enter a range or list of numbers (e.g. 1,3,5-8)", value="numbers"),
        ],
        default="all",
    )
    if scope is None:
        return

    items: list[int] | None = None
    if scope == "pick":
        items = prompts.checkbox(
            "Select videos (Space = toggle, Enter = confirm):",
            choices=[
                Choice(
                    f"{e['index']:>3}. {e['title'][:70]}  [{format_duration(e['duration'])}]",
                    value=e["index"],
                )
                for e in entries
            ],
            validate=lambda selected: True if selected else "Select at least one video.",
        )
        if items is None:
            return
    elif scope == "numbers":
        def check(value: str) -> bool | str:
            try:
                playlist_core.parse_selection(value, len(entries))
                return True
            except MediaError as exc:
                return str(exc)

        answer = prompts.text("Video numbers (e.g. 1,3,5-8):", validate=check)
        if answer is None:
            return
        items = playlist_core.parse_selection(answer, len(entries))

    kind = prompts.select(
        "Download as:",
        choices=[Choice("Video", value="video"), Choice("Audio only", value="audio")],
        default="video",
    )
    if kind is None:
        return

    height: int | None = None
    fmt, quality = audio_core.DEFAULT_FORMAT, _default_audio_quality()
    container, codec = "mp4", "any"
    if kind == "video":
        default_height = engine.parse_resolution(settings_core.get("default_video_quality")) or 0
        heights = (2160, 1440, 1080, 720, 480, 360)
        answer = prompts.select(
            "Maximum resolution:",
            choices=[Choice("Best available", value=0)] + [Choice(f"{h}p", value=h) for h in heights],
            default=default_height if default_height in heights else 0,
        )
        if answer is None:
            return
        height = answer or None
        container = ask_container()
        if container is None:
            return
        codec = ask_codec()
        if codec is None:
            return
    else:
        formats = audio_core.supported_formats()
        chosen = prompts.select(
            "Audio format:",
            choices=[Choice(AUDIO_FORMAT_LABELS[f], value=f) for f in formats],
            default=_default_audio_format(formats),
        )
        if chosen is None:
            return
        fmt = chosen
        if fmt in audio_core.LOSSY_FORMATS:
            quality = _ask_quality(quality)
            if quality is None:
                return

    folder = prompts.ask_output_folder()
    if folder is None:
        return

    if kind == "audio":
        thumbnail_ok = fmt in audio_core.THUMBNAIL_FORMATS
    else:
        thumbnail_ok = container != "auto"
    option_choices: list[Choice] = [
        Choice(
            "Skip already downloaded files (recommended)", value="skip",
            checked=bool(settings_core.get("playlist_skip_existing")),
        ),
        Choice(
            "Embed metadata (title, uploader, index ...)", value="metadata",
            checked=bool(settings_core.get("playlist_embed_metadata")),
        ),
    ]
    if thumbnail_ok:
        option_choices.append(Choice("Embed thumbnail / cover art", value="thumbnail"))
    option_choices += [
        Choice("Download subtitle files (when an entry has them)", value="subtitles"),
        Choice("Resume interrupted downloads", value="resume", checked=True),
    ]
    selected = prompts.checkbox("Playlist options (Space = toggle, Enter = confirm):", option_choices)
    if selected is None:
        return

    subtitles: list[str] | None = None
    auto_subs, sub_fmt = False, "srt"
    if "subtitles" in selected:
        chosen_subs = _ask_playlist_subtitles()
        if chosen_subs is None:
            return
        subtitles, auto_subs, sub_fmt = chosen_subs

    count = len(items) if items else len(entries)
    if kind == "audio":
        format_text = fmt.upper() if fmt != "original" else "original audio format"
        if fmt in audio_core.LOSSY_FORMATS:
            format_text += f", {quality} kbps"
    else:
        format_text = f"video up to {height}p" if height else "best available video"
        format_text += f", {container}, codec: {'best' if codec == 'any' else codec}"
    plan_rows = [
        ("Playlist", escape(str(info.get("title") or "Untitled playlist"))),
        ("Videos", f"{count} of {len(entries)}"),
        ("Selection", escape(", ".join(str(i) for i in items)) if items else "all videos"),
        ("Download", escape(format_text)),
        ("Save to", escape(str(folder))),
        ("Skip existing", "yes" if "skip" in selected else "no"),
        ("Metadata", "embed" if "metadata" in selected else "no"),
        ("Thumbnail", "embed" if "thumbnail" in selected else "no"),
        ("Subtitles", escape(f"{', '.join(subtitles)} ({'auto' if auto_subs else 'manual'}, {sub_fmt})") if subtitles else "no"),
        ("Resume", "yes" if "resume" in selected else "no"),
    ]
    if not _confirm_plan("Playlist download plan", plan_rows):
        return

    request = requests_core.make_playlist_request(
        url,
        audio=(kind == "audio"),
        fmt=fmt,
        quality=quality,
        height=height,
        items=items,
        output_dir=folder,
        container=container,
        codec=codec,
        skip_existing=("skip" in selected),
        embed_metadata=("metadata" in selected),
        embed_thumbnail=("thumbnail" in selected),
        subtitles=subtitles,
        auto_subtitles=auto_subs,
        subtitle_format=sub_fmt,
        resume=("resume" in selected),
    )
    result = requests_core.execute(request, console=console, info=info)
    ui.show_result(result)


# --------------------------------------------------------------------------
# Subtitles
# --------------------------------------------------------------------------

def subtitle_flow() -> None:
    console = get_console()
    url = prompts.ask_url("Video URL (leave empty to go back):")
    if not url:
        return
    info = _load_media(url)
    ui.show_summary(info)
    subs = ui.show_subtitles(info)
    if not subs["manual"] and not subs["auto"]:
        raise MediaError("This media has no subtitles or captions.")

    chosen = ask_subtitle_choice(info)
    if chosen is None:
        return
    languages, automatic, sub_fmt = chosen

    mode = prompts.select(
        "Subtitle task:",
        choices=[
            Choice("Download subtitles only (SRT/VTT files)", value="only"),
            Choice("Download the video with subtitle files", value="video"),
        ],
        default="only",
    )
    if mode is None:
        return

    if mode == "only":
        naming = ask_naming()
        if naming is None:
            return
        filename, template = naming
        folder = prompts.ask_output_folder()
        if folder is None:
            return
        plan_rows = [
            ("Title", escape(str(info.get("title") or "unknown"))),
            ("Subtitles", escape(f"{', '.join(languages)} ({'automatic captions' if automatic else 'manual subtitles'}, {sub_fmt.upper()})")),
            ("Naming", _naming_label(filename, template)),
            ("Save to", escape(str(folder))),
        ]
        if not _confirm_plan("Subtitle download plan", plan_rows):
            return
        request = requests_core.make_subtitles_request(
            url, languages, fmt=sub_fmt, automatic=automatic, filename=filename,
            template=template, output_dir=folder,
        )
        result = requests_core.execute(request, console=console, info=info)
        ui.show_result(result)
        return

    rows = metadata.video_resolutions(info)
    choices = [Choice("Best available quality", value=0)]
    for row in rows:
        detail = ", ".join(row["containers"])
        if row["size"]:
            detail += f", {format_size(row['size'])}"
        choices.append(Choice(f"{row['height']}p  ({detail})", value=row["height"]))
    height_answer = prompts.select("Video resolution:", choices=choices, default=0)
    if height_answer is None:
        return
    container = ask_container()
    if container is None:
        return
    folder = prompts.ask_output_folder()
    if folder is None:
        return
    plan_rows = [
        ("Title", escape(str(info.get("title") or "unknown"))),
        ("Video", escape(f"{height_answer}p" if height_answer else "best available") + f", {escape(container)}, codec: best"),
        ("Subtitles", escape(f"{', '.join(languages)} ({'automatic captions' if automatic else 'manual subtitles'}, {sub_fmt.upper()})")),
        ("Save to", escape(str(folder))),
    ]
    if not _confirm_plan("Video + subtitles plan", plan_rows):
        return
    request = requests_core.make_video_request(
        url,
        height=height_answer or None,
        output_dir=folder,
        container=container,
        subtitles=languages,
        auto_subtitles=automatic,
        subtitle_format=sub_fmt,
    )
    result = requests_core.execute(request, console=console, info=info)
    ui.show_result(result)


# --------------------------------------------------------------------------
# Media information (inspection only, downloads nothing)
# --------------------------------------------------------------------------

def show_url_information(url: str) -> None:
    """Show information for a video or a playlist. Nothing is downloaded."""
    with ui.loading("Reading media information"):
        info = metadata.load_media(url, allow_playlist=True)
    if metadata.is_playlist(info):
        ui.show_playlist(info)
    else:
        ui.show_full_info(info)


def info_flow() -> None:
    url = prompts.ask_url("Video or playlist URL (leave empty to go back):")
    if not url:
        return
    show_url_information(url)


# --------------------------------------------------------------------------
# Media converter
# --------------------------------------------------------------------------

def _validate_input_file(value: str) -> bool | str:
    text = value.strip()
    if not text:
        return "Enter the path to a media file."
    try:
        path = engine.expand_path(text)
    except MediaError as exc:
        return str(exc)
    if not path.exists():
        return f"File not found: {path}"
    if not path.is_file():
        return f"Not a file: {path}"
    return True


def _validate_output_file(value: str) -> bool | str:
    text = value.strip()
    if not text:
        return "Enter an output file path."
    if "\x00" in text:
        return "That path is not valid."
    path = engine.expand_path(text)
    if path.exists() and path.is_dir():
        return f"'{path}' is a folder. Enter a file name."
    if not path.parent.exists():
        return f"The folder '{path.parent}' does not exist."
    return True


def _validate_optional_bitrate(value: str) -> bool | str:
    text = value.strip()
    if not text:
        return True
    try:
        converter_core.parse_bitrate(text, "bitrate")
    except MediaError as exc:
        return str(exc)
    return True


def _validate_crf(value: str) -> bool | str:
    try:
        converter_core.parse_crf(value)
    except MediaError as exc:
        return str(exc)
    if not value.strip():
        return "Enter a CRF value from 0 to 51."
    return True


def _ask_convert_height(media: dict[str, Any]) -> Any:
    """Returns an int height, None (keep original) or _CANCELLED."""
    source_height = media.get("height")
    keep_label = f"Keep original resolution ({source_height}p)" if source_height else "Keep original resolution"
    choice = prompts.select(
        "Resolution:",
        choices=[
            Choice(keep_label, value="keep"),
            Choice("2160p (4K)", value="2160"),
            Choice("1440p (2K)", value="1440"),
            Choice("1080p (Full HD)", value="1080"),
            Choice("720p (HD)", value="720"),
            Choice("480p (SD)", value="480"),
            Choice("360p", value="360"),
            Choice("Custom height", value="custom"),
        ],
        default="keep",
    )
    if choice is None:
        return _CANCELLED
    if choice == "keep":
        return None
    if choice != "custom":
        return int(choice)
    custom = prompts.text(
        "Target height in pixels (e.g. 900):",
        default=str(source_height or 720),
        validate=lambda v: True if v.strip().isdigit() and 16 <= int(v.strip()) <= 8640 else "Enter a height between 16 and 8640.",
    )
    if custom is None:
        return _CANCELLED
    return int(custom.strip())


def _ask_audio_bitrate() -> Any:
    """Returns a bitrate string, None ('default') or _CANCELLED."""
    choice = prompts.select(
        "Audio bitrate:",
        choices=[
            Choice("Default (best quality for the codec)", value=""),
            Choice("128 kbps", value="128"),
            Choice("192 kbps (recommended)", value="192"),
            Choice("256 kbps", value="256"),
            Choice("320 kbps", value="320"),
        ],
        default="192",
    )
    if choice is None:
        return _CANCELLED
    return f"{choice}k" if choice else None


def converter_flow() -> None:
    console = get_console()
    answer = prompts.text(
        "Input media file:",
        validate=_validate_input_file,
        instruction="(path to a video or audio file, Ctrl+C = cancel)",
    )
    if answer is None:
        return
    source_path = engine.expand_path(answer)
    with ui.loading("Reading media file"):
        media = converter_core.probe_media(source_path)
    ui.show_probe(media)

    kind_choices: list[Choice] = []
    if media["has_video"]:
        kind_choices.append(Choice("Video — convert to a video file", value="video"))
    if media["has_audio"]:
        kind_choices.append(Choice("Audio — convert or extract audio only", value="audio"))
    if not kind_choices:
        raise MediaError("This file has no audio or video streams to convert.")
    kind = kind_choices[0].value if len(kind_choices) == 1 else prompts.select("What do you want to make?", kind_choices)
    if kind is None:
        return

    encoders = converter_core.available_encoders()
    target: str
    height: int | None = None
    video_codec, audio_codec = "auto", "auto"
    video_bitrate: str | None = None
    audio_bitrate: str | None = None
    crf: int | None = None

    if kind == "video":
        target = prompts.select(
            "Output video format:",
            choices=[Choice(VIDEO_FORMAT_LABELS[f], value=f) for f in converter_core.VIDEO_FORMATS],
            default="mp4",
        )
        if target is None:
            return
        height_value = _ask_convert_height(media)
        if height_value is _CANCELLED:
            return
        height = height_value

        src_vcodec = media.get("video_codec")
        allowed_video = converter_core.available_video_codecs(encoders)
        copy_video_ok = height is None and converter_core.container_allows_video(target, src_vcodec)
        vcodec_choices: list[Choice] = []
        if copy_video_ok:
            vcodec_choices.append(Choice(f"{VIDEO_CODEC_LABELS['copy']}  [{src_vcodec}]", value="copy"))
        for family in ("h264", "hevc", "vp9", "av1"):
            if family in allowed_video:
                vcodec_choices.append(Choice(VIDEO_CODEC_LABELS[family], value=family))
        if not vcodec_choices:
            raise MediaError("FFmpeg on this system has no usable video encoder.")
        default_vcodec = "copy" if copy_video_ok else converter_core.DEFAULT_VIDEO_CODEC[target]
        if not any(choice.value == default_vcodec for choice in vcodec_choices):
            default_vcodec = vcodec_choices[0].value
        video_codec = prompts.select("Video codec:", vcodec_choices, default=default_vcodec)
        if video_codec is None:
            return
        if video_codec != "copy":
            bitrate_text = prompts.text(
                "Video bitrate in kbps (leave empty to use CRF quality):",
                validate=_validate_optional_bitrate,
                instruction="(e.g. 4000, or empty for CRF)",
            )
            if bitrate_text is None:
                return
            if bitrate_text.strip():
                video_bitrate = converter_core.parse_bitrate(bitrate_text, "video bitrate")
            else:
                quality = prompts.select(
                    "Video quality (CRF, lower is better):",
                    choices=[
                        Choice("High quality (CRF 18)", value="18"),
                        Choice("Balanced (CRF 23)", value="23"),
                        Choice("Smaller file (CRF 28)", value="28"),
                        Choice("Custom CRF", value="custom"),
                    ],
                    default="23",
                )
                if quality is None:
                    return
                if quality == "custom":
                    custom = prompts.text("CRF value (0-51):", default="23", validate=_validate_crf)
                    if custom is None:
                        return
                    crf = converter_core.parse_crf(custom)
                else:
                    crf = int(quality)

        if media["has_audio"]:
            src_acodec = media.get("audio_codec")
            allowed_audio = converter_core.available_audio_codecs(encoders)
            copy_audio_ok = converter_core.container_allows_audio(target, src_acodec)
            ac_choices: list[Choice] = []
            if copy_audio_ok:
                ac_choices.append(Choice(f"{AUDIO_CODEC_LABELS['copy']}  [{src_acodec}]", value="copy"))
            families = ("opus",) if target == "webm" else ("aac", "mp3", "opus", "flac")
            for family in families:
                if family in allowed_audio:
                    ac_choices.append(Choice(AUDIO_CODEC_LABELS[family], value=family))
            default_acodec = "copy" if copy_audio_ok else converter_core.DEFAULT_AUDIO_CODEC[target]
            if not any(choice.value == default_acodec for choice in ac_choices):
                default_acodec = ac_choices[0].value
            audio_codec = prompts.select("Audio codec:", ac_choices, default=default_acodec)
            if audio_codec is None:
                return
            if audio_codec in converter_core.LOSSY_AUDIO_CODECS:
                bitrate = _ask_audio_bitrate()
                if bitrate is _CANCELLED:
                    return
                audio_bitrate = bitrate
    else:
        target = prompts.select(
            "Output audio format:",
            choices=[Choice(AUDIO_FORMAT_LABELS[f], value=f) for f in converter_core.AUDIO_FORMATS],
            default="mp3",
        )
        if target is None:
            return
        if converter_core.AUDIO_FORMAT_CODEC[target] in ("mp3", "aac", "opus"):
            bitrate = _ask_audio_bitrate()
            if bitrate is _CANCELLED:
                return
            audio_bitrate = bitrate

    default_out = converter_core.default_output_path(source_path, target)
    out_path: Path
    overwrite = False
    while True:
        out_text = prompts.text(
            "Output file:", default=str(default_out), validate=_validate_output_file,
            instruction="(Enter = use this path)",
        )
        if out_text is None:
            return
        out_path = engine.expand_path(out_text)
        if out_path.resolve() == source_path.resolve():
            ui.print_warning("The output file must be different from the input file.")
            default_out = out_path.with_name(f"{out_path.stem}-converted{out_path.suffix}")
            continue
        if out_path.exists():
            answer = prompts.confirm(f"{out_path} already exists. Overwrite it?", default=False)
            if answer is None:
                return
            if not answer:
                ui.print_info("Choose another output file.")
                default_out = out_path
                continue
            overwrite = True
        break

    plan = converter_core.ConversionPlan(
        input_path=source_path,
        output_path=out_path,
        target_format=target,
        video_codec=video_codec,
        audio_codec=audio_codec,
        audio_bitrate=audio_bitrate,
        video_bitrate=video_bitrate,
        height=height,
        crf=crf,
        overwrite=overwrite,
    )
    with ui.loading("Checking conversion settings"):
        converter_core.build_command(plan, media)  # fail early with a clear message

    if kind == "video":
        video_text = f"{video_codec}" + (" (no re-encode)" if video_codec == "copy" else "")
        if height:
            video_text += f", height {height}p"
        if video_bitrate:
            video_text += f", {video_bitrate}"
        elif video_codec != "copy":
            video_text += f", CRF {crf if crf is not None else 23}"
        audio_text = audio_codec if audio_codec != "copy" else "copy (no re-encode)"
        if audio_bitrate and audio_codec in converter_core.LOSSY_AUDIO_CODECS:
            audio_text += f", {audio_bitrate}"
        if not media["has_audio"]:
            audio_text = "none (input has no audio)"
    else:
        video_text = "none (audio only)"
        audio_text = converter_core.AUDIO_FORMAT_CODEC[target] + (f", {audio_bitrate}" if audio_bitrate else "")

    plan_rows = [
        ("Input", escape(str(source_path))),
        ("Output", escape(str(out_path))),
        ("Format", escape(target.upper())),
        ("Video", escape(video_text)),
        ("Audio", escape(audio_text)),
        ("Overwrite", "yes" if overwrite else "no"),
    ]
    if not _confirm_plan("Conversion plan", plan_rows, action="Start the conversion?"):
        return

    output = converter_core.run_conversion(plan, console)
    size = format_size(output.stat().st_size, approximate=False)
    ui.print_success(f"Saved {output}\nSize: {size}", title="Conversion complete")


# --------------------------------------------------------------------------
# Dependency Manager and About
# --------------------------------------------------------------------------

def dependency_flow() -> None:
    dependency_manager.run_dependency_manager()


def about_flow() -> None:
    ui.show_about(dependency_manager.current_status())


# --------------------------------------------------------------------------
# Download Queue
# --------------------------------------------------------------------------


def _ask_task_id(message: str = "Task ID:") -> int | None:
    answer = prompts.text(
        message,
        validate=lambda value: True if value.strip().isdigit() else "Enter a task number from the queue table.",
    )
    if answer is None:
        return None
    return int(answer.strip())


def _queue_add() -> str:
    url = prompts.ask_url("Download URL (leave empty to go back):")
    if not url:
        return ""
    kind = prompts.select(
        "Download type (uses your saved defaults):",
        choices=[
            Choice("Video", value="video"),
            Choice("Audio only", value="audio"),
        ],
        default="video",
    )
    if kind is None:
        return ""
    info = _load_media(url)
    ui.show_summary(info)
    title = str(info.get("title") or url)
    if kind == "video":
        request = requests_core.make_video_request(
            url,
            height=settings_core.get("default_video_quality"),
            container=settings_core.get("default_video_format"),
            codec="any",
            output_dir=engine.default_output_dir(),
            embed_metadata=True,
        )
    else:
        request = requests_core.make_audio_request(
            url,
            fmt=settings_core.get("default_audio_format"),
            quality=settings_core.get("default_audio_bitrate"),
            output_dir=engine.default_output_dir(),
            embed_metadata=True,
        )
    task = queue_core.add_task(request, title=title)
    return (
        f"[ok]{ui.symbol('ok')}[/] Added to the queue as task {task.id}: {escape(task.title)} "
        f"[muted]({escape(task.format_label)})[/]"
    )


def _queue_action(choice: str, manager: queue_core.QueueManager) -> str:
    """Run one Download Queue menu action and return a status line."""
    if choice == "status":
        return ""
    if choice == "add":
        return _queue_add()
    if choice == "start":
        if not queue_core.has_pending():
            return "[muted]There are no queued tasks to start.[/]"
        manager.start()
        return (
            "[brand]Downloads started in the background.[/] Use [bold]Live monitor[/] "
            "or reopen this menu to check progress."
        )
    if choice == "monitor":
        if not queue_core.has_pending():
            return "[muted]The queue has no queued or running tasks.[/]"
        if not manager.is_running:
            manager.start()
        ui.monitor_queue(manager)
        stats = queue_core.queue_overall()
        return "[brand]Queue:[/] " + ui.queue_overall_text(stats)
    if choice == "pause":
        task_id = _ask_task_id()
        if task_id is None:
            return ""
        task = queue_core.get_task(task_id)
        queue_core.pause_task(task_id)
        if task.status == "running":
            return f"[warn]Pause requested for task {task_id}. It becomes paused in a moment.[/]"
        return f"[ok]{ui.symbol('ok')}[/] Task {task_id} is paused."
    if choice == "resume":
        task_id = _ask_task_id()
        if task_id is None:
            return ""
        queue_core.resume_task(task_id)
        if manager.is_running:
            manager.start()
            return f"[ok]{ui.symbol('ok')}[/] Task {task_id} resumed and queued again."
        return f"[ok]{ui.symbol('ok')}[/] Task {task_id} queued again. Choose 'Start downloads' to run it."
    if choice == "cancel":
        task_id = _ask_task_id()
        if task_id is None:
            return ""
        task = queue_core.get_task(task_id)
        queue_core.cancel_task(task_id)
        if task.status == "running":
            return f"[warn]Cancel requested for task {task_id}. It stops in a moment.[/]"
        return f"[ok]{ui.symbol('ok')}[/] Task {task_id} cancelled."
    if choice == "remove":
        task_id = _ask_task_id()
        if task_id is None:
            return ""
        queue_core.remove_task(task_id)
        return f"[ok]{ui.symbol('ok')}[/] Task {task_id} removed from the queue."
    if choice == "retry":
        task_id = _ask_task_id()
        if task_id is None:
            return ""
        queue_core.retry_task(task_id)
        if manager.is_running:
            manager.start()
            return f"[ok]{ui.symbol('ok')}[/] Task {task_id} queued again and started."
        return f"[ok]{ui.symbol('ok')}[/] Task {task_id} queued again. Choose 'Start downloads' to run it."
    if choice == "clear":
        removed = queue_core.clear_finished()
        return f"[ok]{ui.symbol('ok')}[/] Removed {removed} finished task(s) from the queue."
    if choice == "concurrency":
        limit = prompts.text(
            f"Maximum simultaneous downloads ({settings_core.MIN_CONCURRENCY}-{settings_core.MAX_CONCURRENCY}):",
            default=str(manager.max_concurrency),
            validate=_validate_concurrency,
        )
        if limit is None:
            return ""
        number = int(limit.strip())
        settings_core.set_value("max_concurrent_downloads", number)
        manager.set_max_concurrency(number)
        return f"[ok]{ui.symbol('ok')}[/] Concurrency limit set to {number}."
    return ""


def _validate_concurrency(value: str) -> bool | str:
    text = value.strip()
    try:
        number = int(text)
    except ValueError:
        return f"Enter a number from {settings_core.MIN_CONCURRENCY} to {settings_core.MAX_CONCURRENCY}."
    if not settings_core.MIN_CONCURRENCY <= number <= settings_core.MAX_CONCURRENCY:
        return f"Enter a number from {settings_core.MIN_CONCURRENCY} to {settings_core.MAX_CONCURRENCY}."
    return True


def queue_flow() -> None:
    console = get_console()
    manager = queue_core.get_manager()
    message = ""
    while True:
        ui.clear_screen()
        ui.show_banner()
        console.print(ui.queue_panel(queue_core.list_tasks()))
        if message:
            console.print(message)
        console.print()
        choice = prompts.select(
            "Download Queue:",
            choices=[
                Choice("Show queue status", value="status"),
                Choice("Add a download to the queue", value="add"),
                Choice("Start downloads", value="start"),
                Choice("Live monitor", value="monitor"),
                Choice("Pause a task", value="pause"),
                Choice("Resume a paused task", value="resume"),
                Choice("Cancel a task", value="cancel"),
                Choice("Remove a task from the queue", value="remove"),
                Choice("Retry a failed task", value="retry"),
                Choice("Clear finished tasks", value="clear"),
                Choice("Change the concurrency limit", value="concurrency"),
                Choice("Back to main menu", value="back"),
            ],
        )
        if choice in (None, "back"):
            return
        try:
            message = _queue_action(choice, manager)
        except MediaError as exc:
            message = f"[err]{ui.symbol('fail')} {escape(str(exc))}[/]"


# --------------------------------------------------------------------------
# Download History
# --------------------------------------------------------------------------


def _history_action(choice: str, state: dict[str, Any]) -> str:
    if choice == "recent":
        state["search"] = None
        state["status"] = None
        return ""
    if choice == "search":
        term = prompts.text(
            "Search text (title, URL, format or file):",
            validate=lambda value: True if value.strip() else "Enter text to search for, or press Ctrl+C to go back.",
        )
        if term is None:
            return ""
        state["search"] = term.strip()
        found = history_core.list_entries(search=state["search"], limit=50)
        return f"[brand]Search:[/] {escape(state['search'])} — {len(found)} result(s)."
    if choice == "failed":
        state["status"] = history_core.STATUS_FAILED
        state["search"] = None
        return "[brand]Showing failed downloads only.[/]"
    if choice == "retry":
        entry_id = _ask_task_id("History entry ID to retry:")
        if entry_id is None:
            return ""
        entry = history_core.get(entry_id)
        if entry is None:
            raise MediaError(f"History entry {entry_id} does not exist.")
        if entry.status not in (history_core.STATUS_FAILED, history_core.STATUS_INTERRUPTED, history_core.STATUS_CANCELLED):
            raise MediaError(
                f"History entry {entry_id} is '{entry.status}'. Only failed, interrupted or cancelled downloads can be retried."
            )
        request = entry.request()
        task = queue_core.add_task(request, title=entry.title)
        manager = queue_core.get_manager()
        if not manager.is_running:
            manager.start()
        return (
            f"[ok]{ui.symbol('ok')}[/] History entry {entry_id} was added to the queue as task {task.id}. "
            "Use Download Queue to watch it."
        )
    if choice == "locate":
        entry_id = _ask_task_id("History entry ID to locate:")
        if entry_id is None:
            return ""
        entry = history_core.get(entry_id)
        if entry is None:
            raise MediaError(f"History entry {entry_id} does not exist.")
        if not entry.file_location:
            raise MediaError(f"History entry {entry_id} has no saved file.")
        note = "file exists" if entry.exists else "file is missing (moved or deleted)"
        return f"[brand]Location:[/] {escape(entry.file_location)}  [muted]({note})[/]"
    if choice == "clear":
        if not prompts.confirm("Delete every entry in the download history?", default=False):
            return "[brand]History was not changed.[/]"
        removed = history_core.clear()
        state["search"] = None
        state["status"] = None
        return f"[ok]{ui.symbol('ok')}[/] Cleared {removed} history entries."
    return ""


def history_flow() -> None:
    console = get_console()
    state: dict[str, Any] = {"search": None, "status": None}
    message = ""
    while True:
        ui.clear_screen()
        ui.show_banner()
        entries = history_core.list_entries(search=state["search"], status=state["status"], limit=20)
        ui.show_history(entries, search=state["search"], status=state["status"])
        if message:
            console.print(message)
        console.print()
        choices: list[Choice] = [Choice("Show recent downloads", value="recent")]
        choices.append(Choice("Search history", value="search"))
        choices.append(Choice("Show failed downloads only", value="failed"))
        choices.append(Choice("Retry a failed or interrupted download", value="retry"))
        choices.append(Choice("Locate a saved file", value="locate"))
        choices.append(Choice("Clear history", value="clear"))
        choices.append(Choice("Back to main menu", value="back"))
        choice = prompts.select("Download History:", choices=choices)
        if choice in (None, "back"):
            return
        try:
            message = _history_action(choice, state)
        except MediaError as exc:
            message = f"[err]{ui.symbol('fail')} {escape(str(exc))}[/]"


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


def _validate_setting(key: str):
    def check(value: str) -> bool | str:
        try:
            settings_core.validate(key, value)
        except MediaError as exc:
            return str(exc)
        return True

    return check


def _edit_setting(key: str, current: Any) -> Any:
    """Ask for one setting value. Returns the new value, or None when cancelled."""
    if isinstance(current, bool):
        return prompts.confirm(settings_core.DESCRIPTIONS[key], default=current)
    if key == "max_concurrent_downloads":
        answer = prompts.text(
            settings_core.DESCRIPTIONS[key],
            default=str(current),
            validate=_validate_concurrency,
        )
        return None if answer is None else int(answer.strip())
    if key == "default_video_format":
        return prompts.select(
            settings_core.DESCRIPTIONS[key],
            choices=[
                Choice("MP4 — plays almost everywhere", value="mp4"),
                Choice("MKV — keeps most codecs", value="mkv"),
                Choice("Auto — keep the original streams", value="auto"),
            ],
            default=current,
        )
    if key == "default_audio_format":
        return prompts.select(
            settings_core.DESCRIPTIONS[key],
            choices=[
                Choice(AUDIO_FORMAT_LABELS[fmt], value=fmt) for fmt in settings_core.AUDIO_FORMATS
            ],
            default=current,
        )
    if key == "default_audio_bitrate":
        return prompts.select(
            settings_core.DESCRIPTIONS[key],
            choices=[Choice(f"{rate} kbps", value=rate) for rate in settings_core.AUDIO_BITRATES],
            default=str(current),
        )
    if key == "terminal_theme":
        return prompts.select(
            settings_core.DESCRIPTIONS[key],
            choices=[
                Choice("Default — cyan and violet on dark terminals", value="default"),
                Choice("High contrast — brighter colours", value="high-contrast"),
                Choice("Monochrome — no colours, text only", value="mono"),
            ],
            default=current,
        )
    return prompts.text(
        settings_core.DESCRIPTIONS[key],
        default=str(current),
        validate=_validate_setting(key),
        instruction="(Enter = keep this value)",
    )


def _settings_action(choice: str) -> str:
    if choice == "reset":
        if not prompts.confirm("Restore every setting to its default value?", default=False):
            return "[brand]Settings were not changed.[/]"
        settings_core.reset()
        queue_core.get_manager().sync_from_settings()
        return f"[ok]{ui.symbol('ok')}[/] All settings were restored to their defaults."
    current = settings_core.get(choice)
    value = _edit_setting(choice, current)
    if value is None:
        return ""
    stored = settings_core.set_value(choice, value)
    if choice == "max_concurrent_downloads":
        queue_core.get_manager().set_max_concurrency(stored)
    shown = ("true" if stored else "false") if isinstance(stored, bool) else str(stored)
    # The console may have been rebuilt by a theme change.
    return f"[ok]{ui.symbol('ok')}[/] Saved {escape(choice)} = {escape(shown)}"


def settings_flow() -> None:
    message = ""
    while True:
        ui.clear_screen()
        ui.show_banner()
        ui.show_settings(settings_core.all_values(), settings_core.settings_path())
        if message:
            get_console().print(message)
        get_console().print()
        choices: list[Choice | Separator] = [
            Choice(f"{key}  —  {settings_core.DESCRIPTIONS[key]}", value=key)
            for key in settings_core.DEFAULTS
        ]
        choices.append(Separator())
        choices.append(Choice("Restore defaults", value="reset"))
        choices.append(Choice("Back to main menu", value="back"))
        choice = prompts.select("Settings:", choices=choices)
        if choice in (None, "back"):
            return
        try:
            message = _settings_action(choice)
        except MediaError as exc:
            message = f"[err]{ui.symbol('fail')} {escape(str(exc))}[/]"
