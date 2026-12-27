"""Persistent download history stored in SQLite.

History stores the media title, original URL, date, download type, selected
format, output file name, file location and status. It never stores passwords,
cookies, authentication tokens or request headers: the request description
contains only the user's download choices (see ``requests``).
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import storage
from .errors import MediaError

STATUS_COMPLETED = "completed"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"
STATUS_INTERRUPTED = "interrupted"
STATUS_CANCELLED = "cancelled"
STATUSES = (STATUS_COMPLETED, STATUS_SKIPPED, STATUS_FAILED, STATUS_INTERRUPTED, STATUS_CANCELLED)


@dataclass(frozen=True)
class HistoryEntry:
    id: int
    title: str
    url: str
    download_date: str
    download_type: str
    format: str
    output_filename: str
    file_location: str
    status: str
    error: str
    request_json: str

    @property
    def exists(self) -> bool:
        return bool(self.file_location) and Path(self.file_location).exists()

    def request(self):
        """Rebuild the download request for a retry."""
        from . import requests as requests_module

        if not self.request_json:
            raise MediaError(
                "This history entry does not contain enough information to retry it. "
                "Start the download again from the main menu."
            )
        return requests_module.download_request_from_json(self.request_json)


def _now() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")


def _row_to_entry(row: sqlite3.Row) -> HistoryEntry:
    return HistoryEntry(
        id=int(row["id"]),
        title=row["title"],
        url=row["url"],
        download_date=row["download_date"],
        download_type=row["download_type"],
        format=row["format"],
        output_filename=row["output_filename"],
        file_location=row["file_location"],
        status=row["status"],
        error=row["error"],
        request_json=row["request_json"],
    )


def files_summary(files: list[Path] | list[str]) -> tuple[str, str]:
    """(output filename, file location) for one or more saved files."""
    paths = [Path(item) for item in files]
    if not paths:
        return "", ""
    if len(paths) == 1:
        return paths[0].name, str(paths[0])
    return f"{paths[0].name} (+{len(paths) - 1} more)", str(paths[0].parent)


def record(
    *,
    title: str,
    url: str,
    download_type: str,
    fmt: str = "",
    files: list[Path] | list[str] | None = None,
    status: str = STATUS_COMPLETED,
    error: str = "",
    request_json: str = "",
    download_date: str | None = None,
) -> int:
    """Add one history entry. Returns the new entry ID."""
    filename, location = files_summary(files or [])
    date = download_date or _now()
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        cursor = conn.execute(
            "INSERT INTO history (title, url, download_date, download_type, format, "
            "output_filename, file_location, status, error, request_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                str(title)[:500], str(url)[:2000], date, str(download_type), str(fmt)[:300],
                filename[:500], location[:2000], str(status), str(error)[:2000],
                str(request_json or ""), date,
            ),
        )
        return int(cursor.lastrowid)
    except sqlite3.Error as exc:
        raise MediaError(f"Could not save the history entry: {exc}") from exc
    finally:
        conn.close()


def record_result(request: Any, result: Any, *, title: str | None = None) -> int:
    """Record the result of a download request (used by every download type)."""
    from . import requests as requests_module

    files = list(getattr(result, "files", []) or [])
    skipped = int(getattr(result, "skipped", 0) or 0)
    info = getattr(result, "info", None) or {}
    status = STATUS_COMPLETED if files else (STATUS_SKIPPED if skipped else STATUS_FAILED)
    error = ""
    if status == STATUS_FAILED:
        errors = getattr(result, "errors", None) or []
        error = "; ".join(str(item) for item in errors) or "Nothing was downloaded."
    return record(
        title=title or info.get("title") or request.url,
        url=request.url,
        download_type=request.kind,
        fmt=requests_module.format_summary(request),
        files=files,
        status=status,
        error=error,
        request_json=request.to_json(),
    )


def record_failure(request: Any, *, title: str | None = None, error: str = "") -> int:
    """Record a failed download attempt."""
    from . import requests as requests_module

    return record(
        title=title or request.url,
        url=request.url,
        download_type=request.kind,
        fmt=requests_module.format_summary(request),
        files=[],
        status=STATUS_FAILED,
        error=str(error),
        request_json=request.to_json(),
    )


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_entries(
    *, search: str | None = None, status: str | None = None, limit: int | None = 100
) -> list[HistoryEntry]:
    """History entries, newest first. ``search`` matches title, URL, format and file."""
    query = "SELECT * FROM history"
    clauses: list[str] = []
    params: list[Any] = []
    text = (search or "").strip()
    if text:
        pattern = f"%{_escape_like(text)}%"
        fields = ("title", "url", "format", "output_filename", "file_location", "download_type", "status")
        clauses.append(
            "(" + " OR ".join(f"{field} LIKE ? ESCAPE '\\'" for field in fields) + ")"
        )
        params.extend([pattern] * len(fields))
    if status:
        clauses.append("status = ?")
        params.append(status)
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY id DESC"
    if limit is not None:
        query += " LIMIT ?"
        params.append(int(limit))
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        rows = conn.execute(query, params).fetchall()
        return [_row_to_entry(row) for row in rows]
    except sqlite3.Error as exc:
        raise MediaError(f"Could not read the download history: {exc}") from exc
    finally:
        conn.close()


def get(entry_id: int) -> HistoryEntry | None:
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        row = conn.execute("SELECT * FROM history WHERE id = ?", (int(entry_id),)).fetchone()
        return _row_to_entry(row) if row else None
    except sqlite3.Error as exc:
        raise MediaError(f"Could not read the download history: {exc}") from exc
    finally:
        conn.close()


def failed_entries(limit: int = 100) -> list[HistoryEntry]:
    return list_entries(status=STATUS_FAILED, limit=limit)


def count() -> int:
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        row = conn.execute("SELECT COUNT(*) AS total FROM history").fetchone()
        return int(row["total"]) if row else 0
    finally:
        conn.close()


def clear() -> int:
    """Remove every history entry. Returns how many entries were removed."""
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        cursor = conn.execute("DELETE FROM history")
        return int(cursor.rowcount or 0)
    except sqlite3.Error as exc:
        raise MediaError(f"Could not clear the download history: {exc}") from exc
    finally:
        conn.close()


def delete(entry_id: int) -> bool:
    try:
        conn = storage.connect()
    except MediaError:
        raise
    try:
        cursor = conn.execute("DELETE FROM history WHERE id = ?", (int(entry_id),))
        return bool(cursor.rowcount)
    except sqlite3.Error as exc:
        raise MediaError(f"Could not delete the history entry: {exc}") from exc
    finally:
        conn.close()


def request_title(entry: HistoryEntry) -> str:
    """Title for a retry (the stored title, or the URL when it is empty)."""
    return entry.title or entry.url


def json_pretty(entry: HistoryEntry) -> str:  # pragma: no cover - debugging helper
    return json.dumps(entry.__dict__, indent=2, default=str)
