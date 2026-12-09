"""育苗课签收回单：同组连续编号、每批十户、批次家庭不重叠。

回单是户级签收证据：一张回单对应一个家庭在一个组内的一次送达。组内
``seq`` 连续编号，每 10 个连续序号构成一批（``batch_no=(seq-1)//10+1``，
``position=(seq-1)%10+1``）；同一组内 ``(group, family)`` 唯一，因此各批
家庭互不重叠。迟到的批次按自己的序号补齐，绝不重排既有回单。

干扰查询沿用既有 ``trial-disturbance-status`` 的原停试门槛（90 分钟窗口、
送达≥15、打扰≥5、打扰率≥0.2），聚合全部下推到 SQLite，Python 侧只保留
汇总行，2048 张回单时额外内存远低于 0.5 MiB。
"""
import json
from collections.abc import Mapping
from hashlib import sha256

from runtime.errors import BusinessError
from runtime.records import pick, read, require, rows

BATCH_SIZE = 10
WINDOW_MINUTES = 90
FUSE_MIN_DELIVERED = 15
FUSE_MIN_DISTURBED = 5
FUSE_RATE = 0.2
MEMORY_BUDGET_BYTES = 512 * 1024  # 0.5 MiB，仅作实现约束说明

FIELDS = ('group', 'batch_no', 'seq', 'position', 'family', 'trial',
          'clock', 'delivered', 'disturbed')
TABLE = 'receipts'

# 业务词汇与既有 snake_case 列名的兼容别名；归一化后只保留规范字段。
ALIASES = {
    'group_code': 'group',
    'group_key': 'group',
    'group_id': 'group',
    'group_no': 'group',
    'batch_group': 'group',
    'receipt_group': 'group',
    'group_name': 'group',
    'cohort': 'group',
    'batch': 'batch_no',
    'batch_index': 'batch_no',
    'batch_number': 'batch_no',
    'batch_seq': 'batch_no',
    'batch_id': 'batch_no',
    'seq_no': 'seq',
    'serial': 'seq',
    'serial_no': 'seq',
    'sequence': 'seq',
    'receipt_seq': 'seq',
    'order_no': 'seq',
    'number': 'seq',
    'receipt_no': 'code',
    'slot': 'position',
    'slot_no': 'position',
    'slot_index': 'position',
    'position_in_batch': 'position',
    'household_position': 'position',
    'index': 'position',
    'household': 'family',
    'family_code': 'family',
    'household_code': 'family',
    'family_id': 'family',
    'household_id': 'family',
    'family_no': 'family',
    'household_no': 'family',
    'campaign': 'trial',
    'trial_code': 'trial',
    'trial_id': 'trial',
    'experiment': 'trial',
    'time': 'clock',
    'at_clock': 'clock',
    'receipt_clock': 'clock',
    'sent_at': 'clock',
    'ts': 'clock',
    'minute': 'clock',
    'is_delivered': 'delivered',
    'signed': 'delivered',
    'is_signed': 'delivered',
    'delivery': 'delivered',
    'delivered_flag': 'delivered',
    'complaint': 'disturbed',
    'complaints': 'disturbed',
    'complaint_flag': 'disturbed',
    'complained': 'disturbed',
    'has_complaint': 'disturbed',
    'disturbance': 'disturbed',
    'disturbance_flag': 'disturbed',
    'is_disturbed': 'disturbed',
    'disturbed_flag': 'disturbed',
    'has_block': 'disturbed',
    'blocked': 'disturbed',
    'window': 'window_minutes',
    'window_min': 'window_minutes',
    'minutes': 'window_minutes',
    'batch_count': 'expected_batches',
    'expected_batch_count': 'expected_batches',
    'planned_batches': 'expected_batches',
    'deadline': 'close',
    'closing_at': 'close',
    'declared_delivered_count': 'declared_delivered',
    'declared_disturbed_count': 'declared_disturbed',
}

_QUERY_KEYS = ('at', 'window_minutes', 'expected_batches', 'close', 'workshop',
               'declared_delivered', 'declared_disturbed', 'limit', 'after')


