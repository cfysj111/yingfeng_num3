# -*- coding: utf-8 -*-
"""Prompt 模板（版本化）。

改动这里的文字会直接影响生成质量，所以给每个模板打版本号；实验报告里会记录
用的是哪个版本，方便对比"改完 prompt 到底有没有变好"。
"""

from __future__ import annotations

PROMPT_VERSION = "v1.5"

#: 生成主模板。约束写得越具体，模型越不容易写成"词汇拼盘"。
SYSTEM_GENERATION = """You are a careful English editor who writes graded reading passages \
for adult Chinese learners of English. You write like a real magazine writer: concrete \
scenes, specific nouns, natural rhythm. You never write like a vocabulary exercise."""

SYSTEM_REWRITE = """You are a careful English editor. You rewrite a passage from scratch \
so that it naturally contains every required word, without sounding like a word list."""


def _target_block(targets: list[str]) -> str:
    return ", ".join(targets)


def _target_details(targets: list[str], senses: dict[str, str]) -> str:
    """逐个列出目标。短语要求原样；带 … 的是框架，… 处可填任意词。"""
    lines = []
    for target in targets:
        t = target.strip()
        if "…" in t or "..." in t:
            lines.append(
                "- " + t + " (framework: the words around the ellipsis must appear "
                "exactly in this order; fill the ellipsis with natural words, "
                "do not literally print the ellipsis)")
        elif " " in t:
            lines.append("- " + t +
                         " (multi-word phrase: must appear exactly in this wording and word order)")
        else:
            hint = "; intended meaning: " + senses[target] if senses.get(target) else ""
            lines.append("- " + target + hint)
    return "\n".join(lines)


def build_generation_prompt(
    targets: list[str],
    difficulty: str = "B1",
    topic: str = "a small everyday incident",
    length: int = 700,
    paragraphs: int = 4,
    senses: dict[str, str] | None = None,
) -> list[dict]:
    """第一次生成。"""
    user = f"""Write an English passage with these hard constraints.

1. You MUST use every one of these targets. A single word may take inflected forms \
(plural, -ed, -ing, comparative are fine). A multi-word phrase must appear EXACTLY \
as written, in that order. A target containing an ellipsis (…) is a FRAMEWORK: keep \
the words around it in that exact order and put natural words where the ellipsis is \
(never print "…" itself). You may NOT replace any target with a synonym or a related word:
{_target_details(targets, senses or {})}

2. Apart from those targets, keep the vocabulary at CEFR {difficulty} or below. \
Avoid rare words, idioms and technical jargon.

3. Length: about {length} words, in {paragraphs} paragraphs.

4. Topic: {topic}. There must be concrete people, a specific place and something \
that actually happens. Real information, not vague musing.

5. Each target (word or phrase) must appear at least once, and the phrase must be \
used in a natural sentence of its own. Do not put two targets in the same sentence \
unless it is truly natural.

6. Never list the words, never bold or mark them, never explain them.

7. Output ONLY the passage. No title, no notes, no Chinese, no markdown.

Style: medium-length sentences, mostly concrete nouns and action verbs, \
few abstract adjectives. It should read like a normal magazine piece, not homework.
"""
    return [
        {"role": "system", "content": SYSTEM_GENERATION},
        {"role": "user", "content": user},
    ]


def build_rewrite_prompt(
    targets: list[str],
    missing: list[str],
    difficulty: str = "B1",
    topic: str = "a small everyday incident",
    length: int = 700,
    paragraphs: int = 4,
    senses: dict[str, str] | None = None,
) -> list[dict]:
    """第一版没通过校验时用：带着"缺哪些词"重写全文。

    为什么是"重写全文"而不是"补几句"：局部插入经常造成语义割裂，
    而模型重写一整篇的成功率明显更高。
    """
    user = f"""The previous version failed because these required targets were missing:
{_target_block(missing)}

Rewrite the passage completely (a NEW passage, not a patch), keeping all constraints:

1. Use every one of these targets (single words may be inflected; a multi-word phrase \
must appear exactly as written, in that order; a framework with … keeps the words \
around it in order and fills the gap with natural words; synonyms are not allowed):
{_target_details(targets, senses or {})}

2. Everything else stays at CEFR {difficulty} or below. No rare words, no jargon.

3. About {length} words, {paragraphs} paragraphs.

4. Topic: {topic}. Concrete people, a specific place, something happening.

5. Output ONLY the passage. No title, no notes, no Chinese, no markdown.
"""
    return [
        {"role": "system", "content": SYSTEM_REWRITE},
        {"role": "user", "content": user},
    ]


