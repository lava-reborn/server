"""Native q_st/q_co steps. No client-supplied progress, rank or owner."""
import new_year as ny
import ny27_store as ledger

TREE, SNEGUROCHKA, SNOWMAN, FROST = 6538, 6539, 6540, 2435
NAMES = {423: 'Первый ребёнок', 425: 'Третий ребёнок', TREE: 'Новогодняя ёлка', SNOWMAN: 'Снеговик', FROST: 'Дед Мороз',
         SNEGUROCHKA: 'Снегурочка', 6547: 'Второй ребёнок', 6546: 'Золотые мандарины'}
SPAWNS = {41: ((30, 60, TREE), (38, 60, SNOWMAN), (46, 60, FROST)),
          185: ((34, 90, TREE), (42, 90, SNOWMAN), (50, 90, FROST)),
          36: ((22, 60, 426), (38, 50, 6547))}
TYPES = range(19500, 19524)
RESCUE = 19511
TREATS = range(19512, 19520)


def rescued(store, cid):
    return store.quest_done(cid, RESCUE) or store.account_quest_claimed(cid, (RESCUE,))


def visible(sess, type_id):
    """The rescued NPC is personal even when the location is shared."""
    if type_id != FROST or getattr(getattr(sess, 'loc', None), 'id', None) not in (41, 185):
        return True
    if not hasattr(sess, 'ny_rescued'):
        sess.ny_rescued = rescued(sess.inv.store, sess.char_id)
    return sess.ny_rescued


def entitlement(q):
    return ('rescue1' if q < 19516 else 'rescue2', (q - 19512) % 4)


def available(sess, store, q, state=None):
    if q in (19521, 19522):
        # Exits stay open after shutdown and never bridge two distant towns.
        if getattr(getattr(sess, 'loc', None), 'id', None) != 1448:
            return False
        home = 19522 if (round(sess.gx), round(sess.gy)) == (6268, 1825) else 19521
        return q == home
    if not ny.enabled('quests') or not sess.char_id:
        return False
    if q in TREATS:
        key, rank = entitlement(q)
        # Reuse the short-lived q_status snapshot only for display. Writes read again.
        pending = getattr(state, 'ny_pending', None)
        if pending is None:
            pending = ledger.pending(store, sess.char_id)
            if state is not None:
                state.ny_pending = pending
        return pending.get(key) == ledger.choices(key, rank)
    return True


def contact(sess, npc_id, q):
    entry = sess.room.npc(int(npc_id))
    return entry and (sess.loc.id, entry[1]) in {
        (1448, SNEGUROCHKA), (41, TREE), (185, TREE), (41, SNOWMAN), (185, SNOWMAN),
        (41, FROST), (185, FROST), (36, 1977), (36, 426), (36, 423),
        (36, 6547), (41, 425)}


def finish(store, cid, q, level, reward):
    if q == RESCUE:
        aid = ledger.account(store.db, cid)
        for key in ('rescue1', 'rescue2'):
            if not ledger.grant_locked(store.db, aid, cid, key, level):
                raise ValueError('Duplicate rescue entitlement')
    elif q in (19506, 19510):
        if not ledger.grant(store.db, cid, 'moroz_hat', level):
            raise ValueError('Duplicate seasonal hat')
    elif q in TREATS:
        key, rank = entitlement(q)
        aid = ledger.account(store.db, cid)
        [(tid, count)] = reward
        if count != 1 or tid not in ledger.choices(key, rank):
            raise ValueError('Wrong seasonal reward')
        changed = store.db.execute(
            'UPDATE ny27_rewards SET delivered=? WHERE account_id=? AND reward=?'
            ' AND char_id=? AND rank=? AND delivered=0', (tid, aid, key, cid, rank))
        if changed.rowcount != 1:
            raise ValueError('Already delivered')


class ExchangeWindow:
    name = 'ny27_exchange'

    @staticmethod
    def slot(_):
        return ny.OPEN if ny.enabled('quests') or ny.enabled('exchange') else None


class Window:
    name = 'ny27'

    @staticmethod
    def slot(_):
        return ny.OPEN if ny.enabled('quests') else None
