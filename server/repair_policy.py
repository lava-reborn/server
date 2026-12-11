"""Repair-only counterparts from the ordinary catalogue, never private templates.

Sale prices and restoration are independent. Private inventories own their
valuation; adding their types to these cached public price ladders is forbidden.
"""
from functools import lru_cache
import re

# Quest rewards retain their no-NPC-resale price. These native A types
# supply a repair-only valuation; no item variants or restore tariff are added.
REWARD_AFRO_REFERENCES = {2185: 11721}  # Ess glasses -> A level-12 headpiece.

# Festival rewards use the ordinary G repair tier of their public level.
# References value repair only; reward prices and restoration stay separate.
FESTIVAL_AFRO_REFERENCES = {
    25666: 25586, 26087: 25899, 25556: 26009,
    25145: 24989, 25851: 26009, 25335: 25217,
}

# Personal Zuberi Q pieces share their agreed G-Pustynnik repair tariff.
# The reference supplies only repair_cost, never sale/restoration prices.
REWARD_GOLD_REFERENCES = dict(zip(range(35836, 35841), range(10649, 10654)))
# Restored native khopesh uses the ordinary G level-18 knife repair basis.
REWARD_GOLD_REFERENCES[5269] = 6271

# Owner-approved rare equipment tariff, independent of resale and gold values.
# The healer remains a consumable HEAL item and has no repair/refill service.
SCARCE_EQUIPMENT = frozenset((1314, 1547, 1569, 1570, 1571))
FULL_REPAIR_COST = 750000
REPAIR_VALUATION = FULL_REPAIR_COST * 10 // 3
# The undeciphered emitter has a separate repair-only tariff.
# Restoration of lost maximum durability retains its existing tariff.
REPAIR_VALUATIONS = {1547: 150000 * 10 // 3}
FULL_RESTORE_COST = FULL_REPAIR_COST * 2
GOLD_REPAIR_MULTIPLIER = 1.25
# Registration-gated weapons and armour use 65% of their G repair valuation.
RESIDENCE_REPAIR_MULTIPLIER = 0.65


LEVEL_MULTIPLIERS = {
    10: 4.75, 11: 4.5, 12: 4.25, 13: 3.75, 14: 3.5, 15: 2.75,
    16: 2, 17: 1.8, 18: 1.6, 19: 1.4, 20: 1.2,
}

# KS-12 has no A twin. Use the ordinary weapon price at the same public
# level for repair ONLY. All A shotguns of each listed level share a price.
# At 14/15 the catalogue has no shop A shotgun: G3/M16A2 supply the same
# ordinary-weapon price tier. These are valuation references, not exchanges.
KS12_AFRO_REFERENCES = {
    4: 25856, 5: 25876, 6: 25899, 7: 25938, 8: 25967,
    9: 25983, 10: 26009, 11: 26035, 12: 26061,
    14: 25217, 15: 25249,
}

# The same ordinary weapon price tier for every collectible firearm family.
# These are valuation references only; no item availability/price is changed.
COLLECTIBLE_AFRO_REFERENCES = {
    **KS12_AFRO_REFERENCES, 2: 25586, 13: 25755, 16: 24989, 17: 25022,
    18: 25039, 19: 25074, 20: 25110,
}


def collectible_reference(type_id, level):
    import items
    root, name = items.catalogue().get(type_id, (None, ''))
    if root == items.FIRE_ARM and re.fullmatch(
            r'lamantin_(?:machine_gun|pistols|assault_rifle|rifle|shotgun|sub_machine_guns)_\d+(?:_.*)?', name):
        return COLLECTIBLE_AFRO_REFERENCES.get(level)
    return None


def ks12_reference(type_id, level):
    """Repair reference for a known KS-12 level, including named copies."""
    import items
    root, name = items.catalogue().get(type_id, (None, ''))
    if root == items.FIRE_ARM and re.fullmatch(r'lamantin_shotgun_\d+(?:_.*)?', name):
        return KS12_AFRO_REFERENCES.get(level)
    return None


def ordinary_multiplier(type_id, params):
    """Raise ordinary G repairs only; nominal values and restore stay separate."""
    import items
    if (type_id in SCARCE_EQUIPMENT or not params.get('max_break_abs')
            or items.root_of(type_id) not in items.BREAKABLE_ROOTS):
        return 1
    # Personal rewards retain the same repair tariff as their G reference.
    import residence_gear
    if (type_id in REWARD_GOLD_REFERENCES or residence_gear.counterpart(type_id) is not None
            or type_id in residence_gear.STANDALONE_AFRO
            or items.gold_item_fields(type_id, params)):
        return GOLD_REPAIR_MULTIPLIER
    return 1


def multiplier(level):
    """Five A valuations below 10, then the owner's decreasing premium."""
    if level < 1:
        return 1
    if level <= 9:
        return 5
    return LEVEL_MULTIPLIERS.get(level, 1.2)


@lru_cache(maxsize=1)
def counterparts():
    import items
    import sets
    import setcraft
    import craft

    cat = items.catalogue()
    by_name = craft._by_name()
    pairs = {}
    for t, (root, name) in cat.items():
        if root not in (items.FIRE_ARM, items.COLD_ARM):
            continue
        ordinary = name.replace('_gold', '', 1) if '_gold' in name else (
            name.replace('_G', '_A', 1) if '_G' in name else None)
        base = by_name.get(ordinary)
        # A knives have no sharpened types. Value an existing G sharpening
        # from its A base, without inventing an A modification or a recipe.
        if base is None and root == items.COLD_ARM and '_G_' in name:
            base = by_name.get(name.split('_G_', 1)[0] + '_A')
        if base is not None and cat[base][0] == root:
            pairs[t] = base
    # Match the actual ladder, including the sets with our own type IDs.
    ladder = sets.SETS.values()
    afro = {(s['level'], s['family']): s for s in ladder
            if s['variant'] == 'A'}
    for s in ladder:
        a = afro.get((s['level'], s['family']))
        if s['variant'] != 'G' or not a:
            continue
        for slot, gold in s['members'].items():
            base = a['members'][slot]
            pairs[gold] = base
            gc, ac = setcraft.chain_of(gold), setcraft.chain_of(base)
            if gc and ac:
                pairs.update(zip(gc, ac))
    return pairs


@lru_cache(maxsize=None)
def afro_cost(type_id):
    """Cache the fixed A valuation without sharing mutable item frames."""
    import items
    return items.static_info(type_id)[1].get('cost', 0)


def valuation(type_id, params):
    """Repair valuation from the corresponding A type and the item's level."""
    import items
    import residence_gear

    if type_id in residence_gear.STANDALONE_AFRO and params.get('max_break_abs'):
        return (afro_cost(residence_gear.STANDALONE_AFRO[type_id])
                * multiplier(max(params.get('need_skills') or [0])) * RESIDENCE_REPAIR_MULTIPLIER)
    gold = residence_gear.counterpart(type_id)
    if gold is not None and params.get('max_break_abs'):
        return residence_valuation(gold)

    if type_id in SCARCE_EQUIPMENT and params.get('max_break_abs'):
        return REPAIR_VALUATIONS.get(type_id, REPAIR_VALUATION)
    gold_reference = REWARD_GOLD_REFERENCES.get(type_id)
    if gold_reference is not None and params.get('max_break_abs'):
        return valuation(gold_reference, items.static_info(gold_reference)[1])
    import craft
    modified = craft.mod_of(type_id)
    festival = FESTIVAL_AFRO_REFERENCES.get(modified[0] if modified else type_id)
    if festival is not None and params.get('max_break_abs'):
        return afro_cost(festival) * multiplier(max(params.get('need_skills') or [0]))
    reference = REWARD_AFRO_REFERENCES.get(type_id)
    if reference is not None and params.get('max_break_abs'):
        return afro_cost(reference) or None
    if not params.get('g_cost') or not params.get('max_break_abs'):
        return None
    # Pouches have no item level. Every gold-priced belt line, including
    # MOD/Jons/event variants, retains its gold valuation converted at
    # 10,000 afro/G for repair only; sale and restoration stay unchanged.
    root, name = items.catalogue().get(type_id, (None, ''))
    if root == items.WEAR and name.startswith('belt_'):
        return params['g_cost'] * 100
    # Skills carry the public item level, unlike several internal set names.
    level = max(params.get('need_skills') or [0])
    if level < 1:
        return None
    ks12 = ks12_reference(type_id, level)
    collectible = collectible_reference(type_id, level)
    base = ks12 if ks12 is not None else collectible if collectible is not None else counterparts().get(type_id)
    if base is None:
        return None
    cost = afro_cost(base)
    if not cost:
        return None
    # Collectibles use the ordinary G tier exactly, including low levels.
    # Their former gold-price conversion is not a second repair ceiling.
    return cost * multiplier(level)


@lru_cache(maxsize=None)
def residence_valuation(gold_type):
    """P repair valuation only; purchase and restoration stay independent."""
    import items
    gold_valuation = valuation(gold_type, items.static_info(gold_type)[1])
    return gold_valuation * RESIDENCE_REPAIR_MULTIPLIER if gold_valuation is not None else None
