"""Boss participation locks; identity history is resolved outside combat."""
import logging
import math
import time
import weakref

import device_guard
import event_access
import login_history


DURATION = 180
STATUS_REFRESH_SECONDS = 1.0
log = logging.getLogger('lava')
# A failed/uncertain commit must not permit an immediate alternate login.
# Retry these exact deadlines on the next access, never now + DURATION.
PENDING = {}
RECONNECT_GRACE = 300


def _cache(store):
    if not hasattr(store, '_boss_locks'):
        store._boss_locks = {}
        store._boss_sessions = {}
    return store._boss_locks


def _pending_key(key):
    return int(key[1]) if key[0] == 'account' else key


def unbind(store, sess):
    _cache(store)
    for key in getattr(sess, '_boss_keys', ()):
        watchers = store._boss_sessions.get(key)
        if watchers is not None:
            watchers.discard(sess)
            if not watchers:
                store._boss_sessions.pop(key, None)


def bind(store, sess, policy=None, *, history=False):
    """Prepare immutable session keys. Only login/selection requests history."""
    if getattr(sess, '_boss_preparation_failed', False) and not history:
        raise RuntimeError('Boss identity preparation is incomplete')
    try:
        return _bind(store, sess, policy, history=history)
    except Exception:
        unbind(store, sess)
        for field in ('_boss_identity', '_boss_primary', '_boss_keys', '_boss_history_until'):
            if hasattr(sess, field):
                delattr(sess, field)
        sess._boss_preparation_failed = True
        raise


def _bind(store, sess, policy, *, history):
    if not getattr(sess, 'account', None):
        return ()
    owner = sess.account['id']
    identity = (owner, getattr(sess, 'effective_ip', ''), getattr(sess, 'device_id', ''),
                getattr(sess, 'via_gateway', False))
    if not history and getattr(sess, '_boss_identity', None) == identity:
        return sess._boss_keys
    primary = [('account', str(owner))]
    device = identity[2]
    if device_guard.is_valid_device_id(device):
        primary.append(('device', device))
    ip = device_guard.addr_bucket(identity[1])
    address = device_guard.normalize_ip(identity[1])
    login = sess.account['login'] if 'login' in sess.account.keys() else ''
    exempt = policy is not None and policy.is_whitelisted(login, identity[1], store)
    if (policy is not None and address is not None and address.is_loopback
            and not policy.enforce_loopback):
        exempt = True
    if ip and not exempt:
        primary.append(('ip', ip))
    keys = set(primary)
    devices = {}
    if history:
        seen = store.login_devices(owner, time.time() - login_history.RETENTION, last_seen=True)
        devices = {('device', value): at + login_history.RETENTION
                   for value, at in seen.items() if device_guard.is_valid_device_id(value)}
    sess._boss_history_until = {key: until for key, until in devices.items() if key not in keys}
    keys.update(devices)
    unbind(store, sess)
    sess._boss_identity = identity
    sess._boss_primary = tuple(primary)
    sess._boss_keys = tuple(sorted(keys))
    for key in sess._boss_keys:
        try:
            store._boss_sessions.setdefault(key, weakref.WeakSet()).add(sess)
        except TypeError:
            # Lightweight in-process actors need no transport notification.
            pass
    refresh(store, sess)
    sess._boss_preparation_failed = False
    # Learning a device for an account also applies to an older open window
    # of that account. Otherwise it could retain its pre-login history snapshot
    # and keep fighting after a related device acquires a boss lock.
    changed = False
    if history:
        for peer in tuple(store._boss_sessions.get(('account', str(owner)), ())):
            if peer is sess:
                continue
            for key, until in devices.items():
                if key not in peer._boss_primary:
                    peer._boss_history_until[key] = max(until, peer._boss_history_until.get(key, 0))
            extra = devices.keys() - peer._boss_keys
            if extra:
                peer._boss_keys = tuple(sorted(set(peer._boss_keys) | extra))
                for key in extra:
                    store._boss_sessions.setdefault(key, weakref.WeakSet()).add(peer)
                changed = True
    if changed:
        _publish(sess, owner, None)
    return sess._boss_keys


def refresh(store, sess):
    keys = getattr(sess, '_boss_keys', ())
    cache = _cache(store)
    at = time.time()
    if len(keys) == 1 and keys[0][0] == 'account':
        lock = state(store, int(keys[0][1]), at=at)
        rows = [(keys[0], lock)]
    else:
        _retry_pending(store, keys, at)
        found = store.boss_scope_locks(keys, at)
        by_key = {(r['scope_kind'], r['scope_key']):
                  dict(char_id=r['char_id'], deadline=r['deadline']) for r in found}
        rows = [(key, by_key.get(key)) for key in keys]
    for key, row in rows:
        pending = PENDING.get(_pending_key(key))
        if pending and pending['deadline'] > at:
            if row and row['deadline'] > at:
                row = dict(row, deadline=max(row['deadline'], pending['deadline']))
            else:
                row = pending
        if row and row['deadline'] > at:
            cache[key] = row
        else:
            cache.pop(key, None)
    sess.boss_switch_until = deadline(store, sess)


