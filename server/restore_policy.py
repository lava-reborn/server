"""Factory restoration after repair, priced by the lost factory ceiling."""
import math

import repair_policy

AFRO_MULTIPLIER = 2.5
MODIFIED_AFRO_MULTIPLIER = 5

# Ordinary repair only: Jay's glasses, personal Zuberi armour and the charged healer.
EXCLUDED = frozenset((2185, 1572)) | frozenset(range(35836, 35841))


def ready(current, ceiling):
    """Repair first; 0/1 is exhausted and cannot undergo ordinary repair."""
    return 0 <= current <= ceiling and (current == ceiling or (current, ceiling) == (0, 1))


def afro_multiplier(type_id):
    """The native firearm blueprint mapping, never a client-selected tariff."""
    import residence_gear
    if residence_gear.counterpart(type_id) is not None or type_id in residence_gear.STANDALONE_PRICES:
        return .5
    if type_id in repair_policy.SCARCE_EQUIPMENT:
        return 1
    import craft
    return MODIFIED_AFRO_MULTIPLIER if craft.mod_of(type_id) else AFRO_MULTIPLIER


def base_price(type_id, params):
    """Gold hundredths; an A item's alternate G shop price is not eligibility."""
    import combat
    import items
    if (type_id in EXCLUDED or type_id in repair_policy.SCARCE_EQUIPMENT
            or items.root_of(type_id) not in items.BREAKABLE_ROOTS
            or not combat.gold_item(type_id)):
        return 0
    return params.get("g_cost", 0) or 0


def afro_base_price(type_id, params):
    """Afro equipment, for every player; quest/premium props are not A gear."""
    import combat
    import items
    import residence_gear
    if residence_gear.personal_source(type_id) is not None:
        return residence_gear.shop_price(type_id)
    if type_id in repair_policy.SCARCE_EQUIPMENT:
        return repair_policy.FULL_RESTORE_COST
    if (type_id in EXCLUDED or items.root_of(type_id) not in items.BREAKABLE_ROOTS
            or items.out_of_game(type_id) or params.get("quest")
            or combat.gold_item(type_id)):
        return 0
    return params.get("cost", 0) or 0


def price(params, ceiling, modifier=1, *, currency="gold"):
    """Nearest currency unit, positive halves up; no free positive restoration."""
    factory = params.get("max_break_abs", 0) or 0
    cost = params.get("g_cost" if currency == "gold" else "cost", 0) or 0
    if currency not in ("gold", "afro"):
        raise ValueError("unknown restoration currency")
    if factory <= 0 or ceiling < 0 or ceiling > factory or cost <= 0:
        return None
    lost = factory - ceiling
    if not lost:
        return 0
    return max(1, math.floor(cost * modifier * lost / factory + 0.5))


def quote(type_id, params, ceiling, gold_modifier=1):
    """Server-selected currency and quote, or None for an ineligible model."""
    if type_id in repair_policy.SCARCE_EQUIPMENT:
        return "afro", price(dict(params, cost=repair_policy.FULL_RESTORE_COST),
                             ceiling, currency="afro")
    if base_price(type_id, params):
        return "gold", price(params, ceiling, gold_modifier)
    afro = afro_base_price(type_id, params)
    if afro:
        return "afro", price(dict(params, cost=afro), ceiling,
                             afro_multiplier(type_id), currency="afro")
    return None
