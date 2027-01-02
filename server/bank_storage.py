"""Atomic heap consolidation and bank transfers; buffs heap only in the bank."""
from collections import namedtuple

import items
import storage

# SQL count is INTEGER on both backends; this is a storage bound, not a stack rule.
MAX_COUNT = 2_147_483_647
MAX_NEW_STACKS = 512
STATE = ('brk', 'max_break_cur', 'ammo_count', 'ammo_type', 'cur_mode', 'use_count')
TransferResult = namedtuple('TransferResult', 'changes bank_weight')


class Refused(ValueError):
    pass


def key(row):
    if not items.heapable(row['type_id']):
        if row['root'] != items.HEAL:
            return None
        import effects  # late: effects imports inventory's catalogue
        if effects.definition(row['type_id']) is None:
            return None
    return (row['type_id'], row['root']) + tuple(row[f] for f in STATE)


def _read_rows(store, char_id, slot=None, *, type_ids=None, lock=False):
    sql = 'SELECT * FROM items WHERE char_id = ?'
    args = [char_id]
    if slot is not None:
        sql += ' AND slot = ?'
        args.append(slot)
    if type_ids is not None:
        type_ids = tuple(sorted(set(type_ids)))
        if not type_ids:
            return []
        sql += ' AND type_id IN (%s)' % ', '.join('?' for _ in type_ids)
        args.extend(type_ids)
    sql += ' ORDER BY uniq'
    if lock and storage.using_postgres(store.db):
        sql += ' FOR UPDATE'
    return [dict(row) for row in store.db.execute(sql, args).fetchall()]


def _locked_rows(store, char_id, slot=None, *, type_ids=None):
    """Reserve existing item rows as well as their owner on PostgreSQL.

    SQLite already reserves its writer in storage.atomic. The fixed id
    order also keeps concurrent bank operations' row-lock order consistent.
    """
    return _read_rows(store, char_id, slot, type_ids=type_ids, lock=True)


def _has_mergeable(rows, limit, locked):
    """True when at least one pair of compatible rows can be merged."""
    groups = {}
    for row in rows:
        if row['uniq'] in locked or not 1 <= row['count'] <= limit:
            continue
        group = key(row)
        if group is None:
            continue
        previous = groups.get(group)
        if previous is not None and previous + row['count'] <= limit:
            return True
        groups[group] = row['count']
    return False


def consolidate(store, char_id, slot, *, type_ids=None, limit=MAX_COUNT, locked=()):
    """Merge whole compatible rows and return the surviving selected rows.

    The bank keeps its existing integer limit. A typed login caller may use
    the bag's catalogue cap; oversized legacy rows remain untouched.
    """
    if not 1 <= limit <= MAX_COUNT:
        raise ValueError('Invalid heap limit')
    # The unlocked and locked reads must see the same filter, even for an iterator.
    if type_ids is not None:
        type_ids = tuple(type_ids)
    # Avoid locking the character and every item row FOR UPDATE when an
    # unlocked snapshot already has no compatible stacks to merge.
    if not getattr(store.db, '_atomic_depth', 0):
        rows = _read_rows(store, char_id, slot, type_ids=type_ids, lock=False)
        if rows and not _has_mergeable(rows, limit, locked):
            return rows
    with storage.atomic(store.db):
        if not store.lock_quest_character(char_id):
            raise Refused('Персонаж не найден')
        groups, totals, donors = {}, {}, []
        rows = _locked_rows(store, char_id, slot, type_ids=type_ids)
        for row in rows:
            if row['uniq'] in locked or not 1 <= row['count'] <= limit:
                continue
            group = key(row)
            if group is None:
                continue
            previous = groups.get(group)
            if previous is not None and previous['count'] + row['count'] <= limit:
                previous['count'] += row['count']
                totals[previous['uniq']] = previous['count']
                donors.append(row['uniq'])
            else:
                groups[group] = row
        # Write each surviving stack once, rather than once for every donor.
        for uniq, count in totals.items():
            store.update_item(uniq, count=count)
        # All donors are already locked. Delete in bounded batches instead of
        # a database round trip for every legacy row; keep the same atomic unit.
        for offset in range(0, len(donors), 200):
            batch = donors[offset:offset + 200]
            marks = ','.join('?' for _ in batch)
            deleted = store.db.execute('DELETE FROM items WHERE char_id=? AND slot=? AND uniq IN ('+marks+')',
                                      (char_id, slot, *batch)).rowcount
            if deleted != len(batch):
                raise Refused('Содержимое хранилища изменилось')
    if not donors:
        return rows
    removed = set(donors)
    return [row for row in rows if row['uniq'] not in removed]


def _update(store, changes, row, **fields):
    store.update_item(row['uniq'], **fields)
    old = changes.get(row['uniq'], (row, None))[0]
    changes[row['uniq']] = (old, dict(row, **fields))


