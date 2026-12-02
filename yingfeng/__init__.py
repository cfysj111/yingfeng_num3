# -*- coding: utf-8 -*-
"""迎风三号 · 语境单词记忆 —— 核心库。

模块职责一览：

- ``lemma``     词形还原与词族归并（判断"目标词有没有出现"的基础）
- ``tokenizer`` 分词 + 字符位置（阅读器渲染与标注定位的基础）
- ``freq``      词频表 / 考试词表加载与分层抽词
- ``checker``   生成质量校验（命中率、超纲词密度、篇幅）
- ``prompts``   版本化的 prompt 模板
- ``llm``       模型调用（OpenAI 兼容 + 本地 mock）
- ``generator`` 受控生成流水线（生成 → 校验 → 重写）
- ``db``        SQLite 数据层
- ``states``    生词状态机（软去除 / 降级）
- ``dicts``     查词（词典 API + 缓存）
"""

__version__ = "0.2.0"
__all__ = ["lemma", "tokenizer", "freq", "checker", "prompts", "llm", "generator"]
