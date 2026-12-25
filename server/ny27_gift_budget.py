"""Tree shop stock and one independent draw per consumed gift."""
from fractions import Fraction
import os
import secrets
from typing import NamedTuple


PRICES = {60140: 55, 60141: 85, 60142: 115, 60143: 175, 60144: 230}
POOLS = {
    60140: (
        (26010, 1, 12), (26023, 1, 12), (25406, 1, 12), (25422, 1, 12), (25708, 1, 12),
        (37670, 1, 30), (801, 1, 30),
    ),
    60141: (
        (26062, 1, 10), (26075, 1, 10), (25167, 1, 10), (25470, 1, 10), (25486, 1, 10), (25740, 1, 10),
        (37672, 1, 30), (822, 1, 30),
    ),
    60142: (
        (25772, 1, 15), (26177, 1, 15), (25218, 1, 15), (25234, 1, 15),
        (37674, 1, 30), (843, 1, 30),
    ),
    60143: (
        (24990, 1, 12), (25288, 1, 12), (25007, 1, 12), (25304, 1, 12), (25804, 1, 12),
        (1219, 1, 30), (864, 1, 30),
    ),
    60144: (
        (25056, 1, 15), (25040, 1, 15), (25820, 1, 15), (6271, 1, 15),
        (1284, 1, 30), (1271, 1, 30),
    ),
}


class Supplies(NamedTuple):
    ammo: int
    rounds: tuple[int, int]
    medical: int
    injector: int
    injector_every: int  # independent one-in-N draw, replaces all five singles
    stones: tuple[int, int]


SUPPLIES = {
    60140: Supplies(6156, (25, 35), 6075, 7102, 30, (1, 2)),
    60141: Supplies(6156, (35, 50), 6076, 7103, 15, (2, 3)),
    60142: Supplies(6162, (45, 65), 6076, 7103, 10, (2, 4)),
    60143: Supplies(6158, (60, 100), 6077, 7104, 5, (3, 5)),
    60144: Supplies(6155, (75, 150), 6077, 7104, 3, (4, 6)),
}
STONES = (6944, 6949, 6954)
SUPPLY_STACKS = frozenset(STONES).union(t for pack in SUPPLIES.values() for t in (pack.ammo, pack.medical))
TOTAL_WEIGHT = 4000
SINGLES = 5


def expected_values(tid):
    """Hundredths of G. Value supplies at clan prices and gems at buyback."""
    import gold_trade
    import inventory
    import items
    import progression
    pack = SUPPLIES[tid]
    prizes = POOLS[tid]
    params = {i: items.params_of(i) for i in
              (*STONES, pack.medical, pack.injector, pack.ammo, *(t for t, _, _ in prizes))}
    if any(not p or items.acquisition_blocked(i) or (i not in STONES and not p.get('g_cost'))
           for i, p in params.items()):
        return None

    def price(i, n):
        mod = inventory.purchase_pmod(i, inventory.BASE_PURCHASE)
        return inventory.buy_price(params[i], items.root_of(i), n, True, mod)

    medical = Fraction(price(pack.injector, 1) + (pack.injector_every - 1) * price(pack.medical, SINGLES),
                       pack.injector_every)
    low, high = pack.rounds
    ammo = Fraction(price(pack.ammo, low) + price(pack.ammo, high), 2)
    rare = sum(price(i, n) * weight for i, n, weight in prizes)
    common_weight = TOTAL_WEIGHT - sum(w for _, _, w in prizes)

    def value(share):
        gem = Fraction(sum(gold_trade.afro_sale_unit(i, params[i], share) for i in STONES) * 100,
                       len(STONES) * progression.GOLD_TO_AFRO_RATE)
        ordinary = ammo + medical + gem * Fraction(sum(pack.stones), 2)
        return (rare + ordinary * common_weight) / TOTAL_WEIGHT

    return value(gold_trade.NPC_SALE_SHARE), value(gold_trade.BASE_SALE_SHARE)


def expected(tid, *, clan_sale=False):
    values = expected_values(tid)
    return values[int(clan_sale)] if values else None


def stock(loc_id):
    import new_year as ny
    import ny27_quests as story
    if (loc_id not in story.TREE_LOCATIONS or os.getenv('LAVA_NY27_LOOTBOXES', '1') != '1'
            or not ny.enabled('sales') or not ny.enabled('quests')):
        return []
    # Never shift a cached trade index to a different gift.
    for tid, price in PRICES.items():
        values = expected_values(tid)
        if not values or min(values) <= price or max(values) > Fraction(price * 6, 5):
            return []
    return list(PRICES)


def _quantity(bounds):
    low, high = bounds
    return low + secrets.randbelow(high - low + 1)


def draw(tid):
    ticket = secrets.randbelow(TOTAL_WEIGHT)
    for prize, count, weight in POOLS[tid]:
        if ticket < weight:
            return ((prize, count),)
        ticket -= weight
    pack = SUPPLIES[tid]
    medical = ((pack.injector, 1) if secrets.randbelow(pack.injector_every) == 0
               else (pack.medical, SINGLES))
    return ((pack.ammo, _quantity(pack.rounds)), medical,
            (secrets.choice(STONES), _quantity(pack.stones)))


def open_locked(inv, p):
    import inventory
    import ny27_runtime
    import new_year as ny
    s = inv.sess
    row = inv.find(p.get('obj'))
    bundle = row and row['type_id'] == ny.FESTIVE_BUNDLE
    if (not row or row['slot'] != inventory.BAG
            or (not ny.enabled('quests') if bundle else row['type_id'] not in PRICES)
            or row['count'] != 1 or row['uniq'] in inv.locked or not ny27_runtime.ready(s)
            or s.on_map or not s.room or s.room.ws or inv.bank):
        inv.ack(inventory.RES_REFUSED)
        return
    if bundle:
        import ny27_quests
        rewards = ny27_quests.masquerade_reward(s.skill_level())
        message = f'Свёрток развёрнут! В рюкзаке {len(rewards)} разных новогодних угощений.'
    else:
        rewards = draw(row['type_id'])
        contents = ', '.join(f'{inventory.item_title(i)} × {n}' for i, n in rewards)
        message = f'{inventory.item_title(row["type_id"])} открыт! В рюкзаке — {contents}.'
    inv.store.delete_item(row['uniq'])
    inv.push_status(row, 0)
    for tid, count in rewards:
        issued = (inv.give_stacked(tid, count) if tid in SUPPLY_STACKS
                  else inv.give_pieces(tid, count))
        if not issued:
            raise ValueError('Missing prize')
    inv.ack(inventory.RES_OK)
    s.answer(message)
