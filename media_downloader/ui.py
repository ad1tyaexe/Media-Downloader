"""Rich widgets for Media Downloader: logo, dashboard, tables, panels and messages."""

from __future__ import annotations

from typing import Any, Iterable, Sequence

from rich import box
from rich.console import Console, Group
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import APP_NAME, __version__
from . import deps as deps_core
from . import metadata
from . import playlist as playlist_core
from .console import (
    BLUE,
    CYAN_BRIGHT,
    SLATE,
    TEXT,
    VIOLET,
    WHITE,
    get_console,
    spinner_name,
    symbol,
)
from .metadata import format_date, format_duration, format_size, website_label

# --------------------------------------------------------------------------
# Branding
# --------------------------------------------------------------------------

LOGO_UNICODE = (
    "███╗   ███╗███████╗██████╗ ██╗ █████╗ ",
    "████╗ ████║██╔════╝██╔══██╗██║██╔══██╗",
    "██╔████╔██║█████╗  ██║  ██║██║███████║",
    "██║╚██╔╝██║██╔══╝  ██║  ██║██║██╔══██║",
    "██║ ╚═╝ ██║███████╗██████╔╝██║██╔══██║",
    "╚═╝     ╚═╝╚══════╝╚═════╝ ╚═╝╚═╝  ╚═╝",
)
LOGO_ASCII = (
    r"  __  __ _____ ____ ___    _    ",
    r" |  \/  | ____|  _ \_ _|  / \   ",
    r" | |\/| |  _| | | | | |  / _ \  ",
    r" | |  | | |___| |_| | | / ___ \ ",
    r" |_|  |_|_____|____/___/_/   \_\\",
)
LOGO_GRADIENT = (CYAN_BRIGHT, "#38bdf8", BLUE, "#818cf8", VIOLET, "#c084fc")
LOGO_WIDTH = max(len(line) for line in LOGO_UNICODE)

TAGLINE = "Video · Audio · Playlists · Subtitles · Conversion"
DEFAULT_PROMPT = "What would you like to do?"


def _logo_lines() -> tuple[str, ...]:
    return LOGO_UNICODE if _unicode_logo_ok() else LOGO_ASCII


def _unicode_logo_ok() -> bool:
    from .console import use_unicode

    return use_unicode()


def logo_renderable() -> Group:
    """The gradient wordmark plus name, version and tagline."""
    lines = _logo_lines()
    width = max(len(line) for line in lines)
    parts: list[Text] = []
    for line, color in zip(lines, LOGO_GRADIENT):
        parts.append(Text(line.ljust(width), style=f"bold {color}", justify="center"))
    parts.append(Text(""))
    parts.append(
        Text.assemble(
            ("D O W N L O A D E R", f"bold {WHITE}"),
            ("   ", ""),
            (f"v{__version__}", f"bold {CYAN_BRIGHT}"),
            justify="center",
        )
    )
    parts.append(Text(f"powered by yt-dlp & FFmpeg {symbol('dot')} Linux CLI", style=f"italic {SLATE}", justify="center"))
    return Group(*parts)


def compact_brand() -> Text:
    return Text.assemble(
        (f"{symbol('bullet')} ", f"bold {CYAN_BRIGHT}"),
        (APP_NAME.upper(), f"bold {WHITE}"),
        (f"  v{__version__}", f"bold {CYAN_BRIGHT}"),
        (f"  {symbol('dot')}  yt-dlp + FFmpeg", f"italic {SLATE}"),
    )


def brand_panel(compact: bool = False) -> Panel:
    if compact:
        return Panel(
            Group(compact_brand(), Text(TAGLINE, style=f"italic {SLATE}")),
            border_style="brand",
            box=box.ROUNDED,
            padding=(0, 1),
            expand=True,
        )
    return Panel(
        logo_renderable(),
        border_style="brand",
        box=box.ROUNDED,
        padding=(0, 1),
        expand=True,
    )


def show_logo(compact: bool = False) -> None:
    console = get_console()
    console.print()
    if compact or console.width < LOGO_WIDTH + 8:
        console.print(brand_panel(compact=True))
    else:
        console.print(brand_panel())
    console.print()


