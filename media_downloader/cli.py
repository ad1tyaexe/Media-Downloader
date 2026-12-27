"""Command-line interface (Typer).

Every command calls the same core functions as the interactive dashboard.
Running the program without a command starts the dashboard on a terminal.
"""

from __future__ import annotations

import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

import typer

from . import APP_NAME, __version__
from . import converter as converter_core
from . import dashboard, dependency_manager
from . import deps as deps_core
from . import engine, history as history_core, metadata, playlist as playlist_core, ui
from . import queue as queue_core
from . import requests as requests_core
from . import settings as settings_core
from . import subtitles as subtitles_core
from .console import get_console
from .errors import MediaError
from .requests import DownloadRequest

app = typer.Typer(
    add_completion=False,
    pretty_exceptions_enable=False,
    context_settings={"help_option_names": ["-h", "--help"]},
    help=(
        "Download video, audio, playlists and subtitles, inspect media and convert files with FFmpeg. "
        "Manage a download queue, download history and settings.\n\n"
        "Run without a command on a terminal to open the interactive dashboard."
    ),
)
queue_app = typer.Typer(
    help="Manage the download queue: add tasks, run the queue, pause, resume, cancel, remove and retry.",
    no_args_is_help=True,
)
history_app = typer.Typer(
    help="View, search, retry, locate and clear the download history.",
    no_args_is_help=True,
)
settings_app = typer.Typer(
    help="Show, change and restore persistent settings.",
    no_args_is_help=True,
)
app.add_typer(queue_app, name="queue")
app.add_typer(history_app, name="history")
app.add_typer(settings_app, name="settings")


# --------------------------------------------------------------------------
# Shared plumbing
# --------------------------------------------------------------------------

@contextmanager
def handled() -> Iterator[None]:
    """Show understandable errors and exit with a failure code instead of a traceback."""
    try:
        yield
    except MediaError as exc:
        ui.print_error(str(exc))
        raise typer.Exit(1) from None
    except KeyboardInterrupt:
        get_console().print("\n[warn]Cancelled.[/]")
        raise typer.Exit(130) from None


def _finish(result: engine.DownloadResult) -> None:
    ui.show_result(result)
    if not result.files and not result.skipped:
        raise typer.Exit(1)


def _split_languages(value: Optional[str]) -> Optional[list[str]]:
    if value is None:
        return None
    languages = [part.strip() for part in value.split(",") if part.strip()]
    return languages or None


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"{APP_NAME} {__version__}")
        raise typer.Exit()


