"""Native q_st/q_co steps. No client-supplied progress, rank or owner."""
import asyncio
import json
from secrets import randbelow
import time

import storage
import residence
from items import SOUVENIR_SELLERS as OUTFIT_SELLERS
import new_year as ny
import ny27_store as ledger
import ny27_rewards as rewards

TREE, SNEGUROCHKA, SNOWMAN, FROST = ny.TREE, 6539, ny.SNOWMAN, 2435
NAMES = {431: 'Ольсен<br>Амулеты и сувениры', 724: 'Торговец сувенирами', 423: 'Ясин', 425: 'Юсуф',
         426: 'Пекарь Салим', TREE: 'Новогодняя ёлка', SNOWMAN: 'Снеговик', FROST: 'Дед Мороз',
         SNEGUROCHKA: 'Снегурочка', 6547: 'Тарик', 6546: 'Бармалей'}
NUBIA_MARKET = 185
MANSION_TOWN, MANSION_HATCH = 188, 2427
BUNKER_GATE = 4089
BUNKER_DOOR_RES = 2308  # 1f_DVER
ELF_NAME = 'Злобный Эльф'
NAMES.update({BUNKER_GATE: 'Вход в Админпытошную', 2428: 'Холодильник', 2445: 'Канализационный люк',
              2429: 'Злобный Санта', 2431: 'Злобный Санта', 2433: 'Злобный Санта',
              2430: ELF_NAME, 2432: ELF_NAME, 2434: ELF_NAME})
INTRO = 19500
MASQUERADE, MASK_BOY = 19544, 4251
BOOK_BIND, BOOK_GOLD, BOOK_AFRO = 19545, 19546, 19547
CAMP_TOYS, TOY_CHILD = 19548, 423
BOOK_PIER = 41
BOOK_NPCS = {BOOK_BIND: FROST, BOOK_GOLD: FROST, BOOK_AFRO: FROST}
BOOK_GOLD_KEY = 'storybook_gold'
NAMES[MASK_BOY] = 'Парнишка у ёлки'
SPAWNS = {BOOK_PIER: ((30, 60, TREE), (27, 60, SNOWMAN), (33, 61, FROST), (38, 60, MASK_BOY)),
          NUBIA_MARKET: ((38, 90, TREE), (35, 91, SNOWMAN), (41, 91, FROST)),
          255: ((21, 75, TREE), (18, 71, SNOWMAN), (25, 76, FROST)),
          445: ((53, 58, TREE), (49, 59, SNOWMAN), (56, 59, FROST)),
          446: ((31, 40, TREE), (27, 36, SNOWMAN), (34, 41, FROST)),
          ny.SNOW_MAIDEN_OASIS: ((36, 68, BUNKER_GATE),),
          36: ((20, 53, 426), (30, 48, 6547))}
TREE_LOCATIONS = frozenset(loc for loc, group in SPAWNS.items() if any(t == TREE for _, _, t in group))
CERT_EXCHANGE = 19524
BUNKER_RETURN = 19525
BUNKER_SOLO = 19559
BUNKER_BONUSES = {19560: 3, 19561: 5, 19562: 10, 19563: 15}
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
YAGA_OPEN = tuple(range(19564, 19570))
# A single draw per account, stable across preview, cancellation and relog.
def chest_prize(store, cid, q):
    import random
    aid = store.character(cid)['account_id']
    row = store.db.execute("SELECT reward FROM ny27_rewards WHERE account_id=? AND reward LIKE ?",
                           (aid, 'chestseed:%')).fetchone()
    seed = row['reward'] if row else f'legacy:{aid}'
    pool = sorted(t for t, _ in masquerade_reward(0))
    return random.Random(seed).sample(pool, len(YAGA_OPEN))[YAGA_OPEN.index(q)]


YAGA_NEXT = dict(zip((YAGA_KEYS, *YAGA_OPEN[:-1]), YAGA_OPEN))
YAGA_PREV = {q: prev for prev, q in YAGA_NEXT.items()}
YAGA_QUESTS = (YAGA_STORY, YAGA_TRACK, YAGA_KEYS, YAGA_DAILY, *YAGA_MILESTONES, *YAGA_OPEN)
YAGA_HUT = 1450
# Archived scene object sceen_NPC_q_box. Each placement gets its own room ID.
YAGA_CHEST = 4149  # Native 1f_NYGift scene object in both clients.
YAGA_CHESTS = ((23, 48), (22, 57), (24, 66), (40, 66), (42, 57), (41, 48))
CHEST_AT = dict(zip(YAGA_CHESTS, YAGA_OPEN, strict=True))
YAGA_CELL = (5969, 1726)
YAGA_MARK = (*YAGA_CELL, 'Избушка Бабы Яги', 'До 1 марта 2027 г. (МСК)')
OASIS_EXITS = (19521, 19522)
YAGA_SPAWNS = {YAGA_HUT: ((32, 46, YAGA), (27, 51, ANTELOPE),
                          *((x, y, YAGA_CHEST) for x, y in YAGA_CHESTS))}
