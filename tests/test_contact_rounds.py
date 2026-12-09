"""家庭提醒轮次的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class ContactRoundsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-contact-round', {'code': 'H-R8', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-contact-round', {'code': 'H-R8'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'H-R8', 'family': 'H-31', 'consent': 1, 'round_key': 'wk2', 'preferred': 'seedlings', 'last_reminder_at': 100, 'quiet_minutes': 120, 'channel': 'text'}
        payload['code'] = ' bad / internal '
        self.rejected('register-contact-round', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-contact-round')['items']), 2)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-contact-round', {'code': 'H-R8', 'family': 'H-31', 'consent': 1, 'round_key': 'wk2', 'preferred': 'seedlings', 'last_reminder_at': 100, 'quiet_minutes': 120, 'channel': 'text'}, 'duplicate_code')
        history = self.call('revisions-contact-round', {'code': 'H-R8'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'H-R8')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-contact-round', {'code': 'H-R8', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-contact-round', {'code': 'H-R8'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-contact-round', {'code': 'H-R8', 'if_revision': 1})
        self.assertNotIn('H-R8', [row['code'] for row in self.call('browse-contact-round')['items']])
        changes = self.call('revisions-contact-round', {'code': 'H-R8'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-contact-round', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-contact-round', {'family': 'H-31'}, 'viewer')['items']
        self.assertTrue(any(row['code'] == 'H-R8' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-contact-round', {'code': 'H-R8', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-contact-round', {'code': 'H-R8'}, 'viewer')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-contact-round', {'code': 'H-R8', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-contact-round', {'code': 'H-R8'})['revisions']), 1)

    def test_cooldown_keeps_family_out_of_experiment(self):
        result = self.call('household-contact-window', {'code': 'H-R8', 'at': 210})
        self.assertEqual(result['status'], 'quiet')
        self.assertEqual(result['next'], 220)

    def test_end_of_quiet_period_is_eligible(self):
        result = self.call('household-contact-window', {'code': 'H-R8', 'at': 220})
        self.assertEqual(result['status'], 'eligible')
