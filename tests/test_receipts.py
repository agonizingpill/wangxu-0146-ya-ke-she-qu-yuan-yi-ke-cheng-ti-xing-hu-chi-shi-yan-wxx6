"""育苗课回单批次：连续编号、每批十户、批次家庭不重叠、对账、原门槛熔断、
缺批临近截止的处置、2048 张回单的有界内存查询，以及迟到补齐后的领取/重试不变量。"""
import tracemalloc
import unittest

from tests.setup_case import Scenario
from runtime.storage import connect, transaction


BATCH = 10
WINDOW_AT = 400


def add_batch(call, group, batch_no, *, bad=0, total=BATCH, trial='TRIAL-A',
              clock_start=320, code_prefix='RC', disturbed_positions=None):
    """Register one canonical ten-household batch through the real dispatcher."""
    codes = []
    for pos in range(1, total + 1):
        seq = (batch_no - 1) * BATCH + pos
        family = f'{group}-F{batch_no}-{pos:02d}'
        if disturbed_positions is not None:
            disturbed = 1 if pos in disturbed_positions else 0
        else:
            disturbed = 1 if pos <= bad else 0
        code = f'{code_prefix}-{group}-{seq:04d}'
        call('register-receipt', {
            'code': code,
            'group': group,
            'batch_no': batch_no,
            'seq': seq,
            'position': pos,
            'family': family,
            'trial': trial,
            'clock': clock_start + pos,
            'delivered': 1,
            'disturbed': disturbed,
        })
        codes.append(code)
    return codes


def add_three_batches(call, group, *, bad_per_batch=(3, 3, 0)):
    """Three batches; the last batch has zero complaints."""
    for batch_no, bad in enumerate(bad_per_batch, start=1):
        add_batch(call, group, batch_no, bad=bad,
                  clock_start=300 + batch_no * 20)


class ReceiptPersistenceTests(Scenario):
    def payload(self, code='RC-1', **over):
        body = {
            'code': code,
            'group': 'G-1',
            'batch_no': 1,
            'seq': 1,
            'position': 1,
            'family': 'H-101',
            'trial': 'TRIAL-A',
            'clock': 390,
            'delivered': 1,
            'disturbed': 0,
        }
        body.update(over)
        return body

    def test_dirty_key_rejected(self):
        payload = self.payload()
        payload['code'] = ' bad / internal '
        self.rejected('register-receipt', payload, 'invalid_field')
        self.assertEqual(len(self.call('browse-receipt')['items']), 0)

    def test_duplicate_code_keeps_original_history(self):
        self.call('register-receipt', self.payload())
        self.rejected('register-receipt', self.payload(), 'duplicate_code')
        history = self.call('revisions-receipt', {'code': 'RC-1'})['revisions']
        self.assertEqual([r['action'] for r in history], ['registered'])
        self.assertEqual(history[0]['snapshot']['code'], 'RC-1')

    def test_old_writer_cannot_replace_current_state(self):
        self.call('register-receipt', self.payload())
        self.rejected('revise-receipt',
                      {**self.payload(), 'if_revision': 2}, 'stale_revision')
        self.assertEqual(self.call('get-receipt', {'code': 'RC-1'})['revision'], 1)

    def test_withdrawal_changes_online_list_but_preserves_history(self):
        self.call('register-receipt', self.payload())
        self.call('withdraw-receipt', {'code': 'RC-1', 'if_revision': 1})
        self.assertNotIn('RC-1', [row['code'] for row in
                                  self.call('browse-receipt')['items']])
        changes = self.call('revisions-receipt', {'code': 'RC-1'})['revisions']
        self.assertEqual([(r['revision'], r['snapshot']['withdrawn']) for r in changes],
                         [(2, 1), (1, 0)])

    def test_unknown_filter_is_not_silently_ignored(self):
        self.rejected('browse-receipt', {'star_meter': 1}, 'unknown_fields')

    def test_reviewer_permissions(self):
        self.call('register-receipt', self.payload())
        self.rejected('withdraw-receipt', {'code': 'RC-1', 'if_revision': 1},
                      'forbidden', 'viewer')
        self.assertEqual(
            self.call('get-receipt', {'code': 'RC-1'}, 'viewer')['withdrawn'], 0)
        self.assertEqual(
            self.call('browse-receipt', {}, 'viewer')['items'][0]['code'], 'RC-1')

    def test_noop_revise_does_not_advance_revision(self):
        self.call('register-receipt', self.payload())
        record = self.call('revise-receipt', {**self.payload(), 'if_revision': 1})
        self.assertEqual(record['revision'], 1)
        self.assertEqual(len(self.call('revisions-receipt', {'code': 'RC-1'})['revisions']), 1)

    def test_seed_rerun_keeps_live_receipt_state(self):
        from app import seed
        self.call('register-receipt', self.payload())
        self.call('withdraw-receipt', {'code': 'RC-1', 'if_revision': 1})
        seed(self.path)
        record = self.call('get-receipt', {'code': 'RC-1'})
        self.assertEqual((record['revision'], record['withdrawn']), (2, 1))


