"""Prison-owned, event-bound armbands. No client field grants an exception."""
import asyncio
import json
from collections import defaultdict
from contextlib import contextmanager
import logging
from typing import NamedTuple
import weakref

import storage

TYPE = 2476
DEATH_RESPAWN = 'death_respawn'
PRISONS = {'prison_wh': frozenset(range(644, 649)),
           'prison_dn': frozenset(range(618, 623)),
           'prison_ah': frozenset(range(649, 654))}
ENTRY_QUESTS = {'prison_wh': (161, 162, 158),
                'prison_dn': (634, 635, 636),
                'prison_ah': (882, 883, 884)}
YARDS = {'prison_wh': 176, 'prison_dn': 159, 'prison_ah': 177}
_SCHEDULERS = weakref.WeakKeyDictionary()
_GROUND = weakref.WeakSet()
log = logging.getLogger('lava')


class Event(NamedTuple):
    prison: str
    start: int
    end: int


def clock(sess=None):
    import bosses
    saved = getattr(sess, '_prison_operation_time', None)
    return bosses.clock() if saved is None else saved


@contextmanager
def operation(sess):
    """The linearization time is sampled after acquiring the quest owner lock."""
    old = getattr(sess, '_prison_operation_time', None)
    sess._prison_operation_time = clock(sess)
    try:
        yield
    finally:
        sess._prison_operation_time = old


def prison_of(loc_id):
    return next((name for name, locs in PRISONS.items() if loc_id in locs), None)


def entry_error(loc_id, level, source_loc=None):
    """Shared level gate; internal movement and every outbound route stay open."""
    import quests
    prison = prison_of(loc_id)
    if prison is None or prison_of(source_loc) == prison:
        return None
    gate = quests.get(ENTRY_QUESTS[prison][0])
    if level < gate.level or gate.over_cap(level):
        band = ('от %d-го уровня' % gate.level if gate.max_level is None
                else '%d-%d уровней' % (gate.level, gate.max_level))
        return 'Вход в эту тюрьму доступен персонажам %s.' % band


def enforce_entry(sess, source_loc=None):
    """Final server guard for reconnects and routes assigning loc directly."""
    import world
    prison = prison_of(sess.loc.id)
    if prison is None or prison_of(source_loc) == prison:
        return
    why = entry_error(sess.loc.id, sess.skill_level(), source_loc)
    if why:
        sess.say(why)
        sess.loc = world.location(YARDS[prison])
        sess.gx, sess.gy = world.cell_of(sess.loc.id)
        sess.pos = sess.loc.entry_cell()
        sess._global_entry = None


def event_for(loc_id, now=None):
    import events
    prison = prison_of(loc_id)
    if prison is None:
        return None
    window = events.table().window(prison + '_finish')
    now = clock() if now is None else now
    start = window.slot(now)
    return None if start is None else Event(prison, int(start),
                                           int(start + (window.span[1] - window.span[0]) * 60))


def live(meta, now):
    import events
    if meta is None or meta['prison'] not in PRISONS or now >= meta['expires_at']:
        return False
    return events.table().window(meta['prison'] + '_finish').slot(now) == meta['event_start']


def metadata(store, uniq):
    row = store.db.execute('SELECT * FROM prison_armbands WHERE uniq=?', (uniq,)).fetchone()
    return dict(row) if row else None


def bind(store, row, event):
    if row['type_id'] != TYPE or event is None:
        raise ValueError('Armbands require an active prison event')
    store.db.execute('INSERT INTO prison_armbands '
                     '(uniq,prison,event_start,expires_at,retained_outside) VALUES (?,?,?,?,0)',
                     (row['uniq'], event.prison, event.start, event.end))
    store.db.commit()
    _arm(store)


