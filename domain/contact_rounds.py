"""根据同意和冷却窗口派发，轮内匿名家庭是唯一干扰单元。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('family', 'consent', 'round_key', 'preferred', 'last_reminder_at', 'quiet_minutes', 'channel')
TABLE = 'contact_rounds'


def values_for(conn, body):
    values = {
        'family': read(body, 'family', 'code'),
        'consent': read(body, 'consent', 'flag'),
        'round_key': read(body, 'round_key', 'code'),
        'preferred': read(body, 'preferred', 'choice:seedlings:planters:journal'),
        'last_reminder_at': read(body, 'last_reminder_at', 'int:0:1000000'),
        'quiet_minutes': read(body, 'quiet_minutes', 'int:0:1000000'),
        'channel': read(body, 'channel', 'choice:text:notice-board'),
    }

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM contact_rounds_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO contact_rounds_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO contact_rounds(code, family, consent, round_key, preferred, last_reminder_at, quiet_minutes, channel) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE contact_rounds SET family=?, consent=?, round_key=?, preferred=?, last_reminder_at=?, quiet_minutes=?, channel=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE contact_rounds SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM contact_rounds WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'family': 'code', 'consent': 'flag', 'round_key': 'code', 'preferred': 'choice:seedlings:planters:journal', 'last_reminder_at': 'int:0:1000000', 'quiet_minutes': 'int:0:1000000', 'channel': 'choice:text:notice-board'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    contact = require(conn,TABLE,read(body,'code','code'))
    now = read(body,'at','int:0:1000000')
    if not contact['consent'] or contact['withdrawn']:
        return {'status':'no_contact'}
    if now<contact['last_reminder_at']+contact['quiet_minutes']:
        return {'status':'quiet','next':contact['last_reminder_at']+contact['quiet_minutes']}
    return {'status':'eligible','family':contact['family'],'round':contact['round_key'],
            'preferred':contact['preferred'],'contact_revision':contact['revision']}
