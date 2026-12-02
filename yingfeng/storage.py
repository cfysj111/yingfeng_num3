"""SQLAlchemy connection bridge for legacy queries and isolated PostgreSQL schemas.

Only server-derived numeric account IDs may select a tenant schema. No SQL or
schema names are accepted from browser input. SQLite remains the local fallback.
"""
import os
import re
import sqlite3
import sys
from pathlib import Path

bundled = Path(__file__).resolve().parents[1] / '.deps'
# .deps 是 Windows + Python 3.14 的本地依赖包（含 .pyd 二进制）。
# 云端发布沙箱是 Linux，只用它自己 pip 安装的依赖，避免加载 Windows 二进制。
if bundled.is_dir() and sys.platform.startswith('win'):
    sys.path.insert(0, str(bundled))

# SQLAlchemy 只服务多租户 PostgreSQL 模式。云端 / 本地 SQLite 模式不装它
# 也必须能启动，所以做成可选导入；真正用到时再给出明确报错。
try:
    from sqlalchemy import create_engine, text
    from sqlalchemy.exc import IntegrityError
except ImportError:  # pragma: no cover - 纯 SQLite 模式
    class IntegrityError(Exception):
        pass

    def _missing(*_args, **_kwargs):
        raise RuntimeError('PostgreSQL 多租户模式需要 SQLAlchemy 与 psycopg；SQLite 模式不需要')

    create_engine = text = _missing

_engines = {}


def postgres_enabled():
    return bool(os.environ.get('DATABASE_URL'))


def engine():
    url = os.environ['DATABASE_URL']
    if url.startswith('postgres://'):
        url = 'postgresql+psycopg://' + url[len('postgres://'):]
    elif url.startswith('postgresql://'):
        url = 'postgresql+psycopg://' + url[len('postgresql://'):]
    if not url.startswith('postgresql+psycopg://'):
        raise ValueError('DATABASE_URL 必须是 PostgreSQL 地址')
    if url not in _engines:
        _engines[url] = create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=5)
    return _engines[url]


class Row(dict):
    def __getitem__(self, key):
        return list(self.values())[key] if isinstance(key, int) else super().__getitem__(key)


class Result:
    def __init__(self, result, inserted=False):
        self.rowcount = result.rowcount
        self.lastrowid = None
        self.rows = [Row(r) for r in result.mappings()] if result.returns_rows else []
        if inserted and self.rows:
            self.lastrowid = self.rows[0]['id']

    def fetchone(self):
        return self.rows.pop(0) if self.rows else None

    def fetchall(self):
        rows, self.rows = self.rows, []
        return rows

    def __iter__(self):
        return iter(self.fetchall())


class PgConnection:
    def __init__(self, schema):
        if not re.fullmatch(r'yf_(accounts|u_[1-9][0-9]*)', schema):
            raise ValueError('Invalid server tenant')
        self.schema = schema
        self.conn = engine().connect()
        self.conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))

    def execute(self, sql, parameters=()):
        match = re.fullmatch(r'PRAGMA table_info\((\w+)\)', sql.strip(), re.I)
        if match:
            return Result(self.conn.execute(text('SELECT column_name AS name FROM information_schema.columns '
                         'WHERE table_schema=:schema AND table_name=:table ORDER BY ordinal_position'),
                         {'schema': self.schema, 'table': match[1]}))
        sql = sql.replace('INTEGER PRIMARY KEY AUTOINCREMENT', 'BIGSERIAL PRIMARY KEY')
        sql = re.sub(r'\bREAL\b', 'DOUBLE PRECISION', sql)
        sql = sql.replace(' COLLATE NOCASE', '')
        sql = re.sub(r'\bIS \?', 'IS NOT DISTINCT FROM ?', sql)
        ignore = 'INSERT OR IGNORE' in sql.upper()
        sql = re.sub('INSERT OR IGNORE', 'INSERT', sql, flags=re.I)
        if ignore:
            sql += ' ON CONFLICT DO NOTHING'
        parts = sql.split('?')
        if len(parts) - 1 != len(parameters):
            raise ValueError('SQL parameter count mismatch')
        sql = ''.join(part + (f':p{i}' if i < len(parts)-1 else '') for i, part in enumerate(parts))
        args = {f'p{i}': value for i, value in enumerate(parameters)}
        insert = re.match(r'\s*INSERT INTO (\w+)\s*\(([^)]+)\)', sql, re.I)
        inserted = bool(insert and insert[1] in ('users', 'articles', 'annotations', 'article_revisions',
                                                'favorites', 'mark_events') and 'RETURNING' not in sql.upper())
        if inserted:
            sql += ' RETURNING id'
        try:
            return Result(self.conn.execute(text(sql), args), inserted)
        except IntegrityError as exc:
            raise sqlite3.IntegrityError('数据库约束冲突') from exc

    def executescript(self, sql):
        for statement in sql.split(';'):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        self.conn.commit()

    def rollback(self):
        self.conn.rollback()

    def close(self):
        self.conn.close()


def provision(schema):
    if not re.fullmatch(r'yf_(accounts|u_[1-9][0-9]*)', schema):
        raise ValueError('Invalid schema')
    with engine().begin() as conn:
        conn.execute(text(f'CREATE SCHEMA IF NOT EXISTS "{schema}"'))


def connect_accounts(path):
    if postgres_enabled():
        return PgConnection('yf_accounts')
    return sqlite3.connect(path, timeout=15)
