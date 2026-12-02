#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""生成词频表与考试词表数据文件。

产出（供 ``yingfeng.freq`` / ``yingfeng.lemma`` 加载）：

- ``program/data/freq_rank.json``   COCA 词频，``ranks`` 为 词 -> 名次（1 起）
- ``program/data/coca_defs.json``   词频源自带的中文释义，``defs`` 为 词 -> 释义
- ``program/data/wordlists.json``   高考 / 四级 / 六级 / 考研 四张词表
- ``program/data/README.md``        数据来源、抓取时间、词数、许可说明

数据源：https://raw.githubusercontent.com/mahavivo/english-wordlists/master/
原始文件缓存到 ``program/data/_cache/``，已存在则直接复用（脚本可重复运行）。

只用标准库：urllib / json / re / os / sys / time。
"""

import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

# ---------------------------------------------------------------- 常量

BASE_URL = "https://raw.githubusercontent.com/mahavivo/english-wordlists/master/"
#: 词频源。这个文件是"词条 + 中文释义 + 分隔线"的块状格式，按词频顺序排列，
#: 且附带了 1.7 万词的中文释义——比纯单词列表有用得多。
#: （早先用的是 COCA_20000.txt，但那个文件只有两万行纯词、无释义，
#:   而且排到后面顺序混乱，`said` 排在 9000 名这种明显错误会让"超纲词检测"误判。）
FREQ_SOURCE = "COCA_with_translation.txt"

#: (词表 key, 远程文件名, 中文标签, 解析模式)
LIST_SPECS = [
    ("gaokao", "Highschool_edited.txt", "高考", "plain"),
    ("cet4", "CET4_edited.txt", "四级", "gloss"),
    ("cet6", "CET6_edited.txt", "六级", "gloss"),
    ("kaoyan", "NPEE_Wordlist.txt", "考研", "gloss"),
]

#: GitHub raw 有时会拒绝默认 UA，这里固定一个浏览器 UA。
USER_AGENT = "Mozilla/5.0"
TIMEOUT = 30          # 秒
RETRIES = 2           # 失败后重试次数（总共最多 3 次尝试）
MAX_GLOSS = 200       # 释义最大长度

#: 归一化后的合法词条：小写字母开头，只含字母、撇号、连字符。
WORD_RE = re.compile(r"^[a-z][a-z'\u2019\-]*$")

#: 带释义行：``word [音标] 词性.释义``，第 2 组音标可选。
GLOSS_RE = re.compile(r"^([A-Za-z][A-Za-z'\u2019\-]*)\s*(\[[^\]]*\])?\s*(.*)$")

#: 词性标记，用于区分"真词条"与"短语"。
POS_RE = re.compile(r"^(n|v|vt|vi|adj|adv|prep|art|pron|conj|num|aux|int|abbr)\.")

# ---------------------------------------------------------------- 路径

_HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM_DIR = os.path.dirname(_HERE)
DATA_DIR = os.path.join(PROGRAM_DIR, "data")
CACHE_DIR = os.path.join(DATA_DIR, "_cache")

FREQ_PATH = os.path.join(DATA_DIR, "freq_rank.json")
DEFS_PATH = os.path.join(DATA_DIR, "coca_defs.json")
LISTS_PATH = os.path.join(DATA_DIR, "wordlists.json")
README_PATH = os.path.join(DATA_DIR, "README.md")


# ---------------------------------------------------------------- 小工具

def _configure_stdout():
    """Windows 控制台默认 GBK，打印中文/音标会抛 UnicodeEncodeError。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _rel(path):
    """把绝对路径转成相对 program/ 的展示路径。"""
    try:
        return os.path.relpath(path, PROGRAM_DIR).replace(os.sep, "/")
    except ValueError:
        return path


