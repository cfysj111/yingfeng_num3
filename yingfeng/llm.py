# -*- coding: utf-8 -*-
"""模型调用层。

设计目标：**只写一套代码，换供应商只改两个字符串**（base_url 和 model）。
因为现在几乎每家（DeepSeek / OpenAI / 通义 / Kimi / 硅基流动）都是 OpenAI 兼容格式。

只依赖标准库 urllib，不装 requests —— 少一个依赖，网页端和命令行端共用。

密钥来源（优先级从高到低）：
1. 函数参数显式传入（网页里填的 key 走这条）
2. 环境变量 DEEPSEEK_API_KEY / OPENAI_API_KEY / LLM_API_KEY
3. program/keys.json（本地私用，已加入 .gitignore）

provider 里的 mock 不联网，用于在没有 key 的情况下把整条流水线跑通。
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Optional

PROVIDERS: dict[str, dict] = {
    "deepseek": {"base_url": "https://api.deepseek.com", "model": "deepseek-chat"},
    "openai": {"base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "moonshot": {"base_url": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k"},
    "siliconflow": {"base_url": "https://api.siliconflow.cn/v1", "model": "deepseek-ai/DeepSeek-V3"},
    "dashscope": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                  "model": "qwen-plus"},
    "mock": {"base_url": "", "model": "mock-editor"},
}

KEYS_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "keys.json")


class LLMError(RuntimeError):
    """模型调用失败。message 是给用户看的中文提示。"""

    def __init__(self, message: str, status: Optional[int] = None, raw: str = ""):
        super().__init__(message)
        self.status = status
        self.raw = raw


@dataclass
class LLMConfig:
    provider: str = "deepseek"
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    temperature: float = 0.8
    max_tokens: int = 4000
    timeout: int = 120

    def resolved(self) -> "LLMConfig":
        """补齐默认的 base_url / model。"""
        info = PROVIDERS.get(self.provider, {})
        if not self.base_url:
            self.base_url = info.get("base_url", "")
        if not self.model:
            self.model = info.get("model", "")
        return self

    def describe(self) -> str:
        host = re.sub(r"^https?://", "", self.base_url or "").split("/")[0]
        return f"{self.provider} · {self.model} @ {host or '本地'}"


def _load_keys_file() -> dict:
    if not os.path.exists(KEYS_FILE):
        return {}
    try:
        with open(KEYS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _env_key(provider: str) -> str:
    return (os.environ.get("LLM_API_KEY")
            or os.environ.get(f"{provider.upper()}_API_KEY")
            or os.environ.get("DEEPSEEK_API_KEY")
            or "")


def resolve_config(provider: Optional[str] = None, api_key: Optional[str] = None,
                   model: Optional[str] = None, base_url: Optional[str] = None,
                   **kw) -> LLMConfig:
    """按"显式参数 > 环境变量 > keys.json"的顺序拼出配置。"""
    saved = _load_keys_file()
    prov = (provider or os.environ.get("LLM_PROVIDER")
            or saved.get("provider") or "deepseek").strip().lower()
    cfg = LLMConfig(provider=prov)
    cfg.base_url = (base_url or saved.get("base_url") or "").strip()
    cfg.model = (model or saved.get("model") or "").strip()
    cfg.api_key = (api_key or "").strip() or _env_key(prov) or (saved.get("api_key") or "").strip()
    for k, v in kw.items():
        if v is not None and hasattr(cfg, k):
            setattr(cfg, k, v)
    return cfg.resolved()


def has_key(cfg: LLMConfig) -> bool:
    return bool(cfg.api_key) or cfg.provider == "mock"


# ---------------------------------------------------------------------------
# 真实客户端
# ---------------------------------------------------------------------------
_FENCE_RE = re.compile(r"^\s*```[a-zA-Z]*\s*|\s*```\s*$")


def strip_code_fence(text: str) -> str:
    t = (text or "").strip()
    if t.startswith("```"):
        t = _FENCE_RE.sub("", t).strip()
        # 处理 ```json\n{...}\n``` 只被去掉一边的情况
        if t.endswith("```"):
            t = t[:-3].strip()
    return t


class LLMClient:
    """OpenAI 兼容的 chat/completions 客户端。"""

    def __init__(self, config: LLMConfig):
        self.config = config.resolved()
        self.last_usage: Optional[dict] = None
        if not self.config.base_url:
            raise LLMError("还没有设置模型地址（base_url）")
        self.url = self.config.base_url.rstrip("/") + "/chat/completions"

    # -- 公共接口 -------------------------------------------------------
    def chat(self, messages: list[dict], temperature: Optional[float] = None,
             max_tokens: Optional[int] = None, json_mode: bool = False) -> str:
        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature if temperature is None else temperature,
            "max_tokens": self.config.max_tokens if max_tokens is None else max_tokens,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        body = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key}",
            "User-Agent": "yingfeng/0.1",
        }

        last_error: Optional[Exception] = None
        for attempt in range(3):
            from . import ai_service
            reservation = ai_service.before_attempt()
            self.last_usage = None
            req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.config.timeout) as resp:
                    raw = resp.read().decode("utf-8", "replace")
                content = self._extract_content(raw)
                ai_service.after_attempt(reservation, 'succeeded', self.last_usage)
                return content
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:500]
                except Exception:
                    pass
                try:
                    error_doc=json.loads(detail)
                    usage=error_doc.get('usage') if isinstance(error_doc,dict) else None
                    self.last_usage=({k:int(usage[k]) for k in ('prompt_tokens','completion_tokens','total_tokens')
                                      if isinstance(usage,dict) and isinstance(usage.get(k),(int,float))}
                                     if isinstance(usage,dict) else None)
                except (TypeError,ValueError):
                    self.last_usage=None
                if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                    last_error = exc
                    ai_service.after_attempt(reservation, 'retryable_failure',self.last_usage)
                    time.sleep(1.5 * (attempt + 1))
                    continue
                ai_service.after_attempt(reservation, 'failed',self.last_usage)
                raise LLMError(self._friendly_error(exc.code, detail),
                               status=exc.code, raw=detail) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                ai_service.after_attempt(reservation, 'unknown')
                if attempt < 2:
                    last_error = exc
                    time.sleep(1.5 * (attempt + 1))
                    continue
                raise LLMError("连不上模型服务，请检查网络或 base_url") from exc
            except Exception:
                ai_service.after_attempt(reservation, 'failed', self.last_usage)
                raise
        raise LLMError(f"模型服务连续失败：{last_error}")

    def chat_json(self, messages: list[dict], **kw) -> dict:
        text = self.chat(messages, json_mode=True, **kw)
        return parse_json_loose(text)

    # -- 内部 -----------------------------------------------------------
    def _extract_content(self, raw: str) -> str:
        try:
            doc = json.loads(raw)
        except ValueError as exc:
            raise LLMError("模型返回的不是合法 JSON", raw=raw[:500]) from exc
        if isinstance(doc, dict) and doc.get("error"):
            err = doc["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            raise LLMError("模型服务返回错误", raw=raw[:500])
        usage = doc.get("usage") if isinstance(doc, dict) else None
        self.last_usage = ({k: int(usage[k]) for k in ("prompt_tokens", "completion_tokens", "total_tokens")
                            if isinstance(usage, dict) and isinstance(usage.get(k), (int, float))}
                           if isinstance(usage, dict) else None)
        try:
            content = doc["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMError("模型返回格式不符合预期", raw=raw[:500]) from exc
        if content is None:
            raise LLMError("模型没有返回内容（可能触发了内容审核）")
        return content.strip()

    @staticmethod
    def _friendly_error(code: int, detail: str) -> str:
        if code == 401:
            return "API Key 无效或未填写，请到设置里检查"
        if code == 402:
            return "账户余额不足，请先充值"
        if code == 403:
            return "这个 Key 没有权限调用该模型"
        if code == 404:
            return "模型名或地址不对（404），请检查 base_url 和 model"
        if code == 429:
            return "请求太频繁或额度用尽，稍后再试"
        if code >= 500:
            return "模型服务暂时不可用，稍后再试"
        return f"调用失败（HTTP {code}）"


def parse_json_loose(text: str) -> dict:
    """尽量从模型输出里抠出 JSON（容忍代码块包裹、前后废话）。"""
    t = strip_code_fence(text)
    try:
        doc = json.loads(t)
        return doc if isinstance(doc, dict) else {"value": doc}
    except ValueError:
        pass
    start = t.find("{")
    end = t.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(t[start:end + 1])
        except ValueError:
            pass
    raise LLMError("模型没有按要求返回 JSON", raw=text[:300])


# ---------------------------------------------------------------------------
# Mock 客户端（不需要 key，用来验证流水线本身）
# ---------------------------------------------------------------------------
_FILLER_A = """The bakery on the corner opened at six. Anna put the bread on the shelf \
and turned the sign in the window. Outside, the street was still wet from the night \
before, and a man with a small dog stood under the tree, waiting for the bus that \
always came late. She watched him for a moment, then went back to work.

