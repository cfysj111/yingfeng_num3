# -*- coding: utf-8 -*-
"""Prompt 模板（版本化）。

改动这里的文字会直接影响生成质量，所以给每个模板打版本号；实验报告里会记录
用的是哪个版本，方便对比"改完 prompt 到底有没有变好"。
"""

from __future__ import annotations

PROMPT_VERSION = "v1.2"

#: 生成主模板。约束写得越具体，模型越不容易写成"词汇拼盘"。
SYSTEM_GENERATION = """You are a careful English editor who writes graded reading passages \
for adult Chinese learners of English. You write like a real magazine writer: concrete \
scenes, specific nouns, natural rhythm. You never write like a vocabulary exercise."""

SYSTEM_REWRITE = """You are a careful English editor. You rewrite a passage from scratch \
so that it naturally contains every required word, without sounding like a word list."""


def _target_block(targets: list[str]) -> str:
    return ", ".join(targets)


def _target_details(targets: list[str], senses: dict[str, str]) -> str:
    return "\n".join(
        "- " + word + ("; intended meaning: " + senses[word] if senses.get(word) else "")
        for word in targets
    )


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

1. You MUST use every one of these words (inflected forms such as plural, -ed, -ing, \
comparative are fine; you may NOT replace them with a synonym or a related word):
{_target_details(targets, senses or {})}

2. Apart from those words, keep the vocabulary at CEFR {difficulty} or below. \
Avoid rare words, idioms and technical jargon.

3. Length: about {length} words, in {paragraphs} paragraphs.

4. Topic: {topic}. There must be concrete people, a specific place and something \
that actually happens. Real information, not vague musing.

5. Each target word must appear at least once. Do not put two target words in the \
same sentence unless it is truly natural.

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
    user = f"""The previous version failed because these required words were missing:
{_target_block(missing)}

Rewrite the passage completely (a NEW passage, not a patch), keeping all constraints:

1. Use every one of these words in the stated intended meaning (inflected forms allowed, synonyms not allowed):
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


SYSTEM_PARSE = """You are an English syntax teacher for Chinese learners. \
You always answer with a JSON object and nothing else."""


def build_parse_prompt(sentence: str) -> list[dict]:
    """Return a short, structured explanation of the sentence's main clause and modifiers."""
    user = f"""Analyse the syntax of this English sentence:

{sentence}

Return JSON exactly in this shape:
{{
  "main": {{"subject": "...", "verb": "...", "object": "...", "complement": "...", "adverbials": ["..."]}},
  "clauses": [{{"type": "subordinate|relative|participial|appositive", "text": "...", "role": "..."}}],
  "notes": "一句中文说明主干和难点"
}}
"""
    return [
        {"role": "system", "content": SYSTEM_PARSE},
        {"role": "user", "content": user},
    ]
