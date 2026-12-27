"""Unit tests for the shared logic: paths, templates, options, selections, metadata, conversion plans."""

from __future__ import annotations

from pathlib import Path

import pytest

from media_downloader import audio, converter, engine, metadata, playlist, subtitles, video
from media_downloader.errors import ConversionError, MediaError

# --------------------------------------------------------------------------
# engine: filenames, templates, paths, resolution
# --------------------------------------------------------------------------


def test_safe_filename_strips_extension_and_path():
    assert engine.safe_filename("My Video.mp4") == "My Video"
    assert engine.safe_filename("  Holiday Clip.MKV ") == "Holiday Clip"
    assert engine.safe_filename("") is None
    assert engine.safe_filename(None) is None
    cleaned = engine.safe_filename("../../etc/passwd")
    assert cleaned is not None and "/" not in cleaned and cleaned != "passwd"
    with pytest.raises(MediaError):
        engine.safe_filename("...")


def test_safe_filename_escapes_percent_for_yt_dlp():
    assert engine.safe_filename("100% ready") == "100%% ready"


def test_validate_template_rules():
    assert engine.validate_template("%(title)s") == "%(title)s.%(ext)s"
    assert engine.validate_template("%(title)s.%(ext)s") == "%(title)s.%(ext)s"
    assert engine.validate_template("%(uploader)s - %(title).100B.%(ext)s") == (
        "%(uploader)s - %(title).100B.%(ext)s"
    )
    for bad in ("", "   ", "plain name", "/abs/%(title)s.%(ext)s", "~/%(title)s", "../%(title)s.%(ext)s"):
        with pytest.raises(MediaError):
            engine.validate_template(bad)


def test_output_template_choices():
    assert engine.output_template("Clip") == "Clip.%(ext)s"
    assert engine.output_template(template="%(id)s.%(ext)s") == "%(id)s.%(ext)s"
    assert engine.output_template() == engine.DEFAULT_TEMPLATE
    with pytest.raises(MediaError):
        engine.output_template("Clip", "%(id)s.%(ext)s")


def test_parse_resolution():
    assert engine.parse_resolution(None) is None
    assert engine.parse_resolution("best") is None
    assert engine.parse_resolution("auto") is None
    assert engine.parse_resolution("") is None
    assert engine.parse_resolution("720") == 720
    assert engine.parse_resolution("1080p") == 1080
    assert engine.parse_resolution("480P") == 480
    assert engine.parse_resolution(360) == 360
    for bad in ("abc", "0", "-720", "720i"):
        with pytest.raises(MediaError):
            engine.parse_resolution(bad)


def test_resolve_output_dir_creates_folder_and_rejects_files(tmp_path):
    target = tmp_path / "a" / "b"
    assert engine.resolve_output_dir(target) == target.resolve()
    assert target.is_dir()

    file_path = tmp_path / "file.txt"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(MediaError):
        engine.resolve_output_dir(file_path)


