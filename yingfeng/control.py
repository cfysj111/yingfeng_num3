"""Persistent account security, AI reservations and provider-attempt ledger."""
import hashlib
import json
import os
import secrets
import time
from contextlib import contextmanager
from datetime import datetime, timezone

from . import db, storage


@contextmanager
def transaction(user_id=None):
    conn = storage.connect_accounts(db._accounts_path())
    try:
        if storage.postgres_enabled():
            conn.execute('SELECT pg_advisory_xact_lock(?)', (int(user_id or 0),))
        else:
            conn.execute('BEGIN IMMEDIATE')
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    with transaction() as conn:
        columns = {r['name'] if isinstance(r, dict) else r[1]
                   for r in conn.execute('PRAGMA table_info(users)').fetchall()}
        for name, definition in [('active', 'INTEGER NOT NULL DEFAULT 1'),
                                 ('auth_version', 'INTEGER NOT NULL DEFAULT 1')]:
            if name not in columns:
                conn.execute(f'ALTER TABLE users ADD COLUMN {name} {definition}')
        conn.execute('CREATE TABLE IF NOT EXISTS rate_limits (bucket TEXT PRIMARY KEY, '
                     'started REAL NOT NULL, used INTEGER NOT NULL)')
        conn.execute('CREATE TABLE IF NOT EXISTS recovery_codes (digest TEXT PRIMARY KEY, '
                     'user_id INTEGER NOT NULL, expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0)')
        conn.execute('CREATE TABLE IF NOT EXISTS ai_tasks (task_id TEXT PRIMARY KEY, '
                     'user_id INTEGER NOT NULL, idempotency_key TEXT NOT NULL, fingerprint TEXT NOT NULL, '
                     'kind TEXT NOT NULL, day TEXT NOT NULL, state TEXT NOT NULL, created REAL NOT NULL, '
                     'updated REAL NOT NULL, response TEXT, http_status INTEGER, '
                     'UNIQUE(user_id,idempotency_key))')
        conn.execute('CREATE TABLE IF NOT EXISTS ai_attempts (attempt_id TEXT PRIMARY KEY, '
                     'task_id TEXT NOT NULL, user_id INTEGER NOT NULL, day TEXT NOT NULL, '
                     'state TEXT NOT NULL, created REAL NOT NULL, prompt_tokens INTEGER, '
                     'completion_tokens INTEGER, total_tokens INTEGER)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_tasks_owner ON ai_tasks(user_id,day,state)')
        conn.execute('CREATE INDEX IF NOT EXISTS idx_attempts_owner ON ai_attempts(user_id,day)')
        conn.execute('CREATE TABLE IF NOT EXISTS schema_migrations (version TEXT PRIMARY KEY,applied_at TEXT NOT NULL)')
        conn.execute('INSERT OR IGNORE INTO schema_migrations(version,applied_at) VALUES(?,?)',
                     ('accounts-v2',db.now_iso()))
        conn.execute('DELETE FROM rate_limits WHERE started<?', (time.time()-86400,))


def day():
    return datetime.now(timezone.utc).date().isoformat()


def rate_limit(bucket, maximum, window, consume=True):
    bucket = hashlib.sha256(bucket.encode()).hexdigest()
    now = time.time()
    if not consume:
        with transaction() as conn:
            row=conn.execute('SELECT used,started FROM rate_limits WHERE bucket=?',(bucket,)).fetchone()
            if not row or float(row[1])<=now-window:return True,1
            return int(row[0])<maximum,max(1,int(float(row[1])+window-now))
    with transaction() as conn:
        conn.execute('INSERT INTO rate_limits(bucket,started,used) VALUES(?,?,1) '
                     'ON CONFLICT(bucket) DO UPDATE SET '
                     'used=CASE WHEN rate_limits.started<=? THEN 1 ELSE rate_limits.used+1 END, '
                     'started=CASE WHEN rate_limits.started<=? THEN ? ELSE rate_limits.started END',
                     (bucket, now, now-window, now-window, now))
        row = conn.execute('SELECT used,started FROM rate_limits WHERE bucket=?', (bucket,)).fetchone()
        return int(row[0]) <= maximum, max(1, int(float(row[1])+window-now))


def clear_rate_limit(bucket):
    key=hashlib.sha256(bucket.encode()).hexdigest()
    with transaction() as conn:
        conn.execute('DELETE FROM rate_limits WHERE bucket=?',(key,))


def session_version(user_id):
    with transaction(user_id) as conn:
        row = conn.execute('SELECT auth_version FROM users WHERE id=? AND active=1', (user_id,)).fetchone()
        return int(row[0]) if row else None


def issue_recovery(user_id, expires_seconds=1800):
    code = secrets.token_urlsafe(32)
    with transaction(user_id) as conn:
        conn.execute('UPDATE recovery_codes SET used=1 WHERE user_id=?', (user_id,))
        conn.execute('INSERT INTO recovery_codes(digest,user_id,expires) VALUES(?,?,?)',
                     (hashlib.sha256(code.encode()).hexdigest(), user_id, time.time()+expires_seconds))
    return code


def reset_password(username, code, password):
    if len(password) < 12 or len(password) > 256 or len(code) > 256:
        return False
    from werkzeug.security import generate_password_hash
    password_hash = generate_password_hash(password, method='scrypt')
    with transaction() as conn:
        digest = hashlib.sha256(code.encode()).hexdigest()
        row = conn.execute('SELECT r.user_id FROM recovery_codes r JOIN users u ON u.id=r.user_id '
                           'WHERE r.digest=? AND r.used=0 AND r.expires>? AND u.username=? AND u.active=1',
                           (digest, time.time(), username.strip().lower())).fetchone()
        if not row:
            return False
        conn.execute('UPDATE users SET password_hash=?,auth_version=auth_version+1 WHERE id=?',
                     (password_hash, row[0]))
        conn.execute('UPDATE recovery_codes SET used=1 WHERE user_id=?', (row[0],))
    return True


