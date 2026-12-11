"""Released P equipment: one counterpart table for shops, prices and repairs.

Loading the declarations never imports the item catalogue or storage. Public
sets are derived once at startup from the approved current A/G ladder.
"""
import copy
import json
import os
from functools import lru_cache

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    'data', 'residence_gear.json')
with open(PATH, encoding='utf-8') as _source:
    _declarations = json.load(_source)
COUNTERPARTS = {int(p): int(g) for p, g in _declarations['counterparts'].items()}
SET_REFERENCES = {int(p): (int(r['afro']), int(r['gold']))
                  for p, r in _declarations['sets'].items()}
PERSONAL_REWARDS = {int(t): int(p) for t, p in _declarations['personal_rewards'].items()}
MODIFICATIONS = {int(t): r for t, r in _declarations.get('modifications', {}).items()}
MIDPOINT_WEAPONS = frozenset(_declarations.get('midpoint_weapons', ()))
if not MIDPOINT_WEAPONS <= COUNTERPARTS.keys():
    raise ValueError('data/residence_gear.json: midpoint weapon has no G counterpart')
STANDALONE_SETS = {int(t): r for t, r in _declarations.get('standalone_sets', {}).items()}
STANDALONE_TYPES = frozenset(t for row in STANDALONE_SETS.values() for t in row['types'])
if (len(STANDALONE_TYPES) != 5 * len(STANDALONE_SETS)
        or STANDALONE_TYPES & (COUNTERPARTS.keys() | PERSONAL_REWARDS.keys() | MODIFICATIONS.keys())
        or any(not isinstance(t, int) or not 0 < t <= 65535 for t in STANDALONE_TYPES)):
    raise ValueError('data/residence_gear.json: overlapping standalone set types')
for _set_id, _row in STANDALONE_SETS.items():
    if (_set_id in SET_REFERENCES or _row['variant'] not in ('A', 'P') or _row['level'] != 18
            or any(len(_row[key]) != 5 or any(type(v) is not int or v < 0 for v in _row[key])
                   for key in ('types', 'armor', 'costs', 'hp', 'st', 'od', 'cp', 'ce'))
            or any(v <= 0 for v in _row['costs'])
            or len(_row['names']) != 5 or any(not isinstance(v, str) or not v.strip() for v in _row['names'])
            or _row['variant'] == 'P' and
               STANDALONE_SETS.get(_row.get('afro'), {}).get('variant') != 'A'):
        raise ValueError('data/residence_gear.json: invalid standalone set %d' % _set_id)
STANDALONE_PRICES = {t: cost for row in STANDALONE_SETS.values() if row['variant'] == 'P'
                     for t, cost in zip(row['types'], row['costs'])}
STANDALONE_AFRO = {t: a for row in STANDALONE_SETS.values() if row['variant'] == 'P'
                   for t, a in zip(row['types'], STANDALONE_SETS[row['afro']]['types'])}
_STANDALONE_BY_AFRO = {a: p for p, a in STANDALONE_AFRO.items()}
if any(not 0 < t <= 65535 or t in COUNTERPARTS or t in PERSONAL_REWARDS
       or r.get('base') not in COUNTERPARTS or not isinstance(r.get('gold'), int)
       or not 0 < r['gold'] <= 65535 or not isinstance(r.get('effect'), str)
       for t, r in MODIFICATIONS.items()):
    raise ValueError('data/residence_gear.json: invalid P modification')
if (any(not 0 < p <= 65535 or not 0 < g <= 65535 or p == g
        for p, g in COUNTERPARTS.items())
        or len(set(COUNTERPARTS.values())) != len(COUNTERPARTS)):
    raise ValueError('data/residence_gear.json: invalid or ambiguous counterparts')
if any(not 0 < t <= 65535 or t in COUNTERPARTS or source not in COUNTERPARTS
       and source not in MODIFICATIONS for t, source in PERSONAL_REWARDS.items()):
    raise ValueError('data/residence_gear.json: invalid personal reward')