def create(inv, count, slot, char_id=None):
    import inventory
    if slot != inventory.BAG or char_id not in (None, inv.char_id):
        raise ValueError('Armbands can only be created inside the active prison')
    with storage.atomic(inv.store.db):
        if not inv.store.lock_quest_character(inv.char_id):
            raise ValueError('Armband owner disappeared')
        event = event_for(getattr(getattr(inv.sess, 'loc', None), 'id', None), clock(inv.sess))
        if event is None:
            raise ValueError('Armbands require an active prison event')
        fields = inventory.new_fields(TYPE, count)
        fields['slot'] = slot
        row = inv.store.create_item(inv.char_id, TYPE, fields.pop('root'), **fields)
        bind(inv.store, row, event)
    return row


def valid_owned(sess, row, now=None):
    """Outside retention preserves inventory/progress, but never permits hand-in."""
    import inventory
    if row['type_id'] != TYPE:
        return True
    now = clock(sess) if now is None else now
    if row['slot'] != inventory.BAG:
        return False
    meta = metadata(sess.inv.store, row['uniq'])
    if not live(meta, now):
        return False
    here = prison_of(getattr(getattr(sess, 'loc', None), 'id', None))
    return here == meta['prison'] or (here is None and meta['retained_outside'] == 1)


def valid_ids(sess, rows):
    """Batch the binding lookup; counting a large collection has no N+1 reads."""
    import inventory
    if not any(r['type_id'] == TYPE for r in rows):
        return set()
    now = clock(sess)
    here = prison_of(getattr(getattr(sess, 'loc', None), 'id', None))
    metas = {r['uniq']:r for r in sess.inv.store.db.execute(
        'SELECT b.* FROM prison_armbands b JOIN items i ON i.uniq=b.uniq '
        'WHERE i.char_id=? AND i.slot=? AND i.type_id=?',
        (sess.char_id, inventory.BAG, TYPE)).fetchall()}
    return {r['uniq'] for r in rows if r['type_id'] == TYPE and r['slot'] == inventory.BAG
            and r['uniq'] in metas and live(metas[r['uniq']], now)
            and (here == metas[r['uniq']]['prison']
                 or (here is None and metas[r['uniq']]['retained_outside'] == 1))}


def hand_in_allowed(sess, quest):
    if not any(obj == TYPE for obj, _num, _mobs in quest.objs) and getattr(quest, 'obj', 0) != TYPE:
        return True
    import events
    now = clock(sess)
    here = event_for(getattr(getattr(sess, 'loc', None), 'id', None), now)
    return bool(here and not getattr(sess, 'on_map', False)
                and events.table().window(here.prison + '_medics').is_open(now))


def _remove(store, rows):
    gone = []
    for row in rows:
        if metadata(store, row['uniq']) is None:
            _archive_legacy(store.db, row)
        n = store.db.execute('DELETE FROM items WHERE uniq=? AND char_id=? AND type_id=?',
                             (row['uniq'], row['char_id'], TYPE)).rowcount
        if n:
            store.db.execute('DELETE FROM prison_armbands WHERE uniq=?', (row['uniq'],))
            store.db.execute('DELETE FROM ground WHERE uniq=?', (row['uniq'],))
            gone.append(row)
    return gone


def _notify(sess, gone):
    for row in gone:
        sess.inv.forget_reload(row['uniq'])
        sess.inv.push_status(row, 0)


