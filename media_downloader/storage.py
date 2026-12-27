"""Storage locations and the shared SQLite database for history and the queue.

The database lives in the user data directory (``$XDG_DATA_HOME/media-downloader``
or ``~/.local/share/media-downloader``). Tests can redirect it with
``MEDIA_DOWNLOADER_DATA_DIR``. Settings use the config directory; see ``settings``.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

APP_DIR_NAME = "media-downloader"
DATABASE_FILENAME = "state.db"


def _xdg_dir(env_var: str, override: str, fallback: str) -> Path:
    value = os.environ.get(override, "").strip()
    if value:
        return Path(os.path.expandvars(value)).expanduser()
    base = os.environ.get(env_var, "").strip()
    if base:
        return Path(os.path.expandvars(base)).expanduser() / APP_DIR_NAME
    return Path.home() / fallback / APP_DIR_NAME


def config_dir() -> Path:
    """Directory that holds ``settings.json``."""
    return _xdg_dir("XDG_CONFIG_HOME", "MEDIA_DOWNLOADER_CONFIG_DIR", ".config")


def data_dir() -> Path:
    """Directory that holds the history/queue database."""
    return _xdg_dir("XDG_DATA_HOME", "MEDIA_DOWNLOADER_DATA_DIR", ".local/share")


def database_path() -> Path:
    return data_dir() / DATABASE_FILENAME


_SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    download_date TEXT NOT NULL,
    download_type TEXT NOT NULL,
    format TEXT NOT NULL DEFAULT '',
    output_filename TEXT NOT NULL DEFAULT '',
    file_location TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    error TEXT NOT NULL DEFAULT '',
    request_json TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_history_date ON history(download_date);

CREATE TABLE IF NOT EXISTS queue_tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    kind TEXT NOT NULL,
    format_label TEXT NOT NULL DEFAULT '',
    request_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    control TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    files_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    percent REAL NOT NULL DEFAULT 0,
    speed REAL,
    downloaded INTEGER,
    total INTEGER,
    eta REAL,
    stage TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_queue_status ON queue_tasks(status);
"""


def connect() -> sqlite3.Connection:
    """Open the shared database and make sure the tables exist."""
    path = database_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    except (OSError, sqlite3.Error) as exc:
        from .errors import MediaError

        raise MediaError(f"Could not open the history database '{path}': {exc}") from exc
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=30000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(_SCHEMA)
    except sqlite3.Error as exc:
        conn.close()
        from .errors import MediaError

        raise MediaError(f"Could not prepare the history database: {exc}") from exc
    return conn
