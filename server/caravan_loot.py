"""Narrow native caravan loot helpers; the caller owns rolls and release gates.

Source: native mobs.xml kv_* family, texts.xml caravan captions and the saved
wiki article Верблюжья шкура. The owner chose one hide per camel and a 5%
base broken-firearm slot. These helpers create no encounters or quests.
"""
from functools import lru_cache

BROKEN_WEAPON_CHANCE = .05

CAMEL_HIDE = 4964
CAMEL_CARGO = {1949: 4881, 1950: 4882, 1951: 4883, 1952: 4884}
PACKS = frozenset(CAMEL_CARGO.values())
CHIEF_TYPES = frozenset((1929, 1934, 1939, 1944))
# Owner: every native caravan humanoid is ordinary protection in this runtime,
# including the roles captioned as merchants, guides and camel handlers.
GUARD_TYPES = frozenset((*range(1930, 1934), *range(1935, 1939),
                         *range(1940, 1944), *range(1945, 1949), *range(1979, 1987)))
BROKEN_WEAPON_CARRIERS = CHIEF_TYPES | GUARD_TYPES

# Only the sixteen guards/chiefs currently used by caravans.KINDS. Reuse an
# ordinary same-level economic profile; its quest drops and equipment are
# deliberately not inherited. Keep other historical caravan actors unchanged.
ORDINARY_LOOT_SOURCES = {
    1929: 323, 1930: 311, 1931: 311,
    1934: 371, 1935: 363, 1936: 363, 1938: 363,
    1939: 1034, 1940: 1026, 1941: 1026, 1943: 1026,
    1944: 1734, 1945: 1034, 1946: 1034, 1947: 1034, 1948: 1034,
}

# Player-facing captions only. Keep levels in the combat profiles, not text.
# Publish AFTER names.ALL.update(ORIG_PERSON_NAMES) to replace old misbindings.
NPC_NAMES = {1929: 'Халил Дропье<Br>Караван-баши',
 1930: 'Наемник<Br>Караван Союз арабского Магриба',
 1931: 'Погонщик<Br>Караван Союз арабского Магриба',
 1932: 'Купец<Br>Караван Союз арабского Магриба',
 1933: 'Проводник<Br>Караван Союз арабского Магриба',
 1934: 'Роберт Амундсен<Br>Караван-баши',
 1935: 'Наемник<Br>Караван работорговцев',
 1936: 'Погонщик<Br>Караван работорговцев',
 1937: 'Купец<Br>Караван работорговцев',
 1938: 'Проводник<Br>Караван работорговцев',
 1939: 'Хилл Йенс<Br>Караван-баши',
 1940: 'Наемник<Br>Военный караван',
 1941: 'Погонщик<Br>Военный караван',
 1942: 'Купец<Br>Военный караван',
 1943: 'Проводник<Br>Военный караван',
 1944: 'Тэмуджин<Br>Караван-баши',
 1945: 'Наемник<Br>Караван особого назначения',
 1946: 'Погонщик<Br>Караван особого назначения',
 1947: 'Купец<Br>Караван особого назначения',
 1948: 'Проводник<Br>Караван особого назначения',
 1949: 'Вьючный верблюд<Br>Караван Союз арабского Магриба',
 1950: 'Вьючный верблюд<Br>Караван работорговцев',
 1951: 'Вьючный верблюд<Br>Военный караван',
 1952: 'Вьючный верблюд<Br>Караван особого назначения',
 1979: 'Наемник<Br>Караван Союз арабского Магриба',
 1980: 'Погонщик<Br>Караван Союз арабского Магриба',
 1981: 'Погонщик<Br>Караван работорговцев',
 1982: 'Наемник<Br>Караван работорговцев',
 1983: 'Наемник<Br>Военный караван',
 1984: 'Погонщик<Br>Военный караван',
 1985: 'Наемник<Br>Караван особого назначения',
 1986: 'Погонщик<Br>Караван особого назначения'}


def with_cargo(loot, mob_type):
    """One eligible native camel gives exactly one own pack and one hide.

    Call only at the existing caravan_cargo.with_cargo integration point,
    after mobs.loot_for's coast/grey checks and scanner transforms. No new
    multiplier or bypass is introduced. Legacy rows cannot duplicate or
    substitute another family's pack, nor multiply the one hide.
    """
    cargo = CAMEL_CARGO.get(mob_type)
    if cargo is None:
        return loot
    return [(t, n) for t, n in loot if t not in PACKS and t != CAMEL_HIDE] + [
        (cargo, 1), (CAMEL_HIDE, 1)]


@lru_cache(maxsize=1)
def _salvage_types():
    """Plain native A firearms covered by the existing salvage definitions.

    No inferred broken-item ID, blueprint, P/G weapon or new workbench band.
    The 28 recipe bands describe classes/levels, not 28 historical drop IDs.
    """
    import battle_balance
    import craft
    import item_templates
    import items

    bands = [rec for rec in craft.rows().values() if rec.get('family') == 'salvage']
    out = []
    for kind, rows in battle_balance.mob_weapons().items():
        for level, _cost, type_id in rows:
            if (items.root_of(type_id) != items.FIRE_ARM or items.premium(type_id)
                    or item_templates.source_type(type_id) != type_id):
                continue
            salvage = craft.salvageable(type_id)
            if salvage and any(rec['weapon'] == salvage[0]
                               and rec['levels'][0] <= salvage[1] <= rec['levels'][1]
                               for rec in bands):
                out.append((kind, level, type_id))
    return tuple(sorted(out))


def weapon_types(stats, loc_id=None):
    """Caravan-only replacement candidates in the existing equipment slot.

    Keep the ordinary humanoid/holding gates. Prefer the mob's ranged class;
    a knife/melee role instead draws a salvageable firearm at or below its
    own level. The caller's one choice supplies uniform selection, with no
    additional roll or duplicate weapon. Release/retail gates remain shared.
    """
    if getattr(stats, 'type_id', None) not in BROKEN_WEAPON_CARRIERS:
        return ()
    import camp_loot
    if (getattr(stats, 'role', None) not in ('mob', 'boss')
            or not getattr(stats, 'can_attack', False)
            or not camp_loot.is_humanoid(stats)):
        return ()
    import holdings
    if holdings.site_at(loc_id) is not None:
        return ()
    import mob_equipment_loot
    import mob_weapon_loot
    pool = [(kind, type_id) for kind, level, type_id in _salvage_types()
            if level <= min(stats.level, mob_weapon_loot.ORDINARY_MAX_LEVEL)
            and mob_equipment_loot.random_drop_allowed(type_id)]
    native = getattr(stats, 'weapon_class', None) if getattr(stats, 'ranged', False) else None
    preferred = tuple(type_id for kind, type_id in pool if kind == native)
    return preferred or tuple(type_id for _kind, type_id in pool)


def broken_fields(mob_type, type_id):
    """Condition override for a selected eligible A firearm, never a new roll.

    The caller selects from the agreed weapon pool/chance through the existing
    equipment path. Apply this AFTER ordinary worn_fields so brk=0 survives;
    preserve its chosen repair ceiling. Other mobs/items keep their fields.
    """
    if mob_type not in BROKEN_WEAPON_CARRIERS:
        return {}
    import mob_equipment_loot

    if (not any(t == type_id for _kind, _level, t in _salvage_types())
            or not mob_equipment_loot.random_drop_allowed(type_id)):
        return {}
    return {'brk': 0}
