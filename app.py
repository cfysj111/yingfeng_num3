# -*- coding: utf-8 -*-
"""迎风三号 · 语境单词记忆 —— Flask 后端。

第 1 周的范围：能读、能标、能查、能导出。

    GET  /                      阅读器
    GET  /queue                 待学（单词 + 短语 / 句子）
    GET  /wordbank              单词库（已掌握 / 未掌握 / 全部单词）
    GET  /favorites             收藏（单词 / 短语 / 句子）
    GET  /settings              设置

    GET  /api/bootstrap         页面初始化要用的一切
    GET  /api/articles          文章列表
    POST /api/articles          新增文章（粘贴 / 导入）
    GET  /api/articles/<id>     文章详情（含分词与已有标注）
    DEL  /api/articles/<id>     删除文章
    POST /api/articles/<id>/finish   标记"读完了"
    POST /api/annotate          标注 / 取消 / 收藏
    GET  /api/queue             待学（单词按状态分组 + 短语列表）
    GET  /api/wordbank          单词库（三视图 / 搜索 / 分页）
    POST /api/wordbank/master   队列里点「已掌握」
    POST /api/wordbank/mark     单词库里点「标记」
    POST /api/wordbank/action   单词库卡片：掌握 / 未掌握 / 标记
    GET  /api/favorites         收藏列表
    POST /api/favorites/add     收藏短语 / 句子（单词也可）
    POST /api/favorites/remove  删除收藏（按 id 或 词 + 句）
    GET  /api/phrases           待学短语 / 句子列表
    POST /api/phrases           加入 / 移出待学短语
    GET  /api/lookup            查词
    POST /api/explain           词在句中的意思 / 整句翻译 / 短语含义（mode）
    POST /api/settings          保存设置
    GET  /api/export            导出全部数据
    POST /api/import            导入数据
    POST /api/generate          生成一篇新文章（第 2 周功能，先接上）

安全约定：**API Key 永远只存在浏览器 localStorage 里**，
随请求体发给后端转瞬即用，不落库、不写日志。
"""

from __future__ import annotations

import json
import hmac
import os
import re
import sqlite3
import sys
import threading
import time
import webbrowser
from datetime import timedelta
from typing import Optional

from flask import Flask, jsonify, request, render_template, Response, session, redirect, url_for, g
from werkzeug.exceptions import HTTPException

from yingfeng import checker as checker_mod
from yingfeng import db, dicts, freq, generator, lemma as lemma_mod
from yingfeng import llm as llm_mod, prompts, control, storage, ai_service
from yingfeng import states, tokenizer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_PATH = os.path.join(BASE_DIR, "data", "sample_article.txt")

# 改代码后记得改这个标记：页面和启动横幅都会显示它，
# 用来判断浏览器连上的是不是最新代码（而不是一个旧的后台进程）。
APP_BUILD = "v2.6 · 2026-12-13"

app = Flask(__name__)
app.json.ensure_ascii = False
app.config["JSON_SORT_KEYS"] = False
AUTH_ENABLED = os.environ.get("YINGFENG_AUTH_ENABLED", "0") == "1"
PLATFORM_AI_ENABLED = os.environ.get('PLATFORM_AI_ENABLED','0')=='1'
DEFAULT_INVITE_CODE = "YF-LOCAL-2026"
SESSION_SECRET_PATH = os.path.join(BASE_DIR, ".session-secret")
LOGIN_FAILURES = {}
LOGIN_WINDOW_SECONDS = 300
LOGIN_MAX_FAILURES = 5


def _local_session_secret() -> str:
    """会话密钥落盘：重启或多开时用同一把，已经打开的登录表单不会莫名作废。"""
    try:
        with open(SESSION_SECRET_PATH, "r", encoding="utf-8") as handle:
            saved = handle.read().strip()
        if len(saved) >= 32:
            return saved
    except OSError:
        pass
    from secrets import token_urlsafe
    saved = token_urlsafe(48)
    try:
        with open(SESSION_SECRET_PATH, "w", encoding="utf-8") as handle:
            handle.write(saved)
    except OSError:
        pass
    return saved


def invite_code() -> str:
    return (os.environ.get("YINGFENG_INVITE_CODE") or DEFAULT_INVITE_CODE).strip()


def legacy_owner_id() -> Optional[int]:
    """旧版浏览器配置该归谁：第一个真实账号（它接管了旧的单用户数据）。"""
    if not AUTH_ENABLED:
        return None
    try:
        return db.first_invited_user_id()
    except sqlite3.Error:
        return None


app.secret_key = os.environ.get("YINGFENG_SESSION_SECRET") or _local_session_secret()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  MAX_CONTENT_LENGTH=2 * 1024 * 1024, PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
                  SESSION_COOKIE_SECURE=os.environ.get("YINGFENG_HTTPS", "0") == "1")

if AUTH_ENABLED:
    db.init_accounts()
else:
    db.init_db()


#: CSRF 用"双提交 cookie"：表单里的 token 与浏览器 cookie 里的 token 比对。
#: 不用 session 存 token，是因为 session 依赖签名密钥——服务重启换了密钥、
#: 页面被缓存、或浏览器没带上 session cookie 时，token 就丢了，用户只会看到
#: "表单已过期"，怎么刷新都进不去。cookie 与页面是同一次响应发出的，天然一致。
CSRF_COOKIE = "yf_csrf"


def csrf_token() -> str:
    token = (request.cookies.get(CSRF_COOKIE) or "").strip()
    if len(token) >= 20:
        return token
    # 同一次请求里可能被调用两次（路由 + 模板上下文），必须返回同一个值，
    # 否则表单里写 A、cookie 里存 B，永远对不上。
    token = getattr(g, "new_csrf", None)
    if token:
        return token
    from secrets import token_urlsafe
    token = token_urlsafe(32)
    g.new_csrf = token
    return token


def csrf_ok(submitted) -> bool:
    expected = (request.cookies.get(CSRF_COOKIE) or "").strip()
    return bool(expected) and hmac.compare_digest(str(submitted or ""), expected)


def csrf_error_message() -> str:
    """区分两种失败：没带 cookie（浏览器没存）还是 token 过期（页面放旧了）。"""
    if not (request.cookies.get(CSRF_COOKIE) or "").strip():
        return "浏览器没有带上 cookie，请允许本站保存 cookie 后重试（不要用无痕窗口）"
    return "表单已过期，请刷新后重试"


