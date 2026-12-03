"""Separate festival quest tokens from the existing tradable patrol loot."""
from functools import lru_cache

ORDINARY = 286
FESTIVAL = 60027
LEGACY_QUEST = 18400
CAMP = 85
CAMP_LOCATIONS = frozenset((85, 87))
SOLDIERS = frozenset(range(301, 312))
SHARED_PATROL = 98


@lru_cache(maxsize=1)
def patrol_sources():
    import world
    return frozenset((loc_id, row['type'])
                     for loc_id, rows in world.placements().items()
                     if loc_id not in CAMP_LOCATIONS
                     for row in rows if row.get('patrol') == CAMP and row['type'] in SOLDIERS)


def is_patrol(loc_id, mob_type, ambush_camp=None):
    import world
    if loc_id in CAMP_LOCATIONS:
        return False
    if mob_type == SHARED_PATROL:
        # A current shared patrol, not an identically named boss or an
        # interior fixture. Reuse the authoritative interception source:
        # it includes authored map marks and the UFO's current ten-cell zone.
        import encounters
        cell = world.cell_of(loc_id) if loc_id is not None else None
        if cell is None and loc_id is not None and loc_id >= world.NEW_ID_LIMIT:
            candidate = world.unpack(loc_id)
            if world.in_map(*candidate) and world.location_at(*candidate) == loc_id:
                cell = candidate
        record = encounters.patrol_at(*cell) if cell is not None else None
        return bool(record and record['id'] == loc_id)
    return (loc_id, mob_type) in patrol_sources() or (
        loc_id is not None and loc_id >= world.NEW_ID_LIMIT
        and ambush_camp == CAMP and mob_type in SOLDIERS)


def wanted_here(wanted, loc_id):
    """The new personal token comes only from the actual camp and side-boss room."""
    return {t for t in wanted if t != FESTIVAL or loc_id in CAMP_LOCATIONS}


def patrol_loot(drops, loc_id, mob_type, ambush_camp=None):
    """One token, outside the scanner multiplier and without a second legacy roll."""
    if not is_patrol(loc_id, mob_type, ambush_camp):
        return drops
    return [(t, n) for t, n in drops if t not in (ORDINARY, FESTIVAL)] + [(ORDINARY, 1)]
