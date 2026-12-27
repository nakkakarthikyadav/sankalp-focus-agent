"""Small SQLite store for focus sessions and deadlines.

Uses only the Python standard library (`sqlite3`). The database file is
`sankalp.db` in the project folder. It is ignored by git.

Tables:
- focus_sessions: id, task_name, duration_minutes, status, created_at
- deadlines:      id, title, due_info, created_at

`status` is "active" for a running session and "completed" for a done one.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sankalp.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS focus_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_name TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deadlines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    due_info TEXT,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    """Return the local time as a sortable text stamp."""
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def _db():
    """Open the database, create the tables, and close it on exit."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> str:
    """Create the tables if needed and return the database path."""
    with _db():
        pass
    return DB_PATH


def log_focus_session(task_name: str, minutes: int) -> int:
    """Save a new focus session and return its id.

    The session starts with status "active". Call complete_latest_session()
    when the session is done.
    """
    name = (task_name or "").strip() or "Focus session"
    try:
        duration = int(minutes)
    except (TypeError, ValueError):
        raise ValueError("minutes must be a whole number.")
    if duration <= 0:
        raise ValueError("minutes must be more than zero.")

    with _db() as conn:
        cursor = conn.execute(
            "INSERT INTO focus_sessions (task_name, duration_minutes, status, created_at)"
            " VALUES (?, ?, 'active', ?)",
            (name, duration, _now()),
        )
        return cursor.lastrowid


def complete_latest_session() -> bool:
    """Mark the newest active session as completed.

    Returns True if a session was updated, False if no active session exists.
    """
    with _db() as conn:
        row = conn.execute(
            "SELECT id FROM focus_sessions WHERE status = 'active'"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE focus_sessions SET status = 'completed' WHERE id = ?",
            (row["id"],),
        )
        return True


def save_deadline(title: str, due_info: str = "") -> int:
    """Save a deadline and return its id."""
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("title is needed to save a deadline.")

    with _db() as conn:
        cursor = conn.execute(
            "INSERT INTO deadlines (title, due_info, created_at) VALUES (?, ?, ?)",
            (clean_title, (due_info or "").strip(), _now()),
        )
        return cursor.lastrowid


def get_deadlines(limit: int = 5) -> list:
    """Return the newest saved deadlines as dicts with title and due_info."""
    with _db() as conn:
        rows = conn.execute(
            "SELECT title, due_info FROM deadlines ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
    return [{"title": row["title"], "due_info": row["due_info"] or ""} for row in rows]


def get_yesterday_stats() -> dict:
    """Return yesterday's focus minutes and completed sessions."""
    day = (datetime.now() - timedelta(days=1)).date().isoformat()

    with _db() as conn:
        minutes = conn.execute(
            "SELECT COALESCE(SUM(duration_minutes), 0) AS total FROM focus_sessions"
            " WHERE created_at LIKE ?",
            (day + "%",),
        ).fetchone()["total"]
        completed = conn.execute(
            "SELECT COUNT(*) AS total FROM focus_sessions"
            " WHERE status = 'completed' AND created_at LIKE ?",
            (day + "%",),
        ).fetchone()["total"]

    return {"focus_minutes": int(minutes), "sessions_completed": int(completed)}


def get_today_stats() -> dict:
    """Return today's focus totals and the active deadline count.

    - focus_minutes: minutes of all sessions logged today
    - sessions_completed: sessions completed today
    - active_deadlines: saved deadlines (there is no "done" flag yet)
    """
    today = datetime.now().date().isoformat()

    with _db() as conn:
        minutes = conn.execute(
            "SELECT COALESCE(SUM(duration_minutes), 0) AS total FROM focus_sessions"
            " WHERE created_at LIKE ?",
            (today + "%",),
        ).fetchone()["total"]
        completed = conn.execute(
            "SELECT COUNT(*) AS total FROM focus_sessions"
            " WHERE status = 'completed' AND created_at LIKE ?",
            (today + "%",),
        ).fetchone()["total"]
        active = conn.execute(
            "SELECT COUNT(*) AS total FROM deadlines"
        ).fetchone()["total"]

    return {
        "focus_minutes": int(minutes),
        "sessions_completed": int(completed),
        "active_deadlines": int(active),
    }
