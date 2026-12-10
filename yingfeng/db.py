# -*- coding: utf-8 -*-
"""SQLite 数据层。

三条设计原则（对应开发方案 4.2）：

1. **事件只追加、永不修改**：``mark_events`` 是唯一的事实来源，
   以后想改判定规则（比如"连续 4 篇未标注才算掌握"），重放事件就能重算，
   不必迁移历史数据。
2. **状态是派生数据**：``word_state`` 可以随时从事件重建，存它只是为了查询快。
3. **标注按 lemma 去重**：同一篇文章里一个词出现五次，标记一次就够，
   阅读器会把所有出现位置一起高亮。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Optional
from . import storage

DB_PATH = os.environ.get(
    "YINGFENG_DB",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "yingfeng.db"),
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    content       TEXT NOT NULL,
    source        TEXT NOT NULL DEFAULT 'paste',
    text_hash     TEXT NOT NULL,
    targets       TEXT NOT NULL DEFAULT '[]',
    meta          TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL,
    last_opened_at TEXT,
    finished_at   TEXT,
    read_seconds  INTEGER NOT NULL DEFAULT 0,
    read_position INTEGER NOT NULL DEFAULT 0
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_articles_hash ON articles(text_hash);

CREATE TABLE IF NOT EXISTS annotations (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id  INTEGER NOT NULL,
    lemma       TEXT NOT NULL,
    surface     TEXT NOT NULL,
    char_start  INTEGER NOT NULL DEFAULT -1,
    char_end    INTEGER NOT NULL DEFAULT -1,
    sentence    TEXT NOT NULL DEFAULT '',
    created_at  TEXT NOT NULL,
    revision_no INTEGER NOT NULL DEFAULT 1,
    UNIQUE(article_id, lemma)
);
CREATE INDEX IF NOT EXISTS idx_annotations_lemma ON annotations(lemma);

CREATE TABLE IF NOT EXISTS mark_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id  INTEGER,
    lemma       TEXT NOT NULL,
    action      TEXT NOT NULL,
    surface     TEXT NOT NULL DEFAULT '',
    char_start  INTEGER NOT NULL DEFAULT -1,
    char_end    INTEGER NOT NULL DEFAULT -1,
    sentence    TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL DEFAULT '',
    revision_no INTEGER NOT NULL DEFAULT 1,
    marked      INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_lemma ON mark_events(lemma);
CREATE INDEX IF NOT EXISTS idx_events_created ON mark_events(created_at);

CREATE TABLE IF NOT EXISTS word_state (
    lemma            TEXT PRIMARY KEY,
    status           TEXT NOT NULL DEFAULT 'unknown',
    exposure_count   INTEGER NOT NULL DEFAULT 0,
    unmarked_streak  INTEGER NOT NULL DEFAULT 0,
    marked_count     INTEGER NOT NULL DEFAULT 0,
    first_marked_at  TEXT,
    last_marked_at   TEXT,
    last_exposure_at TEXT,
    due_at           TEXT,
    review_count     INTEGER NOT NULL DEFAULT 0,
    correct_streak   INTEGER NOT NULL DEFAULT 0,
    interval_days    INTEGER NOT NULL DEFAULT 0,
    last_review_at   TEXT,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS article_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL,
    revision_no INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    text_hash TEXT NOT NULL,
    annotations TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    UNIQUE(article_id, revision_no)
);

CREATE TABLE IF NOT EXISTS favorites (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    lemma         TEXT NOT NULL,
    surface       TEXT NOT NULL,
    sentence      TEXT NOT NULL DEFAULT '',
    article_id    INTEGER,
    article_title TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL DEFAULT 'word',
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE(lemma, sentence)
);

-- 待学短语 / 句子（「待学」里除单词之外的内容）。
-- 短语没有屈折变化和复习调度，只有「在待学里」和「学完移出」两种状态，
-- 所以不复用 word_state 的状态机，单独一张表，互不干扰。
CREATE TABLE IF NOT EXISTS phrases (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    norm          TEXT NOT NULL UNIQUE,
    text          TEXT NOT NULL,
    kind          TEXT NOT NULL DEFAULT 'phrase',
    sentence      TEXT NOT NULL DEFAULT '',
    article_id    INTEGER,
    article_title TEXT NOT NULL DEFAULT '',
    note          TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);

-- 单词库：已掌握词的唯一事实来源。
-- source 记录来源：article（读完文章未标记）/ queue（队列点「已掌握」）。
-- 允许收录不在所选词表范围内的词（硬掌握的外来词）。
CREATE TABLE IF NOT EXISTS mastered_words (
    lemma       TEXT PRIMARY KEY,
    source      TEXT NOT NULL DEFAULT 'manual',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dict_cache (
    word       TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


# ---------------------------------------------------------------------------
# 基础
# ---------------------------------------------------------------------------
CURRENT_USER = ContextVar("yingfeng_user", default=1)
OWNED_TABLES = ("articles", "article_revisions", "annotations", "mark_events",
                "word_state", "favorites", "mastered_words", "settings")


def current_user_id() -> int:
    value = CURRENT_USER.get()
    if value is None:
        raise PermissionError("需要登录后访问学习数据")
    return int(value)


def _accounts_path() -> str:
    return DB_PATH + ".accounts"


def init_accounts() -> None:
    if storage.postgres_enabled():
        storage.provision("yf_accounts")
    conn = storage.connect_accounts(_accounts_path())
    try:
        conn.execute("CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY AUTOINCREMENT, "
                     "username TEXT NOT NULL UNIQUE COLLATE NOCASE, password_hash TEXT NOT NULL, created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO users(id,username,password_hash,created_at) VALUES(1,'local','disabled',?)",
                     (now_iso(),))
        conn.commit()
    finally:
        conn.close()
    from . import control
    control.initialize()
    conn=storage.connect_accounts(_accounts_path())
    try:
        conn.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,?)",
                     ('accounts-v1',now_iso()))
        conn.commit()
    finally:
        conn.close()


def create_user(username: str, password: str) -> Optional[int]:
    username = username.strip().lower()
    if not re.fullmatch(r"[a-z0-9_]{3,32}", username) or len(password) < 12:
        return None
    from werkzeug.security import generate_password_hash
    password_hash = generate_password_hash(password, method='scrypt')
    conn = storage.connect_accounts(_accounts_path())
    try:
        cur = conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)",
                           (username, password_hash, now_iso()))
        conn.commit()
        return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        return None
    finally:
        conn.close()


def registered_user_count() -> int:
    conn = storage.connect_accounts(_accounts_path())
    try:
        return int(conn.execute("SELECT COUNT(*) FROM users WHERE id<>1").fetchone()[0])
    finally:
        conn.close()


def adopt_local_database(user_id: int) -> None:
    """Copy the existing single-user database to the first invited account."""
    if storage.postgres_enabled() or user_id <= 1 or not os.path.exists(DB_PATH):
        return
    destination = f"{DB_PATH}.user-{user_id}"
    if os.path.exists(destination):
        return
    source_conn = sqlite3.connect(DB_PATH, timeout=10)
    target_conn = sqlite3.connect(destination, timeout=10)
    try:
        source_conn.backup(target_conn)
    finally:
        target_conn.close()
        source_conn.close()


def first_invited_user_id() -> Optional[int]:
    """第一个真实账号（id 最小的非 local 用户）——它接管了旧的单用户数据。"""
    conn = storage.connect_accounts(_accounts_path())
    try:
        row = conn.execute("SELECT MIN(id) FROM users WHERE id<>1").fetchone()
        return int(row[0]) if row and row[0] is not None else None
    finally:
        conn.close()


def username_of(user_id: int) -> str:
    if not user_id:
        return ""
    conn = storage.connect_accounts(_accounts_path())
    try:
        row = conn.execute("SELECT username FROM users WHERE id=?", (int(user_id),)).fetchone()
        return row[0] if row else ""
    finally:
        conn.close()


def authenticate_user(username: str, password: str) -> Optional[int]:
    conn = storage.connect_accounts(_accounts_path())
    try:
        row = conn.execute("SELECT id,password_hash FROM users WHERE username=? COLLATE NOCASE",
                           (username.strip().lower(),)).fetchone()
    finally:
        conn.close()
    if row and row[1].startswith('scrypt:'):
        from werkzeug.security import check_password_hash
        return int(row[0]) if check_password_hash(row[1], password) else None
    if not row or "$" not in row[1]:
        return None
    salt_hex, expected = row[1].split("$", 1)
    try:
        actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1).hex()
    except (ValueError, UnicodeError):
        return None
    return int(row[0]) if hmac.compare_digest(actual, expected) else None


def delete_user(user_id: int) -> None:
    """Delete an invited account and its private SQLite database."""
    if int(user_id) <= 1:
        raise ValueError("不能删除本机保留账户")
    conn = storage.connect_accounts(_accounts_path())
    try:
        # Retain a non-identifying tombstone: IDs and the legacy owner must never be reassigned.
        conn.execute("UPDATE users SET active=0,auth_version=auth_version+1,username=?,password_hash='disabled' "
                     "WHERE id=? AND id<>1", (f'deleted_{int(user_id)}_{secrets.token_hex(6)}',int(user_id)))
        conn.execute('DELETE FROM recovery_codes WHERE user_id=?', (user_id,))
        conn.execute('DELETE FROM ai_attempts WHERE user_id=?', (user_id,))
        conn.execute('DELETE FROM ai_tasks WHERE user_id=?', (user_id,))
        conn.commit()
    finally:
        conn.close()
    if storage.postgres_enabled():
        from sqlalchemy import text
        with storage.engine().begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS yf_u_{int(user_id)} CASCADE'))
        return
    for suffix in (f".user-{int(user_id)}", f".user-{int(user_id)}-wal", f".user-{int(user_id)}-shm"):
        try:
            os.remove(DB_PATH + suffix)
        except FileNotFoundError:
            pass


def get_conn() -> sqlite3.Connection:
    identity = current_user_id()
    if storage.postgres_enabled():
        return storage.PgConnection(f"yf_u_{identity}")
    path = DB_PATH if identity == 1 else f"{DB_PATH}.user-{identity}"
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db() -> None:
    if storage.postgres_enabled():
        storage.provision(f"yf_u_{current_user_id()}")
    conn = get_conn()
    try:
        conn.executescript(SCHEMA)
        conn.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,?)",
                     ('tenant-v1',now_iso()))
        migrations = {
            "articles": {"read_position": "INTEGER NOT NULL DEFAULT 0"},
            "annotations": {"revision_no": "INTEGER NOT NULL DEFAULT 1"},
            "mark_events": {"revision_no": "INTEGER NOT NULL DEFAULT 1", "marked": "INTEGER NOT NULL DEFAULT 0"},
            "word_state": {"review_count": "INTEGER NOT NULL DEFAULT 0", "correct_streak": "INTEGER NOT NULL DEFAULT 0", "interval_days": "INTEGER NOT NULL DEFAULT 0", "last_review_at": "TEXT"},
            "article_revisions": {"annotations": "TEXT NOT NULL DEFAULT '[]'"},
            "favorites": {"kind": "TEXT NOT NULL DEFAULT 'word'", "note": "TEXT NOT NULL DEFAULT ''"},
        }
        for table, columns in migrations.items():
            existing = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
            for column, definition in columns.items():
                if column not in existing:
                    conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        for row in conn.execute(
            "SELECT a.id,a.title,a.content,a.text_hash,a.created_at FROM articles a "
            "LEFT JOIN article_revisions r ON r.article_id=a.id WHERE r.id IS NULL"
        ).fetchall():
            conn.execute(
                "INSERT INTO article_revisions(article_id,revision_no,title,content,text_hash,created_at) "
                "VALUES(?,1,?,?,?,?)",
                (row["id"], row["title"], row["content"], row["text_hash"], row["created_at"]),
            )
        for row in conn.execute(
            "SELECT r.article_id FROM article_revisions r WHERE r.revision_no=1 "
            "AND r.annotations='[]' AND NOT EXISTS (SELECT 1 FROM article_revisions newer "
            "WHERE newer.article_id=r.article_id AND newer.revision_no>1)"
        ).fetchall():
            annotations = conn.execute(
                "SELECT lemma,surface,char_start,char_end,sentence FROM annotations WHERE article_id=?",
                (row["article_id"],),
            ).fetchall()
            if annotations:
                conn.execute("UPDATE article_revisions SET annotations=? WHERE article_id=? AND revision_no=1",
                             (json.dumps([dict(item) for item in annotations], ensure_ascii=False),
                              row["article_id"]))
        conn.execute("INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,?)",
                     ('tenant-v2',now_iso()))
        conn.commit()
    finally:
        conn.close()




def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def text_hash(text: str) -> str:
    normalized = " ".join((text or "").split())
    return hashlib.sha1(normalized.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 文章
# ---------------------------------------------------------------------------
_ARTICLE_COLS = ("id, title, source, created_at, last_opened_at, finished_at, "
                 "read_seconds, read_position, targets, meta, "
                 "(SELECT MAX(revision_no) FROM article_revisions r WHERE r.article_id=articles.id) AS revision_no")


def _row_to_article(row: sqlite3.Row, with_content: bool = False) -> dict:
    art = {
        "id": row["id"],
        "title": row["title"],
        "source": row["source"],
        "created_at": row["created_at"],
        "last_opened_at": row["last_opened_at"],
        "finished_at": row["finished_at"],
        "read_seconds": row["read_seconds"],
        "read_position": row["read_position"],
        "revision_no": row["revision_no"] or 1,
        "targets": json.loads(row["targets"] or "[]"),
        "meta": json.loads(row["meta"] or "{}"),
    }
    if with_content:
        art["content"] = row["content"]
    return art


def list_articles() -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute(
            f"SELECT {_ARTICLE_COLS} FROM articles ORDER BY id DESC"
        ).fetchall()
        out = []
        for row in rows:
            art = _row_to_article(row)
            art["unread"] = not art["finished_at"]
            out.append(art)
        return out
    finally:
        conn.close()


def get_article(article_id: int, with_content: bool = True) -> Optional[dict]:
    conn = get_conn()
    try:
        row = conn.execute(
            f"SELECT {_ARTICLE_COLS}, content FROM articles WHERE id = ?", (article_id,)
        ).fetchone()
        if row is None:
            return None
        return _row_to_article(row, with_content=with_content)
    finally:
        conn.close()


def create_article(title: str, content: str, source: str = "paste",
                   targets: Optional[Iterable[str]] = None,
                   meta: Optional[dict] = None) -> tuple[int, bool]:
    """新增文章。相同正文已存在时直接返回旧 id（避免重复导入）。"""
    h = text_hash(content)
    conn = get_conn()
    try:
        row = conn.execute("SELECT id FROM articles WHERE text_hash = ?", (h,)).fetchone()
        if row is not None:
            conn.execute("UPDATE articles SET last_opened_at = ? WHERE id = ?",
                         (now_iso(), row["id"]))
            conn.commit()
            return int(row["id"]), True
        cur = conn.execute(
            "INSERT INTO articles (title, content, source, text_hash, targets, meta, "
            "created_at, last_opened_at) VALUES (?,?,?,?,?,?,?,?)",
            (title.strip() or "未命名文章", content, source, h,
             json.dumps(list(targets or []), ensure_ascii=False),
             json.dumps(meta or {}, ensure_ascii=False),
             now_iso(), now_iso()),
        )
        conn.execute(
            "INSERT INTO article_revisions(article_id,revision_no,title,content,text_hash,created_at) "
            "VALUES(?,1,?,?,?,?)",
            (cur.lastrowid, title.strip() or "未命名文章", content, h, now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid), False
    finally:
        conn.close()


def delete_article(article_id: int) -> int:
    """删除文章，同时清掉它的标注、收藏与待学短语（事件日志保留，用于统计）。"""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM annotations WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM favorites WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM phrases WHERE article_id = ?", (article_id,))
        conn.execute("UPDATE mark_events SET article_id=NULL WHERE article_id = ?", (article_id,))
        conn.execute("DELETE FROM article_revisions WHERE article_id = ?", (article_id,))
        cur = conn.execute("DELETE FROM articles WHERE id = ?", (article_id,))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def finish_article(article_id: int, seconds: int = 0) -> bool:
    """标记"读完了"，记下阅读秒数。软去除依赖这个事实。"""
    conn = get_conn()
    try:
        cur = conn.execute(
            "UPDATE articles SET finished_at = ?, read_seconds = ? WHERE id = ?",
            (now_iso(), max(0, int(seconds or 0)), article_id),
        )
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def touch_article(article_id: int) -> None:
    conn = get_conn()
    try:
        conn.execute("UPDATE articles SET last_opened_at = ? WHERE id = ?",
                     (now_iso(), article_id))
        conn.commit()
    finally:
        conn.close()


def save_read_position(article_id: int, position: int) -> bool:
    conn = get_conn()
    try:
        cur = conn.execute("UPDATE articles SET read_position=? WHERE id=?",
                           (max(0, int(position)), article_id))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def update_article(article_id: int, title: str, content: str) -> Optional[dict]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM articles WHERE id=?", (article_id,)).fetchone()
        if row is None:
            return None
        current = conn.execute(
            "SELECT COALESCE(MAX(revision_no),0) AS n FROM article_revisions WHERE article_id=?",
            (article_id,),
        ).fetchone()["n"]
        now = now_iso()
        h = text_hash(content)
        old_annotations = conn.execute(
            "SELECT lemma,surface,char_start,char_end,sentence FROM annotations WHERE article_id=?",
            (article_id,),
        ).fetchall()
        conn.execute(
            "UPDATE article_revisions SET annotations=? WHERE article_id=? AND revision_no=?",
            (json.dumps([dict(item) for item in old_annotations], ensure_ascii=False), article_id, current),
        )
        conn.execute(
            "INSERT INTO article_revisions(article_id,revision_no,title,content,text_hash,annotations,created_at) "
            "VALUES(?,?,?,?,?,'[]',?)", (article_id, current + 1, title, content, h, now),
        )
        conn.execute("DELETE FROM annotations WHERE article_id=?", (article_id,))
        conn.execute(
            "UPDATE articles SET title=?,content=?,text_hash=?,read_position=0,finished_at=NULL,read_seconds=0 WHERE id=?",
            (title, content, h, article_id),
        )
        conn.commit()
    finally:
        conn.close()
    return get_article(article_id)


# ---------------------------------------------------------------------------
# 标注
# ---------------------------------------------------------------------------
def get_annotations(article_id: int) -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT lemma, surface, char_start, char_end, sentence FROM annotations "
            "WHERE article_id = ?", (article_id,)
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def add_annotation(article_id: int, lemma: str, surface: str, char_start: int,
                   char_end: int, sentence: str) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO annotations (article_id, lemma, surface, char_start, char_end, "
            "sentence, created_at) VALUES (?,?,?,?,?,?,?) "
            "ON CONFLICT(article_id, lemma) DO UPDATE SET "
            "char_start = excluded.char_start, char_end = excluded.char_end, "
            "sentence = excluded.sentence",
            (article_id, lemma, surface, char_start, char_end, sentence, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def remove_annotation(article_id: int, lemma: str) -> None:
    conn = get_conn()
    try:
        conn.execute("DELETE FROM annotations WHERE article_id = ? AND lemma = ?",
                     (article_id, lemma))
        conn.commit()
    finally:
        conn.close()


def remove_word_annotations(lemma: str) -> None:
    """Remove current highlights, retaining events, version snapshots and favorites."""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM annotations WHERE lemma=?", (lemma,))
        conn.commit()
    finally:
        conn.close()


def replay_word_state(lemma: str) -> dict:
    from . import states
    conn = get_conn()
    try:
        events = [dict(row) for row in conn.execute(
            "SELECT * FROM mark_events WHERE lemma=? ORDER BY id", (lemma,)
        ).fetchall()]
    finally:
        conn.close()
    state = states.rebuild_from_events(events).get(lemma, states.blank(lemma))
    upsert_state(state)
    return state


def count_annotations(article_id: int) -> int:
    conn = get_conn()
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM annotations WHERE article_id = ?",
                           (article_id,)).fetchone()
        return int(row["n"]) if row else 0
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 事件
# ---------------------------------------------------------------------------
def log_event(lemma: str, action: str, article_id: Optional[int] = None,
              surface: str = "", char_start: int = -1, char_end: int = -1,
              sentence: str = "", source: str = "", marked: bool = False) -> int:
    conn = get_conn()
    try:
        cur = conn.execute(
            "INSERT INTO mark_events (article_id, lemma, action, surface, char_start, "
            "char_end, sentence, source, revision_no, marked, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,(SELECT COALESCE(MAX(revision_no),1) FROM article_revisions WHERE article_id=?),?,?)",
            (article_id, lemma, action, surface, char_start, char_end, sentence,
             source, article_id, int(marked), now_iso()),
        )
        conn.commit()
        return int(cur.lastrowid)
    finally:
        conn.close()


def list_events(limit: int = 200, lemma: Optional[str] = None) -> list[dict]:
    conn = get_conn()
    try:
        if lemma:
            rows = conn.execute(
                "SELECT * FROM mark_events WHERE lemma = ? ORDER BY id DESC LIMIT ?",
                (lemma, limit)).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM mark_events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def has_article_review(article_id: int, lemma: str) -> bool:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT 1 FROM mark_events WHERE article_id=? AND lemma=? "
            "AND revision_no=(SELECT COALESCE(MAX(revision_no),1) FROM article_revisions WHERE article_id=?) "
            "AND action IN ('review_correct','review_unsure') LIMIT 1",
            (article_id, lemma, article_id),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def has_article_exposure(article_id: int, lemma: str) -> bool:
    conn = get_conn()
    try:
        return conn.execute(
            "SELECT 1 FROM mark_events WHERE article_id=? AND lemma=? AND action='exposure' "
            "AND revision_no=(SELECT COALESCE(MAX(revision_no),1) FROM article_revisions WHERE article_id=?) LIMIT 1",
            (article_id, lemma, article_id),
        ).fetchone() is not None
    finally:
        conn.close()


def article_reviews(article_id: int) -> dict[str, str]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT lemma,action FROM mark_events WHERE article_id=? "
            "AND revision_no=(SELECT COALESCE(MAX(revision_no),1) FROM article_revisions WHERE article_id=?) "
            "AND action IN ('review_correct','review_unsure')", (article_id, article_id),
        ).fetchall()
        return {row["lemma"]: row["action"] for row in rows}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 词状态
# ---------------------------------------------------------------------------
def get_state(lemma: str) -> Optional[dict]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM word_state WHERE lemma = ?", (lemma,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def upsert_state(state: dict) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO word_state (lemma, status, exposure_count, unmarked_streak, "
            "marked_count, first_marked_at, last_marked_at, last_exposure_at, due_at, "
            "review_count, correct_streak, interval_days, last_review_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(lemma) DO UPDATE SET status=excluded.status, "
            "exposure_count=excluded.exposure_count, unmarked_streak=excluded.unmarked_streak, "
            "marked_count=excluded.marked_count, first_marked_at=excluded.first_marked_at, "
            "last_marked_at=excluded.last_marked_at, last_exposure_at=excluded.last_exposure_at, "
            "due_at=excluded.due_at, review_count=excluded.review_count, "
            "correct_streak=excluded.correct_streak, interval_days=excluded.interval_days, "
            "last_review_at=excluded.last_review_at, updated_at=excluded.updated_at",
            (state["lemma"], state["status"], state.get("exposure_count", 0),
             state.get("unmarked_streak", 0), state.get("marked_count", 0),
             state.get("first_marked_at"), state.get("last_marked_at"),
             state.get("last_exposure_at"), state.get("due_at"),
             state.get("review_count", 0), state.get("correct_streak", 0),
             state.get("interval_days", 0), state.get("last_review_at"), now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def all_states() -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM word_state ORDER BY updated_at DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def queue_summary() -> dict:
    """生词队列的分组统计 + 每个词的最近出处。"""
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT s.*, a.surface AS last_surface, a.sentence AS last_sentence,
                   a.article_id AS last_article_id, ar.title AS last_article_title
            FROM word_state s
            LEFT JOIN annotations a ON a.id = (
                SELECT a2.id FROM annotations a2 WHERE a2.lemma=s.lemma
                ORDER BY a2.created_at DESC, a2.id DESC LIMIT 1)
            LEFT JOIN articles ar ON ar.id = a.article_id
            WHERE s.status != 'unseen'
            ORDER BY s.status, s.updated_at DESC
            """
        ).fetchall()
        words = [dict(r) for r in rows]
        counts: dict[str, int] = {}
        for w in words:
            counts[w["status"]] = counts.get(w["status"], 0) + 1
        return {"words": words, "counts": counts}
    finally:
        conn.close()