YAGA_CONTACTS = {
    YAGA_STORY: ((41, TREE), (YAGA_HUT, YAGA)),
    YAGA_TRACK: ((YAGA_HUT, YAGA), (YAGA_HUT, ANTELOPE)),
    YAGA_KEYS: ((YAGA_HUT, ANTELOPE), (YAGA_HUT, YAGA)),
    YAGA_DAILY: ((YAGA_HUT, YAGA),),
    **dict.fromkeys(YAGA_OPEN, ((YAGA_HUT, YAGA_CHEST),)),
    **dict.fromkeys(YAGA_MILESTONES, ((YAGA_HUT, YAGA),)),
}
NAMES.update({YAGA_CHEST: 'Сундук со сказками', YAGA: 'Баба Яга', ANTELOPE: 'Антилопа', 6545: 'Любой моб'})
TICKET_EXCHANGE, AFRO_EXCHANGE = 19542, 19543
PERMIT_EXCHANGE = residence.WINTER_PERMIT
REGISTRATION_EXCHANGE = residence.WINTER_REGISTRATION
TIME_EXCHANGE, BAG_EXCHANGE = 19555, 19556
ICE_EXCHANGE, FEAST_EXCHANGE = 19557, 19558
SNOW_EXCHANGES = {TICKET_EXCHANGE: 'ticket', AFRO_EXCHANGE: 'afro',
                  REGISTRATION_EXCHANGE: 'winter_registration',
                  PERMIT_EXCHANGE: 'winter_permit', TIME_EXCHANGE: 'frozen_time',
                  BAG_EXCHANGE: 'loot_bag', ICE_EXCHANGE: 'ice_pack', FEAST_EXCHANGE: 'feast'}
SNOW_ITEMS = {TIME_EXCHANGE: (ny.FROZEN_TIME, 1), BAG_EXCHANGE: (60119, 1), ICE_EXCHANGE: (60133, 5)}
TYPES = (*range(19500, BANANAS + 1), BUNKER_SOLO, *BUNKER_BONUSES, *YAGA_QUESTS, *SNOW_EXCHANGES, MASQUERADE, *BOOK_NPCS, CAMP_TOYS)
LETTERS = (19501, 19502)
CHILDREN = range(19501, 19511)
CHILDREN_ENDS = (19506, 19510)
CHILDREN_STEPS = (LETTERS, (19503, 19507), (19504, 19508), (19505, 19509), CHILDREN_ENDS)
CHILDREN_ROUTE = {q: i for pair in CHILDREN_STEPS for i, q in enumerate(pair)}
RESCUE = 19511
TO_OASIS = 19520
TREATS = range(19512, TO_OASIS)


MANDARIN_SECONDS = 24 * 60 * 60


def mandarin_deadline(row):
    # Only gathering is timed. Once all 20 were credited in time, a full
    # backpack must not cost the character a completed quest.
    if row['complete']:
        return ny.CLOSE
    return min(row['taken_at'] + MANDARIN_SECONDS, ny.CLOSE)


def mandarin_expired(row):
    return row['type'] == RESCUE and time.time() >= mandarin_deadline(row)


def expire_mandarins_locked(store, cid, qid, inv):
    row = store.quest(qid)
    if row and row['char_id'] == cid and mandarin_expired(row):
        store.drop_quest(qid, cid)
        inv.reclaim_pieces(ny.MANDARIN, ny.MANDARIN_COUNT)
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
        expired = store.lock_quest_character(cid) and expire_mandarins_locked(store, cid, qid, sess.inv)
    if expired:
        sess.cmd_q_list({})
        sess.answer(expiry_notice())


def rescued(store, cid):
    return store.quest_done(cid, RESCUE)


def map_destination(gx, gy):
    # Interceptions keep the underlying terrain. Only direct entry uses the hut.
    import world
    destination = world.location_at(gx, gy)
    if (gx, gy) == YAGA_CELL and destination == world.pack(gx, gy) and YagaWindow.slot(None):
        return YAGA_HUT
    return destination


