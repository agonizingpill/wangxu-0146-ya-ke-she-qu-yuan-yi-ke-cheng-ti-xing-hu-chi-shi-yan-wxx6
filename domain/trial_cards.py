"""选出同层当前有效且符合兴趣和容量的唯一实验，稳定散列给出变体。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('layer', 'topic', 'workshop', 'priority', 'variant', 'baseline', 'enabled_until', 'variant_bp', 'salt')
TABLE = 'trial_cards'


def values_for(conn, body):
    values = {
        'layer': read(body, 'layer', 'code'),
        'topic': read(body, 'topic', 'choice:seedlings:planters:journal'),
        'workshop': read(body, 'workshop', 'code'),
        'priority': read(body, 'priority', 'int:0:100'),
        'variant': read(body, 'variant', 'text'),
        'baseline': read(body, 'baseline', 'text'),
        'enabled_until': read(body, 'enabled_until', 'int:1:1000000'),
        'variant_bp': read(body, 'variant_bp', 'int:0:10000'),
        'salt': read(body, 'salt', 'code'),
    }
    require(conn, 'workshops', values['workshop'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM trial_cards_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO trial_cards_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO trial_cards(code, layer, topic, workshop, priority, variant, baseline, enabled_until, variant_bp, salt) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE trial_cards SET layer=?, topic=?, workshop=?, priority=?, variant=?, baseline=?, enabled_until=?, variant_bp=?, salt=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE trial_cards SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM trial_cards WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'layer': 'code', 'topic': 'choice:seedlings:planters:journal', 'workshop': 'code', 'priority': 'int:0:100', 'variant': 'text', 'baseline': 'text', 'enabled_until': 'int:1:1000000', 'variant_bp': 'int:0:10000', 'salt': 'code'}
    return read(body, column, policies[column])


from hashlib import blake2b


def evaluate(conn, body, role):
    from domain import contact_rounds,workshops
    scope = contact_rounds.evaluate(conn,{'code':read(body,'contact','code'),'at':read(body,'at','int:0:1000000')},role)
    at = read(body,'at','int:0:1000000')
    if scope['status']!='eligible':
        return {'status':'no_trial','reason':scope['status']}
    trials = rows(conn,"""SELECT * FROM trial_cards WHERE layer=? AND topic=? AND withdrawn=0
        AND enabled_until>? ORDER BY priority,code""",(read(body,'layer','code'),scope['preferred'],at))
    options = []
    for trial in trials:
        budget = workshops.evaluate(conn,{'code':trial['workshop'],'at':at},role)
        if budget['status']=='open':
            options.append((trial,budget))
    if not options:
        return {'status':'no_trial','reason':'no_capacity'}
    trial,budget = options[0]
    payload = f"{trial['salt']}:{scope['family']}:{scope['round']}".encode()
    bucket = int.from_bytes(blake2b(payload,digest_size=8).digest(),'big') % 10000
    arm = 'variant' if bucket<trial['variant_bp'] else 'baseline'
    return {'status':'trial_selected','trial':trial['code'],'arm':arm,'message':trial[arm],
            'excluded':[row['code'] for row,_ in options[1:]],'bucket':bucket,
            'trial_revision':trial['revision'],'workshop_revision':budget['workshop_revision']}
