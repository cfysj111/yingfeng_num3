# -*- coding: utf-8 -*-
"""词频表与考试词表：加载、查询、按规则抽词。

数据文件由 ``scripts/build_wordlists.py`` 生成：

- ``data/freq_rank.json``   COCA 两万词频，rank 越小越常见
- ``data/wordlists.json``   高考 / 四级 / 六级 / 考研 四张词表

这个模块只负责"查"和"抽样"，不负责"抓"。
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import threading
from dataclasses import dataclass, field
from typing import Iterable, Optional

from . import lemma as lemma_mod

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

_LIST_ORDER = ["gaokao", "cet4", "cet6", "kaoyan"]
_LIST_LABELS = {"gaokao": "高考", "cet4": "四级", "cet6": "六级", "kaoyan": "考研", "custom": "自定义"}

#: 释义里的词性标记：n. / vt. / adj. / a. / ad. ……
_POS_WORDS = r"n|vt|vi|v|adj|adv|prep|conj|pron|num|art|int|aux|a|ad"
_POS_RE = re.compile(r"(?:^|(?<=[\s；;，,。、]))(" + _POS_WORDS + r")\.")
#: 义项编号（1. 2、 ……）
_NUMBER_RE = re.compile(r"(?:^|(?<=[\s；;，,）)]))\s*\d+[.、]\s*")
#: 括号：括号里的逗号不是义项分隔
_BRACKETS_OPEN = "（([【"
_BRACKETS_CLOSE = "）)]】"


def _split_outside(text: str, separators: str) -> list[str]:
    """按分隔符切开，但不动括号里面的内容。

    "离弃(家园、船只、飞机等)" 里的顿号是举例，不是两个义项。
    """
    out: list[str] = []
    buf: list[str] = []
    depth = 0
    for ch in text:
        if ch in _BRACKETS_OPEN:
            depth += 1
        elif ch in _BRACKETS_CLOSE:
            depth = max(0, depth - 1)
        if depth == 0 and ch in separators:
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return out


def parse_senses(text: str) -> list[dict]:
    """把"vt.决定；查明；决心"这类释义串拆成可点选的义项。

    返回 ``[{"pos": "vt.", "text": "决定"}, ...]``。词性只作分组提示，
    义项文本保留括号里的限定语（例如"[电磁] 磁阻"）。
    """
    text = (text or "").replace("||", "；").strip()
    if not text:
        return []

    marks = list(_POS_RE.finditer(text))
    chunks: list[tuple[str, str]] = []
    if not marks:
        chunks.append(("", text))
    else:
        head = text[:marks[0].start()].strip(" ；;，,。")
        if head:
            chunks.append(("", head))
        for index, mark in enumerate(marks):
            end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
            chunks.append((mark.group(1) + ".", text[mark.end():end]))

    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for pos, body in chunks:
        for group in _split_outside(body, "；;"):
            for numbered in _NUMBER_RE.split(group):
                for piece in _split_outside(numbered, "，,、/"):
                    piece = piece.strip(" 。.;；：:")
                    if not piece:
                        continue
                    if len(piece) > 60:
                        piece = piece[:60]
                    key = (pos, piece)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({"pos": pos, "text": piece})
    return out


#: 抽词时优先使用的词频区间——"认识但不够熟"的那一层。
DEFAULT_BAND = (2000, 10000)

_lock = threading.Lock()
_registry: Optional["Registry"] = None


@dataclass
class Registry:
    ranks: dict[str, int] = field(default_factory=dict)
    lists: dict[str, dict] = field(default_factory=dict)     # key -> {"label","count","entries"}
    coca_defs: dict[str, str] = field(default_factory=dict)  # 词频源自带的中文释义
    _list_index: dict[str, list[str]] = field(default_factory=dict)  # word -> [list_key,...]

    # ---------------- 基础查询 ----------------
    def rank_of(self, word: str) -> Optional[int]:
        """词频名次。屈折形式取"原词"和"lemma"里更靠前的那个。

        词频表里同时存在 say 和 said，而 said 的名次靠后得离谱（有的表排到 8000 名）。
        只认原词会让 said 被判定成"超纲词"，把一篇好文章误杀，所以取最小值。
        """
        w = lemma_mod.normalize(word)
        if not w:
            return None
        candidates = []
        direct = self.ranks.get(w)
        if direct:
            candidates.append(direct)
        lw = lemma_mod.lemmatize(w)
        if lw and lw != w:
            via_lemma = self.ranks.get(lw)
            if via_lemma:
                candidates.append(via_lemma)
        return min(candidates) if candidates else None

    def cefr_of(self, word: str) -> Optional[str]:
        """用词频粗略估计 CEFR 等级（不是权威值，只用于生成时控制难度）。"""
        r = self.rank_of(word)
        if r is None:
            return None
        if r <= 500:
            return "A1"
        if r <= 1200:
            return "A2"
        if r <= 2500:
            return "B1"
        if r <= 4500:
            return "B2"
        if r <= 8000:
            return "C1"
        return "C2"

    def lists_of(self, word: str) -> list[str]:
        w = lemma_mod.normalize(word)
        found = self._list_index.get(w)
        if found:
            return found
        lw = lemma_mod.lemmatize(w)
        return self._list_index.get(lw, [])

    def define(self, word: str) -> str:
        """取中文释义：先查考试词表，再退回词频源自带的释义。"""
        w = lemma_mod.normalize(word)
        if not w:
            return ""
        lw = lemma_mod.lemmatize(w)
        for key in self._list_index.get(w, []):
            definition = self.lists[key]["entries"].get(w, "")
            if definition:
                return definition
        for key in self._list_index.get(lw, []):
            definition = self.lists[key]["entries"].get(lw, "")
            if definition:
                return definition
        return self.coca_defs.get(w) or self.coca_defs.get(lw) or ""

    def raw_definitions(self, word: str) -> list[str]:
        """该词所有可用的释义原文（考试词表 + 词频源自带），去重保序。"""
        w = lemma_mod.normalize(word)
        if not w:
            return []
        lw = lemma_mod.lemmatize(w)
        out: list[str] = []
        for key in (w, lw):
            for list_key in self._list_index.get(key, []):
                text = self.lists[list_key]["entries"].get(key, "")
                if text:
                    out.append(text)
            text = self.coca_defs.get(key)
            if text:
                out.append(text)
        return list(dict.fromkeys(out))

    def senses(self, word: str) -> list[dict]:
        """所有可能含义：取拆分后义项最多的那份释义。

        词表释义通常很短（"n. 面包店"），词频源自带的释义更全
        （"n. 面包店；面包房"），生成时让用户挑义项更有用。
        """
        best: list[dict] = []
        for text in self.raw_definitions(word):
            parsed = parse_senses(text)
            if len(parsed) > len(best):
                best = parsed
        return best

    def vocab(self) -> set[str]:
        out = set(self.ranks.keys())
        out.update(self.coca_defs.keys())
        for info in self.lists.values():
            out.update(info["entries"].keys())
        return out

    # ---------------- 抽样 ----------------
    def candidates(self, list_keys: Optional[Iterable[str]] = None,
                   band: tuple[int, int] = DEFAULT_BAND) -> list[str]:
        """返回候选词：属于所选词表、且词频落在 band 区间内。"""
        keys = [k for k in (list_keys or []) if k in self.lists]
        if keys:
            pool: set[str] = set()
            for k in keys:
                pool.update(self.lists[k]["entries"].keys())
        else:
            pool = self.vocab()

        lo, hi = band
        out: list[str] = []
        for w in pool:
            r = self.rank_of(w)
            if r is None:
                # 没有词频数据的（多半是很生僻的词）放到区间上端，靠后使用
                out.append(w)
            elif lo <= r <= hi:
                out.append(w)
        return out

    def sample(self, n: int, list_keys: Optional[Iterable[str]] = None,
               band: tuple[int, int] = DEFAULT_BAND,
               rng: Optional[random.Random] = None,
               exclude: Iterable[str] = ()) -> list[str]:
        """按规则抽 n 个目标词。

        规则（对应开发方案 v1.1 的"分层抽词"）：
        1. 先取"用户词表内 + 词频 2000~10000"的词；
        2. 不足时放宽到词表内全部词；
        3. 仍不足才放宽到全库。
        """
        excluded = {lemma_mod.normalize(w) for w in exclude}
        rng = rng or random.Random()

        tiers = [
            self.candidates(list_keys, band),
            list({w for k in (list_keys or []) if k in self.lists
                  for w in self.lists[k]["entries"]}),
            list(self.vocab()),
        ]
        picked: list[str] = []
        seen: set[str] = set()
        for tier in tiers:
            pool = [w for w in tier if w not in seen and w not in excluded]
            rng.shuffle(pool)
            for w in pool:
                if len(picked) >= n:
                    break
                picked.append(w)
                seen.add(w)
            if len(picked) >= n:
                break
        return picked[:n]

    # ---------------- 元信息 ----------------
    def list_meta(self) -> list[dict]:
        out = []
        for key in _LIST_ORDER:
            info = self.lists.get(key)
            if not info:
                continue
            out.append({"key": key, "label": info.get("label", _LIST_LABELS.get(key, key)),
                        "count": info.get("count", len(info.get("entries", {})))})
        return out


def words_in(list_keys: Optional[Iterable[str]] = None) -> list[str]:
    """所选词表里的全部单词，合并去重后按字母序返回。

    和 candidates() 的区别：这里不做词频 band 过滤——单词库要显示范围内的
    **所有**词。没选范围时返回全部词表。
    """
    reg = load_registry()
    keys = [k for k in (list_keys or []) if k in reg.lists] or list(reg.lists.keys())
    pool: set[str] = set()
    for key in keys:
        pool.update(reg.lists[key]["entries"].keys())
    return sorted(pool)


def _read_json(path: str) -> Optional[dict]:
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError) as exc:
        print(f"[词表] 读取失败 {path}: {exc}", file=sys.stderr)
        return None


def load_registry(force: bool = False) -> Registry:
    """加载词表（进程内只加载一次）。数据缺失时返回空 Registry，不抛异常。"""
    global _registry
    with _lock:
        if _registry is not None and not force:
            return _registry

        reg = Registry()
        freq_doc = _read_json(os.path.join(DATA_DIR, "freq_rank.json")) or {}
        reg.ranks = {k: int(v) for k, v in (freq_doc.get("ranks") or {}).items()}

        defs_doc = _read_json(os.path.join(DATA_DIR, "coca_defs.json")) or {}
        reg.coca_defs = {k: (v or "") for k, v in (defs_doc.get("defs") or {}).items() if v}

        lists_doc = _read_json(os.path.join(DATA_DIR, "wordlists.json")) or {}
        raw_lists = lists_doc.get("lists") or {}
        for key, info in raw_lists.items():
            entries = info.get("entries") or {}
            clean = {lemma_mod.normalize(w): (d or "") for w, d in entries.items() if w}
            reg.lists[key] = {
                "label": info.get("label") or _LIST_LABELS.get(key, key),
                "count": info.get("count") or len(clean),
                "entries": clean,
            }
            for w in clean:
                reg._list_index.setdefault(w, []).append(key)

        if not reg.ranks and not reg.lists:
            print("[词表] 还没有词表数据，请先运行：python program/scripts/build_wordlists.py",
                  file=sys.stderr)
        else:
            lemma_mod.set_vocab(reg.vocab())

        _registry = reg
        return reg


def available() -> bool:
    reg = load_registry()
    return bool(reg.ranks) or bool(reg.lists)


def rank_of(word: str) -> Optional[int]:
    return load_registry().rank_of(word)


def cefr_of(word: str) -> Optional[str]:
    return load_registry().cefr_of(word)


def define(word: str) -> str:
    return load_registry().define(word)


def lists_of(word: str) -> list[str]:
    return load_registry().lists_of(word)


def senses_of(word: str) -> list[dict]:
    return load_registry().senses(word)


def sample_targets(n: int, list_keys=None, band=DEFAULT_BAND, rng=None, exclude=()):
    return load_registry().sample(n, list_keys, band, rng, exclude)
