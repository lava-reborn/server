"""Personal snowflakes from the account calendar. Reward IDs and choices are server-owned."""
import asyncio
from contextlib import contextmanager
import logging
import time

import new_year as ny
import ny27_store as ledger
import storage

# Quest-only decorations. Retail hats are ordinary inventory items.
PRICES = {'шар': 8}
TICKET_PRICE = 20
TICKET_LIMIT = 3
AFRO_PER_SNOW = 2500
# Cost and maximum exchanges per account for this season.
EXCHANGES = {'afro': (1, None), 'ticket': (TICKET_PRICE, TICKET_LIMIT),
             'winter_registration': (30, 1), 'winter_permit': (75, 1),
             'frozen_time': (5, 3), 'loot_bag': (10, 3),
             'ice_pack': (2, None), 'feast': (2, None)}
# Minimum character level and ordinary gold lottery quest. Both top Abu
# pools accept level 17, so use the higher-value ticket from level 18.
TICKET_TIERS = ((18, 921), (17, 920), (16, 919), (12, 722), (11, 521), (9, 520), (0, 309))


def gold_ticket(level):
    import quests
    for minimum, qtype in TICKET_TIERS:
        if level >= minimum:
            lottery = quests.get(qtype)
            if lottery and lottery.level <= level <= lottery.max_level:
                (ticket, count), = lottery.wants()
                if count == 1:
                    return ticket
            break
    return None


def remaining_exchanges(db, aid, kind):
    limit = EXCHANGES[kind][1]
    if limit is None:
        return None
    row = db.execute("SELECT COUNT(*) AS used FROM ny27_rewards "
                     "WHERE account_id=? AND substr(reward,1,?)=?",
                     (aid, len(kind) + 1, kind + ':')).fetchone()
    return max(0, limit - row['used'])


def limit_reached(db, aid, kind):
    return remaining_exchanges(db, aid, kind) == 0


def spendable_snow(db, cid, owned):
    import inventory
    banked = db.execute('SELECT COALESCE(SUM(count), 0) AS total FROM items '
                        'WHERE char_id=? AND type_id=? AND slot=?',
                        (cid, ny.SNOWFLAKE, inventory.BANK)).fetchone()['total']
    return balance(owned) - banked


class ExchangeRefused(ValueError):
    """Expected hand-in refusal. Roll back the quest before notifying the player."""


def snow_shortage(db, aid, cid, price, *, owned=None):
    have = spendable_snow(db, cid, keys(db, aid, cid) if owned is None else owned)
    if have < price:
        return f'Не хватает снежинок. Нужно {price}, у тебя {have} в рюкзаке.'
    return None


def spend_snow(store, cid, level, kind):
    """The character lock and account lock serialize repeated seasonal exchanges."""
    aid = ledger.account(store.db, cid)
    if limit_reached(store.db, aid, kind):
        raise ValueError('Seasonal account exchange limit reached')
    owned = keys(store.db, aid, cid)
    prefix = f'{kind}:{cid}:'
    serial = sum(key.startswith(prefix) for key in owned)
    charge = EXCHANGES[kind][0]
    # Store the paid price so a balance rebuild never reprices earlier trades.
    key = f'{prefix}{serial}:{charge}'
    if not ny.enabled('exchange') or charge <= 0:
        raise ValueError('Snowflake exchange unavailable')
    reason = snow_shortage(store.db, aid, cid, charge, owned=owned)
    if reason:
        raise ExchangeRefused(reason)
    if not ledger.grant_locked(store.db, aid, cid, key, level):
        raise ValueError('Duplicate snowflake exchange')


LOOKS = {'маска': 'look_маска'}
ICONS = {'маска': 'helm_Maska_NY_M_LVL_10_Q_mod10Q'}


def keys(db, aid, cid=None):
    if cid is not None:
        return {r['reward'] for r in db.execute(
            'SELECT reward FROM ny27_rewards WHERE account_id=? AND char_id=?', (aid, cid))}
    return {r['reward'] for r in db.execute(
        'SELECT reward FROM ny27_rewards WHERE account_id=?', (aid,)).fetchall()}


def snow_delta(key):
    kind, separator, _ = key.partition(':')
    if separator and kind in EXCHANGES:
        if key.count(':') == 3:
            return -int(key.rsplit(':', 1)[1])
        return -{'ticket': 15, 'winter_permit': 50}.get(kind, EXCHANGES[kind][0])
    if key.startswith('chest:'):
        return 1
    if key.startswith('day_'):
        return 2
    if key.startswith(('santa_snow_', 'yaga_extra_')):
        return 1
    if key.startswith('yaga_day_'):
        return 3
    if key.startswith('yaga_bonus_'):
        return ledger.YAGA_BONUSES.get(key, 0)
    if key.startswith('bunker_snow_'):
        from ny27_bunker import SNOWFLAKES_PER_WIN
        return SNOWFLAKES_PER_WIN
    if key.startswith('camp_toys:'):
        return 2
    if key.startswith('banana_snow:'):
        return 3
    if key.startswith('look_'):
        return -PRICES.get(key[5:], 0)
    import ny27_certificate as cert
    if key == cert.LEGACY_FREE:
        return -50
    return -cert.SNOW_PRICE if key == cert.FREE else 0


