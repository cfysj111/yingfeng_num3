"""Local operator tools. Recovery codes must be handed to the verified owner privately."""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from yingfeng import db, control, storage


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest='command',required=True)
    recover=sub.add_parser('issue-recovery')
    recover.add_argument('username')
    sub.add_parser('init')
    args=parser.parse_args()
    db.init_accounts()
    if args.command=='init':
        db.init_db()
        print('数据库初始化完成')
        return
    with control.transaction() as conn:
        row=conn.execute('SELECT id FROM users WHERE username=? AND active=1',(args.username.lower(),)).fetchone()
    if not row or row[0]<=1:
        raise SystemExit('找不到有效账号')
    print(control.issue_recovery(int(row[0])))


if __name__=='__main__':
    main()
