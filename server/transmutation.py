"""Owner-approved Transmutation: native figures, fixed chief roll, shared dig.

The caravan manager owns the shared encounter generation/CAS. Ordinary quest
transactions own inputs, player history and rewards; no separate gold payout.
"""
import secrets


FIGURES = (4167, 4302, 4790, 4791, 4792)
CHIEFS = frozenset((1929, 1934, 1939, 1944))
FIGURE_CHANCE = 0.50
SHARDS = 5268
EYE = 5267
ASTROBLEMA = 2457
PRIEST = 2041
ALTAR = 2042
TRANSMUTATION = 18460
ENTRANCE = 18461
REENTRY = 18462
ENTRANCES = (ENTRANCE,)
REENTRIES = (REENTRY,)
EXCAVATION = 18463
NECROPOLIS = 277
NECROPOLIS_CELL = (6037, 2068)
TOMB = 716
TOMBS = (TOMB,)
REWARD_GOLD = 300  # Three ounces, 100 server units each.

QUEST_LEVEL = 15  # Owner's explicit quest-level recollection.
GUARDS = frozenset((2038, 2039))
KHOPESH = 5269
KHOPESH_CHANCES = {2038: 0.02, 2039: 0.05}


def identity(room):
    """Stable per-character native scene; its ground survives the day reset."""
    key = getattr(room, 'key', None)
    if (isinstance(key, tuple) and len(key) == 3 and key[0] == TOMB
            and all(type(value) is int for value in key)
            and key[1] > 0 and key[2] == 0):
        return key[1]
    return None


def room_key(sess):
    return (TOMB, int(sess.char_id), 0) if sess.char_id and sess.loc.id == TOMB and not sess.on_map else None


def prepare_room(room, ids):
    # The public template stays empty; only prepare_visit can start a pack.
    if identity(room) is not None:
        room.transmutation_ids = ids


def is_guard(room, mob):
    return (identity(room) is not None and mob.type_id in GUARDS
            and getattr(mob, 'transmutation_cycle', None) is not None)


def guard_spot(room, mob):
    return 'transmutation:%d:%d:%d' % (identity(room), mob.home, mob.type_id)


def prepare_visit(sess, store, room=None):
    """Refresh only at physical arrival, not on cancel/hand-in mid-fight.

    One native pack per character/server day, independently of q_id. Cached
    living actors retain their wounds within the same day. Committed kills
    are checked afresh even when the room existed before reconnect.
    """
    import battle_balance
    import combat
    import mobs
    import rooms
    import world
    room = room if room is not None else getattr(sess, 'room', None)
    if identity(room) != sess.char_id or sess in room.players:
        return
    rc = combat.room_combat(room, store)
    active = (sess.skill_level() >= QUEST_LEVEL
              and store.has_quest(sess.char_id, TRANSMUTATION)
              and store.quest_done(sess.char_id, ENTRANCE))
    actors = getattr(rc, 'transmutation_actors', {})
    # An interrupted loot transaction leaves this corpse uncommitted. Retry
    # before discarding the old visit/day; its original cycle still applies.
    for mob in actors.values():
        if not mob.alive and not getattr(mob, '_loot_materialized', False):
            rc.materialize_loot(mob)
    # Hide last visit's actors before selecting the current activation.
    for eid in actors:
        rc.mobs.pop(eid, None)
        room.npcs.pop(eid, None)
    if not active:
        rc.transmutation_visible = False
        return
    cycle = int(sess.day_start())
    if getattr(rc, 'transmutation_cycle', None) != cycle:
        actors = {}
        for cell, type_id in room.loc.spawns:
            if type_id in GUARDS:
                eid = room.transmutation_ids.npc()
                mob = mobs.Mob(eid, type_id, cell)
                mob.transmutation_cycle = cycle
                actors[eid] = mob
        rc.transmutation_actors, rc.transmutation_cycle = actors, cycle
    records = store.boss_kills(guard_spot(room, mob) for mob in actors.values())
    for eid, mob in actors.items():
        if records.get(guard_spot(room, mob), -1) >= cycle:
            mob.alive, mob.away = False, True
        if mob.alive and not mob.away:
            rc.mobs[eid] = mob
            room.npcs[eid] = rooms.NPC(mob.cell, mob.type_id, world.MOB)
    battle_balance.prepare_world_boss_defence(rc)
    rc.transmutation_visible = True


def checkpoint(rc, mob):
    """Called in materialize_loot's atomic, beside item/ground creation."""
    if not is_guard(rc.room, mob):
        return True
    spot = guard_spot(rc.room, mob)
    if not rc.store.boss_claim(spot, mob.transmutation_cycle):
        return False
    # One bounded row per guard, not a row per attempt/day. Exact REAL-safe
    # integers distinguish our lost COMMIT from another actor's paid death.
    if getattr(mob, 'transmutation_loot_attempt', None) is None:
        mob.transmutation_loot_attempt = secrets.randbits(53)
    rc.store.boss_killed(spot + ':loot-attempt', mob.transmutation_loot_attempt)
    return True


