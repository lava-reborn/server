"""Account-scoped seasonal purchases and earned, retryable personal rewards."""
from datetime import datetime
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
    return (len(same), any(r['day'] == day for r in same),
            sum(ny.DOSES[r['type_id']].plus for r in same))


def quota(db, cid):
    day = day_of(time.time())
    rows = db.execute('SELECT day,stat,type_id FROM ny27_sales s JOIN characters c'
                      ' ON c.account_id=s.account_id WHERE c.id=?', (cid,)).fetchall()
    left = 3 - sum(r['day'] == day for r in rows)
    parts = []
    labels = {'hp': 'HP', 'sp': 'SP', 'dex': 'Лов', 'str': 'Сил', 'int': 'Инт',
              'od': 'ОД', 'cp': 'Крит', 'ce': 'Антикрит', 'xp': 'Опыт', 'drop': 'Мешок'}
    limits = {d.stat: d.quota for d in ny.DOSES.values() if d.gold}
    for stat, label in labels.items():
        used, today, plus = usage(rows, stat, day)
        remaining = limits[stat] - used
        entry = f'{label} {int(bool(left and remaining and not today))}/{remaining}'
        if stat in ('hp', 'sp'):
            entry += f' (+{min(remaining, 2-plus)})'
        parts.append(entry)
    return f'НГ · сегодня {left}/3. Остаток день/сезон (+Плюс) · ' + ' · '.join(parts)


def reserve_sale(db, cid, tid, quantity, *, trade, price, name):
    aid = account(db, cid)
    now = time.time()
    if not ny.enabled('sales', now):
        return 'Продажи закрыты.'
    dose = ny.DOSES[tid]
    if not dose.gold or quantity != 1:
        return 'Доступна одна доза каждого вида в сутки.'
    day = day_of(now)
    rows = db.execute('SELECT day,stat,type_id FROM ny27_sales WHERE account_id=?',
                      (aid,)).fetchall()
    used, bought_today, plus = usage(rows, dose.stat, day)
    today = [r for r in rows if r['day'] == day]
    if used >= dose.quota:
        return f'Лимит сезона {dose.quota}/{dose.quota}.'
    if dose.plus and plus >= 2:
        return '«Плюс» 2/2 за сезон.'
    if len(today) >= 3 or bought_today:
        next_day = ny.OPEN + (day + 1) * 86400
        if next_day >= ny.CLOSE:
            return 'Лимит исчерпан. Новых продаж в этом сезоне нет.'
        reason = 'Лимит 3/3.' if len(today) >= 3 else 'Уже куплено.'
        return reason + datetime.fromtimestamp(next_day, ny.MSK).strftime(' Снова %d.%m в 00:00 МСК.')
    if not trade.confirm_season_purchase(cid, tid, price):
        extra = ' Плюс до 2.' if dose.plus else ''
        return (f'{price / 100:.2f} G. Только для {name}. Передать нельзя. '
                f'На аккаунт 1 в сутки, {dose.quota} за сезон.{extra} Всего 3 баффа в сутки. '
                'Активировать до 01.03.27 00:00 МСК. Повторите покупку за 60 с.')
    db.execute('INSERT INTO ny27_sales(account_id,day,stat,type_id,char_id) VALUES(?,?,?,?,?)',
               (aid, day, dose.stat, tid, cid))
    return None


def grant(db, cid, key, level):
    """Call from the transaction that completes the quest, never from client input."""
    return grant_locked(db, account(db, cid), cid, key, level)


def grant_locked(db, aid, cid, key, level):
    """Use the account already locked by account(db, cid) in this transaction."""
    rank = int(level >= 9) + int(level >= 13) + int(level >= 17)
    return db.execute('INSERT INTO ny27_rewards(account_id,reward,char_id,rank) VALUES(?,?,?,?)'
                      ' ON CONFLICT(account_id,reward) DO NOTHING',
                      (aid, key, cid, rank)).rowcount == 1


TREAT_DAYS = (2, 5, 8, 11)
CHOICE_DAYS = (3, 6, 9, 12)
TREAT_KEYS = frozenset(f'days{day}' for day in TREAT_DAYS)
CHOICE_KEYS = frozenset(f'days{day}' for day in CHOICE_DAYS)


def choices(key, rank):
    if key in ('nut1', 'nut2', 'nut3'):
        return (60120,)
    pair = (60100 + rank, 60106 + rank)
    if key in ('rescue1', 'rescue2', 'santas', 'group') or key in TREAT_KEYS:
        return pair
    if key in CHOICE_KEYS:
        return pair + (60118, 60119)
    return ()


def deliver(inv, key, tid):
    import items
    store, cid = inv.store, inv.char_id
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return None
        aid = account(store.db, cid)
        row = store.db.execute('SELECT rank FROM ny27_rewards WHERE account_id=? AND reward=?'
                               ' AND char_id=? AND delivered=0', (aid, key, cid)).fetchone()
        if (not row or tid not in choices(key, row['rank']) or time.time() >= ny.EXPIRY
                or inv.total_weight() + items.params_of(tid)['weight'] > inv.carry_limit()):
            return None
        item = inv.create(tid)
        store.db.execute('UPDATE ny27_rewards SET delivered=? WHERE account_id=? AND reward=?',
                         (tid, aid, key))
    return item


def reminder(store, cid, now):
    left = ny.EXPIRY - now
    if not 0 < left <= 7 * 86400:
        return None
    key = 'notice1' if left <= 86400 else 'notice7'
    marks = ','.join('?' for _ in ny.DOSES)
    # Only the current hero should receive a notice about their personal items.
    if not store.db.execute('SELECT 1 FROM items WHERE char_id=? AND type_id IN ('
                            + marks + ') LIMIT 1', (cid, *ny.DOSES)).fetchone():
        return None
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid) or not grant(store.db, cid, key, 0):
            return None
    return 'Новогодние баффы можно активировать до 01.03.2027 00:00 МСК.'


def pending(store, cid):
    rows = store.db.execute(
        'SELECT reward,rank FROM ny27_rewards r JOIN characters c ON c.account_id=r.account_id'
        ' AND c.id=r.char_id WHERE r.char_id=? AND delivered=0 ORDER BY reward', (cid,))
    return {r['reward']: choices(r['reward'], r['rank']) for r in rows
            if choices(r['reward'], r['rank'])}


def claim(session, args):
    inv = session.inv
    if time.time() >= ny.EXPIRY:
        return ny.EXPIRED
    available = pending(inv.store, inv.char_id)
    if not available:
        return 'Нет ожидающих угощений.'
    if ny.enabled('quests'):
        available = {k: v for k, v in available.items() if not k.startswith('rescue')}
        if not available:
            return 'Заберите угощение у Деда Мороза рядом с ёлкой.'
    key = next(iter(available))
    labels = {'hp': 'курочка', 'sp': 'шампанское', 'xp': 'орех', 'drop': 'мешок'}
    menu = {labels[ny.DOSES[tid].stat]: tid for tid in available[key]}
    if len(args) != 2 or args[0] != key or args[1] not in menu:
        return f'Осталось {len(available)}. /нг приз {key} ' + ' или '.join(menu)
    item = deliver(inv, key, menu[args[1]])
    if item is None:
        return 'Проверьте место в рюкзаке и доступность награды.'
    inv.push_status(item, 1)
    inv.push_di(item)
    session._quest_status_snapshot = None
    return 'Получено. ' + ny.DOSES[item['type_id']].description()