def balance(owned):
    return sum(map(snow_delta, owned))


def sync_snow_locked(db, aid, cid):
    # The receipt and its inventory representation always commit together.
    amount = balance(keys(db, aid, cid)) if ny.OPEN <= time.time() < ny.EXPIRY else 0
    if amount < 0:
        raise ValueError('Negative snowflake balance')
    sync_stack_locked(db, cid, ny.SNOWFLAKE, amount)


def sync_gifts_locked(store, cid, now):
    # A partial floor survives midnight. Completed, unclaimed sets each count once.
    import ny27_arena as arena
    import ny27_mansion as mansion
    today = ledger.day_of(now)
    count = 10 * len(ledger.overdue_days(store, cid, now))
    if arena.gifts(store, cid, today) == 10:
        count += 10
    else:
        count += mansion.progress(store, cid, today).bit_count()
    sync_stack_locked(store.db, cid, ny.STOLEN_GIFT, count)


def sync_stack_locked(db, cid, tid, amount):
    import inventory
    if not getattr(db, '_atomic_depth', 0):
        raise RuntimeError('Quest item update outside transaction')
    rows = db.execute('SELECT uniq, count, slot FROM items WHERE char_id=? AND type_id=? ORDER BY uniq',
                      (cid, tid)).fetchall()
    if tid == ny.SNOWFLAKE:
        # The ledger covers both slots. Keep bank deposits intact on login and grants.
        amount -= sum(r['count'] for r in rows if r['slot'] == inventory.BANK)
        if amount < 0:
            raise ValueError('Banked snow exceeds ledger balance')
        rows = [r for r in rows if r['slot'] != inventory.BANK]
    redundant = rows[1:] if amount else rows
    for row in redundant:
        db.execute('DELETE FROM items WHERE uniq=?', (row['uniq'],))
    if not amount:
        return
    fields = inventory.new_fields(tid, amount)
    if fields['count'] != amount:
        raise ValueError('Quest item stack limit exceeded')
    if not rows:
        db.insert('INSERT INTO items(char_id,type_id,root,slot,count) VALUES(?,?,?,?,?)',
                  (cid, tid, fields['root'], inventory.BAG, amount), returning='uniq')
    elif rows[0]['count'] != amount or rows[0]['slot'] != inventory.BAG:
        db.execute('UPDATE items SET count=?,slot=? WHERE uniq=?', (amount, inventory.BAG, rows[0]['uniq']))


def restore_snow(store, cid):
    if not ny.OPEN <= time.time() < ny.EXPIRY:
        return
    with storage.atomic(store.db):
        if store.lock_quest_character(cid):
            sync_snow_locked(store.db, ledger.account(store.db, cid), cid)
            sync_gifts_locked(store, cid, time.time())


@contextmanager
def item_updates(sess, store, types=(ny.SNOWFLAKE,)):
    # Quest sessions buffer these packets until commit. Chat uses committed rows.
    def snapshot():
        return {r['uniq']: r for tid in types
                for r in store.items_of(sess.char_id, type_id=tid)}
    before = snapshot()
    yield
    after = snapshot()
    for uid in before.keys() - after.keys():
        sess.inv.push_status(before[uid], 0)
    for uid, row in after.items():
        if uid not in before:
            sess.inv.push_status(row, 1)
        if uid not in before or before[uid]['count'] != row['count']:
            sess.inv.push_di(row)