def checkpoint_committed(rc, mob):
    """Resolve only this actor's uncertain death; a daily claim alone is not proof."""
    attempt = getattr(mob, 'transmutation_loot_attempt', None)
    if not is_guard(rc.room, mob) or attempt is None:
        return False
    spot = guard_spot(rc.room, mob)
    marker = spot + ':loot-attempt'
    records = rc.store.boss_kills((spot, marker))
    return (records.get(spot) == mob.transmutation_cycle
            and records.get(marker) == attempt)


def refresh_after_take(sess, store, had_transmutation):
    # Accepting at the altar is the only activation. Reload after COMMIT so
    # the native scene's new hostiles arrive before any further interaction.
    rc = getattr(getattr(sess, 'room', None), 'combat', None)
    if (not had_transmutation and sess.char_id and sess.loc.id == TOMB
            and not getattr(rc, 'transmutation_visible', False)
            and store.has_quest(sess.char_id, TRANSMUTATION)
            and sess.skill_level() >= QUEST_LEVEL):
        sess.enter_location()


def loot(mob_type, rng, *, scanner_multiplier=1):
    """Chief50%, scanner at most x2; no level-gap chance multiplier.

    Caller retains grey/coast refusal. Its scanner value is passed separately
    from ordinary loot multipliers; pages and quest items use other paths.
    """
    chance = FIGURE_CHANCE * min(2, max(1, scanner_multiplier))
    if mob_type not in CHIEFS or rng.random() >= chance:
        return []
    return [(rng.choice(FIGURES), 1)]


def guard_loot(room, mob, rng):
    """One separate worn G weapon slot, only in the persistent private pack.

    Reborn chances, not historical wiki figures. Caller keeps coast/grey
    refusal and commits the per-guard daily CAS with item/ground creation.
    Neither level-gap bonuses nor ordinary scanner quantities apply.
    """
    if not is_guard(room, mob):
        return []
    scanner = min(2, max(1, getattr(mob, "scanner_multiplier", 1)))
    chance = KHOPESH_CHANCES[mob.type_id] * scanner
    return [(KHOPESH, 1)] if rng.random() < chance else []


def khopesh_fields(type_id, rng):
    """Reuse ordinary dropped-weapon condition without joining its A slot."""
    if type_id != KHOPESH:
        return {}
    import items
    import mob_equipment_loot
    factory = items.params_of(KHOPESH)["max_break_abs"]
    low, high = mob_equipment_loot.CONDITION["weapon"]
    ceiling = rng.randint((factory * low + 99) // 100, factory * high // 100)
    return dict(max_break_cur=ceiling, brk=rng.randint((ceiling + 1) // 2, ceiling))


def available(sess):
    """UI convenience only; claim() rechecks live state inside the transaction."""
    room = getattr(sess, 'room', None)
    manager = getattr(room, 'caravans', None)
    check = getattr(manager, 'astroblema_available', None)
    return bool(sess.char_id and check and check(room))


def _excavation_manager(sess, npc_id):
    """Validate the live actor and physical reach for planning and claiming."""
    import progression
    import world
    room = getattr(sess, 'room', None)
    manager = getattr(room, 'caravans', None)
    claim_shared = getattr(manager, 'claim_astroblema', None)
    entry = room.npc(npc_id) if room else None
    if (not claim_shared or sess.on_map or not entry
            or entry[1:] != (ASTROBLEMA, world.COMMONER)):
        return False
    fighter = getattr(sess, 'combat', None)
    ch = sess.character()
    if getattr(fighter, 'dead', False) or ch.hp == 0:
        return False
    if not progression.within_reach(sess.live_cell(), entry[0],
                                    room.loc.width, room.loc.height):
        return False
    return manager


def excavation_reward(sess, store, npc_id, reward):
    """Plan final items before the ordinary weight check or any shared CAS."""
    import quests
    manager = _excavation_manager(sess, npc_id)
    if not manager:
        return None
    allowed = manager.astroblema_shards_allowed(sess.room, npc_id, sess.skill_level())
    if allowed is None:
        return None
    give_eye = False
    if (any(store.has_quest(sess.char_id, t) for t in ENTRANCES)
            and not any(store.quest_done(sess.char_id, t) for t in ENTRANCES)):
        owned = quests.recovery_owned_counts(store, sess.char_id, (EYE,))
        if owned is None:
            raise ValueError('Malformed Eye ownership snapshot; excavation refused')
        give_eye = not owned[EYE]
    if not allowed and not give_eye:
        return None  # Do not consume a common site for an empty reward.
    return (((EYE, 1),) if give_eye else ()) + tuple(
        (kind, count) for kind, count in reward if allowed or kind != SHARDS)


def claim(sess, store, npc_id):
    """Shared CAS only; planned items use the caller's regular reward loop."""
    manager = _excavation_manager(sess, npc_id)
    return bool(manager and manager.claim_astroblema(sess.room, npc_id))