def reconcile(sess, reason='travel', source_loc=None):
    """A location transition, login, or inventory refresh; only this owner's bands."""
    import inventory
    if not getattr(sess, 'char_id', None) or getattr(sess, 'loc', None) is None:
        return 0
    store, now = sess.inv.store, clock(sess)
    here = event_for(sess.loc.id, now)
    source = prison_of(source_loc)
    with storage.atomic(store.db):
        if not store.lock_quest_character(sess.char_id):
            return 0
        rows = [dict(r) for r in store.db.execute(
            'SELECT * FROM items WHERE char_id=? AND type_id=?', (sess.char_id, TYPE)).fetchall()]
        remove = []
        for row in rows:
            meta = metadata(store, row['uniq'])
            if not live(meta, now) or row['slot'] != inventory.BAG:
                remove.append(row)
            elif here and (meta['prison'], meta['event_start']) == (here.prison, here.start):
                store.db.execute('UPDATE prison_armbands SET retained_outside=0 WHERE uniq=?', (row['uniq'],))
            elif source == meta['prison']:
                if reason == DEATH_RESPAWN and prison_of(sess.loc.id) is None:
                    store.db.execute('UPDATE prison_armbands SET retained_outside=1 WHERE uniq=?', (row['uniq'],))
                else:
                    remove.append(row)
            elif prison_of(sess.loc.id) is not None or not meta['retained_outside']:
                remove.append(row)
        gone = _remove(store, remove)
    _notify(sess, gone)
    return sum(r['count'] for r in gone)


def take_pieces(inv, n, slots):
    import inventory
    if inventory.BAG not in slots or event_for(getattr(getattr(inv.sess, 'loc', None), 'id', None), clock(inv.sess)) is None:
        return 0
    taken, changed = 0, []
    with storage.atomic(inv.store.db):
        if not inv.store.lock_quest_character(inv.char_id):
            return 0
        rows = inv.rows(slots=(inventory.BAG,))
        valid = valid_ids(inv.sess, rows)
        for row in rows:
            if taken >= n:
                break
            if (row['type_id'] != TYPE or row['uniq'] in inv.locked
                    or row['uniq'] not in valid):
                continue
            use = min(row['count'], n - taken)
            if use < row['count']:
                inv.store.update_item(row['uniq'], count=row['count'] - use)
                changed.append((dict(row, count=row['count'] - use), False))
            else:
                _remove(inv.store, [row])
                changed.append((row, True))
            taken += use
    for row, removed in changed:
        if removed:
            inv.push_status(row, 0)
        else:
            inv.push_di(row)
    return taken


class _StaleDeathDrop(Exception):
    pass


def death_drop(inv, ordinary_plan):
    """At most floor(30% of valid bands), across all stacks, bound atomically.

    Ordinary death rules still decide other items. Outside the matching prison
    the retained remainder cannot be passed on by dying again.
    """
    import inventory
    store, sess = inv.store, inv.sess
    plan = list(ordinary_plan)
    try:
        with storage.atomic(store.db):
            if not store.lock_quest_character(inv.char_id):
                return plan, None
            with operation(sess):
                here = event_for(getattr(sess.loc, 'id', None), clock(sess))
                rows = inv.rows(slots=(inventory.BAG,)) if here else []
                valid = valid_ids(sess, rows) if here else set()
                rows = [r for r in rows if r['uniq'] in valid and r['uniq'] not in inv.locked]
                left = sum(r['count'] for r in rows) * 30 // 100
                for row in rows:
                    n = min(left, row['count'])
                    if n:
                        plan.append((row, None if n == row['count'] else n))
                        left -= n
                if not plan:
                    return plan, []
                ground = store.drop_items(inv.char_id, plan, 0, inventory.BAG)
                if ground is None:
                    raise _StaleDeathDrop()
                for (source, _n), dropped in zip(plan, ground):
                    if source['type_id'] == TYPE and dropped['uniq'] != source['uniq']:
                        meta = metadata(store, source['uniq'])
                        bind(store, dropped, Event(meta['prison'], meta['event_start'], meta['expires_at']))
        return plan, ground
    except _StaleDeathDrop:
        return plan, None


def register_ground(rc):
    # Rooms are cached for the whole server lifetime. Unrelated world loot
    # must not enlarge the prison deadline sweep or cause extra SQL reads.
    if prison_of(rc.room.loc.id) is not None:
        _GROUND.add(rc)


