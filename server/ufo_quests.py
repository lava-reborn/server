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


_REWARD_CATALOGUE = None
_REWARD_FIELDS = ()
_REWARD_INDEX = {}


def _reward_index():
    """Index definitions only; copied fields also detect in-place test edits.

    The runtime catalogue is static, but refreshes and patched tables must not
    leave a legacy conversion invisible. Checking the simple lists is cheaper
    than rebuilding three sets for every quest on every availability request.
    """
    import quests
    global _REWARD_CATALOGUE, _REWARD_FIELDS, _REWARD_INDEX
    table = quests.QUESTS
    fresh = (table == _REWARD_CATALOGUE and len(table) == len(_REWARD_FIELDS)
             and all(q is old and q.type == kind and q.rew_obj == obj
                     and q.rew_also == also and q.rew_random == random
                     for q, (old, kind, obj, also, random)
                     in zip(table.values(), _REWARD_FIELDS)))
    if not fresh:
        index = {}
        fields = []
        for position, q in enumerate(table.values()):
            obj, also, random = q.rew_obj[:], q.rew_also[:], q.rew_random[:]
            fields.append((q, q.type, obj, also, random))
            for item in set(obj) | {t for t, _ in also} | {t for t, _, _ in random}:
                index.setdefault(item, []).append((position, q.type))
        _REWARD_CATALOGUE = table.copy()
        _REWARD_FIELDS = tuple(fields)
        _REWARD_INDEX = {item: tuple(rows) for item, rows in index.items()}
    return _REWARD_INDEX


def _reward_quests(types):
    """Use all known reward forms, never unrelated original numeric quest IDs."""
    index = _reward_index()
    rows = {row for item in types for row in index.get(item, ())}
    return [kind for _position, kind in sorted(rows)]


def available(sess, quest, store):
    """UI gate; hand-in repeats it under the character's database lock."""
    if quest.type == BATTERY_PURCHASE:
        return False  # Replaced by the native shop; stale service buttons stay inert.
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
    if quest.type == BATTERY_PURCHASE:
        return 'Блоки питания ЭК есть у меня в продаже.'
    import boundary_world
    import progression
    import world
    room = getattr(sess, 'room', None)
    entry = room.npc(npc_id) if room else None
    scene = 123 if quest.type in (LEAD, FIND) else 50
    actor = BOX if scene == 123 else MASTER
    root = world.COMMONER if actor == BOX else world.TRADER
    if (sess.on_map or not entry or entry[1:] != (actor, root)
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
