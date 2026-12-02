# -*- coding: utf-8 -*-
"""查词。

分两层，按"便宜的先上"的顺序：

1. **词典 API**（dictionaryapi.dev）：免费、不用注册、不花模型额度，
   给音标、英文释义、例句、同义词。缺点是只有英文释义。
2. **词表中的中文释义**：不用联网，命中率取决于这个人在背哪张表。
3. **模型解释"这个词在这句话里是什么意思"**：只有在用户主动点的时候才调用，
   因为它花的是真钱。但这也是最有价值的一层——词典给的是所有义项，
   模型给的是当前语境下的那一个。

查到的结果写进 ``dict_cache`` 表，30 天内不再重复请求。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from . import db, freq, lemma as lemma_mod, llm as llm_mod

DICT_API = "https://api.dictionaryapi.dev/api/v2/entries/en/"
TIMEOUT = 8
MAX_MEANINGS = 4
MAX_DEFS = 3


def _fetch_free(word: str) -> Optional[dict]:
    """请求 dictionaryapi.dev，返回归一化后的结果；失败返回 None。"""
    url = DICT_API + urllib.parse.quote(word)
    req = urllib.request.Request(url, headers={"User-Agent": "yingfeng/0.2"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    try:
        entries = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(entries, list) or not entries:
        return None

    first = entries[0]
    phonetic = first.get("phonetic") or ""
    audio = ""
    for p in first.get("phonetics") or []:
        if p.get("audio"):
            audio = p["audio"]
            if not phonetic and p.get("text"):
                phonetic = p["text"]
            break

    meanings = []
    for m in first.get("meanings") or []:
        defs = []
        for d in (m.get("definitions") or [])[:MAX_DEFS]:
            text = (d.get("definition") or "").strip()
            if not text:
                continue
            defs.append({"definition": text, "example": (d.get("example") or "").strip()})
        if defs:
            meanings.append({
                "pos": m.get("partOfSpeech") or "",
                "definitions": defs,
                "synonyms": (m.get("synonyms") or [])[:6],
            })
        if len(meanings) >= MAX_MEANINGS:
            break

    if not meanings:
        return None
    return {"phonetic": phonetic, "audio": audio, "meanings": meanings}


def lookup(word: str, use_cache: bool = True) -> dict:
    """查一个词。永远返回一个 dict，不抛异常（页面不能因为查不到词就崩）。"""
    w = lemma_mod.normalize(word)
    if not w:
        return {"word": "", "found": False, "error": "没有要查的词", "meanings": []}

    if use_cache:
        cached = db.get_cached_dict(w)
        if cached:
            cached["cached"] = True
            return cached

    payload: dict = {
        "word": w,
        "lemma": lemma_mod.lemmatize(w),
        "found": False,
        "phonetic": "",
        "audio": "",
        "meanings": [],
        "zh": freq.define(lemma_mod.lemmatize(w)) or freq.define(w),
        "cefr": freq.cefr_of(w),
        "rank": freq.rank_of(w),
        "lists": freq.lists_of(lemma_mod.lemmatize(w)) or freq.lists_of(w),
        "source": "",
        "error": "",
    }

    try:
        free = _fetch_free(w)
    except Exception:                                   # 网络问题不该让页面报错
        free = None

    if free:
        payload.update(free)
        payload["found"] = True
        payload["source"] = "dictionaryapi.dev"
    elif payload["zh"]:
        payload["found"] = True
        payload["source"] = "词表"
    else:
        payload["error"] = "词典里没查到这个形式，试试原形或换个拼写"

    if payload["found"]:
        db.cache_dict(w, payload)
    return payload


_SENSE_CACHE: dict[str, str] = {}


def explain_in_context(word: str, sentence: str,
                       client=None) -> dict:
    """让模型解释"这个词在这句话里"的意思。要花钱，只在用户点了才调用。"""
    w = lemma_mod.normalize(word)
    sentence = (sentence or "").strip()
    if not w or not sentence:
        return {"ok": False, "error": "缺少单词或句子"}

    key = f"{w}|{sentence[:120]}"
    if key in _SENSE_CACHE:
        return {"ok": True, "text": _SENSE_CACHE[key], "cached": True}

    if client is None:
        cfg = llm_mod.resolve_config()
        if not cfg.api_key:
            return {"ok": False, "error": "还没有配置模型 API Key"}
        client = llm_mod.make_client(cfg)

    try:
        from . import prompts
        text = client.chat(prompts.build_sense_prompt(w, sentence),
                           temperature=0.2, max_tokens=200)
    except llm_mod.LLMError as exc:
        return {"ok": False, "error": str(exc)}

    text = re.sub(r"\s+", " ", text).strip()
    _SENSE_CACHE[key] = text
    return {"ok": True, "text": text}


def clear_cache() -> int:
    conn = db.get_conn()
    try:
        cur = conn.execute("DELETE FROM dict_cache")
        conn.commit()
        return cur.rowcount
    finally:
        conn.close()
