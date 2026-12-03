"""Independent runtime-only range templates; no real item is overwritten."""
import copy
import json
import math
import item_templates
import item_type_ids
from pathlib import Path
from training import config

FIRST, LAST = config.ITEM_FIRST, config.ITEM_LAST
SOURCES = {}
COPIES = {}
SIMULATOR_COPIES = {}
PROFILE_SOURCES = {}
SIMULATOR_FIRST, SIMULATOR_LAST = config.SIMULATOR_FIRST, config.SIMULATOR_LAST
FRAMES = {}
REFERENCE_PRICES = {}
PROTOTYPES = {}
PROTOTYPE_FIRST = config.PROTOTYPE_FIRST
SIMULATOR_GUN_BASE = 900000
PATH = Path(__file__).resolve().parents[2] / 'data' / 'training_items.json'
# Only combat/handling data may differ; identity, transfers and currencies cannot.
FIELDS = frozenset(('h_damage_min', 'h_damage_max', 'st_damage_min', 'st_damage_max',
    'fire_times', 'fire_costs', 'fire_mods', 'max_range', 'opt_range', 'end_opt_range',
    'target_size', 'clip_size', 'reload_time', 'reload_cost', 'piercing',
    'armor_class', 'max_break_abs', 'weight', 'range_mod', 'acc_mod', 'dam_mod', 'st_mod',
    'bonus_hp', 'bonus_st', 'bonus_od'))


def is_copy(type_id):
    return type_id in SOURCES


def source_type(type_id):
    return SOURCES.get(type_id, type_id)


def profile_source(type_id):
    return PROFILE_SOURCES.get(type_id, type_id if type_id in PROTOTYPES else source_type(type_id))


def prototype_rows():
    from training import formulas as training_formulas
    if not training_formulas.available():
        return {}
    return {PROTOTYPE_FIRST + int(source) - SIMULATOR_GUN_BASE: dict(record, simulator_id=int(source))
            for source, record in training_formulas.data()['experimental_guns'].items()}


def copy_type(type_id, simulator=False):
    return (SIMULATOR_COPIES if simulator else COPIES)[type_id]


def available(source, simulator=False):
    if not simulator:
        return True
    from training import formulas as training_formulas
    return source not in training_formulas.disabled_sources()


def static_info(type_id):
    command, params = FRAMES[type_id]
    return command, copy.deepcopy(params)


_REGISTERED = False


def register_sets_and_strings():
    global _REGISTERED
    if _REGISTERED:
        return
    # The shared TCP/HTTP bootstrap must run before catalogues are cached.
    from training.engines import install
    install()
    from training import catalog
    prepare(catalog.item_catalogue())
    _REGISTERED = True


def candidate(base, changes):
    """Checked independent values, shared by the description and real combat."""
    result = copy.deepcopy(base)
    for key, value in changes.items():
        if key not in FIELDS or key not in base:
            raise ValueError('Unsupported training field: ' + key)
        values = value if isinstance(value, list) else [value]
        if isinstance(base[key], list) != isinstance(value, list) or (
                isinstance(value, list) and len(value) != len(base[key])):
            raise ValueError('Wrong training field shape: ' + key)
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not 0 <= x <= 1000000 for x in values):
            raise ValueError('Invalid training number: ' + key)
        if key in ('clip_size', 'max_break_abs') and (not isinstance(value, int) or value < 1):
            raise ValueError('Positive training integer required: ' + key)
        if key in ('max_range', 'target_size', 'fire_times', 'fire_costs') and any(x <= 0 for x, mode in zip(values, result['fire_mods']) if mode):
            raise ValueError('Active mode timing/cost must be positive')
        result[key] = copy.deepcopy(value)
    for low, high in (('h_damage_min', 'h_damage_max'), ('st_damage_min', 'st_damage_max'),
                      ('opt_range', 'end_opt_range'), ('end_opt_range', 'max_range')):
        if low not in changes and high not in changes:
            continue
        if low in result and high in result:
            lower = result[low] if isinstance(result[low], list) else [result[low]]
            upper = result[high] if isinstance(result[high], list) else [result[high]]
            if any(a > b for a, b in zip(lower, upper)):
                raise ValueError('Invalid training interval: ' + low)
    return result