def adopt(store, sess, incoming):
    """A retained body takes the identity already checked before takeover."""
    if (not getattr(sess, 'account', None) or not getattr(incoming, 'account', None)
            or sess.account['id'] != incoming.account['id']
            or getattr(incoming, '_boss_preparation_failed', False)
            or not hasattr(incoming, '_boss_keys')):
        raise RuntimeError('Unverified boss identity takeover')
    unbind(store, sess)
    unbind(store, incoming)
    for field in ('_boss_identity', '_boss_primary', '_boss_keys', '_boss_history_until'):
        setattr(sess, field, getattr(incoming, field))
    sess._boss_preparation_failed = False
    for key in sess._boss_keys:
        store._boss_sessions.setdefault(key, weakref.WeakSet()).add(sess)
    sess.boss_switch_until = deadline(store, sess)


def _retry_pending(store, keys, at):
    groups = {}
    for key in keys:
        pending = PENDING.get(_pending_key(key))
        if pending and pending['deadline'] > at:
            char = pending.get('retry_char_id', pending['char_id'])
            groups.setdefault((char, pending['deadline']), []).append(key)
    for (char, until), batch in groups.items():
        try:
            store.extend_boss_scope_locks(batch, char, until, at)
        except Exception:
            log.exception('Retrying boss scope deadlines failed')
        else:
            for key in batch:
                PENDING.pop(_pending_key(key), None)


def _live_keys(store, sess, now):
    # Match the inclusive SQL history boundary even between hourly prunes.
    history = getattr(sess, '_boss_history_until', None)
    if history:
        expired = {key for key, until in history.items() if until < now}
        if expired:
            sess._boss_keys = tuple(key for key in sess._boss_keys if key not in expired)
            for key in expired:
                del history[key]
                watchers = store._boss_sessions.get(key)
                if watchers is not None:
                    watchers.discard(sess)
                    if not watchers:
                        store._boss_sessions.pop(key, None)
    return getattr(sess, '_boss_keys', ())


def restriction(store, sess, char_id=None):
    """No SQL after session preparation; shared scopes publish into this cache."""
    if not getattr(sess, 'account', None):
        return None
    if not hasattr(sess, '_boss_keys'):
        bind(store, sess)
    char_id = sess.char_id if char_id is None else char_id
    cache = _cache(store)
    at = time.time()
    strict, soft = [], []
    for key in _live_keys(store, sess, at):
        row = cache.get(key)
        if row and row['deadline'] > at and (row['char_id'] is None or row['char_id'] != char_id):
            (soft if key[0] == 'ip' else strict).append(row)
    rows = strict or soft
    return dict(max(rows, key=lambda row: row['deadline']),
                kind='strict' if strict else 'ip') if rows else None


def deadline(store, sess):
    cache = _cache(store)
    now = time.time()
    return max((cache[key]['deadline'] for key in _live_keys(store, sess, now)
                if key in cache and cache[key]['deadline'] > now), default=0)


def affected(store, sess):
    _cache(store)
    return set().union(*(store._boss_sessions.get(key, ())
                         for key in getattr(sess, '_boss_primary', ())), {sess})


def message(until):
    seconds = max(1, math.ceil(until - time.time()))
    return ('Участие в бою с боссом временно ограничено. Осталось: %d мин %02d сек.'
            % divmod(seconds, 60))


def damage_denied(fighter, room, target):
    if not tracks_damage(fighter, room, target):
        return False
    sess = fighter.sess
    lock = restriction(fighter.store, sess)
    if lock is None:
        return False
    # A burst may cross the same protected boss many times; one explanation
    # per second is enough and does not create per-bullet network traffic.
    now = time.time()
    if now >= getattr(sess, '_boss_notice_at', 0):
        sess._boss_notice_at = now + 1
        try:
            sess.answer(message(lock['deadline']))
        except Exception:
            log.exception('Could not send boss participation restriction')
    return True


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
    if dealt <= 0:
        return
    room = getattr(getattr(fighter, 'rc', None), 'room', None)
    if not tracks_damage(fighter, room, target):
        return
    sess = fighter.sess
    bind(fighter.store, sess)
    at = time.time()
    keys = sess._boss_primary
    owner = sess.account['id']
    pending = PENDING.get(owner)
    char_id = (pending.get('retry_char_id', pending['char_id'])
               if pending and pending['deadline'] > at else sess.char_id)
    desired = max([at + DURATION] + [PENDING[_pending_key(key)]['deadline']
                  for key in keys if _pending_key(key) in PENDING])
    try:
        if len(keys) == 1:
            row = fighter.store.extend_boss_switch_lock(owner, char_id, desired, at)
            rows = [dict(row, scope_kind='account', scope_key=str(owner))]
        else:
            rows = fighter.store.extend_boss_scope_locks(keys, char_id, desired, at)
    except Exception:
        log.exception('Saving boss scope deadlines failed')
        try:
            if len(keys) == 1:
                previous = {keys[0]: fighter.store.boss_switch_lock(owner)}
            else:
                previous = {(r['scope_kind'], r['scope_key']): r
                            for r in fighter.store.boss_scope_locks(keys, at)}
        except Exception:
            previous = {key: dict(char_id=None, deadline=desired) for key in keys}
        rows = []
        for key in keys:
            old = PENDING.get(_pending_key(key)) or previous.get(key)
            row = dict(char_id=sess.char_id, deadline=desired)
            if old and old['deadline'] > at:
                row = dict(char_id=old['char_id'], deadline=max(desired, old['deadline']))
                if 'retry_char_id' in old:
                    row['retry_char_id'] = old['retry_char_id']
            if row['char_id'] is None:
                row.setdefault('retry_char_id', char_id)
            PENDING[_pending_key(key)] = row
            rows.append(dict(row, scope_kind=key[0], scope_key=key[1]))
    else:
        for key in keys:
            PENDING.pop(_pending_key(key), None)
    cache = _cache(fighter.store)
    for row in rows:
        cache[row['scope_kind'], row['scope_key']] = dict(
            char_id=row['char_id'], deadline=row['deadline'])
    _publish(sess, sess.account['id'], cache['account', str(sess.account['id'])])


