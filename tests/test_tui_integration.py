"""Interactive TUI tests: the real application driven through a pseudo terminal.

These tests start ``main.py`` in a PTY with an isolated HOME, answer the
Questionary prompts with real keystrokes (digits for the dashboard shortcuts,
Enter for defaults, arrow keys for lists) and check the downloaded files.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from conftest import HAVE_FFMPEG, PLAYLIST_URL, PLUGINS_DIR, PROJECT_DIR, VIRTUAL_URL
from pty_driver import PtySession

pytestmark = [
    pytest.mark.tui,
    pytest.mark.skipif(sys.platform != "linux", reason="The PTY tests need Linux"),
    pytest.mark.skipif(not HAVE_FFMPEG, reason="FFmpeg is needed to build the media fixtures"),
]

DOWNLOAD_TIMEOUT = 90


class App:
    """The real application in a pseudo terminal, with slow human-like input."""

    def __init__(self, home: Path):
        self.home = home
        (home / "Downloads").mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env.pop("NO_COLOR", None)
        env.update(
            {
                "TERM": "xterm-256color",
                "PYTHONPATH": str(PLUGINS_DIR),
                "COLUMNS": "110",
                "LINES": "40",
                "HOME": str(home),
                "PATH": str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", ""),
            }
        )
        self.pty = PtySession(
            [sys.executable, str(PROJECT_DIR / "main.py")], env, cols=110, rows=40, cwd=str(PROJECT_DIR)
        )
        self.step_cursor = 0  # where the last step started looking
        self.cursor = 0  # where the last expected text was found
        self.screen = ""
        self.step("dashboard", "What would you like to do?", timeout=45)

    # -- reading ---------------------------------------------------------
    def step(self, label: str, needle: str, timeout: float = 20.0, pause: float = 0.9) -> None:
        """Wait for `needle` after the previous step, then let the prompt settle."""
        start = self.cursor
        ok = self.pty.wait_for(needle, timeout=timeout, start=start)
        text = self.pty.text(start)
        assert ok, f"Step '{label}' failed: {needle!r} did not appear.\n--- screen ---\n{text[-900:]}"
        time.sleep(pause)
        self.pty.drain(0.2)
        self.step_cursor = start
        self.cursor = self.pty.mark()  # everything up to the settled prompt was consumed
        self.screen = self.pty.text(start)

    def settle(self, seconds: float = 0.4) -> None:
        self.pty.drain(seconds)
        self.screen = self.pty.text(self.step_cursor)

    # -- input -----------------------------------------------------------
    def press(self, key: str = "\r") -> None:
        self.pty.send(key, pause=0.3)

    def shortcut(self, key: int | str) -> None:
        self.pty.send(str(key), pause=0.3)
        self.pty.send("\r", pause=0.3)

    def down(self, times: int = 1) -> None:
        for _ in range(times):
            self.pty.send("\x1b[B", pause=0.3)

    def type_line(self, value: str) -> None:
        self.pty.send_line(value, pause=0.4)

    def back_to_dashboard(self) -> None:
        self.press()  # "Press any key to return to the dashboard..."
        self.step("dashboard again", "What would you like to do?")

    def exit(self) -> None:
        self.shortcut("b")
        self.step("goodbye", "Goodbye", pause=0.3)
        assert self.pty.proc.wait(timeout=10) == 0

    def close(self) -> None:
        self.pty.close()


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


def test_dashboard_about_media_info_and_exit(media_server, app_factory):
    app = app_factory()
    assert "D O W N L O A D E R" in app.screen
    assert "v2.1.0" in app.screen
    assert "System status" in app.screen

    # About (dashboard shortcut a)
    app.shortcut("a")
    app.step("about panel", "Supported systems")
    assert "Kali Linux, Debian and Ubuntu" in app.screen
    assert "MIT" in app.screen
    assert "2.1.0" in app.screen
    app.back_to_dashboard()

    # Media Information (shortcut 5): inspection only, nothing is downloaded
    app.shortcut(5)
    app.step("info url prompt", "Video or playlist URL")
    app.type_line(VIRTUAL_URL)
    app.step("media information", "Available subtitles", timeout=30)  # the whole page is printed
    text = app.screen
    assert "Media information" in text and "Virtual Test Clip clip" in text
    assert "Local Tester" in text
    assert "2026-12-26" in text
    assert "Available codecs" in text and "avc1" in text and "mp4a" in text
    assert "Available resolutions" in text and "720p" in text and "360p" in text
    assert "Available formats" in text and "1280x720" in text
    assert "Audio streams" in text and "opus" in text
    assert "Available subtitles" in text and "de, en" in text and "en, en-US" in text
    assert "Description" in text and "Second line of the description." in text
    assert list((app.home / "Downloads").iterdir()) == []
    app.back_to_dashboard()
    app.exit()


def test_dependency_manager_checks_manual_help_and_declined_update(media_server, app_factory):
    app = app_factory()
    app.shortcut("0")
    app.step("dependency manager", "Re-check dependencies", timeout=30)
    assert "Dependency check" in app.screen and "yt-dlp" in app.screen

    # Install missing dependencies: nothing is missing, so nothing is run
    app.down(2)
    app.press()
    app.step("install result", "All required dependencies are already installed.")
    app.press()
    app.step("manager after install", "Re-check dependencies")

    # Show manual installation commands / update guidance
    app.down(3)
    app.press()
    app.step("manual guidance", "Update guidance")
    assert "pipx upgrade media-downloader" in app.screen
    app.press()
    app.step("manager after manual", "Re-check dependencies")

    # Update yt-dlp: show the plan and decline the confirmation
    app.down(1)
    app.press()
    app.step("update plan", "yt-dlp update")
    assert "pip" in app.screen and "yt-dlp" in app.screen
    assert "Run these commands now?" in app.screen  # confirmation prompt after the plan
    app.press()  # default answer is No
    app.step("update declined", "Cancelled. No commands were run.")
    app.press()
    app.step("manager after update", "Re-check dependencies")

    # Back to the dashboard
    app.down(5)
    app.press()
    app.step("return prompt", "Press any key to return to the dashboard")
    app.back_to_dashboard()
    app.exit()


def test_subtitle_manager_downloads_manual_subtitles_only(media_server, app_factory):
    app = app_factory()
    app.shortcut(4)
    app.step("subtitle url prompt", "Video URL")
    app.type_line(VIRTUAL_URL)
    app.step("media summary", "Available subtitles", timeout=30)
    app.press()  # "Subtitle type:" -> Manual subtitles
    app.step("language list", "German")  # checkbox: de, en
    assert "English" in app.screen
    # The preferred subtitle language setting (en) is preselected, so Enter confirms it.
    app.press()  # confirm "en"
    app.step("subtitle format", "Subtitle format:")
    app.press()  # SRT
    app.step("subtitle task", "Subtitle task:")
    app.press()  # subtitles only
    app.step("file naming", "File naming:")
    app.press()  # use media title
    app.step("output folder", "Output folder:")
    app.press()  # default folder (~/Downloads)
    app.step("subtitle plan", "Subtitle download plan")
    assert "en (manual subtitles, SRT)" in app.screen
    assert "Start the download?" in app.screen
    app.press()
    app.step("subtitle result", "Saved 1 file", timeout=DOWNLOAD_TIMEOUT)
    saved = app.home / "Downloads" / "Virtual Test Clip clip.en.srt"
    assert saved.is_file()
    content = saved.read_text(encoding="utf-8")
    assert "Hello from the manual English subtitle" in content
    assert content.lstrip().startswith("1")  # SRT, not VTT
    app.back_to_dashboard()
    app.exit()


def test_video_downloader_defaults_download_mp4(media_server, app_factory):
    app = app_factory()
    app.shortcut(1)
    app.step("video url prompt", "Video URL")
    app.type_line(VIRTUAL_URL)
    app.step("quality prompt", "Choose the video quality:", timeout=30)
    assert "720p" in app.screen and "360p" in app.screen
    app.press()  # Best available quality
    app.step("container prompt", "Output container:")
    app.press()  # MP4
    app.step("codec prompt", "Preferred video codec:")
    app.press()  # Automatic
    app.step("naming prompt", "File naming:")
    app.press()  # media title
    app.step("folder prompt", "Output folder:")
    app.press()  # ~/Downloads
    app.step("options prompt", "Download options")
    app.press()  # defaults: metadata + resume
    app.step("plan panel", "Download plan")
    assert "Virtual Test Clip clip" in app.screen
    assert "best available" in app.screen and "mp4" in app.screen
    assert "embed" in app.screen
    assert "Start the download?" in app.screen
    app.press()
    app.step("video result", "Saved 1 file", timeout=DOWNLOAD_TIMEOUT)
    saved = app.home / "Downloads" / "Virtual Test Clip clip.mp4"
    assert saved.is_file() and saved.stat().st_size > 1000
    app.back_to_dashboard()
    app.exit()


def test_audio_downloader_defaults_download_mp3(media_server, app_factory):
    app = app_factory()
    app.shortcut(2)
    app.step("audio url prompt", "Audio URL")
    app.type_line(VIRTUAL_URL)
    app.step("format prompt", "Audio format:", timeout=30)
    assert "MP3" in app.screen and "FLAC" in app.screen
    app.press()  # MP3
    app.step("quality prompt", "Audio quality (bitrate):")
    app.press()  # 192 kbps
    app.step("naming prompt", "File naming:")
    app.press()
    app.step("folder prompt", "Output folder:")
    app.press()
    app.step("options prompt", "Download options")
    app.press()
    app.step("plan panel", "Download plan")
    assert "MP3" in app.screen and "192 kbps" in app.screen
    assert "Start the download?" in app.screen
    app.press()
    app.step("audio result", "Saved 1 file", timeout=DOWNLOAD_TIMEOUT)
    saved = app.home / "Downloads" / "Virtual Test Clip clip.mp3"
    assert saved.is_file() and saved.stat().st_size > 1000
    app.back_to_dashboard()
    app.exit()


def test_playlist_downloader_whole_playlist_then_skip_existing(media_server, app_factory):
    app = app_factory()

    def run_playlist_flow() -> None:
        app.shortcut(3)
        app.step("playlist url prompt", "Playlist URL")
        app.type_line(PLAYLIST_URL)
        app.step("playlist information", "Playlist information", timeout=30)
        assert "Local Test Playlist" in app.screen and "2" in app.screen
        app.press()  # whole playlist
        app.step("download as", "Download as:")
        app.press()  # video
        app.step("max resolution", "Maximum resolution:")
        app.press()  # best
        app.step("container", "Output container:")
        app.press()  # mp4
        app.step("codec", "Preferred video codec:")
        app.press()
        app.step("folder", "Output folder:")
        app.press()
        app.step("options", "Playlist options")
        assert "Skip already downloaded files" in app.screen
        app.press()  # defaults: skip, metadata, resume
        app.step("plan", "Playlist download plan")
        assert "all videos" in app.screen and "2 of 2" in app.screen
        assert "Start the download?" in app.screen
        app.press()

    run_playlist_flow()
    app.step("first result", "Saved 2 files", timeout=DOWNLOAD_TIMEOUT)
    folder = app.home / "Downloads" / "Local Test Playlist"
    files = sorted(path.name for path in folder.iterdir() if path.is_file())
    assert len(files) == 2
    assert files[0].startswith("1 - ") and files[0].endswith(".mp4")
    assert files[1].startswith("2 - ") and files[1].endswith(".mp4")
    sizes = {path.stat().st_size for path in folder.iterdir() if path.is_file()}
    assert min(sizes) > 1000
    archive = app.home / "Downloads" / ".media-downloader-archive.txt"
    assert archive.is_file() and len(archive.read_text(encoding="utf-8").splitlines()) == 2
    app.back_to_dashboard()

    # Second run: every entry is already in the archive, so nothing is downloaded again
    run_playlist_flow()
    app.step("second result", "Nothing new to download", timeout=DOWNLOAD_TIMEOUT)
    assert "2 items were already downloaded" in app.screen
    assert sorted(path.name for path in folder.iterdir() if path.is_file()) == files
    app.back_to_dashboard()
    app.exit()
