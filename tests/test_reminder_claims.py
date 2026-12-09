"""家庭轮次提醒占位的持久状态、脏输入及在线操作。"""
from tests.setup_case import Scenario


class ReminderClaimsTests(Scenario):
    def test_seed_does_not_replace_live_revision(self):
        from app import seed
        self.call('withdraw-reminder-claim', {'code': 'CLAIM-OLD', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-reminder-claim', {'code': 'CLAIM-OLD'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))

    def test_dirty_key_rejected(self):
        payload = {'code': 'CLAIM-OLD', 'family_round': '34ed1e10a5c5e55fc63977e9ed16', 'contact': 'H-OTHER', 'campaign': 'TRIAL-A', 'assigned_arm': 'baseline', 'trial_seen': 1, 'workshop_seen': 1, 'issued_at': 350}
        payload['code'] = ' bad / internal '
        self.rejected('register-reminder-claim', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-reminder-claim')['items']), 1)

    def test_duplicate_code_keeps_original_history(self):
        self.rejected('register-reminder-claim', {'code': 'CLAIM-OLD', 'family_round': '34ed1e10a5c5e55fc63977e9ed16', 'contact': 'H-OTHER', 'campaign': 'TRIAL-A', 'assigned_arm': 'baseline', 'trial_seen': 1, 'workshop_seen': 1, 'issued_at': 350}, 'duplicate_code')
        history = self.call('revisions-reminder-claim', {'code': 'CLAIM-OLD'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'CLAIM-OLD')

    def test_old_writer_cannot_replace_current_state(self):
        self.rejected('revise-reminder-claim', {'code': 'CLAIM-OLD', 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-reminder-claim', {'code': 'CLAIM-OLD'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('withdraw-reminder-claim', {'code': 'CLAIM-OLD', 'if_revision': 1})
        self.assertNotIn('CLAIM-OLD', [row['code'] for row in self.call('browse-reminder-claim')['items']])
        changes = self.call('revisions-reminder-claim', {'code': 'CLAIM-OLD'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes], [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-reminder-claim', {'star_meter': 1}, 'unknown_fields')
        results = self.call('browse-reminder-claim', {'family_round': '34ed1e10a5c5e55fc63977e9ed16'}, 'admin')['items']
        self.assertTrue(any(row['code'] == 'CLAIM-OLD' for row in results))

    def test_reviewer_permissions(self):
        self.rejected('withdraw-reminder-claim', {'code': 'CLAIM-OLD', 'if_revision': 1}, 'forbidden', 'viewer')
        self.assertEqual(self.call('get-reminder-claim', {'code': 'CLAIM-OLD'}, 'admin')['withdrawn'], 0)

    def test_noop_does_not_advance_revision(self):
        record = self.call('revise-reminder-claim', {'code': 'CLAIM-OLD', 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-reminder-claim', {'code': 'CLAIM-OLD'})['revisions']), 1)

    def test_competition_between_layers_cannot_duplicate_reminder(self):
        from concurrent.futures import ThreadPoolExecutor
        def claim(layer):
            return self.call('claim-garden-contact',{'contact':'H-R8','at':400,'layer':layer})
        with ThreadPoolExecutor(max_workers=3) as pool:
            replies = list(pool.map(claim,['garden-weekly']*3))
        self.assertEqual(sum(row['status']=='claimed' for row in replies),1)
        self.assertEqual(len({row['claim'] for row in replies}),1)
        self.assertEqual(len(self.call('browse-reminder-claim')['items']),2)

    def test_capacity_revalidation_hides_existing_claim(self):
        self.call('claim-garden-contact',{'contact':'H-R8','at':400,'layer':'garden-weekly'})
        self.call('revise-workshop',{'code':'SEED-09','if_revision':1,'waitlisted':3})
        blocked = self.call('claim-garden-contact',{'contact':'H-R8','at':400,'layer':'garden-weekly'})
        self.assertEqual(blocked,{'status':'silence','reason':'updated_capacity'})

    def test_claim_replay_denies_changed_card_revision(self):
        self.call('claim-garden-contact', {'contact':'H-R8','at':400,'layer':'garden-weekly'})
        self.call('revise-trial-card', {'code':'TRIAL-A','if_revision':1,'variant':'课程位置修订'})
        reply = self.call('claim-garden-contact', {'contact':'H-R8','at':400,'layer':'garden-weekly'})
        self.assertEqual(reply, {'status':'silence','reason':'updated_capacity'})

    def test_operator_cannot_forge_ledger_claim(self):
        self.rejected('register-reminder-claim',{},'forbidden','operator')
        self.rejected('revise-reminder-claim',{},'forbidden','operator')

    def test_initial_claim_pins_one_variant(self):
        result = self.call('claim-garden-contact', {'contact': 'H-R8', 'at': 400, 'layer': 'garden-weekly'})
        self.assertEqual(result['status'], 'claimed')
        self.assertEqual(result['arm'], 'variant')
