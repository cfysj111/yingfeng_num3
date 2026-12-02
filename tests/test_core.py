# -*- coding: utf-8 -*-
"""核心库单元测试。

运行：
    cd program
    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
PROGRAM_DIR = os.path.dirname(HERE)
if PROGRAM_DIR not in sys.path:
    sys.path.insert(0, PROGRAM_DIR)

from yingfeng import checker, freq, lemma, states, tokenizer   # noqa: E402


class TestLemma(unittest.TestCase):
    def setUp(self):
        lemma.set_vocab([
            "use", "make", "stop", "run", "study", "carry", "big", "large",
            "happy", "plan", "child", "go", "good", "box", "class", "walk",
            "abandon", "resilience", "resilient", "nation", "native",
        ])

    def tearDown(self):
        lemma.set_vocab(None)

    def test_regular_inflections(self):
        self.assertEqual(lemma.lemmatize("studies"), "study")
        self.assertEqual(lemma.lemmatize("studied"), "study")
        self.assertEqual(lemma.lemmatize("boxes"), "box")
        self.assertEqual(lemma.lemmatize("classes"), "class")
        self.assertEqual(lemma.lemmatize("walked"), "walk")
        self.assertEqual(lemma.lemmatize("walking"), "walk")
        self.assertEqual(lemma.lemmatize("stopped"), "stop")
        self.assertEqual(lemma.lemmatize("running"), "run")
        self.assertEqual(lemma.lemmatize("making"), "make")
        self.assertEqual(lemma.lemmatize("used"), "use")
        self.assertEqual(lemma.lemmatize("bigger"), "big")
        self.assertEqual(lemma.lemmatize("largest"), "large")
        self.assertEqual(lemma.lemmatize("happier"), "happy")

    def test_irregular(self):
        self.assertEqual(lemma.lemmatize("children"), "child")
        self.assertEqual(lemma.lemmatize("went"), "go")
        self.assertEqual(lemma.lemmatize("better"), "good")

    def test_base_form_unchanged(self):
        self.assertEqual(lemma.lemmatize("abandon"), "abandon")
        self.assertEqual(lemma.lemmatize("news"), "news")
        self.assertEqual(lemma.lemmatize("saw"), "saw")

    def test_family(self):
        self.assertTrue(lemma.same_family("resilience", "resilient"))
        self.assertTrue(lemma.same_family("abandon", "abandonment"))
        self.assertFalse(lemma.same_family("nation", "native"))
        self.assertFalse(lemma.same_family("abandon", "ability"))


class TestTokenizer(unittest.TestCase):
    TEXT = "Don't stop me now. It's a well-known fact!\n\nSecond paragraph here."

    def test_offsets_are_lossless(self):
        tokens = tokenizer.tokenize(self.TEXT)
        rebuilt = "".join(t.surface for t in tokens)
        self.assertEqual(rebuilt, self.TEXT)

    def test_offsets_match_source(self):
        for t in tokenizer.tokenize(self.TEXT):
            self.assertEqual(t.surface, self.TEXT[t.start:t.end])

    def test_word_detection(self):
        words = [t.surface for t in tokenizer.tokenize("Hello, world! 42 items.")]
        self.assertIn("Hello", words)
        self.assertIn("world", words)
        self.assertIn("items", words)

    def test_paragraphs(self):
        spans = tokenizer.split_paragraphs(self.TEXT)
        self.assertEqual(len(spans), 2)

    def test_sentence_at(self):
        text = "One. Two three four. Five six."
        idx = text.index("three")
        sentence = tokenizer.sentence_at(text, idx, idx + 5)
        self.assertIn("Two three four", sentence)


class TestChecker(unittest.TestCase):
    ARTICLE = (
        "The team decided to abandon the plan after the storm. "
        "Their resilience impressed everyone who watched. "
        "She was abandoned by nobody, and the abandonment was brief. "
        "The water rose slowly and the road looked difficult to cross."
    ) * 12

    def test_hits_by_inflection_and_family(self):
        result = checker.check(self.ARTICLE, ["abandon", "resilience"])
        self.assertEqual(result.missing, [])
        modes = {m.target: m.mode for m in result.matches}
        self.assertIn(modes["abandon"], ("exact", "inflection"))
        self.assertEqual(modes["resilience"], "exact")

    def test_missing_word_detected(self):
        result = checker.check(self.ARTICLE, ["abandon", "xylophone"])
        self.assertEqual(result.missing, ["xylophone"])
        self.assertFalse(result.ok)

    def test_derivative_is_only_a_hint(self):
        result = checker.check(
            "Her resilience helped her continue.", ["resilient"],
            checker.CheckConfig(min_words=1, rare_limit=1),
        )
        self.assertEqual(result.missing, ["resilient"])
        self.assertEqual(result.family_hits, ["resilient"])
        self.assertFalse(result.ok)

    def test_too_short_fails(self):
        result = checker.check("The team decided to abandon the plan.", ["abandon"])
        self.assertFalse(result.ok)
        self.assertIn("篇幅", "；".join(result.reasons))

    def test_serializable(self):
        payload = checker.check(self.ARTICLE, ["abandon"]).to_dict()
        self.assertIn("hit_rate", payload)
        self.assertIsInstance(payload["matches"], list)

    def test_proper_nouns_are_not_counted_as_rare(self):
        """人名、地名再密也不算超纲：之前一篇同人因为角色名被判失败。"""
        text = ("Kai met Zhongli in Liyue on Saturday. "
                "Teyvat felt quiet and Fontaine was far away. ") * 20 + self.ARTICLE
        result = checker.check(text, ["abandon"], checker.CheckConfig(rare_limit=0.06))
        for name in ("kai", "zhongli", "liyue", "saturday", "teyvat", "fontaine"):
            self.assertNotIn(name, result.rare_words)
        self.assertTrue(result.ok, result.reasons)

    def test_contractions_are_not_counted_as_rare(self):
        text = ("It's fine and she didn't mind, they're here. " * 20) + self.ARTICLE
        result = checker.check(text, ["abandon"], checker.CheckConfig(rare_limit=0.06))
        for form in ("it's", "didn't", "they're"):
            self.assertNotIn(form, result.rare_words)
        self.assertTrue(result.ok, result.reasons)

    def test_genuine_rare_words_still_count(self):
        text = ("The florble stood there and nobody moved. " * 20) + self.ARTICLE
        result = checker.check(text, ["abandon"], checker.CheckConfig())
        self.assertIn("florble", result.rare_words)
        self.assertFalse(result.ok)
        self.assertIn("超纲词", "；".join(result.reasons))


class TestSenses(unittest.TestCase):
    def test_pos_groups_and_separators(self):
        out = freq.parse_senses("vt.决定；查明；决心")
        self.assertEqual([s["text"] for s in out], ["决定", "查明", "决心"])
        self.assertTrue(all(s["pos"] == "vt." for s in out))

    def test_brackets_are_not_separators(self):
        texts = [s["text"] for s in freq.parse_senses("vt. 离弃(家园、船只) 丢弃；放弃")]
        self.assertIn("离弃(家园、船只) 丢弃", texts)
        self.assertIn("放弃", texts)

    def test_numbered_senses(self):
        texts = [s["text"] for s in freq.parse_senses("1. 抛弃 2. 离弃(家园、船只) 3. 遗弃")]
        self.assertEqual(texts, ["抛弃", "离弃(家园、船只)", "遗弃"])

    def test_wordlist_word_has_multiple_senses(self):
        texts = [s["text"] for s in freq.senses_of("determine")]
        self.assertIn("决定", texts)
        self.assertGreater(len(texts), 1)


class TestStates(unittest.TestCase):
    def test_mark_then_unmark(self):
        st = states.on_mark_unknown(None, "abandon")
        self.assertEqual(st["status"], "unknown")
        self.assertEqual(st["marked_count"], 1)
        st2 = states.on_unmark(st, "abandon")
        self.assertEqual(st2["status"], "unseen")
        self.assertEqual(st2["marked_count"], 0)

    def test_known_word_gets_downgraded(self):
        st = states.blank("abandon")
        st["status"] = "known"
        st["marked_count"] = 3
        st = states.on_mark_unknown(st, "abandon")
        self.assertEqual(st["status"], "learning")

    def test_exposure_does_not_claim_mastery(self):
        now = datetime.now()
        st = states.on_mark_unknown(None, "abandon", now=now - timedelta(days=10))
        for _ in range(8):
            st = states.on_exposure(st, "abandon", marked=False, now=now)
        self.assertEqual(st["status"], "unknown")

    def test_review_feedback_controls_interval(self):
        now = datetime(2026, 1, 1)
        st = states.on_review(None, "abandon", True, now)
        self.assertEqual(st["interval_days"], 1)
        self.assertEqual(st["correct_streak"], 0)
        self.assertEqual(st["due_at"], "2026-01-02T00:00:00")
        st = states.on_review(st, "abandon", False, now + timedelta(days=1))
        self.assertEqual(st["status"], "learning")
        self.assertEqual(st["correct_streak"], 0)
        self.assertEqual(st["interval_days"], 1)

    def test_spaced_successes_promote_only_after_three_days(self):
        day = datetime(2026, 1, 1)
        st = states.on_review(None, "abandon", True, day)
        st = states.on_review(st, "abandon", True, day + timedelta(days=1))
        self.assertEqual(st["correct_streak"], 1)
        st = states.on_review(st, "abandon", True, day + timedelta(days=3))
        self.assertEqual(st["correct_streak"], 2)
        st = states.on_review(st, "abandon", True, day + timedelta(days=7))
        self.assertEqual(st["status"], "known")
        self.assertEqual(st["correct_streak"], 3)

    def test_same_day_checks_do_not_stack_mastery_evidence(self):
        now = datetime(2026, 1, 1)
        st = states.on_review(None, "abandon", True, now)
        for _ in range(4):
            st = states.on_review(st, "abandon", True, now + timedelta(hours=2))
        self.assertEqual(st["correct_streak"], 0)
        self.assertEqual(st["interval_days"], 1)

    def test_marking_resets_streak(self):
        st = states.on_mark_unknown(None, "abandon")
        st = states.on_exposure(st, "abandon", marked=False)
        self.assertEqual(st["unmarked_streak"], 1)
        st = states.on_exposure(st, "abandon", marked=True)
        self.assertEqual(st["unmarked_streak"], 0)


class TestDatabase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="yingfeng-test-")
        os.environ["YINGFENG_DB"] = os.path.join(cls.tmp, "test.db")
        from yingfeng import db
        cls.db = db
        cls.previous_db_path = db.DB_PATH
        db.DB_PATH = os.environ["YINGFENG_DB"]
        db.init_db()

    @classmethod
    def tearDownClass(cls):
        cls.db.DB_PATH = cls.previous_db_path
        try:
            os.remove(os.environ["YINGFENG_DB"])
        except OSError:
            pass

    def test_article_roundtrip_and_dedupe(self):
        aid, dup = self.db.create_article("T", "Hello world. " * 5, source="paste")
        self.assertFalse(dup)
        aid2, dup2 = self.db.create_article("T2", "Hello world. " * 5, source="paste")
        self.assertTrue(dup2)
        self.assertEqual(aid, aid2)
        art = self.db.get_article(aid)
        self.assertEqual(art["title"], "T")

    def test_revision_preserves_old_annotations(self):
        aid, _ = self.db.create_article("First", "abandon the plan")
        self.db.add_annotation(aid, "abandon", "abandon", 0, 7, "abandon the plan")
        self.db.update_article(aid, "Second", "A new article")
        self.assertEqual(self.db.get_article(aid)["revision_no"], 2)
        self.assertEqual(self.db.get_annotations(aid), [])
        revisions = self.db.article_revision_list(aid)
        self.assertEqual(revisions[1]["annotations"][0]["char_start"], 0)
        self.assertEqual(revisions[1]["title"], "First")

    def test_progress_roundtrip(self):
        aid, _ = self.db.create_article("Progress", "A saved reading position")
        self.assertTrue(self.db.save_read_position(aid, 125))
        self.assertEqual(self.db.get_article(aid)["read_position"], 125)

    def test_merge_import_remaps_colliding_article_ids(self):
        existing_id, _ = self.db.create_article("Local", "local text")
        foreign = {
            "format": "yingfeng-export", "version": 1,
            "tables": {
                "articles": [{"id": existing_id, "title": "Foreign", "content": "foreign text",
                              "source": "paste", "text_hash": self.db.text_hash("foreign text"),
                              "targets": "[]", "meta": "{}", "created_at": self.db.now_iso(),
                              "last_opened_at": None, "finished_at": None, "read_seconds": 0}],
                "article_revisions": [{"id": 1, "article_id": existing_id, "revision_no": 1,
                                       "title": "Foreign", "content": "foreign text",
                                       "text_hash": self.db.text_hash("foreign text"),
                                       "annotations": "[]", "created_at": self.db.now_iso()}],
                "annotations": [{"id": 1, "article_id": existing_id, "lemma": "foreign",
                                 "surface": "foreign", "char_start": 0, "char_end": 7,
                                 "sentence": "foreign text", "created_at": self.db.now_iso()}],
            },
        }
        self.db.import_all(foreign, merge=True)
        conn = self.db.get_conn()
        try:
            row = conn.execute("SELECT id FROM articles WHERE title='Foreign'").fetchone()
        finally:
            conn.close()
        self.assertNotEqual(row["id"], existing_id)
        self.assertEqual(self.db.get_annotations(row["id"])[0]["char_start"], 0)

    def test_api_preserves_zero_annotation_offset_and_review(self):
        import app
        client = app.app.test_client()
        created = client.post("/api/articles", json={
            "title": "Review", "content": "abandon the old plan", "source": "generated",
            "targets": ["abandon"],
        }).get_json()
        aid = created["id"]
        marked = client.post("/api/annotate", json={
            "article_id": aid, "lemma": "abandon", "surface": "abandon",
            "char_start": 0, "char_end": 7, "action": "unknown",
        })
        self.assertEqual(marked.status_code, 200)
        article = client.get("/api/articles/" + str(aid)).get_json()
        self.assertEqual(article["annotations"][0]["char_start"], 0)
        client.post("/api/articles/" + str(aid) + "/finish", json={"seconds": 20})
        review = client.post("/api/review", json={
            "article_id": aid, "lemma": "abandon", "result": "unsure",
        })
        self.assertEqual(review.status_code, 200)
        self.assertEqual(review.get_json()["state"]["interval_days"], 1)

    def test_api_sentence_analysis_mock(self):
        import app
        client = app.app.test_client()
        response = client.post("/api/analyze", json={
            "sentence": "Although it rained, she went home.", "provider": "mock",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn("main", response.get_json()["analysis"])

    def test_annotation_and_export(self):
        aid, _ = self.db.create_article("A", "Some text about abandon and resilience." * 4)
        self.db.add_annotation(aid, "abandon", "abandon", 14, 21, "Some text about abandon")
        self.db.log_event("abandon", "unknown", aid, "abandon", 14, 21, "Some text about abandon")
        self.assertEqual(len(self.db.get_annotations(aid)), 1)
        exported = self.db.export_all()
        self.assertEqual(len(exported["tables"]["annotations"]), 1)
        self.assertGreaterEqual(self.db.stats()["mark_events"], 1)

    def test_settings(self):
        self.db.set_settings({"lists": "cet4,cet6"})
        self.assertEqual(self.db.selected_lists(), ["cet4", "cet6"])

    def test_z_backup_restore_roundtrip(self):
        aid, _ = self.db.create_article("Backup", "Original source article")
        self.db.add_annotation(aid, "source", "source", 9, 15, "Original source article")
        backup = self.db.export_all()
        self.db.create_article("Temporary", "This should be replaced")
        self.db.import_all(backup, merge=False)
        titles = {article["title"] for article in self.db.list_articles()}
        self.assertIn("Backup", titles)
        self.assertNotIn("Temporary", titles)
        restored = next(a for a in self.db.list_articles() if a["title"] == "Backup")
        self.assertEqual(self.db.get_annotations(restored["id"])[0]["char_start"], 9)


if __name__ == "__main__":
    unittest.main(verbosity=2)