def validate_ammunition(frames, roots):
    """Check both directions once at preparation; never during shots/loading."""
    import items
    if set(frames) != set(roots):
        raise ValueError('Training frame/root mismatch')
    ammunition = {t for t, root in roots.items() if root == items.AMMO}
    used = set()
    for weapon, root in roots.items():
        if root != items.FIRE_ARM:
            continue
        compatible = frames[weapon][1].get('comp_array', ())
        if not compatible or any(rounds not in ammunition for rounds in compatible):
            raise ValueError('Training weapon has unavailable ammunition: %s' % weapon)
        used.update(compatible)
    if ammunition - used:
        raise ValueError('Training ammunition has no weapon: %s' % sorted(ammunition - used))


def registered_ids(sources, catalogue, namespace='baseline'):
    registry = json.loads((PATH.parent / 'training_item_ids.json').read_text(encoding='utf-8'))
    if registry.get('version') != 1:
        raise ValueError('Unsupported training type registry')
    namespaces = {name: {int(source): target for source, target in registry.get(name, {}).items()}
                  for name in ('baseline', 'simulator')}
    ids = namespaces[namespace]
    reserved = set(registry['reserved'])
    targets = [target for mapping in namespaces.values() for target in mapping.values()]
    if (len(set(targets)) != len(targets) or set(targets) & reserved
            or any(not item_type_ids.private(t) or t in catalogue for t in targets)
            or any(not item_type_ids.private(t) or t in catalogue for t in reserved)):
        raise ValueError('Training type registry collision')
    if any(not SIMULATOR_FIRST <= target <= SIMULATOR_LAST
           for target in namespaces['simulator'].values()):
        raise ValueError('Simulator type registry outside its namespace')
    if any(not FIRST <= target <= config.BASELINE_LAST for target in namespaces['baseline'].values()):
        raise ValueError('Baseline type registry outside its namespace')
    if sources is None:
        return ids
    sources = tuple(sources)
    missing = set(sources) - ids.keys()
    if missing:
        raise ValueError('Append new %s sources to training_item_ids.json: %s' % (namespace, sorted(missing)))
    return {t: ids[t] for t in sources}


