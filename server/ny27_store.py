"""Account-scoped seasonal purchases and earned, retryable personal rewards."""
import math
import time

import new_year as ny
import storage


def account(db, cid):
    # All callers take the character lock first. Serialize different heroes too.
    if not getattr(db, '_atomic_depth', 0):
        raise RuntimeError('Seasonal write outside transaction')
    lock = ' FOR UPDATE OF a' if storage.using_postgres(db) else ''
    row = db.execute('SELECT a.id FROM characters c JOIN accounts a ON c.account_id=a.id'
                     ' WHERE c.id=?' + lock, (cid,)).fetchone()
    if not row:
        raise ValueError('Missing account')
    return row['id']


def day_of(now):
    return int((now - ny.OPEN) // 86400)


def usage(rows, stat, day):
    same = [r for r in rows if r['stat'] == stat]
    return (sum(r['quantity'] for r in same),
            sum(r['quantity'] for r in same if r['day'] == day))


def quota(db, cid):
    day = day_of(time.time())
    rows = db.execute('SELECT day,stat,quantity FROM ny27_sales s JOIN characters c'
                      ' ON c.account_id=s.account_id WHERE c.id=?', (cid,)).fetchall()
    parts = []
    labels = {'hp': 'HP', 'sp': 'SP', 'ice': 'Мороженое', 'dex': 'Лов', 'str': 'Сил', 'int': 'Инт',
              'per': 'Воспр', 'sta': 'Тел', 'od': 'ОД', 'anti_xp': 'Сосулька', 'drop': 'Мешок',
              'cp_afro': 'Шар', 'ce_afro': 'Кевлар'}
    limits = {d.sale_key: d for d in ny.DOSES.values() if d.gold or d.afro}
    for stat, label in labels.items():
        used, today = usage(rows, stat, day)
        dose = limits[stat]
        if not ny.enabled(ny.sale_channel(dose)):
            continue
        daily = max(0, dose.daily - today)
        if dose.quota is None:
            parts.append(f'{label} {daily} на сегодня')
            continue
        remaining = max(0, dose.quota - used)
        entry = f'{label} {min(daily, remaining)}/{remaining}'
        parts.append(entry)
    return 'НГ · остаток день/сезон · ' + ' · '.join(parts)


def reserve_sale(db, cid, tid, quantity):
    aid = account(db, cid)
    now = time.time()
    dose = ny.DOSES[tid]
    channel = ny.sale_channel(dose)
    if not ny.enabled(channel, now):
        return 'Продажи закрыты.'
    if not dose.afro or quantity < 1:
        return 'Покупка недоступна.'
    day = day_of(now)
    usage_row = db.execute(
        'SELECT COALESCE(SUM(quantity), 0) AS total,'
        ' COALESCE(SUM(CASE WHEN day=? THEN quantity ELSE 0 END), 0) AS today'
        ' FROM ny27_sales WHERE account_id=? AND stat=?', (day, aid, dose.sale_key)).fetchone()
    used, bought_today = usage_row['total'], usage_row['today']
    remaining = dose.daily - bought_today
    if dose.quota is not None:
        remaining = min(remaining, dose.quota - used)
    if 0 < remaining < quantity:
        return f'Сегодня можно купить ещё {remaining} шт.'
    if dose.quota is not None and used >= dose.quota:
        return 'Лимит на сезон исчерпан.'
    if bought_today + quantity > dose.daily:
        next_day = ny.OPEN + (day + 1) * 86400
        if not ny.enabled(channel, next_day):
            return 'Лимит исчерпан. Новых продаж в этом сезоне нет.'
        seconds = next_day - now
        hours, minutes = divmod(math.ceil(seconds / 60), 60)
        parts = [f'{hours} ч' if hours else '', f'{minutes} мин' if minutes else '']
        wait = 'меньше минуты' if seconds < 60 else ' '.join(filter(None, parts))
        return f'Лимит на сегодня исчерпан. До обновления {wait}.'
    db.execute('INSERT INTO ny27_sales(account_id,day,stat,type_id,char_id,quantity) VALUES(?,?,?,?,?,?)'
               ' ON CONFLICT(account_id,day,stat) DO UPDATE SET quantity=ny27_sales.quantity+excluded.quantity',
               (aid, day, dose.sale_key, tid, cid, quantity))
    return None


def grant(db, cid, key, level):
    """Call from the transaction that completes the quest, never from client input."""
    return grant_locked(db, account(db, cid), cid, key, level)


def reward_key(db, aid, cid, key):
    """Old rescue rows belong to their original hero. New claims are personal."""
    if key not in ('rescue1', 'rescue2'):
        return key
    if db.execute('SELECT 1 FROM ny27_rewards WHERE account_id=? AND char_id=? AND reward=?',
                  (aid, cid, key)).fetchone():
        return key
    return f'{key}:{cid}'


CALENDAR_LIMIT = 25
YAGA_LIMIT = 25
YAGA_BONUSES = {'yaga_bonus_15': 10, 'yaga_bonus_20': 15, 'yaga_bonus_25': 20}


def yaga_next(db, aid, now, rows=None):
    if not ny.enabled('quests', now):
        return None
    day = day_of(now)
    if rows is None:
        rows = {r['reward'] for r in db.execute(
            "SELECT reward FROM ny27_rewards WHERE account_id=? AND substr(reward,1,5)='yaga_'", (aid,))}
    if f'yaga_day_{day}' in rows or f'yaga_extra_{day}' in rows:
        return None
    return 1 + sum(k.startswith(('yaga_day_', 'yaga_extra_')) for k in rows)


def yaga_turn_in_locked(store, cid, level):
    """Call only from a completed quest inside the character transaction."""
    aid = account(store.db, cid)
    now = time.time()
    slot = yaga_next(store.db, aid, now)
    if slot is None:
        raise ValueError('Yaga daily already claimed or season closed')
    key = 'yaga_day_' if slot <= YAGA_LIMIT else 'yaga_extra_'
    if not grant_locked(store.db, aid, cid, key + str(day_of(now)), level, slot=slot):
        raise ValueError('Duplicate Yaga day')
    return slot


def book_day_key(binding, now):
    return ('book_bind:' if binding else 'book_sale:') + str(day_of(now))


def claimed(db, aid, key):
    return db.execute('SELECT 1 FROM ny27_rewards WHERE account_id=? AND reward=?',
                      (aid, key)).fetchone() is not None


def calendar_days(db, aid):
    # Opening boxes and spending snowflakes never remove a credited day.
    return {row['reward'] for row in db.execute(
        "SELECT reward FROM ny27_rewards WHERE account_id=? AND substr(reward,1,4)='day_'",
        (aid,))}


def santa_days(db, aid):
    # A repeat after the calendar ends grants snow only, never another box.
    return {int(row['reward'].split('_')[-1]) for row in db.execute(
        "SELECT reward FROM ny27_rewards WHERE account_id=? AND "
        "(substr(reward,1,4)='day_' OR substr(reward,1,11)='santa_snow_')", (aid,))
        if row['reward'].split('_')[-1].isdigit()}


def calendar_block(db, aid, day):
    if day in santa_days(db, aid):
        return 'Подарки уже сданы на аккаунте. Сброс в 00:00 МСК.'
    return None


def reward_rank(level):
    return int(level >= 9) + int(level >= 13) + int(level >= 17)


def grant_locked(db, aid, cid, key, level, *, slot=None):
    """Use the account already locked by account(db, cid) in this transaction."""
    rank = reward_rank(level)
    granted = db.execute('INSERT INTO ny27_rewards(account_id,reward,char_id,rank,calendar_slot) VALUES(?,?,?,?,?)'
                      ' ON CONFLICT(account_id,reward) DO NOTHING',
                      (aid, reward_key(db, aid, cid, key), cid, rank, slot)).rowcount == 1
    if granted:
        import ny27_rewards
        if ny27_rewards.snow_delta(key):
            ny27_rewards.sync_snow_locked(db, aid, cid)
    return granted


# Previously earned choices remain redeemable. New rewards are in the box.
TREAT_DAYS = (2, 5, 8, 11)
CHOICE_DAYS = (3, 6, 9, 12)
TREAT_KEYS = frozenset(f'days{day}' for day in TREAT_DAYS)
CHOICE_KEYS = frozenset(f'days{day}' for day in CHOICE_DAYS)


def choices(key, rank):
    if key in ('nut1', 'nut2', 'nut3'):
        return (60118,)
    pair = ny.FEAST
    if key in ('rescue1', 'rescue2', 'santas', 'group') or key in TREAT_KEYS:
        return pair
    if key in CHOICE_KEYS:
        return pair + (60118, 60119)
    return ()


def deliver(inv, key, tid):
    store, cid = inv.store, inv.char_id
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return None
        aid = account(store.db, cid)
        stored = reward_key(store.db, aid, cid, key)
        row = store.db.execute('SELECT rank FROM ny27_rewards WHERE account_id=? AND reward=?'
                               ' AND char_id=? AND delivered=0', (aid, stored, cid)).fetchone()
        if not row or tid not in choices(key, row['rank']) or time.time() >= ny.EXPIRY:
            return None
        changed = store.db.execute(
            'UPDATE ny27_rewards SET delivered=? WHERE account_id=? AND reward=?'
            ' AND char_id=? AND delivered=0', (tid, aid, stored, cid))
        if changed.rowcount != 1:
            return None
        item = inv.create(tid)
    return item


def overdue_days(store, cid, now):
    if not ny.OPEN <= now < ny.EXPIRY:
        return []
    owner = store.db.execute('SELECT account_id FROM characters WHERE id=?', (cid,)).fetchone()
    if not owner:
        return []
    days = santa_days(store.db, owner['account_id'])
    return [r['day'] for r in store.db.execute(
        'SELECT day FROM ny27_gifts WHERE char_id=? AND amount=10 AND day>=0 AND day<? ORDER BY day',
        (cid, min(day_of(now), day_of(ny.CLOSE)))) if r['day'] not in days]


def boxes(store, cid):
    rows = store.db.execute(
        'SELECT reward,rank,delivered,calendar_slot FROM ny27_rewards r JOIN characters c'
        ' ON c.id=r.char_id AND c.account_id=r.account_id'
        " WHERE r.char_id=? AND r.delivered IN (0,?) AND substr(reward,1,4)='day_'"
        ' ORDER BY delivered DESC, length(reward), reward', (cid, ny.DAILY_GIFT))
    return rows.fetchall()


def pending(store, cid):
    rows = store.db.execute(
        'SELECT reward,rank FROM ny27_rewards r JOIN characters c ON c.account_id=r.account_id'
        ' AND c.id=r.char_id WHERE r.char_id=? AND delivered=0 ORDER BY reward', (cid,))
    pending_rewards = {}
    for row in rows:
        key = row['reward'].removesuffix(f':{cid}')
        options = choices(key, row['rank'])
        if options:
            pending_rewards[key] = options
    return pending_rewards


def claim(session, args):
    inv = session.inv
    if time.time() >= ny.EXPIRY:
        return ny.EXPIRED
    available = pending(inv.store, inv.char_id)
    if not available:
        return 'Нет ожидающих угощений.'
    available = {k: v for k, v in available.items() if not k.startswith('rescue')}
    if not available or (args and args[0] in ('rescue1', 'rescue2')):
        return 'Заберите угощение у Деда Мороза рядом с ёлкой.'
    key = args[0] if args and args[0] in available else next(iter(available))
    if len(args) == 2 and args[1] == 'курочка':
        args = [args[0], 'индейка']
    labels = {'hp': 'индейка', 'sp': 'шампанское', 'od': 'орех', 'drop': 'мешок'}
    menu = {labels[ny.DOSES[tid].stat]: tid for tid in available[key]}
    if len(args) != 2 or args[0] != key or args[1] not in menu:
        keys = ', '.join(available)
        return f'Доступно — {keys}. /нг приз {key} ' + ' или '.join(menu)
    item = deliver(inv, key, menu[args[1]])
    if item is None:
        return 'Награда недоступна или уже получена.'
    inv.push_status(item, 1)
    inv.push_di(item)
    session._quest_status_snapshot = None
    return 'Получено. ' + ny.DOSES[item['type_id']].description()