def show_banner() -> None:
    """Slim header used at the top of non-dashboard screens."""
    console = get_console()
    console.print(compact_brand())
    console.rule(style="brand")


# --------------------------------------------------------------------------
# Messages, loading and rules
# --------------------------------------------------------------------------

def loading(text: str):
    """A Rich status spinner (does nothing harmful when output is not a terminal)."""
    console = get_console()
    return console.status(
        f"[brand]{escape(text)}{symbol('ellipsis')}[/]",
        spinner=spinner_name(),
        spinner_style="brand",
    )


def print_error(message: str, title: str = "Error") -> None:
    console = get_console()
    console.print()
    console.print(
        Panel(
            Text(str(message)),
            title=f"[err]{symbol('fail')} {escape(title)}[/]",
            title_align="left",
            border_style="err",
            box=box.ROUNDED,
            expand=False,
            padding=(0, 1),
        )
    )


def print_success(message: str, title: str = "Success") -> None:
    console = get_console()
    console.print()
    console.print(
        Panel(
            Text(str(message)),
            title=f"[ok]{symbol('ok')} {escape(title)}[/]",
            title_align="left",
            border_style="ok",
            box=box.ROUNDED,
            expand=False,
            padding=(0, 1),
        )
    )


def print_warning(message: str, title: str = "Warning") -> None:
    console = get_console()
    console.print()
    console.print(
        Panel(
            Text(str(message)),
            title=f"[warn]{symbol('warn')} {escape(title)}[/]",
            title_align="left",
            border_style="warn",
            box=box.ROUNDED,
            expand=False,
            padding=(0, 1),
        )
    )


def print_info(message: str, title: str = "Info") -> None:
    console = get_console()
    console.print()
    console.print(
        Panel(
            Text(str(message)),
            title=f"[brand]{symbol('bullet')} {escape(title)}[/]",
            title_align="left",
            border_style="brand",
            box=box.ROUNDED,
            expand=False,
            padding=(0, 1),
        )
    )


def clear_screen() -> None:
    console = get_console()
    if console.is_terminal:
        console.clear()


def rule(title: str = "") -> None:
    console = get_console()
    if title:
        console.rule(f"[brand.bold]{escape(title)}[/]", style="brand")
    else:
        console.rule(style="brand")


# --------------------------------------------------------------------------
# Status indicators
# --------------------------------------------------------------------------

def ok_badge(ok: bool, ok_text: str = "OK", fail_text: str = "MISSING") -> str:
    """A status badge that carries a word, so it still works without colour."""
    if ok:
        return f"[ok]{symbol('ok')} {escape(ok_text)}[/]"
    return f"[err]{symbol('fail')} {escape(fail_text)}[/]"


def dependency_status_text(status: deps_core.SystemStatus) -> str:
    if status.all_ok:
        count = len(status.components)
        return f"[ok]{symbol('ok')} All {count} components ready[/]"
    missing = ", ".join(status.missing_names)
    return f"[err]{symbol('fail')} {len(status.missing)} missing[/] [muted]({escape(missing)})[/]"


def packages_status_text(status: deps_core.SystemStatus) -> str:
    ok_count = sum(1 for item in status.packages if item.ok)
    total = len(status.packages)
    if ok_count == total:
        return f"[ok]{symbol('ok')} {ok_count}/{total} Python packages installed[/]"
    missing = [item.name for item in status.packages if not item.ok]
    return f"[err]{symbol('fail')} {ok_count}/{total} installed[/] [muted](missing: {escape(', '.join(missing))})[/]"


# --------------------------------------------------------------------------
# Dashboard widgets
# --------------------------------------------------------------------------

def _status_rows(status: deps_core.SystemStatus) -> list[tuple[str, str]]:
    os_text = escape(deps_core.os_label())
    if not status.supported_os:
        os_text += f"  [muted](unsupported {symbol('dot')} see Dependency Manager)[/]"
    return [
        ("OS", os_text),
        ("Python", f"{ok_badge(status.python.ok)}  {escape(status.python.detail)}"),
        ("yt-dlp", f"{ok_badge(status.yt_dlp.ok)}  {escape(status.yt_dlp.detail)}"),
        ("FFmpeg", f"{ok_badge(status.ffmpeg.ok)}  {escape(status.ffmpeg.detail)}"),
        ("FFprobe", f"{ok_badge(status.ffprobe.ok)}  {escape(status.ffprobe.detail)}"),
        ("Packages", packages_status_text(status)),
        ("Dependencies", dependency_status_text(status)),
    ]


