"""One access policy for scheduled world events, independent of entry route.

Cities remain open. Only named event rooms and linked base interiors acquire
an upper-level gate. A warehouse's minimum capture level is not an entry gate.
"""
from dataclasses import dataclass, replace
from functools import lru_cache
import json
from pathlib import Path

import bosses
import events
import holdings
import world


@dataclass(frozen=True)
class Policy:
    anchor: int
    title: str
    max_level: int | None
    bosses: frozenset
    kind: str
    owner_only: bool = False


@lru_cache(maxsize=1)
def camps():
    rows = json.loads((Path(__file__).resolve().parents[1] / 'data/event_access.json')
                      .read_text(encoding='utf-8'))['camps']
    result = {}
    for row in rows:
        limit = row['max_level']
        if limit is not None and (type(limit) is not int or not 0 <= limit <= 20):
            raise ValueError('Invalid event upper level')
        for loc in row['locations']:
            loc = int(loc)
            if loc in result or holdings.site_at(loc) is not None:
                raise ValueError('Overlapping event room: %s' % loc)
            result[loc] = Policy(loc, str(row['title']), limit,
                                 frozenset(map(int, row['bosses'])), 'camp')
    return result


def configured(loc_id):
    if loc_id is None:
        return None
    site = holdings.site_at(loc_id)
    if site is not None:
        return Policy(site.loc, site.title, site.entry_max_level,
                      frozenset((site.boss,)), site.kind)
    return camps().get(loc_id)


def _live_battle(policy, room):
    rc = getattr(room, 'combat', None)
    if rc is None or getattr(room, 'key', room.loc.id) != room.loc.id:
        return False
    return any(m.type_id in policy.bosses and not m.away
               and (m.alive and (m.target is not None or m.aim is not None)
                    or not m.alive and not getattr(m, '_corpse_done', True))
               for m in rc.mobs.values())


def distribution(policy, now):
    if policy.kind != 'warehouse':
        return False
    site = holdings.site_at(policy.anchor)
    return events.quest_open(site.gold_quest, carried=True, now=now)


def _distribution_policy(policy):
    # Abu's distribution is public. Gold ownership/rights are enforced by
    # the separate reward transaction, not by room access.
    if policy.anchor == holdings.site('wh_ah_center').loc:
        return None
    # Keep Dongola's existing interception protection during distribution.
    halfa = holdings.site_at(policy.anchor).key in ('wh_sever', 'wh_vostok', 'wh_ug')
    return replace(policy, owner_only=True) if halfa else policy


def active(store, loc_id, *, rooms=None, room=None, now=None):
    """The active policy, including overtime and durable post-kill protection.

    The registry is inspected without creating a room or spawning its actors.
    A scheduled window stays protected even after an early boss kill. Bases
    retain their existing immediate unlock on the master's committed death.
    """
    if room is not None and getattr(room, 'key', room.loc.id) != room.loc.id:
        return None
    policy = configured(loc_id)
    if policy is None:
        return None
    now = bosses.clock() if now is None else now
    site = holdings.site_at(loc_id)
    if site is not None and site.kind == 'base':
        return policy if holdings.capture_active(store, site, now) else None
    if distribution(policy, now):
        return _distribution_policy(policy)
    if any(bosses.keeps_hours(t, policy.anchor)
           and bosses.slot_of(t, now, policy.anchor) is not None for t in policy.bosses):
        return policy
    if room is None and rooms is not None:
        room = rooms.rooms.get(policy.anchor)
    if room is not None and _live_battle(policy, room):
        return policy
    if store.event_reward_deadline(policy.anchor) > now:
        return policy
    return None


def denied(store, loc_id, level, *, char_id=None, **context):
    configured_policy = configured(loc_id)
    if configured_policy is None:
        return None
    if configured_policy.kind == 'warehouse':
        now = context.get('now')
        if now is None:
            now = bosses.clock()
            context['now'] = now
        room = context.get('room')
        if (distribution(configured_policy, now)
                and (room is None or getattr(room, 'key', loc_id) == loc_id)):
            policy = _distribution_policy(configured_policy)
            if policy is None or not policy.owner_only:
                return None
            site = holdings.site_at(loc_id)
            held = holdings.holder(store, site, now)
            return (None if char_id and holdings.member_of(store, held, char_id)
                    else policy)
    # Most AI candidates are eligible. Their presence cannot depend on the
    # clock, ownership or loot checkpoints: avoid those reads per mob/target.
    if (configured_policy.max_level is None
            or level <= configured_policy.max_level):
        return None
    policy = active(store, loc_id, **context)
    return (policy if policy is not None and policy.max_level is not None
            and level > policy.max_level else None)


def message(policy):
    if policy.owner_only:
        return 'Во время дележа добычи на склад допускается только клан-владелец.'
    if policy.max_level is not None:
        return 'Во время события здесь могут находиться персонажи до %d-го уровня.' % policy.max_level
    return ''


def evict(rc):
    room = rc.room
    if not room.players or getattr(room, 'key', room.loc.id) != room.loc.id:
        return
    policy = active(rc.store, room.loc.id, room=room)
    if policy is None:
        return
    held = (holdings.holder(rc.store, holdings.site_at(policy.anchor))
            if policy.owner_only else None)
    for sess in list(room.players):
        if not sess.char_id:
            continue
        blocked = (not holdings.member_of(rc.store, held, sess.char_id) if policy.owner_only
                   else policy.max_level is not None and sess.skill_level() > policy.max_level)
        if blocked:
            sess.leave_restricted_event(policy)


def protect_rewards(rc, mob, seconds):
    """Commit the access deadline before loot can become visible on the ground."""
    policy = configured(rc.room.loc.id)
    if (policy is None or policy.kind == 'base' or getattr(mob, 'type_id', None) not in policy.bosses
            or getattr(rc.room, 'key', rc.room.loc.id) != rc.room.loc.id):
        return
    rc.store.protect_event_rewards(policy.anchor, bosses.clock() + seconds)


def interception_blocked(store, gx, gy, rooms):
    import math
    return active(store, world.location_at(math.floor(gx), math.floor(gy)), rooms=rooms) is not None


def check():
    """Fail before sockets open if a protected camp loses its real boss."""
    for loc_id, policy in camps().items():
        loc = world.location(loc_id)
        types = {ty for _cell, ty in loc.spawns}
        types.update(int(row['type']) for row in world.placements().get(loc_id, ()))
        if not types.intersection(policy.bosses):
            raise ValueError('Protected camp %s has no configured boss' % loc_id)
