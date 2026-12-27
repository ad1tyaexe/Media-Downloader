"""Main dashboard: branding, system status and the interactive menu loop."""

from __future__ import annotations

from typing import Callable

from questionary import Choice, Separator
from rich.table import Table

from . import dependency_manager, flows, prompts, ui
from .console import get_console
from .deps import SystemStatus
from .errors import MediaError

# (menu title, key, description, handler)
MENU: tuple[tuple[str, str, str, Callable[[], None] | None], ...] = (
    ("Video Downloader", "video", "Download a video in the best quality, a chosen resolution or exact format", flows.video_flow),
    ("Audio Downloader", "audio", "Extract audio as MP3, M4A, WAV, FLAC, OPUS or the original format", flows.audio_flow),
    ("Playlist Downloader", "playlist", "Download a whole playlist or selected videos with resume support", flows.playlist_flow),
    ("Subtitle Manager", "subtitles", "Download subtitles or captions alone or with the video", flows.subtitle_flow),
    ("Media Information", "info", "Inspect details, formats, streams and subtitles without downloading", flows.info_flow),
    ("Media Converter", "convert", "Convert video or audio files with FFmpeg and see progress", flows.converter_flow),
    ("Download Queue", "queue", "Queue several downloads, limit concurrency, pause, resume, cancel and retry", flows.queue_flow),
    ("Download History", "history", "Search past downloads, locate saved files, retry failures and clear history", flows.history_flow),
    ("Settings", "settings", "Default folder, quality, formats, template, theme, concurrency and confirmation", flows.settings_flow),
    ("Dependency Manager", "deps", "Check, update and install yt-dlp, FFmpeg, FFprobe and Python packages", flows.dependency_flow),
    ("About", "about", "Version, supported systems and project details", flows.about_flow),
    ("Exit", "exit", "Leave Media Downloader", None),
)

# Single-key shortcuts: 1-9, 0, a, b (the order of MENU).
SHORTCUTS: tuple[str, ...] = ("1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "a", "b")


def render_dashboard(status: SystemStatus | None = None) -> SystemStatus:
    """Draw the dashboard and return the status snapshot that was shown."""
    console = get_console()
    status = status or dependency_manager.current_status()
    width = console.width
    short_screen = console.is_terminal and console.height < 26

    if width >= 100 and not short_screen:
        grid = Table.grid(padding=(0, 1), expand=True)
        grid.add_column(width=44)
        grid.add_column(ratio=1)
        grid.add_row(ui.brand_panel(), ui.status_panel(status))
        console.print(grid)
    elif width < 56 or short_screen:
        console.print(ui.brand_panel(compact=True))
        console.print(ui.status_panel(status, compact=True))
    else:
        console.print(ui.brand_panel())
        console.print(ui.status_panel(status))
    console.print()
    return status


def _menu_choices() -> list[Choice | Separator]:
    console = get_console()
    show_descriptions = console.width >= 88
    choices: list[Choice | Separator] = []
    for number, (title, key, description, _) in enumerate(MENU):
        if key == "exit":
            choices.append(Separator())
        if show_descriptions and description:
            label = f"{title:<21}  {description}"
            room = console.width - 12
            if len(label) > room:
                label = label[: max(0, room - 1)].rstrip() + "…"
        else:
            label = title
        choices.append(Choice(label, value=key, shortcut_key=SHORTCUTS[number]))
    return choices


def run_dashboard() -> None:
    """The interactive mode: show the dashboard and menu until the user exits."""
    console = get_console()
    handlers = {key: handler for _, key, _, handler in MENU}
    while True:
        ui.clear_screen()
        render_dashboard()
        choice = prompts.select(ui.DEFAULT_PROMPT, choices=_menu_choices(), use_shortcuts=True)
        if choice in (None, "exit"):
            from . import queue as queue_core

            if queue_core.has_pending():
                queue_core.reset_manager()
                console.print(
                    f"\n[warn]{ui.symbol('warn')} Unfinished queue tasks were paused. "
                    "Resume them from Download Queue when you start the program again.[/]"
                )
            console.print(f"\n[brand]{ui.symbol('bullet')}[/] [title]Goodbye![/]")
            return
        handler = handlers.get(choice)
        if handler is None:
            continue
        try:
            handler()
        except MediaError as exc:
            ui.print_error(str(exc), title="Error")
        except KeyboardInterrupt:
            console.print(f"\n[warn]{ui.symbol('warn')} Cancelled.[/]")
        except OSError as exc:
            ui.print_error(str(exc), title="File system error")
        console.print()
        prompts.press_any_key()
