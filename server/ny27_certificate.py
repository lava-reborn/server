"""Personal seasonal purchase. Consumption adds one ordinary permanent slot."""
import time

import inventory
import new_year as ny
import ny27_store as ledger
import progression
import storage

KEY = 'specialization'
LEGACY_FREE = 'specialization_free'
SNOW_PRICE = 75
FREE = f'{LEGACY_FREE}:{SNOW_PRICE}'
FULL = 'Все места специализаций уже открыты.'
OTHER = f'Обмен доступен другому персонажу аккаунта со своими {SNOW_PRICE} снежинками.'
FIRST = 'Сначала откройте четыре места для специализаций.'


def capacity(char):
    # Older characters can have learned skills missing from the paid-slot counter.
    return max(char.spec_capacity(), char.specs_learned())


def eligibility(store, cid, aid, key):
    if (exchanged(store.db, aid) if key == FREE else ledger.claimed(store.db, aid, key)):
        return ('Сертификат уже приобретён на этом аккаунте.' if key == KEY
                else 'Этот аккаунт уже обменял снежинки на сертификат.')
    slots = capacity(progression.Character.load(store, cid))
    if slots >= len(progression.LEARNABLE):
        return FULL + (' ' + OTHER if key == FREE else '')
    return FIRST if key == KEY and slots < 4 else None


def on_sale(trader, loc):
    import ny27_quests as story
    return (trader == ny.TREE and loc in story.TREE_LOCATIONS and loc != story.NUBIA_MARKET
            and ny.enabled('treats') and ny.enabled('quests'))


def reserve(store, owner, price, trade):
    """Caller holds the character lock through payment and item creation."""
    if price != ny.CERT_PRICE or not on_sale(trade.trader_type, trade.loc_id):
        return 'Продажа сертификата недоступна.'
    cid = owner["id"]
    aid = ledger.account(store.db, cid)
    reason = eligibility(store, cid, aid, KEY)
    if reason:
        return reason
    if not ledger.grant_locked(store.db, aid, cid, KEY, 0):
        return 'Сертификат уже приобретён на этом аккаунте.'


def pending(store, cid):
    return store.db.execute(
        'SELECT COUNT(*) AS n FROM ny27_rewards WHERE char_id=? AND reward IN (?,?,?) AND delivered=0',
        (cid, KEY, FREE, LEGACY_FREE)).fetchone()['n']


def exchanged(db, aid):
    return ledger.claimed(db, aid, FREE) or ledger.claimed(db, aid, LEGACY_FREE)


def exchange_open(store, cid, aid):
    # A full hero can read and accept the quest. Only a hand-in reserves the account reward.
    return ny.enabled('quests') and ny.enabled('exchange') and not exchanged(store.db, aid)


def exchange_error(store, cid, aid=None):
    import ny27_rewards as rewards
    if not ny.enabled('quests') or not ny.enabled('exchange'):
        return 'Обмен закрыт.'
    if aid is None:
        aid = ledger.account(store.db, cid)
    reason = eligibility(store, cid, aid, FREE)
    if reason:
        return reason
    return rewards.snow_shortage(store.db, aid, cid, SNOW_PRICE)


def reserve_exchange(store, cid):
    # The quest transaction issues the item. The same receipt spends the
    # character's snowflakes and closes the account offer even after use.
    aid = ledger.account(store.db, cid)
    reason = exchange_error(store, cid, aid)
    if reason:
        from ny27_rewards import ExchangeRefused
        raise ExchangeRefused(reason)
    if not ledger.grant_locked(store.db, aid, cid, FREE, 0):
        raise ValueError('Certificate exchange unavailable')


def use(sess, args, *, serial=None):
    inv, cid = sess.inv, sess.char_id
    store = inv.store
    try:
        with storage.atomic(store.db):
            if not store.lock_quest_character(cid):
                return 'Персонаж недоступен.'
            aid = ledger.account(store.db, cid)
            claim = store.db.execute(
                'SELECT reward, delivered FROM ny27_rewards WHERE account_id=? AND char_id=? '
                'AND reward IN (?,?,?) ORDER BY delivered, reward LIMIT 1', (aid, cid, KEY, FREE, LEGACY_FREE)).fetchone()
            if not claim:
                return 'Нужен личный сертификат этого персонажа.'
            if claim['delivered']:
                return 'Сертификат уже использован.'
            row = next((r for r in inv.rows(slots=(inventory.BAG,))
                        if r['type_id'] == ny.CERTIFICATE and r['uniq'] not in inv.locked
                        and (serial is None or r['uniq'] == serial)), None)
            if row is None:
                return 'Положите сертификат в рюкзак.'
            char = progression.Character.load(store, cid)
            slots = capacity(char)
            if slots >= len(progression.LEARNABLE):
                return FULL
            if slots < 4:
                return FIRST
            if serial is None:
                price = ny.CERT_PRICE if claim['reward'] == KEY else 0
                next_price = progression.SPEC_COST.get(slots, progression.SPEC_COST_MAX)[1]
                saving = (next_price - price) // progression.GOLD_OUNCE
                now = time.monotonic()
                quote = (cid, row['uniq'], slots, saving, claim['reward'], serial)
                previous, until = sess.__dict__.pop('ny_certificate_quote', (None, 0))
                if args != ['да'] or previous != quote or now >= until:
                    sess.ny_certificate_quote = quote, now + 60
                    return (f'Открыть место №{slots + 1} без доплаты? Экономия {saving} G. '
                            'Подтвердите в течение минуты — /нг купон да.')
            changed = store.db.execute(
                'UPDATE ny27_rewards SET delivered=1 WHERE account_id=? AND reward=? '
                'AND char_id=? AND delivered=0', (aid, claim['reward'], cid))
            if changed.rowcount != 1:
                return 'Сертификат уже использован.'
            store.save_spec_slots(cid, slots + 1)
            store.delete_item(row['uniq'])
    except storage.CommitError:
        inv.close_after_uncertain_commit()
        return 'Проверьте состояние после входа.'
    sess.character().spec_slots = slots + 1
    if serial is not None:
        inv.ack(inventory.RES_OK)
    inv.push_status(row, 0)
    sess.push_stats()
    return (f'Сертификат использован. Открыто место №{slots + 1}. Получен 1 заряд специализации. '
            'Изучите специализацию у преподавателя бесплатно.')
