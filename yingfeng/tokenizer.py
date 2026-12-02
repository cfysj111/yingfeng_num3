# -*- coding: utf-8 -*-
"""把文章切成 token，并保留每个 token 在原文中的字符位置。

为什么必须保留 offset：
阅读器要把正文渲染成一串可点击的 <span>，每个 span 对应一个 token；用户标注时
前后端传的也是 token 序号 / 字符区间。如果重排文章（比如把段落合并）而不更新
offset，所有历史标注就会错位。

token 分两类：
- ``is_word=True``：英文单词，带 lemma，可以被标注、被查词；
- ``is_word=False``：空白、标点、数字、中文等，原样保留，用于还原排版。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, asdict

from . import lemma as lemma_mod

# 单词：字母开头，允许连字符和撇号（don't / well-known / O'Brien）
WORD_RE = re.compile(r"[A-Za-z]+(?:['\u2019\-][A-Za-z]+)*")

# 句子结束符（用于截取"标注所在的那句话"，收藏和查词都要用）
SENTENCE_END = set(".!?\n")
SENTENCE_BREAK_EXTRA = set("\"'”’)）】」")


@dataclass
class Token:
    i: int          # 序号，前端用 data-i 挂到 span 上
    surface: str    # 原文片段（原样，不改大小写）
    lemma: str      # 还原后的词形；非单词时为空字符串
    start: int      # 在原文中的起始字符下标
    end: int        # 结束下标（不含）
    is_word: bool

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


def tokenize(text: str) -> list[Token]:
    """把整段文本切成 token 列表，覆盖原文每一个字符，不丢不重。"""
    tokens: list[Token] = []
    cursor = 0
    idx = 0
    for m in WORD_RE.finditer(text):
        if m.start() > cursor:
            # 中间的非单词片段
            tokens.append(Token(idx, text[cursor:m.start()], "", cursor, m.start(), False))
            idx += 1
        surface = m.group(0)
        tokens.append(Token(idx, surface, lemma_mod.lemmatize(surface), m.start(), m.end(), True))
        idx += 1
        cursor = m.end()
    if cursor < len(text):
        tokens.append(Token(idx, text[cursor:], "", cursor, len(text), False))
    return tokens


def word_tokens(tokens: list[Token]) -> list[Token]:
    return [t for t in tokens if t.is_word]


def sentence_at(text: str, start: int, end: int) -> str:
    """截取包含 [start, end) 这个区间的那个句子（用于收藏和"在句中的意思"）。

    以 . ! ? 换行 为界；句子太长时截断到 400 字符，避免把整段塞进 API。
    """
    if not text:
        return ""
    start = max(0, min(start, len(text)))
    end = max(start, min(end, len(text)))

    # 向前找起点
    left = start
    while left > 0:
        ch = text[left - 1]
        if ch in SENTENCE_END:
            # 跳过句末引号/括号
            while left - 1 > 0 and text[left - 1] in SENTENCE_BREAK_EXTRA:
                left -= 1
            break
        left -= 1

    # 向后找终点
    right = end
    n = len(text)
    while right < n:
        ch = text[right]
        right += 1
        if ch in SENTENCE_END:
            while right < n and text[right] in SENTENCE_BREAK_EXTRA:
                right += 1
            break

    s = text[left:right].strip()
    if len(s) > 400:
        # 太长就围绕目标词截一个窗口
        mid = start - left
        lo = max(0, mid - 160)
        hi = min(len(s), mid + 160)
        s = ("…" if lo > 0 else "") + s[lo:hi] + ("…" if hi < len(s) else "")
    return s


_PARA_SPLIT = re.compile(r"\n\s*\n")


def split_paragraphs(text: str) -> list[tuple[int, int]]:
    """按空行切段落，返回每段在原文中的 [start, end) 区间。

    阅读器按段落渲染 <p>，但每个 span 用的是全局 offset，
    所以这里只返回区间，不改动文本本身。
    """
    spans: list[tuple[int, int]] = []
    pos = 0
    for m in _PARA_SPLIT.finditer(text):
        seg_start, seg_end = pos, m.start()
        if text[seg_start:seg_end].strip():
            spans.append((seg_start, seg_end))
        pos = m.end()
    if text[pos:].strip():
        spans.append((pos, len(text)))
    if not spans and text.strip():
        spans.append((0, len(text)))
    return spans


def count_words(text: str) -> int:
    return len(WORD_RE.findall(text))