def prepare(sources):
    if COPIES:
        return
    import items
    table = items.catalogue()
    prototypes = prototype_rows()
    originals = sorted(set(sources) - set(prototypes))
    if (any(t in table for t in prototypes)
            or any(not PROTOTYPE_FIRST <= t <= config.PROTOTYPE_LAST for t in prototypes)):
        raise ValueError('Training prototype type range collision')
    overrides = json.loads(PATH.read_text(encoding='utf-8-sig')).get('items', {})
    if any(int(t) not in sources for t in overrides):
        raise ValueError('Unknown training override source')
    copies = registered_ids(originals, table)
    reserved = set(json.loads((PATH.parent / 'training_item_ids.json').read_text(encoding='utf-8'))['reserved'])
    if (set(prototypes) & set(copies.values()) or not set(prototypes) <= reserved
            or any(t in table or not PROTOTYPE_FIRST <= t <= config.PROTOTYPE_LAST for t in prototypes)):
        raise ValueError('Training prototype type range collision')
    frames = {}
    prices = {}
    for source, target in copies.items():
        command, base = items.static_info(source, player_blade_cost=False)
        from training import balance as training_balance
        base = training_balance.before_release(source, copy.deepcopy(base))
        from training import legacy as training_legacy
        from training import ammo as training_ammo
        base = training_ammo.parameters(source, training_legacy.apply(source, copy.deepcopy(base)))
        prices[source] = (base.get('cost', 0) or 0, base.get('g_cost', 0) or 0,
                          (base.get('sell_num', 1) or 1) if items.root_of(source) == items.AMMO else 1)
        params = training_balance.apply(source, candidate(base, overrides.get(str(source), {})))
        if source in training_legacy.CLASSIC:
            params = training_legacy.apply(source, params)
        params = training_ammo.parameters(source, params)
        if items.root_of(source) == items.FIRE_ARM:
            from training import display as training_display
            params['weapon_type'] = training_display.weapon_class(source)
        from training import effects as training_effects
        effect = training_effects.definition(source)
        if effect is not None:
            params.update(bonus_act_time=effect['duration'], bonus_prob=100,
                          effects=[training_effects.FIRST + source], effects_prob=[100])
            for key, field in zip(('str_bonus', 'dex_bonus', 'sta_bonus', 'per_bonus', 'int_bonus'), effect['bonuses']['attribs']):
                params[key] = field
        params.update(type=target, cost=0, g_cost=0, sell_mod=0, premium=0, exchang=0)
        params.pop('bg_p_cost', None)
        if 'comp_array' in params:
            params['comp_array'] = [copies[a] for a in params['comp_array'] if a in copies]
        frames[target] = command, params
    roots = {target: table[source][0] for source, target in copies.items()}
    prototype_sources = {}
    for target, record in prototypes.items():
        command, base = items.static_info(record['base'], player_blade_cost=False)
        params = copy.deepcopy(base)
        definition = record['data']
        for field in FIELDS | {'need_skills_m', 'need_skills', 'need_specs_m', 'need_specs', 'comp_array', 'cost', 'g_cost'}:
            if field in definition:
                params[field] = copy.deepcopy(definition[field])
        params.update(type=target, cost=0, g_cost=0, sell_mod=0, premium=0, exchang=0)
        params['comp_array'] = [copies[a] for a in definition['comp_array'] if a in copies]
        frames[target] = command, params
        roots[target] = items.FIRE_ARM
        copies[target] = target
        prototype_sources[target] = record['base']
        prices[target] = definition['cost'], definition['g_cost'], 1
    validate_ammunition(frames, roots)
    from training import formulas as training_formulas
    from training import sets as training_sets
    simulator_copies = dict(copies)
    simulator_ids = registered_ids(None, table, 'simulator') if training_formulas.available() else {}
    profile_sources = {}
    for source, old_type in copies.items():
        if not training_formulas.available():
            break
        if source in prototypes or not available(source, True):
            continue
        command, old = frames[old_type]
        fields = training_formulas.data().get('equipment', {}).get(str(source))
        if fields is None:
            continue
        params = copy.deepcopy(old)
        # The source's absent bonus means zero, not the old normalized bonus.
        for field in tuple(params):
            if field.startswith('bonus_'):
                params.pop(field)
        params.update(copy.deepcopy(fields))
        selected = training_sets.for_source(source, simulator=True)
        if selected is not None:
            params['set_type'] = selected[0]
        if params == old:
            continue
        if source not in simulator_ids:
            raise ValueError('Append simulator source to training_item_ids.json: %s' % source)
        target = simulator_ids[source]
        if target > SIMULATOR_LAST or target in table or target in frames:
            raise ValueError('Simulator type range collision')
        params['type'] = target
        frames[target] = command, params
        roots[target] = table[source][0]
        simulator_copies[source] = target
        profile_sources[target] = source
    validate_ammunition(frames, roots)
    # Private profiles rewrite the source requirements after copying native
    # frames. Ordinary level captions/gates would be stale in these copies.
    for _command, params in frames.values():
        for field in ('equip_level', 'equip_allowance', 'buff_level'):
            params.pop(field, None)
    # Register generic catalogue hooks before publishing range indexes.
    sources_by_type = {t: s for s, t in copies.items()}
    sources_by_type.update(prototype_sources)
    sources_by_type.update(profile_sources)
    supported_effects = {target for target, source in sources_by_type.items()
                         if training_effects.definition(source) is not None}
    import mode_extensions
    import sets
    from training import layout, opponents
    strings = dict(opponents.NAMES)
    strings.update(layout.NAMES)
    strings.update(training_sets.strings())
    mode_extensions.register(frames=frames, sources=sources_by_type,
        set_document=training_sets.document(copies, simulator_copies), strings=strings,
        catalogue=table, commands=items.SI_COMMAND, effects=supported_effects,
        variants=sets.VARIANTS + ('P',))
    COPIES.update(copies)
    SIMULATOR_COPIES.update(simulator_copies)
    PROFILE_SOURCES.update(profile_sources)
    SOURCES.update({t: s for s, t in copies.items()})
    SOURCES.update(prototype_sources)
    SOURCES.update(profile_sources)
    PROTOTYPES.update(prototypes)
    FRAMES.update(frames)
    REFERENCE_PRICES.update(prices)