Her sister had left the shop a year ago, and Anna still found notes in the drawers: \
a list of orders, a phone number, a page torn from a book. She kept them all. The \
shop was small but people knew it, and on cold mornings there was a line at the door \
by seven. She liked that. She liked the sound of the bell when someone came in, and \
the way people said good morning as if they meant it.

That week the weather changed. The rain stopped, the air turned warm, and the whole \
street seemed to move a little faster. Anna began to open the windows in the morning \
and leave them open until the light went. Business was good. She wrote the numbers \
in a small book every evening, and the numbers were better than last year.

But something was wrong. She was tired in a way that sleep did not fix, and some \
mornings she stood in the back room for a long time before she could remember what \
she was doing there. It was not a big thing. It was the kind of thing you tell \
yourself is nothing, and then you tell yourself again.
"""

_FILLER_B = """By the end of the month she had made a decision, though she could not \
have said when. She called the number on the old note and a woman answered. They \
talked for twenty minutes about bread and about the shop and about her sister, and \
when she put the phone down she sat still for a while and listened to the street.

The next morning she did the same work she had done for years, and it felt different. \
Nothing had changed in the shop. The same bread went out at the same time. The same \
man with the same dog waited for the same bus. But she had stopped carrying the whole \
thing alone, and that turned out to be most of what she needed.

