"""Personal seasonal purchase. Consumption adds one ordinary permanent slot."""
import time

import inventory
import new_year as ny
import ny27_store as ledger
import progression
import storage

KEY = 'specialization'
FULL = 'Все места специализаций уже открыты.'


def reserve(store, owner, price, trade):
    """Caller holds the character lock through payment and item creation."""
    if not ny.enabled('sales') or price != ny.CERT_PRICE:
        return 'Продажа сертификата недоступна.'
    cid = owner["id"]
    aid = ledger.account(store.db, cid)
    if progression.Character.load(store, cid).spec_capacity() >= len(progression.LEARNABLE):
        return FULL
    taken = 'Сертификат уже приобретён на этом аккаунте.'
    if store.db.execute('SELECT 1 FROM ny27_rewards WHERE account_id=? AND reward=?',
                        (aid, KEY)).fetchone():
        return taken
    # A fresh stall has no confirmation. Ignore accidental double clicks.
    now = time.monotonic()
    quote = trade.certificate_quote
    if not quote or quote[:2] != (cid, price) or now >= quote[2] + 60:
        trade.certificate_quote = (cid, price, now)
    if now < trade.certificate_quote[2] + 1:
        return (f'30 G. Только для {owner["name"]}. Передать нельзя. '
                'Один на аккаунт. Для подтверждения повторите покупку в течение минуты.')
    trade.certificate_quote = None
    if not ledger.grant_locked(store.db, aid, cid, KEY, 0):
        return taken


def pending(store, cid):
    return store.db.execute(
        'SELECT 1 FROM ny27_rewards WHERE char_id=? AND reward=? AND delivered=0',
        (cid, KEY)).fetchone() is not None


def use(sess, args):
    inv, cid = sess.inv, sess.char_id
    store = inv.store
    try:
        with storage.atomic(store.db):
            if not store.lock_quest_character(cid):
                return 'Персонаж недоступен.'
            aid = ledger.account(store.db, cid)
            claim = store.db.execute(
                'SELECT char_id, delivered FROM ny27_rewards WHERE account_id=? AND reward=?',
                (aid, KEY)).fetchone()
            if not claim or claim['char_id'] != cid:
                return 'Нужен личный сертификат этого персонажа.'
            if claim['delivered']:
                return 'Сертификат уже использован.'
            row = next((r for r in inv.rows(slots=(inventory.BAG,))
                        if r['type_id'] == ny.CERTIFICATE and r['uniq'] not in inv.locked), None)
            if row is None:
                return 'Положите сертификат в рюкзак.'
            char = progression.Character.load(store, cid)
            slots = char.spec_capacity()
            if slots >= len(progression.LEARNABLE):
                return FULL
            if char.specs_learned() < slots:
                return 'Сначала займите свободное место у преподавателя. Сертификат сохранён.'
            if slots < 4 or char.spec_slots < 4:
                return 'Сначала откройте 4-е место за 30 G. Сертификат сохранён.'
            saving = (char.spec_cost()[1] - ny.CERT_PRICE) // progression.GOLD_OUNCE
            if saving <= 0 or char.specs_learned() != slots:
                return 'Скидка недоступна. Сертификат сохранён.'
            now = time.monotonic()
            quote = (cid, row['uniq'], slots, saving)
            previous, until = sess.__dict__.pop('ny_certificate_quote', (None, 0))
            if args != ['да'] or previous != quote or now >= until:
                sess.ny_certificate_quote = quote, now + 60
                return (f'Открыть место №{slots + 1} без доплаты? Экономия {saving} G. '
                        'Подтвердите за минуту — /нг купон да')
            changed = store.db.execute(
                'UPDATE ny27_rewards SET delivered=1 WHERE account_id=? AND reward=? '
                'AND char_id=? AND delivered=0', (aid, KEY, cid))
            if changed.rowcount != 1:
                return 'Сертификат уже использован.'
            store.save_spec_slots(cid, slots + 1)
            store.delete_item(row['uniq'])
    except storage.CommitError:
        inv.close_after_uncertain_commit()
        return 'Проверьте состояние после входа.'
    sess.character().spec_slots = slots + 1
    inv.push_status(row, 0)
    sess.push_stats()
    return 'Место открыто. Выберите специализацию у преподавателя бесплатно.'
