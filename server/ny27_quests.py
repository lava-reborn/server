"""Native q_st/q_co steps. No client-supplied progress, rank or owner."""
import asyncio
from secrets import randbelow
import time

import storage
import residence
from items import SOUVENIR_SELLERS as OUTFIT_SELLERS
import new_year as ny
import ny27_store as ledger

TREE, SNEGUROCHKA, SNOWMAN, FROST = ny.TREE, 6539, ny.SNOWMAN, 2435
NAMES = {431: 'Ольсен', 724: 'Торговец сувенирами', 423: 'Первый ребёнок', 425: 'Третий ребёнок', TREE: 'Новогодняя ёлка', SNOWMAN: 'Снеговик', FROST: 'Дед Мороз',
         SNEGUROCHKA: 'Снегурочка', 6547: 'Второй ребёнок', 6546: 'Золотые мандарины'}
NUBIA_MARKET, HUXLEY_FARM = 185, 379
INTRO = 19500
MASQUERADE, MASK_BOY = 19544, 4251
BOOK_BIND, BOOK_GOLD, BOOK_AFRO = 19545, 19546, 19547
CAMP_TOYS, TOY_CHILD = 19548, 423
BOOK_PIER = 41
BOOK_NPCS = {BOOK_BIND: TREE, BOOK_GOLD: FROST, BOOK_AFRO: FROST}
BOOK_GOLD_KEY = 'storybook_gold'
NAMES[MASK_BOY] = 'Парнишка у ёлки'
SPAWNS = {BOOK_PIER: ((30, 60, TREE), (38, 60, SNOWMAN), (46, 60, FROST), (32, 56, MASK_BOY)),
          NUBIA_MARKET: ((42, 90, SNOWMAN),),
          HUXLEY_FARM: ((40, 64, TREE), (48, 64, SNOWMAN), (56, 64, FROST)),
          255: ((21, 75, TREE), (29, 75, SNOWMAN), (37, 75, FROST)),
          445: ((46, 68, TREE), (51, 63, SNOWMAN), (56, 58, FROST)),
          446: ((30, 40, TREE), (36, 40, SNOWMAN), (42, 40, FROST)),
          36: ((22, 60, 426), (38, 50, 6547))}
TREE_LOCATIONS = frozenset(loc for loc, group in SPAWNS.items() if any(t == TREE for _, _, t in group))
CERT_EXCHANGE = 19524
BUNKER_RETURN = 19525
BUNKER_LEAD, BUNKER_READY, BUNKER_CLAIM = 19526, 19527, 19528
DAILY_TURN, DAILY_CLAIM = 19529, 19530
MANSION_ENTRY = 19531
BANANAS = 19532
BANANA_REWARD = ((6075, 4), (ny.ICE_CREAM, 5))
YAGA, ANTELOPE = 4254, 4225
YAGA_STORY, YAGA_TRACK, YAGA_KEYS, YAGA_DAILY = range(19538, 19542)
YAGA_BUNDLE = 19549
YAGA_FIFTH = ((6075, 4), (ny.FROZEN_TIME, 2), (ny.ICE_CREAM, 5))
# Quest -> account turn-in, unique claim, inventory items. Snow is credited
# by the ledger when the corresponding bonus key is granted.
YAGA_MILESTONES = {
    19550: (5, 'yaga_fifth', YAGA_FIFTH),
    YAGA_BUNDLE: (10, 'yaga_bundle', ((ny.FESTIVE_BUNDLE, 1),)),
    19551: (15, 'yaga_bonus_15', ()),
    19552: (20, 'yaga_bonus_20', ()),
    19553: (25, 'yaga_bonus_25', ()),
}
YAGA_QUESTS = (YAGA_STORY, YAGA_TRACK, YAGA_KEYS, YAGA_DAILY, *YAGA_MILESTONES)
YAGA_HUT = 1450
# Archived scene object sceen_NPC_q_box. Each placement gets its own room ID.
YAGA_CHEST = 4278
YAGA_CHESTS = ((23, 48), (22, 57), (24, 66), (41, 48), (42, 57), (40, 66))
YAGA_CELL = (5969, 1726)
YAGA_MARK = (*YAGA_CELL, 'Избушка Бабы Яги', 'До 1 марта 2027 г. (МСК)')
OASIS_EXITS = (19521, 19522)
YAGA_SPAWNS = {BOOK_PIER: ((25, 60, YAGA), (20, 60, ANTELOPE)),
               YAGA_HUT: ((32, 46, YAGA), *((x, y, YAGA_CHEST) for x, y in YAGA_CHESTS))}
