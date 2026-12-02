"""Server-owned AI configuration and durable request/attempt accounting."""
import hashlib
import json
import os
from contextvars import ContextVar
from functools import wraps

from flask import current_app, g, request
from . import control, db, llm

ACTIVE_CALL = ContextVar('ai_call', default=None)


def server_config():
    provider = os.environ.get('LLM_PROVIDER', 'deepseek')
    return llm.LLMConfig(provider=provider, api_key=llm._env_key(provider),
                         base_url=os.environ.get('LLM_BASE_URL',''), model=os.environ.get('LLM_MODEL',''),
                         timeout=45, max_tokens=2400).resolved()


def endpoint(enabled):
    def decorate(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not enabled():
                return fn(*args,**kwargs)
            data = request.get_json(silent=True)
            if not isinstance(data, dict):
                return {'success':False,'error':'请求必须为 JSON 对象'},400
            if any(data.get(k) for k in ('api_key','provider','model','base_url')):
                return {'success':False,'error':'账号模式的模型由平台提供，请刷新页面'},400
            if not llm.has_key(server_config()):
                return {'success':False,'error':'管理员尚未配置模型服务'},503
            if len(json.dumps(data,ensure_ascii=False)) > 16000:
                return {'success':False,'error':'AI 输入过长，请缩短后重试'},413
            key = request.headers.get('Idempotency-Key','')
            if not 16 <= len(key) <= 128:
                return {'success':False,'error':'缺少有效请求标识'},400
            fingerprint=hashlib.sha256((request.path+json.dumps(data,sort_keys=True,ensure_ascii=False)).encode()).hexdigest()
            try:
                task_id, prior, status=control.begin_task(db.current_user_id(),key,fingerprint,request.endpoint)
            except control.LimitError as exc:
                return {'success':False,'error':str(exc)},exc.status
            if prior is not None:
                return prior,status
            try:
                if control.daily_calls(db.current_user_id()) >= int(os.environ.get('AI_DAILY_CALLS','60')):
                    payload={'success':False,'error':'今日模型调用额度已用完','task_id':task_id}
                    control.finish_task(task_id,payload,429)
                    return payload,429
            except control.LimitError as exc:
                payload={'success':False,'error':str(exc),'task_id':task_id}
                control.finish_task(task_id,payload,exc.status)
                return payload,exc.status
            token=ACTIVE_CALL.set((task_id,db.current_user_id()))
            try:
                response=current_app.make_response(fn(*args,**kwargs))
                payload=response.get_json() or {'success':False,'error':'模型处理失败'}
                if response.status_code>=500:
                    payload={'success':False,'error':'模型服务暂不可用，请稍后重试'}
                payload['task_id']=task_id
                control.finish_task(task_id,payload,response.status_code)
                return payload,response.status_code
            except control.LimitError as exc:
                payload={'success':False,'error':str(exc),'task_id':task_id}
                control.finish_task(task_id,payload,exc.status)
                return payload,exc.status
            except Exception:
                payload={'success':False,'error':'任务处理失败，请使用新请求标识重试','task_id':task_id}
                control.finish_task(task_id,payload,502)
                return payload,502
            finally:
                ACTIVE_CALL.reset(token)
        return wrapped
    return decorate


def before_attempt():
    active=ACTIVE_CALL.get()
    return control.start_attempt(*active) if active else None


def after_attempt(attempt, state, usage=None):
    if attempt:
        control.finish_attempt(attempt,state,usage)


class MeteredMock:
    def __init__(self, client):
        self.inner=client
        self.config=client.config
        self.last_usage=None

    def chat(self,*args,**kwargs):
        attempt=before_attempt()
        try:
            value=self.inner.chat(*args,**kwargs)
            self.last_usage=getattr(self.inner,'last_usage',None)
            after_attempt(attempt,'succeeded',self.last_usage)
            return value
        except Exception:
            after_attempt(attempt,'failed')
            raise

    def chat_json(self,*args,**kwargs):
        return llm.parse_json_loose(self.chat(*args,json_mode=True,**kwargs))
