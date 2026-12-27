"""Phase 2 interface tests: queue table, history table, settings table and themes."""

from __future__ import annotations

from pathlib import Path

import pytest
from rich.console import Console

from media_downloader import console as console_mod
from media_downloader import history, prompts, queue, requests, settings, ui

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


def _task(status: str, **kwargs):
    request = requests.make_video_request("http://127.0.0.1:8765/virtual/clip", container="mp4")
    task = queue.add_task(request, title="A Sample Clip")
    updates = {"status": status, **kwargs}
    queue._update(task.id, **updates)
    return queue.get_task(task.id)


def test_queue_overall_and_format_helpers():
    assert ui.format_speed(None) == "-"
    assert ui.format_speed(2048) == "2.0 KiB/s"
    assert ui.format_eta(None) == "-"
    assert ui.format_eta(65) == "1:05"
    assert ui.format_eta(3725) == "1:02:05"
    assert ui.format_eta(-3) == "0:00"
    assert ui.format_eta(0) == "0:00"
    stats = {"total": 4, "completed": 1, "failed": 1, "paused": 1, "queued": 1, "running": 0,
             "cancelled": 0, "done": 2, "pending": 1, "percent": 42.5}
    text = ui.queue_overall_text(stats)
    assert "Overall: 42%" in text and "1/4 completed" in text
    assert "0 running" in text and "1 queued" in text and "1 paused" in text and "1 failed" in text
    assert "cancelled" not in text


def test_queue_panel_lists_tasks_with_progress_details(make_console):
    make_console(150)
    _task(
        "failed", percent=50.0, downloaded=500, total=1000, speed=250.0, eta=2.0,
        stage="Merging", error="Network interrupted", control="",
    )
    queue.add_task(requests.make_audio_request("http://127.0.0.1:8765/virtual/other"), title="Second Clip")
    console_mod.get_console().print(ui.queue_panel(queue.list_tasks()))
    text = console_mod.get_console().export_text()
    assert "Download queue" in text
    assert "Overall:" in text and "2" in text
    assert "A Sample Clip" in text and "Second Clip" in text
    assert "Failed" in text and "Queued" in text
    assert "50%" in text and "500 B / 1000 B" in text and "250 B/s" in text and "0:02" in text
    assert "Merging" in text and "Stage" in text
    assert "Task 1: Network interrupted" in text
    assert "MP4" in text and "MP3 192 kbps" in text


def test_queue_panel_empty_message(make_console):
    make_console(100)
    console_mod.get_console().print(ui.queue_panel([]))
    text = console_mod.get_console().export_text()
    assert "The queue is empty" in text
    assert "Overall: 0%" in text and "0/0 completed" in text


@pytest.mark.parametrize("width", [120, 76, 40])
def test_queue_panel_fits_terminal_width(make_console, width):
    make_console(width)
    _task("running", percent=30.0, downloaded=300, total=1000, speed=100.0, eta=7.0, stage="Downloading")
    console_mod.get_console().print(ui.queue_panel(queue.list_tasks()))
    text = console_mod.get_console().export_text()
    assert "A Sample Clip" in text or width < 60
    assert max(len(line) for line in text.splitlines()) <= width


def test_history_and_settings_tables(make_console):
    make_console(140)
    saved = Path("/tmp/Example Clip.mp4")
    history.record(
        title="Example Clip", url="http://127.0.0.1:8765/virtual/clip", download_type="video",
        fmt="MP4 · best quality", files=[saved], status=history.STATUS_COMPLETED,
    )
    history.record(
        title="Failed Clip", url="http://127.0.0.1:8765/virtual/bad", download_type="audio",
        fmt="MP3 192 kbps", status=history.STATUS_FAILED, error="Network interrupted",
    )
    entries = history.list_entries()
    console_mod.get_console().print()
    ui.show_history(entries)
    text = console_mod.get_console().export_text()
    assert "Download history" in text
    assert "Example Clip" in text and "Failed Clip" in text
    assert "completed" in text and "failed" in text
    assert "MP4" in text and "MP3 192 kbps" in text
    assert "Entry" in text and "Network interrupted" in text

    console_mod.get_console().print()
    ui.show_history_entry(entries[1])
    text = console_mod.get_console().export_text()
    assert "History entry" in text and "Example Clip.mp4" in text
    assert "no (moved or deleted)" in text

    # An empty history and an empty search have clear messages.
    history.clear()
    console = make_console(120)
    ui.show_history([])
    assert "No downloads in the history yet" in console.export_text()
    console = make_console(120)
    ui.show_history([], search="clip")
    assert "No history entries match your search" in console.export_text()

    console = make_console(140)
    ui.show_settings(settings.all_values(), settings.settings_path())
    text = console.export_text()
    for key in settings.DEFAULTS:
        assert key in text
    assert "~/Downloads" in text and "Settings file:" in text


def test_history_table_fits_narrow_terminal(make_console):
    make_console(64)
    history.record(
        title="A Rather Long Media Title For Narrow Terminals", url="http://127.0.0.1:8765/virtual/clip",
        download_type="video", fmt="MP4", files=[Path("/tmp/long-name.mp4")], status="completed",
    )
    console_mod.get_console().print()
    ui.show_history(history.list_entries())
    text = console_mod.get_console().export_text()
    assert "Download history" in text
    assert max(len(line) for line in text.splitlines()) <= 64


def test_terminal_theme_setting_changes_console_and_prompt_style():
    assert console_mod.current_theme() is console_mod.THEME
    assert prompts.style() is prompts.COLOUR_STYLE or not console_mod.color_enabled()

    settings.set_value("terminal_theme", "high-contrast")
    assert console_mod.current_theme() is console_mod.HIGH_CONTRAST_THEME
    settings.set_value("terminal_theme", "mono")
    assert console_mod.current_theme() is console_mod.MONO_THEME
    assert prompts.style() is prompts.PLAIN_STYLE

    settings.reset()
    assert console_mod.current_theme() is console_mod.THEME
    assert settings.get("terminal_theme") == "default"