YAGA_CONTACTS = {
    YAGA_STORY: ((41, TREE), (41, YAGA)),
    YAGA_TRACK: ((41, YAGA), (41, ANTELOPE)),
    YAGA_KEYS: ((41, ANTELOPE), (YAGA_HUT, YAGA)),
    YAGA_DAILY: ((YAGA_HUT, YAGA),),
    **dict.fromkeys(YAGA_MILESTONES, ((YAGA_HUT, YAGA),)),
}
NAMES.update({YAGA_CHEST: 'Сундук со сказками', YAGA: 'Баба Яга', ANTELOPE: 'Антилопа', 6545: 'Хранитель ключа'})
TICKET_EXCHANGE, AFRO_EXCHANGE = 19542, 19543
PERMIT_EXCHANGE = residence.WINTER_PERMIT
TIME_EXCHANGE, BAG_EXCHANGE = 19555, 19556
ICE_EXCHANGE, FEAST_EXCHANGE = 19557, 19558
SNOW_EXCHANGES = {TICKET_EXCHANGE: 'ticket', AFRO_EXCHANGE: 'afro',
                  PERMIT_EXCHANGE: 'winter_permit', TIME_EXCHANGE: 'frozen_time',
                  BAG_EXCHANGE: 'loot_bag', ICE_EXCHANGE: 'ice_pack', FEAST_EXCHANGE: 'feast'}
SNOW_ITEMS = {TIME_EXCHANGE: (ny.FROZEN_TIME, 1), BAG_EXCHANGE: (60119, 1), ICE_EXCHANGE: (60133, 5)}
TYPES = (*range(19500, BANANAS + 1), *YAGA_QUESTS, *SNOW_EXCHANGES, MASQUERADE, *BOOK_NPCS, CAMP_TOYS)
LETTERS = (19501, 19502)
CHILDREN = range(19501, 19511)
CHILDREN_ENDS = (19506, 19510)
RESCUE = 19511
TREATS = range(19512, 19520)


MANDARIN_SECONDS = 24 * 60 * 60


def mandarin_deadline(row):
    # Only gathering is timed. Once all 20 were credited in time, a full
    # backpack must not cost the character a completed quest.
    if row['complete']:
        return ny.CLOSE
    return min(row['taken_at'] + MANDARIN_SECONDS, ny.CLOSE)


def mandarin_expired(row):
    return row['type'] == RESCUE and time.time() >= mandarin_deadline(row)


def expire_mandarins_locked(store, cid, qid):
    row = store.quest(qid)
    if row and row['char_id'] == cid and mandarin_expired(row):
        store.drop_quest(qid, cid)
        return True
    return False


def collection_notice(row):
    when = ny.datetime.fromtimestamp(mandarin_deadline(row), ny.MSK)
    return f'Собери 20 мандаринов до {when:%d.%m %H:%M:%S} МСК. Время идёт и вне игры.'


def expiry_notice():
    if time.time() >= ny.CLOSE:
        return 'Новогоднее событие завершено. Задание «Золотые мандарины» закрыто.'
    return 'Время вышло. Мандарины пропали. Возьми задание у ёлки заново.'


def cancel_mandarin_timer(sess):
    timer = getattr(sess, '_mandarin_timer', None)
    if timer is not None:
        timer.cancel()
        sess._mandarin_timer = None