def _confirm_or_fail(question: str, assume_yes: bool, yes_hint: str) -> bool:
    """Ask a yes/no question on a terminal. Returns False when the user says no."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        raise MediaError(f"Confirmation is required. {yes_hint}")
    return bool(typer.confirm(question, default=False))


def _setting_template(cfg: dict, output: Optional[str], template: Optional[str]) -> Optional[str]:
    """Effective template: an explicit one, or the configured one when it is not the default."""
    if template is not None:
        return template
    if output:
        return None
    configured = cfg["filename_template"]
    return configured if configured != settings_core.DEFAULT_TEMPLATE else None


def _print_added(task: queue_core.QueueTask) -> None:
    ui.kv_panel(
        "Added to the download queue",
        [
            ("Task", str(task.id)),
            ("Title", ui.escape(task.title)),
            ("Type", task.kind),
            ("Format", ui.escape(task.format_label)),
            ("Status", task.status_label),
        ],
    )
    get_console().print("[muted]Start the queue with 'media-downloader queue run'.[/]")


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    version: bool = typer.Option(
        False, "--version", "-V", callback=_version_callback, is_eager=True,
        help="Show the version and exit.",
    ),
) -> None:
    """Open the interactive dashboard when no command is given."""
    if ctx.invoked_subcommand is None:
        if sys.stdin.isatty() and sys.stdout.isatty():
            with handled():
                dashboard.run_dashboard()
        else:
            typer.echo(ctx.get_help())
            raise typer.Exit(1)


# --------------------------------------------------------------------------
# Download commands
# --------------------------------------------------------------------------

@app.command()
def video(
    url: str = typer.Argument(..., help="Link to the video."),
    resolution: Optional[str] = typer.Option(
        None, "--resolution", "-r", help="'best' or a height such as 720 or 1080p. Default: from settings (best)."
    ),
    format_id: Optional[str] = typer.Option(None, "--format-id", "-f", help="Exact format ID (see the 'info' command)."),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Custom filename, without extension."),
    container: Optional[str] = typer.Option(
        None, "--container", "-c", help="Output container: mp4, mkv or auto. Default: from settings (mp4)."
    ),
    codec: str = typer.Option("any", "--codec", help="Preferred video codec: any, h264, vp9, av1 or hevc."),
    directory: Optional[str] = typer.Option(
        None, "--directory", "-d", help="Output folder. Default: from settings (normally ~/Downloads)."
    ),
    template: Optional[str] = typer.Option(
        None, "--template", "-t", help="yt-dlp filename template. Default: from settings."
    ),
    embed_metadata: bool = typer.Option(False, "--embed-metadata", help="Embed title, uploader and date in the file."),
    embed_thumbnail: bool = typer.Option(False, "--embed-thumbnail", help="Embed the cover image (MP4 and MKV only)."),
    sub_langs: Optional[str] = typer.Option(None, "--sub-langs", help="Also download subtitle files for these languages, e.g. en,es."),
    auto_subs: bool = typer.Option(False, "--auto-subs", help="Use automatic captions for --sub-langs."),
    sub_format: str = typer.Option("srt", "--sub-format", help="Subtitle format for --sub-langs: srt or vtt."),
    resume: bool = typer.Option(True, "--resume/--no-resume", help="Resume interrupted downloads."),
) -> None:
    """Download a video to your Downloads folder (or another folder)."""
    with handled():
        if output and template:
            raise MediaError("Choose either --output or --template, not both.")
        cfg = settings_core.all_values()
        url = metadata.validate_url(url)
        languages = _split_languages(sub_langs)
        request = requests_core.make_video_request(
            url,
            height=resolution if resolution is not None else cfg["default_video_quality"],
            format_id=format_id,
            filename=output,
            template=_setting_template(cfg, output, template),
            output_dir=directory or cfg["default_download_dir"],
            container=container if container is not None else cfg["default_video_format"],
            codec=codec,
            embed_metadata=embed_metadata,
            embed_thumbnail=embed_thumbnail,
            subtitles=languages,
            auto_subtitles=auto_subs,
            subtitle_format=sub_format,
            resume=resume,
        )
        info = metadata.load_media(url)
        ui.show_summary(info)
        if languages:
            subtitles_core.validate_languages(info, languages, auto_subs)
        _finish(requests_core.execute(request, console=get_console(), info=info))


@app.command()
def audio(
    url: str = typer.Argument(..., help="Link to the video or audio."),
    format: Optional[str] = typer.Option(
        None, "--format", "-f", help="mp3, m4a, wav, flac, opus or original. Default: from settings (mp3)."
    ),
    quality: Optional[str] = typer.Option(
        None, "--quality", "-q", help="Bitrate in kbps: 128, 192, 256 or 320. Default: from settings (192)."
    ),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Custom filename, without extension."),
    directory: Optional[str] = typer.Option(
        None, "--directory", "-d", help="Output folder. Default: from settings (normally ~/Downloads)."
    ),
    template: Optional[str] = typer.Option(None, "--template", "-t", help="yt-dlp filename template."),
    embed_metadata: bool = typer.Option(False, "--embed-metadata", help="Embed title, artist, date and more."),
    embed_thumbnail: bool = typer.Option(False, "--embed-thumbnail", help="Embed cover art (MP3, M4A, FLAC, OPUS)."),
) -> None:
    """Download only the audio, converted with FFmpeg when needed."""
    with handled():
        if output and template:
            raise MediaError("Choose either --output or --template, not both.")
        cfg = settings_core.all_values()
        url = metadata.validate_url(url)
        request = requests_core.make_audio_request(
            url,
            fmt=format if format is not None else cfg["default_audio_format"],
            quality=quality if quality is not None else cfg["default_audio_bitrate"],
            filename=output,
            template=_setting_template(cfg, output, template),
            output_dir=directory or cfg["default_download_dir"],
            embed_metadata=embed_metadata,
            embed_thumbnail=embed_thumbnail,
        )
        info = metadata.load_media(url)
        ui.show_summary(info)
        _finish(requests_core.execute(request, console=get_console(), info=info))


@app.command()
def playlist(
    url: str = typer.Argument(..., help="Link to the playlist."),
    items: Optional[str] = typer.Option(None, "--items", "-i", help="Only these videos, e.g. 1,3,5-7. Default: all."),
    as_audio: bool = typer.Option(False, "--audio", "-a", help="Download audio only."),
    resolution: Optional[str] = typer.Option(
        None, "--resolution", "-r", help="Video resolution: 'best' or a height such as 720. Default: from settings."
    ),
    format: Optional[str] = typer.Option(
        None, "--format", "-f", help="Audio format with --audio. Default: from settings (mp3)."
    ),
    quality: Optional[str] = typer.Option(
        None, "--quality", "-q", help="Audio bitrate in kbps with --audio. Default: from settings (192)."
    ),
    directory: Optional[str] = typer.Option(
        None, "--directory", "-d", help="Output folder. Default: from settings (normally ~/Downloads)."
    ),
    container: Optional[str] = typer.Option(
        None, "--container", "-c", help="Video container: mp4, mkv or auto. Default: from settings (mp4)."
    ),
    codec: str = typer.Option("any", "--codec", help="Preferred video codec: any, h264, vp9, av1 or hevc."),
    skip_existing: Optional[bool] = typer.Option(
        None, "--skip-existing/--no-skip-existing",
        help="Skip videos that were already downloaded. Default: from settings (skip).",
    ),
    embed_metadata: bool = typer.Option(False, "--embed-metadata", help="Embed metadata in each file."),
    embed_thumbnail: bool = typer.Option(False, "--embed-thumbnail", help="Embed the cover image in each file."),
    sub_langs: Optional[str] = typer.Option(None, "--sub-langs", help="Also download subtitle files for these languages."),
    auto_subs: bool = typer.Option(False, "--auto-subs", help="Use automatic captions for --sub-langs."),
    sub_format: str = typer.Option("srt", "--sub-format", help="Subtitle format for --sub-langs: srt or vtt."),
    resume: bool = typer.Option(True, "--resume/--no-resume", help="Resume interrupted downloads."),
) -> None:
    """Download a whole playlist, or selected videos from it."""
    with handled():
        cfg = settings_core.all_values()
        url = metadata.validate_url(url)
        languages = _split_languages(sub_langs)

        def build(selected: Optional[list[int]]) -> DownloadRequest:
            effective_skip = (
                skip_existing if skip_existing is not None else bool(cfg["playlist_skip_existing"])
            )
            if as_audio:
                return requests_core.make_playlist_request(
                    url,
                    audio=True,
                    fmt=format if format is not None else cfg["default_audio_format"],
                    quality=quality if quality is not None else cfg["default_audio_bitrate"],
                    items=selected,
                    output_dir=directory or cfg["default_download_dir"],
                    skip_existing=effective_skip,
                    embed_metadata=embed_metadata,
                    embed_thumbnail=embed_thumbnail,
                    subtitles=languages,
                    auto_subtitles=auto_subs,
                    subtitle_format=sub_format,
                    resume=resume,
                )
            return requests_core.make_playlist_request(
                url,
                audio=False,
                height=resolution if resolution is not None else cfg["default_video_quality"],
                items=selected,
                output_dir=directory or cfg["default_download_dir"],
                container=container if container is not None else cfg["default_video_format"],
                codec=codec,
                skip_existing=effective_skip,
                embed_metadata=embed_metadata,
                embed_thumbnail=embed_thumbnail,
                subtitles=languages,
                auto_subtitles=auto_subs,
                subtitle_format=sub_format,
                resume=resume,
            )

        request = build(None)  # validate format choices before any network access
        info = playlist_core.load_playlist(url)
        ui.show_playlist(info, limit=15)
        if items:
            selected = playlist_core.parse_selection(items, len(playlist_core.playlist_entries(info)))
            request = build(selected)
        _finish(requests_core.execute(request, console=get_console(), info=info))


@app.command()
def subtitles(
    url: str = typer.Argument(..., help="Link to the video."),
    lang: Optional[str] = typer.Option(None, "--lang", "-l", help="Language codes, e.g. en or en,es. Omit to list what is available."),
    auto: bool = typer.Option(False, "--auto", help="Use automatic captions instead of manual subtitles."),
    format: str = typer.Option("srt", "--format", "-f", help="srt or vtt."),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Custom filename, without extension."),
    directory: Optional[str] = typer.Option(
        None, "--directory", "-d", help="Output folder. Default: from settings (normally ~/Downloads)."
    ),
) -> None:
    """Download subtitles (or list the available subtitle languages)."""
    with handled():
        cfg = settings_core.all_values()
        url = metadata.validate_url(url)
        info = metadata.load_media(url)
        if not lang:
            ui.show_summary(info)
            ui.show_subtitles(info)
            get_console().print(
                "Choose languages with [bold]--lang[/] (add [bold]--auto[/] for automatic captions)."
            )
            raise typer.Exit(1)
        languages = _split_languages(lang)
        if not languages:
            raise MediaError("Choose at least one subtitle language, e.g. --lang en.")
        request = requests_core.make_subtitles_request(
            url,
            languages,
            fmt=format,
            automatic=auto,
            filename=output,
            output_dir=directory or cfg["default_download_dir"],
        )
        _finish(requests_core.execute(request, console=get_console(), info=info))


# --------------------------------------------------------------------------
# Inspection and conversion
# --------------------------------------------------------------------------

@app.command()
def info(url: str = typer.Argument(..., help="Link to a video or playlist.")) -> None:
    """Show title, description, formats, codecs, audio streams, subtitles and sizes. Nothing is downloaded."""
    with handled():
        url = metadata.validate_url(url)
        info_data = metadata.load_media(url, allow_playlist=True)
        if metadata.is_playlist(info_data):
            ui.show_playlist(info_data)
        else:
            ui.show_full_info(info_data)


@app.command()
def convert(
    input_file: str = typer.Argument(..., metavar="INPUT", help="Path to the media file to convert."),
    to: str = typer.Option(..., "--to", "-t", help="Output format: mp4, mkv, webm, mov, mp3, m4a, wav, flac or opus."),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Output file path (default: next to the input file)."),
    video_codec: str = typer.Option("auto", "--video-codec", help="auto, copy, h264, hevc, vp9 or av1."),
    audio_codec: str = typer.Option("auto", "--audio-codec", help="auto, copy, aac, mp3, opus, vorbis, flac or pcm_s16le."),
    audio_bitrate: Optional[str] = typer.Option(None, "--audio-bitrate", help="Audio bitrate in kbps, e.g. 192."),
    video_bitrate: Optional[str] = typer.Option(None, "--video-bitrate", help="Video bitrate in kbps, e.g. 4000."),
    resolution: str = typer.Option("source", "--resolution", "-r", help="Target height such as 720 or 1080p; 'source' keeps the original."),
    crf: Optional[str] = typer.Option(None, "--crf", help="Video quality 0-51 for re-encoding (lower is better; default 23)."),
    overwrite: bool = typer.Option(False, "--overwrite", "-y", help="Overwrite the output file if it exists."),
) -> None:
    """Convert a local media file with FFmpeg: video, audio, extraction, resizing and bitrate."""
    with handled():
        target = converter_core.normalize_target(to)
        source = engine.expand_path(input_file)
        plan = converter_core.ConversionPlan(
            input_path=source,
            output_path=(
                engine.expand_path(output) if output else converter_core.default_output_path(source, target)
            ),
            target_format=target,
            video_codec=video_codec,
            audio_codec=audio_codec,
            audio_bitrate=converter_core.parse_bitrate(audio_bitrate, "audio bitrate"),
            video_bitrate=converter_core.parse_bitrate(video_bitrate, "video bitrate"),
            height=converter_core.parse_height(resolution),
            crf=converter_core.parse_crf(crf),
            overwrite=overwrite,
        )
        media = converter_core.probe_media(source)
        ui.show_probe(media)
        output_path = converter_core.run_conversion(plan, get_console())
        size = metadata.format_size(output_path.stat().st_size, approximate=False)
        ui.print_success(f"Saved {output_path}\nSize: {size}", title="Conversion complete")


# --------------------------------------------------------------------------
# Download queue
# --------------------------------------------------------------------------

@queue_app.command("add")
def queue_add(
    url: str = typer.Argument(..., help="Link to the media."),
    kind: str = typer.Option("video", "--type", help="Task type: video, audio or playlist."),
    resolution: Optional[str] = typer.Option(None, "--resolution", "-r", help="Video quality: 'best' or a height such as 720. Default: from settings."),
    format_id: Optional[str] = typer.Option(None, "--format-id", help="Exact video format ID (see 'info')."),
    output: Optional[str] = typer.Option(None, "--output", "-o", help="Custom filename, without extension."),
    container: Optional[str] = typer.Option(None, "--container", "-c", help="Video container: mp4, mkv or auto. Default: from settings."),
    codec: str = typer.Option("any", "--codec", help="Preferred video codec: any, h264, vp9, av1 or hevc."),
    directory: Optional[str] = typer.Option(None, "--directory", "-d", help="Output folder. Default: from settings."),
    template: Optional[str] = typer.Option(None, "--template", "-t", help="yt-dlp filename template. Default: from settings."),
    audio_only: bool = typer.Option(False, "--audio", "-a", help="Playlist tasks: download audio only."),
    format: Optional[str] = typer.Option(None, "--format", help="Audio format for audio and playlist tasks. Default: from settings (mp3)."),
    quality: Optional[str] = typer.Option(None, "--quality", "-q", help="Audio bitrate in kbps. Default: from settings (192)."),
    items: Optional[str] = typer.Option(None, "--items", "-i", help="Playlist items, e.g. 1,3,5-7. Default: all."),
    skip_existing: Optional[bool] = typer.Option(None, "--skip-existing/--no-skip-existing", help="Playlist tasks: skip already downloaded videos. Default: from settings."),
    embed_metadata: bool = typer.Option(False, "--embed-metadata", help="Embed metadata in the file."),
    embed_thumbnail: bool = typer.Option(False, "--embed-thumbnail", help="Embed the cover image."),
    sub_langs: Optional[str] = typer.Option(None, "--sub-langs", help="Also download subtitle files for these languages."),
    auto_subs: bool = typer.Option(False, "--auto-subs", help="Use automatic captions for --sub-langs."),
    sub_format: str = typer.Option("srt", "--sub-format", help="Subtitle format: srt or vtt."),
    resume: bool = typer.Option(True, "--resume/--no-resume", help="Resume interrupted downloads."),
) -> None:
    """Add one download task to the persistent queue."""
    with handled():
        cfg = settings_core.all_values()
        kind = (kind or "").strip().lower()
        if kind not in ("video", "audio", "playlist"):
            raise MediaError(f"Unknown task type '{kind}'. Choose video, audio or playlist.")
        url = metadata.validate_url(url)
        languages = _split_languages(sub_langs)
        folder = directory or cfg["default_download_dir"]
        effective_template = _setting_template(cfg, output, template)
        if kind == "video":
            request = requests_core.make_video_request(
                url,
                height=resolution if resolution is not None else cfg["default_video_quality"],
                format_id=format_id,
                filename=output,
                template=effective_template,
                output_dir=folder,
                container=container if container is not None else cfg["default_video_format"],
                codec=codec,
                embed_metadata=embed_metadata,
                embed_thumbnail=embed_thumbnail,
                subtitles=languages,
                auto_subtitles=auto_subs,
                subtitle_format=sub_format,
                resume=resume,
            )
            info = metadata.load_media(url)
            title = info.get("title")
        elif kind == "audio":
            request = requests_core.make_audio_request(
                url,
                fmt=format if format is not None else cfg["default_audio_format"],
                quality=quality if quality is not None else cfg["default_audio_bitrate"],
                filename=output,
                template=effective_template,
                output_dir=folder,
                embed_metadata=embed_metadata,
                embed_thumbnail=embed_thumbnail,
            )
            info = metadata.load_media(url)
            title = info.get("title")
        else:
            effective_skip = skip_existing if skip_existing is not None else bool(cfg["playlist_skip_existing"])

            def build(selected: Optional[list[int]]) -> DownloadRequest:
                if audio_only:
                    return requests_core.make_playlist_request(
                        url, audio=True,
                        fmt=format if format is not None else cfg["default_audio_format"],
                        quality=quality if quality is not None else cfg["default_audio_bitrate"],
                        items=selected, output_dir=folder, skip_existing=effective_skip,
                        embed_metadata=embed_metadata, embed_thumbnail=embed_thumbnail,
                        subtitles=languages, auto_subtitles=auto_subs, subtitle_format=sub_format,
                        resume=resume,
                    )
                return requests_core.make_playlist_request(
                    url, audio=False,
                    height=resolution if resolution is not None else cfg["default_video_quality"],
                    items=selected, output_dir=folder,
                    container=container if container is not None else cfg["default_video_format"],
                    codec=codec, skip_existing=effective_skip,
                    embed_metadata=embed_metadata, embed_thumbnail=embed_thumbnail,
                    subtitles=languages, auto_subtitles=auto_subs, subtitle_format=sub_format,
                    resume=resume,
                )

            request = build(None)
            info = playlist_core.load_playlist(url)
            title = info.get("title")
            if items:
                selected = playlist_core.parse_selection(items, len(playlist_core.playlist_entries(info)))
                request = build(selected)
        task = queue_core.add_task(request, title=str(title or url))
        _print_added(task)


@queue_app.command("list")
def queue_list() -> None:
    """Show every queue task with its progress and status."""
    with handled():
        get_console().print(ui.queue_panel(queue_core.list_tasks()))


@queue_app.command("run")
def queue_run(
    only: Optional[list[int]] = typer.Option(None, "--only", help="Run only this task ID (repeat the option for more)."),
) -> None:
    """Start queued downloads until they finish, pause or are cancelled."""
    with handled():
        selected = list(only) if only else None
        if not queue_core.has_pending(selected):
            ui.print_info("There are no queued tasks to run.", title="Download queue")
            return
        manager = queue_core.QueueManager()
        ui.run_queue_live(manager, selected)
        tasks = [
            task for task in queue_core.list_tasks()
            if selected is None or task.id in selected
        ]
        if any(task.status == "failed" for task in tasks):
            raise typer.Exit(1)


@queue_app.command("pause")
def queue_pause(task_id: int = typer.Argument(..., metavar="ID", help="Queue task ID.")) -> None:
    """Pause a queued or running task. The partial file is kept."""
    with handled():
        task = queue_core.pause_task(task_id)
        if task.status == "running":
            get_console().print(f"[warn]Pause requested for task {task_id}. It becomes paused in a moment.[/]")
        else:
            get_console().print(f"[ok]{ui.symbol('ok')}[/] Task {task_id} is paused.")


@queue_app.command("resume")
def queue_resume(task_id: int = typer.Argument(..., metavar="ID", help="Queue task ID.")) -> None:
    """Put a paused task back in the queue so it continues from its partial file."""
    with handled():
        queue_core.resume_task(task_id)
        get_console().print(
            f"[ok]{ui.symbol('ok')}[/] Task {task_id} queued again. Run 'media-downloader queue run' to continue."
        )


@queue_app.command("cancel")
def queue_cancel(task_id: int = typer.Argument(..., metavar="ID", help="Queue task ID.")) -> None:
    """Cancel a queued, paused or running task."""
    with handled():
        task = queue_core.cancel_task(task_id)
        if task.status == "running":
            get_console().print(f"[warn]Cancel requested for task {task_id}. It stops in a moment.[/]")
        else:
            get_console().print(f"[ok]{ui.symbol('ok')}[/] Task {task_id} cancelled.")


@queue_app.command("remove")
def queue_remove(task_id: int = typer.Argument(..., metavar="ID", help="Queue task ID.")) -> None:
    """Remove a task from the queue (cancel it first when it is running)."""
    with handled():
        queue_core.remove_task(task_id)
        get_console().print(f"[ok]{ui.symbol('ok')}[/] Task {task_id} removed from the queue.")


@queue_app.command("retry")
def queue_retry(task_id: int = typer.Argument(..., metavar="ID", help="Queue task ID.")) -> None:
    """Queue a failed or cancelled task again."""
    with handled():
        queue_core.retry_task(task_id)
        get_console().print(
            f"[ok]{ui.symbol('ok')}[/] Task {task_id} queued again. Run 'media-downloader queue run' to start it."
        )


@queue_app.command("clear")
def queue_clear(yes: bool = typer.Option(False, "--yes", help="Remove finished tasks without asking.")) -> None:
    """Remove completed, failed and cancelled tasks from the queue."""
    with handled():
        if not _confirm_or_fail(
            "Remove completed, failed and cancelled tasks from the queue?", yes, "Use --yes to clear them."
        ):
            get_console().print(f"[brand]{ui.symbol('bullet')}[/] Cancelled.")
            return
        removed = queue_core.clear_finished()
        get_console().print(f"[ok]{ui.symbol('ok')}[/] Removed {removed} finished task(s) from the queue.")


@queue_app.command("concurrency")
def queue_concurrency(
    value: Optional[str] = typer.Argument(None, help="New limit from 1 to 8. Omit to show the current limit."),
) -> None:
    """Show or change the maximum number of downloads that run at the same time."""
    with handled():
        if value is None:
            current = settings_core.get("max_concurrent_downloads")
            get_console().print(
                f"Maximum simultaneous downloads: [brand]{current}[/] "
                f"[muted](allowed: {settings_core.MIN_CONCURRENCY}-{settings_core.MAX_CONCURRENCY})[/]"
            )
            return
        number = queue_core.set_concurrency(value)
        get_console().print(f"[ok]{ui.symbol('ok')}[/] Concurrency limit set to {number}.")


# --------------------------------------------------------------------------
# Download history
# --------------------------------------------------------------------------

@history_app.command("list")
def history_list(
    search: Optional[str] = typer.Option(None, "--search", "-s", help="Only entries that match this text."),
    status: Optional[str] = typer.Option(None, "--status", help="Only entries with this status (completed, failed, ...)."),
    limit: int = typer.Option(20, "--limit", "-n", min=1, help="Maximum number of entries."),
) -> None:
    """Show recent downloads (newest first)."""
    with handled():
        if status and status not in history_core.STATUSES:
            raise MediaError(
                f"Unknown status '{status}'. Valid statuses: {', '.join(history_core.STATUSES)}."
            )
        entries = history_core.list_entries(search=search, status=status, limit=limit)
        ui.show_history(entries, search=search, status=status)


@history_app.command("search")
def history_search(
    text: str = typer.Argument(..., help="Text to find in titles, URLs, formats and file paths."),
    limit: int = typer.Option(20, "--limit", "-n", min=1, help="Maximum number of entries."),
) -> None:
    """Search the download history."""
    with handled():
        entries = history_core.list_entries(search=text, limit=limit)
        ui.show_history(entries, search=text)
        if not entries:
            raise typer.Exit(1)


@history_app.command("clear")
def history_clear(yes: bool = typer.Option(False, "--yes", help="Clear the history without asking.")) -> None:
    """Delete every entry from the download history. Saved files are not touched."""
    with handled():
        if not _confirm_or_fail(
            "Delete every entry in the download history? Saved files are not deleted.", yes,
            "Use --yes to clear the history.",
        ):
            get_console().print(f"[brand]{ui.symbol('bullet')}[/] Cancelled.")
            return
        removed = history_core.clear()
        get_console().print(f"[ok]{ui.symbol('ok')}[/] Cleared {removed} history entries.")


def _retryable_entry(entry_id: int) -> history_core.HistoryEntry:
    entry = history_core.get(entry_id)
    if entry is None:
        raise MediaError(f"History entry {entry_id} does not exist.")
    if entry.status not in (
        history_core.STATUS_FAILED, history_core.STATUS_INTERRUPTED, history_core.STATUS_CANCELLED,
    ):
        raise MediaError(
            f"History entry {entry_id} is '{entry.status}'. "
            "Only failed, interrupted or cancelled downloads can be retried."
        )
    return entry


@history_app.command("retry")
def history_retry(
    entry_id: int = typer.Argument(..., metavar="ID", help="History entry ID."),
    no_run: bool = typer.Option(False, "--no-run", help="Only add the task to the queue; do not start it."),
) -> None:
    """Retry a failed, interrupted or cancelled download from the history."""
    with handled():
        entry = _retryable_entry(entry_id)
        request = entry.request()
        task = queue_core.add_task(request, title=entry.title)
        get_console().print(
            f"[ok]{ui.symbol('ok')}[/] History entry {entry_id} was added to the queue as task {task.id}."
        )
        if no_run:
            get_console().print("[muted]Start it with 'media-downloader queue run'.[/]")
            return
        manager = queue_core.QueueManager()
        ui.run_queue_live(manager, [task.id])
        final = queue_core.get_task(task.id)
        if final.status != "completed":
            ui.print_error(
                f"Task {task.id} ended as {final.status_label}. {final.error}".strip(),
                title="Retry failed",
            )
            raise typer.Exit(1)


@history_app.command("locate")
def history_locate(
    entry_id: int = typer.Argument(..., metavar="ID", help="History entry ID."),
    open_folder: bool = typer.Option(False, "--open", help="Open the folder that holds the file."),
) -> None:
    """Show where the saved file of a history entry is."""
    with handled():
        entry = history_core.get(entry_id)
        if entry is None:
            raise MediaError(f"History entry {entry_id} does not exist.")
        if not entry.file_location:
            raise MediaError(f"History entry {entry_id} has no saved file.")
        path = Path(entry.file_location)
        ui.show_history_entry(entry)
        if not entry.exists:
            ui.print_warning(
                f"The saved file is no longer at this location: {path}",
                title="File not found",
            )
            raise typer.Exit(1)
        if open_folder:
            import shutil

            opener = shutil.which("xdg-open")
            target = path if path.is_dir() else path.parent
            if opener is None:
                ui.print_warning("xdg-open was not found, so the folder cannot be opened automatically.")
            else:
                try:
                    subprocess.Popen(
                        [opener, str(target)],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        start_new_session=True, shell=False,
                    )
                    get_console().print(f"[muted]Opened: {target}[/]")
                except OSError as exc:
                    ui.print_warning(f"Could not open the folder: {exc}")


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

@settings_app.command("show")
def settings_show() -> None:
    """Show every setting with its current value."""
    with handled():
        ui.show_settings(settings_core.all_values(), settings_core.settings_path())


@settings_app.command("set")
def settings_set(
    key: str = typer.Argument(..., help=f"Setting name: {', '.join(settings_core.DEFAULTS)}."),
    value: str = typer.Argument(..., help="New value."),
) -> None:
    """Change one setting (for example: settings set max_concurrent_downloads 3)."""
    with handled():
        if key not in settings_core.DEFAULTS:
            raise MediaError(
                f"Unknown setting '{key}'. Valid settings: {', '.join(settings_core.DEFAULTS)}."
            )
        stored = settings_core.set_value(key, value)
        shown = ("true" if stored else "false") if isinstance(stored, bool) else str(stored)
        get_console().print(f"[ok]{ui.symbol('ok')}[/] Saved {ui.escape(key)} = {ui.escape(shown)}")


@settings_app.command("reset")
def settings_reset(yes: bool = typer.Option(False, "--yes", help="Restore the defaults without asking.")) -> None:
    """Restore every setting to its default value."""
    with handled():
        if not _confirm_or_fail(
            "Restore every setting to its default value?", yes, "Use --yes to restore the defaults."
        ):
            get_console().print(f"[brand]{ui.symbol('bullet')}[/] Cancelled.")
            return
        settings_core.reset()
        ui.print_success("All settings were restored to their defaults.", title="Settings")


@settings_app.command("path")
def settings_path_command() -> None:
    """Print the path of the settings file."""
    typer.echo(str(settings_core.settings_path()))


# --------------------------------------------------------------------------
# Dependencies and about
# --------------------------------------------------------------------------

@app.command()
def deps(
    install: bool = typer.Option(False, "--install", help="Install missing dependencies (asks before running system commands)."),
    update_ytdlp: bool = typer.Option(False, "--update-ytdlp", help="Update yt-dlp (asks before running commands)."),
    yes: bool = typer.Option(False, "--yes", help="Confirm the planned commands without asking."),
) -> None:
    """Check dependencies; optionally install what is missing or update yt-dlp."""
    with handled():
        if install and update_ytdlp:
            raise MediaError("Use either --install or --update-ytdlp, not both.")
        status = dependency_manager.current_status()
        ui.show_dependencies(status)
        if install:
            if not dependency_manager.install_missing(console=get_console(), assume_yes=yes):
                raise typer.Exit(1)
            return
        if update_ytdlp:
            if not dependency_manager.update_ytdlp(console=get_console(), assume_yes=yes):
                raise typer.Exit(1)
            return
        if not status.all_ok:
            lines = deps_core.manual_instructions(list(status.missing))
            ui.show_lines("Manual installation commands", lines or ["Nothing to install."])
            get_console().print(
                "[muted]Run 'media-downloader deps --install' to install missing dependencies "
                "(a confirmation is required), or open the Dependency Manager from the dashboard.[/]"
            )
            raise typer.Exit(1)


@app.command()
def about() -> None:
    """Show version, supported systems and project details."""
    status = dependency_manager.current_status()
    ui.show_about(status)
