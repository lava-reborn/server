"""Eligible clean A weapons for the shared ordinary equipment loot slot."""
from functools import lru_cache

import camp_loot
import equipment_release


BASE_CHANCE = .005
MAX_LEVEL = 18
ORDINARY_MAX_LEVEL = 17
TOP_TIER_CAMP = 263


@lru_cache(maxsize=1)
def _ordinary_types():
    import battle_balance
    return frozenset(row[2] for rows in battle_balance.mob_weapons().values() for row in rows)


def is_afro_weapon(type_id):
    import item_templates
    return item_templates.source_type(type_id) in _ordinary_types()


def _choices(stats, loc_id=None, ambush_camp=None):
    if (getattr(stats, 'role', None) not in ('mob', 'boss')
            or not getattr(stats, 'can_attack', False)
            or not camp_loot.is_humanoid(stats)):
        return []
    import holdings
    if holdings.site_at(loc_id) is not None:
        return []
    import battle_balance
    import items
    kind = getattr(stats, 'weapon_class', None) if getattr(stats, 'ranged', False) else 'knife'
    # The new tier belongs to the main Northern Alliance camp and its side,
    # including their marked patrols/ambushes. Other sources keep tier 17.
    ceiling = min(MAX_LEVEL if camp_loot.camp_for(loc_id, ambush_camp) == TOP_TIER_CAMP
                  else ORDINARY_MAX_LEVEL, stats.level)
    return [row for row in battle_balance.mob_weapons().get(kind, ())
            if row[0] <= ceiling and not items.acquisition_blocked(row[2])
            and equipment_release.available(row[2])]


def weapon_type(stats, loc_id=None, ambush_camp=None):
    choices = _choices(stats, loc_id, ambush_camp)
    return max(choices, default=(0, 0, None))[2]


def weapon_types(stats, loc_id=None, ambush_camp=None):
    """One shared chance; both released level-18 machine guns can be chosen."""
    choices = _choices(stats, loc_id, ambush_camp)
    best = max(choices, default=(0, 0, None))
    if best[0] == MAX_LEVEL:
        return tuple(dict.fromkeys(row[2] for row in choices if row[0] == MAX_LEVEL))
    return (best[2],) if best[2] is not None else ()