def watch_mandarins(sess, store, row):
    cancel_mandarin_timer(sess)
    if not row or getattr(sess, 'closed', False):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    delay = max(0, mandarin_deadline(row) - time.time())
    sess._mandarin_timer = loop.call_later(delay, check_mandarins, sess, store,
                                           row['char_id'], row['q_id'])


def check_mandarins(sess, store, cid, qid):
    if sess.closed or sess.char_id != cid:
        return
    row = store.quest(qid)
    if not row or row['char_id'] != cid or row['type'] != RESCUE:
        return
    if not mandarin_expired(row):
        watch_mandarins(sess, store, row)
        return
    with storage.atomic(store.db):
        expired = store.lock_quest_character(cid) and expire_mandarins_locked(store, cid, qid)
    if expired:
        sess.cmd_q_list({})
        sess.answer(expiry_notice())


def rescued(store, cid):
    return store.quest_done(cid, RESCUE)


def visible(sess, type_id):
    """Story NPCs follow personal progress even in a shared location."""
    if type_id == YAGA_CHEST and getattr(getattr(sess, 'loc', None), 'id', None) == YAGA_HUT:
        return bool(YagaWindow.slot(None) and sess.inv.store.has_quest(sess.char_id, YAGA_KEYS))
    if type_id == YAGA:
        loc_id = getattr(getattr(sess, 'loc', None), 'id', None)
        if loc_id in YAGA_SPAWNS:
            tracked = sess.inv.store.quest_done(sess.char_id, YAGA_TRACK)
            return bool(tracked) == (loc_id == YAGA_HUT)
    if type_id != FROST or getattr(getattr(sess, 'loc', None), 'id', None) not in TREE_LOCATIONS:
        return True
    if not ny.enabled('quests'):
        return False
    if sess.loc.id == BOOK_PIER:
        return True
    if not hasattr(sess, 'ny_rescued'):
        sess.ny_rescued = rescued(sess.inv.store, sess.char_id)
    return sess.ny_rescued


def hide_chests(sess):
    # Both callers run inside quest_write, which buffers frames until commit.
    if sess.loc.id == YAGA_HUT:
        for eid, npc in getattr(sess.room, 'npcs', {}).items():
            if npc.type_id == YAGA_CHEST:
                sess.send('lch', lostUser=eid)


YAGA_KEY_PERCENT = 5
YAGA_EVENT_KEY_PERCENT = 25


def collect_quest_items(sess, store, *, seasonal=False, keys_only=False):
    """One of each eligible item per kill. Caller owns the transaction."""
    import inventory
    import quests
    cid = sess.char_id
    if not ny.enabled('quests'):
        return [], []
    targets = [] if keys_only else [(BANANAS, ny.BANANA, ny.BANANA_COUNT)]
    if YagaWindow.slot(None):
        targets.append((YAGA_KEYS, ny.YAGA_KEY, ny.YAGA_KEY_COUNT))
    if not any(store.has_quest(cid, q) for q, _, _ in targets) or not store.lock_quest_character(cid):
        return [], []
    inv = sess.inv
    bag = inv.rows(slots=(inventory.BAG,))
    changes = []
    for q, tid, limit in targets:
        if not store.has_quest(cid, q):
            continue
        rows = [r for r in bag if r['type_id'] == tid]
        if sum(r['count'] for r in rows) >= limit:
            continue
        if tid == ny.YAGA_KEY:
            chance = YAGA_EVENT_KEY_PERCENT if seasonal else YAGA_KEY_PERCENT
            if randbelow(100) >= chance:
                continue
        stack = next((r for r in rows if r['uniq'] not in inv.locked), None)
        if stack is None:
            row = inv.create(tid, 1)
        else:
            store.update_item(stack['uniq'], count=stack['count'] + 1)
            row = store.item(stack['uniq'])
        changes.append((row, stack is None))
    return changes, quests.bring_progress(store, cid, inv.bag_pieces()) if changes else []


