"""Production entry point: validate required settings, then serve with Waitress."""
import os
import sys
from pathlib import Path

bundled=Path(__file__).resolve().parent/'.deps'
if bundled.is_dir(): sys.path.insert(0,str(bundled))


def validate():
    required=['DATABASE_URL','YINGFENG_SESSION_SECRET','YINGFENG_INVITE_CODE',
              'YINGFENG_ALLOWED_HOSTS','BACKUP_ENCRYPTION_KEY','BACKUP_DIRECTORY']
    missing=[key for key in required if not os.environ.get(key)]
    if missing: raise SystemExit('缺少配置: '+', '.join(missing))
    if len(os.environ['YINGFENG_SESSION_SECRET'])<32:
        raise SystemExit('会话密钥至少 32 字符')
    if os.environ['YINGFENG_INVITE_CODE']=='YF-LOCAL-2026':
        raise SystemExit('部署时必须更换本地默认邀请码')
    if os.environ.get('YINGFENG_HTTPS')!='1':
        raise SystemExit('正式服务需设置 YINGFENG_HTTPS=1，并置于可信 HTTPS 代理后')
    if not all(host.strip() for host in os.environ['YINGFENG_ALLOWED_HOSTS'].split(',')):
        raise SystemExit('YINGFENG_ALLOWED_HOSTS 配置无效')
    provider=os.environ.get('LLM_PROVIDER','deepseek').upper()
    if not (os.environ.get('LLM_API_KEY') or os.environ.get(provider+'_API_KEY')):
        raise SystemExit('缺少后端模型 API Key')
    from cryptography.fernet import Fernet
    try:Fernet(os.environ['BACKUP_ENCRYPTION_KEY'].encode())
    except Exception as exc:raise SystemExit('BACKUP_ENCRYPTION_KEY 格式无效') from exc


if __name__=='__main__':
    validate()
    os.environ['YINGFENG_AUTH_ENABLED']='1'
    os.environ['PLATFORM_AI_ENABLED']='1'
    os.environ['YINGFENG_DEBUG']='0'
    from waitress import serve
    from werkzeug.middleware.proxy_fix import ProxyFix
    from app import app
    app.config['TRUSTED_HOSTS']=[h.strip() for h in os.environ['YINGFENG_ALLOWED_HOSTS'].split(',')]
    app.wsgi_app=ProxyFix(app.wsgi_app,x_for=1,x_proto=1,x_host=1)
    serve(app,host='127.0.0.1',port=int(os.environ.get('PORT','5175')),threads=8,max_request_body_size=2*1024*1024)