def test_expand_path_expands_user(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert engine.expand_path("~/Videos") == tmp_path / "Videos"
    with pytest.raises(MediaError):
        engine.expand_path("  ")
    with pytest.raises(MediaError):
        engine.expand_path("bad\x00path")


# --------------------------------------------------------------------------
# video options
# --------------------------------------------------------------------------


def test_video_options_mp4_defaults_merge_remux_and_sort():
    options = video.video_options(container="mp4")
    assert options["merge_output_format"] == "mp4"
    assert options["format"] == "bv*+ba/b"
    assert options["postprocessors"] == [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]
    assert "vcodec:h264" in options["format_sort"]
    assert "ext:mp4:m4a" in options["format_sort"]


def test_video_options_mkv_auto_and_codec():
    mkv = video.video_options(container="mkv", codec="vp9")
    assert mkv["merge_output_format"] == "mkv"
    assert mkv["postprocessors"] == [{"key": "FFmpegVideoRemuxer", "preferedformat": "mkv"}]
    assert "vcodec:vp9" in mkv["format_sort"]
    assert "vcodec:h264" not in mkv["format_sort"]

    auto = video.video_options(container="auto")
    assert "merge_output_format" not in auto
    assert "postprocessors" not in auto


def test_video_options_height_and_format_id():
    limited = video.video_options(container="mp4", height=720)
    assert limited["format"] == "bv*[height<=720]+ba/b[height<=720]"

    info = {
        "formats": [
            {"format_id": "137", "vcodec": "avc1", "acodec": "none", "height": 720},
            {"format_id": "140", "vcodec": "none", "acodec": "mp4a", "ext": "m4a"},
        ]
    }
    video_only = video.video_options(info, format_id="137", container="mp4")
    assert video_only["format"] == "137+bestaudio/137"
    assert video_only["postprocessors"][0]["key"] == "FFmpegVideoRemuxer"
    assert "ext:mp4:m4a" in video_only["format_sort"]

    audio_only = video.video_options(info, format_id="140", container="mp4")
    assert audio_only["format"] == "140"
    assert "postprocessors" not in audio_only  # nothing to remux for an audio stream

    with pytest.raises(MediaError):
        video.video_options(info, format_id="999")


def test_video_options_reject_unavailable_resolution():
    info = {"formats": [{"format_id": "137", "vcodec": "avc1", "acodec": "none", "height": 720}]}
    with pytest.raises(MediaError, match="Available resolutions: 720p"):
        video.video_options(info, height=480)


def test_video_normalizers():
    assert video.normalize_container(None) == "mp4"
    assert video.normalize_container(" MKV ") == "mkv"
    assert video.normalize_container("original") == "auto"
    assert video.normalize_codec("H.265") == "hevc"
    assert video.normalize_codec("auto") == "any"
    assert video.normalize_codec("AV1") == "av1"
    with pytest.raises(MediaError):
        video.normalize_container("avi")
    with pytest.raises(MediaError):
        video.normalize_codec("mpeg2")


def test_download_video_rejects_thumbnail_with_auto_container(tmp_path):
    with pytest.raises(MediaError, match="MP4 or MKV"):
        video.download_video(
            "http://127.0.0.1:8765/virtual/clip",
            container="auto",
            embed_thumbnail=True,
            output_dir=tmp_path,
        )


# --------------------------------------------------------------------------
# audio options
# --------------------------------------------------------------------------


def test_audio_check_choices():
    assert audio.check_choices("mp3", "192") == ("mp3", "192")
    assert audio.check_choices("MP3", "320k") == ("mp3", "320")
    assert audio.check_choices("best", "192") == ("original", "192")
    assert audio.check_choices("original", "256") == ("original", "256")
    with pytest.raises(MediaError, match="Unsupported audio format 'ogg'"):
        audio.check_choices("ogg", "192")
    with pytest.raises(MediaError, match="Unsupported audio quality"):
        audio.check_choices("mp3", "999")
    assert set(audio.AUDIO_FORMATS) == {"mp3", "m4a", "wav", "flac", "opus", "original"}
    assert set(audio.THUMBNAIL_FORMATS) == {"mp3", "m4a", "flac", "opus"}


def test_audio_options_mp3_with_metadata_and_thumbnail():
    options = audio.audio_options("mp3", "256", embed_metadata=True, embed_thumbnail=True)
    assert options["format"] == "bestaudio/best"
    processors = options["postprocessors"]
    assert processors[0] == {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "256"}
    assert {"key": "FFmpegMetadata", "add_metadata": True} in processors
    assert processors[-1] == {"key": "EmbedThumbnail"}
    assert options["writethumbnail"] is True


def test_audio_options_lossless_and_original():
    wav = audio.audio_options("wav", "320", embed_metadata=True)
    assert wav["postprocessors"] == [
        {"key": "FFmpegExtractAudio", "preferredcodec": "wav"},
        {"key": "FFmpegMetadata", "add_metadata": True},
    ]
    flac = audio.audio_options("flac", "128", embed_thumbnail=True)
    assert flac["postprocessors"][0] == {"key": "FFmpegExtractAudio", "preferredcodec": "flac"}
    assert flac["writethumbnail"] is True

    original = audio.audio_options("original", "192")
    assert original == {"format": "bestaudio/best"}


def test_audio_options_thumbnail_errors():
    with pytest.raises(MediaError, match="WAV files cannot hold embedded cover art"):
        audio.audio_options("wav", "192", embed_thumbnail=True)
    with pytest.raises(MediaError, match="original audio format"):
        audio.audio_options("original", "192", embed_thumbnail=True)


# --------------------------------------------------------------------------
# subtitles
# --------------------------------------------------------------------------


def test_subtitle_formats_and_languages():
    assert subtitles.normalize_format("SRT") == "srt"
    assert subtitles.normalize_format(".vtt") == "vtt"
    with pytest.raises(MediaError):
        subtitles.normalize_format("ass")
    assert subtitles.normalize_languages("en, de  en") == ["en", "de"]
    assert subtitles.normalize_languages(["en-US", "en-US"]) == ["en-US"]
    with pytest.raises(MediaError):
        subtitles.normalize_languages("  ")


def test_add_subtitle_options_manual_and_auto():
    options: dict = {"postprocessors": [{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}]}
    subtitles.add_subtitle_options(options, ["en-US", "de"], "vtt", automatic=False)
    assert options["writesubtitles"] is True
    assert options["writeautomaticsub"] is False
    assert options["subtitleslangs"] == ["en\\-US", "de"]  # regex-escaped for yt-dlp
    assert options["subtitlesformat"] == "vtt/best"
    convert = options["postprocessors"][-1]
    assert convert == {"key": "FFmpegSubtitlesConvertor", "format": "vtt", "when": "before_dl"}

    auto: dict = {}
    subtitles.add_subtitle_options(auto, "en", "srt", automatic=True)
    assert auto["writesubtitles"] is False
    assert auto["writeautomaticsub"] is True


def test_subtitle_options_skip_video_download():
    options = subtitles.subtitle_options(["en"], "srt")
    assert options["skip_download"] is True
    assert options["writesubtitles"] is True
    assert options["outtmpl"] == "%(title).180B.%(ext)s"


SUBS_INFO = {
    "subtitles": {"en": [{"ext": "srt", "name": "English"}], "de": [{"ext": "srt", "name": "German"}]},
    "automatic_captions": {"en": [{"ext": "vtt", "name": "English (auto)"}], "en-US": [{"ext": "vtt", "name": ""}]},
}


def test_validate_languages():
    assert subtitles.subtitle_languages(SUBS_INFO) == ["de", "en"]
    assert subtitles.subtitle_languages(SUBS_INFO, automatic=True) == ["en", "en-US"]
    assert subtitles.validate_languages(SUBS_INFO, ["en", "de"]) == ["en", "de"]
    assert subtitles.validate_languages(SUBS_INFO, ["en-US"], automatic=True) == ["en-US"]
    with pytest.raises(MediaError, match="Available: de, en"):
        subtitles.validate_languages(SUBS_INFO, ["fr"])
    with pytest.raises(MediaError, match="no automatic captions"):
        subtitles.validate_languages({"subtitles": SUBS_INFO["subtitles"]}, ["en"], automatic=True)
    with pytest.raises(MediaError, match="Try the other type"):
        subtitles.validate_languages({"subtitles": SUBS_INFO["subtitles"]}, ["en"], automatic=True)


# --------------------------------------------------------------------------
# playlist selection and archive
# --------------------------------------------------------------------------


def test_parse_selection():
    assert playlist.parse_selection("1,3,5-7", 8) == [1, 3, 5, 6, 7]
    assert playlist.parse_selection(" 2 ", 2) == [2]
    assert playlist.parse_selection("3-5,4,1-2", 5) == [1, 2, 3, 4, 5]
    for bad, count in [("0", 8), ("9", 8), ("5-3", 8), ("abc", 8), ("", 8), ("1-9", 8), ("1,,x", 8)]:
        with pytest.raises(MediaError):
            playlist.parse_selection(bad, count)


def test_archived_count_uses_archive_ids(tmp_path):
    info = {
        "entries": [
            {"id": "abc", "title": "One", "ie_key": "Youtube"},
            {"id": "def", "title": "Two", "ie_key": "Youtube"},
        ]
    }
    archive = tmp_path / playlist.ARCHIVE_FILENAME
    from yt_dlp.utils import make_archive_id

    archive.write_text(
        f"{make_archive_id('Youtube', 'abc')}\n{make_archive_id('Youtube', 'zzz')}\n", encoding="utf-8"
    )
    entries = playlist.playlist_entries(info)
    assert [e["index"] for e in entries] == [1, 2]
    assert entries[0]["archive_id"] == make_archive_id("Youtube", "abc")
    assert playlist.archived_count(info, None, archive) == 1
    assert playlist.archived_count(info, [1], archive) == 1
    assert playlist.archived_count(info, [2], archive) == 0
    assert playlist.archived_count(info, None, tmp_path / "missing.txt") == 0


# --------------------------------------------------------------------------
# metadata helpers
# --------------------------------------------------------------------------


SAMPLE_INFO = {
    "id": "clip",
    "title": "Sample",
    "uploader": "Tester",
    "extractor_key": "LocalTest",
    "duration": 3,
    "upload_date": "20261226",
    "webpage_url": "http://127.0.0.1:8765/virtual/clip",
    "formats": [
        {"format_id": "140", "vcodec": "none", "acodec": "mp4a.40.2", "ext": "m4a", "filesize": 40000, "abr": 128},
        {"format_id": "18", "vcodec": "avc1.42001e", "acodec": "mp4a.40.2", "ext": "mp4", "height": 360, "width": 640, "filesize": 100000},
        {"format_id": "137", "vcodec": "avc1.64001f", "acodec": "none", "ext": "mp4", "height": 720, "width": 1280, "filesize": 90000, "tbr": 900},
        {"format_id": "22", "vcodec": "avc1.64001f", "acodec": "mp4a.40.2", "ext": "mp4", "height": 720, "width": 1280, "filesize": 110000, "tbr": 1000},
        {"format_id": "sb0", "vcodec": "none", "acodec": "none", "ext": "mhtml"},
    ],
    "subtitles": {"en": [{"ext": "srt", "name": "English"}], "live_chat": [{"ext": "json"}]},
    "automatic_captions": {"en": [{"ext": "vtt", "name": "English (auto)"}]},
}


def test_format_helpers():
    assert metadata.format_size(1536) == "~1.5 KiB"
    assert metadata.format_size(1536, approximate=False) == "1.5 KiB"
    assert metadata.format_size(120) == "~120 B"
    assert metadata.format_size(None) == "-"
    assert metadata.format_duration(65) == "1:05"
    assert metadata.format_duration(3725) == "1:02:05"
    assert metadata.format_duration(None) == "unknown"
    assert metadata.format_date("20261226") == "2026-12-26"
    assert metadata.format_date(None) == "unknown"


def test_video_resolutions_include_audio_size_for_video_only_streams():
    rows = metadata.video_resolutions(SAMPLE_INFO)
    assert [row["height"] for row in rows] == [720, 360]
    top = rows[0]
    assert top["fps"] is None
    assert top["containers"] == ["mp4"]
    assert set(top["codecs"]) == {"avc1"}
    assert top["size"] == 110000  # the muxed 720p stream is bigger than 90000 + 40000
    assert rows[1]["size"] == 100000


def test_list_formats_audio_streams_codecs_and_subtitles():
    rows = metadata.list_formats(SAMPLE_INFO)
    ids = [row["id"] for row in rows]
    assert "sb0" not in ids  # storyboards are not downloadable media
    audio_row = next(row for row in rows if row["id"] == "140")
    assert audio_row["resolution"] == "audio only"
    assert audio_row["has_video"] is False and audio_row["has_audio"] is True

    streams = metadata.list_audio_streams(SAMPLE_INFO)
    assert [s["id"] for s in streams] == ["140"]
    assert streams[0]["codec"] == "mp4a" and streams[0]["bitrate"] == 128

    codecs = metadata.list_codecs(SAMPLE_INFO)
    assert codecs == {"video": ["avc1"], "audio": ["mp4a"]}

    subs = metadata.list_subtitles(SAMPLE_INFO)
    assert list(subs["manual"]) == ["en"]  # live_chat is ignored
    assert list(subs["auto"]) == ["en"]
    assert subs["manual"]["en"]["exts"] == ["srt"]


def test_validate_url_rules():
    assert metadata.validate_url("https://example.com/watch?v=abc") == "https://example.com/watch?v=abc"
    assert metadata.validate_url("  http://127.0.0.1:8765/virtual/clip ") == "http://127.0.0.1:8765/virtual/clip"
    for bad in ("", "not a url", "ftp://example.com/x", "javascript:alert(1)"):
        with pytest.raises(MediaError):
            metadata.validate_url(bad)


# --------------------------------------------------------------------------
# converter plan validation and FFmpeg command building (no FFmpeg run)
# --------------------------------------------------------------------------

FULL_SOURCE = {"has_video": True, "has_audio": True, "video_codec": "h264", "audio_codec": "aac"}
ALL_ENCODERS = frozenset({"libx264", "libx265", "libvpx-vp9", "libsvtav1", "aac", "libmp3lame", "libopus", "libvorbis", "flac", "pcm_s16le"})


@pytest.fixture()
def fake_ffmpeg(monkeypatch):
    monkeypatch.setattr(converter, "_ffmpeg_binary", lambda: "/usr/bin/ffmpeg")
    monkeypatch.setattr(converter, "available_encoders", lambda: ALL_ENCODERS)


def _plan(tmp_path, target, **kwargs):
    return converter.ConversionPlan(
        input_path=tmp_path / "in.mp4", output_path=tmp_path / f"out.{target}", target_format=target, **kwargs
    )


def test_converter_scalar_parsers():
    assert converter.normalize_target(".MP4") == "mp4"
    with pytest.raises(ConversionError):
        converter.normalize_target("avi")
    assert converter.parse_bitrate("192") == "192k"
    assert converter.parse_bitrate("4000k") == "4000k"
    assert converter.parse_bitrate("") is None
    with pytest.raises(ConversionError):
        converter.parse_bitrate("fast", "audio bitrate")
    assert converter.parse_crf("23") == 23
    assert converter.parse_crf("0") == 0
    assert converter.parse_crf("") is None
    for bad in ("52", "-1", "abc"):
        with pytest.raises(ConversionError):
            converter.parse_crf(bad)
    assert converter.parse_height("720p") == 720
    assert converter.parse_height("source") is None
    for bad in ("8", "abc", "9000"):
        with pytest.raises(ConversionError):
            converter.parse_height(bad)


def test_converter_default_output_path(tmp_path):
    assert converter.default_output_path(tmp_path / "a.mp4", "mkv") == tmp_path / "a.mkv"
    assert converter.default_output_path(tmp_path / "a.mp4", "mp4") == tmp_path / "a-converted.mp4"


def test_converter_container_tables():
    assert converter.container_allows_video("mp4", "h264")
    assert not converter.container_allows_video("mp4", "vp8")
    assert converter.container_allows_video("mkv", "anything")
    assert not converter.container_allows_audio("webm", "aac")
    assert converter.container_allows_audio("webm", "opus")
    assert converter.container_allows_audio("mp3", "mp3")
    assert not converter.container_allows_audio("mp3", "aac")


def test_build_command_copy_remux(tmp_path, fake_ffmpeg):
    plan = _plan(tmp_path, "mkv", video_codec="copy", audio_codec="copy", overwrite=True)
    command = converter.build_command(plan, FULL_SOURCE)
    assert command[0] == "/usr/bin/ffmpeg"
    assert "-nostdin" in command and "-progress" in command and "pipe:1" in command
    assert "-y" in command
    assert command[command.index("-i") + 1] == str((tmp_path / "in.mp4").resolve())
    assert command[command.index("-c:v") + 1] == "copy"
    assert command[command.index("-c:a") + 1] == "copy"
    assert command[-1] == str((tmp_path / "out.mkv").resolve())
    assert "-vf" not in command and "-b:v" not in command


def test_build_command_transcode_resize_and_bitrate(tmp_path, fake_ffmpeg):
    plan = _plan(
        tmp_path, "mp4", video_codec="h264", audio_codec="aac",
        height=480, video_bitrate="1200k", audio_bitrate="128k", crf=28,
    )
    command = converter.build_command(plan, FULL_SOURCE)
    assert "-n" in command and "-y" not in command
    assert command[command.index("-c:v") + 1] == "libx264"
    assert command[command.index("-vf") + 1] == "scale=-2:480"
    assert command[command.index("-b:v") + 1] == "1200k"
    assert command[command.index("-c:a") + 1] == "aac"
    assert command[command.index("-b:a") + 1] == "128k"
    assert "-movflags" in command and "+faststart" in command

    quality_only = _plan(tmp_path, "mp4", video_codec="h264", audio_codec="aac", crf=18)
    command = converter.build_command(quality_only, FULL_SOURCE)
    assert command[command.index("-crf") + 1] == "18"
    assert "-b:v" not in command


def test_build_command_audio_extraction(tmp_path, fake_ffmpeg):
    plan = _plan(tmp_path, "mp3", audio_bitrate="192k")
    command = converter.build_command(plan, FULL_SOURCE)
    assert "-vn" in command and "-map" in command
    assert command[command.index("-map") + 1] == "0:a:0"
    assert command[command.index("-c:a") + 1] == "libmp3lame"
    assert command[command.index("-b:a") + 1] == "192k"
    assert command[-1] == str((tmp_path / "out.mp3").resolve())

    lossless_bitrate = _plan(tmp_path, "flac", audio_bitrate="192k")
    with pytest.raises(ConversionError, match="lossless"):
        converter.build_command(lossless_bitrate, FULL_SOURCE)


def test_build_command_rejects_invalid_combinations(tmp_path, fake_ffmpeg):
    cases = [
        (_plan(tmp_path, "mp4", video_codec="copy", height=720), FULL_SOURCE, "cannot change the resolution"),
        (_plan(tmp_path, "mp4", video_codec="copy", video_bitrate="1000k"), FULL_SOURCE, "cannot change the resolution"),
        (_plan(tmp_path, "mp4", video_codec="h264", audio_codec="copy", audio_bitrate="192k"), FULL_SOURCE, "cannot change the bitrate"),
        (_plan(tmp_path, "mp3", height=720), FULL_SOURCE, "Resolution does not apply"),
        (_plan(tmp_path, "mp3"), {"has_video": True, "has_audio": False, "video_codec": "h264"}, "no audio stream"),
        (_plan(tmp_path, "mp4"), {"has_video": False, "has_audio": True, "audio_codec": "aac"}, "no video stream"),
        (_plan(tmp_path, "mp4", video_codec="copy", audio_codec="copy"), {"has_video": True, "has_audio": True, "video_codec": "vp8", "audio_codec": "opus"}, "cannot be copied"),
        (_plan(tmp_path, "mp4", video_codec="mpeg2"), FULL_SOURCE, "Unsupported video codec"),
        (_plan(tmp_path, "mp4", audio_codec="pcm"), FULL_SOURCE, "Unsupported audio codec"),
    ]
    for plan, source, message in cases:
        with pytest.raises(ConversionError, match=message):
            converter.build_command(plan, source)

    same = converter.ConversionPlan(
        input_path=tmp_path / "in.mp4", output_path=tmp_path / "in.mp4", target_format="mkv"
    )
    with pytest.raises(ConversionError, match="different from the input"):
        converter.build_command(same, FULL_SOURCE)


def test_build_command_missing_encoder(tmp_path, fake_ffmpeg, monkeypatch):
    monkeypatch.setattr(converter, "available_encoders", lambda: frozenset({"aac"}))
    plan = _plan(tmp_path, "mp4", video_codec="hevc", audio_codec="aac")
    with pytest.raises(ConversionError, match="no encoder for HEVC"):
        converter.build_command(plan, FULL_SOURCE)


def test_probe_media_errors_for_missing_and_non_media(tmp_path):
    with pytest.raises(ConversionError, match="does not exist"):
        converter.probe_media(tmp_path / "missing.mp4")
    with pytest.raises(ConversionError, match="not a file"):
        converter.probe_media(tmp_path)