def treat_balance(store, cid, level):
    # Both pre-update choices belong to one rescue. Count receipts, not bag contents.
    rows = store.db.execute(
        'SELECT reward,rank,delivered FROM ny27_rewards r JOIN characters c'
        ' ON c.id=r.char_id AND c.account_id=r.account_id WHERE r.char_id=?'
        ' AND reward IN (?,?,?,?)', (cid, 'rescue1', 'rescue2', f'rescue1:{cid}', f'rescue2:{cid}')).fetchall()
    if any(r['delivered'] == 1 for r in rows) or not rescued(store, cid):
        return None, []
    # Historical saves can have only the completed quest or a single receipt.
    active = next((r['type'] for r in store.quests(cid) if r['type'] in TREATS), None)
    rank = ((active - TREATS.start) % 4 if active else
            next((r['rank'] for r in rows if r['rank'] in range(4)), ledger.reward_rank(level)))
    counts = dict.fromkeys(ledger.choices('rescue1', rank), 2)
    if len(rows) == 2 and len({r['reward'].split(':')[0] for r in rows}) == 2:
        for row in rows:
            if row['delivered'] in counts:
                counts[row['delivered']] -= 1
    q = active or TREATS.start + rank
    return q, [(item, n) for item, n in counts.items() if n]


def toy_day_key(now):
    return f'camp_toys:{ledger.day_of(now)}'