def transfer(inv, text, count, expected, putting, *, grouped=False):
    """Return committed changes and bank grams from one locked item snapshot.

    Only touched rows are copied. No second full read or persistent weight
    cache is needed: a transfer changes bank weight by its checked weight.
    """
    import inventory
    source_slot, dest_slot = ((inventory.BAG, inventory.BANK) if putting
                              else (inventory.BANK, inventory.BAG))
    store = inv.store
    with storage.atomic(store.db):
        if not store.lock_quest_character(inv.char_id):
            raise Refused('Персонаж не найден')
        parsed = inventory.parse_oid(text)
        if parsed is None:
            raise Refused('Предмет уже перемещён или недоступен')
        rows = _locked_rows(store, inv.char_id)
        row = None
        unit_weights = {}  # Static units only, discarded with this locked transfer.
        bank_weight, carry_weight = 0, 0
        for candidate in rows:
            if candidate['uniq'] == parsed[0]:
                row = candidate
            grams = inventory.weight_of(candidate, unit_weights=unit_weights)
            if candidate['slot'] == inventory.BANK:
                bank_weight += grams
            else:
                carry_weight += grams
        if (row is None or (row['type_id'], row['root']) != parsed[1:]
                or row['slot'] != source_slot or row['uniq'] in inv.locked):
            raise Refused('Предмет уже перемещён или недоступен')
        import new_year
        if putting and row['type_id'] == new_year.YAGA_KEY:
            raise Refused('Ключи от сундуков Бабы Яги хранятся в рюкзаке')
        if putting and row['type_id'] in new_year.DELIVERY_ITEMS:
            raise Refused('Предмет задания нужно оставить в рюкзаке')
        if putting and row['type_id'] == new_year.BANANA:
            raise Refused('Квестовый банан нельзя положить в банк')
        if putting and row['type_id'] == new_year.DAILY_GIFT:
            raise Refused('Новогодний подарок нельзя положить в банк')
        import prison_armbands
        if row['type_id'] == prison_armbands.TYPE:
            raise Refused('Тюремные повязки нельзя хранить в банке')
        group = key(row)
        sources = [row]
        if grouped:
            # One displayed card can represent multiple real IDs. Keep
            # charged kits separate in storage, including partially used ones.
            if row['root'] != items.HEAL and group is None:
                raise Refused('Этот предмет нельзя разделить')
            if inventory._bank_quest_type(row['type_id']):
                raise Refused('Этот предмет нельзя объединить')
            sources.extend(r for r in rows if r['slot'] == source_slot
                           and r['uniq'] != row['uniq'] and r['type_id'] == row['type_id']
                           and r['root'] == row['root']
                           and all(r[k] == row[k] for k in STATE))
        if sum(r['count'] for r in sources) != expected or not 1 <= count <= expected:
            raise Refused('Количество изменилось; откройте выбор заново')
        take = []
        left = count
        for src in sources:
            if src['uniq'] in inv.locked or src['count'] < 1:
                raise Refused('Предмет уже перемещён или недоступен')
            if group is None and src['count'] != 1:
                raise Refused('Этот предмет нельзя разделить')
            n = min(left, src['count'])
            take.append((src, n))
            left -= n
            if not left:
                break
        weight = inventory.weight_of(dict(row, count=count), unit_weights=unit_weights)
        if putting:
            if bank_weight + weight > inv.bank_max():
                raise Refused('Недостаточно места в хранилище')
        elif carry_weight + weight > inv.carry_limit():
            raise Refused('Превышен переносимый вес')
        changes = {}
        if group is None:
            for src, _ in take:
                _update(store, changes, src, slot=dest_slot)
        else:
            limit = MAX_COUNT if putting else int(items.params_of(row['type_id'])['max_count'])
            remaining = count
            for dest in rows:
                if (dest['slot'] == dest_slot and dest['uniq'] not in inv.locked
                        and key(dest) == group and dest['count'] < limit):
                    n = min(remaining, limit - dest['count'])
                    _update(store, changes, dest, count=dest['count'] + n)
                    remaining -= n
                    if not remaining:
                        break
            fields = {f: row[f] for f in STATE}
            if (remaining + limit - 1) // limit > MAX_NEW_STACKS:
                raise Refused('Выберите меньшую часть стопки')
            reused = False
            while remaining:
                n = min(remaining, limit)
                if take[0][1] == row['count'] and not reused:
                    _update(store, changes, row, slot=dest_slot, count=n)
                    reused = True
                else:
                    created = store.create_item(inv.char_id, row['type_id'], row['root'],
                                                slot=dest_slot, count=n, **fields)
                    changes[created['uniq']] = (None, created)
                remaining -= n
            for src, amount in take:
                if reused and src is row:
                    continue
                if amount == src['count']:
                    store.delete_item(src['uniq'])
                    changes[src['uniq']] = (src, None)
                else:
                    _update(store, changes, src, count=src['count'] - amount)
        result = TransferResult([changes[u] for u in sorted(changes)],
                                bank_weight + weight if putting else bank_weight - weight)
    return result
