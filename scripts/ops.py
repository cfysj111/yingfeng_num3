"""Verified snapshots, restore drills, retention and health checks (operator only)."""
import argparse
import json
import os
import sqlite3
import sys
import time
import base64
import urllib.request
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from yingfeng import db, storage, control
from scripts.migrate_sqlite import inventory, digest, import_datasets
from sqlalchemy import text


def backup_key():
    key=os.environ.get('BACKUP_ENCRYPTION_KEY','')
    if not key:
        raise ValueError('设置 BACKUP_ENCRYPTION_KEY 后才能创建或恢复备份')
    from cryptography.fernet import Fernet
    try: return Fernet(key.encode())
    except Exception as exc: raise ValueError('BACKUP_ENCRYPTION_KEY 格式无效') from exc


def alert(event):
    url=os.environ.get('ALERT_WEBHOOK_URL','').strip()
    if not url:return
    payload=json.dumps({'service':'yingfeng','event':event},separators=(',',':')).encode()
    req=urllib.request.Request(url,data=payload,headers={'Content-Type':'application/json'},method='POST')
    try:
        with urllib.request.urlopen(req,timeout=5) as response:
            if response.status>=300:raise ValueError()
    except Exception:
        print(json.dumps({'event':'alert_delivery_failed','type':event}),file=sys.stderr,flush=True)


def snapshot():
    if not storage.postgres_enabled():
        return inventory(Path(db.DB_PATH))
    datasets={}
    # A single MVCC snapshot across accounts and every tenant.
    with storage.engine().connect().execution_options(isolation_level='REPEATABLE READ') as conn:
        conn.execute(text('SET TRANSACTION READ ONLY'))
        schemas=[r[0] for r in conn.execute(text("SELECT schema_name FROM information_schema.schemata WHERE left(schema_name,3)='yf_'"))]
        for schema in schemas:
            import re
            if not re.fullmatch(r'yf_(accounts|u_[1-9][0-9]*)',schema):
                continue
            tables=[r[0] for r in conn.execute(text('SELECT table_name FROM information_schema.tables WHERE table_schema=:s'),{'s':schema})]
            datasets[schema]={name:[dict(r) for r in conn.execute(text(f'SELECT * FROM "{schema}"."{name}"')).mappings()]
                              for name in tables if name!='alembic_version'}
    return datasets


def verify(document):
    if document.get('format')!='yingfeng-server-backup-v1':
        raise ValueError('不是服务器备份')
    for schema,tables in document['data'].items():
        for name,rows in tables.items():
            if digest(rows)!=document['hashes'][schema][name]:
                raise ValueError('备份校验失败')


def load_backup(path):
    raw=path.read_bytes()
    if not raw.startswith(b'YFENC1\n'):
        raise ValueError('备份必须是加密格式')
    try:
        clear=backup_key().decrypt(raw[7:])
        document=json.loads(clear)
    except Exception as exc:
        raise ValueError('备份解密失败，请检查密钥或文件完整性') from exc
    verify(document)
    return document


def backup(directory):
    data=snapshot()
    directory.mkdir(parents=True,exist_ok=True)
    document={'format':'yingfeng-server-backup-v1','created':time.time(),'data':data,
              'hashes':{s:{t:digest(rows) for t,rows in tables.items()} for s,tables in data.items()}}
    verify(document)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    destination=directory/f'backup-{stamp}.json'
    temporary=destination.with_suffix('.tmp')
    encrypted=backup_key().encrypt(json.dumps(document,ensure_ascii=False,separators=(',',':')).encode())
    temporary.write_bytes(b'YFENC1\n'+encrypted)
    os.chmod(temporary,0o600)
    load_backup(temporary)
    temporary.replace(destination)
    days=int(os.environ.get('BACKUP_RETENTION_DAYS','7'))
    for old in directory.glob('backup-*.json'):
        if old!=destination and old.stat().st_mtime<time.time()-max(1,days)*86400:
            old.unlink()
    return destination


def restore_sqlite(document, destination):
    verify(document)
    if destination.exists() or list(destination.parent.glob(destination.name+'*')):
        raise ValueError('恢复目标必须是不存在的新路径')
    destination.parent.mkdir(parents=True,exist_ok=True)
    previous=db.DB_PATH
    db.DB_PATH=str(destination)
    try:
        db.init_accounts()
        for schema,tables in document['data'].items():
            if schema=='yf_accounts':
                path=str(destination)+'.accounts'
            else:
                import re
                if not re.fullmatch(r'yf_u_[1-9][0-9]*',schema):
                    raise ValueError('无效账号')
                token=db.CURRENT_USER.set(int(schema.removeprefix('yf_u_')))
                try:
                    db.init_db()
                finally:
                    db.CURRENT_USER.reset(token)
                path=str(destination)+'.user-'+schema.removeprefix('yf_u_')
            conn=sqlite3.connect(path)
            try:
                existing={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                for table,rows in tables.items():
                    if table not in existing:
                        raise ValueError('未知恢复表')
                    conn.execute(f'DELETE FROM "{table}"')
                    for row in rows:
                        keys=list(row)
                        columns=','.join('"'+key+'"' for key in keys)
                        placeholders=','.join('?' for _ in keys)
                        conn.execute(f'INSERT INTO "{table}" ({columns}) VALUES ({placeholders})',list(row.values()))
                    conn.row_factory=sqlite3.Row
                    restored=[dict(row) for row in conn.execute(f'SELECT * FROM "{table}"')]
                    if digest(restored)!=digest(rows):
                        raise ValueError('恢复后字段核对失败')
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
    finally:
        db.DB_PATH=previous


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='command',required=True)
    for command in ('backup','backup-loop'):
        p=sub.add_parser(command)
        p.add_argument('--directory',type=Path,default=Path(os.environ.get('BACKUP_DIRECTORY','ops-backups')))
    restore=sub.add_parser('restore')
    restore.add_argument('file',type=Path)
    restore.add_argument('--sqlite-target',type=Path)
    check=sub.add_parser('check')
    check.add_argument('--url',default='http://127.0.0.1:5175')
    args=parser.parse_args()
    if args.command=='check':
        try:
            with urllib.request.urlopen(args.url+'/health/ready',timeout=10) as response:
                if response.status!=200: raise ValueError()
            print(json.dumps({'event':'health','status':'ready'}))
        except Exception:
            print(json.dumps({'event':'alert','type':'health_check_failed'}),file=sys.stderr)
            alert('health_check_failed')
            raise SystemExit(1)
    elif args.command=='restore':
        document=load_backup(args.file)
        if args.sqlite_target:
            if storage.postgres_enabled():
                raise SystemExit('SQLite 演练请清空 DATABASE_URL')
            restore_sqlite(document,args.sqlite_target)
        else:
            import_datasets(document['data'])
        print('恢复成功，全部字段核对通过')
    else:
        while True:
            try:
                print(json.dumps({'event':'backup_verified','file':str(backup(args.directory))}),flush=True)
            except Exception:
                print(json.dumps({'event':'alert','type':'backup_failed'}),file=sys.stderr,flush=True)
                alert('backup_failed')
                if args.command=='backup': raise SystemExit(1)
            if args.command=='backup': break
            time.sleep(int(os.environ.get('BACKUP_INTERVAL_SECONDS','86400')))


if __name__=='__main__':
    main()
