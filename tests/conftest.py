"""Shared pytest fixtures: yt-dlp test plugin, local HTTP server and media fixtures.

The tests are self-contained: small media files are generated with FFmpeg in a
temporary folder and served from 127.0.0.1:8765. The yt-dlp test plugin in
``tests/plugins`` provides the virtual URL ``http://127.0.0.1:8765/virtual/clip``
with several video/audio formats, manual subtitles and automatic captions.
"""

from __future__ import annotations

import functools
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent
PROJECT_DIR = TESTS_DIR.parent
PLUGINS_DIR = TESTS_DIR / "plugins"

# yt-dlp discovers extractor plugins through sys.path, so add the test plugin
# before yt_dlp is imported anywhere.
if str(PLUGINS_DIR) not in sys.path:
    sys.path.insert(0, str(PLUGINS_DIR))

HOST, PORT = "127.0.0.1", 8765
BASE_URL = f"http://{HOST}:{PORT}"
VIRTUAL_URL = f"{BASE_URL}/virtual/clip"
PLAYLIST_URL = f"{BASE_URL}/page1.html"
BROKEN_PLAYLIST_URL = f"{BASE_URL}/page_broken.html"
SINGLE_URL = f"{BASE_URL}/single.html"


def _tool(name: str) -> str | None:
    path = shutil.which(name)
    if path:
        return path
    bundled = Path("/opt/freebuff/ffmpeg/bin") / name
    if bundled.exists():
        os.environ["PATH"] = str(bundled.parent) + os.pathsep + os.environ.get("PATH", "")
        return str(bundled)
    return None


FFMPEG = _tool("ffmpeg")
FFPROBE = _tool("ffprobe")
HAVE_FFMPEG = bool(FFMPEG and FFPROBE)

MANUAL_SRT = (
    "1\n00:00:00,000 --> 00:00:01,500\nHello from the manual English subtitle.\n\n"
    "2\n00:00:01,600 --> 00:00:03,000\nSecond subtitle line.\n"
)
VTT_TEXT = (
    "WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nAutomatic caption line one.\n\n"
    "00:00:01.600 --> 00:00:03.000\nAutomatic caption line two.\n"
)

PAGE_ONE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Local Test Playlist</title></head>
<body>
<h1>Local Test Playlist</h1>
<video controls width="640" height="360" src="sample.mp4" poster="thumb.jpg"></video>
<video controls width="640" height="360" src="clip.webm" poster="thumb.jpg"></video>
</body></html>
"""
PAGE_BROKEN = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Partly Broken Playlist</title></head>
<body>
<video controls width="640" height="360" src="sample.mp4" poster="thumb.jpg"></video>
<video controls width="640" height="360" src="missing.mp4" poster="thumb.jpg"></video>
</body></html>
"""
PAGE_SINGLE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Single Video Page</title></head>
<body>
<video controls width="640" height="360" src="sample.mp4" poster="thumb.jpg"></video>
</body></html>
"""


def _run_ffmpeg(*args: str) -> None:
    assert FFMPEG is not None
    result = subprocess.run(
        [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", *args],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Could not build the test fixtures: {result.stderr[-600:]}")


def _build_fixtures(www: Path) -> None:
    """Generate small media files with FFmpeg (about 3 seconds each)."""
    # H.264/AAC clips: 360p and 720p, muxed and video-only
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "34", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "64k", "-shortest", str(www / "sample.mp4"),
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=550:duration=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "36", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "64k", "-shortest", str(www / "hd.mp4"),
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=1280x720:rate=25:duration=3",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "36", "-pix_fmt", "yuv420p",
        "-an", str(www / "video_only.mp4"),
    )
    # VP9/Opus WebM clips: muxed and video-only
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=3",
        "-f", "lavfi", "-i", "sine=frequency=330:duration=3",
        "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "250k",
        "-c:a", "libopus", "-b:a", "32k", "-shortest", str(www / "clip.webm"),
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", "testsrc=size=640x360:rate=25:duration=3",
        "-c:v", "libvpx-vp9", "-deadline", "realtime", "-cpu-used", "8", "-b:v", "200k",
        "-an", str(www / "video_only.webm"),
    )
    # Audio-only streams
    _run_ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:a", "aac", "-b:a", "64k", "-vn", str(www / "audio_only.m4a"),
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:a", "libopus", "-b:a", "32k", "-vn", str(www / "audio_only.opus"),
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:a", "libmp3lame", "-b:a", "128k", "-vn", str(www / "tone.mp3"),
    )
    _run_ffmpeg(
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:a", "flac", "-vn", str(www / "tone.flac"),
    )
    # Cover image
    _run_ffmpeg(
        "-f", "lavfi", "-i", "color=c=0x1d4ed8:s=320x180", "-frames:v", "1",
        str(www / "thumb.jpg"),
    )


def _write_text_fixtures(www: Path) -> None:
    (www / "manual.srt").write_text(MANUAL_SRT, encoding="utf-8")
    (www / "subs.vtt").write_text(VTT_TEXT, encoding="utf-8")
    (www / "page1.html").write_text(PAGE_ONE, encoding="utf-8")
    (www / "page_broken.html").write_text(PAGE_BROKEN, encoding="utf-8")
    (www / "single.html").write_text(PAGE_SINGLE, encoding="utf-8")


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass


@pytest.fixture(scope="session")
def media_files():
    """Folder with the generated media fixture files (shared by tests that convert local files)."""
    tmp = Path(tempfile.mkdtemp(prefix="md_test_www_"))
    _write_text_fixtures(tmp)
    if HAVE_FFMPEG:
        _build_fixtures(tmp)
    try:
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="session")
def media_server(media_files):
    """Local HTTP server on 127.0.0.1:8765 with the generated media fixtures."""
    tmp = media_files
    handler = functools.partial(_QuietHandler, directory=str(tmp))
    try:
        server = http.server.ThreadingHTTPServer((HOST, PORT), handler)
    except OSError:
        # Port already in use: accept it only when it serves compatible fixtures.
        try:
            with urllib.request.urlopen(f"{BASE_URL}/page1.html", timeout=3) as response:
                body = response.read().decode("utf-8", "replace")
        except OSError as exc:  # pragma: no cover - environment problem
            pytest.exit(f"Port {PORT} is in use and does not serve the test fixtures: {exc}")
        if "Local Test Playlist" not in body:  # pragma: no cover - environment problem
            pytest.exit(f"Port {PORT} is in use by another program. Stop it and run the tests again.")
        yield BASE_URL
        return

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield BASE_URL
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture(autouse=True)
def isolated_app_dirs(tmp_path, monkeypatch):
    """Every test gets its own settings folder and history/queue database."""
    config = tmp_path / "app-config"
    data = tmp_path / "app-data"
    monkeypatch.setenv("MEDIA_DOWNLOADER_CONFIG_DIR", str(config))
    monkeypatch.setenv("MEDIA_DOWNLOADER_DATA_DIR", str(data))
    return config, data


@pytest.fixture()
def clean_home(tmp_path, monkeypatch):
    """Isolated HOME so default folders (``~/Downloads``) never touch the real home."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path
