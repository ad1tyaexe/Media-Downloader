"""Integration tests: real yt-dlp downloads and real FFmpeg conversions on local fixtures."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from rich.console import Console

from conftest import (
    BROKEN_PLAYLIST_URL,
    FFMPEG,
    FFPROBE,
    HAVE_FFMPEG,
    PLAYLIST_URL,
    SINGLE_URL,
    VIRTUAL_URL,
)
from media_downloader import audio, converter, metadata, playlist, subtitles, video
from media_downloader.console import THEME
from media_downloader.errors import ConversionError, MediaError

pytestmark = pytest.mark.skipif(not HAVE_FFMPEG, reason="FFmpeg is needed to build the media fixtures")


@pytest.fixture(autouse=True, scope="module")
def _served_fixtures(media_server):
    """Every test in this module downloads from the local fixture server."""
    return media_server


def quiet_console() -> Console:
    return Console(width=110, no_color=True, force_terminal=False, theme=THEME, highlight=False)


def ffprobe_json(path: Path) -> dict:
    probe = FFPROBE or shutil.which("ffprobe")
    result = subprocess.run(
        [probe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=60, check=True,
    )
    return json.loads(result.stdout)


def attached_pic(path: Path) -> bool:
    return any(s.get("disposition", {}).get("attached_pic") for s in ffprobe_json(path)["streams"])


def tags(path: Path) -> dict:
    return {key.lower(): value for key, value in (ffprobe_json(path)["format"].get("tags") or {}).items()}


# --------------------------------------------------------------------------
# Video
# --------------------------------------------------------------------------


def test_video_mp4_download_with_embedded_metadata(tmp_path):
    folder = tmp_path / "video"
    result = video.download_video(
        VIRTUAL_URL, container="mp4", embed_metadata=True, output_dir=folder, console=quiet_console()
    )
    assert result.errors == []
    assert len(result.files) == 1
    saved = result.files[0]
    assert saved == folder.resolve() / "Virtual Test Clip clip.mp4"
    assert saved.stat().st_size > 1000

    media = converter.probe_media(saved)
    assert media["has_video"] and media["has_audio"]
    assert media["video_codec"] == "h264"
    assert media["audio_codec"] == "aac"
    assert tags(saved).get("title") == "Virtual Test Clip clip"


def test_video_mkv_with_thumbnail_custom_name_and_height(tmp_path):
    folder = tmp_path / "video"
    result = video.download_video(
        VIRTUAL_URL, height=720, container="mkv", filename="My Clip", embed_thumbnail=True,
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved == folder.resolve() / "My Clip.mkv"
    media = converter.probe_media(saved)
    assert media["has_video"] and media["has_audio"]
    assert media["height"] == 720 and media["video_codec"] == "h264"
    assert "matroska" in (media["format_name"] or "")
    assert attached_pic(saved), "the cover image should be embedded in the MKV file"


def test_video_format_id_merges_video_only_stream_with_best_audio(tmp_path):
    folder = tmp_path / "video"
    result = video.download_video(
        VIRTUAL_URL, format_id="137", container="mp4", output_dir=folder, console=quiet_console()
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved.suffix == ".mp4"
    media = converter.probe_media(saved)
    assert media["video_codec"] == "h264" and media["audio_codec"] == "aac"
    assert media["height"] == 720


def test_video_vp9_preference_with_auto_container_gives_webm(tmp_path):
    folder = tmp_path / "video"
    result = video.download_video(
        VIRTUAL_URL, height=360, container="auto", codec="vp9", output_dir=folder, console=quiet_console()
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved.suffix == ".webm"
    media = converter.probe_media(saved)
    assert media["video_codec"] == "vp9"
    assert media["has_audio"]


def test_video_template_naming(tmp_path):
    folder = tmp_path / "video"
    result = video.download_video(
        VIRTUAL_URL, container="mp4", template="%(uploader)s - %(title)s.%(ext)s",
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    assert result.files[0].name == "Local Tester - Virtual Test Clip clip.mp4"


# --------------------------------------------------------------------------
# Audio
# --------------------------------------------------------------------------


def test_audio_mp3_with_cover_art_and_metadata(tmp_path):
    folder = tmp_path / "audio"
    result = audio.download_audio(
        VIRTUAL_URL, "mp3", "192", filename="Track", embed_metadata=True, embed_thumbnail=True,
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved == folder.resolve() / "Track.mp3"
    media = converter.probe_media(saved)
    assert media["has_audio"] and not media["has_video"]
    assert media["audio_codec"] == "mp3"
    assert attached_pic(saved), "the cover image should be embedded in the MP3 file"
    file_tags = tags(saved)
    assert file_tags.get("title") == "Virtual Test Clip clip"
    assert file_tags.get("artist") == "Local Tester"


def test_audio_flac_lossless_with_cover_art(tmp_path):
    folder = tmp_path / "audio"
    result = audio.download_audio(
        VIRTUAL_URL, "flac", "320", filename="Lossless", embed_metadata=True, embed_thumbnail=True,
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved.name == "Lossless.flac"
    media = converter.probe_media(saved)
    assert media["audio_codec"] == "flac" and media["has_audio"] and not media["has_video"]
    assert attached_pic(saved)


def test_audio_original_keeps_source_stream(tmp_path):
    folder = tmp_path / "audio"
    result = audio.download_audio(
        VIRTUAL_URL, "original", "192", filename="Source", output_dir=folder, console=quiet_console()
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved.stem == "Source"
    assert saved.suffix in (".webm", ".m4a", ".opus", ".ogg")
    media = converter.probe_media(saved)
    assert media["has_audio"] and not media["has_video"]


def test_audio_wav_and_m4a_are_created(tmp_path):
    folder = tmp_path / "audio"
    wav = audio.download_audio(
        VIRTUAL_URL, "wav", "128", filename="Wave", embed_metadata=True,
        output_dir=folder, console=quiet_console(),
    )
    assert wav.files[0].name == "Wave.wav"
    assert converter.probe_media(wav.files[0])["audio_codec"].startswith("pcm")

    m4a = audio.download_audio(
        VIRTUAL_URL, "m4a", "256", filename="Aac", output_dir=folder, console=quiet_console()
    )
    assert m4a.files[0].name == "Aac.m4a"
    assert converter.probe_media(m4a.files[0])["audio_codec"] == "aac"


# --------------------------------------------------------------------------
# Subtitles
# --------------------------------------------------------------------------


def test_subtitles_only_manual_converted_to_vtt(tmp_path):
    folder = tmp_path / "subs"
    result = subtitles.download_subtitles(
        VIRTUAL_URL, ["en"], fmt="vtt", output_dir=folder, console=quiet_console()
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved.name == "Virtual Test Clip clip.en.vtt"
    content = saved.read_text(encoding="utf-8")
    assert content.lstrip().startswith("WEBVTT")
    assert "Hello from the manual English subtitle" in content


def test_subtitles_only_automatic_captions_with_custom_name(tmp_path):
    folder = tmp_path / "subs"
    result = subtitles.download_subtitles(
        VIRTUAL_URL, ["en-US"], fmt="srt", automatic=True, filename="Captions",
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    saved = result.files[0]
    assert saved.name == "Captions.en-US.srt"
    content = saved.read_text(encoding="utf-8")
    assert "Automatic caption line one" in content
    assert "-->" in content and "WEBVTT" not in content


def test_video_download_also_saves_sidecar_subtitles(tmp_path):
    folder = tmp_path / "video-subs"
    result = video.download_video(
        VIRTUAL_URL, container="mp4", subtitles=["de"], subtitle_format="srt",
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    assert result.files[0].suffix == ".mp4"
    sidecar = folder / "Virtual Test Clip clip.de.srt"
    assert sidecar.is_file()
    assert "Hello from the manual English subtitle" in sidecar.read_text(encoding="utf-8")


# --------------------------------------------------------------------------
# Playlist
# --------------------------------------------------------------------------


def test_playlist_full_download_then_skip_existing(tmp_path):
    folder = tmp_path / "playlist"
    first = playlist.download_playlist(
        PLAYLIST_URL, container="mp4", embed_metadata=True, output_dir=folder, console=quiet_console()
    )
    assert first.errors == []
    assert first.skipped == 0
    assert len(first.files) == 2
    names = sorted(path.name for path in first.files)
    assert names[0].startswith("1 - ") and names[0].endswith(".mp4")
    assert names[1].startswith("2 - ") and names[1].endswith(".mp4")
    for path in first.files:
        assert path.parent.name == "Local Test Playlist"
        assert path.is_file() and path.stat().st_size > 1000
    archive = folder / playlist.ARCHIVE_FILENAME
    assert archive.is_file() and len(archive.read_text(encoding="utf-8").splitlines()) == 2

    second = playlist.download_playlist(
        PLAYLIST_URL, container="mp4", embed_metadata=True, output_dir=folder, console=quiet_console()
    )
    assert second.files == []
    assert second.skipped == 2
    assert second.errors == []  # already-downloaded entries are not an error


def test_playlist_selection_downloads_only_chosen_entry(tmp_path):
    folder = tmp_path / "playlist-pick"
    result = playlist.download_playlist(
        PLAYLIST_URL, items=[2], container="mp4", output_dir=folder, console=quiet_console()
    )
    assert result.errors == []
    assert len(result.files) == 1
    assert result.files[0].name.startswith("2 - ")
    archive = folder / playlist.ARCHIVE_FILENAME
    assert len(archive.read_text(encoding="utf-8").splitlines()) == 1


def test_playlist_audio_only_selection(tmp_path):
    folder = tmp_path / "playlist-audio"
    result = playlist.download_playlist(
        PLAYLIST_URL, audio=True, fmt="mp3", quality="128", items=[1],
        output_dir=folder, console=quiet_console(),
    )
    assert result.errors == []
    assert len(result.files) == 1
    saved = result.files[0]
    assert saved.name.startswith("1 - ") and saved.suffix == ".mp3"
    media = converter.probe_media(saved)
    assert media["audio_codec"] == "mp3" and not media["has_video"]


def test_playlist_handles_unavailable_entry_gracefully(tmp_path):
    folder = tmp_path / "playlist-broken"
    result = playlist.download_playlist(
        BROKEN_PLAYLIST_URL, container="mp4", output_dir=folder, console=quiet_console()
    )
    assert len(result.files) == 1
    assert result.files[0].is_file()
    assert result.errors, "the unavailable entry should be reported as a warning"


def test_playlist_rejects_single_video_link():
    with pytest.raises(MediaError, match="single video"):
        playlist.load_playlist(SINGLE_URL)


def test_playlist_rejects_thumbnail_with_auto_container():
    with pytest.raises(MediaError, match="MP4 or MKV"):
        playlist.download_playlist(PLAYLIST_URL, container="auto", embed_thumbnail=True)


# --------------------------------------------------------------------------
# Converter (real FFmpeg runs through the safe subprocess wrapper)
# --------------------------------------------------------------------------


def _plan(source: Path, output: Path, target: str, **kwargs) -> converter.ConversionPlan:
    return converter.ConversionPlan(input_path=source, output_path=output, target_format=target, **kwargs)


def test_converter_remux_mp4_to_mkv_without_reencoding(media_files, tmp_path):
    output = converter.run_conversion(
        _plan(media_files / "sample.mp4", tmp_path / "remux.mkv", "mkv", video_codec="copy", audio_codec="copy"),
        quiet_console(),
    )
    assert output == (tmp_path / "remux.mkv").resolve()
    media = converter.probe_media(output)
    assert media["video_codec"] == "h264" and media["audio_codec"] == "aac"
    assert media["has_video"] and media["has_audio"]
    assert "matroska" in (media["format_name"] or "")


def test_converter_extracts_audio_to_mp3_and_guards_overwrite(media_files, tmp_path):
    output = tmp_path / "extract.mp3"
    plan = _plan(media_files / "sample.mp4", output, "mp3", audio_bitrate="128k")
    converter.run_conversion(plan, quiet_console())
    media = converter.probe_media(output)
    assert media["has_audio"] and not media["has_video"]
    assert media["audio_codec"] == "mp3"
    assert 1.5 <= (media["duration"] or 0) <= 5

    with pytest.raises(ConversionError, match="already exists"):
        converter.run_conversion(plan, quiet_console())
    converter.run_conversion(_plan(media_files / "sample.mp4", output, "mp3", audio_bitrate="128k", overwrite=True), quiet_console())


def test_converter_resizes_video_with_h264(media_files, tmp_path):
    output = converter.run_conversion(
        _plan(
            media_files / "sample.mp4", tmp_path / "small.mp4", "mp4",
            video_codec="h264", audio_codec="aac", height=240, crf=30, audio_bitrate="96k",
        ),
        quiet_console(),
    )
    media = converter.probe_media(output)
    assert media["height"] == 240
    assert media["width"] % 2 == 0 and media["width"] > 0
    assert media["video_codec"] == "h264" and media["audio_codec"] == "aac"


def test_converter_remux_webm_into_mp4(media_files, tmp_path):
    output = converter.run_conversion(
        _plan(media_files / "clip.webm", tmp_path / "clip.mp4", "mp4", video_codec="copy", audio_codec="copy"),
        quiet_console(),
    )
    media = converter.probe_media(output)
    assert media["video_codec"] == "vp9" and media["has_video"] and media["has_audio"]


def test_converter_rejects_non_media_files_and_copy_with_resize(media_files, tmp_path):
    not_media = tmp_path / "notes.txt"
    not_media.write_text("not a media file", encoding="utf-8")
    with pytest.raises(ConversionError, match="Could not read media file"):
        converter.probe_media(not_media)

    plan = _plan(media_files / "sample.mp4", tmp_path / "copy.mp4", "mp4", video_codec="copy", height=240)
    with pytest.raises(ConversionError, match="cannot change the resolution"):
        converter.run_conversion(plan, quiet_console())
    assert not (tmp_path / "copy.mp4").exists()
