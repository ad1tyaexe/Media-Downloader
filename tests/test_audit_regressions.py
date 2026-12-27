"""Regression tests from the V2.1 audit: security, reliability and documentation fixes."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console
from typer.testing import CliRunner

from media_downloader import console as console_mod
from media_downloader import converter, deps, engine, metadata, requests, settings, ui
from media_downloader.cli import app
from media_downloader.errors import ConversionError, MediaError

runner = CliRunner()

SOURCE = {
    "has_video": True, "has_audio": True, "video_codec": "h264", "audio_codec": "aac", "duration": 10.0,
}
ALL_ENCODERS = frozenset({
    "libx264", "libx265", "libvpx-vp9", "libsvtav1", "aac", "libmp3lame", "libopus", "libvorbis",
    "flac", "pcm_s16le",
})


# --------------------------------------------------------------------------
# Security: URL credentials and request validation
# --------------------------------------------------------------------------

def test_urls_with_embedded_credentials_are_rejected():
    for bad in (
        "https://alice:secret@example.com/watch?v=1",
        "https://token@example.com/video",
    ):
        with pytest.raises(MediaError) as info:
            metadata.validate_url(bad)
        assert "user name or password" in str(info.value)
    with pytest.raises(MediaError):
        requests.make_video_request("https://alice:secret@example.com/v")
    with pytest.raises(MediaError):
        requests.make_audio_request("https://alice:secret@example.com/v")
    with pytest.raises(MediaError):
        requests.make_playlist_request("https://alice:secret@example.com/playlist")
    assert metadata.validate_url("https://example.com/watch?v=1") == "https://example.com/watch?v=1"


def test_ensure_request_does_not_change_the_caller_request():
    original = requests.DownloadRequest("video", "  https://example.com/v  ", {"container": "mp4"})
    clean = requests.ensure_request(original)
    assert original.url == "  https://example.com/v  "
    assert clean.url == "https://example.com/v"
    assert clean is not original and clean.params is not original.params
    with pytest.raises(MediaError) as info:
        requests.ensure_request(
            requests.DownloadRequest("video", "https://example.com/v", {"cookies": "session=1"})
        )
    assert "Cookies, passwords and tokens are never stored" in str(info.value)


# --------------------------------------------------------------------------
# Engine: only touch the default folder when no folder was chosen
# --------------------------------------------------------------------------

def _fake_ydl(store):
    class FakeYDL:
        def __init__(self, options):
            store["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download=True):
            store["called"] = (url, download)
            return {"title": "Sample", "id": "abc"}

        def sanitize_info(self, info):
            return info

    return FakeYDL


def test_run_download_does_not_touch_default_folder_when_output_is_given(tmp_path, monkeypatch):
    store: dict = {}
    monkeypatch.setattr(engine.yt_dlp, "YoutubeDL", _fake_ydl(store))

    def boom():
        raise MediaError("the default folder must not be used here")

    monkeypatch.setattr(engine, "default_output_dir", boom)
    folder = tmp_path / "chosen"
    result = engine.run_download(
        "https://example.com/v",
        {"outtmpl": "Clip.%(ext)s", "paths": {"home": str(folder)}},
        show_progress=False,
    )
    assert result.files == [] and result.info["title"] == "Sample"
    assert store["called"] == ("https://example.com/v", True)
    assert store["options"]["paths"] == {"home": str(folder)}


def test_run_download_uses_default_folder_when_no_folder_is_given(tmp_path, monkeypatch):
    store: dict = {}
    monkeypatch.setattr(engine.yt_dlp, "YoutubeDL", _fake_ydl(store))
    monkeypatch.setattr(engine, "default_output_dir", lambda: tmp_path / "default")
    engine.run_download("https://example.com/v", {"outtmpl": "Clip.%(ext)s"}, show_progress=False)
    assert store["options"]["paths"] == {"home": str(tmp_path / "default")}


# --------------------------------------------------------------------------
# UI: queue table keeps three-digit task IDs
# --------------------------------------------------------------------------

def test_queue_table_shows_ids_with_three_digits():
    console = Console(
        record=True, width=150, no_color=True, force_terminal=False,
        theme=console_mod.THEME, legacy_windows=False, highlight=False,
    )
    old = console_mod.set_console(console)
    try:
        task = SimpleNamespace(
            id=123, title="Big ID task", format_label="MP4 · best quality", status="queued",
            status_label="Queued", percent=0.0, downloaded=None, total=None, speed=None,
            eta=None, stage="Waiting", error="",
        )
        console.print(ui.queue_table([task]))
        text = console.export_text()
    finally:
        console_mod.set_console(old)
    assert "123" in text
    assert "Big ID task" in text


# --------------------------------------------------------------------------
# Settings: atomic save with a private file
# --------------------------------------------------------------------------

def test_settings_save_is_atomic_and_leaves_no_temp_files():
    settings.set_value("max_concurrent_downloads", 3)
    settings.set_value("max_concurrent_downloads", 4)
    assert settings.get("max_concurrent_downloads") == 4
    files = sorted(path.name for path in settings.settings_path().parent.iterdir())
    assert files == ["settings.json"]
    assert settings.settings_path().stat().st_mode & 0o777 == 0o600


# --------------------------------------------------------------------------
# Converter: temporary output file protects existing files
# --------------------------------------------------------------------------

@pytest.fixture()
def fake_ffmpeg(monkeypatch):
    monkeypatch.setattr(converter, "_ffmpeg_binary", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(converter, "available_encoders", lambda: ALL_ENCODERS)
    monkeypatch.setattr(converter, "probe_media", lambda path: dict(SOURCE))


def _plan(tmp_path: Path, target: str = "mp3", **kwargs):
    source = tmp_path / "input.mp4"
    source.write_bytes(b"fake-media")
    output = tmp_path / f"output.{target}"
    return converter.ConversionPlan(
        input_path=source, output_path=output, target_format=target, **kwargs
    ), output


def _patch_popen(monkeypatch, proc_class):
    monkeypatch.setattr(
        converter, "subprocess",
        SimpleNamespace(
            Popen=proc_class, DEVNULL=subprocess.DEVNULL, PIPE=subprocess.PIPE,
            STDOUT=subprocess.STDOUT, TimeoutExpired=subprocess.TimeoutExpired,
            SubprocessError=subprocess.SubprocessError,
        ),
    )


def test_failed_conversion_keeps_existing_file_and_removes_temp(tmp_path, monkeypatch, fake_ffmpeg):
    plan, out = _plan(tmp_path, overwrite=True)
    out.write_bytes(b"old-content")
    seen: dict = {}

    class FailProc:
        def __init__(self, command, **kwargs):
            seen["command"] = command
            self.stdout = io.StringIO("Error: boom\n")

        def wait(self, timeout=None):
            return 1

    _patch_popen(monkeypatch, FailProc)
    with pytest.raises(ConversionError) as info:
        converter.convert(plan)
    assert "boom" in str(info.value).lower()
    assert out.read_bytes() == b"old-content"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["input.mp4", "output.mp3"]
    assert seen["command"][-1] != str(out.resolve())  # FFmpeg wrote to a temporary file
    assert "-y" in seen["command"]


def test_failed_conversion_without_overwrite_leaves_no_output(tmp_path, monkeypatch, fake_ffmpeg):
    plan, out = _plan(tmp_path)

    class FailProc:
        def __init__(self, command, **kwargs):
            self.stdout = io.StringIO("Invalid data found\n")

        def wait(self, timeout=None):
            return 1

    _patch_popen(monkeypatch, FailProc)
    with pytest.raises(ConversionError):
        converter.convert(plan)
    assert not out.exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["input.mp4"]


def test_successful_conversion_renames_the_temp_file(tmp_path, monkeypatch, fake_ffmpeg):
    plan, out = _plan(tmp_path)
    seen: dict = {}

    class OkProc:
        def __init__(self, command, **kwargs):
            seen["command"] = command
            self.stdout = io.StringIO("progress=end\n")
            Path(command[-1]).write_bytes(b"new-content")

        def wait(self, timeout=None):
            return 0

    _patch_popen(monkeypatch, OkProc)
    result = converter.convert(plan)
    assert result == out.resolve()
    assert out.read_bytes() == b"new-content"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["input.mp4", "output.mp3"]
    assert seen["command"][-1] != str(out.resolve())


# --------------------------------------------------------------------------
# CLI: history status filter validation
# --------------------------------------------------------------------------

def test_history_list_rejects_unknown_status():
    result = runner.invoke(app, ["history", "list", "--status", "bogus"], color=False)
    assert result.exit_code == 1
    output = " ".join(result.output.split())
    assert "Unknown status 'bogus'" in output
    for status in ("completed", "failed", "cancelled"):
        assert status in output


# --------------------------------------------------------------------------
# Documentation: no placeholder repository URLs; uninstall is documented
# --------------------------------------------------------------------------

def test_no_placeholder_urls_and_uninstall_is_documented():
    root = Path(__file__).resolve().parent.parent
    readme = (root / "README.md").read_text(encoding="utf-8")
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "<your-username>" not in readme
    assert "github.com/<" not in readme
    assert "<your-username>" not in pyproject
    assert "pipx uninstall media-downloader" in readme
    assert not any("<your-username>" in line for line in deps.setup_instructions())
    assert any("pipx uninstall media-downloader" in line for line in deps.update_guidance())
