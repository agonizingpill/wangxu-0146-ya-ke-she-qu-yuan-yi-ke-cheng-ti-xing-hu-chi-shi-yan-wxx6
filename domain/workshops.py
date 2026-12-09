"""从保留给候补组的空位计算可提醒席位。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('topic', 'start', 'close', 'places', 'enrolled', 'waitlisted', 'room')
TABLE = 'workshops'


def values_for(conn, body):
    values = {
        'topic': read(body, 'topic', 'choice:seedlings:planters:journal'),
        'start': read(body, 'start', 'int:0:1000000'),
        'close': read(body, 'close', 'int:0:1000000'),
        'places': read(body, 'places', 'int:1:1000'),
        'enrolled': read(body, 'enrolled', 'int:0:1000'),
        'waitlisted': read(body, 'waitlisted', 'int:0:1000'),
        'room': read(body, 'room', 'text'),
    }
    if values['close']>=values['start'] or values['enrolled']>values['places']:
        raise BusinessError('Workshop cutoff or seating is inconsistent')
    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM workshops_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO workshops_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO workshops(code, topic, start, close, places, enrolled, waitlisted, room) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE workshops SET topic=?, start=?, close=?, places=?, enrolled=?, waitlisted=?, room=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE workshops SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM workshops WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'topic': 'choice:seedlings:planters:journal', 'start': 'int:0:1000000', 'close': 'int:0:1000000', 'places': 'int:1:1000', 'enrolled': 'int:0:1000', 'waitlisted': 'int:0:1000', 'room': 'text'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    cls = require(conn,TABLE,read(body,'code','code'))
    now = read(body,'at','int:0:1000000')
    remaining = max(0,cls['places']-cls['enrolled']-cls['waitlisted'])
    if cls['withdrawn'] or now>=cls['close']:
        return {'status':'registration_closed','seats':0}
    return {'status':'open' if remaining else 'waitlist_only','seats':remaining,
            'workshop_revision':cls['revision'],'topic':cls['topic']}
