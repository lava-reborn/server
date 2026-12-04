"""One-time proportional preservation for corrected durability blueprints.

Run through accounts.run_once before loading ground items or accepting clients.
Ordinary type IDs alone are migrated; private training templates/checkpoints keep
their frozen durability. No prices, identities, ammunition or ownership change.
"""
import json
from pathlib import Path


MIGRATION = 'weapon-durability-effects-2026-12-02'


def factory_changes():
    """Derive old/new factories from historical data and declared craft effects."""
    import craft
    import items

    corrections = json.loads((Path(craft.DATA) / 'weaponcraft_corrections.json').read_text(encoding='utf-8'))
    changes = {}
    for key, correction in corrections['items'].items():
        if correction.get('durability_migration') != MIGRATION:
            continue
        if 'max_break_abs' not in correction.get('from_effect', ()):
            raise ValueError('Durability migration requires a max_break_abs effect: %s' % key)
        source = int(key)
        mod = craft.mod_of(source)
        if mod is None or 'wear' not in craft.EFFECTS[mod[1]]:
            raise ValueError('Durability migration requires a declared wear effect: %s' % source)
        old = items.wiki().get(source, {}).get('max_break_abs')
        new = items.params_of(source).get('max_break_abs')
        expected = int(items.params_of(mod[0])['max_break_abs'] * craft.EFFECTS[mod[1]]['wear'])
        if type(old) is not int or type(new) is not int or old <= 0 or new < old or new != expected:
            raise ValueError('Invalid durability factory correction: %s' % source)
        if new > old:
            changes[source] = old, new
    if not changes:
        raise ValueError('Missing versioned durability migration declarations')
    return changes


def ceil_ratio(value, numerator, denominator):
    """Scale a nonnegative integer upward, without floating-point rounding."""
    return (value * numerator + denominator - 1) // denominator


def proportional_state(brk, ceiling, old_factory, new_factory):
    """Keep factory share and repair quality; never revive a broken instance.

    Round toward the owner: a factory share and then its current quality must
    not decrease. Quantisation adds less than two new durability points once,
    rather than reducing a resale quote at an integer currency boundary.
    """
    if (any(type(value) is not int for value in (brk, ceiling, old_factory, new_factory))
            or not 0 <= brk <= ceiling <= old_factory or old_factory <= 0
            or new_factory < old_factory):
        raise ValueError('Invalid pre-migration durability state')
    if ceiling == 0:
        return 0, 0
    new_ceiling = ceil_ratio(ceiling, new_factory, old_factory)
    new_brk = ceil_ratio(brk, new_ceiling, ceiling)
    return new_brk, new_ceiling


def _scaled(record, changes, context):
    source = record.get('type_id')
    if type(source) is not int:
        if (isinstance(source, (int, float)) and source in changes
                or isinstance(source, str) and source.isdigit() and int(source) in changes):
            raise ValueError('Invalid affected item type in %s' % context)
        return None
    if source not in changes:
        return None
    try:
        return proportional_state(record['brk'], record['max_break_cur'], *changes[source])
    except (KeyError, ValueError) as exc:
        raise ValueError('Cannot preserve durability in %s (type %s)' % (context, source)) from exc


def _snapshots(raw, context):
    try:
        value = json.loads(raw)
    except (ValueError, TypeError):
        raise ValueError('Malformed attachment JSON in %s' % context)
    if isinstance(value, dict):
        return value, (value,)
    if isinstance(value, list):
        return value, value
    raise ValueError('Unsupported attachment shape in %s' % context)


BATCH_SIZE = 500


def _pages(db, query, key, args=()):
    """Bound memory by immutable primary key; the caller owns one transaction."""
    last = None
    while True:
        after = '' if last is None else ' AND ' + key + '>?'
        params = tuple(args) + (() if last is None else (last,)) + (BATCH_SIZE,)
        rows = db.execute(query + after + ' ORDER BY ' + key + ' LIMIT ?', params).fetchall()
        if not rows:
            return
        last = rows[-1][key]
        yield rows


def migrate(db):
    """Update all persistent ordinary instances in the caller's transaction.

    accounts.run_once atomically commits these writes with MIGRATION. A bad
    affected instance or malformed attachment aborts the whole migration,
    with its storage identifier reported. Private profile JSON is untouched.
    """
    changes = factory_changes()
    if not changes:
        return
    marks = ','.join('?' for _source in changes)
    for page in _pages(db, 'SELECT uniq,type_id,brk,max_break_cur FROM items'
                       ' WHERE type_id IN (' + marks + ')', 'uniq', tuple(changes)):
        updates = []
        for row in page:
            brk, ceiling = _scaled(dict(row), changes, 'item %s' % row['uniq'])
            updates.append((brk, ceiling, row['uniq']))
        db.executemany('UPDATE items SET brk=?,max_break_cur=? WHERE uniq=?', updates)
    for table, column in (('mail', 'items_json'), ('auction_lots', 'item_json')):
        if table == 'auction_lots':
            pages = _pages(db, 'SELECT id,type_id,item_json FROM auction_lots'
                           ' WHERE type_id IN (' + marks + ')', 'id', tuple(changes))
        else:
            pages = _pages(db, "SELECT id,items_json FROM mail WHERE items_json <> '[]'", 'id')
        for page in pages:
            updates = []
            for row in page:
                context = '%s %s' % (table, row['id'])
                value, records = _snapshots(row[column], context)
                if table == 'auction_lots' and (not isinstance(value, dict)
                        or value.get('type_id') != row['type_id']):
                    raise ValueError('Invalid affected auction snapshot: %s' % context)
                changed = False
                for record in records:
                    if not isinstance(record, dict):
                        continue
                    state = _scaled(record, changes, context)
                    if state is not None:
                        record['brk'], record['max_break_cur'] = state
                        changed = True
                if changed:
                    updates.append((json.dumps(value, ensure_ascii=False, separators=(',', ':')), row['id']))
            if updates:
                db.executemany('UPDATE ' + table + ' SET ' + column + '=? WHERE id=?', updates)
