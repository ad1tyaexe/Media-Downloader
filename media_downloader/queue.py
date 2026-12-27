"""Persistent download queue with a configurable concurrency limit.

Queue tasks are stored in SQLite (``queue_tasks`` table), so ``queue add`` in
one command can be started with ``queue run`` later, and ``queue pause`` or
``queue cancel`` in another terminal can stop a running task.

Pause and cancel are cooperative: the shared download engine calls a control
function during yt-dlp progress and post-processing hooks. A paused task keeps
its partial ``.part`` file; resuming starts the download again with resume
enabled, and yt-dlp continues from the partial file. A paused playlist
continues after the entries that were already saved in its archive.
"""

from __future__ import annotations

import fcntl
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable

from . import history, requests, settings, storage
from .errors import (
    DownloadCancelled,
    DownloadInterrupted,
    DownloadPaused,
    MediaError,
)
from .requests import DownloadRequest

ACTIVE_STATUSES = ("queued", "running", "paused")
TERMINAL_STATUSES = ("completed", "failed", "cancelled")
STATUS_LABELS = {
    "queued": "Queued",
    "running": "Running",
    "paused": "Paused",
    "completed": "Completed",
    "failed": "Failed",
    "cancelled": "Cancelled",
}


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


@dataclass
class QueueTask:
    id: int
    title: str
    url: str
    kind: str
    format_label: str
    request_json: str
    status: str
    control: str
    error: str
    files: list[str]
    created_at: str
    started_at: str | None
    finished_at: str | None
    percent: float
    speed: float | None
    downloaded: int | None
    total: int | None
    eta: float | None
    stage: str

    @property
    def request(self) -> DownloadRequest:
        return requests.download_request_from_json(self.request_json)

    @property
    def status_label(self) -> str:
        return STATUS_LABELS.get(self.status, self.status.title())

    @property
    def active(self) -> bool:
        return self.status in ACTIVE_STATUSES


