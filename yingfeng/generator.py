# -*- coding: utf-8 -*-
"""受控生成流水线：选词 -> 生成 -> 校验 -> 缺词重写。

这是整个产品的核心。它做的不只是"调一次模型"，而是：

    attempt 1: 生成 -> 程序校验
                  ├─ 通过 -> 结束
                  └─ 不通过 -> 把"缺了哪些词"喂回去，重写整篇
    attempt 2: 重写 -> 校验 -> ...
    attempt 3: 仍然不行 -> 接受降级结果，标记 missing，交给下一轮补

为什么要重写整篇而不是补两句：局部插入经常造成语义割裂，
模型"从零重写一篇"的成功率明显更高，成本也只多一次调用。
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Optional

from . import checker as checker_mod
from . import freq as freq_mod
from . import llm as llm_mod
from . import prompts

_TITLE_RE = re.compile(r"^\s*(?:title|标题)\s*[:：].*\n+", re.IGNORECASE)
_MD_MARKS_RE = re.compile(r"(\*\*|__|\*|_|`|#+\s*)")
_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*|```\s*$", re.MULTILINE)


def sanitize_article(text: str) -> str:
    """清理模型输出：去掉代码块围栏、标题行、markdown 标记和多余空行。"""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    t = _FENCE_RE.sub("", t)
    t = _TITLE_RE.sub("", t)
    t = _MD_MARKS_RE.sub("", t)
    lines = [ln.rstrip() for ln in t.split("\n")]
    t = "\n".join(lines)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


@dataclass
class GenerationRequest:
    targets: list[str]
    difficulty: str = "B1"
    topic: str = "a small everyday incident"
    length: int = 700
    paragraphs: int = 4
    max_attempts: int = 3
    senses: dict[str, str] = field(default_factory=dict)

    def normalized(self) -> "GenerationRequest":
        # 目标可以是单词，也可以是短语：只统一大小写与词间空白，不拆词。
        self.targets = [" ".join(t.split()) for t in self.targets if t and t.strip()]
        return self


@dataclass
class Attempt:
    index: int
    article: str
    check: Optional[checker_mod.CheckResult] = None
    error: str = ""
    elapsed: float = 0.0
    usage: Optional[dict] = None


@dataclass
class GenResult:
    ok: bool
    article: str
    check: Optional[checker_mod.CheckResult]
    attempts: int
    history: list[Attempt] = field(default_factory=list)
    model: str = ""
    prompt_version: str = prompts.PROMPT_VERSION
    elapsed: float = 0.0
    error: str = ""
    request: Optional[GenerationRequest] = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "attempts": self.attempts,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "elapsed": round(self.elapsed, 2),
            "error": self.error,
            "check": self.check.to_dict() if self.check else None,
            "targets": self.request.targets if self.request else [],
            "usage": _sum_usage([a.usage for a in self.history]),
            "history": [
                {
                    "index": a.index,
                    "error": a.error,
                    "elapsed": round(a.elapsed, 2),
                    "words": a.check.word_count if a.check else 0,
                    "hit_rate": round(a.check.hit_rate, 4) if a.check else None,
                    "missing": a.check.missing if a.check else [],
                    "reasons": a.check.reasons if a.check else [],
                    "usage": a.usage,
                }
                for a in self.history
            ],
        }


def generate(req: GenerationRequest, client, check_config: Optional[checker_mod.CheckConfig] = None
             ) -> GenResult:
    """跑完整条流水线。失败不抛异常，而是返回 ok=False 的结果。"""
    req = req.normalized()
    started = time.time()
    history: list[Attempt] = []
    best: Optional[Attempt] = None
    last_error = ""

    if not req.targets:
        return GenResult(ok=False, article="", check=None, attempts=0,
                         error="没有目标词", request=req)

    for i in range(max(1, req.max_attempts)):
        attempt_started = time.time()
        try:
            if i == 0:
                messages = prompts.build_generation_prompt(
                    req.targets, req.difficulty, req.topic, req.length, req.paragraphs,
                    req.senses)
            else:
                prev = history[-1]
                missing = prev.check.missing if prev.check else req.targets
                if not missing:
                    missing = req.targets[:1]
                messages = prompts.build_rewrite_prompt(
                    req.targets, missing, req.difficulty, req.topic,
                    req.length, req.paragraphs, req.senses)

            raw = client.chat(messages)
            usage = getattr(client, "last_usage", None)
            article = sanitize_article(raw)
            cfg = check_config or checker_mod.CheckConfig(
                min_words=max(150, round(req.length * 0.65)),
                max_words=max(500, round(req.length * 1.6)),
                allow_family=True,
            )
            result = checker_mod.check(article, req.targets, cfg)
            attempt = Attempt(index=i + 1, article=article, check=result,
                              elapsed=time.time() - attempt_started, usage=usage)
            history.append(attempt)

            # 记录"最好的一次"：命中数最多者优先，其次篇幅更接近目标
            if best is None or _better(attempt, best, req.length):
                best = attempt
            if result.ok:
                break
        except llm_mod.LLMError as exc:
            last_error = str(exc)
            history.append(Attempt(index=i + 1, article="", error=last_error,
                                   elapsed=time.time() - attempt_started))
            # 认证/额度这类错误重试也没有意义
            if exc.status in (401, 402, 403, 404):
                break
        except Exception as exc:
            from .control import LimitError
            if isinstance(exc,LimitError):
                raise
            # 兜底：不让整条流水线炸掉
            last_error = f"生成失败：{exc}"
            history.append(Attempt(index=i + 1, article="", error=last_error,
                                   elapsed=time.time() - attempt_started))
            break

    elapsed = time.time() - started
    if best is None:
        return GenResult(ok=False, article="", check=None, attempts=len(history),
                         history=history, model=_model_name(client),
                         elapsed=elapsed, error=last_error or "生成失败", request=req)

    return GenResult(
        ok=bool(best.check and best.check.ok),
        article=best.article,
        check=best.check,
        attempts=len(history),
        history=history,
        model=_model_name(client),
        elapsed=elapsed,
        error="" if (best.check and best.check.ok) else (last_error or "未达到质量要求"),
        request=req,
    )


def _model_name(client) -> str:
    cfg = getattr(client, "config", None)
    if cfg is not None:
        return f"{getattr(cfg, 'provider', '?')}:{getattr(cfg, 'model', '?')}"
    return getattr(client, "provider", "?")


def _sum_usage(items: list[Optional[dict]]) -> Optional[dict]:
    totals: dict[str, int] = {}
    for usage in items:
        for key, value in (usage or {}).items():
            totals[key] = totals.get(key, 0) + int(value)
    return totals or None


def _better(a: Attempt, b: Attempt, target_length: int) -> bool:
    """比较两次尝试哪个更好：命中数 > 篇幅接近度 > 超纲词比例。"""
    if a.check is None:
        return False
    if b.check is None:
        return True
    if len(a.check.missing) != len(b.check.missing):
        return len(a.check.missing) < len(b.check.missing)
    da = abs(a.check.word_count - target_length)
    db = abs(b.check.word_count - target_length)
    if da != db:
        return da < db
    return a.check.rare_ratio < b.check.rare_ratio


def pick_targets(n: int = 10, list_keys: Optional[list[str]] = None,
                 exclude: Optional[list[str]] = None) -> list[str]:
    """从词表里按"分层抽词"规则挑 n 个目标词。"""
    return freq_mod.sample_targets(n, list_keys=list_keys, exclude=exclude or [])