def _kv_grid(rows: Iterable[tuple[str, str]], key_width: int | None = None) -> Table:
    grid = Table.grid(padding=(0, 2))
    grid.add_column(style="key", no_wrap=True, width=key_width)
    grid.add_column(overflow="fold")
    for key, value in rows:
        grid.add_row(escape(key), value)
    return grid


def status_panel(status: deps_core.SystemStatus, title: str = "System status", compact: bool = False) -> Panel:
    rows = _status_rows(status)
    if compact:
        grid = Table.grid(padding=(0, 2))
        grid.add_column(style="key", no_wrap=True)
        grid.add_column(overflow="fold")
        for key, value in rows:
            grid.add_row(escape(key), value)
    else:
        grid = _kv_grid(rows)
    return Panel(
        grid,
        title=f"[brand.bold]{escape(title)}[/]",
        title_align="left",
        border_style="brand",
        box=box.ROUNDED,
        padding=(0, 1),
        expand=True,
    )


def kv_panel(title: str, rows: Sequence[tuple[str, str]], border_style: str = "brand") -> None:
    """Print a titled two-column panel. Values must already be markup-safe."""
    console = get_console()
    console.print(
        Panel(
            _kv_grid(rows),
            title=f"[brand.bold]{escape(title)}[/]",
            title_align="left",
            border_style=border_style,
            box=box.ROUNDED,
            padding=(0, 1),
            expand=False,
        )
    )


def show_about(status: deps_core.SystemStatus | None = None) -> None:
    console = get_console()
    rows = [
        ("Application", f"[title]{escape(APP_NAME)}[/]"),
        ("Version", f"[brand.bold]{escape(__version__)}[/]"),
        ("Purpose", "Terminal media downloader and converter for Linux"),
        ("Engine", "yt-dlp (downloads) and FFmpeg/FFprobe (merging, conversion, metadata)"),
        ("Interface", "Rich, Questionary and Typer (shared logic for menu and CLI)"),
        ("Supported systems", "Kali Linux, Debian and Ubuntu (APT-based); other Linux distros work with manual FFmpeg"),
        ("License", "MIT"),
    ]
    if status is not None:
        rows.append(("This system", escape(deps_core.os_label())))
    console.print()
    console.print(brand_panel(compact=True))
    console.print(
        Panel(
            _kv_grid(rows),
            title="[brand.bold]About[/]",
            title_align="left",
            border_style="brand",
            box=box.ROUNDED,
            padding=(0, 1),
            expand=False,
        )
    )
    console.print("[muted]Run 'media-downloader --help' to see all direct commands.[/]")


# --------------------------------------------------------------------------
# Media information
# --------------------------------------------------------------------------

def show_summary(info: dict[str, Any]) -> None:
    rows = [
        ("Title", escape(str(info.get("title") or "unknown"))),
        ("Uploader", escape(str(info.get("uploader") or info.get("channel") or "unknown"))),
        ("Website", escape(website_label(info))),
        ("Duration", format_duration(info.get("duration"))),
        ("Upload date", format_date(info.get("upload_date") or info.get("release_date"))),
    ]
    if info.get("is_live"):
        rows.append(("Live", f"[warn]{symbol('warn')} live stream[/]"))
    kv_panel("Media information", rows)
    show_generic_notice(info)


def show_generic_notice(info: dict[str, Any]) -> None:
    url = info.get("webpage_url") or info.get("original_url") or ""
    if url and not metadata.has_site_extractor(url):
        get_console().print(
            "[muted]No site-specific extractor is available; yt-dlp is using its generic extractor.[/]"
        )


def show_description(info: dict[str, Any]) -> None:
    console = get_console()
    text, truncated = metadata.description(info)
    body = Text(text)
    console.print(
        Panel(
            body,
            title="[brand.bold]Description[/]" + (" [muted](shortened)[/]" if truncated else ""),
            title_align="left",
            border_style="brand",
            box=box.ROUNDED,
            padding=(0, 1),
            expand=False,
        )
    )


