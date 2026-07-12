"""SQLite 数据访问层。"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .config import DEFAULT_SETTINGS


class Database:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        return connection

    @contextmanager
    def transaction(self):
        with self._lock, self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()

    def _initialize(self):
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runtime_state (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id TEXT PRIMARY KEY, number TEXT NOT NULL, raw_content TEXT NOT NULL,
                    content TEXT NOT NULL, raw_date TEXT NOT NULL, local_date TEXT NOT NULL,
                    timezone_raw TEXT NOT NULL DEFAULT '', tag TEXT NOT NULL DEFAULT '',
                    kind TEXT NOT NULL DEFAULT 'received', status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, mail_sent_at TEXT,
                    last_error TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_messages_status ON messages(status);
                CREATE INDEX IF NOT EXISTS idx_messages_date ON messages(local_date DESC);
                CREATE TABLE IF NOT EXISTS mail_attempts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, message_id TEXT NOT NULL,
                    attempted_at TEXT NOT NULL, success INTEGER NOT NULL, error TEXT NOT NULL,
                    manual INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY(message_id) REFERENCES messages(id)
                );
                CREATE TABLE IF NOT EXISTS outbound_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_token TEXT NOT NULL UNIQUE,
                    recipient TEXT NOT NULL,
                    content TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    device_result TEXT NOT NULL DEFAULT '',
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    sent_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_outbound_status
                    ON outbound_messages(status, created_at);
            """)
            for key, value in DEFAULT_SETTINGS.items():
                db.execute("INSERT OR IGNORE INTO settings(key,value) VALUES(?,?)", (key, value))
            now = datetime.now().isoformat(timespec="seconds")
            db.execute(
                """UPDATE outbound_messages
                   SET status='failed',last_error='服务重启，发送结果未知，禁止自动重试',updated_at=?
                   WHERE status='sending'""",
                (now,),
            )
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def set_state(self, key: str, value) -> None:
        if not isinstance(value, str):
            value = json.dumps(value, ensure_ascii=False)
        with self.connect() as db:
            db.execute(
                "INSERT INTO runtime_state(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    def get_state(self, key: str, default=None):
        with self.connect() as db:
            row = db.execute("SELECT value FROM runtime_state WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def all_state(self) -> dict:
        with self.connect() as db:
            rows = db.execute("SELECT key,value FROM runtime_state").fetchall()
        result = {}
        for row in rows:
            value = row["value"]
            if value.startswith(("{", "[")):
                try:
                    value = json.loads(value)
                except json.JSONDecodeError:
                    pass
            result[row["key"]] = value
        return result

    def save_settings(self, values: dict[str, str]) -> None:
        with self.transaction() as db:
            for key, value in values.items():
                db.execute(
                    "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, str(value)),
                )

    def get_settings(self, include_secret=False) -> dict[str, str]:
        with self.connect() as db:
            result = {r["key"]: r["value"] for r in db.execute("SELECT key,value FROM settings")}
        if not include_secret:
            result.pop("smtp_secret", None)
            result.pop("device_password", None)
        return result

    def save_mail_settings(self, values: dict[str, str]) -> None:
        safe = {k: v for k, v in values.items() if k != "smtp_secret" or str(v).strip()}
        self.save_settings(safe)

    def save_device_password(self, password: str) -> None:
        if password.strip():
            self.save_settings({"device_password": password})

    def get_mail_settings(self, include_secret=False) -> dict:
        settings = self.get_settings(include_secret=True)
        keys = ("smtp_provider", "smtp_host", "smtp_port", "smtp_ssl", "sender", "recipient", "subject_prefix")
        result = {key: settings.get(key, "") for key in keys}
        if include_secret:
            result["smtp_secret"] = settings.get("smtp_secret", "")
        else:
            result["secret_configured"] = bool(settings.get("smtp_secret"))
        return result

    @staticmethod
    def _insert_message(db, sms: dict, status: str):
        now = datetime.now().isoformat(timespec="seconds")
        db.execute(
            """
            INSERT OR IGNORE INTO messages
            (id,number,raw_content,content,raw_date,local_date,timezone_raw,tag,kind,status,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """,
            (
                sms["id"],
                sms.get("number", ""),
                sms.get("raw_content", ""),
                sms.get("content", ""),
                sms.get("raw_date", ""),
                sms.get("local_date", ""),
                sms.get("timezone_raw", ""),
                sms.get("tag", ""),
                sms.get("kind", "received"),
                status,
                now,
                now,
            ),
        )

    def import_baseline(self, messages: list[dict]):
        with self.transaction() as db:
            for sms in messages:
                self._insert_message(db, sms, "historical")
            db.execute(
                "INSERT INTO runtime_state(key,value) VALUES('baseline_complete','1') "
                "ON CONFLICT(key) DO UPDATE SET value='1'"
            )

    def import_new(self, messages: list[dict]):
        with self.transaction() as db:
            before = db.total_changes
            for sms in messages:
                status = "pending" if sms.get("kind") == "received" else sms.get("kind", "unknown")
                self._insert_message(db, sms, status)
            return db.total_changes - before

    def get_message(self, sms_id: str):
        with self.connect() as db:
            row = db.execute("SELECT * FROM messages WHERE id=?", (sms_id,)).fetchone()
        return dict(row) if row else None

    def pending_messages(self, limit=100):
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM messages WHERE status IN ('pending','failed') ORDER BY created_at LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_sent(self, sms_id: str, manual=False):
        now = datetime.now().isoformat(timespec="seconds")
        status = "manual_forwarded" if manual else "forwarded"
        with self.transaction() as db:
            db.execute(
                "UPDATE messages SET status=?,mail_sent_at=?,last_error='',updated_at=? WHERE id=?",
                (status, now, now, sms_id),
            )
            db.execute(
                "INSERT INTO mail_attempts(message_id,attempted_at,success,error,manual) VALUES(?,?,1,'',?)",
                (sms_id, now, int(manual)),
            )

    def mark_failed(self, sms_id: str, error: str, manual=False):
        now = datetime.now().isoformat(timespec="seconds")
        with self.transaction() as db:
            db.execute(
                "UPDATE messages SET status='failed',attempts=attempts+1,last_error=?,updated_at=? WHERE id=?",
                (error, now, sms_id),
            )
            db.execute(
                "INSERT INTO mail_attempts(message_id,attempted_at,success,error,manual) VALUES(?,?,0,?,?)",
                (sms_id, now, error, int(manual)),
            )

    def queue_message(self, sms_id: str):
        with self.connect() as db:
            db.execute("UPDATE messages SET status='pending',last_error='' WHERE id=?", (sms_id,))

    def list_messages(self, query="", page=1, per_page=25):
        pattern = f"%{query}%"
        where = "WHERE number LIKE ? OR content LIKE ?" if query else ""
        args = [pattern, pattern] if query else []
        with self.connect() as db:
            total = db.execute(f"SELECT count(*) n FROM messages {where}", args).fetchone()["n"]
            rows = db.execute(
                f"SELECT * FROM messages {where} ORDER BY local_date DESC,id DESC LIMIT ? OFFSET ?",
                [*args, per_page, (page - 1) * per_page],
            ).fetchall()
        return [dict(row) for row in rows], total

    def stats(self):
        with self.connect() as db:
            rows = db.execute("SELECT status,count(*) n FROM messages GROUP BY status").fetchall()
        counts = {row["status"]: row["n"] for row in rows}
        return {
            "total": sum(counts.values()),
            "historical": counts.get("historical", 0),
            "forwarded": counts.get("forwarded", 0) + counts.get("manual_forwarded", 0),
            "failed": counts.get("failed", 0),
            "pending": counts.get("pending", 0),
        }

    def create_outbound(self, request_token: str, recipient: str, content: str) -> int:
        now = datetime.now().isoformat(timespec="seconds")
        with self.transaction() as db:
            db.execute(
                """INSERT OR IGNORE INTO outbound_messages
                   (request_token,recipient,content,status,created_at,updated_at)
                   VALUES(?,?,?,'pending',?,?)""",
                (request_token, recipient, content, now, now),
            )
            row = db.execute(
                "SELECT id FROM outbound_messages WHERE request_token=?",
                (request_token,),
            ).fetchone()
            return int(row["id"])

    def claim_outbound(self):
        now = datetime.now().isoformat(timespec="seconds")
        with self.transaction() as db:
            row = db.execute("SELECT * FROM outbound_messages WHERE status='pending' ORDER BY id LIMIT 1").fetchone()
            if not row:
                return None
            db.execute(
                "UPDATE outbound_messages SET status='sending',attempts=attempts+1,updated_at=? "
                "WHERE id=? AND status='pending'",
                (now, row["id"]),
            )
            claimed = db.execute("SELECT * FROM outbound_messages WHERE id=?", (row["id"],)).fetchone()
            return dict(claimed)

    def mark_outbound_sent(self, task_id: int, device_result: str):
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as db:
            db.execute(
                """UPDATE outbound_messages SET status='sent',device_result=?,last_error='',
                   sent_at=?,updated_at=? WHERE id=? AND status='sending'""",
                (device_result, now, now, task_id),
            )

    def mark_outbound_failed(self, task_id: int, error: str):
        now = datetime.now().isoformat(timespec="seconds")
        with self.connect() as db:
            db.execute(
                """UPDATE outbound_messages SET status='failed',last_error=?,updated_at=?
                   WHERE id=? AND status='sending'""",
                (error, now, task_id),
            )

    def get_outbound(self, task_id: int):
        with self.connect() as db:
            row = db.execute("SELECT * FROM outbound_messages WHERE id=?", (task_id,)).fetchone()
        return dict(row) if row else None

    def list_outbound(self, limit=50):
        with self.connect() as db:
            rows = db.execute("SELECT * FROM outbound_messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def outbound_attempts_last_minute(self) -> int:
        from datetime import timedelta

        cutoff = (datetime.now() - timedelta(seconds=60)).isoformat(timespec="seconds")
        with self.connect() as db:
            row = db.execute(
                """SELECT count(*) count FROM outbound_messages
                   WHERE attempts > 0 AND updated_at >= ?""",
                (cutoff,),
            ).fetchone()
        return int(row["count"])