def available(sess, store, q, state=None):
    if q in OASIS_EXITS:
        # Exits stay open after shutdown and never bridge two distant towns.
        if getattr(getattr(sess, 'loc', None), 'id', None) != 1448:
            return False
        import world
        home = 19522 if (round(sess.gx), round(sess.gy)) == world.cell_of(HUXLEY_FARM) else 19521
        return q == home
    if not ny.enabled('quests') or not sess.char_id:
        return False
    loc_id = getattr(getattr(sess, 'loc', None), 'id', None)
    if q == CAMP_TOYS:
        if loc_id != 36:
            return False
        ending = state.first_done(CHILDREN_ENDS) if state is not None else store.first_done(sess.char_id, CHILDREN_ENDS)
        if ending is None:
            return False
        aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
        return not ledger.claimed(store.db, aid, toy_day_key(time.time()))
    if q in BOOK_NPCS:
        if loc_id not in TREE_LOCATIONS or (q == BOOK_AFRO and loc_id != BOOK_PIER):
            return False
        aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
        if ledger.claimed(store.db, aid, ledger.book_day_key(q == BOOK_BIND, time.time())):
            return False
        return q != BOOK_GOLD or (rescued(store, sess.char_id)
                                  and not ledger.claimed(store.db, aid, BOOK_GOLD_KEY))
    if q == MASQUERADE:
        return loc_id == 41 and costumes_open() and not store.quest_done(sess.char_id, q)
    if q == INTRO:
        # A box from Nubia can still be handed in after leaving the farm.
        active = INTRO in state.active if state is not None else store.has_quest(sess.char_id, INTRO)
        if active:
            return loc_id in TREE_LOCATIONS or loc_id == NUBIA_MARKET
        return loc_id in TREE_LOCATIONS and sess.skill_level() >= (1 if loc_id == HUXLEY_FARM else 6)
    if loc_id == NUBIA_MARKET:
        return False
    if q in YAGA_QUESTS:
        if not YagaWindow.slot(None) or loc_id not in {loc for loc, _ in YAGA_CONTACTS[q]}:
            return False
        if q == YAGA_DAILY or q in YAGA_MILESTONES:
            if not store.quest_done(sess.char_id, YAGA_KEYS):
                return False
            aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
            if q in YAGA_MILESTONES:
                return yaga_milestone_available(store.db, aid, sess.char_id, q)
            return ledger.yaga_next(store.db, aid, time.time()) is not None
        return q == YAGA_STORY or store.quest_done(sess.char_id, q - 1)
    if q == BANANAS:
        import quests
        quest = quests.get(q)
        return (tuple(quest.rew_also) == BANANA_REWARD
                and not store.quest_done(sess.char_id, q)
                and any(store.quest_done(sess.char_id, t) for t in TREATS))
    if q == MANSION_ENTRY:
        import ny27_arena as arena
        import ny27_mansion as mansion
        if getattr(getattr(sess, 'loc', None), 'id', None) != arena.OASIS:
            return False
        return not mansion.entry_error(store, sess, time.time())
    if q in (DAILY_TURN, DAILY_CLAIM):
        import ny27_arena as arena
        loc = getattr(getattr(sess, 'loc', None), 'id', None)
        if q == DAILY_CLAIM:
            return loc in TREE_LOCATIONS and bool(ledger.boxes(store, sess.char_id))
        now = time.time()
        day = ledger.day_of(now)
        return (loc == arena.OASIS and sess.skill_level() >= 6 and
                (bool(ledger.overdue_days(store, sess.char_id, now)) or
                 (arena.gifts(store, sess.char_id, day) == 10 and
                  not ledger.calendar_block(store.db, sess.account['id'], day))))
    if q in (BUNKER_LEAD, BUNKER_READY, BUNKER_CLAIM):
        if getattr(getattr(sess, 'loc', None), 'id', None) != 1448:
            return False
        import ny27_bunker_run as bunker
        if q == BUNKER_CLAIM:
            return bunker.pending(store, sess.char_id) is not None
        return bunker.available(sess, store, q)
    if q == BUNKER_RETURN:
        from ny27_bunker import return_room
        return (getattr(getattr(sess, 'loc', None), 'id', None) == 1448
                and return_room(sess) is not None)
    if q in SNOW_EXCHANGES:
        import ny27_rewards as rewards
        if loc_id not in TREE_LOCATIONS or not ny.enabled('exchange'):
            return False
        if q == TICKET_EXCHANGE and not rewards.gold_ticket(sess.skill_level()):
            return False
        if q == PERMIT_EXCHANGE and not residence.allowed(sess.character(), residence.PERMIT):
            return False
        kind = SNOW_EXCHANGES[q]
        price = rewards.EXCHANGES[kind][0]
        aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
        if rewards.limit_reached(store.db, aid, kind):
            return False
        # Only the short-lived NPC status snapshot is shared. Hand-in always
        # validates the live balance and account limits inside its transaction.
        if state is None:
            return rewards.balance(rewards.keys(store.db, aid, sess.char_id)) >= price
        if not hasattr(state, 'ny_snow_balance'):
            state.ny_snow_balance = rewards.balance(rewards.keys(store.db, aid, sess.char_id))
        return state.ny_snow_balance >= price
    if q == CERT_EXCHANGE:
        import ny27_certificate as cert
        if state is not None and getattr(sess, 'account', None):
            aid = sess.account['id']
        else:
            owner = store.character(sess.char_id)
            if not owner:
                return False
            aid = owner['account_id']
        return cert.exchange_error(store, sess.char_id, aid) is None
    if q in CHILDREN:
        # The first delivered letter binds this hero, even for an old journal
        # containing both choices. Cancellation before delivery writes no history.
        if state is not None:
            ending = state.first_done(CHILDREN_ENDS)
            choice = state.first_done(LETTERS)
        else:
            ending = store.first_done(sess.char_id, CHILDREN_ENDS)
            choice = store.first_done(sess.char_id, LETTERS)
        if ending is not None:
            return False
        if q in LETTERS:
            return choice is None
        return choice == (LETTERS[0] if q <= CHILDREN_ENDS[0] else LETTERS[1])
    if q in TREATS:
        pending = getattr(state, 'ny_pending', None)
        if pending is None:
            pending = treat_balance(store, sess.char_id, sess.skill_level())
            if state is not None:
                state.ny_pending = pending
        return pending[0] == q
    return True


