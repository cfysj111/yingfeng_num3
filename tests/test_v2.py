"""v2 acceptance checks against temporary local databases; no real keys or user deletion."""
import copy
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yingfeng import db,control,llm


class V2(unittest.TestCase):
    def setUp(self):
        import app
        self.mod=app
        self.tmp=tempfile.TemporaryDirectory(prefix='yf-v2-')
        self.patches=[patch.object(db,'DB_PATH',str(Path(self.tmp.name)/'study.db')),
                      patch.object(app,'AUTH_ENABLED',True),
                      patch.object(app,'PLATFORM_AI_ENABLED',True),
                      patch.dict(os.environ,{'YINGFENG_INVITE_CODE':'test-invite','LLM_PROVIDER':'mock','DATABASE_URL':''})]
        for item in self.patches:item.start()
        db.init_db()
        db.init_accounts()
        self.a=app.app.test_client()
        self.b=app.app.test_client()
        self.register(self.a,'account_a')
        self.register(self.b,'account_b')

    def tearDown(self):
        for item in reversed(self.patches):item.stop()
        self.tmp.cleanup()

    def csrf(self,client):
        return client.get('/api/auth/csrf').get_json()['csrf']

    def register(self,client,name):
        response=client.post('/api/auth/register',json={'username':name,'password':'long password for testing',
                      'invite':'test-invite','csrf':self.csrf(client)})
        self.assertEqual(response.status_code,200,response.get_json())

    def generate(self,client,key='test-request-key-0001',**overrides):
        data={'targets':['abandon'],'length':300,'max_attempts':1}
        data.update(overrides)
        return client.post('/api/generate',json=data,headers={'Idempotency-Key':key})

    def test_server_config_rejects_client_keys_and_ui_has_no_key_input(self):
        response=self.generate(self.a,api_key='sentinel-never-store')
        self.assertEqual(response.status_code,400)
        html=self.a.get('/settings').get_data(as_text=True)
        self.assertNotIn('id="apiKey"',html)
        self.assertNotIn('sentinel-never-store',self.a.get('/api/export').get_data(as_text=True))

    def test_local_account_mode_keeps_private_browser_model_settings(self):
        with patch.object(self.mod,'PLATFORM_AI_ENABLED',False):
            page=self.a.get('/settings').get_data(as_text=True)
            bootstrap=self.a.get('/api/bootstrap').get_json()
        self.assertIn('id="apiKey"',page)
        self.assertFalse(bootstrap['platform_ai'])

    def test_idempotent_generation_and_separate_user_ledger(self):
        first=self.generate(self.a)
        self.assertEqual(first.status_code,200,first.get_json())
        repeated=self.generate(self.a)
        self.assertEqual(first.get_json(),repeated.get_json())
        conflicting=self.generate(self.a,topic='changed topic')
        self.assertEqual(conflicting.status_code,409)
        usage=self.a.get('/api/usage').get_json()['usage']
        self.assertEqual(len(usage['tasks']),1)
        self.assertEqual(usage['daily_calls'],1)
        self.assertEqual(self.b.get('/api/usage').get_json()['usage']['tasks'],[])
        task_id=first.get_json()['task_id']
        self.assertEqual(self.a.get('/api/tasks/'+task_id).status_code,200)
        self.assertEqual(self.b.get('/api/tasks/'+task_id).status_code,404)
        self.assertEqual(self.generate(self.b).status_code,200)

    def test_task_and_wire_call_quota_count_failed_attempts(self):
        with patch.dict(os.environ,{'AI_DAILY_CALLS':'1'}):
            with patch.object(llm.MockClient,'chat',side_effect=llm.LLMError('sentinel-secret-provider-error')):
                failed=self.generate(self.a)
            self.assertEqual(failed.status_code,502)
            self.assertNotIn('sentinel-secret',failed.get_data(as_text=True))
            # Same failed request is replayed, never sent to provider again.
            self.assertEqual(self.generate(self.a).get_json(),failed.get_json())
            self.assertEqual(self.generate(self.a,key='test-request-key-0002').status_code,429)
        usage=self.a.get('/api/usage').get_json()['usage']
        self.assertEqual(usage['daily_calls'],1)
        with patch.dict(os.environ,{'AI_DAILY_TASKS':'1'}):
            self.assertEqual(self.generate(self.a,key='test-request-key-0003').status_code,429)

    def test_recovery_code_one_use_and_other_sessions_revoked(self):
        with self.a.session_transaction() as sess:uid=sess['user_id']
        copied=self.mod.app.test_client()
        with self.a.session_transaction() as sess:previous=dict(sess)
        with copied.session_transaction() as sess:sess.update(previous)
        code=control.issue_recovery(uid)
        response=self.a.post('/api/auth/recover',json={'username':'account_a','recovery_code':code,
                     'password':'new password for testing','csrf':self.csrf(self.a)})
        self.assertEqual(response.status_code,200)
        self.assertFalse(control.reset_password('account_a',code,'other new password for testing'))
        self.assertEqual(copied.get('/api/articles').status_code,401)
        self.assertIsNone(db.authenticate_user('account_a','long password for testing'))
        self.assertEqual(db.authenticate_user('account_a','new password for testing'),uid)

    def test_deleted_account_cannot_recreate_database_or_inherit_legacy(self):
        with self.a.session_transaction() as sess:uid=sess['user_id'];previous=dict(sess)
        stale=self.mod.app.test_client()
        with stale.session_transaction() as sess:sess.update(previous)
        response=self.a.post('/api/auth/delete',json={'password':'long password for testing','csrf':self.csrf(self.a)})
        self.assertEqual(response.status_code,200,response.get_json())
        self.assertEqual(stale.get('/api/articles').status_code,401)
        self.assertFalse(Path(db.DB_PATH+f'.user-{uid}').exists())
        self.assertEqual(db.first_invited_user_id(),uid)
        self.assertEqual(self.b.get('/api/articles').status_code,200)

    def test_shared_limiter_and_expiry(self):
        with patch('yingfeng.control.time.time',return_value=1000):
            for _ in range(5):self.assertTrue(control.rate_limit('isolated',5,300)[0])
            self.assertFalse(control.rate_limit('isolated',5,300)[0])
        with patch('yingfeng.control.time.time',return_value=1301):
            self.assertTrue(control.rate_limit('isolated',5,300)[0])

    def test_successful_login_does_not_consume_failure_allowance(self):
        csrf=self.csrf(self.a)
        with self.a.session_transaction() as sess:sess.clear()
        for _ in range(7):
            result=self.a.post('/api/auth/login',json={'username':'account_a',
                'password':'long password for testing','csrf':csrf})
            self.assertEqual(result.status_code,200,result.get_json())

    def test_snapshot_restore_drill_matches_all_fields_and_rejects_corruption(self):
        from scripts import ops
        created=self.a.post('/api/articles',json={'content':'abandon the plan','title':'Private article'}).get_json()
        self.a.post('/api/annotate',json={'article_id':created['id'],'lemma':'abandon','surface':'abandon',
                                        'action':'unknown','char_start':0,'char_end':7})
        from cryptography.fernet import Fernet
        with patch.dict(os.environ,{'BACKUP_ENCRYPTION_KEY':Fernet.generate_key().decode()}):
            file=ops.backup(Path(self.tmp.name)/'snapshots')
            document=ops.load_backup(file)
            raw=file.read_bytes()
            self.assertTrue(raw.startswith(b'YFENC1\n'))
            self.assertNotIn(b'Private article',raw)
            damaged=file.with_name('damaged.enc')
            damaged.write_bytes(raw[:-10]+b'0123456789')
            with self.assertRaises(ValueError):ops.load_backup(damaged)
        target=Path(self.tmp.name)/'restore'/'study.db'
        ops.restore_sqlite(document,target)
        with patch.object(db,'DB_PATH',str(target)):
            restored=ops.snapshot()
        for schema,tables in document['data'].items():
            for table,rows in tables.items():
                self.assertEqual(ops.digest(restored[schema][table]),ops.digest(rows))
        corrupted=copy.deepcopy(document)
        corrupted['data']['yf_accounts']['users'][0]['username']='tampered'
        with self.assertRaises(ValueError):ops.verify(corrupted)

    def test_health_and_cross_origin_protection(self):
        self.assertEqual(self.mod.app.test_client().get('/health/ready').status_code,200)
        self.assertEqual(self.a.post('/api/articles',json={'content':'hi'},headers={'Origin':'https://elsewhere.invalid'}).status_code,403)


if __name__=='__main__':unittest.main()