@app.after_request
def attach_csrf_cookie(response):
    token = getattr(g, "new_csrf", None)
    if token:
        response.set_cookie(CSRF_COOKIE, token, max_age=60 * 60 * 24 * 30,
                            httponly=True, samesite="Lax",
                            secure=os.environ.get("YINGFENG_HTTPS", "0") == "1")
    if request.path.startswith('/api/') or request.path=='/login':
        response.headers['Cache-Control']='no-store'
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Frame-Options']='DENY'
    response.headers['Referrer-Policy']='same-origin'
    if response.status_code>=500:
        app.logger.error(json.dumps({'event':'alert','type':'request_failed','status':response.status_code,
                                     'route':request.url_rule.rule if request.url_rule else 'unknown'}))
    return response


@app.errorhandler(Exception)
def safe_error(exc):
    if isinstance(exc,HTTPException):
        return fail('请求无效或超过大小限制',exc.code)
    # Never log bodies, credentials, model responses, DB URLs or exception text.
    app.logger.error(json.dumps({'event':'internal_error','type':type(exc).__name__}))
    return fail('服务暂时不可用，请稍后重试',500)


@app.before_request
def authenticate_request():
    if not AUTH_ENABLED:
        return
    if request.method in ('POST','PUT','PATCH','DELETE'):
        origin=request.headers.get('Origin')
        if (origin and origin != request.host_url.rstrip('/')) or request.headers.get('Sec-Fetch-Site')=='cross-site':
            return fail('请从本站页面提交请求',403)
    if request.endpoint in ("login", "auth_login", "auth_register", "auth_recover", "auth_csrf", "static", "health_live", "health_ready"):
        return
    if request.path.startswith("/api/") and request.method in ("POST", "PUT", "DELETE") \
            and request.mimetype != "application/json":
        return fail("写入接口只接受 JSON 请求", 415)
    user_id = session.get("user_id")
    if user_id and control.session_version(int(user_id)) != session.get('auth_version', 1):
        session.clear()
        user_id = None
    if not user_id:
        if request.path.startswith("/api/"):
            return fail("请先登录", 401)
        return redirect(url_for("login"))
    g.user_token = db.CURRENT_USER.set(int(user_id))


@app.teardown_request
def reset_user_context(_error=None):
    token = getattr(g, "user_token", None)
    if token is not None:
        db.CURRENT_USER.reset(token)


@app.route("/login", methods=["GET"])
def login():
    return render_template("login.html", csrf=csrf_token())


@app.route("/api/auth/csrf")
def auth_csrf():
    """页面放太久、token 对不上时，前端可以换一张新表再来一次。"""
    return ok(csrf=csrf_token())


@app.route("/api/auth/register", methods=["POST"])
def auth_register():
    if not AUTH_ENABLED:
        return fail("账号模式未启用", 404)
    data = body()
    if not csrf_ok(data.get("csrf")):
        return fail(csrf_error_message(), 400)
    permitted, wait = control.rate_limit('register:' + (request.remote_addr or ''), 10, 300)
    if not permitted:
        return fail('注册过于频繁，请稍后重试', 429, retry_after=wait)
    invite = invite_code()
    if not invite or not hmac.compare_digest(str(data.get("invite") or ""), invite):
        return fail("邀请码无效", 403)
    username = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    if not re.fullmatch(r"[a-z0-9_]{3,32}", username):
        return fail("用户名只能用 3–32 位小写字母、数字或下划线", 400)
    if not 12 <= len(password) <= 256:
        return fail("密码需为 12–256 位", 400)
    user_id = db.create_user(username, password)
    if user_id is None:
        return fail("这个用户名已经被占用了", 400)
    if db.registered_user_count() == 1:
        db.adopt_local_database(user_id)
    token = db.CURRENT_USER.set(user_id)
    try:
        db.init_db()
    finally:
        db.CURRENT_USER.reset(token)
    session.clear()
    session["user_id"] = user_id
    session["username"] = username
    session['auth_version'] = control.session_version(user_id)
    session.permanent = True
    return ok()


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    if not AUTH_ENABLED:
        return fail("账号模式未启用", 404)
    data = body()
    if not csrf_ok(data.get("csrf")):
        return fail(csrf_error_message(), 400)
    username = str(data.get("username") or "").strip()
    if len(str(data.get('password') or '')) > 256 or len(username) > 32:
        return fail('账号或密码长度无效', 400)
    account_bucket='login:' + (request.remote_addr or '') + ':' + username.lower()
    permitted, wait = control.rate_limit(account_bucket, 5, 300, consume=False)
    ip_permitted, _ = control.rate_limit('login-ip:' + (request.remote_addr or ''), 30, 300)
    if not permitted or not ip_permitted:
        return fail('登录尝试过多，请稍后重试', 429, retry_after=wait)
    user_id = db.authenticate_user(username, str(data.get("password") or ""))
    if user_id is None:
        control.rate_limit(account_bucket,5,300)
        return fail("用户名或密码错误", 401)
    control.clear_rate_limit(account_bucket)
    session.clear()
    session["user_id"] = user_id
    session["username"] = username.lower()
    session['auth_version'] = control.session_version(user_id)
    session.permanent = True
    return ok()


@app.route('/api/auth/recover', methods=['POST'])
def auth_recover():
    if not AUTH_ENABLED:
        return fail('账号模式未启用',404)
    data = body()
    if not csrf_ok(data.get('csrf')):
        return fail(csrf_error_message(),400)
    allowed, wait = control.rate_limit('recovery:' + (request.remote_addr or ''), 5, 300)
    if not allowed:
        return fail('恢复尝试过多，请稍后重试',429,retry_after=wait)
    if not control.reset_password(str(data.get('username') or ''),str(data.get('recovery_code') or ''),str(data.get('password') or '')):
        return fail('恢复码无效、已使用或已过期，或新密码长度不符合要求',400)
    session.clear()
    return ok()


@app.route('/api/usage')
def api_usage():
    if not AUTH_ENABLED:
        return ok(usage=None)
    return ok(usage=control.usage(db.current_user_id()))


@app.route('/api/tasks/<task_id>')
def api_task_status(task_id):
    if not re.fullmatch(r'[a-f0-9]{32}',task_id):
        return fail('任务不存在',404)
    item=control.task_status(db.current_user_id(),task_id) if AUTH_ENABLED else None
    return ok(task=item) if item else fail('任务不存在',404)


@app.route('/health/live')
def health_live():
    return ok(status='alive',build=APP_BUILD)


@app.route('/health/ready')
def health_ready():
    try:
        conn=storage.connect_accounts(db._accounts_path()) if AUTH_ENABLED else db.get_conn()
        try:
            conn.execute('SELECT 1')
        finally:
            conn.close()
        return ok(status='ready')
    except Exception:
        return fail('数据库暂不可用',503)


@app.route("/api/auth/delete", methods=["POST"])
def auth_delete():
    if not AUTH_ENABLED:
        return fail("账号模式未启用", 404)
    data = body()
    if not csrf_ok(data.get("csrf")):
        return fail(csrf_error_message(), 400)
    user_id = int(session.get("user_id") or 0)
    if user_id <= 1 or not db.authenticate_user(session.get("username", ""), str(data.get("password") or "")) == user_id:
        return fail("当前密码不正确", 403)
    db.delete_user(user_id)
    session.clear()
    return ok(deleted=True)


