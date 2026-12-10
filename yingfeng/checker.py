# -*- coding: utf-8 -*-
"""生成质量校验器（第 0 周的核心）。

它要回答一个问题：**模型说它把这 12 个词都写进去了，是真的吗？**

答案不能靠模型的自我报告——那玩意儿的准确率很低。所以这里全部用程序算：

1. 目标词命中：把文章切词、还原、和目标词做三级比对
   （完全一致 / 屈折变化 / 同词根派生），任何一级都不算"没写进去"；
2. 超纲词密度：目标词之外的词里，词频排名 > 8000 的占比。
   这个数字太高，文章就是"AI 味词汇拼盘"，读不下去；
3. 篇幅与句长：太短说明模型偷工减料。

结果直接决定生成流水线要不要重写。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from . import freq as freq_mod
from . import lemma as lemma_mod
from . import tokenizer as tok_mod

# 句末标点，用于估算平均句长
_SENT_SPLIT = re.compile(r"[.!?]+")

#: 短语匹配时的清理规则：只保留字母、数字、撇号和 …（框架占位符），其余当分隔符。
_PHRASE_CLEAN_RE = re.compile(r"[^0-9a-z\u4e00-\u9fff'…]+", re.IGNORECASE)

#: 短语目标允许词间有不同数量的空白，统一压成单空格后再整串比对。
def phrase_key(text: str) -> str:
    """压成「小写 + 单词间单空格」，保留 … 占位符（否则框架会退化成普通短语）。"""
    cleaned = _PHRASE_CLEAN_RE.sub(" ", (text or "").lower().replace("...", "…"))
    return " ".join(cleaned.split())


def is_phrase(target: str) -> bool:
    """含空格或含 … 的目标准按短语处理（不做屈折/词族匹配）。"""
    t = (target or "").strip()
    return " " in t or "…" in t or "..." in t


#: 省略号占位符。带它的目标是「框架」：前后词必须按序原样出现，中间允许任意词。
WILDCARD = "…"


def _target_parts(target: str) -> list[str]:
    """把目标拆成词序列，… 单独作为一段保留下来。"""
    out: list[str] = []
    for raw in (target or "").lower().replace("...", " " + WILDCARD + " ").split():
        if raw == WILDCARD:
            out.append(WILDCARD)
            continue
        cleaned = _PHRASE_CLEAN_RE.sub(" ", raw).strip()
        if cleaned:
            out.extend(cleaned.split())
    return out


def _match_wildcard(parts: list[str], words: list[str]) -> tuple[bool, str]:
    """框架匹配：… 可吃掉 0 个或多个任意词，其余词必须按序完全一致。

    返回 (是否命中, 实际匹配到的原文片段)。用最短优先的回溯，
    目标通常只有几个词，开销可以忽略。
    """
    n, m = len(parts), len(words)

    def rec(pi: int, wi: int) -> Optional[int]:
        if pi == n:
            return wi
        if parts[pi] == WILDCARD:
            for k in range(wi, m + 1):
                end = rec(pi + 1, k)
                if end is not None:
                    return end
            return None
        if wi < m and words[wi] == parts[pi]:
            return rec(pi + 1, wi + 1)
        return None

    for start in range(m):
        end = rec(0, start)
        if end is not None:
            return True, " ".join(words[start:end])
    return False, ""

#: 功能词白名单。词频表里偶尔缺 a/an/of 这类超高频词（因为列表按 lemma 合并），
#: 如果直接按"查不到名次 = 超纲"处理，一篇好文章会被误杀。
#: 宁可漏判超纲，也不能误杀——所以这里保守地放行功能词。
FUNCTION_WORDS = set("""
a an the and or but nor so yet if then than that this these those there here
i you he she it we they me him her us them my your his its our their mine yours
am is are was were be been being do does did done have has had having
will would shall should can could may might must ought
of to in on at by for with from into onto upon about above below between
under over through during before after since until while as because though
although unless whether either neither both each every any some no not none
all most more much many few little less least own same other another such
what which who whom whose when where why how very too also just only even
up down out off again once always never often sometimes usually already still
""".split())


@dataclass
class CheckConfig:
    min_words: int = 400            # 少于这么多词就算不合格
    max_words: int = 2000
    rare_threshold: int = 8000      # 词频排名超过这个值视为"超纲词"
    rare_limit: float = 0.03        # 超纲词占比上限
    allow_family: bool = True       # 同词族只作为提示，不满足目标覆盖
    min_hit_rate: float = 0.9       # 命中率下限（允许少量降级）


@dataclass
class TargetMatch:
    target: str
    matched: bool
    mode: str                       # exact | inflection | family | none
    surfaces: list[str] = field(default_factory=list)
    first_index: Optional[int] = None


@dataclass
class CheckResult:
    ok: bool
    targets: list[str]
    matches: list[TargetMatch]
    missing: list[str]
    hit_rate: float                 # 含派生词命中的命中率
    strict_hit_rate: float          # 只算完全一致 + 屈折变化
    family_hits: list[str]
    word_count: int
    unique_words: int
    rare_ratio: float               # 超纲词占比
    rare_words: list[str]
    avg_sentence_len: float
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "hit_rate": round(self.hit_rate, 4),
            "strict_hit_rate": round(self.strict_hit_rate, 4),
            "missing": self.missing,
            "family_hits": self.family_hits,
            "word_count": self.word_count,
            "unique_words": self.unique_words,
            "rare_ratio": round(self.rare_ratio, 4),
            "rare_words": self.rare_words[:40],
            "avg_sentence_len": round(self.avg_sentence_len, 2),
            "reasons": self.reasons,
            "matches": [
                {"target": m.target, "matched": m.matched, "mode": m.mode,
                 "surfaces": m.surfaces[:5], "first_index": m.first_index}
                for m in self.matches
            ],
        }

    def missing_text(self) -> str:
        return ", ".join(self.missing)


def _sentence_lengths(text: str) -> list[int]:
    parts = [p.strip() for p in _SENT_SPLIT.split(text)]
    return [len(p.split()) for p in parts if p.strip()]


def check(article: str, targets: Iterable[str],
          config: Optional[CheckConfig] = None) -> CheckResult:
    """校验一篇文章是否满足"包含全部目标词 + 可读"的要求。"""
    cfg = config or CheckConfig()
    text = (article or "").strip()
    raw_targets = [t.strip() for t in targets if t and t.strip()]

    tokens = tok_mod.tokenize(text)
    words = [t for t in tokens if t.is_word]
    word_count = len(words)
    # 短语目标用"整串出现"判断：把全文压成小写单词序列，前后补空格避免半词误配
    phrase_text = " " + phrase_key(text) + " "

    # lemma -> [(surface, index)]
    by_lemma: dict[str, list[tuple[str, int]]] = {}
    by_surface: dict[str, list[tuple[str, int]]] = {}
    unique_lemmas: list[str] = []
    seen_lemmas: set[str] = set()
    for t in words:
        low = lemma_mod.normalize(t.surface)
        by_surface.setdefault(low, []).append((t.surface, t.i))
        lm = t.lemma or low
        by_lemma.setdefault(lm, []).append((t.surface, t.i))
        if lm not in seen_lemmas:
            seen_lemmas.add(lm)
            unique_lemmas.append(lm)

    target_lemma_set = set()
    matches: list[TargetMatch] = []
    for target in raw_targets:
        # 多词目标：要求短语原样出现（词序不变、允许标点隔开），
        # 不参加屈折变化和词族匹配——换了搭配就不是同一个短语了。
        if is_phrase(target):
            key = phrase_key(target)
            parts = _target_parts(target)
            if WILDCARD in parts:
                hit, surface = _match_wildcard(parts, phrase_text.strip().split())
                mode = "phrase_wild" if hit else "none"
                surfaces = [surface] if hit else []
            else:
                hit = bool(key) and (" " + key + " ") in phrase_text
                mode = "phrase" if hit else "none"
                surfaces = []
            for part in parts:
                if part != WILDCARD:
                    target_lemma_set.add(part)
                    target_lemma_set.add(lemma_mod.lemmatize(part))
            matches.append(TargetMatch(
                target=key or target.strip().lower(),
                matched=hit,
                mode=mode,
                surfaces=surfaces,
                first_index=None,
            ))
            continue

        t_norm = lemma_mod.normalize(target)
        t_lemma = lemma_mod.lemmatize(t_norm)
        target_lemma_set.add(t_lemma)
        target_lemma_set.add(t_norm)

        hits: list[tuple[str, int]] = []
        mode = "none"
        if t_norm in by_surface:
            hits = by_surface[t_norm]
            mode = "exact"
        elif t_lemma in by_lemma:
            hits = by_lemma[t_lemma]
            mode = "inflection"
        elif cfg.allow_family:
            for lm in unique_lemmas:
                if lemma_mod.same_family(t_norm, lm):
                    hits = by_lemma.get(lm, [])
                    mode = "family"
                    break

        surfaces = [s for s, _ in hits]
        first_idx = min((i for _, i in hits), default=None)
        matches.append(TargetMatch(
            target=t_norm,
            matched=bool(hits),
            mode=mode if hits else "none",
            surfaces=surfaces,
            first_index=first_idx,
        ))

    covered_modes = ("exact", "inflection", "phrase", "phrase_wild")
    missing = [m.target for m in matches if m.mode not in covered_modes]
    total = max(1, len(matches))
    hit_rate = (total - len(missing)) / total
    strict_matched = sum(1 for m in matches if m.mode in covered_modes)
    strict_hit_rate = strict_matched / total
    family_hits = [m.target for m in matches if m.mode == "family"]

    # ---- 超纲词密度 ----
    # 只统计"读起来真的会卡住"的词。两类东西一律不算：
    #   1. 缩写和所有格（didn't / it's / harbor's）——它们不是词汇难度；
    #   2. 词频表里查不到、首字母却又大写的词（Kai / Liyue / Saturday）——
    #      这是专名，不是"超纲词"。宁可漏判，也不能拿人名把一篇好文章判死：
    #      之前一篇原神同人因为 9.2% 的"超纲"被判失败，其中大半是角色名。
    reg = freq_mod.load_registry()
    rare: list[str] = []
    for t in words:
        low = lemma_mod.normalize(t.surface)
        if not low or low in target_lemma_set:
            continue
        if "'" in t.surface or "\u2019" in t.surface:
            continue
        r = reg.rank_of(low)
        if r is None:
            # 词频表里查不到：功能词直接放行，太短的词也不追究
            if low in FUNCTION_WORDS or len(low) <= 2:
                continue
            if t.surface[:1].isupper():
                continue
            rare.append(low)
        elif r > cfg.rare_threshold:
            rare.append(low)
    rare_ratio = len(rare) / word_count if word_count else 1.0

    sent_lens = _sentence_lengths(text)
    avg_sent = sum(sent_lens) / len(sent_lens) if sent_lens else 0.0

    reasons: list[str] = []
    if missing:
        reasons.append(f"缺 {len(missing)} 个目标（单词或短语）：{', '.join(missing)}")
    if hit_rate < cfg.min_hit_rate:
        reasons.append(f"命中率 {hit_rate:.0%} 低于 {cfg.min_hit_rate:.0%}")
    if rare_ratio > cfg.rare_limit:
        reasons.append(f"超纲词占比 {rare_ratio:.1%} 超过 {cfg.rare_limit:.0%}")
    if word_count < cfg.min_words:
        reasons.append(f"篇幅 {word_count} 词少于 {cfg.min_words}")
    if word_count > cfg.max_words:
        reasons.append(f"篇幅 {word_count} 词超过 {cfg.max_words}")

    return CheckResult(
        ok=not reasons,
        targets=[m.target for m in matches],
        matches=matches,
        missing=missing,
        hit_rate=hit_rate,
        strict_hit_rate=strict_hit_rate,
        family_hits=family_hits,
        word_count=word_count,
        unique_words=len(seen_lemmas),
        rare_ratio=rare_ratio,
        rare_words=sorted(set(rare)),
        avg_sentence_len=avg_sent,
        reasons=reasons,
    )