_BY_GOLD = {g: p for p, g in COUNTERPARTS.items()}

# Native P models explicitly released before the shop expansion.
RESTORED = {25423: "Узи (P): награда цепочки Анабель «Разобраться с долгами»"}
MEDICINES = frozenset(range(6067, 6073))
REQUIRED_STATUS = 1  # Active weekly/monthly registration and permit all qualify.
STATUS_REQUIRED = "Для использования этого предмета нужна действующая прописка или ВНЖ"
MODEL_UNAVAILABLE = "Этот предмет (P) пока недоступен для использования"


def restored(type_id):
    return (type_id in RESTORED or type_id in COUNTERPARTS
            or type_id in PERSONAL_REWARDS or type_id in MEDICINES or type_id in MODIFICATIONS
            or type_id in STANDALONE_PRICES)


def counterpart(type_id):
    type_id = PERSONAL_REWARDS.get(type_id, type_id)
    return MODIFICATIONS[type_id]['gold'] if type_id in MODIFICATIONS else COUNTERPARTS.get(type_id)


def personal_source(type_id):
    return PERSONAL_REWARDS.get(type_id)


def afro_value(gold_hundredths):
    import progression
    return gold_hundredths * progression.GOLD_TO_AFRO_RATE // progression.GOLD_OUNCE


@lru_cache(maxsize=None)
def shop_price(type_id):
    """Immutable public price; do not retain mutable item frames."""
    import items
    if type_id in STANDALONE_PRICES:
        return STANDALONE_PRICES[type_id]
    gold = counterpart(type_id)
    params = items.static_info(gold)[1]
    value = params.get('g_cost', 0)
    if not isinstance(value, int) or value <= 0:
        raise ValueError('P item %d has no priced G counterpart' % type_id)
    return afro_value(value)


def lay_frame(type_id, params):
    if type_id in COUNTERPARTS:
        if type_id in MIDPOINT_WEAPONS:
            for key, values in midpoint_weapon_fields(type_id):
                params[key] = list(values)
        params.update(cost=shop_price(type_id), g_cost=0, premium=1, exchang=1)


@lru_cache(maxsize=None)
def midpoint_weapon_fields(type_id):
    """Immutable combat fields; modified P frames apply their effect afterwards."""
    import items
    gold = COUNTERPARTS[type_id]
    a = items.params_of(market_afro_counterparts()[gold])
    g = items.params_of(gold)
    fields = ('h_damage_min', 'h_damage_max', 'st_damage_min', 'st_damage_max',
              'max_range', 'opt_range', 'end_opt_range', 'target_size')
    return tuple((key, tuple((lo + hi) // 2 if type(lo) is int and type(hi) is int
                            else (lo + hi) / 2 for lo, hi in zip(a[key], g[key])))
                 for key in fields)


def market_stock(stock):
    """Group each model A/P/G; never add an A/G model absent from this stall."""
    present = set(stock)
    afro_of = market_afro_counterparts()
    gold_of = {a: g for g, a in afro_of.items() if g in present}
    out, seen = [], set()
    for current in stock:
        if current in COUNTERPARTS and COUNTERPARTS[current] in present:
            continue  # An explicit P row joins its G group below.
        if current in STANDALONE_AFRO and STANDALONE_AFRO[current] in present:
            continue
        personal = _STANDALONE_BY_AFRO.get(current)
        gold = current if current in _BY_GOLD else gold_of.get(current)
        if personal in present:
            group = (current, personal)
        elif gold is not None:
            group = (afro_of[gold] if afro_of[gold] in present else None, _BY_GOLD[gold], gold)
        else:
            group = (current,)
        for type_id in group:
            if type_id is not None and type_id not in seen:
                seen.add(type_id)
                out.append(type_id)
    return out