def chest_quests(loc, cell):
    if loc.id != YAGA_HUT:
        return []
    q = CHEST_AT.get((cell % loc.width, cell // loc.width))
    return [q] if q else []


def visible(sess, type_id, cell=None):
    """Story NPCs follow personal progress even in a shared location."""
    if type_id == YAGA_CHEST:
        if not YagaWindow.slot(None) or sess.loc.id != YAGA_HUT:
            return False
        store, cid = sess.inv.store, sess.char_id
        if store.has_quest(cid, YAGA_KEYS):
            return True
        if not store.account_quest_claimed(cid, (YAGA_KEYS,)):
            return False
        return any(not store.account_quest_claimed(cid, (q,)) for q in
                   (YAGA_OPEN if cell is None else chest_quests(sess.loc, cell)))
    if type_id in (YAGA, ANTELOPE):
        return getattr(getattr(sess, 'loc', None), 'id', None) == YAGA_HUT and bool(YagaWindow.slot(None))
    if type_id != FROST or getattr(getattr(sess, 'loc', None), 'id', None) not in TREE_LOCATIONS:
        return True
    return ny.enabled('quests')


def mark_hut(store, cid):
    import travel
    marks = store.marks(cid)
    if len(marks) < travel.MARKS_MAX and not any((m['x'], m['y']) == YAGA_CELL for m in marks):
        store.insert_mark_locked(cid, *YAGA_MARK)


def navigator_marks(store, cid):
    # Older builds kept this bookmark until March. Preserve edited and personal marks.
    rows = store.marks(cid)
    for m in rows:
        if (m['x'], m['y'], m['title'], m['info']) != YAGA_MARK:
            continue
        if not any(q['type'] in YAGA_QUESTS for q in store.quests(cid)):
            store.remove_mark(cid, m['idx'])
            return store.marks(cid)
        break
    return rows


def show_chests(sess):
    for eid, npc in getattr(sess.room, 'npcs', {}).items():
        if npc.type_id == YAGA_CHEST:
            sess.send('lch', newUser=eid, pos=npc.cell, rtype=npc.root)


def hide_chests(sess):
    # Both callers run inside quest_write, which buffers frames until commit.
    if sess.loc.id == YAGA_HUT:
        for eid, npc in getattr(sess.room, 'npcs', {}).items():
            if npc.type_id == YAGA_CHEST:
                sess.send('lch', lostUser=eid)


YAGA_KEY_PERCENT = 5
YAGA_EVENT_KEY_PERCENT = 25


COLLECTIONS = {RESCUE: ny.MANDARIN, BANANAS: ny.BANANA, YAGA_KEYS: ny.YAGA_KEY}


def drop_collection(rc, sess, cell, *, seasonal=False, keys_only=False, test_keys=False):
    """Materialize personal quest loot once, independent of corpse loot multipliers."""
    import combat
    import inventory
    import quests
    store, cid = rc.store, sess.char_id
    now = time.time()
    if not ny.enabled('quests', now):
        return 0
    candidates = (YAGA_KEYS,) if keys_only else COLLECTIONS
    if not any(store.has_quest(cid, q) for q in candidates):
        return 0
    rows, until = [], {}
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return 0
        held = sess.inv.bag_pieces()
        for task in store.quests(cid):
            q = task['type']
            if q not in candidates or task['complete'] or mandarin_expired(task):
                continue
            tid = COLLECTIONS[q]
            missing = dict(quests.get(q).missing(held)).get(tid, 0)
            if not missing or (q == YAGA_KEYS and not YagaWindow.slot(None)):
                continue
            private = getattr(getattr(rc, 'room', None), 'ny_fight', None)
            reason = ('ny_private:' if private else 'ny_q:') + str(task['q_id'])
            if test_keys and cell in rc.loot:
                # The local test command should not fill the same bag twice.
                missing -= sum(1 for u in rc.loot[cell].uniqs if store.db.execute(
                    'SELECT 1 FROM ground WHERE uniq=? AND drop_owner=? AND drop_reason=?',
                    (u, cid, reason)).fetchone())
                if missing <= 0:
                    continue
            if q == YAGA_KEYS and not test_keys:
                if randbelow(100) >= (YAGA_EVENT_KEY_PERCENT if seasonal else YAGA_KEY_PERCENT):
                    continue
            expires = min(now + combat.LOOT_LIFETIME, mandarin_deadline(task) if q == RESCUE else ny.CLOSE)
            group = {}
            for _ in range(missing if test_keys and q == YAGA_KEYS else 1):
                row = store.create_item(combat.LOOT_OWNER, tid, **inventory.new_fields(tid))
                rows.append(row)
                group[row['uniq']] = expires
            store.lay_down(group, rc.place, cell, drop_owner=cid, drop_reason=reason)
            until.update(group)
    if rows:
        if private:
            private.private_drops.update(until)
        rc.add_to_bag(cell, rows, until)
    return len(rows)


def collection_rows(rows, have):
    import quests
    left = {tid: dict(quests.get(q).missing(have)).get(tid, 0) for q, tid in COLLECTIONS.items()}
    for row in rows:
        tid = row['type_id']
        if tid in left:
            if not left[tid]:
                continue
            left[tid] -= 1
        yield row


def active_drop(store, cid, tid, reason):
    if not reason or not reason.startswith(('ny_q:', 'ny_private:')) or not reason.split(':', 1)[1].isdigit():
        return False
    task = store.quest(int(reason.split(':', 1)[1]))
    return bool(task and task['char_id'] == cid and task['type'] in COLLECTIONS
                and COLLECTIONS[task['type']] == tid and not task['complete']
                and not mandarin_expired(task) and ny.enabled('quests')
                and (tid != ny.YAGA_KEY or YagaWindow.slot(None)))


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
            delivered = ny.FEAST_ALIASES.get(row['delivered'], row['delivered'])
            if delivered in counts:
                counts[delivered] -= 1
    q = active or TREATS.start + rank
    return q, [(item, n) for item, n in counts.items() if n]


def children_state(store, cid):
    import quest_state
    return quest_state.QuestState(store.db, cid, 0, (INTRO, *CHILDREN))


def children_choice(state):
    # Older saves can have progress on both routes. Prefer the furthest hand-in.
    for pair in reversed(CHILDREN_STEPS):
        first = state.first_done(pair)
        if first is not None:
            return pair.index(first)
    return None


def restore_children(inv, store, cid, rows):
    import quests
    state = children_state(store, cid)
    chosen = children_choice(state)
    if chosen is None:
        chosen = CHILDREN_ROUTE[rows[0]['type']]
    keep = {tid for row in rows if CHILDREN_ROUTE[row['type']] == chosen and not state.done(row['type'])
            for tid, _ in quests.get(row['type']).start_obj}
    for row in rows:
        q = row['type']
        if CHILDREN_ROUTE[q] != chosen or state.done(q):
            store.drop_quest(row['q_id'], cid)
            for tid, count in quests.get(q).start_obj:
                if tid not in keep or len(store.items_of(cid, type_id=tid)) > 1:
                    inv.reclaim_pieces(tid, count)
        elif q in LETTERS:
            for tid, count in quests.get(q).start_obj:
                if not store.items_of(cid, type_id=tid):
                    inv.create(tid, count)


# Flash resolves titles from the login preload. Keep shared quest templates immutable.
EXCHANGE_LIMITS = {q: rewards.EXCHANGES[kind][1] for q, kind in SNOW_EXCHANGES.items()}
EXCHANGE_LIMITS[CERT_EXCHANGE] = 1


def exchange_name_id(q, left):
    return 8_210_000 + (q - INTRO) * 100 + (left or 0)


def exchange_titles(quests):
    titles = {}
    for q, limit in EXCHANGE_LIMITS.items():
        if q not in quests:
            continue
        for left in ([None] if limit is None else range(limit + 1)):
            label = 'постоянный обмен' if limit is None else f'обмен {left}/{limit}'
            titles[exchange_name_id(q, left)] = f'{quests[q].name} ({label})'
    if DAILY_CLAIM in quests:
        from quests import START
        body = quests[DAILY_CLAIM].texts[START]
        limit = ledger.CALENDAR_LIMIT
        for n in range(1, limit + 1):
            titles[exchange_name_id(DAILY_CLAIM, n)] = f'<b>Подарок №{n} из {limit}.</b><Br>{body}'
            titles[exchange_name_id(DAILY_CLAIM, limit + n)] = f'<b>Подарков под ёлкой — {n}.</b><Br>{body}'
    return titles


def exchange_left(sess, store, q, state=None):
    """Reuse the account counters for one status burst, never for a hand-in."""
    if EXCHANGE_LIMITS[q] is None:
        return None
    import ny27_certificate as cert
    if state is not None and hasattr(state, 'ny_exchanges'):
        return state.ny_exchanges[q]
    aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
    if state is None:
        if q == CERT_EXCHANGE:
            return int(not cert.exchanged(store.db, aid))
        return rewards.remaining_exchanges(store.db, aid, SNOW_EXCHANGES[q])
    from collections import Counter
    kinds = [SNOW_EXCHANGES[t] for t, limit in EXCHANGE_LIMITS.items() if limit and t != CERT_EXCHANGE]
    filters = ' OR '.join('substr(reward,1,?)=?' for _ in kinds)
    args = [v for k in kinds for v in (len(k) + 1, k + ':')]
    rows = store.db.execute(f"SELECT reward FROM ny27_rewards WHERE account_id=? "
                            f"AND (reward IN (?,?) OR {filters})", (aid, cert.FREE, cert.LEGACY_FREE, *args))
    used = Counter(row['reward'].partition(':')[0] for row in rows)
    state.ny_exchanges = {kind: max(0, limit - used[SNOW_EXCHANGES[kind]])
                          for kind, limit in EXCHANGE_LIMITS.items() if limit and kind != CERT_EXCHANGE}
    state.ny_exchanges[CERT_EXCHANGE] = int(not used[cert.LEGACY_FREE])
    return state.ny_exchanges[q]


def quest_name_id(sess, store, quest, state=None):
    import quests
    q = quest.type
    if q not in EXCHANGE_LIMITS or not sess.char_id:
        return quest.string_id(quests.NAME)
    return exchange_name_id(q, exchange_left(sess, store, q, state))


def reward_preview(sess, store, quest, params):
    """Populate only the outgoing SI. Hand-ins always recompute from committed state."""
    from collections import Counter
    q = quest.type
    pieces = list(zip(quest.rew_obj, quest.num_rew_obj)) + quest.rew_also
    cid = sess.char_id
    if q == BANANAS:
        pieces.append((ny.SNOWFLAKE, rewards.snow_delta(f'banana_snow:{cid}')))
    elif q == CAMP_TOYS:
        pieces.append((ny.SNOWFLAKE, rewards.snow_delta(toy_day_key(time.time()))))
    elif q in YAGA_OPEN:
        pieces = [(chest_prize(store, cid, q), 1), (ny.SNOWFLAKE, 1)]
    elif q in YAGA_MILESTONES:
        amount = rewards.snow_delta(YAGA_MILESTONES[q][1])
        if amount:
            pieces.append((ny.SNOWFLAKE, amount))
    elif q in TREATS:
        active, remaining = treat_balance(store, cid, sess.skill_level())
        if active == q:
            pieces = remaining
    elif q == YAGA_DAILY:
        slot = ledger.yaga_next(store.db, sess.active['account_id'], time.time())
        if slot:
            key = 'yaga_day_' if slot <= ledger.YAGA_LIMIT else 'yaga_extra_'
            pieces.append((ny.SNOWFLAKE, rewards.snow_delta(key)))
    elif q == DAILY_TURN:
        key = 'day_' if len(ledger.calendar_days(store.db, sess.active['account_id'])) < ledger.CALENDAR_LIMIT else 'santa_snow_'
        pieces.append((ny.SNOWFLAKE, rewards.snow_delta(key)))
    elif q == DAILY_CLAIM:
        import ny27_gifts
        boxes = ledger.boxes(store, cid)
        if boxes:
            # Calendar slots belong to the account. A character can have gaps.
            slot = boxes[0]['calendar_slot'] if len(boxes) == 1 else None
            index = slot or ledger.CALENDAR_LIMIT + len(boxes)
            params['start_desc'] = params['finish_desc'] = exchange_name_id(q, index)
            pieces = list(Counter(ny27_gifts.claim_contents(boxes)).items())
    elif q == TICKET_EXCHANGE:
        ticket = rewards.gold_ticket(sess.skill_level())
        if ticket:
            pieces = [(ticket, 1)]
    elif q == FEAST_EXCHANGE:
        pieces = feast_reward(sess.skill_level())
    elif q == BOOK_GOLD:
        params['rew_gold'] = book_gold(sess.skill_level())
    elif q in BUNKER_BONUSES:
        pieces = bunker_bonus(store.db, sess.active['account_id'], cid, q)
    elif q == BUNKER_CLAIM:
        import ny27_bunker_run as bunker
        row = bunker.pending(store, cid)
        if row:
            payout = bunker.rules.BunkerReward(row['victory'], row['level'], row['reward_percent'])
            params['rew_afro'] = payout.afro
            pieces = list(payout.base_supplies)
        else:
            # Until the party forms only the account milestones are known.
            win = bunker.rules.victories(store.db, sess.active['account_id']) + 1
            payout = bunker.rules.BunkerReward(win, sess.skill_level(), bunker.rules.SOLO_REWARD)
        if payout.vaccine_id:
            pieces.append((payout.vaccine_id, 1))
        if payout.snowflakes:
            pieces.append((ny.SNOWFLAKE, payout.snowflakes))
    params['rew_obj'] = [t for t, _ in pieces]
    params['num_rew_obj'] = [n for _, n in pieces]


def toy_day_key(now):
    return f'camp_toys:{ledger.day_of(now)}'


def restore_quest_items(inv, store, cid):
    """Migrate active quests from the journal-only version before the first bag sync."""
    import quests
    if not ny.enabled('quests'):
        return
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return
        rows = store.quests(cid)
        children = [row for row in rows if row['type'] in CHILDREN]
        if children:
            restore_children(inv, store, cid, children)
        for row in rows:
            q = row['type']
            if q == RESCUE and not mandarin_expired(row):
                old = json.loads(row['progress_json']).get('kill_num')
                if old:
                    count = max(0, min(old[0], ny.MANDARIN_COUNT))
                    if count and not store.items_of(cid, type_id=ny.MANDARIN):
                        inv.create(ny.MANDARIN, count)
                    quest = quests.get(q)
                    progress = quest.bag_progress(inv.bag_pieces())
                    store.update_quest(row['q_id'], progress, quest.is_complete(progress))


def book_limit(store, sess, q):
    aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
    if q == BOOK_GOLD and ledger.claimed(store.db, aid, BOOK_GOLD_KEY):
        return 'В этом сезоне на аккаунте уже получили золото за книгу.'
    if ledger.claimed(store.db, aid, ledger.book_day_key(q == BOOK_BIND, time.time())):
        if q == BOOK_BIND:
            return 'Сегодня на этом аккаунте уже собрали книгу.'
        return 'Сегодня на этом аккаунте уже сдали книгу.'


def reward_history(db, aid, prefix, state):
    if state is None:
        return None
    if not hasattr(state, 'ny_rewards'):
        state.ny_rewards = {}
    if prefix not in state.ny_rewards:
        rows = db.execute("SELECT reward, char_id, calendar_slot FROM ny27_rewards "
                          "WHERE account_id=? AND substr(reward,1,?)=?", (aid, len(prefix), prefix))
        state.ny_rewards[prefix] = {row['reward']: row for row in rows}
    return state.ny_rewards[prefix]


def yaga_history(store, cid, state):
    """All account prerequisites for the hut, including pre-claim history."""
    if not hasattr(state, 'ny_yaga_done'):
        types = (YAGA_STORY, YAGA_TRACK, YAGA_KEYS, *YAGA_OPEN)
        slots = ','.join('?' for _ in types)
        rows = store.db.execute(
            f"SELECT a.type FROM account_quest_claims a JOIN characters c ON c.account_id=a.account_id "
            f"WHERE c.id=? AND a.type IN ({slots}) UNION ALL "
            f"SELECT d.type FROM char_quests_done d JOIN characters peer ON peer.id=d.char_id "
            f"JOIN characters c ON c.account_id=peer.account_id WHERE c.id=? AND d.type IN ({slots})",
            (cid, *types, cid, *types))
        state.ny_yaga_done = {row['type'] for row in rows}
    return state.ny_yaga_done


def available(sess, store, q, state=None):
    if q in OASIS_EXITS:
        # Exits stay open after shutdown and never bridge two distant towns.
        if getattr(getattr(sess, 'loc', None), 'id', None) != 1448:
            return False
        import world
        home = 19522 if (round(sess.gx), round(sess.gy)) == world.cell_of(NUBIA_MARKET) else 19521
        return q == home
    if not ny.enabled('quests') or not sess.char_id:
        return False
    loc_id = getattr(getattr(sess, 'loc', None), 'id', None)
    if q in BUNKER_BONUSES:
        return loc_id == ny.SNOW_MAIDEN_OASIS and bool(
            bunker_bonus(store.db, sess.active['account_id'], sess.char_id, q, state))
    if q == TO_OASIS:
        return loc_id in TREE_LOCATIONS and 6 <= sess.skill_level() <= 18
    if q == CAMP_TOYS:
        if loc_id != 36:
            return False
        ending = state.first_done(CHILDREN_ENDS) if state is not None else store.first_done(sess.char_id, CHILDREN_ENDS)
        if ending is None:
            return False
        aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
        return not ledger.claimed(store.db, aid, toy_day_key(time.time()))
    if q in BOOK_NPCS:
        if loc_id not in TREE_LOCATIONS:
            return False
        return (not book_limit(store, sess, q)
                and (q != BOOK_GOLD or store.account_quest_claimed(sess.char_id, (RESCUE,))))
    if q == MASQUERADE:
        return loc_id == 41 and costumes_open() and not store.quest_done(sess.char_id, q)
    if q == INTRO:
        active = INTRO in state.active if state is not None else store.has_quest(sess.char_id, INTRO)
        return loc_id in TREE_LOCATIONS and (active or loc_id == NUBIA_MARKET or sess.skill_level() >= 6)
    if q in YAGA_QUESTS:
        if not YagaWindow.slot(None) or loc_id not in {loc for loc, _ in YAGA_CONTACTS[q]}:
            return False
        def claimed(kind):
            if state is not None:
                return kind in yaga_history(store, sess.char_id, state)
            return store.account_quest_claimed(sess.char_id, (kind,))
        if q in YAGA_OPEN:
            return claimed(YAGA_PREV[q]) and not claimed(q)
        if q == YAGA_DAILY or q in YAGA_MILESTONES:
            if not claimed(YAGA_OPEN[-1]):
                return False
            aid = sess.account['id'] if getattr(sess, 'account', None) else store.character(sess.char_id)['account_id']
            rows = reward_history(store.db, aid, 'yaga_', state)
            if q in YAGA_MILESTONES:
                return yaga_milestone_available(store.db, aid, sess.char_id, q, rows)
            return ledger.yaga_next(store.db, aid, time.time(), rows) is not None
        return q == YAGA_STORY or claimed(q - 1)
    if q == BANANAS:
        import quests
        quest = quests.get(q)
        return (tuple(quest.rew_also) == BANANA_REWARD
                and not (state.done(q) if state is not None else store.quest_done(sess.char_id, q))
                and store.account_quest_claimed(sess.char_id, TREATS))
    if q == MANSION_ENTRY:
        import ny27_mansion as mansion
        if loc_id != MANSION_TOWN:
            return False
        return not mansion.entry_error(store, sess, time.time())
    if q in (DAILY_TURN, DAILY_CLAIM):
        loc = getattr(getattr(sess, 'loc', None), 'id', None)
        if q == DAILY_CLAIM:
            return loc in TREE_LOCATIONS and bool(ledger.boxes(store, sess.char_id))
        now = time.time()
        day = ledger.day_of(now)
        if loc not in TREE_LOCATIONS or not 6 <= sess.skill_level() <= 18:
            return False
        if ledger.overdue_days(store, sess.char_id, now):
            return True
        aid = sess.account['id']
        return not ledger.calendar_block(store.db, aid, day) and not store.db.execute(
            'SELECT 1 FROM char_quests q JOIN characters c ON c.id=q.char_id '
            'WHERE c.account_id=? AND q.type=? AND q.char_id<>?', (aid, DAILY_TURN, sess.char_id)).fetchone()
    if q in (BUNKER_LEAD, BUNKER_READY, BUNKER_CLAIM, BUNKER_SOLO):
        if getattr(getattr(sess, 'loc', None), 'id', None) != 1448:
            return False
        import ny27_bunker_run as bunker
        if q == BUNKER_CLAIM:
            return (bunker.pending(store, sess.char_id) is not None
                    or (6 <= sess.skill_level() <= 18 and bunker.rules.entry_open(time.time())
                        and not bunker.rewarded_today(store, sess)))
        return bunker.available(sess, store, q)
    if q == BUNKER_RETURN:
        from ny27_bunker import return_room
        return (getattr(getattr(sess, 'loc', None), 'id', None) == 1448
                and return_room(sess) is not None)
    if q in SNOW_EXCHANGES:
        if loc_id not in TREE_LOCATIONS or not ny.enabled('exchange'):
            return False
        if q == TICKET_EXCHANGE and not rewards.gold_ticket(sess.skill_level()):
            return False
        if q in residence.QUESTS and not residence.allowed(sess.character(), residence.QUESTS[q]):
            return False
        return exchange_left(sess, store, q, state) != 0
    if q == CERT_EXCHANGE:
        return loc_id in TREE_LOCATIONS and ny.enabled('exchange') and exchange_left(sess, store, q, state) != 0
    if q in CHILDREN:
        if state is None:
            state = children_state(store, sess.char_id)
        if state.done(q):
            return False
        choice = children_choice(state)
        if q in LETTERS:
            return choice is None and not any(t in state.active for t in LETTERS if t != q)
        return choice == CHILDREN_ROUTE[q]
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
                    sess.loc.id in TREE_LOCATIONS
                    and (q != BOOK_GOLD or sess.inv.store.account_quest_claimed(sess.char_id, (RESCUE,))))
    if q == MASQUERADE:
        return bool(entry and sess.loc.id == 41 and entry[1] == MASK_BOY)
    if q in YAGA_OPEN:
        return bool(entry and entry[1] == YAGA_CHEST and q in chest_quests(sess.loc, entry[0]))
    if q in YAGA_QUESTS:
        return bool(entry and (sess.loc.id, entry[1]) in YAGA_CONTACTS[q])
    if q == MANSION_ENTRY:
        return bool(entry and sess.loc.id == MANSION_TOWN and entry[1] == MANSION_HATCH)
    if q == BUNKER_RETURN:
        return bool(entry and sess.loc.id == ny.SNOW_MAIDEN_OASIS and entry[1] in (SNEGUROCHKA, BUNKER_GATE))
    if q in (BUNKER_LEAD, BUNKER_READY, BUNKER_SOLO):
        return bool(entry and sess.loc.id == ny.SNOW_MAIDEN_OASIS and entry[1] == BUNKER_GATE)
    if q in (TO_OASIS, DAILY_TURN):
        return bool(entry and entry[1] == FROST and sess.loc.id in TREE_LOCATIONS)
    if entry and entry[1] == FROST and not sess.inv.store.account_quest_claimed(sess.char_id, (RESCUE,)):
        return False
    if entry and entry[1] in (TREE, SNOWMAN, FROST):
        return sess.loc.id in TREE_LOCATIONS
    return entry and (sess.loc.id, entry[1]) in {
        (1448, SNEGUROCHKA), (36, 1977), (36, 426), (36, 423),
        (36, 6547), (41, 425)}


def feast_reward(level):
    return [(tid, 2) for tid in ny.FEAST]


def masquerade_reward(level):
    # One current item per treat.
    # Older copies and the permanent bunker vaccine are not seasonal doses.
    contents = (*ny.STAT_ITEMS, *ny.FEAST, 60124, 60125,
                60118, 60119, ny.ICE_CREAM, ny.ICICLE, ny.FROZEN_TIME)
    return [(tid, 1) for tid in contents]


def bunker_bonus(db, aid, cid, q, state=None):
    # The level at entry fixes the prize even if the hero levels up before collection.
    from ny27_bunker import BunkerReward
    win = BUNKER_BONUSES[q]
    prefix = f'bunker_due_{win}:'
    rows = reward_history(db, aid, 'bunker_', state)
    key = f'bunker_bonus_{win}'
    if rows is None:
        row = db.execute('SELECT reward FROM ny27_rewards WHERE account_id=? AND char_id=? '
                         'AND substr(reward,1,?)=?', (aid, cid, len(prefix), prefix)).fetchone()
        if not row or ledger.claimed(db, aid, key):
            return []
    else:
        row = next((r for k, r in rows.items() if k.startswith(prefix) and r['char_id'] == cid), None)
        if not row or key in rows:
            return []
    return list(BunkerReward(win, int(row['reward'][len(prefix):]), 100).bonus)


def yaga_milestone_available(db, aid, cid, q, rows=None):
    # Each milestone stays with the character who completed that account slot.
    slot, key, _ = YAGA_MILESTONES[q]
    if rows is not None:
        return key not in rows and any(k.startswith('yaga_day_') and r['char_id'] == cid
                                       and r['calendar_slot'] == slot for k, r in rows.items())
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
    if q in BUNKER_BONUSES:
        aid = ledger.account(store.db, cid)
        if (not ny.enabled('quests') or not reward or reward != bunker_bonus(store.db, aid, cid, q)
                or not ledger.grant_locked(store.db, aid, cid, f'bunker_bonus_{BUNKER_BONUSES[q]}', level)):
            raise ValueError('Invalid or duplicate bunker bonus')
        return
    if q in YAGA_OPEN:
        if (not YagaWindow.slot(None) or not store.account_quest_claimed(cid, (YAGA_PREV[q],))
                or store.quest_done(cid, q) or reward != [(chest_prize(store, cid, q), 1)]
                or not ledger.grant(store.db, cid, f'chest:{q}', level)):
            raise ValueError('Invalid or already opened fairy tale chest')
    elif q == YAGA_KEYS:
        ledger.grant(store.db, cid, f'chestseed:{randbelow(1 << 63)}', level)
    elif q in YAGA_MILESTONES:
        aid = ledger.account(store.db, cid)
        _, key, expected = YAGA_MILESTONES[q]
        if (not YagaWindow.slot(None) or not store.account_quest_claimed(cid, (YAGA_OPEN[-1],))
                or tuple(reward) != expected
                or not yaga_milestone_available(store.db, aid, cid, q)
                or not ledger.grant_locked(store.db, aid, cid, key, level)):
            raise ValueError('Invalid or duplicate Yaga milestone')
    elif q == YAGA_DAILY:
        if reward or not store.account_quest_claimed(cid, (YAGA_OPEN[-1],)) or not YagaWindow.slot(None):
            raise ValueError('Invalid Yaga daily')
        ledger.yaga_turn_in_locked(store, cid, level)
    elif q in SNOW_EXCHANGES:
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
