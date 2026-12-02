"""One original UFO find and one irreversible owner-approved conversion.

No inventory/history is changed here. Session.quest_write holds the character
lock, consumes the actual bag inputs and commits the reward/history together.
Existing personal forms and legacy escrow block new entitlements, never refill.
"""
LEAD = 18470
FIND = 18471
CONVERT = 18472
BATTERY_PURCHASE = 18473
BARRY = 6520
BOX = 6521
MASTER = 646
KNIFE = 1547
FORMS = (1569, 1570, 1572)
# The unoffered automatic form still proves an existing legacy conversion.
CONVERTED = frozenset((*FORMS, 1571))
PERSONAL = CONVERTED | {KNIFE}
KIT = 1573
BATTERY = 6190
QUESTS = frozenset((LEAD, FIND, CONVERT, BATTERY_PURCHASE))


def _reward_quests(types):
    """Use all known reward forms, never unrelated original numeric quest IDs."""
    import quests
    return [q.type for q in quests.QUESTS.values()
            if (set(q.rew_obj) | {t for t, _n in q.rew_also}
                | {t for t, _n, _w in q.rew_random}) & types]


def available(sess, quest, store):
    """UI gate; hand-in repeats it under the character's database lock."""
    if quest.type not in (FIND, CONVERT):
        return True
    if not sess.char_id:
        return False
    import quests
    previous = PERSONAL if quest.type == FIND else CONVERTED
    if any(store.quest_done(sess.char_id, t) for t in _reward_quests(previous)):
        return False
    owned = quests.recovery_owned_counts(store, sess.char_id, previous)
    return owned is not None and not any(owned.values())


def refusal(sess, quest, store, npc_id):
    """Final source, range, history and ownership gate before inputs move."""
    if quest.type not in QUESTS:
        return None
    import boundary_world
    import progression
    import world
    room = getattr(sess, 'room', None)
    entry = room.npc(npc_id) if room else None
    scene = 123 if quest.type in (LEAD, FIND) else 50
    actor = BOX if scene == 123 else MASTER
    if (sess.on_map or not entry or entry[1:] != (actor, world.COMMONER)
            or boundary_world.source_id(room.loc.id) != scene):
        return 'Здесь это задание выполнить нельзя.'
    if (getattr(getattr(sess, 'combat', None), 'dead', False)
            or sess.character().hp == 0):
        return 'Сначала нужно восстановиться.'
    if not progression.within_reach(sess.live_cell(), entry[0],
                                    room.loc.width, room.loc.height):
        return 'Подойдите ближе.'
    if quest.type == FIND and not store.quest_done(sess.char_id, LEAD):
        return 'Сначала расспросите Бари о месте крушения.'
    if not available(sess, quest, store):
        return ('Вы уже забрали излучатель.' if quest.type == FIND else
                'Излучатель уже перенастроен. Вернуть прежнюю форму нельзя.')
    return None