@lru_cache(maxsize=1)
def market_afro_counterparts():
    # The same established A/G pairing already determines repair valuation;
    # resolve it once, without another model-name matching implementation.
    import repair_policy
    references = repair_policy.counterparts()
    return {g: references[g] for g in _BY_GOLD}


def with_sets(doc):
    """Build the agreed integer midpoint, without changing either source set."""
    result = copy.deepcopy(doc)
    rows = result['sets']
    numeric = ('armor_class', 'max_break_abs', 'weight')
    for set_id, (afro_id, gold_id) in SET_REFERENCES.items():
        if str(set_id) in rows:
            raise ValueError('P set overlaps an existing set: %d' % set_id)
        afro, gold = rows[str(afro_id)], rows[str(gold_id)]
        if (afro['variant'] != 'A' or gold['variant'] != 'G'
                or afro['family'] != gold['family'] or afro['level'] != gold['level']
                or gold['level'] > 17):
            raise ValueError('P set has incompatible A/G references: %d' % set_id)
        pset = copy.deepcopy(gold)
        pset['variant'] = 'P'
        pset['name'] = gold['name'].replace('[G]', '[P]')
        pset['_source'] = 'Approved midpoint of sets %d/%d' % (afro_id, gold_id)
        pset['bonus'] = {}
        for count in set(afro.get('bonus', {})) | set(gold.get('bonus', {})):
            a, g = afro.get('bonus', {}).get(count, {}), gold.get('bonus', {}).get(count, {})
            pset['bonus'][count] = {k: (a.get(k, 0) + g.get(k, 0)) // 2 for k in a.keys() | g.keys()}
        for slot, gp in gold['members'].items():
            ap, pp = afro['members'][slot], pset['members'][slot]
            if ap.get('need') != gp.get('need'):
                raise ValueError('P set requires an explicit requirements decision: %d' % set_id)
            pp['type'] = _BY_GOLD[gp['type']]
            pp['name'] = gp['name'].replace('[G]', '[P]')
            pp.update(cost=afro_value(gp['g_cost']), g_cost=0, premium=1, exchang=1)
            for key in set(numeric) | {k for k in ap.keys() | gp.keys() if k.startswith('bonus_')}:
                pp[key] = (ap.get(key, 0) + gp.get(key, 0)) // 2
        rows[str(set_id)] = pset
    slots = ('helm', 'shirt', 'armor', 'pants', 'boots')
    for set_id, spec in STANDALONE_SETS.items():
        if str(set_id) in rows:
            raise ValueError('Standalone set overlaps an existing set: %d' % set_id)
        source = rows[str(spec['source'])]
        row = {k: copy.deepcopy(spec[k]) for k in ('name', 'level', 'variant', 'family', 'res', 'desc', 'bonus')}
        row['members'] = {}
        for i, slot in enumerate(slots):
            piece = {k: copy.deepcopy(v) for k, v in source['members'][slot].items() if not k.startswith('_')}
            piece.update(type=spec['types'][i], name=spec['names'][i]
                         + '[18][' + spec['variant'] + ']', desc=spec['desc'],
                         armor_class=spec['armor'][i], cost=spec['costs'][i], g_cost=0,
                         premium=int(spec['variant'] == 'P'), exchang=1,
                         need={'Телосложение': 18, 'Стрельба': 18})
            for key in ('hp', 'st', 'od', 'cp', 'ce'):
                piece['bonus_' + key] = spec[key][i]
            row['members'][slot] = piece
        rows[str(set_id)] = row
    return result


def status_error(type_id, character):
    """Only a server Character decides entitlement; no per-action DB reads."""
    if not restored(type_id):
        return MODEL_UNAVAILABLE
    if character is None or character.premium_level() < REQUIRED_STATUS:
        return STATUS_REQUIRED
    if type_id in MEDICINES:
        import items
        import progression
        required = max(items.params_of(type_id).get('need_skills') or [0])
        if character.skill_level(progression.MEDICINE) < required:
            return 'Для применения нужен навык «Медицина» %d.' % required
    return None