def review_candidates(limit: int = 6) -> list[str]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT lemma FROM word_state WHERE status != 'unseen' "
            "ORDER BY CASE WHEN due_at IS NOT NULL AND due_at <= ? THEN 0 "
            "WHEN status='unknown' THEN 1 WHEN status='learning' THEN 2 ELSE 3 END, "
            "COALESCE(due_at,'9999'), updated_at LIMIT ?",
            (now_iso(), max(1, int(limit))),
        ).fetchall()
        return [row["lemma"] for row in rows]
    finally:
        conn.close()


def article_revision_list(article_id: int) -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT revision_no,title,text_hash,created_at,annotations FROM article_revisions "
            "WHERE article_id=? ORDER BY revision_no DESC", (article_id,),
        ).fetchall()
        return [{**{k: row[k] for k in ("revision_no", "title", "text_hash", "created_at")},
                 "annotations": json.loads(row["annotations"] or "[]")} for row in rows]
    finally:
        conn.close()


def get_article_revision(article_id: int, revision_no: int) -> Optional[dict]:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT revision_no,title,content,text_hash,created_at,annotations "
            "FROM article_revisions WHERE article_id=? AND revision_no=?",
            (article_id, revision_no),
        ).fetchone()
        if not row:
            return None
        return {"revision_no": row["revision_no"], "title": row["title"],
                "content": row["content"], "text_hash": row["text_hash"],
                "created_at": row["created_at"], "annotations": json.loads(row["annotations"] or "[]")}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 单词库：已掌握词
