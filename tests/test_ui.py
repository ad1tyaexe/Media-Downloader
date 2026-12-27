"""Tests for the Rich interface: dashboard, panels, tables, messages and no-colour mode."""

from __future__ import annotations

import pytest
from rich.console import Console

from media_downloader import console as console_mod
from media_downloader import dashboard, dependency_manager, ui
from media_downloader.deps import DependencyInfo, Missing, SystemStatus
from media_downloader.engine import DownloadResult

WIDTH = 120


@pytest.fixture()
def make_console():
    old = None

    def _make(width: int = WIDTH) -> Console:
        nonlocal old
        console = Console(
            record=True, width=width, no_color=True, force_terminal=False,
            theme=console_mod.THEME, legacy_windows=False, highlight=False,
        )
        old = console_mod.set_console(console)
        return console

    yield _make
    console_mod.set_console(old)


def test_dashboard_wide_has_logo_status_and_versions(make_console):
    make_console(120)
    dashboard.render_dashboard()
    text = console_mod.get_console().export_text()
    assert "D O W N L O A D E R" in text
    assert "v2.1.0" in text
    assert "System status" in text
    assert "Python" in text and "yt-dlp" in text and "FFmpeg" in text and "FFprobe" in text
    assert "powered by yt-dlp & FFmpeg · Linux CLI" in text  # tagline fits on one line


def test_dashboard_narrow_uses_compact_brand(make_console):
    make_console(40)
    dashboard.render_dashboard()
    text = console_mod.get_console().export_text()
    assert "MEDIA DOWNLOADER" in text
    assert "v2.1.0" in text
    assert "D O W N L O A D E R" not in text
    assert "System status" in text
    # No rendered line may be wider than the terminal.
    assert max(len(line) for line in text.splitlines()) <= 40


def test_dashboard_medium_width_uses_full_logo_stacked(make_console):
    make_console(76)
    dashboard.render_dashboard()
    text = console_mod.get_console().export_text()
    assert "D O W N L O A D E R" in text
    assert max(len(line) for line in text.splitlines()) <= 76


def test_compact_brand_and_logo_fallback(monkeypatch):
    assert "MEDIA DOWNLOADER" in ui.compact_brand().plain
    monkeypatch.setenv("MEDIA_DOWNLOADER_ASCII", "1")
    assert ui._logo_lines() == ui.LOGO_ASCII
    assert console_mod.symbol("ok") == "+"
    assert console_mod.symbol("arrow") == "->"
    assert console_mod.spinner_name() == "line"
    monkeypatch.delenv("MEDIA_DOWNLOADER_ASCII")
    assert ui._logo_lines() == ui.LOGO_UNICODE
    assert console_mod.symbol("ok") == "✔"


def test_menu_has_required_entries_in_order():
    titles = [title for title, _, _, _ in dashboard.MENU]
    assert titles == [
        "Video Downloader",
        "Audio Downloader",
        "Playlist Downloader",
        "Subtitle Manager",
        "Media Information",
        "Media Converter",
        "Download Queue",
        "Download History",
        "Settings",
        "Dependency Manager",
        "About",
        "Exit",
    ]
    assert all(handler is not None for _, key, _, handler in dashboard.MENU if key != "exit")
    assert len(dashboard.SHORTCUTS) == len(dashboard.MENU)


def test_menu_choices_numbered_with_shortcuts(make_console, monkeypatch):
    console = make_console(120)
    choices = dashboard._menu_choices()
    plain = [choice.title for choice in choices if hasattr(choice, "title")]
    assert plain[0].startswith("Video Downloader")
    shortcuts = [choice.shortcut_key for choice in choices if getattr(choice, "shortcut_key", None)]
    assert shortcuts == ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0", "a", "b"]
    # Descriptions appear only when there is room for them.
    make_console(60)
    assert dashboard._menu_choices()[0].title == "Video Downloader"


