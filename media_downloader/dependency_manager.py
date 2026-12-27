"""Dependency Manager: Rich views and guarded update/install actions.

Every system-level action (APT install, pip update) shows the exact commands
first and asks for confirmation. ``assume_yes`` exists only for explicit CLI
flags such as ``deps --install --yes``.
"""

from __future__ import annotations

import importlib
import shlex
import sys
from typing import Callable

from questionary import Choice
from rich.console import Console

from . import __version__
from . import deps
from . import prompts, ui
from .console import get_console


def current_status() -> deps.SystemStatus:
    """Fresh dependency snapshot for the dashboard, manager and CLI."""
    return deps.system_status(__version__)


def _run_planned(
    commands: list[list[str]],
    notes: list[str],
    *,
    title: str,
    console: Console,
    assume_yes: bool = False,
    confirm: Callable[[str], bool | None] | None = None,
) -> bool:
    """Show planned commands, ask for confirmation and run them one by one."""
    ui.show_commands(commands, notes, title=title)
    if not commands:
        return False
    if not assume_yes:
        if confirm is None:
            if not sys.stdin.isatty():
                console.print(
                    "[warn]Confirmation is required before these commands run. "
                    "Use a terminal, or add --yes to confirm on the command line.[/]"
                )
                return False
            confirm = prompts.confirm
        if not confirm("Run these commands now?", default=False):
            console.print(f"[brand]{ui.symbol('bullet')}[/] Cancelled. No commands were run.")
            return False
    for command in commands:
        console.print(f"[muted]$[/] {shlex.join(command)}")
        if not deps.run_command(command):
            ui.print_error(
                "A command failed. Read the output above, fix the problem and try again.",
                title="Command failed",
            )
            return False
    return True


def update_ytdlp(
    console: Console | None = None,
    assume_yes: bool = False,
    confirm: Callable[[str], bool | None] | None = None,
) -> bool:
    """Update yt-dlp in the environment that runs this app (after confirmation)."""
    console = console or get_console()
    status = current_status()
    console.print(f"Current yt-dlp: [brand]{ui.escape(status.yt_dlp.detail)}[/]")
    commands = deps.update_plan()
    notes = ["Updates yt-dlp inside the environment that runs this application."]
    ok = _run_planned(
        commands, notes, title="yt-dlp update", console=console, assume_yes=assume_yes, confirm=confirm
    )
    if ok:
        importlib.invalidate_caches()
        ui.print_success(
            "yt-dlp update finished. Restart media-downloader to use the new version.",
            title="Updated",
        )
    return ok


def install_missing(
    console: Console | None = None,
    assume_yes: bool = False,
    confirm: Callable[[str], bool | None] | None = None,
) -> bool:
    """Install missing dependencies after showing the exact commands."""
    console = console or get_console()
    status = current_status()
    if status.all_ok:
        ui.print_success("All required dependencies are already installed.", title="Dependencies ready")
        return True
    commands, notes = deps.install_plan(list(status.missing))
    ok = _run_planned(
        commands, notes, title="Install missing dependencies", console=console,
        assume_yes=assume_yes, confirm=confirm,
    )
    if not ok:
        return False
    importlib.invalidate_caches()
    after = current_status()
    if after.all_ok:
        ui.print_success(
            "All dependencies are installed. Restart media-downloader to load new packages.",
            title="Installed",
        )
        return True
    ui.print_warning(
        "Some dependencies are still missing: " + ", ".join(after.missing_names)
        + "\nCheck the output above, or use the manual installation commands.",
        title="Still missing",
    )
    return False


def show_manual_help(console: Console | None = None) -> None:
    console = console or get_console()
    status = current_status()
    missing = list(status.missing)
    if missing:
        lines = deps.manual_instructions(missing)
        ui.show_lines("Manual installation commands", lines or ["Nothing to install."])
    else:
        ui.print_success("Nothing is missing. Use these commands to keep the tools up to date.", title="All installed")
    ui.show_lines("Update guidance", deps.update_guidance())


def show_guidance(console: Console | None = None) -> None:
    status = current_status()
    ui.show_system_card(status)
    ui.show_lines(
        "Install on Kali Linux, Debian or Ubuntu",
        [
            "sudo apt update",
            "sudo apt install -y ffmpeg pipx python3-venv",
            "pipx ensurepath        # open a new terminal afterwards",
            "cd media-downloader    # the project folder (cloned or unpacked)",
            "pipx install .",
            "",
            "Run from source: python3 main.py (or python3 -m media_downloader)",
            f"Packages run from source are installed in: {deps.APP_VENV}",
            "On other distributions, install FFmpeg with your package manager and use pipx for the app.",
        ],
    )


def run_dependency_manager() -> None:
    """Interactive Dependency Manager loop (also used from the main dashboard)."""
    while True:
        ui.clear_screen()
        ui.show_banner()
        status = current_status()
        ui.show_dependencies(status)
        get_console().print()
        choice = prompts.select(
            "Dependency Manager:",
            choices=[
                Choice("Re-check dependencies", value="check"),
                Choice("Update yt-dlp", value="update"),
                Choice("Install missing dependencies", value="install"),
                Choice("Show manual installation commands", value="manual"),
                Choice("Supported systems and guidance", value="guide"),
                Choice("Back to main menu", value="back"),
            ],
        )
        if choice in (None, "back"):
            return
        if choice == "check":
            continue
        if choice == "update":
            update_ytdlp(console=get_console(), confirm=prompts.confirm)
        elif choice == "install":
            install_missing(console=get_console(), confirm=prompts.confirm)
        elif choice == "manual":
            show_manual_help()
        elif choice == "guide":
            show_guidance()
        get_console().print()
        prompts.press_any_key()