def _from_row(row: sqlite3.Row) -> QueueTask:
    try:
        files = json.loads(row["files_json"] or "[]")
    except ValueError:
        files = []
    return QueueTask(
        id=int(row["id"]),
        title=row["title"],
        url=row["url"],
        kind=row["kind"],
        format_label=row["format_label"],
        request_json=row["request_json"],
        status=row["status"],
        control=row["control"],
        error=row["error"],
        files=[str(item) for item in files if item],
        created_at=row["created_at"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
        percent=float(row["percent"] or 0.0),
        speed=row["speed"],
        downloaded=row["downloaded"],
        total=row["total"],
        eta=row["eta"],
        stage=row["stage"] or "",
    )


# --------------------------------------------------------------------------
# Queue storage
# --------------------------------------------------------------------------

def list_tasks(status: str | None = None) -> list[QueueTask]:
    """All queue tasks, oldest first (the order they will run in)."""
    query = "SELECT * FROM queue_tasks"
    params: list[Any] = []
    if status:
        query += " WHERE status = ?"
        params.append(status)
    query += " ORDER BY id"
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        return [_from_row(row) for row in conn.execute(query, params).fetchall()]
    except sqlite3.Error as exc:
        raise MediaError(f"Could not read the download queue: {exc}") from exc
    finally:
        conn.close()


def get_task(task_id: int) -> QueueTask:
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        row = conn.execute("SELECT * FROM queue_tasks WHERE id = ?", (int(task_id),)).fetchone()
    except sqlite3.Error as exc:
        raise MediaError(f"Could not read the download queue: {exc}") from exc
    finally:
        conn.close()
    if row is None:
        raise MediaError(f"Queue task {task_id} does not exist.")
    return _from_row(row)


def add_task(request: DownloadRequest, title: str | None = None) -> QueueTask:
    """Add one validated download request to the queue."""
    request = requests.ensure_request(request)
    label = requests.format_summary(request)
    title = (title or "").strip() or request.url
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        conn.execute("BEGIN IMMEDIATE")
        duplicate = conn.execute(
            "SELECT id FROM queue_tasks WHERE url = ? AND kind = ? AND status IN ('queued', 'running', 'paused') LIMIT 1",
            (request.url, request.kind),
        ).fetchone()
        if duplicate is not None:
            conn.execute("ROLLBACK")
            raise MediaError(
                f"There is already a {request.kind} task for this link in the queue "
                f"(task {duplicate['id']}). Wait for it, or cancel or remove it first."
            )
        cursor = conn.execute(
            "INSERT INTO queue_tasks (title, url, kind, format_label, request_json, status, stage, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'queued', 'Waiting', ?)",
            (title[:500], request.url[:2000], request.kind, label[:300], request.to_json(), _now()),
        )
        task_id = int(cursor.lastrowid)
        conn.execute("COMMIT")
    except MediaError:
        raise
    except sqlite3.Error as exc:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise MediaError(f"Could not add the task to the queue: {exc}") from exc
    finally:
        conn.close()
    return get_task(task_id)


def _update(task_id: int, **fields: Any) -> None:
    if not fields:
        return
    columns = ", ".join(f"{name} = ?" for name in fields)
    values = list(fields.values()) + [int(task_id)]
    try:
        conn = storage.connect()
    except MediaError:
        return
    try:
        conn.execute(f"UPDATE queue_tasks SET {columns} WHERE id = ?", values)
    except sqlite3.Error:
        pass
    finally:
        conn.close()


def _read_control(task_id: int) -> str:
    try:
        conn = storage.connect()
    except MediaError:
        return ""
    try:
        row = conn.execute("SELECT control FROM queue_tasks WHERE id = ?", (int(task_id),)).fetchone()
        return row["control"] if row else ""
    except sqlite3.Error:
        return ""
    finally:
        conn.close()


def _record_interrupted(task: QueueTask, status: str, message: str) -> None:
    """Write a history entry for a paused, cancelled or unexpectedly failed task."""
    try:
        request = task.request
        history.record(
            title=task.title,
            url=task.url,
            download_type=task.kind,
            fmt=task.format_label,
            files=[],
            status=status,
            error=message,
            request_json=request.to_json(),
        )
    except MediaError:
        pass


def pause_task(task_id: int) -> QueueTask:
    """Pause a queued or running task. A running download keeps its partial file."""
    task = get_task(task_id)
    if task.status == "paused":
        raise MediaError(f"Task {task_id} is already paused.")
    if task.status == "queued":
        _update(task_id, status="paused", control="", stage="Paused", finished_at=None)
    elif task.status == "running":
        _update(task_id, control="pause")
    else:
        raise MediaError(f"Task {task_id} cannot be paused: it is {task.status_label.lower()}.")
    return get_task(task_id)


def resume_task(task_id: int) -> QueueTask:
    """Put a paused task back in the queue. Run the queue to continue it."""
    task = get_task(task_id)
    if task.status != "paused":
        raise MediaError(f"Task {task_id} is not paused (it is {task.status_label.lower()}).")
    _update(
        task_id, status="queued", control="", error="", stage="Waiting",
        percent=0.0, speed=None, downloaded=None, total=None, eta=None,
        started_at=None, finished_at=None,
    )
    return get_task(task_id)


def retry_task(task_id: int) -> QueueTask:
    """Retry a failed or cancelled task."""
    task = get_task(task_id)
    if task.status not in ("failed", "cancelled"):
        raise MediaError(
            f"Only failed or cancelled tasks can be retried (task {task_id} is {task.status_label.lower()})."
        )
    _update(
        task_id, status="queued", control="", error="", files_json="[]", stage="Waiting",
        percent=0.0, speed=None, downloaded=None, total=None, eta=None,
        started_at=None, finished_at=None,
    )
    return get_task(task_id)


def cancel_task(task_id: int) -> QueueTask:
    """Cancel a queued, paused or running task."""
    task = get_task(task_id)
    if task.status in ("queued", "paused"):
        _update(task_id, status="cancelled", control="", stage="Cancelled", finished_at=_now())
        _record_interrupted(task, history.STATUS_CANCELLED, "Cancelled by the user.")
        return get_task(task_id)
    if task.status == "running":
        _update(task_id, control="cancel")
        return get_task(task_id)
    raise MediaError(f"Task {task_id} cannot be cancelled: it is {task.status_label.lower()}.")


def remove_task(task_id: int) -> None:
    """Remove a task from the queue. Running tasks must be cancelled first."""
    task = get_task(task_id)
    if task.status == "running":
        raise MediaError(f"Task {task_id} is running. Cancel it first, then remove it.")
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        conn.execute("DELETE FROM queue_tasks WHERE id = ?", (int(task_id),))
    except sqlite3.Error as exc:
        raise MediaError(f"Could not remove queue task {task_id}: {exc}") from exc
    finally:
        conn.close()


def clear_finished() -> int:
    """Remove completed, failed and cancelled tasks. Returns the number removed."""
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        cursor = conn.execute("DELETE FROM queue_tasks WHERE status IN ('completed', 'failed', 'cancelled')")
        return int(cursor.rowcount or 0)
    except sqlite3.Error as exc:
        raise MediaError(f"Could not clear finished queue tasks: {exc}") from exc
    finally:
        conn.close()


def has_pending(ids: Iterable[int] | None = None) -> bool:
    """True when a queued or running task exists (optionally only for these IDs)."""
    query = "SELECT COUNT(*) AS total FROM queue_tasks WHERE status IN ('queued', 'running')"
    params: list[Any] = []
    if ids is not None:
        chosen = [int(item) for item in ids]
        if not chosen:
            return False
        query += " AND id IN (" + ",".join("?" for _ in chosen) + ")"
        params.extend(chosen)
    try:
        conn = storage.connect()
    except MediaError:
        return False
    try:
        row = conn.execute(query, params).fetchone()
        return bool(row and int(row["total"]) > 0)
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def queue_overall(task_list: list[QueueTask] | None = None) -> dict[str, Any]:
    """Summary counts and the overall progress percentage of the queue."""
    tasks = list_tasks() if task_list is None else list(task_list)
    counts = {status: 0 for status in (*ACTIVE_STATUSES, *TERMINAL_STATUSES)}
    for task in tasks:
        counts[task.status] = counts.get(task.status, 0) + 1
    total = len(tasks)
    if total:
        progress = 0.0
        for task in tasks:
            if task.status == "completed":
                progress += 100.0
            elif task.status in ("failed", "cancelled"):
                progress += max(0.0, min(100.0, task.percent))
            else:
                progress += max(0.0, min(100.0, task.percent))
        percent = round(progress / total, 1)
    else:
        percent = 0.0
    return {
        "total": total,
        **counts,
        "done": counts["completed"] + counts["failed"] + counts["cancelled"],
        "pending": counts["queued"] + counts["running"],
        "percent": percent,
    }


def _valid_concurrency(value: Any) -> int:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        raise MediaError(
            f"'{value}' is not a number for the concurrency limit. "
            f"Use {settings.MIN_CONCURRENCY} to {settings.MAX_CONCURRENCY}."
        ) from None
    if not settings.MIN_CONCURRENCY <= number <= settings.MAX_CONCURRENCY:
        raise MediaError(
            f"The concurrency limit must be from {settings.MIN_CONCURRENCY} to {settings.MAX_CONCURRENCY}. "
            "Unlimited simultaneous downloads are not allowed."
        )
    return number


def set_concurrency(value: Any, *, save: bool = True) -> int:
    """Validate and save the maximum number of simultaneous downloads."""
    number = _valid_concurrency(value)
    if save:
        settings.set_value("max_concurrent_downloads", number)
    return number


# --------------------------------------------------------------------------
# Queue runner
# --------------------------------------------------------------------------

class QueueManager:
    """Runs queued tasks in worker threads with a concurrency limit."""

    def __init__(self, max_concurrency: int | None = None) -> None:
        value = settings.get("max_concurrent_downloads") if max_concurrency is None else max_concurrency
        self._max_concurrency = _valid_concurrency(value)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = False
        self._target = 0
        self._allowed: set[int] | None = None
        self._workers: dict[int, threading.Thread] = {}
        self._running = False
        self._overrides: dict[int, str] = {}
        self._lock_file: Any = None

    # -- settings ---------------------------------------------------------
    @property
    def max_concurrency(self) -> int:
        return self._max_concurrency

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._running

    def set_max_concurrency(self, value: Any) -> int:
        number = _valid_concurrency(value)
        with self._lock:
            self._max_concurrency = number
            if self._running:
                self._target = number
                self._spawn_missing_workers()
                self._wake.set()
        return number

    def sync_from_settings(self) -> None:
        """Pick up the saved concurrency limit when the queue is not running."""
        with self._lock:
            if not self._running:
                self._max_concurrency = _valid_concurrency(settings.get("max_concurrent_downloads"))

    # -- process lock -----------------------------------------------------
    def _acquire_process_lock(self) -> None:
        if self._lock_file is not None:
            return
        path = storage.data_dir() / "queue.lock"
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = open(path, "a+")
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            try:
                handle.close()  # type: ignore[possibly-undefined]
            except Exception:
                pass
            raise MediaError(
                "Another download queue is already running (maybe in another terminal). "
                "Wait for it to finish, or pause or cancel its tasks first."
            ) from None
        self._lock_file = handle
        # We hold the only runner lock: tasks left in 'running' are from an interrupted run.
        try:
            conn = storage.connect()
            try:
                conn.execute(
                    "UPDATE queue_tasks SET status = 'paused', control = '', stage = 'Paused' "
                    "WHERE status = 'running'"
                )
            finally:
                conn.close()
        except MediaError:
            pass

    def _release_process_lock(self) -> None:
        handle = self._lock_file
        self._lock_file = None
        if handle is not None:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                handle.close()
            except OSError:
                pass

    # -- worker management ------------------------------------------------
    def _spawn_missing_workers(self) -> None:
        for index in range(self._target):
            thread = self._workers.get(index)
            if thread is None or not thread.is_alive():
                thread = threading.Thread(
                    target=self._worker_loop, args=(index,), daemon=True, name=f"md-queue-{index}"
                )
                self._workers[index] = thread
                thread.start()

    def start(self, ids: Iterable[int] | None = None) -> None:
        """Start worker threads. They pick up queued tasks and run in the background."""
        self._acquire_process_lock()
        with self._lock:
            selected = sorted({int(item) for item in ids}) if ids is not None else None
            if self._running:
                if selected is not None:
                    self._allowed = set(selected) if self._allowed is None else (self._allowed & set(selected))
                self._wake.set()
                return
            self._stop = False
            self._running = True
            self._target = self._max_concurrency
            self._allowed = set(selected) if selected is not None else None
            self._workers = {i: t for i, t in self._workers.items() if t.is_alive()}
            self._spawn_missing_workers()
            self._wake.set()

    def stop(self, timeout: float = 15.0) -> None:
        """Ask workers to finish. Running tasks are not interrupted by this method."""
        with self._lock:
            self._stop = True
            self._target = 0
            workers = list(self._workers.values())
            self._wake.set()
        for thread in workers:
            thread.join(timeout=timeout)
        with self._lock:
            self._workers = {i: t for i, t in self._workers.items() if t.is_alive()}
            self._running = any(t.is_alive() for t in self._workers.values())
        if not self._running:
            self._release_process_lock()

    def pause_running(self) -> int:
        """Pause every running task (the partial files are kept)."""
        paused = 0
        for task in list_tasks("running"):
            self._overrides[task.id] = "pause"
            _update(task.id, control="pause")
            paused += 1
        self._wake.set()
        return paused

    def shutdown(self) -> None:
        """Stop the worker threads; running tasks are paused so they can resume later."""
        if not self.is_running and self._lock_file is None:
            return
        self.pause_running()
        self.stop()
        # Any task still marked running (worker slow to stop) becomes paused.
        for task in list_tasks("running"):
            _update(task.id, status="paused", control="", stage="Paused")
        self._overrides.clear()

    def wait(self, ids: Iterable[int] | None = None, stop_when: Any = None, poll: float = 0.1) -> None:
        """Block until the selected tasks are no longer queued or running."""
        selected = list(ids) if ids is not None else None
        while has_pending(selected):
            if self._stop:
                return
            if stop_when is not None and stop_when():
                return
            time.sleep(poll)

    def run(self, ids: Iterable[int] | None = None) -> None:
        """Run queued tasks until every selected task is finished, paused or cancelled."""
        selected = list(ids) if ids is not None else None
        self.start(selected)
        try:
            self.wait(selected)
        finally:
            self.stop()

    # -- task execution ---------------------------------------------------
    def _claim_next(self, allowed: set[int] | None) -> QueueTask | None:
        try:
            conn = storage.connect()
        except MediaError:
            return None
        try:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT id FROM queue_tasks WHERE status = 'queued' AND control = '' ORDER BY id"
            ).fetchall()
            chosen = next(
                (int(row["id"]) for row in rows if allowed is None or int(row["id"]) in allowed),
                None,
            )
            if chosen is None:
                conn.execute("COMMIT")
                return None
            conn.execute(
                "UPDATE queue_tasks SET status = 'running', control = '', started_at = ?, "
                "finished_at = NULL, error = '', percent = 0, speed = NULL, downloaded = NULL, "
                "total = NULL, eta = NULL, stage = 'Starting' WHERE id = ? AND status = 'queued'",
                (_now(), chosen),
            )
            conn.execute("COMMIT")
        except sqlite3.Error:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            return None
        finally:
            conn.close()
        try:
            return get_task(chosen)
        except MediaError:
            return None

    def _control_for(self, task_id: int):
        last_check = {"time": 0.0, "flag": ""}

        def control() -> None:
            flag = self._overrides.get(task_id)
            if not flag:
                now = time.monotonic()
                if now - last_check["time"] >= 0.15:
                    last_check["time"] = now
                    last_check["flag"] = _read_control(task_id)
                flag = last_check["flag"]
            if flag == "cancel":
                raise DownloadCancelled()
            if flag == "pause":
                raise DownloadPaused()

        return control

    def _run_task(self, task: QueueTask) -> None:
        task_id = task.id
        state: dict[str, Any] = {
            "percent": 0.0, "speed": None, "downloaded": None, "total": None, "eta": None,
            "stage": "Starting", "last_db": 0.0,
        }

        def flush(force: bool = False) -> None:
            now = time.monotonic()
            if not force and now - state["last_db"] < 0.3:
                return
            state["last_db"] = now
            _update(
                task_id,
                percent=round(float(state["percent"] or 0.0), 1),
                speed=state["speed"],
                downloaded=state["downloaded"],
                total=state["total"],
                eta=state["eta"],
                stage=str(state["stage"]),
            )

        def monitor(event: dict[str, Any]) -> None:
            kind = event.get("event")
            if kind == "progress":
                if event.get("percent") is not None:
                    state["percent"] = event["percent"]
                state["speed"] = event.get("speed")
                state["downloaded"] = event.get("downloaded")
                state["total"] = event.get("total")
                state["eta"] = event.get("eta")
                index, count = event.get("index"), event.get("count")
                if event.get("status") == "finished":
                    state["stage"] = "Download finished, processing"
                elif index and count:
                    state["stage"] = f"Downloading {index}/{count}"
                else:
                    state["stage"] = "Downloading"
                flush()
            elif kind == "stage":
                if event.get("status") == "started":
                    state["stage"] = str(event.get("stage") or "Processing")
                    flush(force=True)
                elif event.get("status") == "finished":
                    state["stage"] = "Processing finished"
                    flush()
            elif kind == "entry_done":
                index, count = event.get("index"), event.get("count")
                state["stage"] = f"Saved {index}/{count}" if index and count else "Saved item"
                flush(force=True)

        control = self._control_for(task_id)
        status = "failed"
        error = ""
        files: list[str] = []
        title = task.title
        skipped = 0

        try:
            request = task.request
            result = requests.execute(request, console=None, monitor=monitor, control=control)
        except DownloadCancelled:
            status = "cancelled"
            error = "Cancelled by the user."
        except DownloadPaused:
            if self._overrides.get(task_id) == "cancel" or _read_control(task_id) == "cancel":
                status = "cancelled"
                error = "Cancelled by the user."
            else:
                status = "paused"
        except DownloadInterrupted:  # pragma: no cover - defensive
            status = "paused"
        except MediaError as exc:
            status = "failed"
            error = str(exc)
        except Exception as exc:  # a worker thread must never die
            status = "failed"
            error = f"Unexpected error: {exc}"
            _record_interrupted(task, history.STATUS_FAILED, error)
        else:
            status = "completed"
            files = [str(path) for path in result.files]
            skipped = int(result.skipped or 0)
            title = str(result.info.get("title") or title)
        finally:
            self._overrides.pop(task_id, None)
            self._update_finished(task, status, error, files, title, skipped, state)

    def _update_finished(
        self, task: QueueTask, status: str, error: str, files: list[str], title: str,
        skipped: int, state: dict[str, Any],
    ) -> None:
        now = _now()
        if status == "completed":
            if files:
                stage = "Completed"
                percent = 100.0
            elif skipped:
                stage = f"Already downloaded ({skipped})" if skipped != 1 else "Already downloaded"
                percent = 100.0
            else:
                stage = "Completed"
                percent = 100.0
            _update(
                task.id, status="completed", control="", error="", files_json=json.dumps(files),
                title=title[:500], percent=percent, speed=None, eta=0.0, stage=stage,
                finished_at=now, started_at=task.started_at or now,
            )
        elif status == "failed":
            message = error or "The download failed."
            _update(
                task.id, status="failed", control="", error=message, stage="Failed",
                finished_at=now, speed=None, eta=None, started_at=task.started_at or now,
            )
            # requests.execute already recorded MediaError failures; record other cases once.
            if error.startswith("Unexpected error"):
                pass  # recorded above
            elif not _history_has_failure(task):
                _record_interrupted(task, history.STATUS_FAILED, message)
        elif status == "cancelled":
            _update(
                task.id, status="cancelled", control="", error=error, stage="Cancelled",
                speed=None, eta=None, finished_at=now,
            )
            _record_interrupted(task, history.STATUS_CANCELLED, error or "Cancelled by the user.")
        else:  # paused
            _update(
                task.id, status="paused", control="", stage="Paused", speed=None, eta=None,
                finished_at=None,
            )
            _record_interrupted(task, history.STATUS_INTERRUPTED, "Paused by the user. Resume the task to continue.")

    def _leave(self, index: int) -> None:
        """Remove this worker. The last worker releases the run lock."""
        with self._lock:
            self._workers.pop(index, None)
            if not any(thread.is_alive() for thread in self._workers.values()):
                self._running = False
                self._stop = True
                self._release_process_lock()

    def _worker_loop(self, index: int) -> None:
        while True:
            with self._lock:
                if self._stop or index >= self._target:
                    self._leave(index)
                    return
                allowed = self._allowed
            task = self._claim_next(allowed)
            if task is None:
                if not has_pending(allowed):
                    self._leave(index)
                    return
                with self._lock:
                    if self._stop or index >= self._target:
                        self._leave(index)
                        return
                self._wake.wait(0.12)
                self._wake.clear()
                continue
            self._run_task(task)


def _history_has_failure(task: QueueTask) -> bool:
    """True when the latest history entry for this request is already a failure."""
    try:
        entries = history.list_entries(limit=5, status=history.STATUS_FAILED)
    except MediaError:
        return False
    return any(entry.url == task.url and entry.request_json == task.request_json for entry in entries)


_manager: QueueManager | None = None
_manager_lock = threading.Lock()


def get_manager() -> QueueManager:
    """The shared in-process queue manager (used by the interactive dashboard)."""
    global _manager
    with _manager_lock:
        if _manager is None:
            _manager = QueueManager()
        else:
            _manager.sync_from_settings()
        return _manager


def reset_manager() -> None:
    """Stop and drop the shared manager (used when the dashboard exits or in tests)."""
    global _manager
    with _manager_lock:
        manager = _manager
        _manager = None
    if manager is not None:
        manager.shutdown()