def _publish(sess, owner, lock):
    publish = getattr(sess, 'boss_switch_updated', None)
    if publish is not None:
        try:
            publish(owner, lock)
        except Exception:
            log.exception('Publishing boss switch deadline failed for account %s', owner)


def _bosses(room):
    """The actual boss lifecycle, not its scheduled access/reward window."""
    loc_id = getattr(getattr(room, 'loc', None), 'id', None)
    if loc_id is None or getattr(room, 'key', None) != loc_id:
        return ()
    policy = event_access.configured(loc_id)
    rc = getattr(room, 'combat', None)
    if policy is None or policy.anchor != loc_id or rc is None:
        return ()
    return tuple(m for m in getattr(rc, 'mobs', {}).values()
                 if m.type_id in policy.bosses and not m.away
                 and (m.alive or not getattr(m, '_corpse_done', True)))


def _in_battle(m):
    return (m.target is not None or m.aim is not None
            or bool(getattr(m, 'capture_harm', None)) or not m.alive
            or getattr(m, 'hp', 0) < getattr(m, 'hp_max', 0)
            or getattr(m, 'sp', 0) < getattr(m, 'sp_max', 0))


def live_battle(room):
    return any(_in_battle(m) for m in _bosses(room))


def remember_disconnect(sess):
    room = getattr(sess, 'room', None)
    if room is None or not sess.char_id or sess.on_map:
        return
    visits = getattr(room, '_boss_reconnects', {})
    # A new logout supersedes any previous grace, even during a quiet interval.
    visits.pop(sess.char_id, None)
    bosses = [mob for mob in _bosses(room) if _in_battle(mob)]
    if not bosses:
        return
    now = time.time()
    room._boss_reconnects = {cid: entry for cid, entry in visits.items() if entry[0] > now}
    # Keep the actual capture ledger objects: reset/full regeneration replaces
    # them, so an old grace period never grants entry to a new boss cycle.
    cycle = tuple((mob, getattr(mob, 'capture_harm', None), mob.slot) for mob in bosses)
    room._boss_reconnects[sess.char_id] = (now + RECONNECT_GRACE, cycle)


def reconnect_allowed(sess, room):
    entry = getattr(room, '_boss_reconnects', {}).get(sess.char_id)
    if entry is None or entry[0] <= time.time():
        return False
    current = _bosses(room)
    return any(mob in current and _in_battle(mob) and mob.slot == slot
               and getattr(mob, 'capture_harm', None) is ledger
               for mob, ledger, slot in entry[1])


def entering(sess, store, rooms):
    policy = event_access.configured(sess.loc.id)
    if policy is None:
        return False
    room = rooms.rooms.get(policy.anchor)
    if room is None or not live_battle(room):
        return False
    lock = restriction(store, sess)
    if lock is not None:
        sess._boss_offline_anchor = None
        sess.leave_restricted_location(policy.anchor, message(lock['deadline']))
        return True
    if (getattr(sess, '_boss_offline_anchor', None) == sess.loc.id
            and not reconnect_allowed(sess, room)):
        sess._boss_offline_anchor = None
        sess.leave_restricted_location(policy.anchor,
            'В этой локации уже идёт бой с боссом. Персонаж перенесён на глобальную карту.')
        return True
    return False


def prune_cache(store, now):
    cache = _cache(store)
    for key in tuple(cache):
        if cache[key]['deadline'] <= now:
            del cache[key]
    for key in tuple(PENDING):
        if PENDING[key]['deadline'] <= now:
            del PENDING[key]
    for key in tuple(store._boss_sessions):
        if not store._boss_sessions[key]:
            del store._boss_sessions[key]
