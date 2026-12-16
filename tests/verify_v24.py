# -*- coding: utf-8 -*-
"""v2.4 端到端验证：随机抽取、… 通配符、取消上限、页面新控件。"""
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / ".tmp-tests" / "verify-v24.db"
for suffix in ("", "-wal", "-shm"):
    p = Path(str(DB) + suffix)
    if p.exists():
        p.unlink()
os.environ["YINGFENG_DB"] = str(DB)
os.environ["YINGFENG_DEBUG"] = "0"
sys.path.insert(0, str(ROOT))

from yingfeng import db, checker, prompts  # noqa: E402
from app import app, _clean_target  # noqa: E402

db.init_db()
client = app.test_client()
passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("PASS  " + name)
    else:
        failed += 1
        print("FAIL  " + name + (" | " + str(extra) if extra else ""))


def post(path, payload):
    r = client.post(path, data=json.dumps(payload), content_type="application/json")
    try:
        return r.status_code, r.get_json()
    except Exception:
        return r.status_code, {}


# ---------- 1. 目标清洗：… 与 … 取消限制 ----------
check("单词目标", _clean_target("Running") == "running", _clean_target("Running"))
check("普通短语", _clean_target("put the bread") == "put the bread")
check("三点转省略号", _clean_target("is ... used to") == "is … used to")
check("框架保留 …", _clean_target("is … used to") == "is … used to")
check("超长短语不再被拒", _clean_target("one two three four five six seven eight nine") != "")
check("非法目标仍拒绝", _clean_target("你好 世界") == "")

# ---------- 2. checker 通配符 ----------
for art, expect in [
    ("She is actually used to the noise.", True),
    ("She is used to the noise.", True),
    ("She is rarely used to it.", True),
    ("She was used to it.", False),
]:
    c = checker.check(art, ["is … used to"])
    got = c.matches[0].mode == "phrase_wild"
    check("框架匹配 " + art[:28], got == expect, c.matches[0].mode)
c = checker.check("She put the bread on the shelf.", ["put the bread", "is … used to"])
check("普通短语仍命中", c.matches[0].mode == "phrase")
check("框架缺失计入 missing", "is … used to" in c.missing)
check("框架提示词含 FRAMEWORK", "FRAMEWORK" in prompts.build_generation_prompt(["is … used to"])[1]["content"])

# ---------- 3. 页面与新控件 ----------
html = client.get("/read").get_data(as_text=True)
check("封面 200", client.get("/").status_code == 200)
check("阅读页 200", client.get("/read").status_code == 200)
for token in ["cmSingle", "cmMulti", "wordMenu", "genModeBox", "genRandomWords",
              "genRandomPhrases", "genSpecified", "genRandom"]:
    check("模板含 " + token, token in html)
check("已删除 genCount", "genCount" not in html)
check("已删除目标词数", "目标词数" not in html)
check("设置页 200", client.get("/settings").status_code == 200)
check("单词页 200", client.get("/words?pane=queue").status_code == 200)
check("单词页含单词库分栏", "paneWordbank" in client.get("/words").get_data(as_text=True))
check("旧待学地址跳转", client.get("/queue").status_code == 302)
check("旧单词库地址跳转", client.get("/wordbank").status_code == 302)
check("收藏页 200", client.get("/favorites").status_code == 200)
boot = client.get("/api/bootstrap").get_json()
check("版本号 v2.6", "v2.6" in (boot.get("build") or ""), boot.get("build"))

# ---------- 4. 造待学数据 ----------
for w, st in [("bakery", "unknown"), ("shelf", "unknown"), ("comic", "learning"),
              ("gentle", "unknown"), ("murmur", "unknown")]:
    db.upsert_state({"lemma": w, "status": st, "updated_at": db.now_iso()})
db.add_phrase("put the bread", kind="phrase")
db.add_phrase("is … used to", kind="phrase")
db.add_phrase("She watched him for a moment.", kind="sentence")
queue = client.get("/api/queue").get_json()
check("待学含短语", len(queue.get("phrases") or []) == 3)

# ---------- 5. 随机抽取模式 ----------
code, data = post("/api/generate", {
    "mode": "random", "random_words": 3, "random_phrases": 1,
    "length": 250, "provider": "mock", "model": "mock-editor"
})
check("随机生成接口 200", code == 200, (code, str(data)[:200]))
drawn = data.get("random_targets") or []
check("随机抽到 4 个目标", len(drawn) == 4, drawn)
words = [t for t in drawn if " " not in t]
phrases = [t for t in drawn if " " in t]
check("随机含 3 个单词", len(words) == 3, drawn)
check("随机含 1 个短语（不含整句）", len(phrases) == 1 and "watched" not in phrases[0], drawn)
check("抽到的目标确实来自待学", all(t in ["bakery", "shelf", "comic", "gentle", "murmur",
                                          "put the bread", "is … used to"] for t in drawn), drawn)

code, data = post("/api/generate", {
    "mode": "random", "random_words": 0, "random_phrases": 0,
    "provider": "mock", "model": "mock-editor"
})
check("数量全 0 时明确报错", code != 200 and "待学" in str(data), (code, str(data)[:160]))

# ---------- 6. 指定模式：… 框架 + 取消 8 个上限 ----------
code, data = post("/api/generate", {
    "mode": "specified", "targets": ["is … used to", "bakery"],
    "length": 250, "provider": "mock", "model": "mock-editor"
})
check("框架目标生成接口 200", code == 200, (code, str(data)[:200]))
matches = ((data.get("check") or {}).get("matches") or [])
check("框架目标进入校验", any("…" in (m.get("target") or "") for m in matches),
      [m.get("target") for m in matches])

many = ["bakery", "shelf", "comic", "gentle", "murmur", "bread", "window",
        "morning", "quiet", "lantern", "harbor", "signal"]
code, data = post("/api/generate", {
    "mode": "specified", "targets": many, "length": 250,
    "provider": "mock", "model": "mock-editor"
})
check("12 个目标不再被上限拒绝", code == 200, (code, str(data)[:200]))
check("12 个目标全部进入校验", len(((data.get("check") or {}).get("matches") or [])) == 12)

code, data = post("/api/generate", {
    "mode": "specified", "targets": [], "provider": "mock", "model": "mock-editor"
})
check("留空时提示选择目标或随机", code != 200 and "随机抽取" in str(data), (code, str(data)[:160]))

# ---------- 7. 收藏 / 待学能保存含 … 的框架 ----------
code, data = post("/api/favorites/add", {
    "kind": "phrase", "text": "is … used to", "sentence": "She is actually used to it."
})
check("收藏含 … 框架", code == 200, (code, str(data)[:160]))
favs = client.get("/api/favorites").get_json().get("favorites") or []
check("收藏里保留 …", any("…" in ((f.get("surface") or "") + (f.get("lemma") or ""))
                          for f in favs), [f.get("surface") for f in favs])
phrase_norms = [p.get("text") for p in queue.get("phrases") or []]
check("待学里保留 …", any("…" in (t or "") for t in phrase_norms), phrase_norms)

print("\n=== %d passed, %d failed ===" % (passed, failed))
sys.exit(1 if failed else 0)
