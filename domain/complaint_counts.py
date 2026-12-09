"""按来源最近窗口去重干扰日志，超过干扰率和绝对计数则停实验。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('trial', 'source', 'clock', 'delivered', 'duplicate_reports', 'blocks')
TABLE = 'complaint_counts'


def values_for(conn, body):
    values = {
        'trial': read(body, 'trial', 'code'),
        'source': read(body, 'source', 'code'),
        'clock': read(body, 'clock', 'int:0:1000000'),
        'delivered': read(body, 'delivered', 'int:1:1000000'),
        'duplicate_reports': read(body, 'duplicate_reports', 'int:0:1000000'),
        'blocks': read(body, 'blocks', 'int:0:1000000'),
    }
    require(conn, 'trial_cards', values['trial'], live=True)
    if values['duplicate_reports']+values['blocks']>values['delivered']:
        raise BusinessError('Distinct disturbance reports exceed deliveries',code='impossible_count')
    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM complaint_counts_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO complaint_counts_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO complaint_counts(code, trial, source, clock, delivered, duplicate_reports, blocks) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE complaint_counts SET trial=?, source=?, clock=?, delivered=?, duplicate_reports=?, blocks=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE complaint_counts SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM complaint_counts WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'trial': 'code', 'source': 'code', 'clock': 'int:0:1000000', 'delivered': 'int:1:1000000', 'duplicate_reports': 'int:0:1000000', 'blocks': 'int:0:1000000'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    trial = read(body,'trial','code')
    require(conn,'trial_cards',trial)
    at = read(body,'at','int:0:1000000')
    latest = {}
    for event in rows(conn,"""SELECT * FROM complaint_counts WHERE trial=? AND withdrawn=0
                  AND clock BETWEEN ? AND ? ORDER BY clock DESC,code""",(trial,max(0,at-90),at)):
        latest.setdefault(event['source'],event)
    total = sum(row['delivered'] for row in latest.values())
    disturbed = sum(row['duplicate_reports']+row['blocks'] for row in latest.values())
    score = disturbed/total if total else 0.0
    return {'status':'fused' if total>=15 and disturbed>=5 and score>=0.2 else 'healthy',
            'events':total,'disturbance':disturbed,'rate':round(score,6),
            'counters':[row['code'] for row in latest.values()]}
