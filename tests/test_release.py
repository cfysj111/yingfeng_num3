"""v1.2 release checks run against isolated databases, never personal data."""
import copy
import os
import re
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from yingfeng import db, states


class TestRelease(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="yingfeng-release-")
        self.path = os.path.join(self.temp.name, "release.db")
        self.env = patch.dict(os.environ, {"YINGFENG_DB": self.path})
        self.env.start()
        self.database = patch.object(db, "DB_PATH", self.path)
        self.database.start()
        db.init_db()

    def tearDown(self):
        self.database.stop()
        self.env.stop()
        self.temp.cleanup()

    def annotate(self, client, article_id, action, word="abandon"):
        response = client.post("/api/annotate", json={
            "article_id": article_id, "action": action, "lemma": word,
            "surface": word, "char_start": 0, "char_end": len(word),
        })
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_cancel_unfinished_mark_disappears_even_after_repeated_toggles(self):
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Pending", "abandon this plan")
        for _ in range(3):
            self.annotate(client, aid, "unknown")
            self.assertEqual(len(client.get("/api/queue").get_json()["words"]), 1)
            self.annotate(client, aid, "unmark")
            self.assertEqual(client.get("/api/queue").get_json()["words"], [])
            self.assertEqual(db.review_candidates(), [])

    def test_cancel_finished_mark_is_soft_known_and_remains_reviewable(self):
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Finished", "abandon the plan")
        self.annotate(client, aid, "unknown")
        client.post(f"/api/articles/{aid}/finish", json={})
        result = self.annotate(client, aid, "unmark")
        self.assertEqual(result["state"]["status"], "known")
        self.assertIsNotNone(result["state"]["due_at"])
        self.assertEqual(len(client.get("/api/queue").get_json()["words"]), 1)
        self.assertEqual(db.get_annotations(aid), [])
        self.assertEqual(db.get_state("abandon")["review_count"], 0)

    def test_cancel_pending_mark_preserves_another_articles_learning(self):
        import app
        client = app.app.test_client()
        earlier, _ = db.create_article("Earlier", "abandon an earlier plan")
        later, _ = db.create_article("Later", "abandon another plan")
        self.annotate(client, earlier, "unknown")
        original = db.get_state("abandon")
        self.annotate(client, later, "unknown")
        result = self.annotate(client, later, "unmark")
        for key in ("status", "marked_count", "first_marked_at", "due_at"):
            self.assertEqual(result["state"][key], original[key])
        self.assertEqual(len(db.get_annotations(earlier)), 1)
        self.assertEqual(db.get_annotations(later), [])

    def test_queue_removal_is_global_and_does_not_delete_favorites(self):
        import app
        client = app.app.test_client()
        first, _ = db.create_article("First", "abandon a plan")
        second, _ = db.create_article("Second", "abandon the other plan")
        self.annotate(client, first, "unknown")
        self.annotate(client, second, "unknown")
        db.add_favorite("abandon", "abandon", "abandon a plan", first, "First")
        self.annotate(client, None, "remove_from_queue")
        self.assertEqual(client.get("/api/queue").get_json()["words"], [])
        self.assertEqual(db.review_candidates(), [])
        self.assertEqual(db.get_annotations(first), [])
        self.assertEqual(db.get_annotations(second), [])
        self.assertEqual(len(db.list_favorites()), 1)
        self.annotate(client, second, "unknown")
        self.assertEqual(len(client.get("/api/queue").get_json()["words"]), 1)

    def test_cancel_after_article_edit_still_leaves_queue(self):
        """标注 → 编辑文章（产生新 revision）→ 取消，仍应离开队列。"""
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Edited", "abandon the plan")
        self.annotate(client, aid, "unknown")
        response = client.put(f"/api/articles/{aid}", json={
            "title": "Edited", "content": "abandon the plan, rewritten"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(db.get_annotations(aid)), 1)
        result = self.annotate(client, aid, "unmark")
        self.assertEqual(result["state"]["status"], "unseen")
        self.assertEqual(client.get("/api/queue").get_json()["words"], [])

    def test_cancel_finished_mark_after_edit_is_still_soft_known(self):
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Edited finished", "abandon the plan")
        self.annotate(client, aid, "unknown")
        response = client.put(f"/api/articles/{aid}", json={
            "title": "Edited finished", "content": "abandon the plan, rewritten"})
        self.assertEqual(response.status_code, 200)
        client.post(f"/api/articles/{aid}/finish", json={})
        result = self.annotate(client, aid, "unmark")
        self.assertEqual(result["state"]["status"], "known")
        self.assertIsNotNone(result["state"]["due_at"])
        self.assertEqual(len(client.get("/api/queue").get_json()["words"]), 1)
        self.assertEqual(db.get_annotations(aid), [])

    def test_edit_that_removes_a_word_leaves_it_removable_from_queue(self):
        """改正文把词删掉时不恢复标注，但词仍可在队列里移出。"""
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Dropped", "abandon the plan")
        self.annotate(client, aid, "unknown")
        response = client.put(f"/api/articles/{aid}", json={
            "title": "Dropped", "content": "the plan"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(db.get_annotations(aid), [])
        self.assertEqual(len(client.get("/api/queue").get_json()["words"]), 1)
        self.annotate(client, None, "remove_from_queue")
        self.assertEqual(client.get("/api/queue").get_json()["words"], [])

    def test_queue_removal_is_a_barrier_for_later_replay(self):
        """移出后再标注、再取消，不应把移出前的旧记录翻出来。"""
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Barrier", "abandon the plan")
        self.annotate(client, aid, "unknown")
        self.annotate(client, None, "remove_from_queue")
        self.assertEqual(client.get("/api/queue").get_json()["words"], [])
        self.annotate(client, aid, "unknown")
        self.assertEqual(len(client.get("/api/queue").get_json()["words"]), 1)
        result = self.annotate(client, aid, "unmark")
        self.assertEqual(result["state"]["status"], "unseen")
        self.assertEqual(client.get("/api/queue").get_json()["words"], [])

    def test_duplicate_mark_and_cancel_requests_are_idempotent(self):
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Repeated", "abandon repeated plans")
        self.annotate(client, aid, "unknown")
        self.annotate(client, aid, "unknown")
        self.assertEqual(db.get_state("abandon")["marked_count"], 1)
        self.annotate(client, aid, "unmark")
        self.annotate(client, aid, "unmark")
        self.assertEqual(db.get_state("abandon")["status"], "unseen")
        self.assertEqual(len(db.list_events(100, "abandon")), 2)

    def test_old_database_migration_is_repeatable(self):
        legacy = os.path.join(self.temp.name, "legacy.db")
        with closing(sqlite3.connect(legacy)) as conn:
            conn.execute("""CREATE TABLE articles (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
                content TEXT NOT NULL, source TEXT NOT NULL DEFAULT 'paste',
                text_hash TEXT NOT NULL, targets TEXT NOT NULL DEFAULT '[]',
                meta TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL,
                last_opened_at TEXT, finished_at TEXT, read_seconds INTEGER NOT NULL DEFAULT 0
            )""")
            conn.execute("INSERT INTO articles(title,content,text_hash,created_at) VALUES(?,?,?,?)",
                         ("Legacy", "Original legacy text", db.text_hash("Original legacy text"), db.now_iso()))
            conn.commit()
        with patch.object(db, "DB_PATH", legacy):
            db.init_db()
            db.init_db()
            article = db.get_article(1)
            self.assertEqual(article["content"], "Original legacy text")
            self.assertEqual(article["read_position"], 0)
            self.assertEqual(len(db.article_revision_list(1)), 1)

    def test_empty_old_snapshot_never_receives_new_annotations_on_restart(self):
        aid, _ = db.create_article("Before", "Old text without annotations")
        db.update_article(aid, "After", "New text containing abandon")
        db.add_annotation(aid, "abandon", "abandon", 20, 27, "New text containing abandon")
        db.init_db()
        self.assertEqual(db.get_article_revision(aid, 1)["annotations"], [])
        self.assertEqual(len(db.get_annotations(aid)), 1)

    def test_bad_restore_rolls_back_and_duplicate_merge_is_idempotent(self):
        aid, _ = db.create_article("Safe", "A safe article")
        db.log_event("safe", "unknown", aid)
        backup = db.export_all()
        bad = copy.deepcopy(backup)
        bad["tables"]["annotations"] = [{"article_id": aid, "lemma": "bad"}]
        with self.assertRaises(sqlite3.IntegrityError):
            db.import_all(bad, merge=False)
        self.assertEqual(db.get_article(aid)["title"], "Safe")
        self.assertEqual(db.stats()["mark_events"], 1)
        db.import_all(backup, merge=True)
        db.import_all(backup, merge=True)
        self.assertEqual(db.stats()["mark_events"], 1)
        self.assertEqual(db.stats()["articles"], 1)

    def test_mock_generation_to_review_and_replay(self):
        import app
        client = app.app.test_client()
        db.upsert_state(states.on_mark_unknown(None, "abandon"))
        response = client.post("/api/generate", json={
            "provider": "mock", "targets": ["abandon"], "length": 400,
            "senses": {"abandon": "放弃"},
        })
        self.assertEqual(response.status_code, 200)
        result = response.get_json()
        self.assertEqual(result["check"]["strict_hit_rate"], 1)
        aid = result["id"]
        self.assertEqual(db.get_article(aid)["targets"], ["abandon"])
        self.assertEqual(db.get_article(aid)["meta"]["target_senses"]["abandon"], "放弃")
        payload = {"article_id": aid, "lemma": "abandon", "result": "remembered"}
        self.assertEqual(client.post("/api/review", json=payload).status_code, 400)
        client.post(f"/api/articles/{aid}/finish", json={"seconds": 10})
        client.post(f"/api/articles/{aid}/reopen", json={})
        client.post(f"/api/articles/{aid}/finish", json={"seconds": 10})
        self.assertEqual(db.get_state("abandon")["exposure_count"], 1)
        self.assertEqual(client.post("/api/review", json=payload).status_code, 200)
        self.assertEqual(client.post("/api/review", json=payload).status_code, 400)
        events = sorted(db.list_events(limit=100), key=lambda e: e["id"])
        replayed = states.rebuild_from_events(events)["abandon"]
        current = db.get_state("abandon")
        for key in ("status", "review_count", "correct_streak", "due_at"):
            self.assertEqual(replayed[key], current[key])

    def test_missing_word_is_not_an_exposure_or_review(self):
        import app
        client = app.app.test_client()
        aid, _ = db.create_article("Missing", "The rain stopped.", "generated", ["abandon"])
        client.post(f"/api/articles/{aid}/finish", json={})
        self.assertIsNone(db.get_state("abandon"))
        response = client.post("/api/review", json={
            "article_id": aid, "lemma": "abandon", "result": "remembered",
        })
        self.assertEqual(response.status_code, 400)

    def csrf_of(self, client):
        """登录页里的 csrf（双提交 cookie：表单值与 cookie 必须一致）。"""
        page = client.get("/login")
        self.assertEqual(page.status_code, 200)
        match = re.search(r'name="csrf" value="([^"]+)"', page.get_data(as_text=True))
        self.assertIsNotNone(match, "登录页没有 csrf 字段")
        return match.group(1)

    def test_invited_accounts_cannot_read_or_export_each_others_data(self):
        import app
        from unittest.mock import patch as mock_patch
        db.init_accounts()
        local_id, _ = db.create_article("Local baseline", "original local learning data")
        client_a = app.app.test_client()
        client_b = app.app.test_client()

        def register(client, username):
            csrf = self.csrf_of(client)
            response = client.post("/api/auth/register", json={
                "csrf": csrf, "invite": "test-invite", "username": username,
                "password": "correct horse battery staple",
            })
            self.assertEqual(response.status_code, 200, response.get_json())

        with mock_patch.object(app, "AUTH_ENABLED", True), \
                mock_patch.dict(os.environ, {"YINGFENG_INVITE_CODE": "test-invite"}):
            register(client_a, "learner_a")
            self.assertEqual(client_a.get(f"/api/articles/{local_id}").status_code, 200)
            created = client_a.post("/api/articles", json={
                "title": "Private A", "content": "abandon only belongs to account a",
            })
            self.assertEqual(created.status_code, 200)
            article_id = created.get_json()["id"]
            self.annotate(client_a, article_id, "unknown")

            register(client_b, "learner_b")
            unauthenticated = app.app.test_client()
            self.assertEqual(unauthenticated.get("/api/articles").status_code, 401)
            self.assertEqual(client_b.get("/api/articles").get_json()["articles"], [])

            # 每个账号拿到自己的 user_id，设置是各自独立的默认值
            boot_a = client_a.get("/api/bootstrap").get_json()
            boot_b = client_b.get("/api/bootstrap").get_json()
            self.assertEqual(boot_a["username"], "learner_a")
            self.assertEqual(boot_b["username"], "learner_b")
            self.assertNotEqual(boot_a["user_id"], boot_b["user_id"])
            self.assertEqual(boot_a["legacy_owner_id"], boot_a["user_id"])
            self.assertEqual(boot_b["legacy_owner_id"], boot_a["user_id"])
            self.assertEqual(boot_a["settings"]["lists"], "cet4")
            self.assertEqual(boot_b["settings"]["lists"], "cet4")
            self.assertEqual(client_a.post("/api/settings", json={"lists": "cet6"}).status_code, 200)
            self.assertEqual(client_a.get("/api/bootstrap").get_json()["settings"]["lists"], "cet6")
            self.assertEqual(client_b.get("/api/bootstrap").get_json()["settings"]["lists"], "cet4")

            self.assertEqual(client_b.get(f"/api/articles/{article_id}").status_code, 404)
            self.assertEqual(client_b.put(f"/api/articles/{article_id}", json={
                "title": "stolen", "content": "replacement content",
            }).status_code, 404)
            self.assertEqual(client_b.delete(f"/api/articles/{article_id}", json={}).status_code, 404)
            self.assertEqual(client_b.get("/api/export").get_json()["tables"]["articles"], [])

            self.assertEqual(client_b.post("/api/articles", json={
                "title": "Private B", "content": "abandon only belongs to account b",
            }).status_code, 200)
            self.assertEqual(client_b.get("/api/queue").get_json()["words"], [])
            self.assertEqual(client_a.get(f"/api/articles/{article_id}").status_code, 200)
            own_titles = {row["title"] for row in client_a.get("/api/export").get_json()["tables"]["articles"]}
            self.assertEqual(own_titles, {"Local baseline", "Private A"})
            csrf = self.csrf_of(client_a)
            self.assertEqual(client_a.post("/logout", data={"csrf": csrf}).status_code, 302)
            csrf = self.csrf_of(client_a)
            relogin = client_a.post("/api/auth/login", json={
                "csrf": csrf, "username": "learner_a", "password": "correct horse battery staple",
            })
            self.assertEqual(relogin.status_code, 200)
            self.assertEqual(client_a.get(f"/api/articles/{article_id}").status_code, 200)
            self.assertEqual(client_a.post("/api/auth/login", json={
                "csrf": "wrong", "username": "learner_a", "password": "correct horse battery staple",
            }).status_code, 400)

    def test_register_validation_messages_are_specific(self):
        """注册失败要说清是哪里不对，而不是笼统一句"格式无效"。"""
        import app

        client = app.app.test_client()
        db.init_accounts()
        with patch.object(app, "AUTH_ENABLED", True), \
                patch.dict(os.environ, {"YINGFENG_INVITE_CODE": "test-invite"}):
            csrf = self.csrf_of(client)

            def post(**overrides):
                payload = {"csrf": csrf, "invite": "test-invite", "username": "learner_a",
                           "password": "correct horse battery staple"}
                payload.update(overrides)
                return client.post("/api/auth/register", json=payload)

            self.assertEqual(post(invite="nope").status_code, 403)
            bad_name = post(username="A B")
            self.assertEqual(bad_name.status_code, 400)
            self.assertIn("用户名", bad_name.get_json()["error"])
            short = post(username="learner_ok", password="short")
            self.assertIn("12", short.get_json()["error"])
            self.assertEqual(post(username="learner_ok").status_code, 200)

            csrf = self.csrf_of(client)
            duplicate = post(username="learner_ok", password="another long password")
            self.assertIn("占用", duplicate.get_json()["error"])

    def test_session_secret_and_port_guard_are_stable(self):
        """会话密钥要落盘复用，端口被占要能被发现——这两个都防"表单已过期"。"""
        import socket

        import app as app_mod

        secret_path = os.path.join(self.temp.name, "session-secret")
        with patch.object(app_mod, "SESSION_SECRET_PATH", secret_path):
            first = app_mod._local_session_secret()
            self.assertTrue(os.path.exists(secret_path))
            self.assertGreaterEqual(len(first), 32)
            self.assertEqual(app_mod._local_session_secret(), first)

        with patch.dict(os.environ, {"YINGFENG_INVITE_CODE": "invite-x"}):
            self.assertEqual(app_mod.invite_code(), "invite-x")
        with patch.dict(os.environ, {"YINGFENG_INVITE_CODE": ""}):
            self.assertEqual(app_mod.invite_code(), app_mod.DEFAULT_INVITE_CODE)

        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        try:
            self.assertTrue(app_mod.port_in_use(port))
        finally:
            server.close()
        self.assertFalse(app_mod.port_in_use(port))

    def test_login_failures_are_rate_limited_and_account_can_be_deleted(self):
        import app
        app.LOGIN_FAILURES.clear()
        client = app.app.test_client()
        db.init_accounts()
        with patch.object(app, "AUTH_ENABLED", True), \
                patch.dict(os.environ, {"YINGFENG_INVITE_CODE": "test-invite"}):
            csrf = self.csrf_of(client)
            self.assertEqual(client.post("/api/auth/register", json={
                "csrf": csrf, "invite": "test-invite", "username": "delete_me",
                "password": "correct horse battery staple",
            }).status_code, 200)
            csrf = self.csrf_of(client)
            for _ in range(app.LOGIN_MAX_FAILURES):
                result = client.post("/api/auth/login", json={
                    "csrf": csrf, "username": "delete_me", "password": "wrong password",
                })
                self.assertEqual(result.status_code, 401)
            blocked = client.post("/api/auth/login", json={
                "csrf": csrf, "username": "delete_me", "password": "wrong password",
            })
            self.assertEqual(blocked.status_code, 429)
            aid, _ = db.create_article("To delete", "private account data")
            csrf = self.csrf_of(client)
            deleted = client.post("/api/auth/delete", json={
                "csrf": csrf, "password": "correct horse battery staple",
            })
            self.assertEqual(deleted.status_code, 200, deleted.get_json())
            self.assertEqual(client.get(f"/api/articles/{aid}").status_code, 401)
            self.assertIsNone(db.authenticate_user("delete_me", "correct horse battery staple"))