def expire_ground(rc, now=None):
    """Reuse the existing ran_out/transfer acknowledgements for stale loot windows."""
    if not rc.loot:
        return
    import time
    now = clock() if now is None else now
    due = {r['uniq'] for r in rc.store.db.execute(
        'SELECT uniq FROM prison_armbands WHERE expires_at<=?', (now,)).fetchall()}
    for bag in list(rc.loot.values()):
        gone = due.intersection(bag.uniqs)
        if gone:
            for uniq in gone:
                bag.until[uniq] = time.time()
            # The existing retry will include these newly due armbands.
            if not getattr(bag, 'expiry_failed', False):
                rc.expire_bag(bag.cell)


def pickup(fighter, bag, rows, partial=False, confirmed=False, remaining=()):
    """Validate and COMMIT before the successful native transfer acknowledgement."""
    import inventory
    store, sess = fighter.store, fighter.sess
    try:
        with storage.atomic(store.db):
            if not store.lock_quest_character(sess.char_id):
                inventory.refuse_loot(fighter, "Не удалось забрать добычу. Попробуйте ещё раз.")
                return
            # Different characters can contend for one ground item in PostgreSQL.
            # Lock in serial order before sampling the single operation time.
            locked = {}
            suffix = ' FOR UPDATE' if storage.using_postgres(store.db) else ''
            for shown in sorted(rows, key=lambda r: r['uniq']):
                row = store.db.execute('SELECT * FROM items WHERE uniq=?' + suffix,
                                       (shown['uniq'],)).fetchone()
                locked[shown['uniq']] = dict(row) if row else None
            now = clock(sess)
            here = event_for(sess.loc.id, now)
            for shown in rows:
                row = locked[shown['uniq']]
                if (row is None or row != shown or row['char_id'] != 0
                        or row['uniq'] not in bag.uniqs):
                    fighter.ack(inventory.RES_NOT_FOUND)
                    return
                if row['type_id'] == TYPE:
                    meta = metadata(store, row['uniq'])
                    if (here is None or not live(meta, now)
                            or (meta['prison'], meta['event_start']) != (here.prison, here.start)):
                        inventory.refuse_loot(fighter, "Эту повязку больше нельзя забрать.")
                        return
            if sess.inv.total_weight() + sum(inventory.weight_of(r) for r in rows) > sess.inv.carry_limit():
                fighter.ack(inventory.RES_OVERLOAD)
                return
            store.pick_up([r['uniq'] for r in rows], sess.char_id, inventory.BAG)
    except storage.CommitError:
        sess.inv.close_after_uncertain_commit()
        return
    except Exception:
        log.exception('Prison armband pickup failed for character %s', sess.char_id)
        inventory.refuse_loot(fighter, "Не удалось забрать добычу. Попробуйте ещё раз.")
        return
    # Publish only committed state; a socket failure cannot leave a reusable bag row.
    for row in rows:
        if row['uniq'] in bag.uniqs:
            bag.uniqs.remove(row['uniq'])
        bag.until.pop(row['uniq'], None)
        bag.dropped_by.pop(row['uniq'], None)
    try:
        inventory.pickup_ack(fighter, rows, partial, confirmed, remaining)
        for row in fighter.ran_out:
            sess.inv.push_status(row, 0)
        fighter.ran_out = []
    finally:
        # Ownership is committed: a failed reply must not retain an empty pile.
        if not bag.uniqs:
            fighter.rc.close_bag(bag.cell)
        else:
            fighter.rc.mark_bag(bag)


def _record_ground_removals(store, gone):
    """Preserve the removal receipt if the global sweep won the race with a bag retry."""
    removed = {r['uniq']: dict(uniq=r['uniq'], type_id=r['type_id'], root=r['root'])
               for r in gone}
    for rc in list(_GROUND):
        if rc.store is not store:
            continue
        for bag in rc.loot.values():
            if not getattr(bag, 'expiry_failed', False):
                continue
            shown = [removed[u] for u in bag.uniqs if u in removed]
            if shown:
                for fighter in rc.fighters():
                    if fighter.loot == bag.cell:
                        fighter.ran_out.extend(shown)