# ---------------------------------------------------------------------------
def _norm_words(lemmas: Iterable[str]) -> set[str]:
    from . import lemma as lemma_mod
    return {w for w in (lemma_mod.normalize(x) for x in lemmas) if w}


def add_mastered(lemmas: Iterable[str], source: str = "manual") -> int:
    """把一批词记为已掌握。重复写入只更新来源与时间，不产生重复行。"""
    words = _norm_words(lemmas)
    if not words:
        return 0
    stamp = now_iso()
    conn = get_conn()
    try:
        for word in sorted(words):
            conn.execute(
                "INSERT INTO mastered_words (lemma, source, created_at, updated_at) "
                "VALUES (?,?,?,?) "
                "ON CONFLICT(lemma) DO UPDATE SET source=excluded.source, "
                "updated_at=excluded.updated_at",
                (word, source, stamp, stamp),
            )
        conn.commit()
        return len(words)
    finally:
        conn.close()


def remove_mastered(lemmas: Iterable[str]) -> int:
    """把一批词从已掌握里撤掉（重新标记为生词时用）。"""
    words = _norm_words(lemmas)
    if not words:
        return 0
    conn = get_conn()
    try:
        removed = 0
        for word in words:
            removed += int(conn.execute(
                "DELETE FROM mastered_words WHERE lemma=?", (word,)).rowcount or 0)
        conn.commit()
        return removed
    finally:
        conn.close()