class ReceiptNumberingTests(Scenario):
    def test_seq_derives_canonical_batch_and_position(self):
        self.call('register-receipt', {
            'code': 'RC-DERIVED', 'group': 'G-D', 'seq': 21,
            'family': 'H-21', 'trial': 'TRIAL-A', 'clock': 395})
        record = self.call('get-receipt', {'code': 'RC-DERIVED'})
        self.assertEqual((record['group_code'], record['batch_no'],
                          record['position'], record['seq']),
                         ('G-D', 3, 1, 21))

    def test_batch_and_position_derive_continuous_seq(self):
        self.call('register-receipt', {
            'code': 'RC-DERIVED-2', 'group': 'G-D', 'batch_no': 2,
            'position': 5, 'family': 'H-15', 'trial': 'TRIAL-A', 'clock': 395})
        record = self.call('get-receipt', {'code': 'RC-DERIVED-2'})
        self.assertEqual(record['seq'], 15)

    def test_seq_batch_mismatch_rejected(self):
        self.rejected('register-receipt', {
            'code': 'RC-BAD', 'group': 'G-D', 'batch_no': 1, 'seq': 11,
            'position': 1, 'family': 'H-X', 'trial': 'TRIAL-A', 'clock': 395},
            'sequence_batch_mismatch')

    def test_duplicate_sequence_rejected(self):
        body = {'group': 'G-S', 'seq': 7, 'family': 'H-7',
                'trial': 'TRIAL-A', 'clock': 395}
        self.call('register-receipt', {'code': 'RC-S1', **body})
        self.rejected('register-receipt', {'code': 'RC-S2', **body,
                                            'family': 'H-7B'},
                      'duplicate_sequence')

    def test_family_cannot_overlap_batches(self):
        self.call('register-receipt', {
            'code': 'RC-O1', 'group': 'G-O', 'batch_no': 1, 'seq': 1,
            'position': 1, 'family': 'H-SAME', 'trial': 'TRIAL-A', 'clock': 390})
        self.rejected('register-receipt', {
            'code': 'RC-O2', 'group': 'G-O', 'batch_no': 2, 'seq': 11,
            'position': 1, 'family': 'H-SAME', 'trial': 'TRIAL-A', 'clock': 392},
            'family_overlap')

    def test_disturbed_cannot_exceed_delivered(self):
        self.rejected('register-receipt', {
            'code': 'RC-IMPOSSIBLE', 'group': 'G-I', 'seq': 1,
            'family': 'H-I', 'trial': 'TRIAL-A', 'clock': 390,
            'delivered': 0, 'disturbed': 1}, 'impossible_count')

    def test_ingest_batch_must_have_ten_households(self):
        entries = [{'family': f'H-{i}'} for i in range(9)]
        self.rejected('ingest-receipt-batch', {
            'group': 'G-BAD', 'batch_no': 1, 'trial': 'TRIAL-A',
            'clock': 390, 'receipts': entries}, 'batch_size_mismatch')

    def test_ingest_batch_reconciles_signed_sheet_totals(self):
        entries = [{'family': f'H-B{i:02d}', 'disturbed': 1 if i < 2 else 0}
                   for i in range(10)]
        result = self.call('ingest-receipt-batch', {
            'group': 'G-OK', 'batch_no': 1, 'trial': 'TRIAL-A', 'clock': 390,
            'receipts': entries,
            'declared_delivered': 10, 'declared_disturbed': 2})
        self.assertEqual(result['status'], 'batch_ingested')
        self.assertEqual(result['count'], 10)
        self.assertEqual((result['delivered_households'],
                          result['disturbed_households']), (10, 2))
        self.assertTrue(result['report']['reconciled'])

    def test_ingest_batch_mismatch_rolls_back(self):
        entries = [{'family': f'H-M{i:02d}'} for i in range(10)]
        self.rejected('ingest-receipt-batch', {
            'group': 'G-MISMATCH', 'batch_no': 1, 'trial': 'TRIAL-A',
            'clock': 390, 'receipts': entries,
            'declared_delivered': 10, 'declared_disturbed': 9},
            'reconciliation_mismatch')
        self.assertEqual(self.call('browse-receipt', {'group': 'G-MISMATCH'})['items'],
                         [])