def materialize(body, extra=()):
    """Map accepted aliases onto canonical keys and reject unknown fields."""
    if not isinstance(body, Mapping):
        raise BusinessError('Expected an object', 400, code='invalid_record')
    accepted = {'code', *FIELDS, *_QUERY_KEYS, 'if_revision',
                'revision', 'withdrawn', 'receipts', 'entries', 'items',
                *ALIASES, *extra}
    unknown = sorted(set(body) - accepted)
    if unknown:
        raise BusinessError('Unknown fields: ' + ', '.join(unknown),
                            400, code='unknown_fields')
    out = dict(body)
    for alias, canonical in ALIASES.items():
        if alias == canonical:
            continue
        if alias in out and canonical not in out:
            out[canonical] = out.pop(alias)
        elif alias in out:
            out.pop(alias)
    return out


def _optional_int(body, key, low, high):
    if key not in body or body[key] is None:
        return None
    return read(body, key, f'int:{low}:{high}')


def resolve_numbering(values):
    """Derive batch/position/seq consistently from whichever coordinates given."""
    batch = values.get('batch_no')
    seq = values.get('seq')
    position = values.get('position')
    if seq is not None:
        derived_batch = (seq - 1) // BATCH_SIZE + 1
        derived_position = (seq - 1) % BATCH_SIZE + 1
        if batch is not None and batch != derived_batch:
            raise BusinessError(
                f'seq {seq} belongs to batch {derived_batch}, not {batch}',
                code='sequence_batch_mismatch')
        if position is not None and position != derived_position:
            raise BusinessError(
                f'seq {seq} is slot {derived_position} in its batch, not {position}',
                code='sequence_position_mismatch')
        values['batch_no'] = derived_batch
        values['position'] = derived_position
        return values
    if batch is None:
        raise BusinessError('A receipt needs seq or batch_no plus position',
                            code='missing_field')
    if position is None:
        position = 1
    values['position'] = position
    values['seq'] = (batch - 1) * BATCH_SIZE + position
    if values['seq'] > 1_000_000:
        raise BusinessError('Receipt serial exceeds the supported range',
                            code='invalid_field')
    return values


def values_for(conn, body):
    body = materialize(body)
    values = {
        'group': read(body, 'group', 'code'),
        'batch_no': _optional_int(body, 'batch_no', 1, 100000),
        'seq': _optional_int(body, 'seq', 1, 1_000_000),
        'position': _optional_int(body, 'position', 1, BATCH_SIZE),
        'family': read(body, 'family', 'code'),
        'trial': read(body, 'trial', 'code'),
        'clock': read(body, 'clock', 'int:0:1000000'),
        'delivered': read(body, 'delivered', 'flag', default=1),
        'disturbed': read(body, 'disturbed', 'flag', default=0),
    }
    resolve_numbering(values)
    require(conn, 'trial_cards', values['trial'], live=True)
    if values['disturbed'] > values['delivered']:
        raise BusinessError('Disturbed households cannot exceed delivered receipts',
                            code='impossible_count')
    return values


def current(conn, body, role):
    """Return the current receipt record, including explicit withdrawal state."""
    body = materialize(body)
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    body = materialize(body)
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM receipts_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO receipts_revisions(code, revision, actor_role, action, snapshot) "
        "VALUES (?,?,?,?,?)",
        (code, item['revision'], role, action, snapshot),
    )
    return item


def _assert_free(conn, values, exclude_code=None):
    code = values.get('code')
    if exclude_code is None and code is not None and pick(conn, TABLE, code):
        raise BusinessError('Existing receipt code has its own revision history',
                            code='duplicate_code')
    clash = conn.execute(
        'SELECT code FROM receipts WHERE group_code=? AND seq=? AND code<>?',
        (values['group'], values['seq'], exclude_code or ''),
    ).fetchone()
    if clash:
        raise BusinessError('Receipt serial is already used in this group',
                            code='duplicate_sequence')
    clash = conn.execute(
        'SELECT code FROM receipts WHERE group_code=? AND batch_no=? AND position=? '
        'AND code<>?',
        (values['group'], values['batch_no'], values['position'], exclude_code or ''),
    ).fetchone()
    if clash:
        raise BusinessError('Batch slot is already occupied',
                            code='duplicate_position')
    clash = conn.execute(
        'SELECT code FROM receipts WHERE group_code=? AND family=? AND code<>?',
        (values['group'], values['family'], exclude_code or ''),
    ).fetchone()
    if clash:
        raise BusinessError('Household already has a receipt in this group; '
                            'batches must not overlap', code='family_overlap')


