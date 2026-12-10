# -*- coding: utf-8 -*-
"""本地学习状态：接触仅计数，主动反馈安排间隔。

known 仅表示根据跨日到期自评降低优先级，不代表客观测验或永久掌握。
旧状态名用于数据库兼容；本版不会根据曝光自动升级到 mastered。
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

STATUSES = ["unseen", "unknown", "learning", "known", "mastered"]
STATUS_LABELS = {
    "unseen": "未开始",
    "unknown": "待复习",
    "learning": "巩固中",
    "known": "软掌握",
    "mastered": "当前掌握（可复查）",
}

def blank(lemma: str) -> dict:
    return {
        "lemma": lemma,
        "status": "unseen",
        "exposure_count": 0,
        "unmarked_streak": 0,
        "marked_count": 0,
        "first_marked_at": None,
        "last_marked_at": None,
        "last_exposure_at": None,
        "due_at": None,
        "review_count": 0,
        "correct_streak": 0,
        "interval_days": 0,
        "last_review_at": None,
    }


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.replace(microsecond=0).isoformat() if dt else None


def _days_since(value: Optional[str], now: datetime) -> Optional[float]:
    if not value:
        return None
    try:
        return (now - datetime.fromisoformat(value)).total_seconds() / 86400
    except ValueError:
        return None


def on_mark_unknown(state: Optional[dict], lemma: str,
                    now: Optional[datetime] = None) -> dict:
    """用户把某个词标为"不认识"。"""
    now = now or datetime.now()
    st = dict(state) if state else blank(lemma)
    previous = st.get("status") or "unseen"
    st["lemma"] = lemma
    st["marked_count"] = int(st.get("marked_count") or 0) + 1
    st["unmarked_streak"] = 0
    st["correct_streak"] = 0
    st["interval_days"] = 1
    st["first_marked_at"] = st.get("first_marked_at") or _iso(now)
    st["last_marked_at"] = _iso(now)
    st["due_at"] = _iso(now + timedelta(days=1))
    if previous in ("known", "mastered"):
        st["status"] = "learning"          # 降级：以为会了，其实不会
    elif previous == "unseen":
        st["status"] = "unknown"
    else:
        st["status"] = previous
    return st


def on_unmark(state: Optional[dict], lemma: str,
              now: Optional[datetime] = None) -> dict:
    """取消标注（误标纠正）。退回去重来，但不抹掉历史计数。"""
    st = dict(state) if state else blank(lemma)
    st["lemma"] = lemma
    st["unmarked_streak"] = 0
    st["due_at"] = None
    if int(st.get("marked_count") or 0) <= 1:
        st["status"] = "unseen"
        st["marked_count"] = 0
        st["first_marked_at"] = None
        st["last_marked_at"] = None
    else:
        st["status"] = "unknown"
    return st


def on_exposure(state: Optional[dict], lemma: str, marked: bool,
                now: Optional[datetime] = None) -> dict:
    """在文章里"又遇到一次"。marked 表示这次遇到时用户有没有标注。

    接触只是学习机会；是否标注不作为升级或延长复习间隔的证据。
    """
    now = now or datetime.now()
    st = dict(state) if state else blank(lemma)
    st["lemma"] = lemma
    st["exposure_count"] = int(st.get("exposure_count") or 0) + 1
    st["last_exposure_at"] = _iso(now)

    if marked:
        st["unmarked_streak"] = 0
    else:
        st["unmarked_streak"] = int(st.get("unmarked_streak") or 0) + 1

    if st.get("status") == "unseen":
        st["status"] = "unknown"

    return st


def on_soft_known(state: Optional[dict], lemma: str,
                  now: Optional[datetime] = None) -> dict:
    """Explicit cancellation after reading is a self-assessment, not permanent mastery."""
    st = dict(state) if state else blank(lemma)
    st["lemma"] = lemma
    st["status"] = "known"
    st["interval_days"] = 7
    st["due_at"] = _iso((now or datetime.now()) + timedelta(days=7))
    return st


def on_remove(state: Optional[dict], lemma: str) -> dict:
    """移出队列：这个词回到"未开始"。

    事件表仍保留历史（审计用），但重放时以移出事件为界，之前的学习证据
    不再参与状态计算。否则"移出→再标注→再取消"会把旧记录翻出来，
    词又回到队列里。
    """
    return blank(lemma)


def on_review(state: Optional[dict], lemma: str, remembered: bool,
              now: Optional[datetime] = None) -> dict:
    """Schedule the next review from explicit learner feedback."""
    now = now or datetime.now()
    st = dict(state) if state else blank(lemma)
    st["lemma"] = lemma
    st["review_count"] = int(st.get("review_count") or 0) + 1
    previous_review = _safe_dt(state.get("last_review_at")) if state else None
    due = _safe_dt(st.get("due_at"))
    spaced = bool(previous_review and due and due <= now and now.date() > previous_review.date())
    st["interval_days"] = max(1, int(st.get("interval_days") or 0))
    st["last_review_at"] = _iso(now)
    if remembered:
        if spaced:
            st["correct_streak"] = int(st.get("correct_streak") or 0) + 1
            st["interval_days"] = min(60, max(1, int(st.get("interval_days") or 0) * 2))
        st["status"] = "known" if st["correct_streak"] >= 3 else "learning"
    else:
        st["correct_streak"] = 0
        st["interval_days"] = 1
        st["status"] = "learning"
    if not remembered or spaced or previous_review is None:
        st["due_at"] = _iso(now + timedelta(days=st["interval_days"]))
    return st


def rebuild_from_events(events: list[dict], now: Optional[datetime] = None) -> dict[str, dict]:
    """从事件日志重放，重建全部词状态。

    这是"状态是派生数据"的兜底实现：规则改了之后跑一遍就能得到新结果。
    events 需要按时间正序传入。
    """
    now = now or datetime.now()
    states: dict[str, dict] = {}
    # Undo only the most recent mark in the same article revision. Replay the
    # remaining history so cancelling a new mark cannot erase earlier learning.
    active = []
    for ev in events:
        action = ev.get("action")
        lemma = ev.get("lemma")
        if action == "remove_from_queue":
            # 移出队列是"这个词重新开始"的界线：丢掉它此前所有未撤销的标注，
            # 之后的取消标注不能再把这些旧记录翻出来。
            active = [prev for prev in active if prev.get("lemma") != lemma]
            active.append(ev)
        elif action == "unmark_pending":
            # 只撤销同一篇文章里最近一次未撤销的标注。文章改版会产生新的
            # revision，但标注仍是 (article, lemma) 同一条，所以这里不比较
            # revision——否则"标注 → 编辑文章 → 取消"会让词留在队列里。
            for index in range(len(active) - 1, -1, -1):
                previous = active[index]
                if (previous.get("action") == "unknown"
                        and previous.get("lemma") == lemma
                        and previous.get("article_id") == ev.get("article_id")):
                    active.pop(index)
                    break
        else:
            active.append(ev)
    for ev in active:
        lemma = ev.get("lemma")
        if not lemma:
            continue
        action = ev.get("action")
        current = states.get(lemma)
        if action == "unknown":
            states[lemma] = on_mark_unknown(current, lemma,
                                            _safe_dt(ev.get("created_at")) or now)
        elif action == "unmark":
            states[lemma] = on_unmark(current, lemma,
                                      _safe_dt(ev.get("created_at")) or now)
        elif action == "soft_known":
            states[lemma] = on_soft_known(current, lemma, _safe_dt(ev.get("created_at")) or now)
        elif action == "remove_from_queue":
            states[lemma] = on_remove(current, lemma)
        elif action == "exposure":
            marked = bool(ev.get("marked"))
            states[lemma] = on_exposure(current, lemma, marked,
                                        _safe_dt(ev.get("created_at")) or now)
        elif action in ("review_correct", "review_unsure"):
            states[lemma] = on_review(current, lemma, action == "review_correct",
                                      _safe_dt(ev.get("created_at")) or now)
    return states


def _safe_dt(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
