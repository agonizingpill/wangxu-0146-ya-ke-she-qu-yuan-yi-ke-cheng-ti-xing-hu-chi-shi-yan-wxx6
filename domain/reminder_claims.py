"""事务内认领家庭轮次并返回唯一试验提醒，已发后只看回执，熔断或改班时退回基线或不发送。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('family_round', 'contact', 'campaign', 'assigned_arm', 'trial_seen', 'workshop_seen', 'issued_at')
TABLE = 'reminder_claims'


def values_for(conn, body):
    values = {
        'family_round': read(body, 'family_round', 'code'),
        'contact': read(body, 'contact', 'code'),
        'campaign': read(body, 'campaign', 'code'),
        'assigned_arm': read(body, 'assigned_arm', 'choice:variant:baseline'),
        'trial_seen': read(body, 'trial_seen', 'int:1:1000000'),
        'workshop_seen': read(body, 'workshop_seen', 'int:1:1000000'),
        'issued_at': read(body, 'issued_at', 'int:0:1000000'),
    }
    require(conn, 'contact_rounds', values['contact'], live=True)
    require(conn, 'trial_cards', values['campaign'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM reminder_claims_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO reminder_claims_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
        (code, item['revision'], role, action, snapshot),
    )
    return item


def register(conn, body, role):
    code = read(body, 'code', 'code')
    expect(body, ('code', *FIELDS))
    if pick(conn, TABLE, code):
        raise BusinessError('Existing code has its own revision history', code='duplicate_code')
    values = values_for(conn, body)
    conn.execute(
        'INSERT INTO reminder_claims(code, family_round, contact, campaign, assigned_arm, trial_seen, workshop_seen, issued_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (code, *(values[name] for name in FIELDS)),
    )
    return remember(conn, code, role, 'registered')


def checked_revision(conn, body):
    code = read(body, 'code', 'code')
    previous = require(conn, TABLE, code, live=True)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    return previous


def revise(conn, body, role):
    expect(body, ('code', 'if_revision', *FIELDS))
    previous = checked_revision(conn, body)
    values = values_for(conn, {**previous, **body})
    if all(previous[name] == values[name] for name in FIELDS):
        return previous
    conn.execute(
        'UPDATE reminder_claims SET family_round=?, contact=?, campaign=?, assigned_arm=?, trial_seen=?, workshop_seen=?, issued_at=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE reminder_claims SET withdrawn=1, revision=revision+1 WHERE code=?',
        (previous['code'],),
    )
    return remember(conn, previous['code'], role, 'withdrawn')


def browse(conn, body, role):
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    for column in FIELDS:
        if column in body:
            where.append(column + '=?')
            values.append(values_for_filter(column, body))
    expect(body, ('limit', 'after', *FIELDS))
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM reminder_claims WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'family_round': 'code', 'contact': 'code', 'campaign': 'code', 'assigned_arm': 'choice:variant:baseline', 'trial_seen': 'int:1:1000000', 'workshop_seen': 'int:1:1000000', 'issued_at': 'int:0:1000000'}
    return read(body, column, policies[column])


from hashlib import sha256


def evaluate(conn, body, role):
    from domain import trial_cards,complaint_counts,workshops,contact_rounds,receipts
    contact = read(body,'contact','code'); at = read(body,'at','int:0:1000000')
    scope = contact_rounds.evaluate(conn,{'code':contact,'at':at},role)
    if scope['status']!='eligible':
        return {'status':'silence','reason':scope['status']}
    family_round = sha256(f"{scope['family']}:{scope['round']}".encode()).hexdigest()[:28]
    claim = conn.execute('SELECT * FROM reminder_claims WHERE family_round=?', (family_round,)).fetchone()
    if claim is not None:
        trial = require(conn,'trial_cards',claim['campaign'])
        budget = workshops.evaluate(conn,{'code':trial['workshop'],'at':at},role)
        health = complaint_counts.evaluate(conn,{'trial':trial['code'],'at':at},role)
        stopped = health['status']=='fused' or receipts.receipt_fused(conn, trial['code'], at)
        if trial['withdrawn'] or claim['withdrawn'] or trial['enabled_until']<=at or budget['status']!='open' or (trial['revision'],budget['workshop_revision']) != (claim['trial_seen'],claim['workshop_seen']):
            return {'status':'silence','reason':'updated_capacity'}
        return {'status':'already_claimed','claim':claim['code'],'arm':'baseline' if stopped else claim['assigned_arm']}
    result = trial_cards.evaluate(conn,{'contact':contact,'at':at,'layer':read(body,'layer','code')},role)
    if result['status']!='trial_selected':
        return {'status':'silence','reason':result['reason']}
    trial = require(conn,'trial_cards',result['trial'])
    health = complaint_counts.evaluate(conn,{'trial':trial['code'],'at':at},role)
    stopped = health['status']=='fused' or receipts.receipt_fused(conn, trial['code'], at)
    arm = 'baseline' if stopped else result['arm']
    register(conn,{'code':'C-'+family_round,'family_round':family_round,'contact':contact,'campaign':trial['code'],
                   'assigned_arm':arm,'trial_seen':result['trial_revision'],'workshop_seen':result['workshop_revision'],'issued_at':at},role)
    return {'status':'claimed','claim':'C-'+family_round,'arm':arm,'message':trial[arm]}