She kept the notes in the drawer. She kept the small book with the numbers. Some \
evenings she still stood in the back room and forgot what she came for, and she \
decided that was allowed.
"""

_MOCK_SENTENCES = [
    "That evening the two of them talked about {w} until the light went.",
    "It was a small thing, but it showed {w} in a way she had not expected.",
    "He wrote {w} on the back of an envelope and put it in his pocket.",
    "The old woman said {w} was the only reason she still came to the shop.",
    "There was {w} in the way he closed the door, and she noticed it.",
]


class MockClient:
    """假的模型：不需要 key，按固定套路生成，专门用来测流水线。

    行为：第一次少写一个目标词（模拟真实模型的漏词），第二次补齐。
    这样 ``generate()`` 的重写循环会被真实触发一遍。
    """

    provider = "mock"

    def __init__(self, config: Optional[LLMConfig] = None):
        self.config = config or LLMConfig(provider="mock", model="mock-editor")
        self.calls = 0
        self.last_usage = None

    def describe(self) -> str:
        return "mock · 本地模拟（不联网）"

    def chat(self, messages: list[dict], **kw) -> str:
        self.calls += 1
        text = "\n\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
        targets = self._extract_targets(text)
        # 重写请求（带着"缺了哪些词"来的）就补齐，首次生成故意漏最后一个词
        is_rewrite = "previous version" in text.lower()
        return self._compose(targets, drop_last=not is_rewrite)

    def chat_json(self, messages: list[dict], **kw) -> dict:
        """按提示词种类分别返回翻译 / 短语 / 结构分析的假数据。

        这样不开真实模型也能把阅读面板的三个视图都走通一遍。
        """
        self.calls += 1
        text = "\n\n".join(m.get("content", "") for m in messages if m.get("role") == "user")
        if "Translate this English sentence" in text:
            sentence = self._prompt_sentence(
                text, "Translate this English sentence into natural, accurate Chinese:")
            return {"translation": "（mock 译文）" + (sentence or "这句话。"),
                    "literal": "", "note": "（mock 输出，未调用真实模型）"}
        if "Selected phrase:" in text:
            phrase = ""
            for line in text.splitlines():
                if line.strip().startswith("Selected phrase:"):
                    phrase = line.strip()[len("Selected phrase:"):].strip()
                    break
            return {"meaning": "（mock）这个短语在这里表示「" + (phrase or "…") + "」。",
                    "type": "固定搭配", "role": "状语",
                    "note": "（mock 输出，未调用真实模型）"}
        sentence = self._prompt_sentence(text, "Analyse the syntax of this English sentence:")
        words = (sentence or "She talked about it").split(" ")
        cut = max(1, len(words) // 3)
        pieces = [" ".join(words[:cut]), " ".join(words[cut:cut * 2]),
                  " ".join(words[cut * 2:])]
        roles = ["subject", "verb", "object"]
        segments = [{"text": p, "role": roles[i]} for i, p in enumerate(pieces) if p.strip()]
        return {
            "segments": segments,
            "main": {"subject": segments[0]["text"] if segments else "She",
                     "verb": segments[1]["text"] if len(segments) > 1 else "talked",
                     "object": segments[2]["text"] if len(segments) > 2 else "about it",
                     "complement": "", "adverbials": []},
            "clauses": [], "notes": "（mock 输出，未调用真实模型）",
        }

    @staticmethod
    def _prompt_sentence(text: str, marker: str) -> str:
        at = text.find(marker)
        if at < 0:
            return ""
        tail = text[at + len(marker):]
        stop = tail.find("Return JSON")
        if stop >= 0:
            tail = tail[:stop]
        return " ".join(tail.split()).strip()

    # -- 内部 -----------------------------------------------------------
    @staticmethod
    def _extract_targets(text: str) -> list[str]:
        """从 prompt 里扒出目标词那一行（逗号分隔、全是英文小词的那行）。"""
        detailed = re.findall(r"^- ([a-zA-Z'-]+)(?:; intended meaning:.*)?$", text, re.MULTILINE)
        if detailed:
            return list(dict.fromkeys(detailed))
        for line in text.splitlines():
            stripped = line.strip().rstrip(".")
            if not stripped or "," not in stripped:
                continue
            parts = [p.strip() for p in stripped.split(",") if p.strip()]
            if len(parts) >= 2 and all(re.fullmatch(r"[a-zA-Z'\-]+", p) for p in parts):
                return parts
        return []

    def _compose(self, targets: list[str], drop_last: bool = False) -> str:
        include = targets
        if drop_last and len(targets) > 1:
            include = targets[:-1]
        lines = [_FILLER_A]
        for i, w in enumerate(include):
            lines.append(_MOCK_SENTENCES[i % len(_MOCK_SENTENCES)].format(w=w))
        body = "\n".join(lines) + "\n\n" + _FILLER_B
        return body.strip()


# ---------------------------------------------------------------------------
# 工厂
# ---------------------------------------------------------------------------
def make_client(config: Optional[LLMConfig] = None, provider: Optional[str] = None,
                api_key: Optional[str] = None) -> LLMClient:
    cfg = config or resolve_config(provider=provider, api_key=api_key)
    if cfg.provider == "mock":
        from . import ai_service
        if ai_service.ACTIVE_CALL.get():
            return ai_service.MeteredMock(MockClient(cfg))
        return MockClient(cfg)          # type: ignore[return-value]
    return LLMClient(cfg)


def probe(cfg: LLMConfig, timeout: int = 30) -> tuple[bool, str]:
    """用一次极小的请求测试配置是否可用，供设置页的"测试连接"使用。"""
    try:
        client = make_client(cfg)
        client.chat([{"role": "user", "content": "Reply with the single word: ok"}],
                    temperature=0, max_tokens=8)
        return True, "连接成功"
    except LLMError as exc:
        return False, str(exc)
    except Exception as exc:                                   # 兜底，不让页面崩
        return False, f"连接失败：{exc}"
