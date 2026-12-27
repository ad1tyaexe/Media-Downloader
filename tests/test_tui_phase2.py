"""Interactive TUI tests for Phase 2: Settings, Download Queue and Download History."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from conftest import HAVE_FFMPEG, VIRTUAL_URL
from media_downloader import history, requests, settings
from test_tui_integration import DOWNLOAD_TIMEOUT, App

pytestmark = [
    pytest.mark.tui,
    pytest.mark.skipif(sys.platform != "linux", reason="The PTY tests need Linux"),
    pytest.mark.skipif(not HAVE_FFMPEG, reason="FFmpeg is needed to build the media fixtures"),
]


@pytest.fixture()
def app_factory(tmp_path):
    apps: list[App] = []

    def _make() -> App:
        app = App(tmp_path / f"home{len(apps)}")
        apps.append(app)
        return app

    yield _make
    for app in apps:
        app.close()


def test_settings_manager_edit_and_restore_defaults(media_server, app_factory):
    app = app_factory()
    app.shortcut("9")
    app.step("settings menu", "Settings:", timeout=20)
    assert "Settings file:" in app.screen
    assert "max_concurrent_downloads" in app.screen
    assert "~/Downloads" in app.screen

    # Change the concurrency limit (9th setting).
    app.down(8)
    app.press()
    app.step("concurrency prompt", "Maximum number of downloads that run at the same time (1-8) 2")
    # The prompt is prefilled with the current value (2): remove it, then type 3.
    app.pty.send("\x7f", pause=0.3)
    app.pty.send_line("3", pause=0.5)
    app.step("concurrency saved", "Saved max_concurrent_downloads = 3")
    stored = json.loads(settings.settings_path().read_text(encoding="utf-8"))
    assert stored["max_concurrent_downloads"] == 3

    # Change the default audio format to FLAC (4th setting; FLAC is 4th choice).
    app.down(3)
    app.press()
    app.step("audio format select", "Default audio format")
    app.down(3)
    app.press()
    app.step("audio format saved", "Saved default_audio_format = flac")
    assert settings.get("default_audio_format") == "flac"
    assert "Saved default_audio_format = flac" in app.screen

    # Restore defaults (13th selectable item: 12 settings + "Restore defaults").
    app.down(12)
    app.press()
    app.step("restore confirm", "Restore every setting to its default value?")
    app.press("y")  # confirm "Yes"
    app.step("restored", "All settings were restored to their defaults.")
    assert settings.all_values() == settings.DEFAULTS
    assert "flac" in app.screen  # the table is redrawn with the defaults

    # Back to the main menu (14th selectable item).
    app.down(13)
    app.press()
    app.step("return prompt", "Press any key to return to the dashboard")
    app.back_to_dashboard()
    app.exit()


def test_queue_manager_add_start_and_monitor(media_server, app_factory):
    app = app_factory()
    app.shortcut("7")
    app.step("queue menu", "Download Queue:", timeout=20)
    assert "The queue is empty" in app.screen

    # Add a download (2nd selectable item).
    app.down(1)
    app.press()
    app.step("queue url prompt", "Download URL")
    app.type_line(VIRTUAL_URL)
    app.step("queue add type prompt", "Download type (uses your saved defaults):", timeout=30)
    app.press()  # Video
    app.step("queue task added", "Added to the queue as task 1", timeout=30)
    assert "Queued" in app.screen and "Virtual Test Clip clip" in app.screen
    assert "Media information" in app.screen

    # Start downloads (3rd selectable item).
    app.down(2)
    app.press()
    app.step("queue started", "Downloads started in the background.")
    # Live monitor (4th selectable item): runs until the queue drains.
    app.down(3)
    app.press()
    app.step("queue drained", "1/1 completed", timeout=DOWNLOAD_TIMEOUT)
    assert "Completed" in app.screen
    saved = app.home / "Downloads" / "Virtual Test Clip clip.mp4"
    assert saved.is_file() and saved.stat().st_size > 1000

    # Back to the main menu (12th selectable item).
    app.down(11)
    app.press()
    app.step("return prompt", "Press any key to return to the dashboard")
    app.back_to_dashboard()
    app.exit()


def test_history_manager_search_and_locate(media_server, app_factory, tmp_path):
    saved = tmp_path / "TUI Saved.mp4"
    saved.write_bytes(b"video-bytes")
    request = requests.make_video_request(VIRTUAL_URL, container="mp4", output_dir=tmp_path)
    done_id = history.record(
        title="TUI Saved Clip", url=VIRTUAL_URL, download_type="video", fmt="MP4 · best quality",
        files=[saved], status=history.STATUS_COMPLETED, request_json=request.to_json(),
    )
    failed_request = requests.make_audio_request(VIRTUAL_URL, fmt="mp3", quality="192", output_dir=tmp_path)
    history.record_failure(failed_request, title="TUI Retry Song", error="Network interrupted")

    app = app_factory()
    app.shortcut("8")
    app.step("history menu", "Download History:", timeout=20)
    assert "Download history" in app.screen
    assert "TUI Saved Clip" in app.screen and "TUI Retry Song" in app.screen
    assert "completed" in app.screen and "failed" in app.screen

    # Search history (2nd selectable item).
    app.down(1)
    app.press()
    app.step("history search prompt", "Search text (title, URL, format or file):")
    app.type_line("Retry")
    app.step("history search applied", "Search: Retry", timeout=10)
    assert "1 result(s)" in app.screen
    assert "TUI Retry Song" in app.screen and "TUI Saved Clip" not in app.screen

    # Show recent downloads (1st selectable item) to clear the filter.
    app.press()
    app.step("history filter cleared", "Download History:", timeout=10)
    assert "TUI Saved Clip" in app.screen

    # Locate the saved file (5th selectable item).
    app.down(4)
    app.press()
    app.step("history locate prompt", "History entry ID to locate:")
    app.type_line(str(done_id))
    app.step("history locate result", "Location:", timeout=10)
    assert "file exists" in app.screen

    # Back to the main menu (7th selectable item).
    app.down(6)
    app.press()
    app.step("return prompt", "Press any key to return to the dashboard")
    app.back_to_dashboard()
    app.exit()