class ReceiptReconciliationTests(Scenario):
    def test_last_clean_batch_does_not_erase_earlier_disturbance(self):
        add_three_batches(self.call, 'G-STORY')
        report = self.call('receipt-reconciliation', {
            'trial': 'TRIAL-A', 'at': WINDOW_AT, 'expected_batches': 3})
        self.assertEqual(report['status'], 'fused')
        self.assertEqual(report['receipts'], 30)
        self.assertEqual(report['delivered_households'], 30)
        self.assertEqual(report['disturbed_households'], 6)
        self.assertEqual(report['rate'], 0.2)
        self.assertTrue(report['complete'])
        self.assertTrue(report['reconciled'])
        self.assertEqual(report['missing_batches'], [])
        self.assertEqual(report['batch_count'], 3)
        by_batch = {b['batch_no']: b for b in report['batches']}
        self.assertEqual((by_batch[1]['disturbed_households'],
                           by_batch[2]['disturbed_households'],
                           by_batch[3]['disturbed_households']), (3, 3, 0))
        self.assertTrue(by_batch[3]['complete'])

        status = self.call('receipt-disturbance-status',
                           {'trial': 'TRIAL-A', 'at': WINDOW_AT})
        self.assertEqual(status['status'], 'fused')
        self.assertEqual(status['disturbed_count'], 6)
        self.assertEqual(status['events'], 30)

    def test_counts_match_signed_receipt_sheet(self):
        add_three_batches(self.call, 'G-SHEET')
        report = self.call('receipt-reconciliation', {
            'group': 'G-SHEET', 'at': WINDOW_AT,
            'declared_delivered': 30, 'declared_disturbed': 6})
        self.assertTrue(report['declared_matches'])
        self.assertEqual(report['mismatches'], [])

        bad = self.call('receipt-reconciliation', {
            'group': 'G-SHEET', 'at': WINDOW_AT,
            'declared_delivered': 30, 'declared_disturbed': 7})
        self.assertFalse(bad['declared_matches'])
        self.assertEqual(bad['mismatches'][0]['field'], 'disturbed_households')

    def test_original_threshold_keeps_small_disturbance_healthy(self):
        add_batch(self.call, 'G-SMALL', 1, bad=2, clock_start=320)
        add_batch(self.call, 'G-SMALL', 2, bad=2, clock_start=340)
        status = self.call('receipt-disturbance-status',
                           {'group': 'G-SMALL', 'at': WINDOW_AT})
        self.assertEqual(status['status'], 'healthy')
        self.assertEqual(status['delivered_households'], 20)
        self.assertEqual(status['disturbed_households'], 4)

    def test_window_excludes_older_receipts(self):
        self.call('register-receipt', {
            'code': 'RC-OLD', 'group': 'G-WIN', 'seq': 1, 'family': 'H-OLD',
            'trial': 'TRIAL-A', 'clock': 200})
        self.call('register-receipt', {
            'code': 'RC-NEW', 'group': 'G-WIN', 'seq': 2, 'family': 'H-NEW',
            'trial': 'TRIAL-A', 'clock': 395})
        status = self.call('receipt-disturbance-status',
                           {'group': 'G-WIN', 'at': 400})
        self.assertEqual(status['receipts'], 1)
        self.assertEqual(status['delivered_households'], 1)

    def test_alias_command_names_share_contract(self):
        add_batch(self.call, 'G-ALIAS', 1, bad=0, clock_start=380)
        for command in ('trial-receipt-status', 'receipt-reconcile',
                        'receipt-batch-status'):
            result = self.call(command, {'group': 'G-ALIAS', 'at': 400})
            self.assertIn(result['status'], ('healthy', 'fused'))


