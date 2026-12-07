# -*- coding: utf-8 -*-
"""回合链路存储（SQLite）。

设计约束：
- 写入绝不阻塞回复线程：所有写操作进队列，由单个后台线程落库。
- 回合开始插入 running 行，结束 upsert 完整内容；进程崩溃时 running 行可见。
- 读操作走独立只读连接（WAL），与写线程互不阻塞。
- 保留策略：按天数 + 库大小删除最旧记录，失败只记 warning。
"""
from __future__ import annotations

import atexit
import json
import logging
import queue
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("trace")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS traces (
    id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    contact TEXT,
    platform TEXT,
    is_group INTEGER,
    mode TEXT,
    outcome TEXT NOT NULL,
    reason TEXT,
    final_reply TEXT,
    latency_ms INTEGER,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    prompt_hash TEXT,
    app_version TEXT,
    model TEXT,
    temperature REAL,
    payload TEXT,
    replays TEXT
);
CREATE INDEX IF NOT EXISTS idx_traces_started ON traces(started_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_contact ON traces(contact, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_traces_outcome ON traces(outcome, started_at DESC);
"""

_COLUMNS = (
    "id", "started_at", "finished_at", "contact", "platform", "is_group",
    "mode", "outcome", "reason", "final_reply", "latency_ms",
    "prompt_tokens", "completion_tokens", "prompt_hash", "app_version",
    "model", "temperature", "payload", "replays",
)

_UPSERT_SQL = (
    "INSERT INTO traces (" + ", ".join(_COLUMNS) + ") VALUES ("
    + ", ".join("?" for _ in _COLUMNS) + ") "
    "ON CONFLICT(id) DO UPDATE SET "
    + ", ".join(f"{c}=excluded.{c}" for c in _COLUMNS if c != "id")
)

_INIT_LOCK = threading.Lock()
_QUEUE: "queue.Queue[Any]" = queue.Queue()
_WRITER: Optional[threading.Thread] = None
_INITIALIZED = False
_STOP = threading.Event()
_DB_OVERRIDE: Optional[Path] = None


# ---------------------------------------------------------------------------
# 路径与配置
# ---------------------------------------------------------------------------

def set_db_path(path: str | Path | None) -> None:
    """仅用于测试：覆盖数据库路径；传 None 恢复默认。"""
    global _DB_OVERRIDE
    _DB_OVERRIDE = Path(path) if path is not None else None


def db_path() -> Path:
    if _DB_OVERRIDE is not None:
        return Path(_DB_OVERRIDE)
    from config_manager import get_user_data_dir
    return get_user_data_dir() / "traces.db"


def _cfg_int(key: str, default: int) -> int:
    try:
        from config_manager import get_config
        value = get_config().get(key)
        return int(value) if value is not None else default
    except Exception:
        return default


def _retention_days() -> int:
    return max(1, _cfg_int("trace_retention_days", 30))


def _max_mb() -> int:
    return max(10, _cfg_int("trace_max_mb", 500))


# ---------------------------------------------------------------------------
# 连接
# ---------------------------------------------------------------------------

def _connect(write: bool = True) -> Optional[sqlite3.Connection]:
    path = db_path()
    if write:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=10)
    else:
        if not path.exists():
            return None
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=3)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
    except Exception:
        pass
    return conn


def _db_size(conn: sqlite3.Connection) -> int:
    try:
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        size = conn.execute("PRAGMA page_size").fetchone()[0]
        return int(pages) * int(size)
    except Exception:
        return 0


# ---------------------------------------------------------------------------
# 初始化 / 后台写线程
# ---------------------------------------------------------------------------

def init() -> None:
    global _INITIALIZED
    with _INIT_LOCK:
        if _INITIALIZED:
            return
        _INITIALIZED = True
        _STOP.clear()
        try:
            conn = _connect(write=True)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
            conn.executescript(_SCHEMA)
            _mark_abandoned(conn)
            conn.commit()
            conn.close()
        except Exception as e:
            logger.warning("链路存储初始化失败: %s", e)
        _WRITER = threading.Thread(target=_writer_loop, name="trace_writer", daemon=True)
        _WRITER.start()
        threading.Thread(target=_cleanup_loop, name="trace_cleanup", daemon=True).start()
        atexit.register(shutdown)


def _mark_abandoned(conn: sqlite3.Connection) -> None:
    cutoff = (datetime.now() - timedelta(minutes=30)).isoformat(timespec="seconds")
    try:
        conn.execute(
            "UPDATE traces SET outcome='abandoned', reason='进程中断', finished_at=? "
            "WHERE outcome='running' AND started_at < ?",
            (datetime.now().isoformat(timespec="seconds"), cutoff),
        )
    except Exception as e:
        logger.debug("标记 abandoned 失败: %s", e)


def _writer_loop() -> None:
    conn = None
    while True:
        op = _QUEUE.get()
        if op is None:
            break
        try:
            if conn is None:
                conn = _connect(write=True)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
            _apply(conn, op)
        except Exception as e:
            logger.warning("链路写入失败 (%s): %s", op[0] if op else "?", e)
            try:
                if conn is not None:
                    conn.rollback()
            except Exception:
                pass
    try:
        if conn is not None:
            conn.close()
    except Exception:
        pass


def _apply(conn: sqlite3.Connection, op: tuple) -> None:
    kind = op[0]
    if kind == "start":
        row = _row(op[1])
        conn.execute(
            "INSERT OR IGNORE INTO traces (" + ", ".join(_COLUMNS) + ") VALUES ("
            + ", ".join("?" for _ in _COLUMNS) + ")",
            row,
        )
    elif kind == "finish":
        conn.execute(_UPSERT_SQL, _row(op[1]))
    elif kind == "replay":
        _, trace_id, replay = op
        cur = conn.execute("SELECT replays FROM traces WHERE id=?", (trace_id,))
        row = cur.fetchone()
        if row is None:
            return
        try:
            items = json.loads(row[0] or "[]")
        except Exception:
            items = []
        items.append(replay)
        conn.execute(
            "UPDATE traces SET replays=? WHERE id=?",
            (json.dumps(items, ensure_ascii=False, default=str), trace_id),
        )
    elif kind == "clear":
        conn.execute("DELETE FROM traces")
    elif kind == "cleanup":
        _cleanup_once(conn)
    elif kind == "flush":
        conn.commit()
        op[1].set()
        return
    conn.commit()


def _json_col(value):
    if value is None or isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, default=str)


def _row(record: dict) -> tuple:
    return tuple(
        _json_col(record.get(c)) if c in ("payload", "replays") else record.get(c)
        for c in _COLUMNS
    )


def _cleanup_loop() -> None:
    while not _STOP.wait(24 * 3600):
        try:
            cleanup()
        except Exception as e:
            logger.debug("链路清理异常: %s", e)


def _cleanup_once(conn: sqlite3.Connection) -> None:
    cutoff = (datetime.now() - timedelta(days=_retention_days())).isoformat(timespec="seconds")
    deleted = conn.execute("DELETE FROM traces WHERE started_at < ?", (cutoff,)).rowcount or 0
    max_bytes = _max_mb() * 1024 * 1024
    guard = 0
    while _db_size(conn) > max_bytes and guard < 10000:
        cur = conn.execute(
            "DELETE FROM traces WHERE id IN "
            "(SELECT id FROM traces ORDER BY started_at ASC LIMIT 500)"
        )
        if not cur.rowcount:
            break
        deleted += cur.rowcount
        guard += 1
    if deleted:
        conn.commit()
        try:
            conn.execute("PRAGMA incremental_vacuum")
        except Exception:
            pass
        logger.info("链路清理完成，删除 %d 条", deleted)


def cleanup() -> None:
    if not _INITIALIZED:
        init()
    _QUEUE.put(("cleanup",))


def flush(timeout: float = 5.0) -> None:
    if not _INITIALIZED:
        return
    ev = threading.Event()
    _QUEUE.put(("flush", ev))
    ev.wait(timeout)


def shutdown() -> None:
    global _INITIALIZED
    if not _INITIALIZED:
        return
    _INITIALIZED = False
    _STOP.set()
    try:
        _QUEUE.put(None)
    except Exception:
        pass
    if _WRITER is not None and _WRITER.is_alive():
        _WRITER.join(timeout=3)


def reset_for_tests() -> None:
    """测试用：清空全局状态，允许更换路径后重新初始化。"""
    shutdown()
    global _QUEUE
    _QUEUE = queue.Queue()


# ---------------------------------------------------------------------------
# 写入 API
# ---------------------------------------------------------------------------

def write_start(record: dict) -> None:
    init()
    _QUEUE.put(("start", record))


def write_finish(record: dict) -> None:
    init()
    _QUEUE.put(("finish", record))


def append_replay(trace_id: str, replay: dict) -> None:
    init()
    _QUEUE.put(("replay", trace_id, replay))


def clear_all() -> None:
    init()
    _QUEUE.put(("clear",))


# ---------------------------------------------------------------------------
# 读取 API
# ---------------------------------------------------------------------------

def _decode(row: sqlite3.Row, with_payload: bool = False) -> dict:
    item = {k: row[k] for k in row.keys()}
    item["is_group"] = bool(item.get("is_group"))
    if with_payload:
        for key in ("payload", "replays"):
            raw = item.get(key)
            try:
                item[key] = json.loads(raw) if raw else ({} if key == "payload" else [])
            except Exception:
                item[key] = {} if key == "payload" else []
    else:
        item.pop("payload", None)
        item.pop("replays", None)
    return item


def query_traces(contact: str = "", outcome: str = "", start: str = "",
                 end: str = "", q: str = "", page: int = 1,
                 page_size: int = 50) -> dict:
    if not _INITIALIZED:
        init()
    conn = _connect(write=False)
    if conn is None:
        return {"items": [], "total": 0, "page": 1, "page_size": page_size, "has_more": False}
    try:
        where, params = [], []
        if contact:
            where.append("contact = ?")
            params.append(contact)
        if outcome:
            where.append("outcome = ?")
            params.append(outcome)
        if start:
            where.append("started_at >= ?")
            params.append(start)
        if end:
            where.append("started_at <= ?")
            params.append(end)
        if q:
            where.append("final_reply LIKE ?")
            params.append(f"%{q}%")
        clause = (" WHERE " + " AND ".join(where)) if where else ""
        total = conn.execute("SELECT COUNT(*) FROM traces" + clause, params).fetchone()[0]
        page = max(1, int(page))
        page_size = min(200, max(1, int(page_size)))
        offset = (page - 1) * page_size
        cols = ", ".join(c for c in _COLUMNS if c not in ("payload", "replays"))
        rows = conn.execute(
            f"SELECT {cols} FROM traces{clause} ORDER BY started_at DESC, id DESC LIMIT ? OFFSET ?",
            params + [page_size, offset],
        ).fetchall()
        items = [_decode(r) for r in rows]
        return {
            "items": items,
            "total": int(total),
            "page": page,
            "page_size": page_size,
            "has_more": offset + len(items) < total,
        }
    finally:
        conn.close()


def get_trace(trace_id: str) -> Optional[dict]:
    if not _INITIALIZED:
        init()
    conn = _connect(write=False)
    if conn is None:
        return None
    try:
        row = conn.execute("SELECT * FROM traces WHERE id=?", (trace_id,)).fetchone()
        return _decode(row, with_payload=True) if row else None
    finally:
        conn.close()


def get_filters() -> dict:
    if not _INITIALIZED:
        init()
    conn = _connect(write=False)
    if conn is None:
        return {"contacts": [], "outcomes": [], "started_at": None, "latest_at": None}
    try:
        contacts = [
            {"contact": r[0], "count": r[1]}
            for r in conn.execute(
                "SELECT contact, COUNT(*) FROM traces WHERE contact IS NOT NULL AND contact != '' "
                "GROUP BY contact ORDER BY COUNT(*) DESC LIMIT 300"
            ).fetchall()
        ]
        outcomes = [
            {"outcome": r[0], "count": r[1]}
            for r in conn.execute(
                "SELECT outcome, COUNT(*) FROM traces GROUP BY outcome ORDER BY COUNT(*) DESC"
            ).fetchall()
        ]
        bounds = conn.execute("SELECT MIN(started_at), MAX(started_at) FROM traces").fetchone()
        return {
            "contacts": contacts,
            "outcomes": outcomes,
            "started_at": bounds[0] if bounds else None,
            "latest_at": bounds[1] if bounds else None,
        }
    finally:
        conn.close()