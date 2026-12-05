"""Ordinary tokens come only from current level-19 Magrib patrols.

FESTIVAL only identifies retired tokens in old inventories.
"""

ORDINARY = 286
FESTIVAL = 60027
LEGACY_QUEST = 18400
MAUSER_QUESTS = (224, LEGACY_QUEST)
CAMP = 85
CAMP_LOCATIONS = frozenset((85, 87))
SHARED_PATROL = 98


def completion_types(quest_type):
    """Current and legacy Mauser journals share one reward history."""
    return MAUSER_QUESTS if quest_type in MAUSER_QUESTS else (quest_type,)


def is_patrol(loc_id, mob_type, ambush_camp=None):
    import world
    if loc_id in CAMP_LOCATIONS or mob_type != SHARED_PATROL:
        return False
    # A current shared patrol, not an identically named boss or an interior
    # fixture. Reuse the authoritative interception source: authored map
    # marks and the UFO's current ten-cell zone.
    import encounters
    cell = world.cell_of(loc_id) if loc_id is not None else None
    if cell is None and loc_id is not None and loc_id >= world.NEW_ID_LIMIT:
        candidate = world.unpack(loc_id)
        if world.in_map(*candidate) and world.location_at(*candidate) == loc_id:
            cell = candidate
    record = encounters.patrol_at(*cell) if cell is not None else None
    return bool(record and record['id'] == loc_id)


def wanted_here(wanted, loc_id):
    """Neither a current nor a stale quest may mint either kind of token."""
    return set(wanted) - {ORDINARY, FESTIVAL}


def patrol_loot(drops, loc_id, mob_type, ambush_camp=None):
    """One token, outside the scanner multiplier and without a second legacy roll."""
    drops = [(t, n) for t, n in drops if t not in (ORDINARY, FESTIVAL)]
    if not is_patrol(loc_id, mob_type, ambush_camp):
        return drops
    return drops + [(ORDINARY, 1)]
