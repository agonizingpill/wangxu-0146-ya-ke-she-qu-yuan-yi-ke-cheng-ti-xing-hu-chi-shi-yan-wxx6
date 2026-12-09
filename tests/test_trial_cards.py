"""试验提醒互斥卡的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class TrialCardsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-trial-card', {'code': 'TRIAL-A', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-trial-card', {'code': 'TRIAL-A'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'TRIAL-A', 'layer': 'garden-weekly', 'topic': 'seedlings', 'workshop': 'SEED-09', 'priority': 2, 'variant': '育苗课更新，点击班表', 'baseline': '本周课程通告', 'enabled_until': 510, 'variant_bp': 10000, 'salt': 'garden-wk2-A'}
        payload['code'] = ' bad / internal '
        self.rejected('register-trial-card', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-trial-card')['items']), 2)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-trial-card', {'code': 'TRIAL-A', 'layer': 'garden-weekly', 'topic': 'seedlings', 'workshop': 'SEED-09', 'priority': 2, 'variant': '育苗课更新，点击班表', 'baseline': '本周课程通告', 'enabled_until': 510, 'variant_bp': 10000, 'salt': 'garden-wk2-A'}, 'duplicate_code')
        history = self.call('revisions-trial-card', {'code': 'TRIAL-A'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'TRIAL-A')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-trial-card', {'code': 'TRIAL-A', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-trial-card', {'code': 'TRIAL-A'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-trial-card', {'code': 'TRIAL-A', 'if_revision': 1})
        self.assertNotIn('TRIAL-A', [row['code'] for row in self.call('browse-trial-card')['items']])
        changes = self.call('revisions-trial-card', {'code': 'TRIAL-A'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-trial-card', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-trial-card', {'layer': 'garden-weekly'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'TRIAL-A' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-trial-card', {'code': 'TRIAL-A', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-trial-card', {'code': 'TRIAL-A'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-trial-card', {'code': 'TRIAL-A', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-trial-card', {'code': 'TRIAL-A'})['revisions']), 1)

    def test_top_priority_trial_suppresses_parallel_campaign(self):
        result = self.call('eligible-garden-trial', {'contact': 'H-R8', 'at': 400, 'layer': 'garden-weekly'})
        self.assertEqual(result['trial'], 'TRIAL-A')
        self.assertEqual(result['excluded'], ['TRIAL-B'])
        self.assertEqual(result['arm'], 'variant')

    def test_trial_ends_before_booking_closes(self):
        result = self.call('eligible-garden-trial', {'contact': 'H-R8', 'at': 512, 'layer': 'garden-weekly'})
        self.assertEqual(result['status'], 'no_trial')
