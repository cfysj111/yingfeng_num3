# -*- coding: utf-8 -*-
"""英文词形还原（lemma）与词族（family）归一。

只做两件判词要用的事：

1. ``lemmatize("studies")`` -> ``"study"``
   屈折变化还原：复数、第三人称单数、过去式、现在分词、比较级。

2. ``same_family("resilience", "resilient")`` -> ``True``
   派生词归族：判断两个词是不是同一个词根派生出来的。

为什么不用第三方库（nltk / spacy / wink）：
- 这两个函数只需要"够判断目标词有没有出现在文章里"，不需要语言学精度；
- 少一个依赖，网页端和命令行端可以共用同一套代码；
- 有词表（COCA 两万词 + 四个考试词表）可以做候选校验，比纯规则准得多。

设计要点：
- ``set_vocab()`` 注入已知词集合后，后缀还原会优先选"这个词表里真的存在"的候选，
  避免 used -> us、being -> be 之类的误判。
- 没有注入词表时退化为纯规则，结果略粗但不会崩。
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

# ---------------------------------------------------------------------------
# 1. 不规则变化表
# ---------------------------------------------------------------------------
# 只收高频且不会引起歧义的形式。像 leaves（leave / leaf）、left（leave / 左）、
# saw（see / 锯子）这种一词多形的，宁可交给规则处理，也不要写死。
IRREGULAR: dict[str, str] = {
    # be / have / do
    "am": "be", "is": "be", "are": "be", "was": "be", "were": "be",
    "been": "be", "being": "be",
    "has": "have", "had": "have", "having": "have",
    "does": "do", "did": "do", "done": "do", "doing": "do",
    # 高频不规则动词
    "went": "go", "gone": "go", "goes": "go",
    "said": "say", "says": "say",
    "got": "get", "gotten": "get", "gets": "get",
    "made": "make", "makes": "make",
    "took": "take", "taken": "take", "takes": "take",
    "came": "come", "comes": "come",
    "seen": "see", "sees": "see",
    "knew": "know", "known": "know", "knows": "know",
    "thought": "think", "thinks": "think",
    "found": "find", "finds": "find",
    "gave": "give", "given": "give", "gives": "give",
    "told": "tell", "tells": "tell",
    "became": "become", "becomes": "become",
    "left": "leave", "felt": "feel", "kept": "keep",
    "brought": "bring", "thought": "think",
    "began": "begin", "begun": "begin", "begins": "begin",
    "held": "hold", "holds": "hold",
    "wrote": "write", "written": "write", "writes": "write",
    "stood": "stand", "stands": "stand",
    "heard": "hear", "hears": "hear",
    "meant": "mean", "means": "mean",
    "ran": "run", "runs": "run",
    "paid": "pay", "pays": "pay",
    "sat": "sit", "sits": "sit",
    "spoke": "speak", "spoken": "speak", "speaks": "speak",
    "led": "lead", "leads": "lead",
    "grew": "grow", "grown": "grow", "grows": "grow",
    "lost": "lose", "loses": "lose",
    "fell": "fall", "fallen": "fall", "falls": "fall",
    "sent": "send", "sends": "send",
    "built": "build", "builds": "build",
    "understood": "understand", "understands": "understand",
    "won": "win", "wins": "win",
    "bought": "buy", "buys": "buy",
    "sold": "sell", "sells": "sell",
    "taught": "teach", "teaches": "teach",
    "caught": "catch", "catches": "catch",
    "fought": "fight", "fights": "fight",
    "forgot": "forget", "forgotten": "forget", "forgets": "forget",
    "chose": "choose", "chosen": "choose", "chooses": "choose",
    "drove": "drive", "driven": "drive", "drives": "drive",
    "ate": "eat", "eaten": "eat", "eats": "eat",
    "slept": "sleep", "sleeps": "sleep",
    "wore": "wear", "worn": "wear", "wears": "wear",
    "threw": "throw", "thrown": "throw", "throws": "throw",
    "flew": "fly", "flown": "fly", "flies": "fly",
    "met": "meet", "meets": "meet",
    "rose": "rise", "risen": "rise", "rises": "rise",
    "sank": "sink", "sunk": "sink",
    "arose": "arise", "arisen": "arise",
    "shook": "shake", "shaken": "shake",
    "stole": "steal", "stolen": "steal",
    "hid": "hide", "hidden": "hide",
    "bit": "bite", "bitten": "bite",
    "beat": "beat", "beaten": "beat",
    "bent": "bend", "burst": "burst", "cast": "cast", "cost": "cost",
    "cut": "cut", "hit": "hit", "hurt": "hurt", "let": "let",
    "put": "put", "quit": "quit", "read": "read", "set": "set",
    "shut": "shut", "spread": "spread", "split": "split",
    # 不规则复数
    "children": "child", "men": "man", "women": "woman",
    "feet": "foot", "teeth": "tooth", "mice": "mouse",
    "geese": "goose", "people": "person",
    # 不规则比较级
    "better": "good", "best": "good",
    "worse": "bad", "worst": "bad",
    "more": "much", "most": "much",
    "less": "little", "least": "little",
    "farther": "far", "farthest": "far",
    "further": "far", "furthest": "far",
}

INVARIANT_S_WORDS = {
    "news", "series", "species", "means", "headquarters", "business",
    "this", "always", "saw",
}

# ---------------------------------------------------------------------------
# 2. 已知词集合（可选注入）
# ---------------------------------------------------------------------------
_VOCAB: Optional[set[str]] = None

_REGEX_WORD = re.compile(r"^[a-z][a-z'\-]*$")


def normalize(word: str) -> str:
    """统一小写、统一撇号、去掉首尾非字母字符。"""
    if not word:
        return ""
    w = word.strip().lower()
    w = w.replace("\u2019", "'").replace("`", "'")
    w = w.strip("'\"()[]{}.,;:!?*_~`/\\|<>")
    return w


def set_vocab(words: Iterable[str]) -> None:
    """注入"已知词"集合，用于校验后缀还原候选是否真实存在。

    传入 None 可以清空（退回纯规则模式）。
    """
    global _VOCAB
    if words is None:
        _VOCAB = None
        return
    _VOCAB = {normalize(w) for w in words if w}
    _VOCAB.discard("")


def get_vocab() -> Optional[set[str]]:
    return _VOCAB


def _in_vocab(w: str) -> bool:
    return _VOCAB is not None and w in _VOCAB


# ---------------------------------------------------------------------------
# 3. 屈折还原
# ---------------------------------------------------------------------------
_VOWELS = set("aeiou")


def _generate_candidates(w: str) -> list[str]:
    """按优先级给出可能的原形候选。顺序即优先级。"""
    n = len(w)
    out: list[str] = []

    def add(x: str) -> None:
        if x and len(x) >= 2 and x not in out:
            out.append(x)

    # 复数 / 第三人称单数
    if n > 4 and w.endswith("ies"):
        add(w[:-3] + "y")          # studies -> study
    if n > 4 and w.endswith("ied"):
        add(w[:-3] + "y")          # studied -> study
    if n > 3 and w.endswith("es"):
        add(w[:-2])                # boxes -> box, goes -> go
        if not w.endswith(("ses", "xes", "zes", "ches", "shes", "sses")):
            add(w[:-1])            # words -> word
    if n > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is", "ous", "'s")):
        add(w[:-1])

    # 过去式 / 过去分词
    if n > 3 and w.endswith("ed"):
        base = w[:-2]
        add(base)                  # walked -> walk
        add(base + "e")            # used -> use
        if len(base) > 2 and base[-1] == base[-2] and base[-1] not in _VOWELS:
            add(base[:-1])         # stopped -> stop
        if base.endswith("i"):
            add(base[:-1] + "y")   # carried -> carry

    # 现在分词 / 动名词
    if n > 4 and w.endswith("ing"):
        base = w[:-3]
        add(base)                  # walking -> walk, sing -> sing(长)
        add(base + "e")            # making -> make
        if len(base) > 2 and base[-1] == base[-2] and base[-1] not in _VOWELS:
            add(base[:-1])         # running -> run
        if base.endswith("i"):
            add(base[:-1] + "y")   # lying -> ly? 误判率高，放最后
        add(base + "y")            # dying -> dy? 同上，仅作兜底

    # 比较级 / 最高级
    if n > 4 and w.endswith("er"):
        add(w[:-2])                # cheaper -> cheap
        add(w[:-1])                # larger -> large
        if w[:-2].endswith("i"):
            add(w[:-3] + "y")      # happier -> happy
        if w[-3] == w[-4] and w[-4] not in _VOWELS:
            add(w[:-3])            # bigger -> big
    if n > 4 and w.endswith("est"):
        add(w[:-3])                # cheapest -> cheap
        add(w[:-2])                # largest -> large
        if w[:-3].endswith("i"):
            add(w[:-4] + "y")      # happiest -> happy
        if w[-4] == w[-5] and w[-5] not in _VOWELS:
            add(w[:-4])            # biggest -> big

    return out


def lemmatize(word: str) -> str:
    """返回词的原形（lemma）。判断"目标词是否出现在文章中"时用它做归一。"""
    w = normalize(word)
    if not w:
        return ""
    if w in INVARIANT_S_WORDS:
        return w
    if w in IRREGULAR:
        return IRREGULAR[w]
    # 很短的光秃词（is / as / he）不做后缀处理
    if len(w) <= 3:
        return w

    candidates = _generate_candidates(w)
    if not candidates:
        return w

    if _VOCAB is not None:
        for c in candidates:
            if c in _VOCAB:
                return c
        # 词表里都没有：如果原词本身在词表里，说明它已经是原形
        if w in _VOCAB:
            return w
        # 否则接受第一个候选（可能是不规则派生，宁可还原过度）
        return candidates[0]

    # 纯规则模式：-s 直接去掉风险很低，-ed/-ing 取第一个候选
    return candidates[0]


# ---------------------------------------------------------------------------
# 4. 派生词归族
# ---------------------------------------------------------------------------
# 只保留"能把一个词砍回词根"的后缀；顺序从长到短，避免部分匹配。
_DERIV_SUFFIXES = (
    "ational", "ization", "isation", "fulness", "ousness", "iveness",
    "ability", "ibility", "ically", "ations", "itions",
    "ancy", "ency", "ance", "ence", "ment", "ness", "tion", "sion",
    "ity", "ety", "ive", "ial", "ical", "ous", "ful", "less",
    "able", "ible", "ant", "ent", "ate", "ify", "ise", "ize",
    "ism", "ist", "ory", "ary", "ery", "al", "ic",
)

_MIN_STEM = 5   # 词根至少 5 个字母才算同一个词族，避免 nat- 这种过度归并


def _strip_to_stems(w: str) -> set[str]:
    stems: set[str] = {w}
    for suf in _DERIV_SUFFIXES:
        if w.endswith(suf):
            base = w[: -len(suf)]
            if len(base) >= 4:
                stems.add(base)
                stems.add(base + "e")     # creat + e -> create
                if base.endswith("i"):
                    stems.add(base[:-1] + "y")
                if len(base) > 2 and base[-1] == base[-2]:
                    stems.add(base[:-1])
    return stems


def family_stems(word: str) -> set[str]:
    """返回该词可能的词根集合（内部用）。"""
    w = normalize(word)
    return _strip_to_stems(w) if w else set()


def same_family(a: str, b: str) -> bool:
    """判断两个词是否同一词根派生（resilience / resilient -> True）。"""
    wa, wb = normalize(a), normalize(b)
    if not wa or not wb:
        return False
    if wa == wb:
        return True
    if lemmatize(wa) == lemmatize(wb):
        return True
    sa, sb = _strip_to_stems(wa), _strip_to_stems(wb)
    for x in sa:
        if len(x) < _MIN_STEM:
            continue
        for y in sb:
            if x == y and len(y) >= _MIN_STEM:
                return True
    return False


def canon(word: str) -> str:
    """判定用的规范形：先做屈折还原，再做一次去后缀的词根化。

    用于"词表里的 abandon 和文章里的 abandoned / abandoning"这种匹配。
    """
    w = normalize(word)
    if not w or not _REGEX_WORD.match(w):
        return w
    return lemmatize(w)