class ReceiptClaimIntegrationTests(Scenario):
    def register_family_round(self, code, family):
        self.call('register-contact-round', {
            'code': code, 'family': family, 'consent': 1, 'round_key': 'wk2',
            'preferred': 'seedlings', 'last_reminder_at': 100,
            'quiet_minutes': 120, 'channel': 'text'})

    def test_new_family_claim_uses_original_stop_threshold(self):
        add_three_batches(self.call, 'G-FUSE')
        result = self.call('claim-garden-contact',
                           {'contact': 'H-R8', 'at': 400, 'layer': 'garden-weekly'},
                           'operator')
        self.assertEqual(result['status'], 'claimed')
        self.assertEqual(result['arm'], 'baseline')
        self.assertTrue(result['claim'].startswith('C-'))

    def test_late_backfill_recounts_new_claims_but_old_retry_pins_group(self):
        # Initially two clean batches are on file: the trial is healthy.
        add_batch(self.call, 'G-LATE', 1, bad=0, clock_start=320)
        add_batch(self.call, 'G-LATE', 2, bad=0, clock_start=340)
        first = self.call('claim-garden-contact',
                          {'contact': 'H-R8', 'at': 400, 'layer': 'garden-weekly'},
                          'operator')
        self.assertEqual(first['status'], 'claimed')
        self.assertEqual(first['arm'], 'variant')
        original_claim = first['claim']

        # The missing third batch arrives late, carrying six disturbed households.
        add_batch(self.call, 'G-LATE', 3, bad=6, clock_start=360)

        # A newly eligible family recognizes the real, now-fused counts.
        self.register_family_round('H-R9', 'H-41')
        new_family = self.call('claim-garden-contact',
                               {'contact': 'H-R9', 'at': 400, 'layer': 'garden-weekly'},
                               'operator')
        self.assertEqual(new_family['status'], 'claimed')
        self.assertEqual(new_family['arm'], 'baseline')

        # The old family retries: same claim, and its pinned arm/group is not rewritten.
        retry = self.call('claim-garden-contact',
                          {'contact': 'H-R8', 'at': 400, 'layer': 'garden-weekly'},
                          'operator')
        self.assertEqual(retry['status'], 'already_claimed')
        self.assertEqual(retry['claim'], original_claim)
        self.assertEqual(retry['arm'], 'baseline')  # read-time fuse view only

        with connect(self.path) as conn:
            claim_row = conn.execute(
                'SELECT assigned_arm FROM reminder_claims WHERE code=?',
                (original_claim,)).fetchone()
            self.assertEqual(claim_row['assigned_arm'], 'variant')
            receipt = conn.execute(
                "SELECT group_code, batch_no, seq, position FROM receipts "
                "WHERE code='RC-G-LATE-0001'").fetchone()
            self.assertEqual(tuple(receipt), ('G-LATE', 1, 1, 1))
            family_receipts = conn.execute(
                'SELECT count(*) c FROM receipts WHERE family=?',
                ('G-LATE-F1-01',)).fetchone()['c']
            self.assertEqual(family_receipts, 1)
            claim_count = conn.execute('SELECT count(*) c FROM reminder_claims').fetchone()['c']
        self.assertEqual(claim_count, 3)  # seed CLAIM-OLD + H-R8 + H-R9


