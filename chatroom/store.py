import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY, created_at TEXT NOT NULL, ended_at TEXT,
                topic TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
                tone TEXT NOT NULL, tone_warning TEXT, agents TEXT NOT NULL, error TEXT
            );
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL REFERENCES sessions(id),
                agent_id TEXT NOT NULL, speaker TEXT NOT NULL,
                content TEXT NOT NULL, created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS messages_session ON messages(session_id, id);
        """)
        with self.db:
            self.db.execute(
                "UPDATE sessions SET status='interrupted', ended_at=? "
                "WHERE status IN ('draft', 'running', 'paused')", (now(),)
            )

    def create(self, tone: str, warning: str | None, agents: list[dict]) -> dict:
        sid = uuid.uuid4().hex
        with self.db:
            self.db.execute(
                "INSERT INTO sessions VALUES (?, ?, NULL, '', '', 'draft', ?, ?, ?, NULL)",
                (sid, now(), tone, warning, json.dumps(agents)),
            )
        return self.get(sid)

    def get(self, sid: str) -> dict:
        row = self.db.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()
        if row is None:
            raise KeyError(sid)
        session = dict(row)
        session["agents"] = json.loads(session["agents"])
        return session

    def update(self, sid: str, **fields):
        allowed = {"topic", "tone", "model", "status", "agents", "error", "ended_at"}
        if not fields.keys() <= allowed:
            raise ValueError("Unknown session field")
        if "agents" in fields:
            fields["agents"] = json.dumps(fields["agents"])
        assignments = ", ".join(f"{key}=?" for key in fields)
        with self.db:
            self.db.execute(f"UPDATE sessions SET {assignments} WHERE id=?", (*fields.values(), sid))

    def sessions(self) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            "SELECT id, created_at, ended_at, topic, model, status FROM sessions ORDER BY rowid DESC"
        )]

    def messages(self, sid: str, after: int = 0) -> list[dict]:
        return [dict(row) for row in self.db.execute(
            "SELECT * FROM messages WHERE session_id=? AND id>? ORDER BY id", (sid, after)
        )]

    def recent(self, sid: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT * FROM messages WHERE session_id=? ORDER BY id DESC LIMIT 30", (sid,)
        ).fetchall()
        return [dict(row) for row in reversed(rows)]

    def add_message(self, sid: str, agent: dict, content: str):
        with self.db:
            self.db.execute(
                "INSERT INTO messages (session_id, agent_id, speaker, content, created_at) VALUES (?, ?, ?, ?, ?)",
                (sid, agent["id"], agent["name"], content, now()),
            )

    def close(self):
        self.db.close()
