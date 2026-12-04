"""Original cargo identities/pools, with owner-approved opening fees.

Source: objects.xml camel_case_8/12/16/18, mobs.xml kv_Camel_lvl8/12/16/18,
and the four saved wiki articles «Открыть тюк …». Health pools are the
owner-approved caravan profiles (2026-12-01), doubled from the proposed table.
Encounter placement and persistence are handled separately by caravans.py.
"""

# One native caravan chief per encounter; current-world levels, owner 2026-12-02.
CHIEF_LEVELS = {1929: 10, 1934: 14, 1939: 18, 1944: 20}

PACKS = frozenset((4881, 4882, 4883, 4884))
CAMEL_CARGO = {1949: 4881, 1950: 4882, 1951: 4883, 1952: 4884}
# Exact native cargo camels only; quest mounts and other animals are untouched.
CAMEL_VITALS = {1949: (3000, 1500), 1950: (6000, 3000),
                1951: (12000, 6000), 1952: (18000, 9000)}
# Three ordinary kills at the same mob level, not three animal-role rewards.
KILL_XP_MULTIPLIER = 3
BONUS_XP_TYPES = frozenset(CAMEL_VITALS) | frozenset(CHIEF_LEVELS)
TITLES = {4881: 'Легкий тюк', 4882: 'Потрепанный тюк',
          4883: 'Военный тюк', 4884: 'Большой тюк'}
# Owner-approved carried mass, in grams, from the lowest caravan tier.
WEIGHTS = {4881: 8000, 4882: 10000, 4883: 10000, 4884: 12000}
OPENING_FEES = {4881: 5000, 4882: 10000, 4883: 15000, 4884: 20000}
OPENING_QUESTS = {4881: 18406, 4882: 18407, 4883: 18408, 4884: 18409}


def with_cargo(loot, mob_type):
    """One eligible cargo camel = one pack, after all scanner transforms.

    Native gray-loot and coastal gates are applied by the caller first.
    An old table entry cannot duplicate or substitute the camel's pack.
    """
    import caravan_loot
    return caravan_loot.with_cargo(loot, mob_type)