class MissingBatchDecisionTests(Scenario):
    def test_missing_batch_near_deadline_is_reported_with_bounded_advice(self):
        # Only the first of three planned batches has arrived, near the 540 close.
        add_batch(self.call, 'G-DEAD', 1, bad=0, clock_start=510)
        decision = self.call('receipt-dispatch-decision', {
            'group': 'G-DEAD', 'at': 530, 'expected_batches': 3,
            'workshop': 'SEED-09'})
        self.assertEqual(decision['status'], 'partial')
        self.assertFalse(decision['complete'])
        self.assertEqual(decision['minutes_left'], 10)
        self.assertEqual(decision['missing_batches'], [
            {'group': 'G-DEAD', 'batch_no': 2, 'households': 10},
            {'group': 'G-DEAD', 'batch_no': 3, 'households': 10},
        ])
        self.assertEqual(decision['missing_households'], 20)
        # Worst case (all twenty missing households disturbed) crosses the
        # original threshold, so the safe recommendation is the baseline copy.
        self.assertEqual(decision['reason'], 'missing_batch_risk')
        self.assertEqual(decision['decision'], 'send_baseline')
        self.assertEqual(decision['recommended_arm'], 'baseline')
        self.assertEqual(decision['worst_case']['status'], 'fused')
        # Confirmed counts are still the only numbers used for "real" state.
        self.assertEqual(decision['confirmed']['status'], 'healthy')

    def test_complete_healthy_group_proceeds_with_variant(self):
        # A complete three-batch group with no disturbances is cleared to send.
        add_batch(self.call, 'G-GO', 1, bad=0, clock_start=320)
        add_batch(self.call, 'G-GO', 2, bad=0, clock_start=340)
        add_batch(self.call, 'G-GO', 3, bad=0, clock_start=360)
        decision = self.call('receipt-dispatch-decision', {
            'group': 'G-GO', 'at': 400, 'expected_batches': 3})
        self.assertEqual(decision['status'], 'ready')
        self.assertEqual(decision['decision'], 'send')
        self.assertEqual(decision['recommended_arm'], 'variant')
        self.assertTrue(decision['complete'])

    def test_past_close_blocks_dispatch(self):
        add_batch(self.call, 'G-CLOSED', 1, bad=0, clock_start=510)
        decision = self.call('receipt-dispatch-decision', {
            'group': 'G-CLOSED', 'at': 540, 'expected_batches': 1,
            'workshop': 'SEED-09'})
        self.assertEqual(decision['status'], 'closed')
        self.assertEqual(decision['decision'], 'stop')
        self.assertEqual(decision['reason'], 'registration_closed')

    def test_entirely_absent_scoped_group_lists_all_planned_batches(self):
        report = self.call('receipt-reconciliation', {
            'group': 'G-EMPTY', 'at': 530, 'expected_batches': 2})
        self.assertFalse(report['complete'])
        self.assertEqual(report['missing_batches'], [
            {'group': 'G-EMPTY', 'batch_no': 1, 'households': 10},
            {'group': 'G-EMPTY', 'batch_no': 2, 'households': 10},
        ])
        self.assertEqual(report['missing_households'], 20)


class ReceiptMemoryTests(Scenario):
    def test_2048_receipts_check_uses_at_most_half_mib_extra_memory(self):
        count = 2048
        with transaction(self.path) as conn:
            rows = []
            for i in range(count):
                batch_no = i // BATCH + 1
                position = i % BATCH + 1
                seq = i + 1
                clock = 311 + (i * 89 // count)  # inside the 90-minute window ending at 400
                disturbed = 1 if i % 17 == 0 else 0
                rows.append((f'RM-{i:05d}', 'G-MEM', batch_no, seq, position,
                             f'MF-{i:05d}', 'TRIAL-A', clock, 1, disturbed))
            conn.executemany(
                'INSERT INTO receipts(code, group_code, batch_no, seq, position, '
                'family, trial, clock, delivered, disturbed) '
                'VALUES (?,?,?,?,?,?,?,?,?,?)', rows)

        tracemalloc.start(25)
        try:
            result = self.call('receipt-disturbance-status',
                               {'trial': 'TRIAL-A', 'at': 400})
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()

        self.assertEqual(result['receipts'], count)
        self.assertLessEqual(peak, 512 * 1024,
                             f'receipt interference check peaked at {peak} bytes')


if __name__ == '__main__':
    unittest.main()