def _insert(conn, code, values):
    conn.execute(
        'INSERT INTO receipts(code, group_code, batch_no, seq, position, family, '
        'trial, clock, delivered, disturbed) VALUES (?,?,?,?,?,?,?,?,?,?)',
        (code, values['group'], values['batch_no'], values['seq'], values['position'],
         values['family'], values['trial'], values['clock'],
         values['delivered'], values['disturbed']),
    )


def register(conn, body, role):
    # Validate the primary key first, mirroring the other modules so a malformed
    # code reports invalid_field even when the rest of the payload is noisy.
    code = read(body, 'code', 'code')
    raw = materialize(body)
    values = values_for(conn, raw)
    _assert_free(conn, {**values, 'code': code})
    _insert(conn, code, values)
    return remember(conn, code, role, 'registered')


def checked_revision(conn, body):
    raw = materialize(body)
    code = read(raw, 'code', 'code')
    previous = require(conn, TABLE, code, live=True)
    expected = read(raw, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record',
                            code='stale_revision')
    return previous


def revise(conn, body, role):
    raw = materialize(body)
    previous = checked_revision(conn, raw)
    values = values_for(conn, {**previous, **raw})
    old_values = {name: (previous['group_code'] if name == 'group' else previous[name])
                  for name in FIELDS}
    if all(old_values[name] == values[name] for name in FIELDS):
        return previous
    _assert_free(conn, {**values, 'code': previous['code']}, exclude_code=previous['code'])
    conn.execute(
        'UPDATE receipts SET group_code=?, batch_no=?, seq=?, position=?, family=?, '
        'trial=?, clock=?, delivered=?, disturbed=?, revision=revision+1 WHERE code=?',
        (values['group'], values['batch_no'], values['seq'], values['position'],
         values['family'], values['trial'], values['clock'],
         values['delivered'], values['disturbed'], previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    raw = materialize(body)
    previous = checked_revision(conn, raw)
    conn.execute('UPDATE receipts SET withdrawn=1, revision=revision+1 WHERE code=?',
                 (previous['code'],))
    return remember(conn, previous['code'], role, 'withdrawn')


_FILTER_POLICIES = {
    'group': 'code', 'batch_no': 'int:1:100000', 'seq': 'int:1:1000000',
    'position': 'int:1:10', 'family': 'code', 'trial': 'code',
    'clock': 'int:0:1000000', 'delivered': 'flag', 'disturbed': 'flag',
}
_COLUMNS = {'group': 'group_code'}


def browse(conn, body, role):
    raw = materialize(body)
    limit = read(raw, 'limit', 'int:1:100', default=30)
    cursor = read(raw, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    for key, policy in _FILTER_POLICIES.items():
        if key in raw and raw[key] is not None:
            column = _COLUMNS.get(key, key)
            where.append(f'{column}=?')
            values.append(read(raw, key, policy))
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM receipts WHERE {where_sql} ORDER BY code LIMIT ?',
                  (*values, limit + 1))
    return {'items': matches[:limit],
            'next': matches[limit - 1]['code'] if len(matches) > limit else None}


# ---------------------------------------------------------------------------
# Read-side reconciliation and bounded-memory disturbance aggregation
# ---------------------------------------------------------------------------


def _window_aggregate(conn, trial, group, lo, hi):
    where = ['withdrawn=0', 'clock BETWEEN ? AND ?']
    params = [lo, hi]
    if trial is not None:
        where.append('trial=?')
        params.append(trial)
    if group is not None:
        where.append('group_code=?')
        params.append(group)
    statement = f"""
        SELECT COUNT(*) AS slips,
               COUNT(DISTINCT family) AS households,
               COALESCE(SUM(delivered), 0) AS delivered_slips,
               COALESCE(SUM(disturbed), 0) AS disturbed_slips,
               COUNT(DISTINCT CASE WHEN delivered=1 THEN family END) AS delivered_households,
               COUNT(DISTINCT CASE WHEN disturbed=1 THEN family END) AS disturbed_households
        FROM receipts WHERE {' AND '.join(where)}
    """
    return dict(conn.execute(statement, params).fetchone())


def _batch_ledger(conn, trial, group):
    where = ['withdrawn=0']
    params = []
    if trial is not None:
        where.append('trial=?')
        params.append(trial)
    if group is not None:
        where.append('group_code=?')
        params.append(group)
    statement = f"""
        SELECT group_code AS group_code, batch_no,
               COUNT(*) AS slips,
               COUNT(DISTINCT family) AS families,
               COUNT(DISTINCT position) AS positions,
               MIN(seq) AS min_seq, MAX(seq) AS max_seq,
               COALESCE(SUM(delivered), 0) AS delivered,
               COALESCE(SUM(disturbed), 0) AS disturbed,
               COUNT(DISTINCT CASE WHEN disturbed=1 THEN family END) AS disturbed_families
        FROM receipts WHERE {' AND '.join(where)}
        GROUP BY group_code, batch_no
        ORDER BY group_code, batch_no
    """
    return rows(conn, statement, params)


def build_report(conn, body):
    """Aggregate signed receipts into reconciliation + original-threshold health."""
    raw = materialize(body)
    trial = read(raw, 'trial', 'code', default=None)
    group = read(raw, 'group', 'code', default=None)
    at = _optional_int(raw, 'at', 0, 1_000_000)
    window = _optional_int(raw, 'window_minutes', 1, 100_000) or WINDOW_MINUTES
    expected_batches = _optional_int(raw, 'expected_batches', 1, 100_000)
    if trial is not None:
        require(conn, 'trial_cards', trial)
    if at is None:
        probe_where = ['withdrawn=0']
        probe_params = []
        if trial is not None:
            probe_where.append('trial=?')
            probe_params.append(trial)
        if group is not None:
            probe_where.append('group_code=?')
            probe_params.append(group)
        at = conn.execute(
            f"SELECT COALESCE(MAX(clock), 0) AS m FROM receipts WHERE {' AND '.join(probe_where)}",
            probe_params,
        ).fetchone()['m']
    lo = max(0, at - window)

    agg = _window_aggregate(conn, trial, group, lo, at)
    delivered = agg['delivered_households']
    disturbed = agg['disturbed_households']
    rate = round(disturbed / delivered, 6) if delivered else 0.0
    fused = (delivered >= FUSE_MIN_DELIVERED
             and disturbed >= FUSE_MIN_DISTURBED
             and rate >= FUSE_RATE)

    ledger = _batch_ledger(conn, trial, group)
    batches = []
    present = {}
    groups = {}
    # A scoped group with no slips at all still has its planned batches absent;
    # seed it so the gap analysis reports every expected batch as missing.
    if group is not None and expected_batches is not None:
        present.setdefault(group, {})
        groups.setdefault(group, 0)
    for item in ledger:
        bno = item['batch_no']
        canonical_min = (bno - 1) * BATCH_SIZE + 1
        canonical_max = bno * BATCH_SIZE
        complete = (item['slips'] == BATCH_SIZE
                    and item['positions'] == BATCH_SIZE
                    and item['families'] == BATCH_SIZE
                    and item['min_seq'] == canonical_min
                    and item['max_seq'] == canonical_max)
        entry = {
            'group': item['group_code'],
            'batch_no': bno,
            'slips': item['slips'],
            'families': item['families'],
            'positions': item['positions'],
            'seq_range': [item['min_seq'], item['max_seq']],
            'delivered_households': item['delivered'],
            'disturbed_households': item['disturbed_families'],
            'complaints': item['disturbed'],
            'complete': complete,
        }
        batches.append(entry)
        present.setdefault(item['group_code'], {})[bno] = entry
        groups.setdefault(item['group_code'], 0)
        groups[item['group_code']] = max(groups[item['group_code']], bno)

    missing_batches = []
    incomplete_batches = []
    missing_slots = 0
    for group_code, by_batch in present.items():
        planned = expected_batches if expected_batches is not None else max(by_batch)
        for bno in range(1, planned + 1):
            entry = by_batch.get(bno)
            if entry is None:
                missing_batches.append({'group': group_code, 'batch_no': bno,
                                        'households': BATCH_SIZE})
                missing_slots += BATCH_SIZE
            elif not entry['complete']:
                incomplete_batches.append({'group': group_code, 'batch_no': bno,
                                           'slips': entry['slips']})
                missing_slots += BATCH_SIZE - entry['slips']

    reconciled = not missing_batches and not incomplete_batches
    declared_delivered = _optional_int(raw, 'declared_delivered', 0, 1_000_000)
    declared_disturbed = _optional_int(raw, 'declared_disturbed', 0, 1_000_000)
    matches = None
    mismatches = []
    if declared_delivered is not None and declared_delivered != delivered:
        mismatches.append({'field': 'delivered_households',
                           'declared': declared_delivered, 'actual': delivered})
    if declared_disturbed is not None and declared_disturbed != disturbed:
        mismatches.append({'field': 'disturbed_households',
                           'declared': declared_disturbed, 'actual': disturbed})
    if mismatches:
        matches = False
    elif declared_delivered is not None or declared_disturbed is not None:
        matches = True

    return {
        'status': 'fused' if fused else 'healthy',
        'fused': fused,
        'trial': trial,
        'group': group,
        'at': at,
        'window_minutes': window,
        'window': [lo, at],
        'batch_size': BATCH_SIZE,
        'thresholds': {'min_delivered': FUSE_MIN_DELIVERED,
                       'min_disturbed': FUSE_MIN_DISTURBED,
                       'min_rate': FUSE_RATE},
        'receipts': agg['slips'],
        'households': agg['households'],
        'delivered': delivered,
        'disturbed': disturbed,
        'delivered_households': delivered,
        'disturbed_households': disturbed,
        'delivered_slips': agg['delivered_slips'],
        'disturbed_slips': agg['disturbed_slips'],
        # Legacy trial-disturbance-status vocabulary for drop-in callers.
        'events': delivered,
        'rate': rate,
        'counters': [f"{b['group']}#B{b['batch_no']}" for b in batches],
        'batches': batches,
        'batch_count': len(batches),
        'groups': sorted(groups),
        'missing_batches': missing_batches,
        'incomplete_batches': incomplete_batches,
        'missing_households': missing_slots,
        'complete': reconciled,
        'reconciled': reconciled and matches is not False,
        'declared_matches': matches,
        'mismatches': mismatches,
    }


def evaluate(conn, body, role):
    """Receipt disturbance status and sheet reconciliation (read-only)."""
    return build_report(conn, body)


# Convenience alias for callers that name the reconciliation entry `reconcile`.
def reconcile(conn, body, role=None):
    return build_report(conn, body)


def reconciliation(conn, body, role):
    report = build_report(conn, body)
    return report


def disturbance_status(conn, body, role):
    """Lean interference check over signed receipts.

    All counting happens in one grouped SQL aggregate; the Python response is
    a handful of scalars so checking 2048 receipts stays far below 0.5 MiB of
    extra memory. The fuse rule is the original stop-trial threshold.
    """
    raw = materialize(body)
    trial = read(raw, 'trial', 'code', default=None)
    group = read(raw, 'group', 'code', default=None)
    at = _optional_int(raw, 'at', 0, 1_000_000)
    window = _optional_int(raw, 'window_minutes', 1, 100_000) or WINDOW_MINUTES
    if trial is not None:
        require(conn, 'trial_cards', trial)
    if at is None:
        probe = ['withdrawn=0']
        params = []
        if trial is not None:
            probe.append('trial=?')
            params.append(trial)
        if group is not None:
            probe.append('group_code=?')
            params.append(group)
        at = conn.execute(
            f"SELECT COALESCE(MAX(clock), 0) AS m FROM receipts WHERE {' AND '.join(probe)}",
            params,
        ).fetchone()['m']
    lo = max(0, at - window)
    agg = _window_aggregate(conn, trial, group, lo, at)
    delivered = agg['delivered_households']
    disturbed = agg['disturbed_households']
    rate = round(disturbed / delivered, 6) if delivered else 0.0
    fused = (delivered >= FUSE_MIN_DELIVERED
             and disturbed >= FUSE_MIN_DISTURBED
             and rate >= FUSE_RATE)
    return {
        'status': 'fused' if fused else 'healthy',
        'fused': fused,
        'trial': trial,
        'group': group,
        'at': at,
        'window_minutes': window,
        'receipts': agg['slips'],
        'households': agg['households'],
        # Same vocabulary as trial-disturbance-status for drop-in use.
        'events': delivered,
        'delivered': delivered,
        'delivered_count': delivered,
        'delivered_households': delivered,
        'disturbance': disturbed,
        'disturbed': disturbed,
        'disturbed_count': disturbed,
        'complaint_count': disturbed,
        'disturbed_households': disturbed,
        'rate': rate,
    }


def fused_for_trial(conn, trial, at):
    """Whether the original stop-trial threshold is crossed by signed receipts."""
    report = build_report(conn, {'trial': trial, 'at': at})
    return report['fused'], report


def receipt_fused(conn, trial, at, window=WINDOW_MINUTES):
    """Lean fuse probe used by the claim transaction (aggregate only)."""
    lo = max(0, at - window)
    agg = _window_aggregate(conn, trial, None, lo, at)
    delivered = agg['delivered_households']
    disturbed = agg['disturbed_households']
    rate = round(disturbed / delivered, 6) if delivered else 0.0
    return (delivered >= FUSE_MIN_DELIVERED
            and disturbed >= FUSE_MIN_DISTURBED
            and rate >= FUSE_RATE)


def dispatch_decision(conn, body, role):
    """Deadline decision when a batch of ten receipts is still missing.

    The confirmed ledger is always counted as-is (late arrivals later move the
    real numbers). The missing slots are bounded by the ten-household batch
    size: if even the worst case (every missing household disturbed) cannot
    cross the original fuse threshold, the variant experiment is safe;
    otherwise the conservative choice is the baseline reminder so enrollment
    is not missed while families are not exposed to an unverified experiment.
    """
    raw = materialize(body)
    workshop = read(raw, 'workshop', 'code', default=None)
    close = _optional_int(raw, 'close', 0, 1_000_000)
    at = _optional_int(raw, 'at', 0, 1_000_000)
    if workshop is not None:
        workshop_row = require(conn, 'workshops', workshop)
        close = workshop_row['close']
    report = build_report(conn, dict(raw))
    if at is None:
        at = report['at']

    minutes_left = None if close is None else max(0, close - at)
    missing = report['missing_households']
    confirmed_d = report['delivered_households']
    confirmed_x = report['disturbed_households']
    worst_d = confirmed_d + missing
    worst_x = confirmed_x + missing
    worst_rate = round(worst_x / worst_d, 6) if worst_d else 0.0
    worst_fused = (worst_d >= FUSE_MIN_DELIVERED
                   and worst_x >= FUSE_MIN_DISTURBED
                   and worst_rate >= FUSE_RATE)

    if close is not None and at >= close:
        status, decision, arm, reason = 'closed', 'stop', 'baseline', 'registration_closed'
    elif report['fused']:
        status, decision, arm, reason = 'fused', 'send_baseline', 'baseline', 'fused_threshold'
    elif report['complete']:
        status, decision, arm, reason = 'ready', 'send', 'variant', 'reconciled'
    elif not worst_fused:
        status, decision, arm, reason = 'partial', 'send', 'variant', 'bounded_healthy'
    else:
        status, decision, arm, reason = 'partial', 'send_baseline', 'baseline', 'missing_batch_risk'

    return {
        'status': status,
        'decision': decision,
        'recommended_arm': arm,
        'reason': reason,
        'at': at,
        'close': close,
        'minutes_left': minutes_left,
        'complete': report['complete'],
        'reconciled': report['reconciled'],
        'missing_batches': report['missing_batches'],
        'incomplete_batches': report['incomplete_batches'],
        'missing_households': missing,
        'confirmed': {'delivered_households': confirmed_d,
                      'disturbed_households': confirmed_x,
                      'rate': report['rate'],
                      'status': report['status']},
        'worst_case': {'delivered_households': worst_d,
                       'disturbed_households': worst_x,
                       'rate': worst_rate,
                       'status': 'fused' if worst_fused else 'healthy'},
        'thresholds': report['thresholds'],
        'report': report,
    }


def ingest_batch(conn, body, role):
    """Atomically ingest one full ten-household batch of signed receipts.

    Entries may be receipt objects (with optional code/seq/position/clock) or
    plain family codes. Server assigns the continuous serial coordinates when
    they are omitted. Optional ``declared_delivered``/``declared_disturbed``
    totals are reconciled against the slips before commit.
    """
    raw = materialize(body)
    group = read(raw, 'group', 'code')
    batch_no = read(raw, 'batch_no', 'int:1:100000')
    trial = read(raw, 'trial', 'code')
    default_clock = read(raw, 'clock', 'int:0:1000000')
    entries = raw.get('receipts')
    if entries is None:
        entries = raw.get('entries', raw.get('items'))
    if not isinstance(entries, list) or not entries:
        raise BusinessError('receipts must be a non-empty list', code='invalid_field')
    if len(entries) != BATCH_SIZE:
        raise BusinessError(
            f'Each batch must contain exactly {BATCH_SIZE} households, got {len(entries)}',
            code='batch_size_mismatch')
    require(conn, 'trial_cards', trial, live=True)

    created = []
    seen_families = set()
    declared_d = declared_x = 0
    for index, entry in enumerate(entries, start=1):
        if isinstance(entry, str):
            entry = {'family': entry}
        if not isinstance(entry, Mapping):
            raise BusinessError('Each receipt entry must be an object or family code',
                                code='invalid_field')
        entry = dict(entry)
        family = read(entry, 'family', 'code')
        if family in seen_families:
            raise BusinessError('Household repeated inside one batch',
                                code='family_overlap')
        seen_families.add(family)
        position = read(entry, 'position', 'int:1:10', default=index)
        seq = read(entry, 'seq', 'int:1:1000000', default=(batch_no - 1) * BATCH_SIZE + position)
        clock = read(entry, 'clock', 'int:0:1000000', default=default_clock)
        delivered = read(entry, 'delivered', 'flag', default=1)
        disturbed = read(entry, 'disturbed', 'flag', default=0)
        if disturbed > delivered:
            raise BusinessError('Disturbed households cannot exceed delivered receipts',
                                code='impossible_count')
        code = entry.get('code')
        if code is None:
            code = 'RC-' + sha256(
                f'{group}:{batch_no}:{position}:{family}'.encode()).hexdigest()[:24]
        else:
            code = read({'code': code}, 'code', 'code')
        values = {'group': group, 'batch_no': batch_no, 'seq': seq,
                  'position': position, 'family': family, 'trial': trial,
                  'clock': clock, 'delivered': delivered, 'disturbed': disturbed}
        resolve_numbering(values)
        _assert_free(conn, {**values, 'code': code})
        _insert(conn, code, values)
        remember(conn, code, role, 'registered')
        created.append({'code': code, 'family': family, 'seq': values['seq'],
                        'batch_no': values['batch_no'], 'position': values['position'],
                        'delivered': delivered, 'disturbed': disturbed})
        declared_d += delivered
        declared_x += disturbed

    declared_delivered = _optional_int(raw, 'declared_delivered', 0, 1_000_000)
    declared_disturbed = _optional_int(raw, 'declared_disturbed', 0, 1_000_000)
    if declared_delivered is not None and declared_delivered != declared_d:
        raise BusinessError(
            f'Signed sheet delivered total {declared_delivered} does not match '
            f'receipts {declared_d}', code='reconciliation_mismatch')
    if declared_disturbed is not None and declared_disturbed != declared_x:
        raise BusinessError(
            f'Signed sheet disturbance total {declared_disturbed} does not match '
            f'receipts {declared_x}', code='reconciliation_mismatch')

    report = build_report(conn, {'group': group, 'trial': trial,
                                  'at': default_clock,
                                  'expected_batches': raw.get('expected_batches')})
    return {'status': 'batch_ingested', 'group': group, 'batch_no': batch_no,
            'receipts': created, 'count': len(created),
            'delivered_households': declared_d, 'disturbed_households': declared_x,
            'report': report}
