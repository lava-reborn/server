"""Account-wide character-switch delay after real damage to an event boss."""
import logging
import time

import event_access


DURATION = 180
log = logging.getLogger('lava')
# A failed/uncertain commit must not permit an immediate alternate login.
# Retry these exact deadlines on the next access, never now + DURATION.
PENDING = {}


def event_boss(room, target):
    # Mode scenes need only geometry, not a public-world location or room key.
    # Only an explicitly keyed public room can own this world-event policy.
    loc_id = getattr(getattr(room, 'loc', None), 'id', None)
    if loc_id is None or getattr(room, 'key', None) != loc_id:
        return False
    policy = event_access.configured(loc_id)
    return bool(policy is not None and policy.anchor == loc_id
                and policy.kind in ('camp', 'warehouse', 'base')
                and getattr(target, 'type_id', None) in policy.bosses)


def tracks_damage(fighter, room, target):
    """Keep world/account requirements outside the generic damage contract."""
    sess = getattr(fighter, 'sess', None)
    return bool(getattr(fighter, 'is_player', False) and not target.is_player
                and getattr(sess, 'account', None) is not None
                and getattr(sess, 'char_id', None)
                and getattr(sess, 'training_ground', None) is None
                and event_boss(room, target))


def state(store, owner, *, at=None):
    at = time.time() if at is None else at
    pending = PENDING.get(owner)
    if pending is not None:
        if pending['deadline'] <= at:
            PENDING.pop(owner, None)
        else:
            try:
                result = store.extend_boss_switch_lock(
                    owner, pending.get('retry_char_id', pending['char_id']), pending['deadline'], at)
            except Exception:
                log.exception('Retrying boss switch deadline failed for account %s', owner)
                return pending
            PENDING.pop(owner, None)
            return result
    return store.boss_switch_lock(owner)


def blocked(store, owner, char_id, *, at=None):
    at = time.time() if at is None else at
    lock = state(store, owner, at=at)
    return lock if lock and lock['deadline'] > at and (
        lock['char_id'] is None or lock['char_id'] != char_id) else None


def damaged(fighter, target, dealt):
    """Called immediately after actual HP/SP loss, including a lethal hit."""
    if dealt <= 0:
        return
    room = getattr(getattr(fighter, 'rc', None), 'room', None)
    if not tracks_damage(fighter, room, target):
        return
    sess = fighter.sess
    owner = sess.account['id']
    at = time.time()
    desired = dict(char_id=sess.char_id, deadline=at + DURATION)
    pending = PENDING.get(owner)
    if pending is not None and pending['deadline'] > at:
        # A fresh hit resolves a previous uncertain write in the same UPSERT.
        # Retrying the old deadline first would wait/commit twice per attack.
        desired = dict(char_id=pending.get('retry_char_id', pending['char_id']),
                       deadline=max(desired['deadline'], pending['deadline']))
    try:
        lock = fighter.store.extend_boss_switch_lock(
            owner, desired['char_id'], desired['deadline'], at)
    except Exception:
        log.exception('Saving boss switch deadline failed for account %s', owner)
        previous = PENDING.get(owner)
        if previous is None:
            try:
                previous = fighter.store.boss_switch_lock(owner)
            except Exception:
                # With no readable owner, refuse every character until the
                # original write can be resolved, rather than nominate an alt.
                previous = dict(char_id=None, deadline=desired['deadline'])
        lock = dict(previous if previous and previous['deadline'] > at else desired)
        lock['deadline'] = max(lock['deadline'], desired['deadline'])
        if lock['char_id'] is None:
            lock['retry_char_id'] = desired['char_id']
        PENDING[owner] = lock
    else:
        PENDING.pop(owner, None)
    publish = getattr(sess, 'boss_switch_updated', None)
    if publish is not None:
        try:
            publish(owner, lock)
        except Exception:
            # A broken writer must not interrupt landed damage or kill cleanup.
            log.exception('Publishing boss switch deadline failed for account %s', owner)
