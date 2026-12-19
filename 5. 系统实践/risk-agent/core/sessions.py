"""调查会话：会话 + 轮次。

一个会话是一串问答。每轮存问题、答案、轨迹和用量——
多轮上下文靠读最近几轮拼进去，不重放整个对话。

存储沿用 tasks.db 的同一套写法：单文件 SQLite + 线程锁。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DEFAULT = BASE / "data" / "sessions.db"


def _now():
    return datetime.now().isoformat(timespec="seconds")


class SessionStore:
    def __init__(self, path=None):
        self.path = Path(path or DEFAULT)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # SSE 请求在线程里跑，会话可能被并发读写
        self.lock = threading.Lock()
        self._init()

    def _init(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS turns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                trace_json TEXT,
                tokens INTEGER DEFAULT 0,
                ms INTEGER DEFAULT 0,
                evidence_json TEXT,
                model TEXT DEFAULT '',
                created_at TEXT NOT NULL
            );
            """
        )
        self.conn.commit()
        # 老库升级：evidence_json 与 model 都是后加的列
        for statement in (
            "ALTER TABLE turns ADD COLUMN evidence_json TEXT",
            "ALTER TABLE turns ADD COLUMN model TEXT DEFAULT ''",
        ):
            try:
                self.conn.execute(statement)
                self.conn.commit()
            except sqlite3.OperationalError:
                pass

    def create(self, title="新调查"):
        sid = uuid.uuid4().hex[:10]
        stamp = _now()
        with self.lock:
            self.conn.execute(
                "INSERT INTO sessions (id, title, created_at, updated_at) VALUES (?,?,?,?)",
                (sid, title or "新调查", stamp, stamp),
            )
            self.conn.commit()
        return sid

    def list(self):
        rows = self.conn.execute(
            """
            SELECT s.*, COUNT(t.id) AS turn_count
            FROM sessions s LEFT JOIN turns t ON t.session_id = s.id
            GROUP BY s.id ORDER BY s.updated_at DESC
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def get(self, session_id):
        row = self.conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        turns = self.conn.execute(
            "SELECT * FROM turns WHERE session_id = ? ORDER BY id", (session_id,)
        ).fetchall()
        return {**dict(row), "turns": [dict(turn) for turn in turns]}

    def add_turn(self, session_id, question, answer, trace_dict=None, tokens=0, ms=0, evidence=None, model=''):
        """落一轮结果。这是有副作用的写入，失败就让 SSE 报错，不静默吞。"""
        stamp = _now()
        with self.lock:
            self.conn.execute(
                "INSERT INTO turns (session_id, question, answer, trace_json, tokens, ms, evidence_json, model, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                (
                    session_id,
                    question,
                    answer,
                    json.dumps(trace_dict or {}, ensure_ascii=False),
                    int(tokens or 0),
                    int(ms or 0),
                    json.dumps(evidence or {}, ensure_ascii=False),
                    str(model or ""),
                    stamp,
                ),
            )
            self.conn.execute("UPDATE sessions SET updated_at = ? WHERE id = ?", (stamp, session_id))
            self.conn.commit()
        return True

    def rename(self, session_id, title):
        with self.lock:
            self.conn.execute("UPDATE sessions SET title = ? WHERE id = ?", (title, session_id))
            self.conn.commit()

    def close(self):
        self.conn.close()
