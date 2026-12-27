"""CLI tests (Typer): commands, options, exit codes and shared logic."""

from __future__ import annotations

import os

import pytest
from typer.testing import CliRunner

from conftest import (
    BROKEN_PLAYLIST_URL,
    PLAYLIST_URL,
    SINGLE_URL,
    VIRTUAL_URL,
)
from media_downloader import APP_NAME, __version__
from media_downloader.cli import app

runner = CliRunner()


def invoke(*args: str):
    return runner.invoke(app, list(args), color=False)


def flat(text: str) -> str:
    return " ".join(text.split())


def test_version_option():
    result = invoke("--version")
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"{APP_NAME} {__version__}"
    assert result.output.strip() == "Media Downloader 2.1.0"


def test_help_lists_all_commands():
    result = invoke("--help")
    assert result.exit_code == 0, result.output
    for command in ("video", "audio", "playlist", "subtitles", "info", "convert", "deps", "about", "queue", "history", "settings"):
        assert command in result.output
    assert "--version" in result.output


def test_bare_invocation_without_terminal_prints_help_and_fails():
    result = invoke()
    assert result.exit_code == 1
    assert "Usage" in result.output
    assert "interactive dashboard" in flat(result.output)


def test_about_command():
    result = invoke("about")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "About" in text
    assert "media-downloader" in text.lower()
    assert "2.1.0" in text
    assert "Kali" in text or "Debian" in text or "Ubuntu" in text


def test_deps_command_reports_all_components():
    result = invoke("deps")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    for name in ("Python", "yt-dlp", "FFmpeg", "FFprobe", "rich", "questionary", "typer", "mutagen"):
        assert name in text
    assert "OK" in text


def test_deps_rejects_conflicting_flags():
    result = invoke("deps", "--install", "--update-ytdlp")
    assert result.exit_code == 1
    assert "not both" in flat(result.output)


def test_audio_rejects_unsupported_format_before_network():
    result = invoke("audio", VIRTUAL_URL, "--format", "ogg")
    assert result.exit_code == 1
    assert "Unsupported audio format 'ogg'" in flat(result.output)
    assert "mp3, m4a, wav, flac, opus" in flat(result.output) and "original." in flat(result.output)


def test_audio_rejects_bad_quality():
    result = invoke("audio", VIRTUAL_URL, "--quality", "999")
    assert result.exit_code == 1
    assert "Unsupported audio quality '999'" in flat(result.output)


def test_video_rejects_invalid_url_and_conflicting_naming():
    result = invoke("video", "not a link")
    assert result.exit_code == 1
    assert "Error" in flat(result.output)

    result = invoke("video", VIRTUAL_URL, "--output", "Name", "--template", "%(title)s.%(ext)s")
    assert result.exit_code == 1
    assert "either --output or --template" in flat(result.output)


def test_video_rejects_bad_resolution_and_container():
    result = invoke("video", VIRTUAL_URL, "--resolution", "huge")
    assert result.exit_code == 1
    assert "not a valid resolution" in flat(result.output)

    result = invoke("video", VIRTUAL_URL, "--container", "avi")
    assert result.exit_code == 1
    assert "Unsupported container 'avi'" in flat(result.output)


def test_video_rejects_thumbnail_with_auto_container(tmp_path):
    result = invoke("video", VIRTUAL_URL, "--container", "auto", "--embed-thumbnail", "-d", str(tmp_path))
    assert result.exit_code == 1
    assert "MP4 or MKV" in flat(result.output)


def test_convert_rejects_bad_arguments(tmp_path):
    result = invoke("convert", str(tmp_path / "x.mp4"), "--to", "avi")
    assert result.exit_code == 1
    assert "Unsupported output format 'avi'" in flat(result.output)

    result = invoke("convert", str(tmp_path / "x.mp4"), "--to", "mp4", "--audio-bitrate", "fast")
    assert result.exit_code == 1
    assert "not a valid audio bitrate" in flat(result.output)

    result = invoke("convert", str(tmp_path / "x.mp4"), "--to", "mp4", "--crf", "99")
    assert result.exit_code == 1
    assert "not a valid CRF value" in flat(result.output)

    result = invoke("convert", str(tmp_path / "missing.mp4"), "--to", "mkv")
    assert result.exit_code == 1
    assert "does not exist" in flat(result.output)