def expire_snow(store, online):
    if time.time() < ny.EXPIRY:
        return
    import inventory
    import items
    import ny27_quests as story
    # Ground bags have their own expiry and serial tracking. Only remove owned items here.
    seasonal = (*ny.SEASONAL_PERSONAL, *items.COSTUME_SLOTS)
    where = ' WHERE char_id > 0 AND type_id IN (' + ','.join('?' for _ in seasonal) + ')'
    closed = tuple(q for q in story.TYPES if q not in story.OASIS_EXITS)
    quest_filter = ' WHERE type IN (' + ','.join('?' for _ in closed) + ')'
    with storage.atomic(store.db):
        affected = store.db.execute('SELECT DISTINCT char_id FROM char_quests' + quest_filter, closed).fetchall()
        store.db.execute('DELETE FROM char_quests' + quest_filter, closed)
        marks = store.db.execute('SELECT char_id,idx FROM map_marks WHERE x=? AND y=? AND title=? AND info=?'
                                 ' ORDER BY char_id,idx DESC', story.YAGA_MARK).fetchall()
        for mark in marks:
            store.remove_mark(mark['char_id'], mark['idx'])
        rows = store.db.execute('SELECT * FROM items' + where, seasonal).fetchall()
        store.db.execute('DELETE FROM items' + where, seasonal)
    for row in affected:
        cid = row['char_id']
        store.quests_changed(cid)
        sess = online.by_char.get(cid)
        if sess:
            try:
                sess.cmd_q_list({})
            except Exception:
                logging.getLogger('lava').exception('Seasonal quest refresh failed')
    for cid in {mark['char_id'] for mark in marks}:
        sess = online.by_char.get(cid)
        if sess:
            try:
                sess.send_marks()
            except Exception:
                logging.getLogger('lava').exception('Seasonal map refresh failed')
    changed = {}
    for row in rows:
        sess = online.by_char.get(row['char_id'])
        if sess:
            if row['slot'] in inventory.WEAR_SLOTS:
                changed[row['char_id']] = sess.inv
            try:
                sess.inv.push_status(row, 0)
            except Exception:
                logging.getLogger('lava').exception('Seasonal item removal notification failed')
    for inv in changed.values():
        try:
            inv.refresh_gear()  # also broadcasts a changed full-set appearance
        except Exception:
            logging.getLogger('lava').exception('Seasonal equipment refresh failed')


async def snow_deadline(store, online):
    while True:
        delay = ny.EXPIRY - time.time()
        if delay > 0:
            await asyncio.sleep(min(delay, 3600))
            continue
        try:
            expire_snow(store, online)
            return
        except Exception:
            logging.getLogger('lava').exception('Snowflake expiry failed')
            await asyncio.sleep(30)


def award(store, cid, level, route, day=None):
    if route not in ('santas', 'guard', 'frost'):
        raise ValueError('Unknown event')
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return False
        aid = ledger.account(store.db, cid)
        now = time.time()
        credited = ledger.calendar_days(store.db, aid)
        extra = len(credited) >= ledger.CALENDAR_LIMIT
        if extra and route != 'santas':
            return False
        today = ledger.day_of(now)
        target = today if day is None else day
        if route == 'santas' and ledger.calendar_block(store.db, aid, target):
            return False
        if day is not None and day != today:
            # Only a persisted, complete, unredeemed set can credit a past day.
            if (route != 'santas' or not 0 <= day < min(today, ledger.day_of(ny.CLOSE))
                    or now >= ny.EXPIRY):
                return False
            changed = store.db.execute(
                'UPDATE ny27_gifts SET amount=-1 WHERE char_id=? AND day=? AND amount=10',
                (cid, day))
            if changed.rowcount != 1:
                return False
            today = day
        elif not ny.enabled('quests', now):
            return False
        if route != 'santas':
            ledger.grant_locked(store.db, aid, cid, 'group', level)
            ledger.grant_locked(store.db, aid, cid, 'bunker_badge', level)
        elif extra:
            return ledger.grant_locked(store.db, aid, cid, f'santa_snow_{today}', level)
        ledger.grant_locked(store.db, aid, cid, f'day_{today}', level, slot=len(credited) + 1)
    return True


def recover_gifts(store, cid, level):
    now = time.time()
    if not ny.OPEN <= now < ny.EXPIRY:
        return 0
    days = ledger.overdue_days(store, cid, now)
    return sum(award(store, cid, level, 'santas', day) for day in days)


def collection(store, cid, label, at_snowman):
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return 'Персонаж недоступен.'
        aid = ledger.account(store.db, cid)
        owned = keys(store.db, aid, cid)
        seasonal = ny.enabled('exchange')
        left = spendable_snow(store.db, cid, owned) if seasonal else 0
        if not label:
            opened = [name for name, key in LOOKS.items() if key in owned]
            if 'look_шар' in owned:
                opened.append('Снежный шар')
            if 'bunker_badge' in owned:
                opened.append('Покоритель бункера')
            prefix = f'Снежинки {left}. ' if seasonal else ''
            return prefix + 'Коллекция — ' + (', '.join(opened) or 'пусто')
        if label not in (*LOOKS, 'шар', 'снять'):
            return 'Головные уборы продаются у Ольсена и торговца сувенирами. Команды — маска, шар или снять.'
        if label == 'шар' and not seasonal:
            return 'Сезон закрыт.'
        if label != 'снять' and LOOKS.get(label, 'look_шар') not in owned:
            if not seasonal:
                return 'Сезон закрыт.'
            if label in PRICES:
                if not at_snowman:
                    return 'Подойдите к Снеговику.'
                if left < PRICES[label]:
                    return f'Нужно {PRICES[label]} снежинок. Осталось {left}.'
                if not ledger.grant_locked(store.db, aid, cid, 'look_' + label, 0):
                    return 'Этот сувенир уже получен на аккаунте.'
                left -= PRICES[label]
            else:
                return 'Этот облик пока недоступен.'
        if label == 'шар':
            return f'Снежный шар в коллекции. Осталось {left}.'
        store.db.execute('DELETE FROM ny27_looks WHERE char_id=?', (cid,))
        if label != 'снять':
            store.db.execute('INSERT INTO ny27_looks(char_id, account_id, style) VALUES(?,?,?)',
                             (cid, aid, label))
    return 'Оформление обновлено.' + (f' Снежинки {left}.' if seasonal else '')


