"""Read-only inventory by default; import into an empty PostgreSQL deployment explicitly.

Source databases are opened read-only. Only a fresh target is accepted. All IDs
and version snapshots are retained; sequences are advanced after copying.
"""
import argparse
import hashlib
import json
import os
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from yingfeng import db, storage, control
from sqlalchemy import text


def read_source(path):
    conn=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
    conn.row_factory=sqlite3.Row
    try:
        integrity=conn.execute('PRAGMA integrity_check').fetchone()[0]
        if integrity!='ok':
            raise ValueError('源数据库完整性检查失败')
        names=[r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        tables={name:[dict(row) for row in conn.execute(f'SELECT * FROM "{name}"')] for name in names}
        if 'articles' in tables:
            article_ids={r['id'] for r in tables['articles']}
            for name in ('article_revisions','annotations','favorites','mark_events'):
                if any(row.get('article_id') is not None and row['article_id'] not in article_ids for row in tables.get(name,[])):
                    raise ValueError(f'{name} 存在无效文章关联')
        return tables
    finally:
        conn.close()


def digest(rows):
    # Order-independent but sensitive to every stored field, including revision annotations.
    data=sorted(json.dumps(row,sort_keys=True,ensure_ascii=False) for row in rows)
    return hashlib.sha256('\n'.join(data).encode()).hexdigest()


def inventory(base):
    sources={'yf_accounts':Path(str(base)+'.accounts')}
    sources.update({f'yf_u_{p.name.split(".user-")[-1]}':p for p in base.parent.glob(base.name+'.user-*')
                    if p.name.split('.user-')[-1].isdigit()})
    datasets={schema:read_source(path) for schema,path in sources.items() if path.exists()}
    accounts=datasets.get('yf_accounts',{}).get('users',[])
    active={int(u['id']) for u in accounts if u.get('active',1) and int(u['id'])>1}
    if not accounts:
        raise ValueError('缺少账号数据库；单用户库需先明确归属账号')
    for schema in list(datasets):
        if schema!='yf_accounts' and int(schema.removeprefix('yf_u_')) not in active:
            del datasets[schema]
    if any(f'yf_u_{user}' not in datasets for user in active):
        raise ValueError('有效账号缺少数据文件')
    return datasets


def import_datasets(datasets):
    """One transaction for target schema creation, rows, verification and sequence repair."""
    allowed_accounts={'users','rate_limits','recovery_codes','ai_tasks','ai_attempts'}
    with storage.engine().begin() as conn:
        existing=conn.execute(text("SELECT schema_name FROM information_schema.schemata WHERE left(schema_name,3)='yf_' ")).fetchall()
        if existing:
            raise ValueError('目标存在迎风数据，拒绝覆盖；请使用空数据库')
        public_tables=conn.execute(text("SELECT table_name FROM information_schema.tables WHERE table_schema='public' AND table_type='BASE TABLE'")).fetchall()
        if public_tables:
            raise ValueError('目标 PostgreSQL public schema 必须为空')
        for schema,tables in datasets.items():
            if schema!='yf_accounts' and not __import__('re').fullmatch(r'yf_u_[1-9][0-9]*',schema):
                raise ValueError('无效账号 schema')
            conn.execute(text(f'CREATE SCHEMA "{schema}"'))
            conn.execute(text(f'SET LOCAL search_path TO "{schema}"'))
            if schema=='yf_accounts':
                definitions={
                    'users':'id BIGSERIAL PRIMARY KEY,username TEXT NOT NULL UNIQUE,password_hash TEXT NOT NULL,created_at TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,auth_version INTEGER NOT NULL DEFAULT 1',
                    'schema_migrations':'version TEXT PRIMARY KEY,applied_at TEXT NOT NULL',
                    'rate_limits':'bucket TEXT PRIMARY KEY,started DOUBLE PRECISION NOT NULL,used INTEGER NOT NULL',
                    'recovery_codes':'digest TEXT PRIMARY KEY,user_id INTEGER NOT NULL,expires DOUBLE PRECISION NOT NULL,used INTEGER NOT NULL DEFAULT 0',
                    'ai_tasks':'task_id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,idempotency_key TEXT NOT NULL,fingerprint TEXT NOT NULL,kind TEXT NOT NULL,day TEXT NOT NULL,state TEXT NOT NULL,created DOUBLE PRECISION NOT NULL,updated DOUBLE PRECISION NOT NULL,response TEXT,http_status INTEGER,UNIQUE(user_id,idempotency_key)',
                    'ai_attempts':'attempt_id TEXT PRIMARY KEY,task_id TEXT NOT NULL,user_id INTEGER NOT NULL,day TEXT NOT NULL,state TEXT NOT NULL,created DOUBLE PRECISION NOT NULL,prompt_tokens INTEGER,completion_tokens INTEGER,total_tokens INTEGER'}
                for name,definition in definitions.items():
                    conn.execute(text(f'CREATE TABLE "{name}" ({definition})'))
            else:
                for statement in db.SCHEMA.split(';'):
                    if statement.strip():
                        conn.execute(text(statement.replace('INTEGER PRIMARY KEY AUTOINCREMENT','BIGSERIAL PRIMARY KEY')))
                conn.execute(text("CREATE TABLE IF NOT EXISTS schema_migrations(version TEXT PRIMARY KEY,applied_at TEXT NOT NULL)"))
            permitted=allowed_accounts if schema=='yf_accounts' else set(db.EXPORT_TABLES)|{'meta','dict_cache','schema_migrations'}
            for table,rows in tables.items():
                if table not in permitted:
                    raise ValueError('备份包含未知数据表')
                for row in rows:
                    if not all(__import__('re').fullmatch(r'[a-z_]+',key) for key in row):
                        raise ValueError('无效数据字段')
                    names=list(row)
                    columns=','.join('"'+key+'"' for key in names)
                    parameters=','.join(':'+key for key in names)
                    conn.execute(text(f'INSERT INTO "{table}" ({columns}) VALUES ({parameters})'),row)
                restored=[dict(r) for r in conn.execute(text(f'SELECT * FROM "{table}"')).mappings()]
                # Old account DBs may not yet have new default columns.
                if rows:
                    restored=[{key:row[key] for key in rows[0]} for row in restored]
                if digest(restored)!=digest(rows):
                    raise ValueError(f'数据核对失败: {schema}.{table}')
                if rows and 'id' in rows[0]:
                    conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}','id'),GREATEST(COALESCE(MAX(id),1),1),true) FROM \"{table}\""))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=Path(db.DB_PATH))
    parser.add_argument('--apply',action='store_true')
    args=parser.parse_args()
    datasets=inventory(args.source)
    print(json.dumps({schema:{name:{'rows':len(rows),'sha256':digest(rows)} for name,rows in tables.items()}
                      for schema,tables in datasets.items()},ensure_ascii=False,indent=2))
    if args.apply:
        if not storage.postgres_enabled():
            raise SystemExit('请先设置 DATABASE_URL 为新的空 PostgreSQL 数据库')
        import_datasets(datasets)
        print('迁移和逐字段核对完成；源文件未修改。')


if __name__=='__main__':
    main()
