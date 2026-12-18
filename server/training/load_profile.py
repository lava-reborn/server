"""Synthetic contents for fresh SQLite load-test characters only."""
from functools import lru_cache
import time

import inventory
import items
import storage

BANK_ITEMS = 600
BAG_ITEMS = 120
TROPHIES = 300


@lru_cache(maxsize=1)
def contents():
    # Never query the creator's bank, collection or mail to build a fixture.
    choices = []
    for tid, (root, *_) in items.catalogue().items():
        if root not in (items.TRASH, items.WEAR) or items.out_of_game(tid) or items.acquisition_blocked(tid):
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