def style(store, cid):
    import inventory
    import items
    head = store.items_of(cid, slots=(inventory.HEAD,))
    if head:
        tid = head[0]['type_id']
        return items.catalogue()[tid][1] if tid in items.HEAD_SOUVENIRS else ''
    row = store.db.execute('SELECT style FROM ny27_looks l JOIN characters c'
                           ' ON c.id=l.char_id AND c.account_id=l.account_id WHERE c.id=?',
                           (cid,)).fetchone()
    return ICONS.get(row['style'], '') if row else ''


def near(sess, npc):
    import progression
    return (not sess.on_map and sess.room is not None
            and any(n.type_id == npc and progression.within_reach(
                sess.live_cell(), n.cell, sess.loc.width, sess.loc.height)
                    for n in sess.room.npcs.values()))


def command(sess, store, args):
    if (not sess.char_id or sess.closed or sess.combat.dead
            or getattr(sess, 'training_effects', None) is not None):
        return 'Сейчас недоступно.'
    action = args[0] if args else ''
    if action == 'календарь':
        count = len(ledger.calendar_days(store.db, sess.account['id']))
        return (f'Календарь — {count}/{ledger.CALENDAR_LIMIT}. Любые дни до 1 марта, '
                'одна сдача в сутки на аккаунт. После 25 сдач — по 1 снежинке без комплекта. Сброс в 00:00 МСК.')
    if action == 'купон':
        import ny27_certificate
        if sess.on_map or sess.room is None or sess.room.ws or sess.inv.trade or sess.combat.in_combat():
            return 'Закройте торговлю и войдите в мирную локацию.'
        return ny27_certificate.use(sess, args[1:])
    if action == 'подарок':
        import ny27_gifts
        import ny27_quests
        if sess.on_map or sess.room is None or sess.room.ws or sess.inv.trade or sess.combat.in_combat():
            return 'Закройте торговлю и войдите в мирную локацию.'
        recover_gifts(store, sess.char_id, sess.skill_level())
        return ny27_gifts.command(sess, args[1:], bool(args[1:]) and near(sess, ny27_quests.TREE))
    if action == 'приз':
        if sess.on_map or sess.room is None or sess.room.ws or sess.inv.trade:
            return 'Закройте торговлю и войдите в мирную локацию.'
        recovered = recover_gifts(store, sess.char_id, sess.skill_level())
        message = ledger.claim(sess, args[1:])
        if recovered:
            return f'Зачтено сдач за прошлые дни — {recovered}. ' + message
        return message
    if action == 'коллекция':
        import ny27_quests
        if not sess.on_map and sess.room is not None and not sess.room.ws:
            recover_gifts(store, sess.char_id, sess.skill_level())
        else:
            return 'Откройте коллекцию в мирной локации.'
        if args[1:] == ['шар']:
            if not ny.enabled('exchange'):
                return 'Сезон закрыт.'
            return 'Снежный шар — только запись в коллекции, без эффекта. 8 снежинок. /нг коллекция шар да'
        confirmed = len(args) == 3 and args[2] == 'да'
        label = args[1].replace('ё', 'е') if len(args) == 2 or confirmed else ''
        msg = collection(store, sess.char_id, label, near(sess, ny27_quests.SNOWMAN))
        if label:
            sess.ny_icon = style(store, sess.char_id)
            publish_style(sess)
        return msg
    return ('/нг купон — открыть место специализации. У Снегурочки — /нг санты, /нг сдать. В особняке — /нг дальше, /нг выход. '
            '/нг календарь — прогресс. /нг подарок — коробка дня. /нг приз — получить награду. /нг коллекция — баланс. '
            'У Снеговика — шар за 8 снежинок. /нг коллекция снять — снять оформление.')


def publish_style(sess):
    from protocol import Str
    if sess.room is not None:
        for viewer in list(sess.room.players):
            viewer.send('lch', ny_actor=0 if viewer is sess else sess.pid,
                        ny_style=Str(sess.ny_icon or '-'))
