"""Phase 2 tests: settings, history, requests, error handling, engine monitor and the queue."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import pytest

from conftest import PLAYLIST_URL, VIRTUAL_URL
from media_downloader import engine, errors, history, queue, requests, settings, storage
from media_downloader.errors import DownloadCancelled, DownloadPaused, MediaError
from media_downloader.engine import DownloadResult

# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------


def test_settings_defaults_and_path_use_env(isolated_app_dirs):
    config_dir, _ = isolated_app_dirs
    values = settings.all_values()
    assert values == settings.DEFAULTS
    assert settings.settings_path() == config_dir / "settings.json"
    assert values["default_download_dir"] == "~/Downloads"
    assert values["default_video_quality"] == "best"
    assert values["default_video_format"] == "mp4"
    assert values["default_audio_format"] == "mp3"
    assert values["default_audio_bitrate"] == "192"
    assert values["preferred_subtitle_language"] == "en"
    assert values["max_concurrent_downloads"] == 2
    assert values["confirm_downloads"] is True
    assert settings.last_warning() is None


def test_settings_persist_and_validate(isolated_app_dirs, tmp_path):
    settings.set_value("default_download_dir", str(tmp_path / "media"))
    settings.set_value("default_video_quality", "720p")
    settings.set_value("default_video_format", "mkv")
    settings.set_value("default_audio_format", "flac")
    settings.set_value("default_audio_bitrate", "320")
    settings.set_value("preferred_subtitle_language", "de")
    settings.set_value("filename_template", "%(uploader)s - %(title)s.%(ext)s")
    settings.set_value("terminal_theme", "mono")
    settings.set_value("max_concurrent_downloads", "3")
    settings.set_value("playlist_skip_existing", "false")
    settings.set_value("playlist_embed_metadata", "no")
    settings.set_value("confirm_downloads", False)

    stored = json.loads(settings.settings_path().read_text(encoding="utf-8"))
    assert stored["default_video_quality"] == "720"
    assert stored["max_concurrent_downloads"] == 3
    assert stored["playlist_skip_existing"] is False
    assert stored["confirm_downloads"] is False
    assert stored["filename_template"] == "%(uploader)s - %(title)s.%(ext)s"

    loaded = settings.all_values()
    assert loaded["default_video_format"] == "mkv"
    assert loaded["default_audio_format"] == "flac"
    assert loaded["terminal_theme"] == "mono"

    for key, bad in [
        ("max_concurrent_downloads", "0"),
        ("max_concurrent_downloads", "99"),
        ("max_concurrent_downloads", "many"),
        ("default_video_quality", "huge"),
        ("default_video_format", "avi"),
        ("default_audio_format", "ogg"),
        ("default_audio_bitrate", "999"),
        ("terminal_theme", "neon"),
        ("preferred_subtitle_language", "en, de"),
        ("filename_template", "no fields"),
        ("filename_template", "../%(title)s.%(ext)s"),
        ("confirm_downloads", "maybe"),
        ("no_such_setting", "1"),
    ]:
        with pytest.raises(MediaError):
            settings.set_value(key, bad)
    # A bad value never changes the saved value.
    assert settings.get("max_concurrent_downloads") == 3

    restored = settings.reset()
    assert restored == settings.DEFAULTS
    assert settings.all_values() == settings.DEFAULTS


def test_settings_corrupt_file_falls_back_to_defaults(isolated_app_dirs):
    path = settings.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{broken json", encoding="utf-8")
    values = settings.all_values()
    assert values == settings.DEFAULTS
    assert settings.last_warning() and "damaged" in settings.last_warning()
    # Saving one value repairs the file.
    settings.set_value("default_audio_bitrate", "256")
    assert settings.last_warning() is None
    assert settings.get("default_audio_bitrate") == "256"


def test_settings_unknown_keys_are_ignored(isolated_app_dirs):
    path = settings.settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"default_audio_bitrate": "128", "cookie": "secret"}), encoding="utf-8")
    values = settings.all_values()
    assert values["default_audio_bitrate"] == "128"
    assert "cookie" not in values


# --------------------------------------------------------------------------
# History
# --------------------------------------------------------------------------


def _video_request(url=VIRTUAL_URL, **kwargs):
    return requests.make_video_request(url, **kwargs)


def test_history_record_list_search_clear(isolated_app_dirs, tmp_path):
    first = tmp_path / "First Clip.mp4"
    first.write_bytes(b"data")
    folder = tmp_path / "playlist"
    folder.mkdir()
    second = folder / "1 - One.mp4"
    second.write_bytes(b"x")
    third = folder / "2 - Two.mp4"
    third.write_bytes(b"x")

    request = _video_request(output_dir=tmp_path)
    id1 = history.record(
        title="First Clip", url=VIRTUAL_URL, download_type="video", fmt="MP4", files=[first],
        status=history.STATUS_COMPLETED, request_json=request.to_json(),
    )
    id2 = history.record(
        title="Playlist 100% fun", url=PLAYLIST_URL, download_type="playlist", fmt="video MP4",
        files=[second, third], status=history.STATUS_COMPLETED,
    )
    id3 = history.record(
        title="Broken Clip", url="http://127.0.0.1:8765/broken", download_type="audio", fmt="MP3",
        files=[], status=history.STATUS_FAILED, error="This media is unavailable.",
    )

    entries = history.list_entries()
    assert [entry.id for entry in entries] == [id3, id2, id1]
    assert entries[2].output_filename == "First Clip.mp4"
    assert entries[2].file_location == str(first)
    assert entries[2].download_date and entries[2].download_date[0:2] == "20"
    assert entries[2].exists is True
    # Several files: first file name plus a count, and the folder as location.
    assert entries[1].output_filename == "1 - One.mp4 (+1 more)"
    assert entries[1].file_location == str(folder)
    assert entries[0].error == "This media is unavailable."
    assert entries[0].exists is False

    # Search is case-insensitive and treats % and _ literally.
    assert [entry.id for entry in history.list_entries(search="first clip")] == [id1]
    assert [entry.id for entry in history.list_entries(search="100%")] == [id2]
    assert history.list_entries(search="not-there") == []
    assert [entry.id for entry in history.list_entries(status=history.STATUS_FAILED)] == [id3]
    assert [entry.id for entry in history.failed_entries()] == [id3]
    assert [entry.id for entry in history.list_entries(limit=1)] == [id3]

    # Retry data round-trips.
    entry = history.get(id1)
    assert entry.request().kind == "video"
    assert entry.request().url == VIRTUAL_URL

    assert history.delete(id1) is True
    assert history.get(id1) is None
    assert history.delete(id1) is False
    assert history.count() == 2
    assert history.clear() == 2
    assert history.list_entries() == []

    # The database survives a new connection (a program restart).
    history.record(title="Persisted", url=VIRTUAL_URL, download_type="video", fmt="MP4")
    assert storage.database_path().is_file()
    assert [entry.title for entry in history.list_entries()] == ["Persisted"]


def test_history_never_stores_credentials():
    payload = _video_request(container="mp4").to_json()
    lowered = payload.lower()
    for forbidden in ("cookie", "password", "token", "authorization", "header", "secret"):
        assert forbidden not in lowered
    with pytest.raises(MediaError, match="never stored"):
        requests.ensure_request(
            {"kind": "video", "url": VIRTUAL_URL, "params": {"cookies": "abc"}}
        )
    with pytest.raises(MediaError, match="never stored"):
        requests.download_request_from_json(
            json.dumps({"kind": "audio", "url": VIRTUAL_URL, "params": {"auth_token": "x"}})
        )


def test_history_record_result_and_failure_helpers():
    request = requests.make_audio_request(VIRTUAL_URL, fmt="mp3", quality="192", filename="Track")
    result = DownloadResult(files=[Path("/tmp/Track.mp3")], info={"title": "A Song"})
    entry_id = history.record_result(request, result)
    entry = history.get(entry_id)
    assert entry.title == "A Song"
    assert entry.download_type == "audio"
    assert entry.status == history.STATUS_COMPLETED
    assert entry.format == "MP3 192 kbps"
    assert entry.output_filename == "Track.mp3"

    skipped = history.record_result(request, DownloadResult(files=[], skipped=3, info={"title": "A List"}))
    assert history.get(skipped).status == history.STATUS_SKIPPED

    failed_id = history.record_failure(request, title="A Song", error="Network down")
    failed = history.get(failed_id)
    assert failed.status == history.STATUS_FAILED
    assert failed.error == "Network down"
    assert failed.request().kind == "audio"


# --------------------------------------------------------------------------
# Requests
# --------------------------------------------------------------------------


def test_request_builders_and_format_summary():
    video = requests.make_video_request(
        VIRTUAL_URL, height="720p", container="MKV", codec="h264", embed_metadata=True,
        embed_thumbnail=True, subtitles=["en"], resume=False,
    )
    assert video.kind == "video"
    assert video.params["height"] == 720 and video.params["container"] == "mkv"
    assert video.params["codec"] == "h264" and video.params["subtitles"] == ["en"]
    summary = requests.format_summary(video)
    assert "MKV" in summary and "up to 720p" in summary and "h264" in summary
    assert "metadata" in summary and "thumbnail" in summary and "subtitles en" in summary
    roundtrip = requests.download_request_from_json(video.to_json())
    assert roundtrip == video

    audio = requests.make_audio_request(VIRTUAL_URL, fmt="flac", quality="320", embed_thumbnail=True)
    assert "FLAC" in requests.format_summary(audio)
    assert requests.make_audio_request(VIRTUAL_URL, fmt="mp3", quality="128").params["fmt"] == "mp3"
    assert "MP3 128 kbps" in requests.format_summary(
        requests.make_audio_request(VIRTUAL_URL, fmt="mp3", quality="128")
    )

    playlist_request = requests.make_playlist_request(
        PLAYLIST_URL, audio=True, fmt="mp3", quality="256", items=[3, 1, 3]
    )
    assert playlist_request.params["items"] == [1, 3]
    assert "audio MP3 256 kbps" in requests.format_summary(playlist_request)
    video_list = requests.make_playlist_request(PLAYLIST_URL, height=480)
    assert "video MP4" in requests.format_summary(video_list) and "up to 480p" in requests.format_summary(video_list)

    subs = requests.make_subtitles_request(VIRTUAL_URL, "en,de", fmt="vtt", automatic=True)
    summary = requests.format_summary(subs)
    assert "VTT subtitles" in summary and "auto captions" in summary and "en, de" in summary

    with pytest.raises(MediaError, match="either a custom filename or a filename template"):
        requests.make_video_request(VIRTUAL_URL, filename="A", template="%(title)s.%(ext)s")
    with pytest.raises(MediaError, match="MP4 or MKV"):
        requests.make_video_request(VIRTUAL_URL, container="auto", embed_thumbnail=True)
    with pytest.raises(MediaError, match="Unsupported audio format"):
        requests.make_audio_request(VIRTUAL_URL, fmt="ogg")
    with pytest.raises(MediaError, match="Unsupported container"):
        requests.make_playlist_request(PLAYLIST_URL, container="avi")
    with pytest.raises(MediaError, match="Playlist numbers start at 1"):
        requests.make_playlist_request(PLAYLIST_URL, items=[0])
    with pytest.raises(MediaError, match="Unsupported subtitle format"):
        requests.make_subtitles_request(VIRTUAL_URL, ["en"], fmt="ass")


# --------------------------------------------------------------------------
# Error handling
# --------------------------------------------------------------------------


def test_error_messages_cover_common_failures():
    assert "Not enough free disk space" in errors.friendly_os_error(OSError(28, "No space left on device"))
    assert "Permission denied" in errors.friendly_os_error(PermissionError(13, "Permission denied", "/x"))
    assert "File system error" in errors.friendly_os_error(OSError(5, "other"))
    assert "Not enough free disk space" in errors.friendly_error(Exception("ERROR: unable to write: No space left on device"))
    assert "Permission denied" in errors.friendly_error(Exception("ERROR: unable to open: Permission denied"))
    assert "temporarily unavailable" in errors.friendly_error(Exception("HTTP Error 503: Service Unavailable"))
    assert "network connection was interrupted" in errors.friendly_error(Exception("Connection reset by peer"))
    assert "chosen format is not available" in errors.friendly_error(Exception("Requested format is not available"))
    assert "website is not supported" in errors.friendly_error(Exception("Unsupported URL: https://x"))
    assert errors.friendly_error(Exception("Something odd")).startswith("Something odd")
    assert "not enough free disk space" in errors.friendly_ffmpeg_error("No space left on device").lower()
    assert "permission denied" in errors.friendly_ffmpeg_error("Permission denied").lower()
    assert "lacks the needed encoder" in errors.friendly_ffmpeg_error("Unknown encoder 'libx265'")
    assert "FFmpeg exited with code 1" in errors.friendly_ffmpeg_error("", 1)
    assert "Invalid data found" in errors.friendly_ffmpeg_error("Invalid data found when processing input", 1)


# --------------------------------------------------------------------------
# Engine monitor and pause/resume
# --------------------------------------------------------------------------


def test_engine_monitor_events_have_progress_fields(media_server, tmp_path):
    request = requests.make_audio_request(VIRTUAL_URL, fmt="mp3", quality="128", filename="Monitored")
    events: list[dict] = []
    result = requests.execute(request, console=None, monitor=events.append)
    assert len(result.files) == 1 and result.files[0].is_file()
    progress = [event for event in events if event["event"] == "progress"]
    assert progress, "the monitor must receive progress events"
    seen = progress[0]
    for key in ("title", "downloaded", "total", "percent", "speed", "eta", "status"):
        assert key in seen
    assert seen["title"] == "Virtual Test Clip clip"
    finished = [event for event in progress if event["status"] == "finished"]
    assert finished and finished[-1]["percent"] == 100.0
    stages = [event["stage"] for event in events if event["event"] == "stage"]
    assert "Converting audio" in stages
    assert any(event["event"] == "entry_done" for event in events)


def test_engine_pause_keeps_partial_file_and_resume_completes(media_server, tmp_path):
    folder = tmp_path / "paused"
    url, options, _ = __import__("media_downloader.video", fromlist=["prepare_video"]).prepare_video(
        VIRTUAL_URL, container="mp4", filename="Pause Test", output_dir=folder, info=None
    )
    options["ratelimit"] = 20_000  # slow enough to pause in the middle of the download
    state = {"stop": False}

    def monitor(event):
        if event.get("event") == "progress" and (event.get("downloaded") or 0) >= 2048:
            state["stop"] = True

    def control():
        if state["stop"]:
            raise DownloadPaused()

    with pytest.raises(DownloadPaused):
        engine.run_download(url, options, monitor=monitor, control=control)
    partials = list(folder.glob("*.part"))
    assert partials, "pausing must keep the partial .part file"
    final = folder / "Pause Test.mp4"
    assert not final.exists()

    # Resume: same options without the speed limit continue the partial file.
    resumed_events: list[dict] = []
    options.pop("ratelimit")
    result = engine.run_download(url, options, monitor=resumed_events.append, control=lambda: None)
    assert len(result.files) == 1
    assert result.files[0] == final.resolve()
    assert final.is_file() and final.stat().st_size > 1000
    assert not list(folder.glob("*.part"))


# --------------------------------------------------------------------------
# Queue storage operations
# --------------------------------------------------------------------------


def _all_clear():
    for task in queue.list_tasks():
        try:
            queue.remove_task(task.id)
        except MediaError:
            queue.cancel_task(task.id)
            queue.remove_task(task.id)


def test_queue_add_list_pause_resume_cancel_remove_retry_clear():
    first = queue.add_task(_video_request(), title="Clip One")
    assert first.id == 1 and first.status == "queued" and first.status_label == "Queued"
    assert first.format_label == "MP4 · best quality"
    assert first.title == "Clip One"
    assert first.url == VIRTUAL_URL and first.kind == "video"
    assert first.request.params["container"] == "mp4"

    # Duplicate active tasks are refused; other kinds and other URLs are allowed.
    with pytest.raises(MediaError, match="already a video task for this link"):
        queue.add_task(_video_request())
    audio = queue.add_task(requests.make_audio_request(VIRTUAL_URL), title="Audio")
    other = queue.add_task(_video_request("http://127.0.0.1:8765/virtual/other"), title="Other")
    assert [task.id for task in queue.list_tasks()] == [first.id, audio.id, other.id]

    # Pause and resume a queued task.
    paused = queue.pause_task(first.id)
    assert paused.status == "paused"
    with pytest.raises(MediaError, match="already paused"):
        queue.pause_task(first.id)
    with pytest.raises(MediaError, match="does not exist"):
        queue.pause_task(999)
    resumed = queue.resume_task(first.id)
    assert resumed.status == "queued"
    with pytest.raises(MediaError, match="not paused"):
        queue.resume_task(first.id)

    # Cancel and retry.
    cancelled = queue.cancel_task(audio.id)
    assert cancelled.status == "cancelled"
    with pytest.raises(MediaError, match="cannot be cancelled"):
        queue.cancel_task(audio.id)
    retried = queue.retry_task(audio.id)
    assert retried.status == "queued"
    with pytest.raises(MediaError, match="Only failed or cancelled"):
        queue.retry_task(first.id)
    # A cancelled task is recorded in the history.
    cancelled_entries = [entry for entry in history.list_entries() if entry.status == history.STATUS_CANCELLED]
    assert cancelled_entries and cancelled_entries[0].title == "Audio"

    # Remove.
    queue.remove_task(other.id)
    with pytest.raises(MediaError, match="does not exist"):
        queue.get_task(other.id)
    with pytest.raises(MediaError, match="does not exist"):
        queue.remove_task(other.id)

    # Overall progress.
    stats = queue.queue_overall()
    assert stats["total"] == 2 and stats["queued"] == 2 and stats["completed"] == 0
    assert stats["percent"] == 0.0
    assert "0/2 completed" in __import__("media_downloader.ui", fromlist=["ui"]).queue_overall_text(stats)

    # Clear finished removes only terminal tasks.
    queue.cancel_task(audio.id)
    removed = queue.clear_finished()
    assert removed == 1
    assert [task.id for task in queue.list_tasks()] == [first.id]
    _all_clear()
    assert queue.list_tasks() == []
    assert queue.queue_overall()["total"] == 0


def test_queue_concurrency_validation_and_setting():
    assert queue.set_concurrency("3") == 3
    assert settings.get("max_concurrent_downloads") == 3
    for bad in ("0", "9", "-1", "many"):
        with pytest.raises(MediaError):
            queue.set_concurrency(bad)
    assert settings.get("max_concurrent_downloads") == 3
    manager = queue.QueueManager()
    assert manager.max_concurrency == 3
    assert manager.set_max_concurrency(1) == 1
    with pytest.raises(MediaError, match="Unlimited simultaneous downloads are not allowed"):
        manager.set_max_concurrency("99")


# --------------------------------------------------------------------------
# Queue runner with a controllable fake download function
# --------------------------------------------------------------------------


class _FakeDownloader:
    """Thread-safe fake for requests.execute used by the queue runner tests."""

    def __init__(self, mode: str = "ok", delay: float = 0.2):
        self.mode = mode
        self.delay = delay
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls: list[str] = []
        self.started = threading.Event()

    def __call__(self, request, *, console=None, info=None, monitor=None, control=None):
        url = request.url
        with self.lock:
            self.calls.append(url)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            call_number = len(self.calls)
        self.started.set()
        try:
            if monitor:
                monitor({
                    "event": "progress", "status": "downloading", "title": url, "label": url,
                    "index": None, "count": None, "downloaded": 50, "total": 100,
                    "percent": 50.0, "speed": 10.0, "eta": 5.0,
                })
            if self.mode == "fail-once" and call_number == 1:
                raise MediaError("Simulated failure for the first task")
            if self.mode in ("pause", "cancel", "slow"):
                deadline = time.time() + 10
                while time.time() < deadline:
                    if control:
                        control()  # raises DownloadPaused / DownloadCancelled
                    time.sleep(0.02)
            else:
                time.sleep(self.delay)
                if control:
                    control()
            if monitor:
                monitor({
                    "event": "progress", "status": "finished", "title": url, "label": url,
                    "index": None, "count": None, "downloaded": 100, "total": 100,
                    "percent": 100.0, "speed": None, "eta": 0.0,
                })
                monitor({"event": "stage", "stage": "Merging video and audio", "status": "started"})
                monitor({"event": "entry_done", "title": url, "index": None, "count": None})
            return DownloadResult(files=[Path("/tmp") / f"fake-{call_number}.mp4"], info={"title": f"Title {call_number}"})
        finally:
            with self.lock:
                self.active -= 1


def _urls(count: int) -> list[str]:
    return [f"http://127.0.0.1:8765/virtual/clip{n}" for n in range(count)]


def _wait_status(task_id: int, statuses: set[str], timeout: float = 8.0) -> queue.QueueTask:
    deadline = time.time() + timeout
    while time.time() < deadline:
        task = queue.get_task(task_id)
        if task.status in statuses:
            return task
        time.sleep(0.05)
    raise AssertionError(f"Task {task_id} stayed {queue.get_task(task_id).status}; expected {statuses}")


def test_queue_run_respects_concurrency_limit(monkeypatch):
    fake = _FakeDownloader(delay=0.25)
    monkeypatch.setattr(requests, "execute", fake)
    for index, url in enumerate(_urls(5)):
        queue.add_task(_video_request(url), title=f"Task {index + 1}")
    manager = queue.QueueManager(max_concurrency=2)
    manager.run()
    tasks = queue.list_tasks()
    assert all(task.status == "completed" for task in tasks)
    assert all(task.percent == 100.0 and task.stage == "Completed" for task in tasks)
    assert len(fake.calls) == 5
    assert fake.max_active == 2, "the concurrency limit must prevent more than 2 simultaneous downloads"
    assert not manager.is_running
    stats = queue.queue_overall()
    assert stats["completed"] == 5 and stats["percent"] == 100.0
    assert stats["done"] == 5 and stats["pending"] == 0


def test_queue_single_worker_runs_one_task_at_a_time(monkeypatch):
    fake = _FakeDownloader(delay=0.08)
    monkeypatch.setattr(requests, "execute", fake)
    for index, url in enumerate(_urls(3)):
        queue.add_task(_video_request(url), title=f"Task {index + 1}")
    manager = queue.QueueManager(max_concurrency=1)
    manager.run()
    assert fake.max_active == 1
    assert [task.status for task in queue.list_tasks()] == ["completed"] * 3


def test_queue_pause_running_task_then_resume_completes(monkeypatch):
    fake = _FakeDownloader(mode="pause")
    monkeypatch.setattr(requests, "execute", fake)
    task = queue.add_task(_video_request(), title="Pausable")
    manager = queue.QueueManager(max_concurrency=1)
    manager.start()
    try:
        _wait_status(task.id, {"running"})
        # Removing a running task and pausing a missing task are refused cleanly.
        with pytest.raises(MediaError, match="running. Cancel it first"):
            queue.remove_task(task.id)
        queue.pause_task(task.id)
        paused = _wait_status(task.id, {"paused"})
        assert paused.stage == "Paused" and paused.control == ""
        assert paused.percent == 50.0
    finally:
        manager.stop()
    interrupted = [entry for entry in history.list_entries() if entry.status == history.STATUS_INTERRUPTED]
    assert interrupted and interrupted[0].title == "Pausable"

    # Resume in a fresh run: the task is queued and finishes.
    monkeypatch.setattr(requests, "execute", _FakeDownloader(mode="ok", delay=0.05))
    queue.resume_task(task.id)
    manager.run()
    done = queue.get_task(task.id)
    assert done.status == "completed" and done.percent == 100.0
    # The fake does not write success history; the real execute path is tested separately.
    assert history.list_entries()[0].status == history.STATUS_INTERRUPTED


def test_queue_cancel_running_task(monkeypatch):
    monkeypatch.setattr(requests, "execute", _FakeDownloader(mode="cancel"))
    task = queue.add_task(_video_request(), title="Cancellable")
    manager = queue.QueueManager(max_concurrency=1)
    manager.start()
    try:
        _wait_status(task.id, {"running"})
        queue.cancel_task(task.id)
        cancelled = _wait_status(task.id, {"cancelled"})
        assert cancelled.stage == "Cancelled"
    finally:
        manager.stop()
    assert any(entry.status == history.STATUS_CANCELLED for entry in history.list_entries())


def test_queue_retry_failed_task_then_complete(monkeypatch):
    monkeypatch.setattr(requests, "execute", _FakeDownloader(mode="fail-once"))
    task = queue.add_task(_video_request(), title="Flaky")
    manager = queue.QueueManager(max_concurrency=1)
    manager.run()
    failed = queue.get_task(task.id)
    assert failed.status == "failed" and "Simulated failure" in failed.error
    assert failed.stage == "Failed"
    failures = [entry for entry in history.list_entries() if entry.status == history.STATUS_FAILED]
    assert failures and failures[0].title == "Flaky" and "Simulated failure" in failures[0].error
    # A history entry can rebuild the request.
    assert failures[0].request().url == VIRTUAL_URL

    queue.retry_task(task.id)
    assert queue.get_task(task.id).status == "queued"
    manager.run()
    assert queue.get_task(task.id).status == "completed"


def test_queue_prevents_two_runners_at_once(monkeypatch):
    monkeypatch.setattr(requests, "execute", _FakeDownloader(mode="slow"))
    task = queue.add_task(_video_request(), title="Locked")
    first = queue.QueueManager(max_concurrency=1)
    thread = threading.Thread(target=first.run, daemon=True)
    thread.start()
    try:
        _wait_status(task.id, {"running"})
        second = queue.QueueManager(max_concurrency=1)
        with pytest.raises(MediaError, match="already running"):
            second.start()
        first.pause_running()
        thread.join(timeout=10)
        assert not thread.is_alive()
        assert _wait_status(task.id, {"paused"})
    finally:
        first.stop()


def test_queue_real_downloads_record_history(media_server, tmp_path):
    folder = tmp_path / "queued"
    video_request = requests.make_video_request(
        VIRTUAL_URL, container="mp4", filename="Queued Video", output_dir=folder, embed_metadata=True
    )
    audio_request = requests.make_audio_request(
        VIRTUAL_URL, fmt="mp3", quality="128", filename="Queued Audio", output_dir=folder
    )
    first = queue.add_task(video_request, title="Virtual Test Clip clip")
    second = queue.add_task(audio_request, title="Virtual Test Clip clip")
    manager = queue.QueueManager(max_concurrency=2)
    manager.run()

    assert queue.get_task(first.id).status == "completed"
    assert queue.get_task(second.id).status == "completed"
    files = {Path(path).name for task in queue.list_tasks() for path in task.files}
    assert files == {"Queued Video.mp4", "Queued Audio.mp3"}
    for name in files:
        assert (folder / name).is_file() and (folder / name).stat().st_size > 1000

    entries = history.list_entries()
    assert len(entries) == 2
    by_type = {entry.download_type: entry for entry in entries}
    assert by_type["video"].title == "Virtual Test Clip clip"
    assert by_type["video"].url == VIRTUAL_URL
    assert by_type["video"].status == history.STATUS_COMPLETED
    assert by_type["video"].output_filename == "Queued Video.mp4"
    assert Path(by_type["video"].file_location).is_file()
    assert "MP4" in by_type["video"].format and "metadata" in by_type["video"].format
    assert by_type["audio"].output_filename == "Queued Audio.mp3"
    assert "MP3 128 kbps" in by_type["audio"].format
    assert Path(by_type["audio"].file_location).is_file()
