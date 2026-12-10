"""Stationary caravan camels: a ranged spit and movement-only immobilisation.

The 30 points are raw physical damage before ordinary armour/SP splitting.
This is not a weapon mode: no ammunition, critical roll or optimal-range bonus.
"""
import battle_balance
import mobs
import movement

DAMAGE = 30
REACH = 5.0
INTERVAL = (5.0, 10.0)
DURATION = (3.0, 5.0)
WALK_WINDOW = 1.0
AGGRO_REACH = 1.0


def _present(rc, target):
    return (target is not None and getattr(target, 'is_player', False)
            and not target.dead and target.sess.room is rc.room
            and target.present(rc))


def engaged(rc, camel):
    """Damage retains an attacker; proximity alone needs reachable spit."""
    return (getattr(camel, 'caravan_camel', False)
            and target_for(rc, camel) is not None)


def target_for(rc, camel):
    manager = getattr(rc.room, 'caravans', None)
    if manager is None:
        return None
    members = manager.group_members(rc, camel)
    if camel not in members:
        return None
    attacker = getattr(camel, 'target', None)
    if _present(rc, attacker):
        return attacker
    direct = getattr(camel, 'spit_target', None)
    if _present(rc, direct) and in_reach(rc, camel, direct):
        return direct
    near = rc.nearest_fighter(camel.cell, AGGRO_REACH, camel)
    if near is not None and in_reach(rc, camel, near):
        return near
    return None


def provoke(rc, camel, attacker):
    """Called only for actual HP/SP damage by a player, never an escort shot."""
    manager = getattr(rc.room, 'caravans', None)
    if (getattr(camel, 'caravan_camel', False) and manager is not None
            and _present(rc, attacker) and camel in manager.group_members(rc, camel)):
        # Use native retaliation, including war/enemy frames and departure
        # cleanup. Spit range limits attacks, not remembering real damage.
        if camel.target is not attacker:
            rc.aggro(camel, attacker, retaliation=True)
        if camel.target is attacker:
            camel.spit_target = attacker


def in_reach(rc, camel, target):
    # The same authoritative geometry is checked immediately before the hit.
    import combat
    return (_present(rc, target) and camel.present(rc) and not camel.away
            and mobs.hex_distance(camel.cell, target.cell, rc.room.loc.width)
                <= REACH + movement.TIME_EPSILON
            and combat.shot_wall(rc.room.loc, camel.cell, target.cell) is None)


def immobilize(target, duration, t):
    """Stop the real walked prefix, preserving all accepted action callbacks."""
    if target.dead or t + movement.TIME_EPSILON < getattr(target, 'immobile_until', 0):
        return False
    target.immobile_until = t + duration
    sess = target.sess
    if getattr(sess, 'walk', None) is not None:
        cell = sess.stop_walk()
        sess.cancel_passage()
        # moving=1 makes the existing client handler stop only the walker:
        # no command callback is consumed and the heal/attack bar stays intact.
        sess.send('actionCancel', pos=cell, moving=1)
        if sess.room is not None:
            sess.room.broadcast(('actionCancel', dict(id=target.eid, pos=cell)), exclude=sess)
        target.c_ap()
    else:
        sess.cancel_passage()
    sess.effects.send_list()
    sess.answer('Плевок верблюда сковал ваши движения.', group=3)
    return True


def think(rc, camel, t):
    """One immediate native animal attack; camels never acquire or chase."""
    import combat
    if camel.target is not None and not _present(rc, camel.target):
        rc.mob_release(camel)
    target = target_for(rc, camel)
    if target is None:
        # An untouched camel's proximity response ends outside spit reach.
        if camel.target is not None or getattr(camel, 'spit_target', None) is not None:
            rc.mob_release(camel)
        return
    camel.spit_target = target
    rc.set_ws(True)
    ready = getattr(camel, 'spit_next_at', None)
    if ready is None:
        camel.spit_next_at = t + combat.RNG.uniform(*INTERVAL)
        return
    target_ready = max(getattr(target, 'camel_spit_next_at', 0),
                       getattr(target, 'immobile_until', 0) + WALK_WINDOW)
    if t + movement.TIME_EPSILON < max(ready, target_ready):
        return
    if not in_reach(rc, camel, target):
        return
    interval = combat.RNG.uniform(*INTERVAL)
    camel.spit_next_at = t + interval
    # Shared by both camels, including misses: they cannot alternate shots to
    # evade the interval or replace an active immobilisation with another.
    target.camel_spit_next_at = t + interval
    dist = mobs.hex_distance(camel.cell, target.cell, rc.room.loc.width)
    cone = combat.spread_factor(camel.stats.level, camel.stats.spec) * camel.stats.scatter
    chance = combat.hit_probability(cone, dist, battle_balance.MOB_HIT_CAP)
    killed = False
    if combat.RNG.random() < chance:
        h, s = battle_balance.split(camel, target, DAMAGE, 1, False, target.sp_now(),
                                    ordinary=False)
        # caHit/caMiss are the existing animal animation pair. A camel has no
        # firearm/weapon_oid, so synthesising faAim/faShot would be invalid.
        rc.room.broadcast(('caHit', dict(id=camel.eid, target=target.eid,
                                         dmg=h, sdmg=s, crit=0)))
        rc.hit_landed(camel, target)
        killed = target.apply_damage(h, s)
        rc.push_vitals(target)
        if not killed and immobilize(target, combat.RNG.uniform(*DURATION), t):
            target.camel_spit_next_at = max(target.camel_spit_next_at,
                                           target.immobile_until + WALK_WINDOW)
    else:
        rc.room.broadcast(('caMiss', dict(id=camel.eid, hex=target.cell)))
    rc.after_hostile(camel, target)
    if killed:
        rc.kill(target, camel)