@app.route("/logout", methods=["POST"])
def logout():
    if not csrf_ok(request.form.get("csrf")):
        return fail(csrf_error_message(), 400)
    session.clear()
    return redirect(url_for("login"))


@app.context_processor
def auth_template_context():
    return {"auth_enabled": AUTH_ENABLED, "auth_csrf": csrf_token(),
            "platform_ai": PLATFORM_AI_ENABLED,
            "current_username": session.get("username") or db.username_of(session.get("user_id") or 0)}


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def ok(**kw):
    payload = {"success": True}
    payload.update(kw)
    return jsonify(payload)


def fail(message: str, status: int = 400, **kw):
    payload = {"success": False, "error": message}
    payload.update(kw)
    return jsonify(payload), status


def model_config(**kwargs):
    return ai_service.server_config() if PLATFORM_AI_ENABLED else llm_mod.resolve_config(**kwargs)


def body() -> dict:
    value = request.get_json(silent=True)
    return value if isinstance(value, dict) else {}


def load_sample_text() -> str:
    if os.path.exists(SAMPLE_PATH):
        try:
            with open(SAMPLE_PATH, "r", encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            pass
    return ""


def article_payload(article: dict) -> dict:
    """给阅读器的完整数据：原文 + token 序列 + 已有标注 + 段落区间。"""
    text = article.get("content", "")
    tokens = tokenizer.tokenize(text)
    annotations = db.get_annotations(article["id"])
    return {
        "article": {k: v for k, v in article.items() if k != "content"},
        "text": text,
        "tokens": [
            {"i": t.i, "s": t.surface, "l": t.lemma, "a": t.start, "b": t.end,
             "w": 1 if t.is_word else 0}
            for t in tokens
        ],
        "paragraphs": tokenizer.split_paragraphs(text),
        "annotations": annotations,
        "reviews": db.article_reviews(article["id"]),
        "word_count": tokenizer.count_words(text),
    }


def state_after(event_action: str, lemma: str, **kw) -> Optional[dict]:
    """执行状态迁移并落库。"""
    current = db.get_state(lemma)
    if event_action == "unknown":
        new_state = states.on_mark_unknown(current, lemma)
    elif event_action == "unmark":
        new_state = states.on_unmark(current, lemma)
    elif event_action == "exposure":
        new_state = states.on_exposure(current, lemma, bool(kw.get("marked")))
    elif event_action in ("review_correct", "review_unsure"):
        new_state = states.on_review(current, lemma, event_action == "review_correct")
    else:
        return current
    db.upsert_state(new_state)
    return new_state


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
@app.route("/")
def page_home():
    """封面：四个入口。旧的 /?words=a,b 深链仍可直接落到阅读页。"""
    words = (request.args.get("words") or "").strip()
    if words:
        return redirect(url_for("page_reader", words=words))
    return render_template("home.html", active="")


@app.route("/read")
def page_reader():
    return render_template("reader.html", active="reader")


@app.route("/words")
def page_words():
    """单词：待学单词 + 单词库，两个分栏共用一页。"""
    return render_template("words.html", active="words")


@app.route("/queue")
def page_queue():
    """旧地址保留，跳到单词页的待学分栏。"""
    return redirect(url_for("page_words", pane="queue"))


@app.route("/wordbank")
def page_wordbank():
    """旧地址保留，跳到单词页的单词库分栏。"""
    return redirect(url_for("page_words", pane="wordbank"))


@app.route("/favorites")
def page_favorites():
    return render_template("favorites.html", active="favorites")


@app.route("/settings")
def page_settings():
    return render_template("settings.html", active="settings")


# ---------------------------------------------------------------------------
# 初始化 / 设置
# ---------------------------------------------------------------------------
@app.route("/api/bootstrap")
def api_bootstrap():
    reg = freq.load_registry()
    settings = db.get_settings()
    selected = db.selected_lists()
    pool = reg.candidates(selected) if selected else []
    return ok(
        build=APP_BUILD,
        user_id=db.current_user_id(),
        username=session.get("username") or db.username_of(session.get("user_id") or 0),
        auth_enabled=AUTH_ENABLED,
        platform_ai=PLATFORM_AI_ENABLED,
        legacy_owner_id=legacy_owner_id(),
        settings=settings,
        lists=reg.list_meta(),
        selected_lists=selected,
        pool_size=len(pool),
        has_wordlists=bool(reg.ranks or reg.lists),
        stats=db.stats(),
        status_labels=states.STATUS_LABELS,
        default_provider=llm_mod.PROVIDERS.get(settings.get("llm_provider", "deepseek"), {}),
        providers=list(llm_mod.PROVIDERS.keys()),
    )


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "GET":
        return ok(settings=db.get_settings())
    data = body()
    allowed = {"lists", "difficulty", "target_count"} if PLATFORM_AI_ENABLED else {
        "lists", "llm_provider", "llm_model", "llm_base_url", "difficulty", "target_count"}
    values = {k: v for k, v in data.items() if k in allowed}
    if "lists" in values and isinstance(values["lists"], list):
        values["lists"] = ",".join(values["lists"])
    db.set_settings(values)
    return ok(settings=db.get_settings())


# ---------------------------------------------------------------------------
# 文章
# ---------------------------------------------------------------------------
@app.route("/api/articles", methods=["GET", "POST"])
def api_articles():
    if request.method == "GET":
        return ok(articles=db.list_articles())

    data = body()
    content = (data.get("content") or "").strip()
    if not content:
        return fail("文章内容不能为空")
    if len(content) > 60000:
        return fail("文章太长（超过 6 万字符），请拆开导入")

    title = (data.get("title") or "").strip() or _guess_title(content)
    article_id, duplicate = db.create_article(
        title=title,
        content=content,
        source=(data.get("source") or "paste"),
        targets=data.get("targets") or [],
        meta=data.get("meta") or {},
    )
    return ok(id=article_id, duplicate=duplicate, title=title)


@app.route("/api/articles/<int:article_id>", methods=["GET", "PUT", "DELETE"])
def api_article(article_id: int):
    if request.method == "DELETE":
        removed = db.delete_article(article_id)
        if not removed:
            return fail("文章不存在", 404)
        return ok()

    if request.method == "PUT":
        data = body()
        title = (data.get("title") or "").strip()
        content = (data.get("content") or "").strip()
        if not content:
            return fail("文章内容不能为空")
        if len(content) > 60000:
            return fail("文章太长（超过 6 万字符），请拆开编辑")
        try:
            old_marks = db.get_annotations(article_id)
            article = db.update_article(article_id, title or _guess_title(content), content)
        except sqlite3.IntegrityError:
            return fail("已有相同正文的文章，请直接打开该文章", 409)
        if article is None:
            return fail("文章不存在", 404)
        _restore_annotations(article_id, content, old_marks)
        return ok(article=article)

    article = db.get_article(article_id)
    if article is None:
        return fail("文章不存在", 404)
    db.touch_article(article_id)
    return ok(**article_payload(article))


def _record_finish_mastery(article_id: int, article: dict) -> None:
    """读完一篇文章后同步单词库。

    规则：文章里出现、属于所选词表范围、且没有被标记的词记为已掌握；
    被标记的词若此前在已掌握里则撤回来（"标记为不认识"优先）。
    不在范围内的词不会因为读文章被写进已掌握，但硬掌握的外来词仍保留。
    """
    in_range = set(freq.words_in(db.selected_lists()))
    if not in_range:
        return
    marked = {item["lemma"] for item in db.get_annotations(article_id)}
    words: set[str] = set()
    for token in tokenizer.tokenize(article.get("content", "")):
        if not token.is_word:
            continue
        word = lemma_mod.normalize(token.lemma or token.surface)
        if word:
            words.add(word)
    db.add_mastered((words & in_range) - marked, source="article")
    db.remove_mastered(words & marked)


@app.route("/api/articles/<int:article_id>/finish", methods=["POST"])
def api_finish(article_id: int):
    data = body()
    before = db.get_article(article_id)
    if before is None:
        return fail("文章不存在", 404)
    if not db.finish_article(article_id, int(data.get("seconds") or 0)):
        return fail("文章不存在", 404)
    if not before.get("finished_at") and before.get("source") == "generated":
        marked = {item["lemma"] for item in db.get_annotations(article_id)}
        actual = checker_mod.check(before["content"], before.get("targets") or [],
                                   checker_mod.CheckConfig(allow_family=False))
        covered = {item.target for item in actual.matches if item.mode in ("exact", "inflection")}
        for word in dict.fromkeys(before.get("targets") or []):
            if " " in word.strip():
                continue          # 短语不是单词，不写曝光事件
            word = lemma_mod.normalize(word)
            if not word or word not in covered or db.has_article_exposure(article_id, word):
                continue
            db.log_event(word, "exposure", article_id, source="generated", marked=word in marked)
            state_after("exposure", word, marked=word in marked)
    if not before.get("finished_at"):
        _record_finish_mastery(article_id, before)
    return ok()


@app.route("/api/articles/<int:article_id>/progress", methods=["POST"])
def api_article_progress(article_id: int):
    position = body().get("position", 0)
    try:
        position = max(0, min(int(position), 10_000_000))
    except (TypeError, ValueError):
        return fail("阅读位置格式无效")
    return ok() if db.save_read_position(article_id, position) else fail("文章不存在", 404)


@app.route("/api/articles/<int:article_id>/revisions")
def api_article_revisions(article_id: int):
    if db.get_article(article_id, with_content=False) is None:
        return fail("文章不存在", 404)
    return ok(revisions=db.article_revision_list(article_id))


@app.route("/api/articles/<int:article_id>/revisions/<int:revision_no>")
def api_article_revision(article_id: int, revision_no: int):
    if db.get_article(article_id, with_content=False) is None:
        return fail("文章不存在", 404)
    revision = db.get_article_revision(article_id, revision_no)
    return ok(revision=revision) if revision else fail("文章版本不存在", 404)


@app.route("/api/articles/<int:article_id>/reopen", methods=["POST"])
def api_reopen(article_id: int):
    conn = db.get_conn()
    try:
        cur = conn.execute(
            "UPDATE articles SET finished_at = NULL, read_seconds = 0 WHERE id = ?",
            (article_id,))
        conn.commit()
        if not cur.rowcount:
            return fail("文章不存在", 404)
        return ok()
    finally:
        conn.close()


@app.route("/api/sample", methods=["POST"])
def api_sample():
    text = load_sample_text()
    if not text:
        return fail("示例文章缺失（data/sample_article.txt）", 500)
    title = "示例 · The Bakery on the Corner"
    article_id, duplicate = db.create_article(title=title, content=text, source="sample")
    return ok(id=article_id, duplicate=duplicate, title=title)


def _guess_title(content: str) -> str:
    first_line = content.strip().splitlines()[0] if content.strip() else ""
    first_line = first_line.strip()
    if 0 < len(first_line) <= 60:
        return first_line
    words = content.split()[:8]
    return " ".join(words) + "…" if words else "未命名文章"


# ---------------------------------------------------------------------------
# 标注
# ---------------------------------------------------------------------------
@app.route("/api/annotate", methods=["POST"])
def api_annotate():
    data = body()
    action = (data.get("action") or "").strip()
    article_id = data.get("article_id")
    lemma = lemma_mod.normalize(data.get("lemma") or "")
    surface = (data.get("surface") or "").strip()
    char_start = int(data.get("char_start") if data.get("char_start") is not None else -1)
    char_end = int(data.get("char_end") if data.get("char_end") is not None else -1)
    sentence = (data.get("sentence") or "").strip()

    if action not in ("unknown", "unmark", "favorite", "unfavorite", "remove_from_queue"):
        return fail("未知的标注动作")
    if not lemma:
        return fail("缺少单词")

    article = db.get_article(article_id) if article_id else None
    title = article["title"] if article else ""
    source = article["source"] if article else ""

    if action == "remove_from_queue":
        db.remove_word_annotations(lemma)
        db.log_event(lemma, "remove_from_queue", source="queue")
        # 走重放而不是直接改状态：移出事件同时是历史的分界线，
        # 保证"移出 → 再标注 → 再取消"不会把旧状态翻出来。
        state = db.replay_word_state(lemma)
        return ok(state=state, marked=False, favorite=_is_favorite(lemma))

    if action in ("unknown", "unmark") and article is None:
        return fail("文章不存在", 404)

    # 句子由前端算好传过来；万一没传（或从队列直接操作），后端补上
    if not sentence and article and char_start >= 0:
        sentence = tokenizer.sentence_at(article.get("content", ""), char_start, char_end)

    if action == "unknown":
        if _is_marked(article_id, lemma):
            return ok(state=db.get_state(lemma), marked=True, favorite=_is_favorite(lemma))
        db.add_annotation(article_id, lemma, surface, char_start, char_end, sentence)
        db.log_event(lemma, "unknown", article_id, surface, char_start, char_end, sentence, source)
        # 重新标记为生词：此前在「已掌握」里的话要撤回来，避免两个状态打架。
        db.remove_mastered([lemma])
        state = state_after("unknown", lemma)
        return ok(state=state, marked=True, favorite=_is_favorite(lemma))

    if action == "unmark":
        if not _is_marked(article_id, lemma):
            return ok(state=db.get_state(lemma), marked=False, favorite=_is_favorite(lemma))
        db.remove_annotation(article_id, lemma)
        event = "soft_known" if article.get("finished_at") else "unmark_pending"
        db.log_event(lemma, event, article_id, surface, char_start, char_end, sentence, source)
        state = db.replay_word_state(lemma)
        return ok(state=state, marked=False, favorite=_is_favorite(lemma))

    if action == "favorite":
        db.add_favorite(lemma, surface, sentence, article_id, title)
        db.log_event(lemma, "favorite", article_id, surface, char_start, char_end, sentence, source)
        return ok(marked=_is_marked(article_id, lemma), favorite=True)

    if action == "unfavorite":
        db.remove_favorite(lemma, sentence or None)
        db.log_event(lemma, "unfavorite", article_id, surface, char_start, char_end, sentence, source)
        return ok(marked=_is_marked(article_id, lemma), favorite=False)


@app.route("/api/review", methods=["POST"])
def api_review():
    data = body()
    article_id = data.get("article_id")
    lemma = lemma_mod.normalize(data.get("lemma") or "")
    result = data.get("result")
    if not lemma or result not in ("remembered", "unsure"):
        return fail("请选择本次是否能理解")
    if " " in lemma:
        return fail("短语不支持逐词自检，可在待学里直接学完移出")
    article = db.get_article(article_id) if article_id else None
    if not article or lemma not in {lemma_mod.normalize(w) for w in (article.get("targets") or [])}:
        return fail("该词不属于这篇文章的复习目标", 400)
    if not article.get("finished_at"):
        return fail("请先完成阅读，再反馈这次的理解情况")
    check = checker_mod.check(article["content"], [lemma], checker_mod.CheckConfig(allow_family=False))
    if check.strict_hit_rate < 1:
        return fail("这篇文章没有覆盖该目标词，暂不能记录自检")
    if db.has_article_review(int(article_id), lemma):
        return fail("这篇文章中已经记录过该词的自检结果")
    action = "review_correct" if result == "remembered" else "review_unsure"
    db.log_event(lemma, action, int(article_id), source="self_check")
    state = state_after(action, lemma)
    return ok(state=state, label=states.STATUS_LABELS.get(state["status"], state["status"]))


def _is_favorite(lemma: str) -> bool:
    return any(f["lemma"] == lemma for f in db.list_favorites())


def _is_marked(article_id: Optional[int], lemma: str) -> bool:
    if not article_id:
        return False
    return any(a["lemma"] == lemma for a in db.get_annotations(article_id))


def _restore_annotations(article_id: int, content: str, marks: list[dict]) -> None:
    """改完正文后，把仍然出现在新正文里的标注按新位置放回去。

    ``db.update_article`` 会清空当前标注（旧快照留在上一版里）。如果不放回去，
    这些词就变成"队列里还有、正文里却没标"的孤儿，在阅读器里再也取消不掉，
    只能跑去队列点移出——那正是之前"取消后词还在队列里"的一个来源。
    新正文里已经找不到的词不恢复，状态保留，可以在队列里移出。
    """
    if not marks:
        return
    pending = {}
    for item in marks:
        pending.setdefault(item["lemma"], item)
    for token in tokenizer.tokenize(content):
        if not token.is_word:
            continue
        key = lemma_mod.normalize(token.lemma or token.surface)
        if key not in pending:
            continue
        item = pending.pop(key)
        sentence = tokenizer.sentence_at(content, token.start, token.end)
        db.add_annotation(article_id, key, item.get("surface") or token.surface,
                          token.start, token.end, sentence)
        if not pending:
            break


# ---------------------------------------------------------------------------
# 队列 / 收藏
# ---------------------------------------------------------------------------
@app.route("/api/queue")
def api_queue():
    summary = db.queue_summary()
    for w in summary["words"]:
        w["cefr"] = freq.cefr_of(w["lemma"])
        w["zh"] = freq.define(w["lemma"])
        w["label"] = states.STATUS_LABELS.get(w["status"], w["status"])
    summary["phrases"] = db.list_phrases()
    return ok(**summary, labels=states.STATUS_LABELS, order=states.STATUSES)


@app.route("/api/favorites", methods=["GET"])
def api_favorites():
    items = db.list_favorites()
    for item in items:
        item["kind"] = item.get("kind") or "word"
        # 只有单词才有词典释义；短语/句子的中文来自收藏时附带的备注
        item["zh"] = (freq.define(item["lemma"]) if item["kind"] == "word"
                      else (item.get("note") or ""))
    return ok(favorites=items)


def _clean_phrase_text(raw: str) -> str:
    """短语/句子原文：保留大小写与标点，只压缩空白。"""
    return " ".join((raw or "").strip().split())


@app.route("/api/favorites/add", methods=["POST"])
def api_favorite_add():
    """收藏短语或句子（单词也可以走这里）。"""
    data = body()
    kind = (data.get("kind") or "phrase").strip()
    if kind not in ("word", "phrase", "sentence"):
        return fail("收藏类型无效")
    text = _clean_phrase_text(data.get("text") or data.get("surface") or "")
    if not text:
        return fail("缺少要收藏的内容")
    article_id = data.get("article_id")
    article = db.get_article(article_id) if article_id else None
    title = (data.get("title") or (article["title"] if article else "")).strip()
    sentence = _clean_phrase_text(data.get("sentence") or "")
    note = (data.get("note") or "").strip()[:400]
    if kind == "word":
        lemma = lemma_mod.normalize(text)
        if not lemma:
            return fail("缺少单词")
        db.add_favorite(lemma, text, sentence, article_id, title, kind="word")
    else:
        db.add_favorite(db.phrase_key(text), text, sentence, article_id, title,
                        kind=kind, note=note)
    return ok(favorite=True, kind=kind)


@app.route("/api/favorites/remove", methods=["POST"])
def api_favorite_remove():
    data = body()
    favorite_id = data.get("id")
    if favorite_id:
        return ok(removed=db.remove_favorite_by_id(int(favorite_id)))
    lemma = lemma_mod.normalize(data.get("lemma") or "")
    if not lemma:
        return fail("缺少单词")
    removed = db.remove_favorite(lemma, data.get("sentence") or None)
    db.log_event(lemma, "unfavorite")
    return ok(removed=removed)


@app.route("/api/phrases", methods=["GET"])
def api_phrases():
    return ok(phrases=db.list_phrases(), count=len(db.phrase_keys()))


@app.route("/api/phrases", methods=["POST"])
def api_phrase_action():
    """待学短语：加入 / 移出。"""
    data = body()
    action = (data.get("action") or "add").strip()
    if action == "add":
        text = _clean_phrase_text(data.get("text") or "")
        if not text:
            return fail("缺少短语内容")
        kind = (data.get("kind") or "phrase").strip()
        if kind not in ("phrase", "sentence"):
            kind = "phrase"
        article_id = data.get("article_id")
        article = db.get_article(article_id) if article_id else None
        try:
            item = db.add_phrase(
                text, kind=kind,
                sentence=_clean_phrase_text(data.get("sentence") or ""),
                article_id=article_id,
                article_title=(data.get("title") or (article["title"] if article else "")).strip(),
                note=(data.get("note") or "").strip()[:400],
            )
        except ValueError as exc:
            return fail(str(exc))
        return ok(phrase=item, count=len(db.phrase_keys()))
    if action in ("remove", "master"):
        removed = db.remove_phrase(data.get("norm") or data.get("text") or "")
        return ok(removed=removed, count=len(db.phrase_keys()))
    return fail("未知的操作")


# ---------------------------------------------------------------------------
# 单词库
# ---------------------------------------------------------------------------
@app.route("/api/wordbank")
def api_wordbank():
    """三个视图 + 搜索 + 分页。范围是设置里的所选词表，与生成文章共用。"""
    view = request.args.get("view", "all")
    if view not in ("all", "mastered", "unmastered"):
        view = "all"
    q = (request.args.get("q") or "").strip().lower()
    try:
        page = max(1, int(request.args.get("page", 1)))
        size = min(200, max(1, int(request.args.get("size", 60))))
    except (TypeError, ValueError):
        return fail("分页参数无效")

    reg = freq.load_registry()
    lists = reg.list_meta()
    valid = {item["key"] for item in lists}
    selected = [k for k in db.selected_lists() if k in valid]

    all_words = set(freq.words_in(selected))
    mastered = db.mastered_set()
    queued = db.queue_lemmas()
    pools = {
        "all": all_words,
        "mastered": mastered,
        "unmastered": all_words - mastered,
    }
    counts = {key: len(value) for key, value in pools.items()}

    words = pools[view]
    if q:
        if any("\u4e00" <= ch <= "\u9fff" for ch in q):
            words = {w for w in words if q in freq.define(w).lower()}
        else:
            words = {w for w in words if q in w.lower()}
    ordered = sorted(words)
    start = (page - 1) * size
    details = {item["lemma"]: item for item in db.list_mastered()}
    items = []
    for word in ordered[start:start + size]:
        info = details.get(word)
        items.append({
            "lemma": word,
            "zh": freq.define(word),
            "in_range": word in all_words,
            "mastered": word in mastered,
            "queued": word in queued,
            "source": info["source"] if info else "",
            "mastered_at": info["created_at"] if info else "",
        })
    return ok(view=view, q=q, page=page, size=size, total=len(ordered),
              counts=counts, lists=lists, selected=selected, items=items)


@app.route("/api/wordbank/master", methods=["POST"])
def api_wordbank_master():
    """生词队列里点「已掌握」：写进已掌握集合，同时从队列移除。"""
    lemma = lemma_mod.normalize(body().get("lemma") or "")
    if not lemma:
        return fail("缺少单词")
    db.add_mastered([lemma], source="queue")
    db.remove_word_annotations(lemma)
    db.log_event(lemma, "remove_from_queue", source="queue")
    db.replay_word_state(lemma)
    return ok(mastered=True, queued=False)


@app.route("/api/wordbank/mark", methods=["POST"])
def api_wordbank_mark():
    """单词库里点「标记」：进入生词队列；若已掌握则从已掌握中去除。"""
    lemma = lemma_mod.normalize(body().get("lemma") or "")
    if not lemma:
        return fail("缺少单词")
    db.remove_mastered([lemma])
    current = db.get_state(lemma)
    if not current or current.get("status") in (None, "", "unseen"):
        db.log_event(lemma, "unknown", source="wordbank")
        current = state_after("unknown", lemma)
    return ok(marked=True, mastered=False, queued=True, state=current)


@app.route("/api/wordbank/action", methods=["POST"])
def api_wordbank_action():
    """单词库卡片上的三个操作。

    master    记为已掌握，并把该词移出生词队列（两者互斥）
    unmaster  只从已掌握移除，保留生词队列里的既有记录
    mark      加入生词队列，同时从已掌握移除
    """
    payload = body()
    lemma = lemma_mod.normalize(payload.get("lemma") or "")
    action = (payload.get("action") or "").strip()
    if not lemma:
        return fail("缺少单词")
    if action not in ("master", "unmaster", "mark"):
        return fail("未知操作")

    if action == "master":
        db.add_mastered([lemma], source="wordbank")
        db.remove_word_annotations(lemma)
        db.log_event(lemma, "remove_from_queue", source="wordbank")
        db.replay_word_state(lemma)
    elif action == "unmaster":
        db.remove_mastered([lemma])
    else:
        db.remove_mastered([lemma])
        current = db.get_state(lemma)
        if not current or current.get("status") in (None, "", "unseen"):
            db.log_event(lemma, "unknown", source="wordbank")
            state_after("unknown", lemma)

    is_mastered = lemma in db.mastered_set()
    source, stamped = "", ""
    if is_mastered:
        detail = next((r for r in db.list_mastered() if r["lemma"] == lemma), None)
        if detail:
            source, stamped = detail["source"], detail["created_at"]
    return ok(action=action, mastered=is_mastered,
              queued=lemma in db.queue_lemmas(),
              source=source, mastered_at=stamped)


# ---------------------------------------------------------------------------
# 查词
# ---------------------------------------------------------------------------
@app.route("/api/senses")
def api_senses():
    """给生成弹窗用：一批词的"所有可能含义"，供用户点选目标义项。"""
    raw = request.args.get("words") or ""
    words = [lemma_mod.normalize(w) for w in re.split(r"[,\s，、;；]+", raw) if w.strip()]
    words = [w for w in dict.fromkeys(words) if w][:20]
    if not words:
        return fail("缺少 words 参数")
    reg = freq.load_registry()
    payload = []
    for word in words:
        payload.append({
            "lemma": word,
            "zh": reg.define(word),
            "senses": reg.senses(word),
            "cefr": reg.cefr_of(word),
            "lists": reg.lists_of(word),
        })
    return ok(words=payload)


@app.route("/api/lookup")
def api_lookup():
    word = (request.args.get("word") or "").strip()
    if not word:
        return fail("缺少 word 参数")
    payload = dicts.lookup(word)
    payload["in_article"] = None
    return ok(result=payload)


@app.route("/api/explain", methods=["POST"])
@ai_service.endpoint(lambda: PLATFORM_AI_ENABLED)
def api_explain():
    """同一个入口三种解释，供阅读面板的「翻译 / 含义 ↔ 结构」切换使用。

    mode=word（默认，查词面板用）沿用词典层；mode=translate 给整句中文翻译；
    mode=phrase 只解释选中的短语在所在句子里的含义。后两种返回 JSON 结构，
    前端用 detail 里的字段排版，text 保留一个纯文本兜底。
    """
    data = body()
    mode = (data.get("mode") or "word").strip().lower()
    word = (data.get("word") or "").strip()
    phrase = (data.get("phrase") or "").strip()
    sentence = (data.get("sentence") or "").strip()
    if not sentence:
        return fail("缺少句子")
    if len(sentence) > 1200:
        return fail("句子过长，请缩短后再解释")
    if mode == "word" and not word:
        return fail("缺少单词")
    if mode == "phrase" and not phrase:
        return fail("缺少短语")
    if mode == "phrase" and len(phrase) > 300:
        return fail("短语过长，请缩短选区")
    if mode not in ("word", "translate", "phrase"):
        return fail("不支持的解释模式")

    api_key = (data.get("api_key") or "").strip()
    cfg = model_config(
        provider=data.get("provider") or None,
        api_key=api_key or None,
        model=data.get("model") or None,
        base_url=data.get("base_url") or None,
    )
    if not llm_mod.has_key(cfg):
        return fail("还没有配置模型 API Key，请到设置页填写", 400)

    if mode == "word":
        result = dicts.explain_in_context(word, sentence, llm_mod.make_client(cfg))
        if not result.get("ok"):
            return fail(result.get("error") or "解释失败", 502)
        return ok(text=result["text"], detail={}, cached=result.get("cached", False))

    try:
        client = llm_mod.make_client(cfg)
        if mode == "translate":
            doc = client.chat_json(prompts.build_translate_prompt(sentence),
                                  temperature=0.2, max_tokens=700)
            detail = {
                "translation": str(doc.get("translation") or "").strip(),
                "literal": str(doc.get("literal") or "").strip(),
                "note": str(doc.get("note") or "").strip(),
            }
            text = detail["translation"]
        else:
            doc = client.chat_json(prompts.build_phrase_prompt(phrase, sentence),
                                  temperature=0.2, max_tokens=700)
            detail = {
                "meaning": str(doc.get("meaning") or "").strip(),
                "type": str(doc.get("type") or "").strip(),
                "role": str(doc.get("role") or "").strip(),
                "note": str(doc.get("note") or "").strip(),
            }
            text = detail["meaning"]
    except (llm_mod.LLMError, ValueError) as exc:
        return fail(str(exc) or "解释失败", 502)
    if not text:
        return fail("模型没有返回可用的解释，请重试", 502)
    return ok(text=text, detail=detail, cached=False)


@app.route("/api/analyze", methods=["POST"])
@ai_service.endpoint(lambda: PLATFORM_AI_ENABLED)
def api_analyze():
    data = body()
    sentence = (data.get("sentence") or "").strip()
    if not sentence:
        return fail("请先选择一个句子")
    if len(sentence) > 1200:
        return fail("句子过长，请缩短后再分析")
    cfg = model_config(
        provider=data.get("provider") or None,
        api_key=(data.get("api_key") or "").strip() or None,
        model=data.get("model") or None,
        base_url=data.get("base_url") or None,
    )
    if not llm_mod.has_key(cfg):
        return fail("请先在设置页配置模型 API Key", 400)
    try:
        result = llm_mod.make_client(cfg).chat_json(
            prompts.build_parse_prompt(sentence), temperature=0.2, max_tokens=1400)
    except (llm_mod.LLMError, ValueError) as exc:
        return fail(str(exc) or "句子分析失败", 502)
    main = result.get("main") if isinstance(result, dict) else None
    if not isinstance(main, dict) or not isinstance(result.get("clauses", []), list):
        return fail("模型返回的句子结构无法识别，请重试", 502)

    # segments 给前端把整句按成分染色用：只做白名单与长度收敛，
    # 原文是否真的被完整覆盖由前端兜底（找不到就当作普通文本补回去）。
    roles = {"subject", "verb", "object", "complement", "adverbial",
             "clause", "connector", "other"}
    raw_segments = result.get("segments") or []
    if not isinstance(raw_segments, list):
        raw_segments = []
    segments = []
    for seg in raw_segments:
        if not isinstance(seg, dict):
            continue
        text = str(seg.get("text") or "").strip()
        role = str(seg.get("role") or "other").strip().lower()
        if not text:
            continue
        segments.append({"text": text[:300], "role": role if role in roles else "other"})
        if len(segments) >= 40:
            break
    return ok(analysis={
        "main": {key: str(main.get(key) or "") for key in ("subject", "verb", "object", "complement")},
        "adverbials": [str(x) for x in main.get("adverbials", []) if x],
        "clauses": [clause for clause in result.get("clauses", []) if isinstance(clause, dict)],
        "notes": str(result.get("notes") or ""),
        "segments": segments,
    })


@app.route("/api/test-llm", methods=["POST"])
@ai_service.endpoint(lambda: PLATFORM_AI_ENABLED)
def api_test_llm():
    data = body()
    cfg = model_config(
        provider=data.get("provider") or None,
        api_key=(data.get("api_key") or "").strip() or None,
        model=data.get("model") or None,
        base_url=data.get("base_url") or None,
    )
    if not llm_mod.has_key(cfg):
        return fail("请先填写 API Key", 400)
    good, message = llm_mod.probe(cfg)
    return ok(ok=good, message=message, model=cfg.describe()) if good else fail(message, 502)


# ---------------------------------------------------------------------------
# 生成（第 2 周功能，先接上便于联调）
# ---------------------------------------------------------------------------
_WORD_TARGET_RE = re.compile(r"[a-z]+(?:['-][a-z]+)*")
_ELLIPSIS = "…"


def _clean_target(raw: str) -> str:
    """归一化生成目标。

    单词走词形还原；多词目标保留词序，允许 … 作为通配占位（框架）。
    不再限制目标个数，也不再限制短语必须是 2—6 个词。
    """
    text = " ".join((raw or "").strip().lower().split())
    text = text.replace("...", _ELLIPSIS).strip(".,;:!?\"'“”‘’()[]{}<>—–- ")
    if not text:
        return ""
    parts = text.split()
    for part in parts:
        if part != _ELLIPSIS and not _WORD_TARGET_RE.fullmatch(part):
            return ""
    if len(parts) == 1 and parts[0] != _ELLIPSIS:
        return lemma_mod.normalize(parts[0])
    return " ".join(parts)


def _random_targets(n_words: int, n_phrases: int) -> list[str]:
    """只从「待学」里随机抽：单词来自 word_state，短语来自 phrases（不含整句）。"""
    import random

    words = db.review_candidates(100000)
    phrases = [p["norm"] for p in db.list_phrases()
               if (p.get("kind") or "phrase") != "sentence"]
    random.shuffle(words)
    random.shuffle(phrases)
    picked = words[:n_words] + phrases[:n_phrases]
    out = []
    for text in picked:
        clean = _clean_target(text)
        if clean:
            out.append(clean)
    return list(dict.fromkeys(out))


@app.route("/api/generate", methods=["POST"])
@ai_service.endpoint(lambda: PLATFORM_AI_ENABLED)
def api_generate():
    data = body()
    settings = db.get_settings()
    reg = freq.load_registry()

    api_key = (data.get("api_key") or "").strip()
    cfg = model_config(
        provider=data.get("provider") or settings.get("llm_provider") or None,
        api_key=api_key or None,
        model=data.get("model") or settings.get("llm_model") or None,
        base_url=data.get("base_url") or settings.get("llm_base_url") or None,
    )
    if not llm_mod.has_key(cfg):
        return fail("还没有配置模型 API Key，请到设置页填写", 400)

    raw_targets = data.get("targets") or []
    if not isinstance(raw_targets, list) or any(not isinstance(w, str) for w in raw_targets):
        return fail("目标应为单词或短语列表")
    targets = []
    for raw in raw_targets:
        clean = _clean_target(raw)
        if not clean:
            return fail("目标只能是英文单词、多词短语，或带 … 占位的框架")
        targets.append(clean)
    targets = list(dict.fromkeys(targets))
    raw_senses = data.get("senses") or {}
    if not isinstance(raw_senses, dict):
        return fail("目标含义格式无效")
    try:
        length = max(250, min(1000, int(data.get("length") or 400)))
        max_attempts = max(1, min(3, int(data.get("max_attempts") or 3)))
    except (TypeError, ValueError):
        return fail("文章长度格式无效")

    mode = (data.get("mode") or "specified").strip()
    random_targets: list[str] = []
    if mode == "random":
        try:
            n_words = max(0, min(200, int(data.get("random_words") or 0)))
            n_phrases = max(0, min(200, int(data.get("random_phrases") or 0)))
        except (TypeError, ValueError):
            return fail("随机抽取数量格式无效")
        targets = _random_targets(n_words, n_phrases)
        random_targets = list(targets)
        if not targets:
            return fail("待学里还没有可抽的单词或短语，先去标记几个", 400)
    if not targets:
        return fail("请先选择目标词或短语，或切换到「随机抽取」", 400)

    req = generator.GenerationRequest(
        targets=targets,
        difficulty=data.get("difficulty") or settings.get("difficulty") or "B1",
        topic=(data.get("topic") or "a small everyday incident").strip(),
        length=length,
        max_attempts=max_attempts,
        senses={lemma_mod.normalize(k): str(v).strip()[:200]
                for k, v in raw_senses.items()
                if isinstance(k, str) and str(v).strip() and " " not in k.strip()},
    )
    try:
        result = generator.generate(req, llm_mod.make_client(cfg))
    except control.LimitError as exc:
        return fail(str(exc),exc.status)
    except llm_mod.LLMError as exc:
        return fail(str(exc), 502)
    except Exception as exc:                                  # 兜底，别让页面崩
        return fail(f"生成失败：{exc}", 500)

    if not result.article:
        return fail(result.error or "生成失败", 502)

    title = _guess_title(result.article)
    article_id, duplicate = db.create_article(
        title=title, content=result.article, source="generated",
        targets=req.targets, meta={**result.to_dict(), "target_senses": req.senses})
    return ok(
        id=article_id,
        duplicate=duplicate,
        title=title,
        check=result.check.to_dict() if result.check else None,
        ok_quality=result.ok,
        attempts=result.attempts,
        elapsed=round(result.elapsed, 1),
        error=result.error,
        random_targets=random_targets,
    )


# ---------------------------------------------------------------------------
# 导出 / 导入
# ---------------------------------------------------------------------------
@app.route("/api/export")
def api_export():
    data = db.export_all()
    filename = "yingfeng-backup-" + data["exported_at"].replace(":", "").replace("-", "")[:13] + ".json"
    return Response(
        json.dumps(data, ensure_ascii=False, indent=1),
        mimetype="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.route("/api/import", methods=["POST"])
def api_import():
    data = body()
    payload = data.get("data")
    if payload is None:
        return fail("没有收到数据")
    try:
        stats_in = db.import_all(payload, merge=bool(data.get("merge", True)))
    except ValueError as exc:
        return fail(str(exc), 400)
    except Exception as exc:
        return fail(f"导入失败：{exc}", 500)
    return ok(imported=stats_in, stats=db.stats())


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------
def open_browser(port: int) -> None:
    webbrowser.open(f"http://127.0.0.1:{port}")


def port_in_use(port: int) -> bool:
    """端口上已经有东西在监听。

    Werkzeug 在 Windows 上默认允许两个进程同时绑同一端口（SO_REUSEADDR），
    结果就是浏览器一会儿连到旧进程、一会儿连到新进程，表现成"刚登录又过期"。
    所以启动前先探一次，宁可报错也不许第二份跑起来。
    """
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def main() -> None:
    port = int(os.environ.get("PORT", "5175"))
    debug = os.environ.get("YINGFENG_DEBUG", "0") == "1"
    print("=" * 64)
    print("迎风三号 · 语境单词记忆")
    print(f"  版本：  {APP_BUILD}")
    print(f"  数据库：{db.DB_PATH}")
    print(f"  账号：  {'已启用（需要登录）' if AUTH_ENABLED else '未启用（单用户本地模式）'}")
    if AUTH_ENABLED:
        print(f"  邀请码：{invite_code()}")
    reg = freq.load_registry()
    print(f"  词频表：{len(reg.ranks)} 词；考试词表：{', '.join(reg.lists) or '（无）'}")
    print(f"  地址：  http://127.0.0.1:{port}")
    print("=" * 64)
    if port_in_use(port):
        print(f"端口 {port} 上已经有一个迎风三号在运行了。")
        print(f"直接打开 http://127.0.0.1:{port} 即可；要另起一份请换端口：")
        print(f"    set PORT=5176 && python app.py")
        sys.exit(1)
    # 默认关闭调试模式：Werkzeug 的 reloader 会再起一个进程，而上面的
    # port_in_use 检查会让那个进程误判"端口已被占用"并直接退出。单进程
    # 模式下也要自动打开浏览器；调试模式下只在 reloader 子进程里弹一次。
    if not debug or os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        threading.Timer(1.2, open_browser, args=(port,)).start()
    app.run(debug=debug, host="127.0.0.1", port=port, threaded=True)


if __name__ == "__main__":
    main()
