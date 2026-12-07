"""任务与检查点。

一场调查可能跑几十秒、调十几次工具。进程随时可能被终止——不是异常，是 kill -9。
所以每一步的结果都得落盘，恢复时从最后一个检查点继续。

两条规则：

1. **检查点幂等**。同一个键写两次只留第一次，所以重放不会产生两条结果。
   键由「任务 + 步骤 + 工具 + 参数哈希」组成，参数变了就是新键。
2. **事实提交只有一次**。调查结论、候选事实这类有副作用的写入，
   靠 `committed` 先查后写，不靠重试去兜。

只读工具调用可以重试；已经提交的业务结果不重复落库。
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DEFAULT = BASE / "data" / "tasks.db"


def _now():
    return datetime.now().isoformat(timespec="seconds")


def make_key(tool, arguments):
    """工具调用键。参数顺序无关，用排序后的 JSON 算哈希。"""
    raw = json.dumps(arguments, ensure_ascii=False, sort_keys=True)
    return f"{tool}:{hashlib.sha1(raw.encode('utf-8')).hexdigest()[:12]}"


class TaskStore:
    def __init__(self, path=None):
        self.path = Path(path or DEFAULT)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        # 工具是并行跑的，多个线程会同时查检查点。SQLite 连接不支持并发访问，
        # 不加锁会直接 InterfaceError: bad parameter or other API misuse。
        self.lock = threading.Lock()
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init()

    def _init(self):
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                question TEXT NOT NULL,
                data_path TEXT,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                answer TEXT
            );
            CREATE TABLE IF NOT EXISTS checkpoints (
                task_id TEXT NOT NULL,
                step_key TEXT NOT NULL,
                tool TEXT NOT NULL,
                payload TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (task_id, step_key)
            );
            CREATE TABLE IF NOT EXISTS reports (
                task_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                markdown TEXT NOT NULL,
                created_at TEXT NOT NULL,
                PRIMARY KEY (task_id, version)
            );
            """
        )
        self.conn.commit()

    def create(self, question, data_path=None):
        task_id = uuid.uuid4().hex[:12]
        stamp = _now()
        self.conn.execute(
            "INSERT INTO tasks (id, question, data_path, status, created_at, updated_at) "
            "VALUES (?, ?, ?, 'running', ?, ?)",
            (task_id, question, str(data_path or ""), stamp, stamp),
        )
        self.conn.commit()
        return task_id

    def checkpoint(self, task_id, tool, arguments, payload):
        """写一个检查点。返回 (是否新写入, 键)。

        同一键第二次调用不会覆盖——重放时拿到的还是第一次的结果，
        这样「工具跑了两遍」不会变成「两笔业务」。
        """
        key = make_key(tool, arguments)
        body = json.dumps(payload, ensure_ascii=False)
        with self.lock:
            cursor = self.conn.execute(
                "INSERT OR IGNORE INTO checkpoints (task_id, step_key, tool, payload, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (task_id, key, tool, body, _now()),
            )
            self.conn.commit()
            return cursor.rowcount > 0, key

    def committed(self, task_id, tool, arguments):
        """已有检查点就直接取回，不再调用工具。"""
        key = make_key(tool, arguments)
        with self.lock:
            row = self.conn.execute(
                "SELECT payload FROM checkpoints WHERE task_id = ? AND step_key = ?",
                (task_id, key),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def finish(self, task_id, answer):
        stamp = _now()
        self.conn.execute(
            "UPDATE tasks SET status = 'done', answer = ?, updated_at = ? WHERE id = ?",
            (answer, stamp, task_id),
        )
        self.conn.commit()

    def add_report(self, task_id, markdown):
        """报告按版本追加。改口径重跑不会覆盖上一版，便于并列对照。"""
        row = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS version FROM reports WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        version = int(row["version"]) + 1
        self.conn.execute(
            "INSERT INTO reports (task_id, version, markdown, created_at) VALUES (?, ?, ?, ?)",
            (task_id, version, markdown, _now()),
        )
        self.conn.commit()
        return version

    def reports(self, task_id):
        rows = self.conn.execute(
            "SELECT version, markdown, created_at FROM reports WHERE task_id = ? ORDER BY version",
            (task_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def get(self, task_id):
        row = self.conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return dict(row) if row else None

    def unfinished(self):
        """重启后要接着跑的任务。"""
        rows = self.conn.execute(
            "SELECT id, question, data_path, updated_at FROM tasks WHERE status = 'running' "
            "ORDER BY created_at"
        ).fetchall()
        return [dict(row) for row in rows]

    def resume_state(self, task_id):
        """恢复所需的全部检查点，按写入顺序。

        不能按 created_at 排：同一秒内的多条记录时间戳相同，顺序会乱。
        用 rowid，它是插入顺序。
        """
        rows = self.conn.execute(
            "SELECT step_key, tool, payload, created_at FROM checkpoints "
            "WHERE task_id = ? ORDER BY rowid",
            (task_id,),
        ).fetchall()
        return [
            {
                "key": row["step_key"],
                "tool": row["tool"],
                "payload": json.loads(row["payload"]),
                "at": row["created_at"],
            }
            for row in rows
        ]

    def close(self):
        self.conn.close()
