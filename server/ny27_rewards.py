"""One daily snowflake per account. Reward IDs and choices are server-owned."""
import time

import new_year as ny
import ny27_store as ledger
import storage

# Permanent ownership is distinct from the character wearing the decoration.
PRICES = {'заяц': 2, 'снеговик': 2, 'олень': 2, 'маска': 6, 'шар': 8}
LOOKS = {'мороз': 'moroz_hat', **{k: 'look_' + k for k in PRICES if k != 'шар'}}
ICONS = {'мороз': 'moroz_hat', 'заяц': 'zayac_hat', 'снеговик': 'sneg_hat',
         'олень': 'olen_hat', 'маска': 'helm_Maska_NY_M_LVL_10_Q_mod10Q'}


def keys(db, aid):
    return {r['reward'] for r in db.execute(
        'SELECT reward FROM ny27_rewards WHERE account_id=?', (aid,)).fetchall()}


def balance(owned):
    return sum(k.startswith('day_') for k in owned) - sum(
        cost for label, cost in PRICES.items() if 'look_' + label in owned)


def award(store, cid, level, route, day=None):
    if route not in ('santas', 'guard', 'frost'):
        raise ValueError('Unknown event')
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return False
        aid = ledger.account(store.db, cid)
        now = time.time()
        today = ledger.day_of(now)
        if not ny.enabled('quests', now) or (day is not None and day != today):
            return False
        def give(key):
            return ledger.grant_locked(store.db, aid, cid, key, level)

        if route == 'santas':
            give('santas')
        else:
            give('group')
            give('bunker_badge')
        if give('day_' + str(today)):
            days = sum(k.startswith('day_') for k in keys(store.db, aid))
            key = f'days{days}'
            if key in ledger.TREAT_KEYS or key in ledger.CHOICE_KEYS:
                give(key)
    return True


def collection(store, cid, label, at_snowman):
    with storage.atomic(store.db):
        if not store.lock_quest_character(cid):
            return 'Персонаж недоступен.'
        aid = ledger.account(store.db, cid)
        owned = keys(store.db, aid)
        left = balance(owned)
        if not label:
            opened = [name for name, key in LOOKS.items() if key in owned]
            if 'look_шар' in owned:
                opened.append('Снежный шар')
            if 'bunker_badge' in owned:
                opened.append('Покоритель бункера')
            return f'Снежинки {left}. Коллекция — ' + (', '.join(opened) or 'пусто')
        if label not in (*LOOKS, 'шар', 'снять'):
            return 'Выберите мороз, заяц, снеговик, олень, маска, шар или снять.'
        if label != 'снять' and LOOKS.get(label, 'look_шар') not in owned:
            if label == 'мороз':
                return 'Завершите любую ветку с детьми.'
            if not at_snowman or not ny.enabled('exchange'):
                return 'Обмен доступен у Снеговика до 18.01 в 00:00 МСК.'
            if left < PRICES[label]:
                return f'Нужно {PRICES[label]} снежинок. Осталось {left}.'
            ledger.grant_locked(store.db, aid, cid, 'look_' + label, 0)
            left -= PRICES[label]
        if label == 'шар':
            return f'Снежный шар в коллекции. Осталось {left}.'
        store.db.execute('DELETE FROM ny27_looks WHERE char_id=?', (cid,))
        if label != 'снять':
            store.db.execute('INSERT INTO ny27_looks(char_id, account_id, style) VALUES(?,?,?)',
                             (cid, aid, label))
    return f'Оформление обновлено. Снежинки {left}.'


def style(store, cid):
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
    if action == 'купон':
        import ny27_certificate
        if sess.on_map or sess.room is None or sess.room.ws or sess.inv.trade or sess.combat.in_combat():
            return 'Закройте торговлю и войдите в мирную локацию.'
        return ny27_certificate.use(sess, args[1:])
    if action == 'приз':
        if sess.on_map or sess.room is None or sess.room.ws or sess.inv.trade:
            return 'Закройте торговлю и войдите в мирную локацию.'
        return ledger.claim(sess, args[1:])
    if action == 'коллекция':
        if sess.on_map or sess.room is None or sess.room.ws:
            return 'Откройте коллекцию в мирной локации.'
        if args[1:] == ['шар']:
            return 'Снежный шар — только запись в коллекции, без эффекта. 8 снежинок. /нг коллекция шар да'
        label = 'шар' if args[1:] == ['шар', 'да'] else (args[1] if len(args) == 2 else '')
        msg = collection(store, sess.char_id, label, near(sess, 6540))
        if label:
            sess.ny_icon = style(store, sess.char_id)
            publish_style(sess)
        return msg
    return ('/нг купон — открыть место специализации. У Снегурочки — /нг санты, /нг сдать, /нг страж. В бою — /нг выход. '
            '/нг приз — получить награду. /нг коллекция — баланс. '
            '/нг коллекция мороз — надеть шапку. У Снеговика — заяц, снеговик, олень по 2, '
            'маска 6, шар 8. /нг коллекция снять — снять оформление.')


def publish_style(sess):
    from protocol import Str
    if sess.room is not None:
        for viewer in list(sess.room.players):
            viewer.send('lch', ny_actor=0 if viewer is sess else sess.pid,
                        ny_style=Str(sess.ny_icon or '-'))