def contact(sess, npc_id, q):
    entry = sess.room.npc(int(npc_id))
    if q == CAMP_TOYS:
        return bool(entry and sess.loc.id == 36 and entry[1] == TOY_CHILD)
    if q in BOOK_NPCS:
        return bool(entry and entry[1] == BOOK_NPCS[q] and
                    (sess.loc.id == BOOK_PIER if q == BOOK_AFRO else sess.loc.id in TREE_LOCATIONS)
                    and (q != BOOK_GOLD or rescued(sess.inv.store, sess.char_id)))
    if q == MASQUERADE:
        return bool(entry and sess.loc.id == 41 and entry[1] == MASK_BOY)
    if q in YAGA_QUESTS:
        return bool(entry and (sess.loc.id, entry[1]) in YAGA_CONTACTS[q])
    # A shared room contains Frost even while hidden from this character.
    # Check committed history on both take and delivery, including the oasis trip.
    if entry and entry[1] == FROST and not rescued(sess.inv.store, sess.char_id):
        return False
    if sess.loc.id == NUBIA_MARKET:
        return bool(entry and entry[1] == SNOWMAN and q == INTRO)
    if entry and entry[1] in (TREE, SNOWMAN, FROST):
        return sess.loc.id in TREE_LOCATIONS
    return entry and (sess.loc.id, entry[1]) in {
        (1448, SNEGUROCHKA), (36, 1977), (36, 426), (36, 423),
        (36, 6547), (41, 425)}


def feast_reward(level):
    rank = ledger.reward_rank(level)
    return [(60100 + rank, 2), (60106 + rank, 2)]


def masquerade_reward(level):
    # One current item per treat, including both distinct XP consumables.
    # Older copies and the permanent bunker vaccine are not seasonal doses.
    rank = ledger.reward_rank(level)
    contents = (*ny.STAT_ITEMS, 60100 + rank, 60106 + rank, 60115, 60124, 60125,
                60118, 60119, ny.ICE_CREAM, ny.ICICLE, ny.FROZEN_TIME)
    return [(tid, 1) for tid in contents]


def yaga_milestone_available(db, aid, cid, q):
    # Each milestone stays with the character who completed that account slot.
    slot, key, _ = YAGA_MILESTONES[q]
    earned = db.execute("SELECT 1 FROM ny27_rewards WHERE account_id=? AND char_id=?"
                        " AND calendar_slot=? AND substr(reward,1,9)='yaga_day_'",
                        (aid, cid, slot)).fetchone()
    return bool(earned) and not ledger.claimed(db, aid, key)


def book_gold(level):
    import progression
    return (1 + sum(level >= threshold for threshold in (9, 12, 15, 17))) * progression.GOLD_OUNCE


