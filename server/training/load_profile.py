"""Synthetic contents for fresh SQLite load-test characters only."""
from functools import lru_cache
import time

import inventory
import items
import new_year
import storage

BANK_ITEMS = 600
BAG_ITEMS = 120
TROPHIES = 300


def drop_pack(rc, enemy, tag):
    """Local load mode only. Private bot serials are reused on respawn."""
    import accounts
    import combat
    db = rc.store.db
    if not isinstance(db, storage.SqliteDB) or enemy.peer != 'local-test-bot':
        return
    cell = enemy.live_cell()
    pack = enemy.inv.rows(slots=(inventory.BAG,))
    if not pack:
        return
    fields = ('type_id', 'root') + accounts.ITEM_FIELDS
    columns = ','.join(fields)
    values = '(' + ','.join('?' for _ in fields) + ')'
    rows = []
    with storage.atomic(db):
        # Bound variables even on SQLite builds limited to 999 parameters.
        for offset in range(0, len(pack), 64):
            part = pack[offset:offset+64]
            args = [combat.LOOT_OWNER if k == 'char_id' else r[k] for r in part for k in fields]
            inserts = ','.join([values] * len(part))
            rows.extend(dict(r) for r in db.execute(
                f'INSERT INTO items ({columns}) VALUES {inserts} RETURNING uniq', args))
        deadline = time.time() + combat.LOOT_LIFETIME
        until = {r['uniq']: deadline for r in rows}
        rc.store.lay_down(until, rc.place, cell, drop_reason=tag)
    try:
        rc.add_to_bag(cell, rows, until)
    except Exception:
        # Persistence precedes publication. Undo only this death's fresh
        # serials, even when publication stopped halfway through a shared bag.
        _expire_pack_rows(rc, ((uid, cell) for uid in until))
        raise


def clear_packs(rc, tag):
    """Expire only this match's still-unclaimed loot, including mixed bags."""
    if not isinstance(rc.store.db, storage.SqliteDB):
        return
    _expire_pack_rows(rc, rc.store.db.execute(
        'SELECT uniq,cell FROM ground WHERE drop_reason=?', (tag,)))


def _expire_pack_rows(rc, rows):
    import combat
    cells, unpublished = set(), []
    while rc.heir is not None:
        rc = rc.heir
    for uid, cell in rows:
        bag = rc.loot.get(cell)
        if bag is not None and uid in bag.until:
            bag.until[uid] = 0
            cells.add(cell)
        else:
            unpublished.append(uid)
    if unpublished:
        rc.store.sweep_ground(unpublished, combat.LOOT_OWNER)
    for cell in cells:
        rc.expire_bag(cell)


@lru_cache(maxsize=1)
def contents():
    # Never query the creator's bank, collection or mail to build a fixture.
    choices = []
    for tid, (root, *_) in items.catalogue().items():
        if (root not in (items.TRASH, items.WEAR) or tid in new_year.PERSONAL
                or items.out_of_game(tid) or items.acquisition_blocked(tid)):
            continue
        si = items.params_of(tid)
        if not si or si.get('quest') or not 0 < si.get('weight', 0) <= 5000:
            continue
        choices.append((si['weight'], tid))
    choices.sort()
    if not choices:
        raise ValueError('В каталоге нет подходящих предметов для тестовых ботов.')
    # Small local catalogues may have fewer than 720 distinct types.
    # Reuse only eligible types, with a separate serial for each instance.
    bag = [choices[i % len(choices)] for i in range(BAG_ITEMS)]
    pool = choices[BAG_ITEMS:] or choices
    bank = [pool[i * len(pool) // BANK_ITEMS] for i in range(BANK_ITEMS)]
    rows = []
    for slot, selected in ((inventory.BANK, bank), (inventory.BAG, bag)):
        for _, tid in selected:
            f = inventory.new_fields(tid)
            rows.append((tid, f['root'], slot, f.get('brk', 0), f.get('max_break_cur', 0)))
    return tuple(rows), sum(w for w, _ in bank) // inventory.BANK_STEP + 2


def populate(store, cid, name, level):
    """Reserve serials exactly once, separate from actual carried items."""
    db = store.db
    if not isinstance(db, storage.SqliteDB):
        raise ValueError('Local SQLite fixture only')
    rows, steps = contents()
    now = int(time.time())
    with storage.atomic(db):
        if db.execute('SELECT 1 FROM trophies WHERE owner=? LIMIT 1', (cid,)).fetchone() or (
                db.execute('SELECT 1 FROM items WHERE char_id=? AND slot=? LIMIT 1',
                           (cid, inventory.BANK)).fetchone()):
            raise ValueError('Load profile already populated')
        db.executemany('INSERT INTO items (char_id,type_id,root,slot,brk,max_break_cur,count) '
                       'VALUES (?,?,?,?,?,?,1)', [(cid, *row) for row in rows])
        db.execute('UPDATE characters SET bank_steps=? WHERE id=?', (steps, cid))
        # A registered trophy occupies an item serial but has no items row.
        first = int(db.execute("SELECT seq FROM sqlite_sequence WHERE name='items'").fetchone()[0]) + 1
        db.execute("UPDATE sqlite_sequence SET seq=seq+? WHERE name='items'", (TROPHIES,))
        db.executemany('INSERT INTO trophies (uniq,type_id,killer_id,killer_name,killer_lvl,'
                       'victim_id,victim_name,victim_lvl,killed_at,owner,registered_at) '
                       'VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                       [(first + i, 1492 + i % 5, cid, name, level, 800000 + i, 'Test%03d' % i,
                         10 + i % 9, now - 600 - i, cid, now - i) for i in range(TROPHIES)])
