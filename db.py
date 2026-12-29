"""Small SQLite store for focus sessions and deadlines.

Uses only the Python standard library (`sqlite3`). The database file is
`sankalp.db` in the project folder. It is ignored by git.

Tables:
- focus_sessions: id, task_name, duration_minutes, status, created_at,
                  distracted_seconds, nudges
- deadlines:      id, title, due_info, created_at
- distractions:   id, session_id, site, created_at

`distractions` holds only the site name and the time, never a window title.

`status` is "active" for a running session and "completed" for a done one.
"""

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sankalp.db")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sheets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner INTEGER NOT NULL,
    title TEXT NOT NULL,
    due TEXT NOT NULL,
    created INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    questions TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS learners (
    owner INTEGER PRIMARY KEY,
    current INTEGER,
    coach TEXT NOT NULL DEFAULT 'Anna'
);
CREATE TABLE IF NOT EXISTS coaching_preferences (
    owner INTEGER PRIMARY KEY,
    strategy TEXT NOT NULL
);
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

CREATE TABLE IF NOT EXISTS distractions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER,
    site TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""

# New columns are added to an old database file without losing data.
SESSION_COLUMNS = (
    ("distracted_seconds", "INTEGER NOT NULL DEFAULT 0"),
    ("sheet_id", "INTEGER"),
    ("requested_at", "INTEGER"),
    ("recovery_seconds", "INTEGER"),
    ("recoveries", "INTEGER NOT NULL DEFAULT 0"),
    ("returns", "INTEGER NOT NULL DEFAULT 0"),
    ("nudges", "INTEGER NOT NULL DEFAULT 0"),
)


def _now() -> str:
    """Return the local time as a sortable text stamp."""
    return datetime.now().isoformat(timespec="seconds")


def _migrate(conn) -> None:
    """Add the session counter columns to an older database file."""
    existing = {row["name"] for row in conn.execute("PRAGMA table_info(focus_sessions)")}
    for name, ddl in SESSION_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE focus_sessions ADD COLUMN {name} {ddl}")


@contextmanager
def _db():
    """Open the database, create the tables, and close it on exit."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(SCHEMA)
        _migrate(conn)
        with conn:
            yield conn
    finally:
        conn.close()


def init_db() -> str:
    """Create the tables if needed and return the database path."""
    with _db():
        pass
    return DB_PATH


def log_focus_session(task_name: str, minutes: int, sheet_id=None) -> int:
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
            "INSERT INTO focus_sessions (task_name, duration_minutes, status, created_at, sheet_id)"
            " VALUES (?, ?, 'active', ?, ?)",
            (name, duration, _now(), sheet_id),
        )
        return cursor.lastrowid


def complete_latest_session() -> bool:
    """Mark the newest active session as completed.

    Returns True if a session was updated, False if no active session exists.
    """
    with _db() as conn:
        row = conn.execute(
            "SELECT id FROM focus_sessions WHERE status = 'active' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "UPDATE focus_sessions SET status = 'completed' WHERE id = ?",
            (row["id"],),
        )
        return True


def complete_session(session_id: int) -> bool:
    """Mark one session as completed. Return True if a row changed."""
    with _db() as conn:
        cursor = conn.execute(
            "UPDATE focus_sessions SET status = 'completed' WHERE id = ?",
            (int(session_id),),
        )
        return cursor.rowcount > 0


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


def log_distraction(session_id: int, site: str) -> int:
    """Save one nudge: the site name and the time. No window title."""
    name = (site or "").strip() or "unknown"
    with _db() as conn:
        cursor = conn.execute(
            "INSERT INTO distractions (session_id, site, created_at) VALUES (?, ?, ?)",
            (int(session_id), name, _now()),
        )
        return cursor.lastrowid


def set_session_stats(session_id: int, distracted_seconds: int, nudges: int) -> None:
    """Write the running distraction totals of a session."""
    with _db() as conn:
        conn.execute(
            "UPDATE focus_sessions SET distracted_seconds = ?, nudges = ? WHERE id = ?",
            (max(0, int(distracted_seconds)), max(0, int(nudges)), int(session_id)),
        )


def get_session_report(session_id: int) -> dict:
    """Return the planned minutes, distracted seconds and nudge count."""
    with _db() as conn:
        row = conn.execute(
            "SELECT task_name, duration_minutes, distracted_seconds, nudges, returns, sheet_id, recovery_seconds, recoveries"
            " FROM focus_sessions WHERE id = ?",
            (int(session_id),),
        ).fetchone()
    if row is None:
        return {
            "task_name": "",
            "planned_minutes": 0,
            "distracted_seconds": 0,
            "nudges": 0,
        }
    return {
        "task_name": row["task_name"],
        "planned_minutes": int(row["duration_minutes"]),
        "distracted_seconds": int(row["distracted_seconds"] or 0),
        "returns": row["returns"],
        "recoveries": row["recoveries"],
        "recovery_seconds": row["recovery_seconds"],
        "sheet_id": row["sheet_id"],
        "nudges": int(row["nudges"] or 0),
    }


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
        active = conn.execute("SELECT COUNT(*) AS total FROM deadlines").fetchone()["total"]

    return {
        "focus_minutes": int(minutes),
        "sessions_completed": int(completed),
        "active_deadlines": int(active),
    }


def record_return(session_id):
    with _db() as con:
        con.execute(
            "UPDATE focus_sessions SET returns=returns+1, requested_at=CAST(strftime('%s','now') AS INTEGER), recovery_seconds=NULL WHERE id=? AND status='active'",
            (session_id,),
        )


def active_timer(sheet_id):
    with _db() as con:
        row = con.execute(
            "SELECT * FROM focus_sessions WHERE status='active' AND sheet_id=? ORDER BY id DESC LIMIT 1",
            (sheet_id,),
        ).fetchone()
    if row:
        end = datetime.fromisoformat(row["created_at"]) + timedelta(minutes=row["duration_minutes"])
        return dict(
            end=int(end.timestamp()),
            nudges=row["nudges"],
            returns=row["returns"],
            recoveries=row["recoveries"],
            pending=row["requested_at"] is not None,
            recovery=row["recovery_seconds"],
        )
    return None


def retire_timers():
    """The job queue is in memory. A restart cannot continue its old timers."""
    with _db() as con:
        con.execute("UPDATE focus_sessions SET status='interrupted' WHERE status='active'")
