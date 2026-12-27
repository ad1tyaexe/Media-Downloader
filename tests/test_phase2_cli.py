"""CLI tests for Phase 2: settings, history and the download queue commands."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from conftest import PLAYLIST_URL, VIRTUAL_URL
from media_downloader import history, queue, requests, settings
from media_downloader.cli import app

runner = CliRunner()


def invoke(*args: str):
    return runner.invoke(app, list(args), color=False)


def flat(text: str) -> str:
    return " ".join(text.split())


# --------------------------------------------------------------------------
# Settings commands
# --------------------------------------------------------------------------


def test_settings_show_path_set_and_reset(isolated_app_dirs):
    result = invoke("settings", "path")
    assert result.exit_code == 0, result.output
    assert result.output.strip() == str(settings.settings_path())

    result = invoke("settings", "show")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    for key in settings.DEFAULTS:
        assert key in text
    assert "Settings file:" in text
    assert "192" in text and "mp4" in text and "~/Downloads" in text

    result = invoke("settings", "set", "default_audio_format", "m4a")
    assert result.exit_code == 0, result.output
    assert "Saved default_audio_format = m4a" in flat(result.output)
    assert settings.get("default_audio_format") == "m4a"
    # Another CLI invocation (a new "program start") sees the saved value.
    assert "m4a" in flat(invoke("settings", "show").output)

    result = invoke("settings", "set", "max_concurrent_downloads", "4")
    assert result.exit_code == 0, result.output
    assert "Saved max_concurrent_downloads = 4" in flat(result.output)
    assert settings.get("max_concurrent_downloads") == 4

    result = invoke("settings", "set", "confirm_downloads", "false")
    assert result.exit_code == 0
    assert "Saved confirm_downloads = false" in flat(result.output)
    assert settings.get("confirm_downloads") is False

    result = invoke("settings", "set", "no_such_setting", "1")
    assert result.exit_code == 1
    assert "Unknown setting 'no_such_setting'" in flat(result.output)

    result = invoke("settings", "set", "max_concurrent_downloads", "0")
    assert result.exit_code == 1
    assert "from 1 to 8" in flat(result.output)

    result = invoke("settings", "set", "default_video_format", "avi")
    assert result.exit_code == 1
    assert "not a valid video format" in flat(result.output)

    # Reset needs confirmation; a non-terminal script must use --yes.
    result = invoke("settings", "reset")
    assert result.exit_code == 1
    assert "Confirmation is required" in flat(result.output)
    assert settings.get("default_audio_format") == "m4a"

    result = invoke("settings", "reset", "--yes")
    assert result.exit_code == 0, result.output
    assert "restored to their defaults" in flat(result.output)
    assert settings.all_values() == settings.DEFAULTS


def test_settings_values_change_cli_download_defaults(media_server, tmp_path):
    folder = tmp_path / "configured"
    assert invoke("settings", "set", "default_download_dir", str(folder)).exit_code == 0
    assert invoke("settings", "set", "default_video_format", "mkv").exit_code == 0
    assert invoke("settings", "set", "default_video_quality", "360").exit_code == 0
    assert invoke("settings", "set", "default_audio_format", "m4a").exit_code == 0
    assert invoke("settings", "set", "default_audio_bitrate", "128").exit_code == 0

    result = invoke("video", VIRTUAL_URL, "-o", "Configured Clip", "--embed-metadata")
    assert result.exit_code == 0, result.output
    saved_video = folder / "Configured Clip.mkv"
    assert saved_video.is_file() and saved_video.stat().st_size > 1000
    video_entry = history.list_entries()[0]
    assert video_entry.download_type == "video"
    assert "MKV" in video_entry.format and "up to 360p" in video_entry.format
    assert video_entry.output_filename == "Configured Clip.mkv"
    assert video_entry.file_location == str(saved_video)

    result = invoke("audio", VIRTUAL_URL, "-o", "Configured Tune")
    assert result.exit_code == 0, result.output
    saved_audio = folder / "Configured Tune.m4a"
    assert saved_audio.is_file() and saved_audio.stat().st_size > 1000
    audio_entry = history.list_entries()[0]
    assert audio_entry.download_type == "audio"
    assert audio_entry.format == "M4A 128 kbps"
    assert audio_entry.status == history.STATUS_COMPLETED


def test_failed_cli_download_is_recorded_in_history(media_server, tmp_path):
    result = invoke("video", VIRTUAL_URL, "--format-id", "999", "-d", str(tmp_path))
    assert result.exit_code == 1
    assert "Format '999' does not exist" in flat(result.output)
    entries = history.list_entries()
    assert len(entries) == 1
    entry = entries[0]
    assert entry.status == history.STATUS_FAILED
    assert entry.url == VIRTUAL_URL
    assert "Format '999'" in entry.error
    assert entry.download_type == "video"
    assert entry.format == "MP4 · format 999"
    assert entry.output_filename == "" and entry.file_location == ""


# --------------------------------------------------------------------------
# History commands
# --------------------------------------------------------------------------


def _seed_history(tmp_path):
    existing = tmp_path / "Saved Clip.mp4"
    existing.write_bytes(b"video-bytes")
    request = requests.make_video_request(VIRTUAL_URL, container="mp4", filename="Saved Clip", output_dir=tmp_path)
    completed = history.record(
        title="Saved Clip", url=VIRTUAL_URL, download_type="video", fmt="MP4 · best quality",
        files=[existing], status=history.STATUS_COMPLETED, request_json=request.to_json(),
    )
    failed_request = requests.make_audio_request(
        VIRTUAL_URL, fmt="mp3", quality="192", filename="Retry Song", output_dir=tmp_path
    )
    failed = history.record_failure(failed_request, title="Retry Song", error="Network interrupted")
    missing = tmp_path / "gone.mp4"
    gone = history.record(
        title="Gone Clip", url="http://127.0.0.1:8765/virtual/gone", download_type="video",
        fmt="MP4", files=[missing], status=history.STATUS_COMPLETED,
    )
    return completed, failed, gone, existing


def test_history_list_search_and_clear(isolated_app_dirs, tmp_path):
    completed, failed, gone, existing = _seed_history(tmp_path)

    result = invoke("history", "list")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Download history" in text
    assert "Saved Clip" in text and "Retry Song" in text and "completed" in text and "failed" in text

    result = invoke("history", "list", "--search", "retry")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Retry Song" in text and "Saved Clip" not in text
    assert "Search: retry" in text

    result = invoke("history", "list", "--status", "failed")
    assert result.exit_code == 0
    assert "Retry Song" in flat(result.output) and "Saved Clip" not in flat(result.output)

    result = invoke("history", "search", "Saved")
    assert result.exit_code == 0, result.output
    assert "Saved Clip" in flat(result.output)

    result = invoke("history", "search", "nothing-matches-this")
    assert result.exit_code == 1
    assert "No history entries match" in flat(result.output)

    # Locate: existing file, missing file and an entry without any file.
    result = invoke("history", "locate", str(completed))
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "History entry" in text and "File exists yes" in text and "Location" in text
    result = invoke("history", "locate", str(gone))
    assert result.exit_code == 1
    assert "File not found" in flat(result.output)
    result = invoke("history", "locate", str(failed))
    assert result.exit_code == 1
    assert "has no saved file" in flat(result.output)
    assert invoke("history", "locate", "9999").exit_code == 1

    # Clear needs confirmation; --yes clears everything but keeps the files.
    result = invoke("history", "clear")
    assert result.exit_code == 1
    assert "Confirmation is required" in flat(result.output)
    assert history.count() == 3
    result = invoke("history", "clear", "--yes")
    assert result.exit_code == 0, result.output
    assert "Cleared 3 history entries" in flat(result.output)
    assert history.list_entries() == []
    assert existing.is_file()


def test_history_retry_failed_download_runs_and_completes(media_server, tmp_path):
    folder = tmp_path / "retry-out"
    request = requests.make_audio_request(
        VIRTUAL_URL, fmt="mp3", quality="128", filename="Retry Song", output_dir=folder
    )
    failed = history.record_failure(request, title="Retry Song", error="Simulated failure")

    # A completed entry cannot be retried; a missing entry is reported.
    completed_id = history.record(
        title="Done", url=VIRTUAL_URL, download_type="video", fmt="MP4", status=history.STATUS_COMPLETED
    )
    result = invoke("history", "retry", str(completed_id))
    assert result.exit_code == 1
    assert "Only failed, interrupted or cancelled" in flat(result.output)
    assert invoke("history", "retry", "424242").exit_code == 1

    # --no-run only adds a queue task.
    result = invoke("history", "retry", str(failed), "--no-run")
    assert result.exit_code == 0, result.output
    assert "added to the queue as task 1" in flat(result.output)
    queued = queue.get_task(1)
    assert queued.status == "queued" and queued.title == "Retry Song"
    queue.remove_task(1)

    # Retry and run: the file is downloaded and a new history entry is completed.
    result = invoke("history", "retry", str(failed))
    assert result.exit_code == 0, result.output
    saved = folder / "Retry Song.mp3"
    assert saved.is_file() and saved.stat().st_size > 1000
    entries = history.list_entries()
    assert entries[0].status == history.STATUS_COMPLETED
    assert entries[0].output_filename == "Retry Song.mp3"
    assert entries[0].file_location == str(saved)
    # The task stays in the queue as completed.
    assert [task.status for task in queue.list_tasks()] == ["completed"]


# --------------------------------------------------------------------------
# Queue commands
# --------------------------------------------------------------------------


def test_queue_add_list_remove_and_validation(media_server, tmp_path):
    folder = tmp_path / "queue-cli"
    result = invoke(
        "queue", "add", VIRTUAL_URL, "--type", "video", "-o", "Cli Queued", "-d", str(folder),
        "--container", "mp4", "--embed-metadata",
    )
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Added to the download queue" in text and "Virtual Test Clip clip" in text
    assert "MP4" in text and "Queued" in text

    result = invoke("queue", "list")
    assert result.exit_code == 0, result.output
    text = flat(result.output)
    assert "Download queue" in text and "Cli Queued" not in text  # the title is the media title
    assert "Virtual Test Clip clip" in text and "Queued" in text and "Overall: 0%" in text

    # The same link and type cannot be queued twice while the first task is active.
    result = invoke("queue", "add", VIRTUAL_URL, "--type", "video", "-d", str(folder))
    assert result.exit_code == 1
    assert "already a video task for this link" in flat(result.output)

    # An audio task for the same link is allowed.
    result = invoke("queue", "add", VIRTUAL_URL, "--type", "audio", "--format", "mp3", "-q", "128", "-o", "Cli Song", "-d", str(folder))
    assert result.exit_code == 0, result.output
    tasks = queue.list_tasks()
    assert [task.kind for task in tasks] == ["video", "audio"]
    assert tasks[1].format_label == "MP3 128 kbps"

    # Bad choices fail before anything is queued.
    result = invoke("queue", "add", VIRTUAL_URL, "--type", "slideshow")
    assert result.exit_code == 1
    assert "Unknown task type 'slideshow'" in flat(result.output)
    result = invoke("queue", "add", VIRTUAL_URL, "--type", "audio", "--format", "ogg")
    assert result.exit_code == 1
    assert "Unsupported audio format 'ogg'" in flat(result.output)
    result = invoke("queue", "add", "not a link")
    assert result.exit_code == 1
    assert len(queue.list_tasks()) == 2

    # Remove a queued task.
    result = invoke("queue", "remove", "2")
    assert result.exit_code == 0, result.output
    assert [task.id for task in queue.list_tasks()] == [1]
    assert invoke("queue", "remove", "2").exit_code == 1


def test_queue_lifecycle_commands_pause_resume_cancel_retry_clear(media_server, tmp_path):
    folder = tmp_path / "queue-life"
    assert invoke("queue", "add", VIRTUAL_URL, "--type", "video", "-d", str(folder), "-o", "One").exit_code == 0
    assert invoke("queue", "add", VIRTUAL_URL, "--type", "audio", "-d", str(folder), "-o", "Two").exit_code == 0

    result = invoke("queue", "pause", "1")
    assert result.exit_code == 0, result.output
    assert "Task 1 is paused" in flat(result.output)
    assert queue.get_task(1).status == "paused"
    assert invoke("queue", "pause", "1").exit_code == 1  # already paused

    result = invoke("queue", "resume", "1")
    assert result.exit_code == 0, result.output
    assert "Task 1 queued again" in flat(result.output)
    assert queue.get_task(1).status == "queued"
    assert invoke("queue", "resume", "1").exit_code == 1  # not paused

    result = invoke("queue", "cancel", "2")
    assert result.exit_code == 0, result.output
    assert "Task 2 cancelled" in flat(result.output)
    assert queue.get_task(2).status == "cancelled"
    cancelled = [entry for entry in history.list_entries() if entry.status == history.STATUS_CANCELLED]
    assert cancelled and cancelled[0].title == "Virtual Test Clip clip"

    result = invoke("queue", "retry", "2")
    assert result.exit_code == 0, result.output
    assert "Task 2 queued again" in flat(result.output)
    assert queue.get_task(2).status == "queued"
    assert invoke("queue", "retry", "1").exit_code == 1  # queued, not failed

    assert invoke("queue", "cancel", "2").exit_code == 0
    result = invoke("queue", "clear")
    assert result.exit_code == 1
    assert "Confirmation is required" in flat(result.output)
    result = invoke("queue", "clear", "--yes")
    assert result.exit_code == 0, result.output
    assert "Removed 1 finished task" in flat(result.output)
    assert [task.id for task in queue.list_tasks()] == [1]

    # Run with nothing queued (after removing the remaining queued task).
    queue.remove_task(1)
    result = invoke("queue", "run")
    assert result.exit_code == 0, result.output
    assert "no queued tasks" in flat(result.output).lower()


def test_queue_concurrency_command(isolated_app_dirs):
    result = invoke("queue", "concurrency")
    assert result.exit_code == 0, result.output
    assert "Maximum simultaneous downloads: 2" in flat(result.output)

    result = invoke("queue", "concurrency", "4")
    assert result.exit_code == 0, result.output
    assert "Concurrency limit set to 4" in flat(result.output)
    assert settings.get("max_concurrent_downloads") == 4

    for bad in ("0", "9", "many"):
        result = invoke("queue", "concurrency", bad)
        assert result.exit_code == 1
        text = flat(result.output)
        assert "not allowed" in text or "not a number" in text
    assert settings.get("max_concurrent_downloads") == 4


def test_queue_run_downloads_tasks_and_records_history(media_server, tmp_path):
    folder = tmp_path / "queue-run"
    assert invoke(
        "queue", "add", VIRTUAL_URL, "--type", "video", "-o", "Cli Video", "-d", str(folder),
        "--container", "mp4", "--embed-metadata",
    ).exit_code == 0
    assert invoke(
        "queue", "add", VIRTUAL_URL, "--type", "audio", "--format", "mp3", "-q", "128",
        "-o", "Cli Audio", "-d", str(folder),
    ).exit_code == 0
    assert invoke(
        "queue", "add", PLAYLIST_URL, "--type", "playlist", "-d", str(folder),
        "--container", "mp4", "--embed-metadata",
    ).exit_code == 0
    tasks = queue.list_tasks()
    assert [task.kind for task in tasks] == ["video", "audio", "playlist"]

    # Run only the audio task first.
    result = invoke("queue", "run", "--only", str(tasks[1].id))
    assert result.exit_code == 0, result.output
    assert queue.get_task(tasks[1].id).status == "completed"
    assert queue.get_task(tasks[0].id).status == "queued"
    assert queue.get_task(tasks[2].id).status == "queued"
    assert (folder / "Cli Audio.mp3").is_file()

    # Run the rest.
    result = invoke("queue", "run")
    assert result.exit_code == 0, result.output
    assert [task.status for task in queue.list_tasks()] == ["completed", "completed", "completed"]
    assert (folder / "Cli Video.mp4").is_file()
    playlist_folder = folder / "Local Test Playlist"
    assert playlist_folder.is_dir()
    assert len([path for path in playlist_folder.iterdir() if path.suffix == ".mp4"]) == 2

    result = invoke("queue", "list")
    text = flat(result.output)
    assert "Overall: 100%" in text and "3/3 completed" in text

    entries = history.list_entries(limit=10)
    kinds = sorted(entry.download_type for entry in entries)
    assert kinds == ["audio", "playlist", "video"]
    for entry in entries:
        assert entry.status == history.STATUS_COMPLETED
        assert entry.file_location and Path(entry.file_location).exists()
    assert any(entry.output_filename.endswith("(+1 more)") for entry in entries if entry.download_type == "playlist")

    result = invoke("queue", "clear", "--yes")
    assert result.exit_code == 0
    assert queue.list_tasks() == []


def test_queue_run_reports_failed_task(media_server, tmp_path):
    # An unknown format ID passes the add step and fails when the queue runs it.
    result = invoke("queue", "add", VIRTUAL_URL, "--type", "video", "--format-id", "999", "-d", str(tmp_path / "q"))
    assert result.exit_code == 0, result.output
    task_id = queue.list_tasks()[0].id
    result = invoke("queue", "run")
    assert result.exit_code == 1
    text = flat(result.output)
    assert "Failed" in text
    failed = queue.get_task(task_id)
    assert failed.status == "failed"
    assert "Format '999' does not exist" in failed.error
    failed_entries = history.list_entries(status=history.STATUS_FAILED)
    assert len(failed_entries) == 1

    # Retry puts it back in the queue; it fails again because the format is still wrong.
    result = invoke("queue", "retry", str(task_id))
    assert result.exit_code == 0, result.output
    assert queue.get_task(task_id).status == "queued"
    result = invoke("queue", "run")
    assert result.exit_code == 1
    assert queue.get_task(task_id).status == "failed"
    assert invoke("queue", "remove", str(task_id)).exit_code == 0
    assert queue.list_tasks() == []
