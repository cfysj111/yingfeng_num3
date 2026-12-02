# -*- coding: utf-8 -*-
"""第 0 周实验台：验证"受控生成 + 程序校验 + 缺词重写"到底能做到什么水平。

用法示例：

    # 1) 不用 key，先验证流水线本身是通的
    python scripts/experiment.py --provider mock --runs 2

    # 2) 用真实模型跑（需要 key）
    set DEEPSEEK_API_KEY=sk-xxxx
    python scripts/experiment.py --runs 5 --lists cet6,kaoyan --n 10

    # 3) 只检查一篇文章，不生成
    python scripts/experiment.py --article ..\\some.txt --words abandon,resilient

输出：控制台摘要 + experiments/exp-时间戳/report.json + report.md
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import random
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM_DIR = os.path.dirname(HERE)
if PROGRAM_DIR not in sys.path:
    sys.path.insert(0, PROGRAM_DIR)

from yingfeng import checker as checker_mod          # noqa: E402
from yingfeng import freq as freq_mod                # noqa: E402
from yingfeng import generator as gen_mod            # noqa: E402
from yingfeng import llm as llm_mod                  # noqa: E402


def parse_args(argv=None):
    p = argparse.ArgumentParser(description="迎风三号 · 第 0 周生成实验")
    p.add_argument("--provider", default="auto",
                   help="mock / deepseek / openai / moonshot / siliconflow / dashscope / auto")
    p.add_argument("--model", default="", help="覆盖模型名")
    p.add_argument("--base-url", default="", help="覆盖接口地址")
    p.add_argument("--api-key", default="", help="直接给 key（不推荐，优先用环境变量）")
    p.add_argument("--runs", type=int, default=3, help="跑几轮独立实验")
    p.add_argument("--n", type=int, default=10, help="每轮目标词个数")
    p.add_argument("--words", default="", help="手动指定目标词，逗号分隔（优先于抽词）")
    p.add_argument("--lists", default="", help="从哪些词表抽词，如 cet4,cet6,kaoyan")
    p.add_argument("--difficulty", default="B1")
    p.add_argument("--topic", default="a small everyday incident")
    p.add_argument("--length", type=int, default=700)
    p.add_argument("--max-attempts", type=int, default=3)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", default=os.path.join(PROGRAM_DIR, "experiments"))
    p.add_argument("--article", default="", help="只校验一篇文章，不生成")
    return p.parse_args(argv)


def human_now() -> str:
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def stamp() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def resolve_client(args):
    provider = args.provider
    if provider == "auto":
        cfg = llm_mod.resolve_config()
        provider = cfg.provider if cfg.api_key else "mock"
        if provider == "mock":
            print("[提示] 没有找到 API Key，自动使用 mock（本地模拟，不联网）。")
            print("       想跑真实数据：set DEEPSEEK_API_KEY=sk-xxxx 后再运行。\n")
    cfg = llm_mod.resolve_config(provider=provider, api_key=args.api_key or None,
                                 model=args.model or None, base_url=args.base_url or None)
    if provider != "mock" and not cfg.api_key:
        print(f"[错误] provider={provider} 但没有 API Key。")
        print("       设置环境变量 DEEPSEEK_API_KEY，或先用 --provider mock 验证流程。")
        sys.exit(2)
    return llm_mod.make_client(cfg)


def pick_words(args, rng, run_index: int) -> list[str]:
    manual = [w.strip() for w in args.words.split(",") if w.strip()]
    if manual:
        if len(manual) >= args.n:
            start = (run_index * args.n) % len(manual)
            rotated = manual[start:] + manual[:start]
            return rotated[:args.n]
        return manual
    list_keys = [k.strip() for k in args.lists.split(",") if k.strip()] or None
    return freq_mod.sample_targets(args.n, list_keys=list_keys, rng=rng)


def check_article(path: str, words: list[str]) -> int:
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    result = checker_mod.check(text, words)
    print(f"文件：{path}")
    print(f"词数：{result.word_count}  唯一词：{result.unique_words}  "
          f"平均句长：{result.avg_sentence_len:.1f}")
    print(f"命中率：{result.hit_rate:.1%}（严格 {result.strict_hit_rate:.1%}）  "
          f"超纲词占比：{result.rare_ratio:.2%}")
    if result.missing:
        print(f"缺失：{', '.join(result.missing)}")
    if result.family_hits:
        print(f"靠派生词命中：{', '.join(result.family_hits)}")
    if result.rare_words:
        print(f"超纲词样例：{', '.join(result.rare_words[:20])}")
    print(f"结论：{'通过' if result.ok else '不通过：' + '；'.join(result.reasons)}")
    return 0 if result.ok else 1


def write_report(out_dir: str, baseline: dict, runs: list[dict]) -> tuple[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    payload = {
        "baseline": baseline,
        "runs": runs,
        "summary": summarize(runs),
    }
    json_path = os.path.join(out_dir, "report.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    s = payload["summary"]
    lines: list[str] = []
    lines.append(f"# 生成实验报告 · {baseline['started_at']}")
    lines.append("")
    lines.append(f"- 模型：`{baseline['model']}`")
    lines.append(f"- prompt 版本：`{baseline['prompt_version']}`")
    lines.append(f"- 参数：难度 {baseline['difficulty']} / 目标长度 {baseline['length']} 词 / "
                 f"最多 {baseline['max_attempts']} 次尝试 / 每轮 {baseline['n']} 个目标词")
    lines.append(f"- 用时：{baseline['elapsed']:.1f} 秒")
    lines.append("")
    lines.append("## 总览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| 实验轮数 | {s['runs']} |")
    lines.append(f"| 一次通过（未重写） | {s['passed_first_try']} / {s['runs']} |")
    lines.append(f"| 重写后通过 | {s['passed_after_rewrite']} / {s['runs']} |")
    lines.append(f"| 最终未通过 | {s['failed']} / {s['runs']} |")
    lines.append(f"| 平均尝试次数 | {s['avg_attempts']:.2f} |")
    lines.append(f"| 平均命中率 | {s['avg_hit_rate']:.1%} |")
    lines.append(f"| 平均超纲词占比 | {s['avg_rare_ratio']:.2%} |")
    lines.append(f"| 平均词数 | {s['avg_word_count']:.0f} |")
    lines.append("")
    lines.append("## 每轮明细")
    lines.append("")
    lines.append("| # | 目标词 | 尝试 | 命中率 | 缺词 | 词数 | 超纲% | 结论 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for r in runs:
        lines.append(
            f"| {r['index']} | {', '.join(r['targets'])} | {r['attempts']} | "
            f"{r['hit_rate']:.0%} | {', '.join(r['missing']) or '-'} | "
            f"{r['word_count']} | {r['rare_ratio']:.1%} | {'通过' if r['ok'] else '未通过'} |"
        )
    lines.append("")

    lines.append("## 缺陷分析")
    lines.append("")
    missing_counter: dict[str, int] = {}
    for r in runs:
        for w in r["missing"]:
            missing_counter[w] = missing_counter.get(w, 0) + 1
    if missing_counter:
        lines.append("最终仍未写进文章的**目标词**（按出现次数）：")
        lines.append("")
        for w, c in sorted(missing_counter.items(), key=lambda x: -x[1]):
            lines.append(f"- `{w}` × {c}")
    else:
        lines.append("所有目标词最终都写进去了。")
    lines.append("")

    lines.append("## 样文（第 1 轮）")
    lines.append("")
    if runs:
        first = runs[0]
        excerpt = first["article"][:1600]
        lines.append("```text")
        lines.append(excerpt + ("\n…（已截断）" if len(first["article"]) > 1600 else ""))
        lines.append("```")
    lines.append("")
    lines.append("> 说明：mock 模式下的样文是程序拼出来的，只能用来验证流水线；")
    lines.append("> 真实语言质量要用 `--provider deepseek` 配 key 跑。")

    md_path = os.path.join(out_dir, "report.md")
    with open(md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return md_path, json_path


def summarize(runs: list[dict]) -> dict:
    if not runs:
        return {"runs": 0}
    attempts = [r["attempts"] for r in runs]
    hit = [r["hit_rate"] for r in runs]
    rare = [r["rare_ratio"] for r in runs]
    words = [r["word_count"] for r in runs]
    return {
        "runs": len(runs),
        "passed_first_try": sum(1 for r in runs if r["ok"] and r["attempts"] == 1),
        "passed_after_rewrite": sum(1 for r in runs if r["ok"] and r["attempts"] > 1),
        "failed": sum(1 for r in runs if not r["ok"]),
        "avg_attempts": statistics.mean(attempts),
        "avg_hit_rate": statistics.mean(hit),
        "avg_rare_ratio": statistics.mean(rare),
        "avg_word_count": statistics.mean(words),
    }


def main(argv=None) -> int:
    args = parse_args(argv)
    rng = random.Random(args.seed)

    reg = freq_mod.load_registry()
    has_lists = bool(reg.lists)
    print("=" * 66)
    print("迎风三号 · 第 0 周生成实验")
    print("=" * 66)
    print(f"词频表：{len(reg.ranks)} 词；考试词表：{', '.join(k for k in reg.lists) or '（无）'}")
    if not has_lists and not args.words:
        print("[警告] 没有词表数据，无法自动抽词。先运行：python scripts/build_wordlists.py")
    print()

    if args.article:
        words = [w.strip() for w in args.words.split(",") if w.strip()]
        if not words:
            print("[错误] --article 模式必须同时用 --words 指定目标词")
            return 2
        return check_article(args.article, words)

    client = resolve_client(args)
    started_at = human_now()
    t0 = time.time()
    runs: list[dict] = []

    for i in range(1, args.runs + 1):
        targets = pick_words(args, rng, i - 1)
        if not targets:
            print("[错误] 没有抽到目标词，请检查词表或用 --words 手动指定")
            return 2
        req = gen_mod.GenerationRequest(
            targets=targets,
            difficulty=args.difficulty,
            topic=args.topic,
            length=args.length,
            max_attempts=args.max_attempts,
        )
        print(f"--- 第 {i} 轮：{len(targets)} 个目标词 ---")
        print("   ", ", ".join(targets))
        result = gen_mod.generate(req, client)
        check = result.check
        record = {
            "index": i,
            "targets": targets,
            "ok": result.ok,
            "attempts": result.attempts,
            "hit_rate": check.hit_rate if check else 0.0,
            "strict_hit_rate": check.strict_hit_rate if check else 0.0,
            "missing": check.missing if check else [],
            "word_count": check.word_count if check else 0,
            "rare_ratio": check.rare_ratio if check else 1.0,
            "reasons": check.reasons if check else [result.error],
            "elapsed": round(result.elapsed, 1),
            "article": result.article,
            "history": result.to_dict()["history"],
        }
        runs.append(record)

        status = "通过" if result.ok else "未通过"
        print(f"    尝试 {result.attempts} 次 · 命中 {record['hit_rate']:.0%} · "
              f"{record['word_count']} 词 · 超纲 {record['rare_ratio']:.1%} · {status}"
              f" · {result.elapsed:.1f}s")
        for h in record["history"]:
            flag = "✓" if not h["missing"] and not h["reasons"] else "✗"
            print(f"      第{h['index']}次 {flag} 缺词={h['missing'] or '无'} "
                  f"原因={h['reasons'] or '无'}")
        print()

    elapsed = time.time() - t0
    baseline = {
        "started_at": started_at,
        "model": client.describe() if hasattr(client, "describe") else "?",
        "prompt_version": gen_mod.prompts.PROMPT_VERSION,
        "difficulty": args.difficulty,
        "length": args.length,
        "max_attempts": args.max_attempts,
        "n": args.n,
        "topic": args.topic,
        "elapsed": elapsed,
    }
    out_dir = os.path.join(args.out, "exp-" + stamp())
    md_path, json_path = write_report(out_dir, baseline, runs)

    s = summarize(runs)
    print("=" * 66)
    print(f"一次通过 {s['passed_first_try']}/{s['runs']} · "
          f"重写后通过 {s['passed_after_rewrite']}/{s['runs']} · "
          f"仍失败 {s['failed']}/{s['runs']}")
    print(f"平均命中率 {s['avg_hit_rate']:.1%} · 平均超纲词占比 {s['avg_rare_ratio']:.2%} · "
          f"平均 {s['avg_attempts']:.2f} 次尝试")
    print(f"报告：{md_path}")
    print(f"数据：{json_path}")
    return 0 if s["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