def test_color_enabled_respects_environment(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(console_mod.sys.stdout, "isatty", lambda: True)
    assert console_mod.color_enabled() is True
    monkeypatch.setenv("NO_COLOR", "1")
    assert console_mod.color_enabled() is False
    monkeypatch.delenv("NO_COLOR")
    monkeypatch.setenv("TERM", "dumb")
    assert console_mod.color_enabled() is False
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.setattr(console_mod.sys.stdout, "isatty", lambda: False)
    assert console_mod.color_enabled() is True


def test_show_result_with_files_errors_and_skips(make_console):
    console = make_console()
    ui.show_result(
        DownloadResult(
            files=[__import__("pathlib").Path("/tmp/a.mp4"), __import__("pathlib").Path("/tmp/b.mp4")],
            errors=["one entry was unavailable"],
            skipped=3,
        )
    )
    text = console.export_text()
    assert "Saved 2 files" in text
    assert "/tmp/a.mp4" in text and "/tmp/b.mp4" in text
    assert "Warning: one entry was unavailable" in text
    assert "3 already downloaded and skipped" in text


def test_show_result_states_without_files(make_console):
    console = make_console()
    ui.show_result(DownloadResult(files=[], skipped=2))
    skipped_text = console.export_text()
    assert "Already downloaded" in skipped_text
    assert "2 items were already downloaded" in skipped_text

    console = make_console()
    ui.show_result(DownloadResult())
    assert "Download failed" in console.export_text()

    console = make_console()
    ui.show_result(DownloadResult(files=[__import__("pathlib").Path("/tmp/one.srt")]))
    assert "Saved 1 file" in console.export_text()


def test_message_helpers(make_console):
    console = make_console()
    ui.print_error("boom happened")
    ui.print_success("all good", title="Finished")
    ui.print_warning("careful")
    ui.print_info("note")
    text = console.export_text()
    assert "Error" in text and "boom happened" in text
    assert "Finished" in text and "all good" in text
    assert "Warning" in text and "careful" in text
    assert "Info" in text and "note" in text


def test_dependency_panel_shows_ok_and_missing_badges(make_console):
    console = make_console()
    status = SystemStatus(
        app_version="2.0.0",
        os_name="Debian GNU/Linux 12",
        os_id="debian",
        os_like=(),
        supported_os=True,
        kernel="6.1.0",
        python=DependencyInfo("Python", "python", True, "3.12.0"),
        yt_dlp=DependencyInfo("yt-dlp", "tool", True, "2026.12.12"),
        ffmpeg=DependencyInfo("FFmpeg", "tool", False, "not found"),
        ffprobe=DependencyInfo("FFprobe", "tool", True, "6.1"),
        packages=(
            DependencyInfo("rich", "package", True, "15.0.0"),
            DependencyInfo("typer", "package", False, "not installed"),
        ),
        missing=(Missing("ffmpeg", "apt", "ffmpeg"), Missing("typer", "pip", "typer")),
    )
    ui.show_dependencies(status)
    text = console.export_text()
    assert "OK" in text and "MISSING" in text
    assert "not found" in text and "not installed" in text
    assert "Tool" in text and "Python package" in text
    summary = ui.dependency_status_text(status)
    assert "2 missing" in summary and "ffmpeg, typer" in summary
    placeholder = status.__class__(**{**status.__dict__, "missing": (), "ffmpeg": DependencyInfo("FFmpeg", "tool", True, "6.1")})
    assert "ready" in ui.dependency_status_text(placeholder).lower() or "all" in ui.dependency_status_text(placeholder).lower()

    console = make_console()
    ui.show_about(status)
    about = console.export_text()
    assert "About" in about and "2.1.0" in about


def test_show_kv_panel_and_commands(make_console):
    console = make_console()
    ui.kv_panel("Download plan", [("Title", "A (bracketed) title"), ("Save to", "/tmp/out")])
    ui.show_commands([["sudo", "apt-get", "install", "-y", "ffmpeg"]], ["installs FFmpeg"], title="Plan")
    ui.show_lines("Manual steps", ["sudo apt update", "sudo apt install -y ffmpeg"])
    text = console.export_text()
    assert "Download plan" in text and "A (bracketed) title" in text
    assert "sudo apt-get install -y ffmpeg" in text
    assert "installs FFmpeg" in text
    assert "Manual steps" in text and "sudo apt update" in text


def test_playlist_and_info_tables(make_console):
    info = {
        "id": "pl",
        "title": "Sample Playlist",
        "uploader": "Tester",
        "webpage_url": "http://127.0.0.1:8765/page1.html",
        "entries": [
            {"id": "a", "title": "First | Video", "duration": 65, "url": "u1"},
            {"id": "b", "title": "Second Video", "duration": None, "url": "u2"},
        ],
    }
    console = make_console()
    ui.show_playlist(info)
    text = console.export_text()
    assert "Sample Playlist" in text
    assert "First | Video" in text and "Second Video" in text
    assert "2 videos" in text or "Videos" in text
    assert "1:05" in text

    console = make_console()
    ui.show_result(DownloadResult())  # unrelated call keeps console state clean
    status = dependency_manager.current_status()
    assert status.python.ok


def test_loading_spinner_is_safe_without_terminal(make_console):
    make_console()
    with ui.loading("Working"):
        pass