def finish(store, cid, q, level, reward):
    if q == CAMP_TOYS:
        aid = ledger.account(store.db, cid)
        now = time.time()
        if (reward or not ny.enabled('quests', now) or store.first_done(cid, CHILDREN_ENDS) is None
                or not ledger.grant_locked(store.db, aid, cid, toy_day_key(now), level)):
            raise ValueError('Invalid or duplicate daily toy delivery')
        return
    if q in BOOK_NPCS:
        aid = ledger.account(store.db, cid)
        now = time.time()
        if not ny.enabled('quests', now) or reward != ([(ny.STORYBOOK, 1)] if q == BOOK_BIND else []):
            raise ValueError('Invalid storybook exchange')
        # Both buyers share the daily limit even if a book was saved yesterday.
        key = ledger.book_day_key(q == BOOK_BIND, now)
        if not ledger.grant_locked(store.db, aid, cid, key, level):
            raise ValueError('Daily storybook limit')
        if q == BOOK_GOLD and not ledger.grant_locked(store.db, aid, cid, BOOK_GOLD_KEY, level):
            raise ValueError('Storybook gold already claimed this season')
        return
    if q == YAGA_TRACK:
        import travel
        marks = store.marks(cid)
        if len(marks) < travel.MARKS_MAX and not any((m['x'], m['y']) == YAGA_CELL for m in marks):
            store.insert_mark_locked(cid, *YAGA_MARK)
    elif q in YAGA_MILESTONES:
        aid = ledger.account(store.db, cid)
        _, key, expected = YAGA_MILESTONES[q]
        if (not YagaWindow.slot(None) or not store.quest_done(cid, YAGA_KEYS)
                or tuple(reward) != expected
                or not yaga_milestone_available(store.db, aid, cid, q)
                or not ledger.grant_locked(store.db, aid, cid, key, level)):
            raise ValueError('Invalid or duplicate Yaga milestone')
    elif q == YAGA_DAILY:
        if reward or not store.quest_done(cid, YAGA_KEYS) or not YagaWindow.slot(None):
            raise ValueError('Invalid Yaga daily')
        ledger.yaga_turn_in_locked(store, cid, level)
    elif q in SNOW_EXCHANGES:
        import ny27_rewards as rewards
        import quests
        expected = [SNOW_ITEMS[q]] if q in SNOW_ITEMS else []
        if q == FEAST_EXCHANGE:
            expected = feast_reward(level)
        elif q == TICKET_EXCHANGE:
            ticket = rewards.gold_ticket(level)
            if not ticket:
                raise ValueError('Missing ticket')
            expected = [(ticket, 1)]
        quest = quests.get(q)
        if (reward != expected
                or quest.rew_afro != (rewards.AFRO_PER_SNOW if q == AFRO_EXCHANGE else 0)
                or quest.rew_gold or quest.has_fee or not ny.enabled('quests')):
            raise ValueError('Unexpected exchange reward')
        rewards.spend_snow(store, cid, level, SNOW_EXCHANGES[q])
    elif q == CERT_EXCHANGE:
        import ny27_certificate as cert
        if reward != [(ny.CERTIFICATE, 1)]:
            raise ValueError('Invalid certificate reward')
        cert.reserve_exchange(store, cid)
    elif q == BANANAS:
        aid = ledger.account(store.db, cid)
        if tuple(reward) != BANANA_REWARD or not ledger.grant_locked(
                store.db, aid, cid, f'banana_snow:{cid}', level):
            raise ValueError('Invalid or duplicate banana reward')
    elif q == RESCUE:
        aid = ledger.account(store.db, cid)
        for key in ('rescue1', 'rescue2'):
            if not ledger.grant_locked(store.db, aid, cid, key, level):
                raise ValueError('Duplicate rescue entitlement')
    elif q in TREATS:
        aid = ledger.account(store.db, cid)
        expected, balance = treat_balance(store, cid, level)
        if q != expected or reward != balance:
            raise ValueError('Invalid rescue reward')
        for key in ('rescue1', 'rescue2'):
            ledger.grant_locked(store.db, aid, cid, key, level)
        # 1 marks the complete bundle. Historical choices stored actual item IDs.
        changed = store.db.execute(
            'UPDATE ny27_rewards SET delivered=1 WHERE account_id=? AND char_id=?'
            ' AND reward IN (?,?,?,?)',
            (aid, cid, 'rescue1', 'rescue2', f'rescue1:{cid}', f'rescue2:{cid}'))
        if changed.rowcount < 2:
            raise ValueError('Missing rescue reward')
        for row in store.quests(cid):
            if row['type'] in TREATS and row['type'] != q:
                store.drop_quest(row['q_id'], cid)


def costumes_open():
    return ny.enabled('quests') and ny.os.getenv('LAVA_NY27_COSTUMES', '1') == '1'


class MasqueradeWindow:
    name = 'ny27_masquerade'

    @staticmethod
    def slot(_):
        return ny.OPEN if costumes_open() else None


class YagaWindow:
    name = 'ny27_yaga'

    @staticmethod
    def slot(_):
        if ny.enabled('quests') and ny.os.getenv('LAVA_NY27_YAGA', '1') == '1':
            return ny.OPEN
        return None


class SouvenirWindow:
    name = 'souvenir_sellers'

    @staticmethod
    def slot(_):
        # A stable slot keeps the same NPC across event boundaries.
        return 1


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
