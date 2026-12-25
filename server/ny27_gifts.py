"""One personal box per credited day. The day token makes retries idempotent."""
import time

import inventory
import new_year as ny
import ny27_store as ledger
import storage

def contents(rank, slot):
    prizes = [*ny.STAT_ITEMS, *ny.FEAST] + [60124, 60125] * 3
    if slot is not None and 1 <= slot <= 10:
        prizes.extend([ny.FROZEN_TIME, ny.FROZEN_TIME, 60119])
        if slot in (5, 10):
            prizes.extend([ny.FROZEN_TIME] + [60118] * (2 if slot == 5 else 5))
    return prizes


def claim_contents(boxes):
    return [tid for box in boxes for tid in contents(box['rank'], box['calendar_slot'])]


def menu(token, count, size):
    return f'Подарков {count}. В комплекте {size} баффов. Открыть — /нг подарок {token}'


def open_locked(inv, request):
    import ny27_runtime
    s = inv.sess
    row = inv.find(request.get('obj'))
    if (not row or row['type_id'] != ny.DAILY_GIFT or row['slot'] != inventory.BAG
            or row['count'] != 1 or row['uniq'] in inv.locked or inv.bank
            or not ny27_runtime.ready(s) or s.on_map or not s.room or s.room.ws):
        inv.ack(inventory.RES_REFUSED)
        return
    result = command(s, [], False, issued=row)
    if result is True:
        inv.ack(inventory.RES_OK)
    else:
        inv.ack(inventory.RES_REFUSED, ny_reason=result)


def command(sess, args, at_tree, *, quest=False, issued=None):
    inv, cid = sess.inv, sess.char_id
    store = inv.store
    created = []
    removed = None
    try:
        with storage.atomic(store.db):
            if not store.lock_quest_character(cid):
                return 'Персонаж недоступен.'
            aid = ledger.account(store.db, cid)
            now = time.time()
            if now >= ny.EXPIRY:
                return ny.EXPIRED
            # day_N is already unique per account. Present the issued box first
            # even if an earlier day is recovered later.
            boxes = ledger.boxes(store, cid)
            if not boxes:
                return 'Нет подарков. Первый зачёт дня даёт один подарок на аккаунт.'
            day = boxes[0]
            token = str(int(day['reward'][4:]) + 1)
            selected = boxes if quest else boxes[:1]
            prizes = claim_contents(selected)
            if issued is not None:
                if day['delivered'] != ny.DAILY_GIFT:
                    return 'Нет выданного подарка.'
                args = [token]
            if not quest and not args:
                prompt = menu(token, len(boxes), len(prizes))
                if day['delivered']:
                    return prompt
                created.append(inv.create(ny.DAILY_GIFT))
                state = ny.DAILY_GIFT
                message = 'Подарок в рюкзаке. ' + prompt
            else:
                if not quest:
                    if not day['delivered']:
                        return 'Сначала получите коробку — /нг подарок.'
                    if args != [token]:
                        return menu(token, len(boxes), len(prizes))
                    if issued is None and now < ny.REMOTE_CLAIM_START and ny.enabled('quests', now) and not at_tree:
                        return 'Подойдите к новогодней ёлке. Подарок сохранён.'
                if day['delivered']:
                    removed = issued or next((r for r in inv.rows(slots=(inventory.BAG,))
                                    if r['type_id'] == ny.DAILY_GIFT and r['uniq'] not in inv.locked), None)
                    if removed is None:
                        return 'Положите новогодний подарок в рюкзак.'
                    store.delete_item(removed['uniq'])
                created = [inv.create(t) for t in prizes]
                state = 1
                slots = sorted(box['calendar_slot'] for box in selected if box['calendar_slot'])
                numbers = ' (№' + ', '.join(map(str, slots)) + ')' if len(slots) == len(selected) else ''
                message = f'Открыто подарков — {len(selected)}{numbers}. Получено усилений — {len(prizes)}.'
                if len(boxes) > len(selected):
                    message += f' Ещё подарков — {len(boxes) - len(selected)}.'
            # Only the first box can have been issued to the backpack.
            keys = [box['reward'] for box in selected]
            marks = ','.join('?' for _ in keys)
            changed = store.db.execute(
                'UPDATE ny27_rewards SET delivered=? WHERE account_id=? AND char_id=?'
                f' AND reward IN ({marks}) AND delivered=CASE WHEN reward=? THEN ? ELSE 0 END',
                (state, aid, cid, *keys, day['reward'], day['delivered']))
            if changed.rowcount != len(keys):
                raise RuntimeError('Daily gift state changed under lock')
    except storage.CommitError:
        inv.close_after_uncertain_commit()
        return 'Проверьте подарок после входа.'
    if removed is not None:
        inv.push_status(removed, 0)
    for row in created:
        inv.push_status(row, 1)
        inv.push_di(row)
    if quest or issued is not None:
        sess.answer(message)
        return True
    return message
