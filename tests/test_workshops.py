"""课程开放与候补状态的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class WorkshopsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-workshop', {'code': 'SEED-09', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-workshop', {'code': 'SEED-09'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'SEED-09', 'topic': 'seedlings', 'start': 600, 'close': 540, 'places': 8, 'enrolled': 5, 'waitlisted': 1, 'room': '种植观察室'}
        payload['code'] = ' bad / internal '
        self.rejected('register-workshop', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-workshop')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-workshop', {'code': 'SEED-09', 'topic': 'seedlings', 'start': 600, 'close': 540, 'places': 8, 'enrolled': 5, 'waitlisted': 1, 'room': '种植观察室'}, 'duplicate_code')
        history = self.call('revisions-workshop', {'code': 'SEED-09'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'SEED-09')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-workshop', {'code': 'SEED-09', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-workshop', {'code': 'SEED-09'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-workshop', {'code': 'SEED-09', 'if_revision': 1})
        self.assertNotIn('SEED-09', [row['code'] for row in self.call('browse-workshop')['items']])
        changes = self.call('revisions-workshop', {'code': 'SEED-09'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-workshop', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-workshop', {'topic': 'seedlings'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'SEED-09' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-workshop', {'code': 'SEED-09', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-workshop', {'code': 'SEED-09'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-workshop', {'code': 'SEED-09', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-workshop', {'code': 'SEED-09'})['revisions']), 1)

    def test_waitlist_consumes_open_places(self):
        result = self.call('workshop-reminder-budget', {'code': 'SEED-09', 'at': 450})
        self.assertEqual(result['seats'], 2)

    def test_cutoff_is_exclusive(self):
        result = self.call('workshop-reminder-budget', {'code': 'SEED-09', 'at': 540})
        self.assertEqual(result['status'], 'registration_closed')
