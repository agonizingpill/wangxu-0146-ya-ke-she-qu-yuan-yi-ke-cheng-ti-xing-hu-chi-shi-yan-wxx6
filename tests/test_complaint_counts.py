"""送达干扰计数的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class ComplaintCountsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-complaint-count', {'code': 'COUNT-7', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-complaint-count', {'code': 'COUNT-7'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'COUNT-7', 'trial': 'TRIAL-A', 'source': 'notifier-A', 'clock': 390, 'delivered': 20, 'duplicate_reports': 1, 'blocks': 1}
        payload['code'] = ' bad / internal '
        self.rejected('register-complaint-count', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-complaint-count')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-complaint-count', {'code': 'COUNT-7', 'trial': 'TRIAL-A', 'source': 'notifier-A', 'clock': 390, 'delivered': 20, 'duplicate_reports': 1, 'blocks': 1}, 'duplicate_code')
        history = self.call('revisions-complaint-count', {'code': 'COUNT-7'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'COUNT-7')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-complaint-count', {'code': 'COUNT-7', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-complaint-count', {'code': 'COUNT-7'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-complaint-count', {'code': 'COUNT-7', 'if_revision': 1})
        self.assertNotIn('COUNT-7', [row['code'] for row in self.call('browse-complaint-count')['items']])
        changes = self.call('revisions-complaint-count', {'code': 'COUNT-7'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-complaint-count', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-complaint-count', {'trial': 'TRIAL-A'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'COUNT-7' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-complaint-count', {'code': 'COUNT-7', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-complaint-count', {'code': 'COUNT-7'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-complaint-count', {'code': 'COUNT-7', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-complaint-count', {'code': 'COUNT-7'})['revisions']), 1)

    def test_small_disturbance_not_fused(self):
        result = self.call('trial-disturbance-status', {'trial': 'TRIAL-A', 'at': 400})
        self.assertEqual(result['status'], 'healthy')
        self.assertEqual(result['events'], 20)

    def test_after_window_excludes_counter(self):
        result = self.call('trial-disturbance-status', {'trial': 'TRIAL-A', 'at': 481})
        self.assertEqual(result['events'], 0)