def sweep(store, online=None, now=None):
    now = clock() if now is None else now
    for rc in list(_GROUND):
        if rc.store is store:
            expire_ground(rc, now)
    due = store.db.execute('SELECT i.* FROM prison_armbands b JOIN items i ON i.uniq=b.uniq '
                           'WHERE b.expires_at<=? AND i.type_id=?', (now, TYPE)).fetchall()
    owners = defaultdict(list)
    for row in due:
        owners[row['char_id']].append(dict(row))
    removed = 0
    for owner in sorted(owners):
        with storage.atomic(store.db):
            if owner > 0 and not store.lock_quest_character(owner):
                continue
            # Re-read under the same character lock used by hand-in/pickup.
            rows = [dict(r) for r in store.db.execute(
                'SELECT i.* FROM prison_armbands b JOIN items i ON i.uniq=b.uniq '
                'WHERE i.char_id=? AND i.type_id=? AND b.expires_at<=?', (owner, TYPE, now)).fetchall()]
            gone = _remove(store, rows)
        # Only committed ground deletions count. The retry cannot reconstruct
        # their object IDs once the item rows are gone.
        if owner == 0 and gone:
            _record_ground_removals(store, gone)
        removed += sum(r['count'] for r in gone)
        sess = online.by_char.get(owner) if online is not None else None
        if sess is not None and not getattr(sess, 'closed', False):
            _notify(sess, gone)
    with storage.atomic(store.db):
        store.db.execute('DELETE FROM prison_armbands WHERE uniq NOT IN (SELECT uniq FROM items)')
    return removed


def _archive_legacy(db, row):
    """Retain the complete original state before hiding unknown historical stock."""
    db.execute('INSERT INTO prison_armband_legacy (uniq,char_id,snapshot_json,archived_at) '
               'VALUES (?,?,?,?) ON CONFLICT (uniq) DO NOTHING',
               (row['uniq'], row['char_id'], json.dumps(dict(row), sort_keys=True), int(clock())))


def migrate_legacy(db):
    """Quarantine reversibly; never assign an unknown stock to a new event."""
    rows = db.execute('SELECT * FROM items WHERE type_id=? '
                      'AND uniq NOT IN (SELECT uniq FROM prison_armbands)', (TYPE,)).fetchall()
    for row in rows:
        _archive_legacy(db, row)
        db.execute('DELETE FROM ground WHERE uniq=?', (row['uniq'],))
        db.execute('DELETE FROM items WHERE uniq=? AND type_id=?', (row['uniq'], TYPE))


def _arm(store):
    state = _SCHEDULERS.get(store)
    if state is None:
        return
    if state['timer'] is not None:
        state['timer'].cancel()
    row = store.db.execute('SELECT MIN(expires_at) AS deadline FROM prison_armbands').fetchone()
    deadline = row['deadline'] if row else None
    state['timer'] = None
    if deadline is None:
        return
    left = deadline - clock()
    delay = max(.05, min(left, max(1, left / 2)))
    state['timer'] = state['loop'].call_later(delay, _due, store)


def _due(store):
    state = _SCHEDULERS.get(store)
    if state is None:
        return
    try:
        sweep(store, state['online'])
    except Exception:
        log.exception('Could not expire prison armbands')
        state['timer'] = state['loop'].call_later(2, _due, store)
        return
    _arm(store)


def start(store, online):
    import accounts
    accounts.run_once(store.db, 'prison-armbands-bound-event-2026-11-29', migrate_legacy)
    sweep(store, online)
    _SCHEDULERS[store] = dict(loop=asyncio.get_running_loop(), online=online, timer=None)
    _arm(store)


def stop(store):
    state = _SCHEDULERS.pop(store, None)
    if state and state['timer'] is not None:
        state['timer'].cancel()
