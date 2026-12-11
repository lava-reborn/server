"""Under-level armour: retain successive tier gains, never other gear bonuses.

References are immutable ordinary set data. Build the ladder once, and cache
the three values sent with each static item frame. No database or catalogue
scan occurs in combat; mixed outfits are the sum of their individual pieces.
"""
from functools import lru_cache
from types import MappingProxyType

RETAINED_GAIN = (80, 50, 15)
SLOTS = {'helm': 0, 'shirt': 1, 'armor': 2, 'pants': 4, 'boots': 5}


@lru_cache(maxsize=1)
def ladders():
    import items
    import sets
    table = {}
    for row in sets.SETS.values():
        if row['variant'] not in ('A', 'P', 'G'):
            continue
        for slot, source in row['members'].items():
            if items.wear_acquisition_blocked(source, row['level']):
                continue
            key = row['variant'], SLOTS[slot]
            rungs = table.setdefault(key, {})
            rungs[row['level']] = max(rungs.get(row['level'], 0), sets.item(source)['armor_class'])
    result = {}
    for key, rungs in table.items():
        value, values = 0, []
        for level in range(items.PLAYER_GEAR_MAX_LEVEL + 1):
            value = max(value, rungs.get(level, 0))
            values.append(value)
        result[key] = tuple(values)
    return MappingProxyType(result)


@lru_cache(maxsize=None)
def curve(level, armor, variant, slot, upgrade=0):
    import setcraft
    reference = ladders().get((variant, slot))
    if reference is None:
        return (armor,) * 3

    def at(tier):
        value = reference[min(max(0, tier), len(reference) - 1)]
        return int(value * (1 + setcraft.MOD_ARMOR * upgrade) + .5)

    values = []
    for gap in (1, 2, 3):
        wearer = max(0, level - gap)
        previous = min(armor, at(wearer))
        total = previous * 100
        for tier in range(wearer + 1, level + 1):
            following = armor if tier == level else min(armor, at(tier))
            following = max(previous, following)
            total += (following - previous) * RETAINED_GAIN[min(tier - wearer, 3) - 1]
            previous = following
        values.append(min(armor, total / 100))
    return tuple(values)


def fields(type_id, params, level):
    import setcraft
    import sets
    armor = params.get('armor_class', 0)
    if armor <= 0 or level <= 0:
        return {}
    base = setcraft.base_of(type_id)
    variant = sets.variant_of(base)
    if not variant:
        record = sets.record_of(params.get('set_type', 0))
        variant = record['variant'] if record else ''
    if variant == 'Q':  # Zuberi's personal set has the G armour column.
        variant = 'G'
    if variant not in ('A', 'P', 'G'):
        variant = 'P' if params.get('premium') else 'G' if params.get('g_cost') else 'A'
    upgrade = (setcraft.mod_of(type_id) or (base, 0))[1]
    return {'armor_underlevel': list(curve(level, armor, variant, params.get('slot_type'), upgrade))}


def effective(params, character_level):
    armor = params.get('armor_class', 0)
    gap = params.get('equip_level', 0) - character_level
    values = params.get('armor_underlevel')
    return values[min(3, gap) - 1] if gap > 0 and values else armor
