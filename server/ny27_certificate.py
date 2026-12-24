"""Personal seasonal purchase. Consumption adds one ordinary permanent slot."""
import time

import inventory
import new_year as ny
import ny27_store as ledger
import progression
import storage

KEY = 'specialization'
FREE = 'specialization_free'
FULL = 'Все места специализаций уже открыты.'


def eligibility(store, cid, aid, key):
    """Limits are per source and account. A spare slot or voucher belongs to one hero."""
    if store.db.execute('SELECT 1 FROM ny27_rewards WHERE account_id=? AND reward=?',
                        (aid, key)).fetchone():
        return ('Сертификат уже приобретён на этом аккаунте.' if key == KEY
                else 'Этот аккаунт уже обменял снежинки на сертификат.')
    char = progression.Character.load(store, cid)
    slots = char.spec_capacity()
    if slots >= len(progression.LEARNABLE):
        return FULL
    if pending(store, cid) or store.items_of(cid, type_id=ny.CERTIFICATE):
        return 'У персонажа уже есть сертификат. Сначала используйте его.'
    if slots < 4 or char.spec_slots < 4:
        return 'Сначала откройте и заполните первые четыре места специализаций.'
    if char.specs_learned() != slots:
        return 'Сначала используйте свободный заряд у преподавателя бесплатно.'
    return None


def reserve(store, owner, price, trade):
    """Caller holds the character lock through payment and item creation."""
    if not ny.enabled('sales') or price != ny.CERT_PRICE:
        return 'Продажа сертификата недоступна.'
    cid = owner["id"]
    aid = ledger.account(store.db, cid)
    reason = eligibility(store, cid, aid, KEY)
    if reason:
        trade.season_quote = None
        return reason
    slot = store.spec_slots(cid) + 1
    if not trade.confirm_season_purchase(cid, ny.CERTIFICATE, (price, slot)):
        return (f'30 G. Только для {owner["name"]}. Место №{slot}. Передать нельзя. '
                'Одна покупка на аккаунт. Для подтверждения повторите покупку через 1–60 секунд.')
    if not ledger.grant_locked(store.db, aid, cid, KEY, 0):
        return 'Сертификат уже приобретён на этом аккаунте.'


def pending(store, cid):
    return store.db.execute(
        'SELECT COUNT(*) AS n FROM ny27_rewards WHERE char_id=? AND reward IN (?,?) AND delivered=0',
        (cid, KEY, FREE)).fetchone()['n']


SNOW_PRICE = 50


def exchange_error(store, cid, aid):
    import ny27_rewards as rewards
    if not ny.enabled('quests') or not ny.enabled('exchange'):
        return 'Обмен закрыт.'
    reason = eligibility(store, cid, aid, FREE)
    if reason:
        return reason
    if rewards.balance(rewards.keys(store.db, aid, cid)) < SNOW_PRICE:
        return 'Этому персонажу нужно 50 снежинок.'
    return None


def reserve_exchange(store, cid):
    # The quest transaction issues the item. The same receipt spends the
    # character's snowflakes and closes the account offer even after use.
    aid = ledger.account(store.db, cid)
    if exchange_error(store, cid, aid) or not ledger.grant_locked(store.db, aid, cid, FREE, 0):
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
                'AND reward IN (?,?) ORDER BY delivered, reward LIMIT 1', (aid, cid, KEY, FREE)).fetchone()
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
            slots = char.spec_capacity()
            if slots >= len(progression.LEARNABLE):
                return FULL
            if char.specs_learned() < slots:
                return (f'Свободных мест — {slots - char.specs_learned()}. Сначала займите свободное место '
                        'у преподавателя бесплатно. Сертификат сохранён.')
            if slots < 4 or char.spec_slots < 4:
                return 'Сначала откройте 4-е место за 30 G. Сертификат сохранён.'
            price = ny.CERT_PRICE if claim['reward'] == KEY else 0
            saving = (char.spec_cost()[1] - price) // progression.GOLD_OUNCE
            if saving <= 0 or char.specs_learned() != slots:
                return 'Скидка недоступна. Сертификат сохранён.'
            now = time.monotonic()
            quote = (cid, row['uniq'], slots, saving, claim['reward'], serial)
            previous, until = sess.__dict__.pop('ny_certificate_quote', (None, 0))
            if (serial is None and args != ['да']) or previous != quote or now >= until:
                sess.ny_certificate_quote = quote, now + 60
                return (f'Открыть место №{slots + 1} без доплаты? Экономия {saving} G. '
                        'Подтвердите в течение минуты — повторите использование.')
            if serial is not None and now < until - 59:
                sess.ny_certificate_quote = quote, until
                return 'Подождите секунду и повторите использование для подтверждения.'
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
