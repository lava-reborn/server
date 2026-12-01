"""Original cargo identities/pools, with owner-approved opening fees.

Source: objects.xml camel_case_8/12/16/18, mobs.xml kv_Camel_lvl8/12/16/18,
and the four saved wiki articles «Открыть тюк …». No new encounter, fixed
spawn, combat numbers or map route is introduced here. Those need the
separately agreed global-map interception design.
"""

PACKS = frozenset((4881, 4882, 4883, 4884))
CAMEL_CARGO = {1949: 4881, 1950: 4882, 1951: 4883, 1952: 4884}
TITLES = {4881: 'Легкий тюк', 4882: 'Потрепанный тюк',
          4883: 'Военный тюк', 4884: 'Большой тюк'}
OPENING_FEES = {4881: 5000, 4882: 10000, 4883: 15000, 4884: 20000}
OPENING_QUESTS = {4881: 18406, 4882: 18407, 4883: 18408, 4884: 18409}


def with_cargo(loot, mob_type):
    """One eligible cargo camel = one pack, after all scanner transforms.

    Native gray-loot and coastal gates are applied by the caller first.
    An old table entry cannot duplicate or substitute the camel's pack.
    """
    cargo = CAMEL_CARGO.get(mob_type)
    if cargo is None:
        return loot
    return [(t, n) for t, n in loot if t not in PACKS] + [(cargo, 1)]