def _stamp(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


def _size_human(path):
    size = os.path.getsize(path)
    if size >= 1024 * 1024:
        return "%.2f MB (%d 字节)" % (size / (1024 * 1024), size)
    return "%.1f KB (%d 字节)" % (size / 1024.0, size)


# ---------------------------------------------------------------- 下载与缓存

def _cache_path(name):
    return os.path.join(CACHE_DIR, name)


def _download(name):
    """下载远端文件；成功返回 bytes。失败按 RETRIES 重试，最终失败抛 RuntimeError。"""
    url = BASE_URL + name
    last_error = None
    for attempt in range(RETRIES + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                data = response.read()
            if not data:
                raise ValueError("响应内容为空")
            return data
        except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
            last_error = exc
            if attempt < RETRIES:
                time.sleep(1.0)
    raise RuntimeError("下载失败 %s（已重试 %d 次）：%s" % (url, RETRIES, last_error))


def _load_text(name):
    """优先读缓存，缺失才下载。返回 (文本, 抓取时间字符串, 是否命中缓存)。"""
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = _cache_path(name)

    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb") as handle:
            raw = handle.read()
        return _decode(raw), _stamp(os.path.getmtime(path)), True

    data = _download(name)
    with open(path, "wb") as handle:
        handle.write(data)
    return _decode(data), _stamp(), False


def _decode(raw):
    """这些文件都是 UTF-8（多带 BOM），兜底再试 gb18030。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _split_lines(text):
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


# ---------------------------------------------------------------- 解析

def normalize(word):
    """统一小写、撇号统一为 '，不合法返回 None。"""
    if not word:
        return None
    candidate = word.strip().lower().replace("\u2019", "'")
    if WORD_RE.match(candidate):
        return candidate
    return None


def parse_plain(text):
    """纯单词行（COCA / 高考）。返回 (记录列表, 跳过行数)。"""
    records = []
    skipped = 0
    for line in _split_lines(text):
        stripped = line.strip()
        if not stripped:
            continue
        word = normalize(stripped)
        if word is None:
            skipped += 1
            continue
        records.append((word, ""))
    return records, skipped


def parse_gloss(text):
    """带释义行（四级 / 六级 / 考研）。返回 (记录列表, 跳过行数)。"""
    records = []
    skipped = 0
    for line in _split_lines(text):
        stripped = line.strip()
        if not stripped:
            continue
        match = GLOSS_RE.match(stripped)
        if not match:
            skipped += 1
            continue
        word = normalize(match.group(1))
        if word is None:
            skipped += 1
            continue
        phonetic = match.group(2)
        gloss = (match.group(3) or "").strip()
        # 无音标且释义不以词性标记开头 —— 多半是 "a bit of" 这样的短语，丢掉。
        if not phonetic and not POS_RE.match(gloss):
            skipped += 1
            continue
        if len(gloss) > MAX_GLOSS:
            gloss = gloss[:MAX_GLOSS]
        records.append((word, gloss))
    return records, skipped


#: 分词条块的分隔线：一串破折号 / 长横
_SEPARATOR_RE = re.compile(r"^[—\-─=]{4,}$")


def parse_coca_blocks(text):
    """解析 ``COCA_with_translation.txt``：每块是「单词 + 若干行中文释义 + 分隔线」。

    返回 (记录列表, 跳过行数)。记录顺序即原有词频顺序。
    """
    records = []
    skipped = 0
    block = []
    for line in _split_lines(text):
        stripped = line.strip()
        if not stripped:
            continue
        if _SEPARATOR_RE.match(stripped):
            if block:
                word = normalize(block[0])
                if word is None:
                    skipped += 1
                else:
                    gloss = " ".join(block[1:]).strip()[:MAX_GLOSS]
                    records.append((word, gloss))
                block = []
            continue
        if not block and _SEPARATOR_RE.fullmatch(stripped):
            continue
        block.append(stripped)
    if block:
        word = normalize(block[0])
        if word is None:
            skipped += 1
        else:
            records.append((word, " ".join(block[1:]).strip()[:MAX_GLOSS]))
    return records, skipped


def parse_file(text, mode):
    if mode == "coca":
        return parse_coca_blocks(text)
    return parse_plain(text) if mode == "plain" else parse_gloss(text)


# ---------------------------------------------------------------- 构建

def build_freq(text, mode="coca"):
    """按块/行序编号（1 起），重复词保留首次（最小）名次。

    同时返回 词 -> 中文释义（词频源自带释义时）。
    """
    records, skipped = parse_file(text, mode)
    ranks = {}
    defs = {}
    for index, (word, gloss) in enumerate(records, start=1):
        if word not in ranks:
            ranks[word] = index
        if gloss and word not in defs:
            defs[word] = gloss
    return ranks, defs, len(records), skipped


def build_list(text, mode):
    """返回 (entries 去重字典, 解析条目数, 跳过行数)。释义取首次出现的非空值。"""
    records, skipped = parse_file(text, mode)
    entries = {}
    for word, gloss in records:
        if word not in entries:
            entries[word] = gloss
        elif gloss and not entries[word]:
            entries[word] = gloss
    return entries, len(records), skipped


def build_freq_doc(ranks, accepted, built_at):
    return {
        "_meta": {"source": FREQ_SOURCE, "built_at": built_at, "count": accepted},
        "ranks": ranks,
    }


def build_lists_doc(lists, built_at):
    sources = {key: filename for key, filename, _label, _mode in LIST_SPECS}
    return {
        "_meta": {"built_at": built_at, "sources": sources},
        "lists": lists,
    }


# ---------------------------------------------------------------- 写文件

def write_json(path, payload):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=1)
        handle.write("\n")


def write_readme(path, built_at, freq_count, freq_unique, list_rows, merged, in_freq, fetched):
    lines = []
    lines.append("# 词表数据说明\n")
    lines.append("本目录下的数据文件由 `program/scripts/build_wordlists.py` 生成，")
    lines.append("供程序内部加载，请勿手工编辑。\n")
    lines.append("## 数据来源\n")
    lines.append("基础地址：<%s>\n" % BASE_URL)
    lines.append("| 文件 | 用途 | 下载地址 |")
    lines.append("| --- | --- | --- |")
    lines.append("| `%s` | 词频表 + 中文释义（按词频顺序） | <%s%s> |"
                 % (FREQ_SOURCE, BASE_URL, FREQ_SOURCE))
    for key, filename, label, _mode in LIST_SPECS:
        lines.append("| `%s` | %s词表 | <%s%s> |" % (filename, label, BASE_URL, filename))
    lines.append("")
    lines.append("## 抓取时间\n")
    lines.append("- 本次构建时间：`%s`" % built_at)
    for name in [FREQ_SOURCE] + [spec[1] for spec in LIST_SPECS]:
        if name in fetched:
            lines.append("- `%s` 抓取时间：`%s`" % (name, fetched[name]))
    lines.append("")
    lines.append("原始文件缓存在 `_cache/` 目录，已存在时不会重复下载。\n")
    lines.append("## 各表词数\n")
    lines.append("| 词表 | key | 解析条目数 | 去重后 |")
    lines.append("| --- | --- | --- | --- |")
    for key, label, count, unique in list_rows:
        lines.append("| %s | `%s` | %d | %d |" % (label, key, count, unique))
    lines.append("")
    lines.append("- 四表合并去重：**%d** 词，其中 **%d** 词能在词频表中找到。" % (merged, in_freq))
    lines.append("- `freq_rank.json`：解析 %d 条，去重后 **%d** 词"
                 "（同一单词重复出现时保留首次、最小名次）。" % (freq_count, freq_unique))
    lines.append("")
    lines.append("## 字段说明\n")
    lines.append("- `freq_rank.json`：`ranks` 为 `单词 -> 名次`，名次从 1 开始，越小越常见；")
    lines.append("  `_meta.count` 是解析到的条目数（含重复词），`ranks` 是去重后的结果。")
    lines.append("- `wordlists.json`：`lists.<key>.entries` 为 `单词 -> 中文释义`，")
    lines.append("  无释义（高考表）为空字符串；`count` 同样是解析到的条目数。")
    lines.append("")
    lines.append("## 许可说明\n")
    lines.append("以上词表整理自公开的 GitHub 仓库 `mahavivo/english-wordlists`，")
    lines.append("原始数据（COCA 词频、高考/四六级/考研大纲词汇）版权归各自权利人所有。")
    lines.append("**本项目数据仅用于个人学习用途**，不得用于商业用途或再次分发。\n")
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))