def show_resolutions(info: dict[str, Any]) -> list[dict[str, Any]]:
    console = get_console()
    rows = metadata.video_resolutions(info)
    if not rows:
        console.print("[muted]No separate resolutions are listed for this media.[/]")
        return rows
    table = Table(title="Available resolutions", box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold")
    table.add_column("#", justify="right", style="muted")
    table.add_column("Resolution", style="title")
    table.add_column("FPS", justify="right")
    table.add_column("Containers")
    table.add_column("Codecs")
    table.add_column("Est. size", justify="right")
    for number, row in enumerate(rows, start=1):
        table.add_row(
            str(number),
            f"{row['height']}p",
            str(round(row["fps"])) if row["fps"] else "-",
            ", ".join(row["containers"]) or "-",
            ", ".join(row.get("codecs") or [row["codec"]]) or "-",
            format_size(row["size"]),
        )
    console.print(table)
    return rows


def show_codecs(info: dict[str, Any]) -> dict[str, list[str]]:
    codecs = metadata.list_codecs(info)
    kv_panel(
        "Available codecs",
        [
            ("Video codecs", escape(", ".join(codecs["video"])) if codecs["video"] else "none listed"),
            ("Audio codecs", escape(", ".join(codecs["audio"])) if codecs["audio"] else "none listed"),
        ],
    )
    return codecs


def show_formats(info: dict[str, Any]) -> list[dict[str, Any]]:
    console = get_console()
    rows = metadata.list_formats(info)
    if not rows:
        console.print("[muted]No format list is available for this media.[/]")
        return rows
    table = Table(title="Available formats", box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold")
    for column in ("ID", "Ext", "Resolution", "FPS", "Video", "Audio", "Size", "Note"):
        table.add_column(column, overflow="ellipsis")
    for row in rows:
        table.add_row(
            escape(row["id"]),
            escape(str(row["ext"])),
            escape(str(row["resolution"])),
            str(round(row["fps"])) if row["fps"] else "-",
            escape(row["vcodec"]),
            escape(row["acodec"]),
            format_size(row["size"]),
            escape(row["note"]),
        )
    console.print(table)
    return rows


def show_audio_streams(info: dict[str, Any]) -> list[dict[str, Any]]:
    console = get_console()
    rows = metadata.list_audio_streams(info)
    if not rows:
        console.print("[muted]No separate audio-only streams are listed for this media.[/]")
        return rows
    table = Table(title="Audio streams", box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold")
    table.add_column("ID", overflow="ellipsis")
    table.add_column("Ext")
    table.add_column("Codec")
    table.add_column("Bitrate", justify="right")
    table.add_column("Sample rate", justify="right")
    table.add_column("Channels", justify="right")
    table.add_column("Est. size", justify="right")
    table.add_column("Note", overflow="ellipsis")
    for row in rows:
        bitrate = f"{row['bitrate']:.0f} kbps" if row.get("bitrate") else "-"
        rate = f"{row['sample_rate'] / 1000:.1f} kHz" if row.get("sample_rate") else "-"
        channels = str(row["channels"]) if row.get("channels") else "-"
        table.add_row(
            escape(row["id"]),
            escape(str(row["ext"])),
            escape(row["codec"]),
            bitrate,
            rate,
            channels,
            format_size(row["size"]),
            escape(row["note"]),
        )
    console.print(table)
    return rows


def show_subtitles(info: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    console = get_console()
    subs = metadata.list_subtitles(info)
    table = Table(title="Available subtitles", box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold")
    table.add_column("Type", no_wrap=True, style="title")
    table.add_column("Count", justify="right")
    table.add_column("Languages")
    for key, title in (("manual", "Manual subtitles"), ("auto", "Automatic captions")):
        languages = sorted(subs[key])
        if not languages:
            text = "[muted]none[/]"
        else:
            shown = ", ".join(escape(lang) for lang in languages[:40])
            text = shown + (f" ... and {len(languages) - 40} more" if len(languages) > 40 else "")
        table.add_row(title, str(len(languages)), text)
    console.print(table)
    return subs


def show_playlist(info: dict[str, Any], limit: int | None = None) -> None:
    console = get_console()
    summary = playlist_core.playlist_summary(info)
    rows = [
        ("Playlist", escape(str(summary["title"]))),
        ("Uploader", escape(str(summary["uploader"]))),
        ("Videos", str(summary["count"])),
        ("Website", escape(website_label(info))),
    ]
    if summary["total_duration"]:
        suffix = "" if summary["complete_duration"] else " (some durations unknown)"
        rows.append(("Total length", format_duration(summary["total_duration"]) + suffix))
    kv_panel("Playlist information", rows)

    entries = playlist_core.playlist_entries(info)
    if limit is None:
        if console.is_terminal:
            limit = max(6, min(30, console.height - 16))
        else:
            limit = 15
        limit = max(limit, 3)

    table = Table(box=box.ROUNDED, header_style="brand.bold")
    table.add_column("#", justify="right", style="muted")
    table.add_column("Title", overflow="ellipsis", max_width=70, no_wrap=True)
    table.add_column("Duration", justify="right")
    for entry in entries[:limit]:
        table.add_row(str(entry["index"]), escape(entry["title"]), format_duration(entry["duration"]))
    console.print(table)
    if len(entries) > limit:
        console.print(f"[muted]... and {len(entries) - limit} more videos[/]")


def show_full_info(info: dict[str, Any]) -> None:
    """Everything the Media Information section shows. Downloads nothing."""
    show_summary(info)
    show_description(info)
    show_codecs(info)
    show_resolutions(info)
    show_formats(info)
    show_audio_streams(info)
    show_subtitles(info)


def show_probe(media: dict[str, Any]) -> None:
    video = (
        f"{media.get('width') or '?'}x{media.get('height') or '?'} · {media.get('video_codec') or 'unknown'}"
        if media.get("has_video") else "none"
    )
    audio = media.get("audio_codec") or "none" if media.get("has_audio") else "none"
    kv_panel(
        "Input file",
        [
            ("File", escape(str(media.get("path") or ""))),
            ("Size", format_size(media.get("size"), approximate=False)),
            ("Duration", format_duration(media.get("duration"))),
            ("Video", escape(video)),
            ("Audio", escape(str(audio))),
            ("Container", escape(str(media.get("format_name") or "unknown"))),
        ],
    )


def show_result(result: Any) -> None:
    console = get_console()
    for error in result.errors:
        console.print(f"[warn]{symbol('warn')} Warning:[/] {escape(str(error))}")
    skipped = int(getattr(result, "skipped", 0) or 0)
    if not result.files:
        if skipped:
            print_info(
                f"Nothing new to download: {skipped} "
                f"{'item was' if skipped == 1 else 'items were'} already downloaded.",
                title="Already downloaded",
            )
            return
        print_error("Nothing was downloaded.", title="Download failed")
        return
    lines = Text("\n".join(str(path) for path in result.files))
    plural = "file" if len(result.files) == 1 else "files"
    console.print(
        Panel(
            lines,
            title=f"[ok]{symbol('ok')} Saved {len(result.files)} {plural}[/]",
            title_align="left",
            border_style="ok",
            box=box.ROUNDED,
            padding=(0, 1),
            expand=False,
        )
    )
    if skipped:
        console.print(f"[muted]{skipped} already downloaded and skipped.[/]")


# --------------------------------------------------------------------------
# Dependencies
# --------------------------------------------------------------------------

_KIND_LABELS = {"python": "Runtime", "tool": "Tool", "package": "Python package"}


def dependency_table(status: deps_core.SystemStatus) -> Table:
    table = Table(title="Dependency check", box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold")
    table.add_column("Component", style="title", no_wrap=True)
    table.add_column("Type")
    table.add_column("Status", no_wrap=True)
    table.add_column("Version / detail")
    for item in status.components:
        table.add_row(
            escape(item.name),
            _KIND_LABELS.get(item.kind, item.kind),
            ok_badge(item.ok),
            escape(item.detail),
        )
    return table


def show_system_card(status: deps_core.SystemStatus) -> None:
    support = ok_badge(status.supported_os, "Supported system", "Not in the supported list")
    kv_panel(
        "System",
        [
            ("Operating system", escape(status.os_name)),
            ("Distribution ID", escape(status.os_id or "unknown")),
            ("Kernel", escape(status.kernel or "unknown")),
            ("Support", support),
            ("Application", f"{escape(APP_NAME)} [brand]v{escape(status.app_version)}[/]"),
        ],
    )


def show_dependencies(status: deps_core.SystemStatus) -> None:
    console = get_console()
    show_system_card(status)
    console.print(dependency_table(status))
    missing = status.missing
    if missing:
        console.print(f"[warn]{symbol('warn')} Missing:[/] {escape(', '.join(item.name for item in missing))}")
    else:
        console.print(f"[ok]{symbol('ok')}[/] All required dependencies are available.")


def show_commands(commands: Sequence[Sequence[str]], notes: Sequence[str] = (), title: str = "Commands to run") -> None:
    console = get_console()
    import shlex

    lines: list[Text] = []
    for note in notes:
        lines.append(Text(f"{symbol('warn')} {note}", style="warn"))
    if commands:
        for command in commands:
            lines.append(Text.assemble(("$ ", f"bold {CYAN_BRIGHT}"), (shlex.join(list(command)), TEXT)))
    else:
        lines.append(Text("No commands to run.", style="muted"))
    console.print(
        Panel(
            Group(*lines),
            title=f"[brand.bold]{escape(title)}[/]",
            title_align="left",
            border_style="brand",
            box=box.ROUNDED,
            padding=(0, 1),
            expand=False,
        )
    )


def show_lines(title: str, lines: Sequence[str], border_style: str = "brand") -> None:
    """Print a panel with plain text lines (safe for commands, templates and paths)."""
    console = get_console()
    console.print(
        Panel(
            Text("\n".join(lines)),
            title=f"[brand.bold]{escape(title)}[/]",
            title_align="left",
            border_style=border_style,
            box=box.ROUNDED,
            padding=(0, 1),
            expand=False,
        )
    )


# --------------------------------------------------------------------------
# Download queue
# --------------------------------------------------------------------------

_QUEUE_STATUS_STYLES = {
    "running": "brand",
    "completed": "ok",
    "failed": "err",
    "paused": "warn",
    "queued": "muted",
    "cancelled": "muted",
}


def format_speed(speed: float | None) -> str:
    if not speed:
        return "-"
    return f"{format_size(speed, approximate=False)}/s"


def format_eta(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    try:
        total = max(0, int(round(float(seconds))))
    except (TypeError, ValueError):
        return "-"
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _size_cell(downloaded: int | None, total: int | None) -> str:
    if total:
        return f"{format_size(downloaded or 0, approximate=False)} / {format_size(total, approximate=False)}"
    if downloaded:
        return format_size(downloaded, approximate=False)
    return "-"


def queue_overall_text(stats: dict[str, Any]) -> str:
    """One line of plain words and numbers that describes the whole queue."""
    parts = [
        f"Overall: {stats['percent']:.0f}%",
        f"{stats['completed']}/{stats['total']} completed",
        f"{stats['running']} running",
        f"{stats['queued']} queued",
    ]
    if stats["paused"]:
        parts.append(f"{stats['paused']} paused")
    if stats["failed"]:
        parts.append(f"{stats['failed']} failed")
    if stats["cancelled"]:
        parts.append(f"{stats['cancelled']} cancelled")
    return "  ·  ".join(parts)


def queue_table(tasks: Sequence[Any]) -> Table:
    """Table of queue tasks (columns adapt to the terminal width)."""
    width = get_console().width
    table = Table(box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold", expand=True)
    table.add_column("ID", justify="right", style="muted", no_wrap=True, min_width=2)
    table.add_column("Title", overflow="ellipsis", no_wrap=True, ratio=4, min_width=10)
    if width >= 140:
        table.add_column("Format", overflow="ellipsis", no_wrap=True, ratio=2, min_width=10)
    table.add_column("Status", no_wrap=True)
    table.add_column("Progress", justify="right", no_wrap=True)
    if width >= 90:
        table.add_column("Size", justify="right", no_wrap=True)
        table.add_column("Speed", justify="right", no_wrap=True)
        table.add_column("ETA", justify="right", no_wrap=True)
    if width >= 90:
        table.add_column("Stage", overflow="ellipsis", no_wrap=True, ratio=2, min_width=8)
    for task in tasks:
        status = str(getattr(task, "status", ""))
        label = str(getattr(task, "status_label", status.title()))
        percent = getattr(task, "percent", 0.0) or 0.0
        progress = f"{percent:.0f}%" if status in ("running", "paused", "completed", "failed", "cancelled") else "-"
        row = [str(task.id), escape(str(task.title))]
        if width >= 140:
            row.append(escape(str(task.format_label or "-")))
        row.append(f"[{_QUEUE_STATUS_STYLES.get(status, 'value')}]{escape(label)}[/]")
        row.append(progress)
        if width >= 90:
            row.append(_size_cell(getattr(task, "downloaded", None), getattr(task, "total", None)))
            row.append(format_speed(getattr(task, "speed", None)))
            row.append(format_eta(getattr(task, "eta", None)))
            row.append(escape(str(getattr(task, "stage", "") or "-")))
        table.add_row(*row)
    return table


def queue_panel(tasks: Sequence[Any] | None = None, *, title: str = "Download queue") -> Panel:
    """A titled panel with the overall queue progress and every task."""
    from . import queue as queue_core

    items = queue_core.list_tasks() if tasks is None else list(tasks)
    stats = queue_core.queue_overall(items)
    overall = Text(queue_overall_text(stats), style="subtitle")
    if not items:
        body: Any = Group(
            overall,
            Text(""),
            Text("The queue is empty. Add a download to the queue first.", style="muted"),
        )
    else:
        body = Group(overall, Text(""), queue_table(items))
        failed = [task for task in items if getattr(task, "status", "") == "failed" and getattr(task, "error", "")]
        if failed:
            errors = [Text(f"{symbol('warn')} Task {task.id}: {task.error}", style="warn") for task in failed]
            body = Group(body, Text(""), *errors)
    return Panel(
        body,
        title=f"[brand.bold]{escape(title)}[/]",
        title_align="left",
        border_style="brand",
        box=box.ROUNDED,
        padding=(0, 1),
        expand=True,
    )


def run_queue_live(manager: Any, ids: Sequence[int] | None = None, console: Console | None = None) -> None:
    """Run the queue with one live, flicker-free view until it drains."""
    import time

    from rich.live import Live

    from . import queue as queue_core

    console = console or get_console()
    selected = list(ids) if ids is not None else None
    live = Live(
        queue_panel(queue_core.list_tasks()),
        console=console,
        refresh_per_second=4,
        transient=False,
        vertical_overflow="ellipsis",
    )
    manager.start(selected)
    try:
        with live:
            while True:
                live.update(queue_panel(queue_core.list_tasks()))
                if not queue_core.has_pending(selected) or not manager.is_running:
                    break
                time.sleep(0.1)
            live.update(queue_panel(queue_core.list_tasks()))
    except KeyboardInterrupt:
        manager.pause_running()
        manager.stop()
        console.print(
            f"[warn]{symbol('warn')} Queue paused. Run the queue again to resume the paused tasks.[/]"
        )
        raise
    finally:
        if manager.is_running:
            manager.stop()


def monitor_queue(manager: Any, console: Console | None = None) -> None:
    """Watch a background queue live. Any key stops watching; downloads keep running."""
    import select
    import sys
    import termios
    import time
    import tty

    from rich.live import Live

    from . import queue as queue_core

    console = console or get_console()
    title = "Download queue — press any key to stop watching"

    def finished() -> bool:
        return not manager.is_running or not queue_core.has_pending()

    if not console.is_terminal or not sys.stdin.isatty():
        while not finished():
            time.sleep(0.1)
        console.print(queue_panel(queue_core.list_tasks()))
        return

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        live = Live(
            queue_panel(queue_core.list_tasks(), title=title),
            console=console, refresh_per_second=4, transient=False, vertical_overflow="ellipsis",
        )
        with live:
            while True:
                live.update(queue_panel(queue_core.list_tasks(), title=title))
                ready, _, _ = select.select([sys.stdin], [], [], 0.1)
                if ready:
                    try:
                        sys.stdin.read(1)
                    except Exception:
                        pass
                    break
                if finished():
                    live.update(queue_panel(queue_core.list_tasks()))
                    break
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
    if queue_core.has_pending():
        console.print("[muted]Downloads continue in the background. Open the queue menu to check them.[/]")


# --------------------------------------------------------------------------
# Download history
# --------------------------------------------------------------------------

_HISTORY_STATUS_STYLES = {
    "completed": "ok",
    "skipped": "ok",
    "failed": "err",
    "interrupted": "warn",
    "cancelled": "muted",
}


def show_history(entries: Sequence[Any], *, search: str | None = None, status: str | None = None) -> None:
    console = get_console()
    if not entries:
        if search or status:
            print_info("No history entries match your search.", title="Download history")
        else:
            print_info("No downloads in the history yet.", title="Download history")
        return
    width = console.width
    table = Table(
        title="Download history", box=box.ROUNDED, header_style="brand.bold",
        title_style="brand.bold", expand=True,
    )
    table.add_column("ID", justify="right", style="muted", no_wrap=True)
    if width >= 90:
        table.add_column("Date", no_wrap=True)
    table.add_column("Type", no_wrap=True)
    table.add_column("Title", overflow="ellipsis", no_wrap=True, ratio=3, min_width=12)
    table.add_column("Status", no_wrap=True)
    if width >= 130:
        table.add_column("Format", overflow="ellipsis", no_wrap=True, ratio=2, min_width=10)
        table.add_column("File", overflow="ellipsis", no_wrap=True, ratio=2, min_width=10)
    for entry in entries:
        row = [str(entry.id)]
        if width >= 90:
            row.append(escape(str(entry.download_date)))
        row.append(escape(str(entry.download_type)))
        row.append(escape(str(entry.title)))
        row.append(
            f"[{_HISTORY_STATUS_STYLES.get(entry.status, 'value')}]{escape(str(entry.status))}[/]"
        )
        if width >= 130:
            row.append(escape(str(entry.format or "-")))
            row.append(escape(str(entry.output_filename or entry.file_location or "-")))
        table.add_row(*row)
    console.print(table)
    if search:
        console.print(f"[muted]Search: {escape(search)}[/]")
    for entry in entries:
        if entry.error:
            console.print(f"[muted]{symbol('warn')} Entry {entry.id}: {escape(str(entry.error))}[/]")


def show_history_entry(entry: Any) -> None:
    rows = [
        ("Title", escape(str(entry.title))),
        ("URL", escape(str(entry.url))),
        ("Date", escape(str(entry.download_date))),
        ("Type", escape(str(entry.download_type))),
        ("Format", escape(str(entry.format or "-"))),
        ("Status", escape(str(entry.status))),
        ("File", escape(str(entry.output_filename or "-"))),
        ("Location", escape(str(entry.file_location or "-"))),
    ]
    if entry.file_location:
        rows.append(("File exists", "yes" if entry.exists else "no (moved or deleted)"))
    if entry.error:
        rows.append(("Error", escape(str(entry.error))))
    kv_panel("History entry", rows)


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


def show_settings(values: dict[str, Any], path: Any = None) -> None:
    """Table of every setting with its value and description."""
    from . import settings as settings_core

    console = get_console()
    table = Table(title="Settings", box=box.ROUNDED, header_style="brand.bold", title_style="brand.bold")
    table.add_column("Setting", style="key", no_wrap=True)
    table.add_column("Value", overflow="fold")
    table.add_column("Description", overflow="fold", style="muted")
    for key in settings_core.DEFAULTS:
        value = values.get(key, settings_core.DEFAULTS[key])
        text = ("true" if value else "false") if isinstance(value, bool) else str(value)
        table.add_row(escape(key), escape(text), escape(settings_core.DESCRIPTIONS.get(key, "")))
    console.print(table)
    if path is not None:
        console.print(f"[muted]Settings file: {escape(str(path))}[/]")
    warning = settings_core.last_warning()
    if warning:
        console.print(f"[warn]{symbol('warn')} {escape(warning)}[/]")