def test_info_lists_media_without_downloading(media_server, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = invoke("info", VIRTUAL_URL)
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Virtual Test Clip clip" in text
    assert "Local Tester" in text and "LocalTest" in text
    assert "2026-12-26" in text
    assert "Available resolutions" in text and "720p" in text
    assert "Available codecs" in text and "avc1" in text and "mp4a" in text
    assert "Audio streams" in text and "m4a" in text
    assert "Available subtitles" in text and "de, en" in text and "en, en-US" in text
    assert os.listdir(".") == []  # inspection never downloads


def test_info_rejects_invalid_url():
    result = invoke("info", "not a url")
    assert result.exit_code == 1
    assert "Error" in flat(result.output)


def test_subtitles_without_language_lists_available_and_fails(media_server):
    result = invoke("subtitles", VIRTUAL_URL)
    assert result.exit_code == 1
    text = flat(result.output)
    assert "Available subtitles" in text
    assert "Choose languages with --lang" in text


def test_subtitles_unknown_language_is_reported(media_server):
    result = invoke("subtitles", VIRTUAL_URL, "--lang", "fr")
    assert result.exit_code == 1
    text = flat(result.output)
    assert "No manual subtitles in: fr" in text
    assert "Available: de, en" in text


def test_playlist_rejects_single_video_and_bad_selection(media_server):
    result = invoke("playlist", SINGLE_URL)
    assert result.exit_code == 1
    assert "single video" in flat(result.output)

    result = invoke("playlist", PLAYLIST_URL, "--items", "9")
    assert result.exit_code == 1
    assert "outside the playlist (it has 2 videos)" in flat(result.output)

    result = invoke("playlist", PLAYLIST_URL, "--items", "5-2")
    assert result.exit_code == 1
    assert "backwards range" in flat(result.output)


def test_playlist_rejects_audio_thumbnail_for_wav(media_server, tmp_path):
    result = invoke(
        "playlist", PLAYLIST_URL, "--audio", "--format", "wav", "--embed-thumbnail", "-d", str(tmp_path)
    )
    assert result.exit_code == 1
    assert "WAV files cannot hold embedded cover art" in flat(result.output)


def test_video_command_downloads_a_file(media_server, tmp_path):
    target = tmp_path / "cli-video"
    result = invoke("video", VIRTUAL_URL, "--container", "mp4", "--embed-metadata", "-d", str(target), "-o", "Cli Clip", "-r", "360")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Saved 1 file" in text
    saved = target / "Cli Clip.mp4"
    assert saved.is_file() and saved.stat().st_size > 1000


def test_audio_command_downloads_a_file(media_server, tmp_path):
    target = tmp_path / "cli-audio"
    result = invoke(
        "audio", VIRTUAL_URL, "--format", "m4a", "--quality", "128", "--embed-metadata",
        "--embed-thumbnail", "-d", str(target), "-o", "Cli Tune",
    )
    assert result.exit_code == 0, result.output
    assert "Saved 1 file" in flat(result.output)
    saved = target / "Cli Tune.m4a"
    assert saved.is_file() and saved.stat().st_size > 1000


def test_subtitles_command_downloads_and_converts(media_server, tmp_path):
    target = tmp_path / "cli-subs"
    result = invoke("subtitles", VIRTUAL_URL, "--lang", "en", "--auto", "--format", "srt", "-d", str(target), "-o", "Captions")
    assert result.exit_code == 0, result.output
    saved = target / "Captions.en.srt"
    assert saved.is_file()
    content = saved.read_text(encoding="utf-8")
    assert "Automatic caption line one" in content
    assert "-->" in content and not content.lstrip().startswith("WEBVTT")


def test_convert_command_converts_and_reports(media_files, tmp_path):
    if not (media_files / "sample.mp4").is_file():
        pytest.skip("FFmpeg is needed to build the media fixtures")
    output = tmp_path / "converted.mp3"
    result = invoke("convert", str(media_files / "sample.mp4"), "--to", "mp3", "--audio-bitrate", "128", "-o", str(output))
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Input file" in text and "Conversion complete" in text
    assert output.is_file() and output.stat().st_size > 1000

    again = invoke("convert", str(media_files / "sample.mp4"), "--to", "mp3", "-o", str(output))
    assert again.exit_code == 1
    assert "Output file already exists" in flat(again.output)