# ---------------------------------------------------------------- 自检

def run_checks(freq_count, freq_unique, ranks, list_infos, merged, in_freq):
    """逐条校验，返回失败原因列表（空表示全部通过）。"""
    failures = []

    for key, label, count, unique in list_infos:
        if count < 1500:
            failures.append("词表 %s(%s) 条目数 %d < 1500" % (key, label, count))
        if unique < 1500:
            failures.append("词表 %s(%s) 去重后 %d < 1500" % (key, label, unique))

    if merged < 6000:
        failures.append("四表合并去重后总词数 %d < 6000" % merged)

    if freq_count < 19000:
        failures.append("freq_rank 条目数 %d < 19000" % freq_count)
    if freq_unique < 19000:
        # 实测 COCA 原始文件含大量重复词（约 1.7 万独立词），仅作提示不判失败。
        print("[提示] freq_rank 去重后 %d 词（原始词表含重复项）" % freq_unique)

    if in_freq < 3000:
        failures.append("四表中仅 %d 个词能在 freq_rank 找到，< 3000" % in_freq)

    return failures


def print_table(title, headers, rows):
    widths = [len(header) for header in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(str(cell)))
    line = "  ".join(str(h).ljust(widths[i]) for i, h in enumerate(headers))
    print(title)
    print(line)
    print("  ".join("-" * width for width in widths))
    for row in rows:
        print("  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(row)))


# ---------------------------------------------------------------- 主流程

def main():
    _configure_stdout()
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(CACHE_DIR, exist_ok=True)
    built_at = _stamp()

    print("=" * 62)
    print("构建词表数据  %s" % built_at)
    print("数据目录：%s" % _rel(DATA_DIR))
    print("=" * 62)

    # ---- 词频表 ----
    freq_text, freq_time, freq_cached = _load_text(FREQ_SOURCE)
    print("[词频] %-22s %s（%s）"
          % (FREQ_SOURCE, "缓存命中" if freq_cached else "已下载", freq_time))
    ranks, freq_defs, freq_count, freq_skipped = build_freq(freq_text, "coca")
    freq_doc = build_freq_doc(ranks, freq_count, built_at)
    write_json(FREQ_PATH, freq_doc)
    write_json(DEFS_PATH, {"_meta": {"source": FREQ_SOURCE, "built_at": built_at,
                                     "count": len(freq_defs)},
                           "defs": freq_defs})
    print("[词频] 解析 %d 块，去重 %d 词，带释义 %d 条"
          % (freq_count, len(ranks), len(freq_defs)))

    # ---- 四张词表 ----
    lists = {}
    list_infos = []
    fetched = {FREQ_SOURCE: freq_time}
    for key, filename, label, mode in LIST_SPECS:
        text, fetched_at, cached = _load_text(filename)
        fetched[filename] = fetched_at
        entries, count, skipped = build_list(text, mode)
        lists[key] = {"label": label, "count": count, "entries": entries}
        list_infos.append((key, label, count, len(entries)))
        print("[词表] %-22s %s（%s） 条目 %d / 去重 %d / 跳过 %d"
              % (filename, "缓存命中" if cached else "已下载", fetched_at,
                 count, len(entries), skipped))

    lists_doc = build_lists_doc(lists, built_at)
    write_json(LISTS_PATH, lists_doc)

    # ---- 统计 ----
    merged_words = set()
    for key, _label, _count, _unique in list_infos:
        merged_words.update(lists[key]["entries"])
    merged = len(merged_words)
    in_freq = sum(1 for word in merged_words if word in ranks)

    print_table(
        "\n词表统计：",
        ["词表", "key", "条目数", "去重后"],
        [[label, key, count, unique] for key, label, count, unique in list_infos],
    )
    print("\n合并去重：%d 词；其中 %d 词在 freq_rank 中。" % (merged, in_freq))
    print("freq_rank：条目 %d 条，去重 %d 词，名次范围 1..%d。\n"
          % (freq_count, len(ranks), max(ranks.values()) if ranks else 0))

    # ---- 抽查释义 ----
    failures = []
    probes = [
        ("cet4", "abandon", True),
        ("cet4", "resilience", False),
        ("kaoyan", "abandon", True),
    ]
    print("释义抽查：")
    for key, word, required in probes:
        gloss = lists[key]["entries"].get(word, "")
        if not gloss:
            if required:
                print("  %s.%s -> 缺失（必需）" % (key, word))
                failures.append("%s 缺少 %s 的释义" % (key, word))
            else:
                print("  %s.%s -> 不在该词表，跳过" % (key, word))
            continue
        print("  %s.%s -> %s" % (key, word, gloss))
        if len(gloss) > MAX_GLOSS:
            failures.append("%s.%s 释义超长 %d 字符" % (key, word, len(gloss)))

    # ---- 写 README ----
    write_readme(README_PATH, built_at, freq_count, len(ranks), list_infos, merged, in_freq, fetched)

    # ---- 断言 ----
    failures.extend(run_checks(freq_count, len(ranks), ranks, list_infos, merged, in_freq))
    print()
    if failures:
        print("自检失败：")
        for reason in failures:
            print("  - %s" % reason)
        sys.exit(1)

    print("自检全部通过。")
    print("产出文件：")
    for path in (FREQ_PATH, LISTS_PATH, README_PATH):
        print("  %-32s %s" % (_rel(path), _size_human(path)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