def list_mastered() -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT lemma, source, created_at, updated_at FROM mastered_words "
            "ORDER BY created_at DESC, lemma").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def mastered_set() -> set[str]:
    conn = get_conn()
    try:
        return {row["lemma"] for row in conn.execute("SELECT lemma FROM mastered_words")}
    finally:
        conn.close()


def queue_lemmas() -> set[str]:
    """当前还在生词队列里的词，供单词库标注状态。"""
    conn = get_conn()
    try:
        return {row["lemma"] for row in conn.execute(
            "SELECT lemma FROM word_state WHERE status != 'unseen'")}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 收藏
# ---------------------------------------------------------------------------
def add_favorite(lemma: str, surface: str, sentence: str,
                 article_id: Optional[int], article_title: str,
                 kind: str = "word", note: str = "") -> None:
    """写一条收藏。kind 取 word / phrase / sentence。

    单词的 lemma 是词形还原结果；短语和句子传归一化后的原文（小写、空白压缩），
    同一段文本在不同句子里可以各存一条（UNIQUE(lemma, sentence)）。
    重复收藏同一处只更新备注与出处，不产生重复行。
    """
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO favorites (lemma, surface, sentence, article_id, article_title, "
            "kind, note, created_at) VALUES (?,?,?,?,?,?,?,?) "
            "ON CONFLICT(lemma, sentence) DO UPDATE SET surface=excluded.surface, "
            "kind=excluded.kind, "
            "note=CASE WHEN excluded.note != '' THEN excluded.note ELSE favorites.note END, "
            "article_title=CASE WHEN excluded.article_title != '' THEN excluded.article_title "
            "ELSE favorites.article_title END, "
            "article_id=COALESCE(excluded.article_id, favorites.article_id)",
            (lemma, surface, sentence, article_id, article_title, kind, note, now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


def remove_favorite(lemma: str, sentence: Optional[str] = None) -> int:
    conn = get_conn()
    try:
        if sentence is None:
            cur = conn.execute("DELETE FROM favorites WHERE lemma = ?", (lemma,))
        else:
            cur = conn.execute("DELETE FROM favorites WHERE lemma = ? AND sentence = ?",
                               (lemma, sentence))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def remove_favorite_by_id(favorite_id: int) -> int:
    """按 id 删除：短语和句子的 lemma 是整段文本，用 id 最不容易删错。"""
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM favorites WHERE id = ?", (int(favorite_id),))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def list_favorites() -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT * FROM favorites ORDER BY id DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 待学短语 / 句子
# ---------------------------------------------------------------------------
def phrase_key(text: str) -> str:
    """短语/句子的去重键：小写 + 空白压缩，保留词间空格。"""
    return " ".join((text or "").strip().lower().split())


def add_phrase(text: str, kind: str = "phrase", sentence: str = "",
               article_id: Optional[int] = None, article_title: str = "",
               note: str = "") -> dict:
    """把短语/句子放进待学。同一段文本只保留一条，重复添加刷新出处与备注。"""
    norm = phrase_key(text)
    if not norm:
        raise ValueError("缺少短语内容")
    stamp = now_iso()
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO phrases (norm, text, kind, sentence, article_id, article_title, "
            "note, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(norm) DO UPDATE SET text=excluded.text, kind=excluded.kind, "
            "sentence=CASE WHEN excluded.sentence != '' THEN excluded.sentence "
            "ELSE phrases.sentence END, "
            "article_title=CASE WHEN excluded.article_title != '' THEN excluded.article_title "
            "ELSE phrases.article_title END, "
            "article_id=COALESCE(excluded.article_id, phrases.article_id), "
            "note=CASE WHEN excluded.note != '' THEN excluded.note ELSE phrases.note END, "
            "updated_at=excluded.updated_at",
            (norm, (text or "").strip(), kind, sentence, article_id,
             article_title, note, stamp, stamp),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM phrases WHERE norm = ?", (norm,)).fetchone()
        return dict(row) if row else {}
    finally:
        conn.close()


def remove_phrase(norm: str) -> int:
    key = phrase_key(norm)
    if not key:
        return 0
    conn = get_conn()
    try:
        cur = conn.execute("DELETE FROM phrases WHERE norm = ?", (key,))
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()


def list_phrases() -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM phrases ORDER BY created_at DESC, id DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def phrase_keys() -> set[str]:
    conn = get_conn()
    try:
        return {row["norm"] for row in conn.execute("SELECT norm FROM phrases")}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 查词缓存
# ---------------------------------------------------------------------------
def get_cached_dict(word: str, max_age_days: int = 30) -> Optional[dict]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT payload, created_at FROM dict_cache WHERE word = ?",
                           (word,)).fetchone()
        if not row:
            return None
        created = parse_iso(row["created_at"])
        if created and datetime.now() - created > timedelta(days=max_age_days):
            return None
        return json.loads(row["payload"])
    finally:
        conn.close()


def cache_dict(word: str, payload: dict) -> None:
    conn = get_conn()
    try:
        conn.execute(
            "INSERT INTO dict_cache (word, payload, created_at) VALUES (?,?,?) "
            "ON CONFLICT(word) DO UPDATE SET payload=excluded.payload, "
            "created_at=excluded.created_at",
            (word, json.dumps(payload, ensure_ascii=False), now_iso()),
        )
        conn.commit()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 设置
# ---------------------------------------------------------------------------
DEFAULT_SETTINGS = {
    "lists": "cet4",             # 当前选中的考试词表，逗号分隔
    "llm_provider": "deepseek",
    "llm_model": "",
    "llm_base_url": "",
    "difficulty": "B1",
    "target_count": "6",
}


def get_setting(key: str, default: Any = None) -> Any:
    conn = get_conn()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row is None:
            return DEFAULT_SETTINGS.get(key, default)
        return row["value"]
    finally:
        conn.close()


def get_settings() -> dict:
    conn = get_conn()
    try:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        values = dict(DEFAULT_SETTINGS)
        values.update({r["key"]: r["value"] for r in rows})
        return values
    finally:
        conn.close()


def set_settings(values: dict) -> None:
    conn = get_conn()
    try:
        for k, v in values.items():
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (k, "" if v is None else str(v)),
            )
        conn.commit()
    finally:
        conn.close()


def selected_lists() -> list[str]:
    raw = str(get_setting("lists") or "")
    return [x.strip() for x in raw.split(",") if x.strip()]


# ---------------------------------------------------------------------------
# 导出 / 导入
# ---------------------------------------------------------------------------
EXPORT_TABLES = ("articles", "article_revisions", "annotations", "mark_events", "word_state",
                 "favorites", "phrases", "mastered_words", "settings")


def export_all() -> dict:
    conn = get_conn()
    try:
        data: dict[str, Any] = {
            "format": "yingfeng-export",
            "version": 1,
            "exported_at": now_iso(),
            "tables": {},
        }
        for table in EXPORT_TABLES:
            rows = conn.execute(f"SELECT * FROM {table}").fetchall()
            data["tables"][table] = [dict(r) for r in rows]
        return data
    finally:
        conn.close()


def import_all(data: dict, merge: bool = True) -> dict:
    """Import a backup while remapping linked article IDs on merge."""
    if not isinstance(data, dict) or data.get("format") != "yingfeng-export":
        raise ValueError("这不是迎风三号的导出文件")
    tables = data.get("tables") or {}
    if not isinstance(tables, dict) or data.get("version", 1) not in (1, 2):
        raise ValueError("不支持的备份格式或版本")
    conn = get_conn()
    counts: dict[str, int] = {}
    try:
        for table in EXPORT_TABLES:
            rows = tables.get(table, [])
            if not isinstance(rows, list):
                raise ValueError(f"备份中的 {table} 应为列表")
            allowed = {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}
            for row in rows:
                if not isinstance(row, dict) or not set(row).issubset(allowed):
                    raise ValueError(f"备份中的 {table} 字段无效")
        if not merge:
            for table in ("settings", "favorites", "phrases", "mastered_words", "mark_events",
                          "annotations", "article_revisions", "articles", "word_state"):
                conn.execute(f"DELETE FROM {table}")
        article_map: dict[int, int] = {}
        for row in tables.get("articles", []):
            if not isinstance(row, dict):
                raise ValueError("备份中的文章记录格式错误")
            old_id = int(row["id"])
            if merge:
                existing = conn.execute("SELECT id,content FROM articles WHERE text_hash=?",
                                        (row["text_hash"],)).fetchone()
            else:
                existing = None
            if existing:
                if existing["content"] != row.get("content"):
                    raise ValueError("相同文章的空格或换行不同，无法安全合并标注，请分别恢复备份")
                article_map[old_id] = int(existing["id"])
                counts["articles"] = counts.get("articles", 0)
                continue
            values = dict(row)
            if merge:
                values.pop("id", None)
            cols = list(values)
            cur = conn.execute(
                f"INSERT INTO articles ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)})",
                [values[c] for c in cols],
            )
            article_map[old_id] = int(cur.lastrowid if merge else row["id"])
            counts["articles"] = counts.get("articles", 0) + 1

        for table in ("article_revisions", "annotations", "mark_events", "favorites", "phrases",
                      "mastered_words", "word_state", "settings"):
            inserted = 0
            for source_row in tables.get(table, []):
                if not isinstance(source_row, dict):
                    raise ValueError(f"备份中的 {table} 记录格式错误")
                values = dict(source_row)
                if table in ("article_revisions", "annotations", "mark_events", "favorites", "phrases"):
                    article_id = values.get("article_id")
                    if article_id is not None:
                        mapped = article_map.get(int(article_id))
                        if mapped is None and table != "mark_events":
                            raise ValueError("备份中的文章关联无效")
                        values["article_id"] = mapped
                if merge:
                    if table == "mark_events":
                        duplicate = conn.execute(
                            "SELECT 1 FROM mark_events WHERE article_id IS ? AND lemma=? AND action=? "
                            "AND created_at=? AND surface=? LIMIT 1",
                            (values.get("article_id"), values.get("lemma"), values.get("action"),
                             values.get("created_at"), values.get("surface", "")),
                        ).fetchone()
                        if duplicate:
                            continue
                    values.pop("id", None)
                cols = list(values)
                if not cols:
                    continue
                if merge and table == "article_revisions":
                    prior = conn.execute(
                        "SELECT content FROM article_revisions WHERE article_id=? AND revision_no=?",
                        (values.get("article_id"), values.get("revision_no")),
                    ).fetchone()
                    if prior and prior["content"] != values.get("content"):
                        raise ValueError("备份的文章版本历史冲突，无法安全合并，请分别恢复备份")
                conflict = " ON CONFLICT DO NOTHING" if merge else ""
                cur = conn.execute(
                    f"INSERT INTO {table} ({','.join(cols)}) VALUES ({','.join('?' for _ in cols)}){conflict}",
                    [values[c] for c in cols],
                )
                inserted += cur.rowcount
            counts[table] = inserted
        for source_id, target_id in article_map.items():
            revision = conn.execute(
                "SELECT 1 FROM article_revisions WHERE article_id=? LIMIT 1", (target_id,)
            ).fetchone()
            if not revision:
                article = conn.execute("SELECT * FROM articles WHERE id=?", (target_id,)).fetchone()
                if article:
                    conn.execute(
                        "INSERT INTO article_revisions(article_id,revision_no,title,content,text_hash,created_at) "
                        "VALUES(?,1,?,?,?,?)",
                        (target_id, article["title"], article["content"], article["text_hash"], article["created_at"]),
                    )
        conn.commit()
        return counts
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def stats() -> dict:
    conn = get_conn()
    try:
        out = {}
        for table in ("articles", "annotations", "mark_events", "word_state",
                      "favorites", "phrases", "mastered_words"):
            row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
            out[table] = int(row["n"]) if row else 0
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM articles WHERE finished_at IS NOT NULL").fetchone()
        out["finished"] = int(row["n"]) if row else 0
        return out
    finally:
        conn.close()