class LimitError(Exception):
    def __init__(self, message, status=429):
        self.status = status
        super().__init__(message)


def begin_task(user_id, key, fingerprint, kind):
    now = time.time()
    with transaction() as conn:
        prior = conn.execute('SELECT task_id,fingerprint,state,response,http_status FROM ai_tasks '
                             'WHERE user_id=? AND idempotency_key=?', (user_id, key)).fetchone()
        if prior:
            if prior[1] != fingerprint:
                raise LimitError('同一请求标识不能用于不同内容', 409)
            if prior[2] == 'running':
                raise LimitError('任务正在处理，请稍后查询任务状态', 409)
            return prior[0], json.loads(prior[3] or '{}'), prior[4] or 502
        # Expired requests are never silently sent again: provider outcome may be unknown.
        conn.execute("UPDATE ai_tasks SET state='interrupted',updated=? WHERE state='running' AND updated<?",
                     (now, now-900))
        running = conn.execute("SELECT COUNT(*) FROM ai_tasks WHERE state='running' AND user_id=?", (user_id,)).fetchone()[0]
        total_running = conn.execute("SELECT COUNT(*) FROM ai_tasks WHERE state='running'").fetchone()[0]
        if running or total_running >= int(os.environ.get('AI_MAX_CONCURRENT', '4')):
            raise LimitError('当前有任务处理中，请稍后再试')
        count = conn.execute('SELECT COUNT(*) FROM ai_tasks WHERE user_id=? AND day=?', (user_id, day())).fetchone()[0]
        if count >= int(os.environ.get('AI_DAILY_TASKS', '20')):
            raise LimitError('今日 AI 任务额度已用完')
        task_id = secrets.token_hex(16)
        conn.execute('INSERT INTO ai_tasks(task_id,user_id,idempotency_key,fingerprint,kind,day,state,created,updated) '
                     "VALUES(?,?,?,?,?,?,'running',?,?)", (task_id,user_id,key,fingerprint,kind,day(),now,now))
        return task_id, None, None


def finish_task(task_id, response, status):
    with transaction() as conn:
        conn.execute('UPDATE ai_tasks SET state=?,response=?,http_status=?,updated=? WHERE task_id=?',
                     ('succeeded' if status < 400 else 'failed', json.dumps(response, ensure_ascii=False), status,
                      time.time(), task_id))


def task_status(user_id, task_id):
    with transaction(user_id) as conn:
        row=conn.execute('SELECT task_id,kind,state,created,updated,http_status FROM ai_tasks '
                         'WHERE user_id=? AND task_id=?',(user_id,task_id)).fetchone()
        if not row:return None
        names=('task_id','kind','state','created','updated','http_status')
        return dict(zip(names,row.values() if isinstance(row,dict) else row))


def start_attempt(task_id, user_id):
    with transaction(user_id) as conn:
        if not conn.execute('SELECT 1 FROM users WHERE id=? AND active=1',(user_id,)).fetchone():
            raise LimitError('账号已失效',401)
        used = conn.execute('SELECT COUNT(*) FROM ai_attempts WHERE user_id=? AND day=?', (user_id,day())).fetchone()[0]
        if used >= int(os.environ.get('AI_DAILY_CALLS', '60')):
            raise LimitError('今日模型调用额度已用完')
        attempt = secrets.token_hex(16)
        conn.execute('INSERT INTO ai_attempts(attempt_id,task_id,user_id,day,state,created) '
                     "VALUES(?,?,?,?,'started',?)", (attempt, task_id,user_id,day(),time.time()))
        return attempt


def daily_calls(user_id):
    with transaction(user_id) as conn:
        row=conn.execute('SELECT COUNT(*) FROM ai_attempts WHERE user_id=? AND day=?',(user_id,day())).fetchone()
        return int(row[0])


def finish_attempt(attempt, state, usage):
    values = usage or {}
    with transaction() as conn:
        conn.execute('UPDATE ai_attempts SET state=?,prompt_tokens=?,completion_tokens=?,total_tokens=? WHERE attempt_id=?',
                     (state,values.get('prompt_tokens'),values.get('completion_tokens'),values.get('total_tokens'),attempt))


def usage(user_id):
    with transaction(user_id) as conn:
        tasks = conn.execute('SELECT task_id,kind,state,created,http_status FROM ai_tasks WHERE user_id=? '
                             'ORDER BY created DESC LIMIT 50', (user_id,)).fetchall()
        attempts = conn.execute('SELECT state,COUNT(*),SUM(total_tokens) FROM ai_attempts WHERE user_id=? '
                                'AND day=? GROUP BY state', (user_id,day())).fetchall()
        call_count=conn.execute('SELECT COUNT(*) FROM ai_attempts WHERE user_id=? AND day=?',
                                (user_id,day())).fetchone()[0]
        return {'day': day(), 'daily_task_limit': int(os.environ.get('AI_DAILY_TASKS','20')),
                'daily_call_limit': int(os.environ.get('AI_DAILY_CALLS','60')),
                'tasks': [dict(zip(('task_id','kind','state','created','http_status'), row.values() if isinstance(row,dict) else row)) for row in tasks],
                'attempts': [{'state': r[0], 'calls': r[1], 'reported_tokens': r[2]} for r in attempts],
                'daily_calls': int(call_count)}