SYSTEM_SENSE = """You are a bilingual dictionary editor. You explain what a word means \
in one specific sentence, for a Chinese learner. Answer in Chinese, at most 60 characters."""


def build_sense_prompt(word: str, sentence: str, article_context: str = "") -> list[dict]:
    """查词时"在句中的意思"——词典给所有义项，这个只给当前义项。"""
    ctx = f"\nParagraph: {article_context}" if article_context else ""
    user = f"""Sentence: {sentence}
Target word: {word}{ctx}

用一句中文说明 {word} 在这个句子里具体是什么意思，不要罗列词性，不要举别的例子。
"""
    return [
        {"role": "system", "content": SYSTEM_SENSE},
        {"role": "user", "content": user},
    ]


SYSTEM_TRANSLATE = """You are a careful English-Chinese translator for Chinese learners. \
You always answer with a JSON object and nothing else."""


def build_translate_prompt(sentence: str) -> list[dict]:
    """整句翻译：一句自然中文，必要时补一句直译和理解提示。"""
    user = f"""Translate this English sentence into natural, accurate Chinese:

{sentence}

Return JSON exactly in this shape:
{{
  "translation": "一句自然通顺的中文译文",
  "literal": "尽量贴近原文语序的直译（长难句才需要，否则留空字符串）",
  "note": "一句话点出影响理解的关键词、从句或语序难点（没有就留空字符串）"
}}

Rules: translate the WHOLE sentence, do not omit clauses; keep names and numbers accurate; \
all fields are Chinese and concise; no markdown, no text outside JSON.
"""
    return [
        {"role": "system", "content": SYSTEM_TRANSLATE},
        {"role": "user", "content": user},
    ]


SYSTEM_PHRASE = """You are a bilingual dictionary editor specialising in English phrases \
and idioms for Chinese learners. You always answer with a JSON object and nothing else."""


def build_phrase_prompt(phrase: str, sentence: str) -> list[dict]:
    """短语（多词但不是整句）在所在句子里的含义。"""
    user = f"""Sentence: {sentence}
Selected phrase: {phrase}

Explain ONLY the selected phrase as it is used in this sentence.

Return JSON exactly in this shape:
{{
  "meaning": "这个短语在此处的中文意思（一句话，不罗列其他义项）",
  "type": "短语类型，如 动词短语 / 名词短语 / 介词短语 / 习语 / 固定搭配",
  "role": "它在这个句子里充当的成分，如 谓语 / 状语 / 定语 / 主语 / 宾语",
  "note": "用法或搭配上的补充提醒（没有就留空字符串）"
}}

Rules: all values in Chinese and concise; never translate the whole sentence; \
never list dictionary senses that do not apply here; if it is an idiom, say so in "type".
"""
    return [
        {"role": "system", "content": SYSTEM_PHRASE},
        {"role": "user", "content": user},
    ]


SYSTEM_PARSE = """You are an English syntax teacher for Chinese learners. \
You always answer with a JSON object and nothing else. \
You split sentences into contiguous, colour-coded parts without changing any word."""


def build_parse_prompt(sentence: str) -> list[dict]:
    """结构分析，外加一份覆盖整句的成分切分。

    ``segments`` 给前端用来把整句按不同颜色显示：每段 text 必须是原句的
    原文片段、按顺序排列、拼回去等于整句，不能改写或翻译。
    """
    user = f"""Analyse the syntax of this English sentence:

{sentence}

Return JSON exactly in this shape:
{{
  "segments": [{{"text": "exact words from the sentence", "role": "subject|verb|object|complement|adverbial|clause|connector|other"}}],
  "main": {{"subject": "...", "verb": "...", "object": "...", "complement": "...", "adverbials": ["..."]}},
  "clauses": [{{"type": "subordinate|relative|participial|appositive", "text": "...", "role": "..."}}],
  "notes": "一句中文说明主干和难点"
}}

Rules for "segments":
- Split the WHOLE sentence, in order, into contiguous pieces. Joining every "text" \
  (keeping punctuation inside pieces) must reproduce the original sentence exactly: \
  never add, drop or rewrite any word, never translate.
- Assign each piece the role it plays: "subject", "verb", "object", "complement", \
  "adverbial", "clause" (a subordinate/relative clause), "connector" (conjunctions \
  and linking words), or "other" (determiners, punctuation-only pieces, leftovers).
- Keep pieces meaningful: a whole noun phrase, verb phrase, prepositional phrase or \
  subordinate clause. Aim for 3-10 pieces.
- "main" and "clauses" describe the same sentence; they must agree with "segments".
"""
    return [
        {"role": "system", "content": SYSTEM_PARSE},
        {"role": "user", "content": user},
    ]
