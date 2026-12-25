"""Shared combat equations from the pinned 11.11.2026 simulator profile.

The game and the training adapter use one implementation. Static tables are
read once; hit resolution does not import the range or read files/databases.
"""
from functools import lru_cache
import json
import math
from pathlib import Path
import re
from types import MappingProxyType

import progression

PATH = Path(__file__).resolve().parents[1] / 'data/training_simulator_formulas.json'
KEY = 'simulator-v1'
SNAPSHOT_VERSION = 1
INTELLECT_BASE = 5
DAMAGE_PER_INTELLECT = .03
HEAL_PER_INTELLECT = .04
COOLDOWN_PER_INTELLECT = .1
MIN_COOLDOWN = 2.0
SIMULATOR_MEDICINE_COOLDOWN = 4.0
MAX_ARMOUR_SHARE = .9
ARMOUR_LEVEL_GAP = 1
MOB_CRIT_FLOOR = 5.0
LEVEL_SPREAD = .6
LEVEL_DAMAGE = .12
MIN_LEVEL_DAMAGE = .1
GAP_MAX = 3
ORDINARY_LEVEL_ACCURACY = .05
PLAYER_HIT_CAP = .95
MOB_HIT_CAP = .95
SINGLE_SHOT_SPREAD = .8
RIFLE_SPREAD = .95
MOB_BALANCE_DIVISOR = 1.5
# Calibrate the contest to 25% at permanent CP/CE 40/40. Offensive
# potential prevents low or zero CP receiving a free 25% critical chance.
_PVP_CRIT_OFFSET = math.log((87 * -math.expm1(-2) - 22) / 22)


@lru_cache(maxsize=1)
def data():
    raw = json.loads(PATH.read_text(encoding='utf-8'))
    if raw.get('version') != SNAPSHOT_VERSION or raw.get('engine') != KEY:
        raise ValueError('Unsupported simulator snapshot')
    if not re.fullmatch(r'[0-9a-f]{40}', raw.get('source_commit', '')):
        raise ValueError('Simulator source revision must be pinned')
    expected = dict(INT_DAMAGE=DAMAGE_PER_INTELLECT, INT_HEAL=HEAL_PER_INTELLECT,
                    INT_COOLDOWN=COOLDOWN_PER_INTELLECT, COOLDOWN_FLOOR=MIN_COOLDOWN,
                    ARMOR_SHARE_CAP=MAX_ARMOUR_SHARE, ARMOR_GAP=ARMOUR_LEVEL_GAP,
                    MOB_CRIT_FLOOR=MOB_CRIT_FLOOR / 100,
                    LEVEL_SPREAD=LEVEL_SPREAD, LEVEL_DAMAGE=LEVEL_DAMAGE)
    if raw.get('equations') != expected:
        raise ValueError('Simulator equations changed; port and version the engine before exporting')
    tables = [raw['weapon_scale'], *raw['class_scale'].values()]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 < v <= 100
           for table in tables for v in table.values()):
        raise ValueError('Invalid simulator calibration')
    if (len(raw['mob_records']) > 2048 or any(type(index) is not int or not 0 <= index < len(raw['mob_records'])
                                           for index in raw['mobs'].values())
            or any(not 1 <= len(record['modes']) <= 3 for record in raw['mob_records'])):
        raise ValueError('Invalid simulator mob profiles')
    return raw


@lru_cache(maxsize=1)
def coefficients():
    raw = data()
    armour = {int(k): v for k, v in raw['armour_reference'].items()}
    gaps = {int(k): {int(g): v for g, v in row.items()} for k, row in raw['gap_table'].items()}
    valid = lambda v: not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    if (set(armour) != set(range(1, 21)) or any(not valid(v) or v <= 0 for v in armour.values())
            or any(k not in range(1, 21) or any(g not in (1, 2, 3) or not valid(v) or not 0 < v <= 1
                for g, v in row.items()) for k, row in gaps.items())):
        raise ValueError('Invalid simulator equation coefficients')
    return MappingProxyType(armour), MappingProxyType({k: MappingProxyType(row) for k, row in gaps.items()})


def intellect(character):
    return max(0, character.attr(progression.INTELLECT) - INTELLECT_BASE)


def attribute_multiplier(character, per_point):
    """Every applied INT point uses the ordinary damage/healing formula."""
    return 1 + per_point * intellect(character)


def healing_multiplier(character):
    return attribute_multiplier(character, HEAL_PER_INTELLECT)


def cooldown_seconds(character):
    return max(MIN_COOLDOWN, SIMULATOR_MEDICINE_COOLDOWN - COOLDOWN_PER_INTELLECT * intellect(character))


def level(actor):
    return actor.character().level if actor.is_player else actor.stats.level


def reference_armour(target_level):
    return coefficients()[0][max(1, min(20, target_level))]


@lru_cache(maxsize=1)
def ordinary_plus_two():
    """Ordinary fights use the reviewed +2 curve; the pinned range stays intact."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    if raw['source_commit'] != data()['source_commit']:
        raise ValueError('Combat catalogue and equations have different sources')
    factors = {int(key): value for key, value in raw['ordinary_plus_two'].items()}
    original = coefficients()[1]
    if any(level not in original or isinstance(value, bool) or not isinstance(value, (int, float))
           or not math.isfinite(value) or not original[level][2] <= value <= original[level][1]
           for level, value in factors.items()):
        raise ValueError('Invalid ordinary +2 damage coefficients')
    return MappingProxyType(factors)


@lru_cache(maxsize=1)
def ordinary_plus_three():
    """Reviewed ordinary +3 encounter curve, separate from bosses and the range."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    if raw['source_commit'] != data()['source_commit']:
        raise ValueError('Combat catalogue and equations have different sources')
    factors = raw['ordinary_plus_three']
    if (set(factors) != {'player_damage_ratio', 'mob_damage_ratio'}
            or any(isinstance(value, bool) or not isinstance(value, (int, float))
                   or not math.isfinite(value) or not 0 < value <= 1 for value in factors.values())):
        raise ValueError('Invalid ordinary +3 damage coefficients')
    return MappingProxyType(factors)


@lru_cache(maxsize=1)
def ordinary_mob_pressure():
    """Live camp pressure; private range, bosses and site copies stay separate."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    row = raw.get('ordinary_mob_pressure') if isinstance(raw, dict) else None
    fields = {'damage_scale', 'high_gap_damage_scale', 'stamina_ratio', 'senior_stamina_ratio', 'hard_gap_stamina_scale',
              'stamina_levels', 'crit_bounds', 'crit_bonus_by_gap', 'player_damage_ratios',
              'camp_hard_gap_damage_ratios', 'player_crit_ratios', 'plus_two_damage_ratio'}
    arrays = ('stamina_levels', 'crit_bounds', 'crit_bonus_by_gap', 'player_damage_ratios',
              'camp_hard_gap_damage_ratios', 'player_crit_ratios')
    if (not isinstance(row, dict) or set(row) != fields
            or any(not isinstance(row[key], list) for key in arrays)
            or any(not isinstance(pair, list) for pair in row['crit_bounds'])):
        raise ValueError('Invalid ordinary mob pressure')
    bounds = row['crit_bounds']
    if (raw.get('source_commit') != data()['source_commit']
            or len(row['stamina_levels']) != 2
            or any(type(v) is not int for v in row['stamina_levels'])
            or not 1 <= row['stamina_levels'][0] < row['stamina_levels'][1] <= 20
            or any(isinstance(row[k], bool) or not isinstance(row[k], (int, float))
                   or not math.isfinite(row[k]) or not 0 <= row[k] <= 5
                   for k in ('damage_scale', 'high_gap_damage_scale', 'stamina_ratio', 'senior_stamina_ratio', 'hard_gap_stamina_scale'))
            or not .5 <= row['damage_scale'] <= 2 or not 1 <= row['high_gap_damage_scale'] <= 3
            or not 1 <= row['hard_gap_stamina_scale'] <= 2
            or isinstance(row['plus_two_damage_ratio'], bool)
            or not isinstance(row['plus_two_damage_ratio'], (int, float))
            or not math.isfinite(row['plus_two_damage_ratio'])
            or len(row['player_damage_ratios']) != 5
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) or not 0 < v <= 1 for v in row['player_damage_ratios'])
            or not 0 < row['plus_two_damage_ratio'] <= row['player_damage_ratios'][1]
            or len(row['camp_hard_gap_damage_ratios']) != 3
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) or not 0 < v <= 1 for v in row['camp_hard_gap_damage_ratios'])
            or len(row['player_crit_ratios']) != 9
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) or not 0 <= v <= 2 for v in row['player_crit_ratios'])
            or row['player_crit_ratios'][4] != 1 or row['player_crit_ratios'][-1] != 0
            or list(row['player_crit_ratios']) != sorted(row['player_crit_ratios'], reverse=True)
            or len(bounds) != 6
            or any(len(pair) != 2 or any(type(v) is not int for v in pair)
                   or not 0 <= pair[0] <= pair[1] <= 100 for pair in bounds)
            or len(row['crit_bonus_by_gap']) != 6
            or any(type(v) is not int or not 0 <= v <= 100 for v in row['crit_bonus_by_gap'])
            or row['crit_bonus_by_gap'][:3] != [0, 0, 0]
            or list(row['crit_bonus_by_gap']) != sorted(row['crit_bonus_by_gap'])
            or any(bounds[i][j] > bounds[i + 1][j] for i in range(5) for j in range(2))):
        raise ValueError('Invalid ordinary mob pressure')
    return MappingProxyType(dict(row, crit_bounds=tuple(tuple(pair) for pair in bounds),
                                 crit_bonus_by_gap=tuple(row['crit_bonus_by_gap']),
                                 player_crit_ratios=tuple(row['player_crit_ratios']),
                                 camp_hard_gap_damage_ratios=tuple(row['camp_hard_gap_damage_ratios']),
                                 stamina_levels=tuple(row['stamina_levels']),
                                 player_damage_ratios=tuple(row['player_damage_ratios'])))


def ordinary_attacker(shooter, target, ordinary):
    return (ordinary and not shooter.is_player and target.is_player
            and getattr(shooter.stats, 'role', None) in ('mob', 'animal', 'turret')
            and not getattr(shooter, '_holding_prepared', False))


def world_boss_defence(target, ordinary=False):
    """Room-local ceilings only; shared stats and private/site copies stay intact."""
    if (ordinary and not target.is_player and getattr(target.stats, 'role', None) == 'boss'
            and not getattr(target, '_holding_prepared', False)
            and getattr(target, 'training_ground', None) is None):
        return getattr(target, '_world_boss_defence_ceiling', None)
    return None


def target_defence_level(target, ordinary=False):
    actual = level(target)
    if ordinary and not target.is_player and getattr(target.stats, 'role', None) == 'boss':
        # Preserve the previously reviewed gentle boss equivalence. A local
        # ceiling may only lower resistance, never make a weaker boss harder.
        actual -= 2
        ceiling = world_boss_defence(target, ordinary)
        if ceiling is not None:
            actual = min(actual, ceiling[0])
    return actual


def prepare_world_boss_defence(rc, target=None):
    """Snapshot native ordinary defenders once on room creation/boss arrival.

    The highest ordinary level in this room supplies the armour/antikrit
    ceilings. Rooms without ordinary inhabitants retain their old rules.
    Dead/absent ordinary inhabitants still define the room's difficulty.
    """
    targets = [mob for mob in (rc.mobs.values() if target is None else (target,))
               if mob.stats.role == 'boss' and not getattr(mob, '_holding_prepared', False)
               and getattr(mob, 'training_ground', None) is None
               and mob.type_id in world_boss_damage_references()]
    if not targets:
        return
    ordinary = [mob.stats for mob in rc.mobs.values()
                if not getattr(mob, '_holding_prepared', False)
                and mob.stats.role in ('mob', 'animal', 'turret') and mob.stats.can_attack]
    highest = max((stats.level for stats in ordinary), default=None)
    peers = [stats for stats in ordinary if stats.level == highest]
    ceiling = ((highest, max(getattr(stats, 'world_boss_reference_armor', stats.armor)
                             for stats in peers), max(stats.crit_evade for stats in peers))
               if peers else None)
    for mob in targets:
        mob._world_boss_defence_ceiling = ceiling


def _defence_value(target, name, values):
    if values is None:
        return getattr(target, name)()
    if name not in values:
        values[name] = getattr(target, name)()
    return values[name]


def split(shooter, target, damage, piercing, critical, stamina_left, stamina_damage=0, melee=False, rifle=False, ordinary=False, defence=None):
    pressure_stamina = 0
    if ordinary_attacker(shooter, target, ordinary) and not getattr(shooter.stats, 'plain_weapon', False):
        pressure = ordinary_mob_pressure()
        scale = pressure['damage_scale']
        if level(shooter) - level(target) >= 5:
            scale *= pressure['high_gap_damage_scale']
        damage = max(1, int(damage * scale)) if damage > 0 else 0
        low, high = pressure['stamina_levels']
        step = max(0, min(1, (level(shooter) - low) / (high - low)))
        ratio = pressure['stamina_ratio'] + step * (pressure['senior_stamina_ratio'] - pressure['stamina_ratio'])
        if level(shooter) - level(target) >= 2:
            ratio *= pressure['hard_gap_stamina_scale']
        stamina_damage = int(stamina_damage * scale)
        pressure_stamina = int(damage * ratio)
    if shooter.is_player and not target.is_player and getattr(target.stats, 'role', None) != 'object':
        player_level = level(shooter)
        gap = target_defence_level(target, ordinary) - player_level
        camp = (ordinary and getattr(target.stats, 'role', None) in ('mob', 'animal', 'turret')
                and not getattr(target, '_holding_prepared', False))
        # Ordinary PvE moves the reviewed difficulty steps up one level:
        # +1 uses the former equal-level factor, +5 the former +4 factor.
        # The private simulator and player-versus-player formulas stay pinned.
        if ordinary:
            gap -= 1
        factors = coefficients()[1].get(max(1, min(20, player_level)), {})
        factor = factors.get(min(gap, GAP_MAX), 1) if gap >= 1 else 1
        if ordinary and gap == 2:
            factor = ordinary_plus_two().get(player_level, factor)
        elif ordinary and gap == 3 and getattr(target.stats, 'role', None) in ('mob', 'animal', 'turret'):
            factor = max(factors.get(GAP_MAX, 1), ordinary_plus_two().get(player_level, factors.get(2, 1))
                         * ordinary_plus_three()['player_damage_ratio'])
        if ordinary and gap >= 1:
            pressure = ordinary_mob_pressure()
            # Retune ordinary +2, preserving site copies and the reviewed boss
            # +4 equivalence. Base weapon damage and armour stay unchanged.
            if (gap == 1 and not getattr(target, '_holding_prepared', False)
                    and getattr(target.stats, 'role', None) in ('mob', 'animal', 'turret', 'boss')):
                factor *= pressure['plus_two_damage_ratio']
            else:
                factor *= (pressure['camp_hard_gap_damage_ratios'][min(gap - 2, 2)]
                           if camp and gap >= 2 else pressure['player_damage_ratios'][min(gap, 4)])
        # At +5 and above, do not turn an absorbed pellet into guaranteed
        # one-point damage. Keep fractional penetration until this rounding.
        floor = 0 if camp and gap >= 4 else 1
        damage = max(floor, int(damage * factor)) if damage > 0 else 0
        stamina_damage = int(stamina_damage * factor)
    elif (ordinary and not shooter.is_player and target.is_player
            and getattr(shooter.stats, 'role', None) in ('mob', 'animal', 'turret')
            and level(shooter) - level(target) == 4):
        factor = ordinary_plus_three()['mob_damage_ratio']
        damage = max(1, int(damage * factor)) if damage > 0 else 0
        stamina_damage = int(stamina_damage * factor)
        pressure_stamina = int(pressure_stamina * factor)
    left = max(0, stamina_left)
    if critical:
        stamina = 0 if melee else min(damage, left)
        return damage, stamina + min(pressure_stamina, max(0, left - stamina))
    raw_armour = max(0, _defence_value(target, 'armor', defence))
    ceiling = world_boss_defence(target, ordinary) if shooter.is_player else None
    armour = (min(raw_armour, ceiling[1]) if ceiling is not None else raw_armour) / max(.5, piercing)
    if rifle and not melee:
        previous_armour = raw_armour / max(.5, piercing)
        share = min(MAX_ARMOUR_SHARE, previous_armour / (previous_armour + reference_armour(level(target))))
        if ceiling is not None:
            # Lower reference armour alone would increase rifle absorption.
            # Keep the better of the old rule and the capped local rule.
            share = min(share, armour / (armour + reference_armour(target_defence_level(target, ordinary))))
    else:
        share = min(1, armour / max(1, reference_armour(level(shooter) - ARMOUR_LEVEL_GAP)))
    moved = int(damage * share)
    stamina = stamina_damage + moved
    spent = min(stamina, left)
    return (damage - moved + max(0, stamina - left),
            spent + min(pressure_stamina, max(0, left - spent)))


def _vaccine_points(actor):
    if not actor.is_player:
        return 0
    session = getattr(actor, 'sess', None)
    manager = getattr(session, 'effects', None)
    if not manager or getattr(session, 'training_effects', None) is not None:
        return 0
    active = manager.active.get('barmaley_vaccine')
    if active and active.deadline > manager.clock():
        import new_year
        return new_year.VACCINE_CRIT_POINTS
    return 0


def _vaccine_chance(shooter, target, chance, low, high):
    delta = _vaccine_points(shooter) - _vaccine_points(target)
    return max(low, min(high, chance + delta)) if delta else chance


def critical_chance(shooter, target, chance, optimal=True, *, ordinary=False):
    if shooter.is_player and not optimal:
        return 0
    if (ordinary and shooter.is_player and not target.is_player
            and getattr(target.stats, 'role', None) in ('mob', 'animal', 'turret', 'boss')
            and not getattr(target, '_holding_prepared', False)):
        gap = target_defence_level(target, ordinary) - level(shooter)
        ceiling = world_boss_defence(target, ordinary)
        if ceiling is not None:
            # Both native Mob evade accessors return this same stat; callers
            # already subtracted it before entering this shared chance gate.
            chance += max(0, target.stats.crit_evade - ceiling[2])
        ratio = ordinary_mob_pressure()['player_crit_ratios'][max(-4, min(4, gap)) + 4]
        chance = max(0, chance) * ratio
    low, high = 0, 100
    if not shooter.is_player and target.is_player:
        if ordinary_attacker(shooter, target, ordinary):
            gap = max(0, min(5, level(shooter) - level(target)))
            pressure = ordinary_mob_pressure()
            low, high = pressure['crit_bounds'][gap]
            # Add before clamping: the player's full antikrit still offsets it.
            chance = max(low, min(high, chance + pressure['crit_bonus_by_gap'][gap]))
        else:
            low = MOB_CRIT_FLOOR
            chance = max(low, chance)
    chance = _vaccine_chance(shooter, target, max(0, min(100, chance)), low, high)
    if ordinary and not optimal:
        chance *= .5
    return chance


def critical(shooter, target, chance, optimal=True, *, ordinary=False):
    if shooter.is_player and not optimal:
        return False
    import combat
    return combat.roll(critical_chance(shooter, target, chance, optimal, ordinary=ordinary))


def pvp_critical_chance(cp, ce, temporary_cp=0, temporary_ce=0, optimal=True):
    """Opposed ratings and offensive potential, bounded smoothly by 3..90%.

    Permanent ratings retain full weight. Consumables taper equally towards
    thirty effective points, separately from equipment. CP/CE 40/40 gives 25%.
    Forty points of advantage multiply the odds of the bounded share by e.
    """
    def rating(permanent, temporary):
        extra = max(0, temporary)
        return max(0, permanent) + 30 * (extra / (30 + extra))

    attack = rating(cp, temporary_cp)
    defence = rating(ce, temporary_ce)
    # A stable sigmoid avoids overflow even for administrative stats.
    advantage = (attack - defence) / 40 - _PVP_CRIT_OFFSET
    tail = math.exp(-abs(advantage))
    share = 1 / (1 + tail) if advantage >= 0 else tail / (1 + tail)
    potential = -math.expm1(-attack / 20)
    chance = 3 + 87 * potential * share
    return chance if optimal else 0


def ranged_critical_chance(shooter, target, weapon, optimal, *, ordinary=False, defence=None):
    """Use the same probability for live shots and analytic balance reports."""
    if shooter.is_player and not optimal:
        return 0
    evade = _defence_value(target, 'crit_evade_ranged', defence)
    if ordinary and shooter.is_player and target.is_player and weapon.base_crit is not None:
        temporary_evade = progression.temporary_crit(target.character())[1]
        chance = pvp_critical_chance(weapon.base_crit, evade - temporary_evade,
                                     weapon.crit - weapon.base_crit, temporary_evade, optimal)
        return _vaccine_chance(shooter, target, chance, 3, 90)
    return critical_chance(shooter, target, weapon.crit - evade, optimal, ordinary=ordinary)


def ranged_critical(shooter, target, weapon, optimal, *, ordinary=False, defence=None):
    if shooter.is_player and not optimal:
        return False
    import combat
    chance = ranged_critical_chance(shooter, target, weapon, optimal, ordinary=ordinary, defence=defence)
    if ordinary and shooter.is_player and target.is_player and weapon.base_crit is not None:
        return combat.roll_fractional(chance)
    return combat.roll(chance)


def melee_critical(shooter, target, chance, *, ordinary=False):
    if ordinary and shooter.is_player and target.is_player:
        import combat
        evade = combat.melee_crit_evade(target.character())
        temporary_cp = progression.temporary_crit(shooter.character(), melee=True)[0]
        temporary_ce = progression.temporary_crit(target.character(), melee=True)[1]
        base = pvp_critical_chance(chance + evade - temporary_cp, evade - temporary_ce,
                                   temporary_cp, temporary_ce)
        return combat.roll_fractional(_vaccine_chance(shooter, target, base, 3, 90))
    return critical(shooter, target, chance, ordinary=ordinary)


@lru_cache(maxsize=1)
def equipment_changes():
    path = PATH.with_name('combat_balance.json')
    raw = json.loads(path.read_text(encoding='utf-8'))
    if raw['source_commit'] != data()['source_commit']:
        raise ValueError('Combat catalogue and equations have different sources')
    return {int(key): row for key, row in raw['equipment'].items()}


@lru_cache(maxsize=1)
def weapon_hit_caps():
    """Ordinary accuracy ceilings; the private range retains its frozen profile."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    caps = {int(key): tuple(value) if isinstance(value, list) else value
            for key, value in raw.get('weapon_hit_caps', {}).items()}
    def valid(value):
        return (not isinstance(value, bool) and isinstance(value, (int, float))
                and math.isfinite(value) and 0 < value <= 1)
    if (raw['source_commit'] != data()['source_commit']
            or any((len(value) != 3 or not all(map(valid, value))) if isinstance(value, tuple)
                   else not valid(value) for value in caps.values())):
        raise ValueError('Invalid ordinary weapon accuracy ceiling')
    return MappingProxyType(caps)


def weapon_hit_cap(type_id, mode=0):
    import residence_gear
    type_id = residence_gear.personal_source(type_id) or type_id
    limits = weapon_hit_caps().get(type_id, PLAYER_HIT_CAP)
    if isinstance(limits, tuple):
        if type(mode) is not int or not 0 <= mode < len(limits):
            raise ValueError('Invalid firearm mode for accuracy limit')
        return limits[mode]
    return limits


@lru_cache(maxsize=1)
def weapon_accuracy_falloffs():
    """Family -> (start/range, shoulder/range, shoulder odds, far odds).

    Odds penalties preserve skill/ammunition advantages, unlike multiplying
    anchor probabilities, which can reverse adjacent specialisation curves.
    Loaded once; no resource reads or mutable profiles enter the hit loop.
    """
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    if raw.get('source_commit') != data()['source_commit']:
        raise ValueError('Combat catalogue and accuracy falloff have different sources')
    profiles = {}
    for key, values in raw.get('weapon_accuracy_falloff', {}).items():
        if (not isinstance(key, str) or not key.isdecimal()
                or not isinstance(values, list) or len(values) != 4
                or any(isinstance(v, bool) or not isinstance(v, (int, float))
                       or not math.isfinite(v) for v in values)
                or not 0 < values[0] < values[1] < 1
                or not all(v >= 1 for v in values[2:])):
            raise ValueError('Invalid weapon accuracy falloff')
        profiles[int(key)] = tuple(values)
    return MappingProxyType(profiles)


@lru_cache(maxsize=1)
def player_machinegun_accuracy():
    """Family -> player hit probability multipliers for modes I, II and III."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    rows = raw.get('player_machinegun_accuracy', {})
    if (raw.get('source_commit') != data()['source_commit']
            or not isinstance(rows, dict)
            or any(not isinstance(key, str) or not key.isdecimal()
                   or not isinstance(values, list) or len(values) != 3
                   or any(isinstance(v, bool) or not isinstance(v, (int, float))
                          or not math.isfinite(v) or not 0 < v <= 1 for v in values)
                   for key, values in rows.items())):
        raise ValueError('Invalid player machinegun accuracy')
    return MappingProxyType({int(key): tuple(values) for key, values in rows.items()})


@lru_cache(maxsize=2)
def _single_spreads(effect):
    """Use the released single upgrade, including hand-tuned decimals."""
    import craft
    import items
    result = {}
    for source, (root, _) in items.catalogue().items():
        if root != items.FIRE_ARM:
            continue
        mod = craft.mod_of(source)
        if not mod or mod[1] != effect or items.acquisition_blocked(source):
            continue
        params = items.params_of(source)
        if params['weapon_type'] == items.MACHINEGUN or mod[0] in items.FESTIVAL_WEAPONS:
            result[mod[0]] = tuple(size / reach if reach else 0
                                   for size, reach in zip(params['target_size'], params['max_range']))
    return result


def weapon(weapon, character, row, ammo):
    """Ordinary equipment already holds the reviewed base damage and ranges."""
    import inventory
    import items
    import combat
    import craft
    weapon, ammo = combat.prepare_ammunition(weapon, ammo)
    modification = craft.mod_of(row['type_id']) if row else None
    base_params = items.params_of(modification[0]) if modification else None
    missing = max(0, inventory.item_level(row['type_id']) - character.level) if row else 0
    accuracy = 1 - ORDINARY_LEVEL_ACCURACY * min(inventory.GEAR_LEVEL_ALLOWANCE, missing)
    spread = 1
    damage_spread = None
    base_crit = None
    hit_cap = PLAYER_HIT_CAP
    if row:
        hit_cap = weapon_hit_cap(row['type_id'], row.get('cur_mode', 0))
        params = items.params_of(row['type_id']) or {}
        kind = params.get('weapon_type')
        if progression.crit_chance(character, kind) is not None:
            base_crit = max(0, weapon.crit - progression.temporary_crit(character, kind)[0])
        spec_index = combat.SPEC_OF_WEAPON.get(kind)
        if spec_index is not None:
            skill = max(0, character.skill_level(progression.SHOOTING))
            spec = combat.spec_or_zero(character, spec_index)
            # The native helper caps trained levels. Ordinary gear/effects
            # may exceed them; preserve their effective bonus without
            # changing the pinned private-range calculation.
            effective = max(.1, 1 + (.7 - .65 / 20 * skill) + (.8 - .75 / 5 * spec))
            spread = effective / combat.spread_factor(skill, spec)
        modes = params.get('fire_mods', ())
        mode = row.get('cur_mode', 0)
        # Keep the upgraded bounds on the item card only. Start from the
        # exact parent mode (reversing rounded values loses damage points).
        # Add percentage points to the post-armour bonuses, once per hit.
        if base_params and modification[1] in ('damage', 'damage_clipsize'):
            if kind == items.MACHINEGUN and modification[1] == 'damage_clipsize':
                # A larger magazine cannot change the damage-only spread.
                single = _single_spreads('damage').get(modification[0])
                if single:
                    damage_spread = single[mode]
                    spread *= damage_spread / (params['target_size'][mode] / params['max_range'][mode])
            bonus = craft.EFFECTS[modification[1]]['damage'] - 1
            weapon = weapon._replace(
                dmin=base_params['h_damage_min'][mode],
                dmax=base_params['h_damage_max'][mode],
                sdmin=base_params.get('st_damage_min', (0, 0, 0))[mode],
                sdmax=base_params.get('st_damage_max', (0, 0, 0))[mode],
                hp_multiplier=weapon.hp_multiplier + bonus,
                sp_multiplier=weapon.sp_multiplier + bonus)
        # A nearly empty burst is not a single-shot mode.
        if (weapon.num_shots == 1 and kind in (items.ASSAULT, items.RIFLE)
                and 0 <= mode < len(modes) and modes[mode] == 1):
            spread *= SINGLE_SHOT_SPREAD
        # A small uniform correction applies to every ordinary rifle mode.
        # Item scatter, ammo, specialisation and the accuracy cap stay intact.
        if kind == items.RIFLE:
            spread *= RIFLE_SPREAD
    power = attribute_multiplier(character, DAMAGE_PER_INTELLECT)
    damage, stamina, reach = (ammo.get(key, 1) for key in ('dam_mod', 'st_mod', 'range_mod'))
    prepared = weapon._replace(dmin=max(1, round(weapon.dmin * power * damage)),
        dmax=max(1, round(weapon.dmax * power * damage)),
        sdmin=round(weapon.sdmin * power * stamina), sdmax=round(weapon.sdmax * power * stamina),
        max_range=math.floor(weapon.max_range * reach + 1e-9),
        cone=0 if ammo.get('acc_mod', 1) == 0 else weapon.cone * spread / accuracy,
        hit_cap=hit_cap * accuracy, base_crit=base_crit)
    if row:
        import weapon_accuracy
        family = modification[0] if modification else row['type_id']
        player_accuracy = player_machinegun_accuracy().get(family)
        if player_accuracy is not None and kind == items.MACHINEGUN:
            # Mode III is six shots on Bren, seven on M60, nine on M249.
            # A partial magazine still has the selected mode's accuracy.
            if type(mode) is not int or not 0 <= mode < len(modes) or not modes[mode]:
                raise ValueError('Invalid player machinegun mode')
            prepared = prepared._replace(player_hit_multiplier=player_accuracy[mode])
        falloff = weapon_accuracy_falloffs().get(family)
        # Shape only the far end of each mode. Apply the same profile to
        # both the modified weapon and its unextended accuracy floor.
        tail = 1.
        if kind == items.MACHINEGUN:
            if family in (25022, 25023, 25024, 7052):  # M249 / PKM 17
                tail = (1., 1.65, 4.)[mode]
                if player_accuracy is not None:
                    prepared = prepared._replace(player_hit_falloff=(.04, .08, .10)[mode])
            elif family in (25039, 25040, 25041):
                prepared = prepared._replace(mg_profile='bren')
            elif family in (25055, 25056, 25057):
                prepared = prepared._replace(mg_profile='m60')
        curve = weapon_accuracy.build(prepared, character, params,
                                      inventory.item_level(row['type_id']), mode,
                                      neutral_params=base_params, falloff=falloff, tail_odds=tail)
        if curve is not None:
            prepared = prepared._replace(accuracy_curve=curve, hit_cap=.995 * accuracy)
            if base_params:
                # Changing distant interpolation knots must not weaken a paid
                # blueprint at a distance where its own base still reaches.
                # Extending reach shifts the interpolation knots. A combined
                # MG blueprint must retain at least the precision-only curve
                # at the original reach, including catalogue rounding.
                base_spread = base_params['target_size'][mode] / base_params['max_range'][mode]
                mod_spread = params['target_size'][mode] / params['max_range'][mode]
                if damage_spread is not None:
                    mod_spread = damage_spread
                combined = (modification[1] == 'precision_shotrange'
                            and (kind == items.MACHINEGUN or family in items.FESTIVAL_WEAPONS))
                if combined:
                    precision = _single_spreads('precision').get(family)
                    if precision and precision[mode] > 0:
                        base_spread = min(base_spread, precision[mode])
                base_weapon = prepared._replace(
                    cone=prepared.cone * base_spread / mod_spread,
                    opt_lo=base_params['opt_range'][mode],
                    opt_hi=base_params['end_opt_range'][mode],
                    max_range=math.floor(base_params['max_range'][mode] * reach + 1e-9))
                base_curve = weapon_accuracy.build(base_weapon, character, base_params,
                    inventory.item_level(modification[0]), mode, falloff=falloff, tail_odds=tail)
                if base_curve is not None:
                    if combined:
                        # At one hex only precision counts. Keep the extra
                        # reach further out and preserve monotone knots.
                        ceiling = base_curve[0][1]
                        curve = tuple((x, min(y, ceiling)) for x, y in curve)
                        prepared = prepared._replace(accuracy_curve=curve)
                    prepared = prepared._replace(accuracy_floor=(base_curve, base_weapon.max_range))
    return prepared


def melee(bounds, character, row):
    power = attribute_multiplier(character, DAMAGE_PER_INTELLECT)
    return tuple(max(1, round(value * power)) for value in bounds)


@lru_cache(maxsize=1)
def boss_adjustments():
    """Reviewed ordinary bosses only; site defenders use local room copies."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    result = {int(key): row for key, row in raw.get('boss_adjustments', {}).items()}
    for type_id, row in result.items():
        if (str(type_id) not in data()['mobs'] or set(row) not in (
                {'damage_scale', 'hp_scale'}, {'damage_scale', 'hp_scale', 'level'})
                or any(isinstance(v, bool) or not isinstance(v, (int, float))
                       or not math.isfinite(v) or not 0 < v <= 2
                       for v in (row['damage_scale'], row['hp_scale']))
                or row['hp_scale'] not in (.5, 1)
                or ('level' in row and (type(row['level']) is not int or not 1 <= row['level'] <= 20))):
            raise ValueError('Invalid ordinary boss adjustment: ' + str(type_id))
    return result


@lru_cache(maxsize=1)
def world_boss_damage_references():
    """Ordinary attack ceilings for reachable world and quest bosses, not sites.

    Locations record the real comparison rooms. Where no ordinary creature
    lives there, the reviewed reference is an existing ordinary of the same
    level. Loading never scans the world or creates combat rooms.
    """
    import bosses
    import mobs
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    records = raw.get('world_boss_damage_references') if isinstance(raw, dict) else None
    ceiling_fields = {'dmin', 'dmax', 'sdmin', 'sdmax', 'damage_per_ap', 'stamina_per_ap',
                      'burst_damage', 'burst_stamina', 'damage_per_second', 'stamina_per_second'}
    if (not isinstance(records, dict)
            or raw.get('source_commit') != data()['source_commit']
            or not {str(type_id) for type_id in bosses.CAMP_RECOVERY_TYPES} <= records.keys()
            or any(not isinstance(key, str) or not key.isdecimal()
                   or int(key) in bosses.WAREHOUSE_MASTERS
                   or mobs.TYPES.get(key, {}).get('role') != 'boss'
                   or not isinstance(row, dict) or set(row) != {'reference', 'locations', 'ceiling'}
                   or type(row['reference']) is not int
                   or mobs.TYPES.get(str(row['reference']), {}).get('role') != 'mob'
                   or not isinstance(row['locations'], list) or not row['locations']
                   or any(type(loc) is not int or not 0 <= loc < 8192 for loc in row['locations'])
                   or len(row['locations']) != len(set(row['locations']))
                   or not isinstance(row['ceiling'], dict) or set(row['ceiling']) != ceiling_fields
                   or any(isinstance(value, bool) or not isinstance(value, (int, float))
                          or not math.isfinite(value) or value < 0 for value in row['ceiling'].values())
                   or row['ceiling']['dmin'] > row['ceiling']['dmax']
                   or row['ceiling']['sdmin'] > row['ceiling']['sdmax']
                   or row['ceiling']['damage_per_ap'] <= 0 or row['ceiling']['burst_damage'] <= 0
                   or row['ceiling']['damage_per_second'] <= 0
                   for key, row in records.items())):
        raise ValueError('Invalid world boss damage references')
    return MappingProxyType({int(key): MappingProxyType(dict(reference=row['reference'],
                             locations=tuple(row['locations']), ceiling=MappingProxyType(row['ceiling'])))
                             for key, row in records.items()})


def cap_world_boss_damage(stats):
    """Cap real attacks by the ordinary reference and the frozen weaker profile.

    The second ceiling prevents a new weapon class, burst or cheaper attack
    mode from accidentally increasing a previously weak boss's damage.
    """
    record = world_boss_damage_references().get(stats.type_id)
    if record is None:
        return
    import mobs
    reference = mobs.stats(record['reference'])
    if not reference.can_attack:
        raise ValueError('World boss damage reference cannot attack')
    reference_modes = getattr(reference, 'balanced_modes', ())
    mode = max(reference_modes, key=lambda row: row['reach']) if reference_modes else {}
    limits = dict(dmin=reference.dmg_min, dmax=reference.dmg_max,
                  sdmin=mode.get('sdmin', 0), sdmax=mode.get('sdmax', 0))
    ceiling = record['ceiling']
    limits = {key: min(limit, ceiling[key]) for key, limit in limits.items()}

    def capped(row):
        result = dict(row, **{key: min(row.get(key, 0), limit) for key, limit in limits.items()})
        shots, ap, seconds = max(1, row['shots']), max(1, row['ap']), max(.05, row['time'])
        for low, high, per_ap, burst, per_second in (
                ('dmin', 'dmax', 'damage_per_ap', 'burst_damage', 'damage_per_second'),
                ('sdmin', 'sdmax', 'stamina_per_ap', 'burst_stamina', 'stamina_per_second')):
            power = (result[low] + result[high]) / 2 * shots / ap
            total = result[high] * shots
            rate = (result[low] + result[high]) / 2 * shots / seconds
            scale = min(1, ceiling[per_ap] / power if power > 0 else 1,
                        ceiling[burst] / total if total > 0 else 1,
                        ceiling[per_second] / rate if rate > 0 else 1)
            result[low] = math.floor(result[low] * scale + 1e-9)
            result[high] = math.floor(result[high] * scale + 1e-9)
        return result

    modes = getattr(stats, 'balanced_modes', ())
    if modes:
        stats.balanced_modes = tuple(capped(row) for row in modes)
        display = max(stats.balanced_modes, key=lambda row: row['reach'])
        stats.dmg_min, stats.dmg_max = display['dmin'], display['dmax']
    else:
        row = capped(dict(dmin=stats.dmg_min, dmax=stats.dmg_max,
                          shots=stats.shots, ap=stats.attack_ap, time=stats.attack_time))
        stats.dmg_min, stats.dmg_max = row['dmin'], row['dmax']


@lru_cache(maxsize=1)
def ordinary_mob_reference():
    """One reviewed level ladder for ordinary mobs, including legacy types."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    if raw['source_commit'] != data()['source_commit']:
        raise ValueError('Mob references and equations have different sources')
    references = {int(key): row for key, row in raw['ordinary_mob_reference'].items()}
    fields = {'hp_max', 'sp_max', 'armor', 'dodge', 'hit', 'crit', 'crit_evade', 'spec', 'damage_per_ap'}
    if (set(references) != set(range(1, 21))
            or any(set(row) != fields or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) or v < 0 for v in row.values())
                   or row['hp_max'] <= 0 or row['damage_per_ap'] <= 0 for row in references.values())):
        raise ValueError('Invalid ordinary mob references')
    if any(references[level][field] > references[level + 1][field]
           for level in range(1, 20) for field in fields):
        raise ValueError('Ordinary mob references must not decrease with level')
    fallbacks = {}
    for key, index in raw['ordinary_mob_fallbacks'].items():
        level, weapon_class = key.split(':')
        if type(index) is not int or not 0 <= index < len(data()['mob_records']):
            raise ValueError('Invalid ordinary mob fallback')
        row = data()['mob_records'][index]
        if row['level'] != int(level) or row['weapon_class'] != weapon_class:
            raise ValueError('Ordinary mob fallback has a different level or weapon')
        fallbacks[(int(level), weapon_class)] = index
    damage_scales = {int(key): value for key, value in raw.get('ordinary_mob_damage_scales', {}).items()}
    if any(type(t) is not int or t <= 0 or isinstance(v, bool) or not isinstance(v, (int, float))
           or not math.isfinite(v) or not .9 <= v <= 1 for t, v in damage_scales.items()):
        raise ValueError('Invalid ordinary mob damage reduction')
    return references, fallbacks, damage_scales


@lru_cache(maxsize=1)
def ordinary_mob_defence():
    """Approved HP/armour tuning after the common pool reduction, world mobs only."""
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    if raw['source_commit'] != data()['source_commit']:
        raise ValueError('Mob defence and equations have different sources')
    rows = raw.get('ordinary_mob_defence', {})
    if not isinstance(rows, dict):
        raise ValueError('Invalid ordinary mob defence table')
    result = {}
    for key, row in rows.items():
        mob_level = int(key)
        if (str(mob_level) != key or not 1 <= mob_level <= 20
                or not isinstance(row, dict) or not row or set(row) - {'hp_max', 'armor_mult'}):
            raise ValueError('Invalid ordinary mob defence: ' + str(key))
        hp, armour = row.get('hp_max'), row.get('armor_mult', 1)
        if ('hp_max' in row and (type(hp) is not int or hp <= 0)
                or isinstance(armour, bool) or not isinstance(armour, (int, float))
                or not math.isfinite(armour) or not 1 <= armour <= 2):
            raise ValueError('Invalid ordinary mob defence values: ' + key)
        result[mob_level] = MappingProxyType(dict(row))
    return MappingProxyType(result)


@lru_cache(maxsize=1)
def mob_weapons():
    """Existing plain A items, indexed once by NPC class and required level."""
    import items
    import inventory
    classes = {items.PISTOL: 'pistol', items.SHOTGUN: 'shotgun', items.SMG: 'smg',
               items.ASSAULT: 'assault_rifle', items.RIFLE: 'rifle', items.MACHINEGUN: 'machine_gun'}
    standard = re.compile(r'(?:(?:pistols?|shotgun|assault_rifle|rifle|machine_gun|sub_machine_guns)_\d+_lvl_\d+'
                          r'|knife_lvl\d+_A)')
    result = {}
    for type_id, (root, name) in items.catalogue().items():
        if root not in (items.FIRE_ARM, items.COLD_ARM) or not standard.fullmatch(name):
            continue
        params = items.params_of(type_id)
        if not params or not params.get('cost') or params.get('g_cost') or items.out_of_game(type_id):
            continue
        kind = 'knife' if root == items.COLD_ARM else classes.get(params.get('weapon_type'))
        if kind is not None:
            result.setdefault(kind, []).append((inventory.item_level(type_id), params['cost'], type_id))
    return MappingProxyType({kind: tuple(sorted(rows)) for kind, rows in result.items()})


@lru_cache(maxsize=1)
def mob_weapon_damage_overrides():
    """Explicit NPC damage/scatter budgets, independent of player item changes."""
    import items
    raw = json.loads(PATH.with_name('combat_balance.json').read_text(encoding='utf-8'))
    if raw['source_commit'] != data()['source_commit']:
        raise ValueError('NPC weapon budgets and equations have different sources')
    result = {}
    for key, row in raw.get('mob_weapon_damage_overrides', {}).items():
        source = int(key)
        if (str(source) != key or source <= 0 or items.root_of(source) != items.FIRE_ARM
                or not {'reason', 'h_damage_min', 'h_damage_max', 'fire_modes'} <= set(row)
                or set(row) - {'reason', 'h_damage_min', 'h_damage_max', 'fire_modes', 'target_size',
                               'max_range', 'opt_range', 'end_opt_range'}
                or not isinstance(row['reason'], str) or not row['reason'].strip()):
            raise ValueError('Invalid NPC weapon damage override: ' + key)
        low, high = row['h_damage_min'], row['h_damage_max']
        modes = items.params_of(source)['fire_mods']
        if (not isinstance(low, list) or not isinstance(high, list)
                or len(low) != len(modes) or len(high) != len(modes)
                or any(type(lo) is not int or type(hi) is not int or not 0 <= lo <= hi
                       or (shots > 0 and lo == 0)
                       for lo, hi, shots in zip(low, high, modes))):
            raise ValueError('Invalid NPC weapon damage bounds: ' + key)
        allowed = row['fire_modes']
        if (not isinstance(allowed, list) or not allowed
                or any(type(mode) is not int or not 0 <= mode < len(modes)
                       or not modes[mode] for mode in allowed)
                or len(set(allowed)) != len(allowed)):
            raise ValueError('Invalid NPC weapon fire modes: ' + key)
        spread = row.get('target_size', items.params_of(source)['target_size'])
        if (not isinstance(spread, list) or len(spread) != len(modes)
                or any(isinstance(value, bool) or not isinstance(value, (int, float))
                       or not math.isfinite(value) or value < 0 or (shots > 0 and value == 0)
                       for value, shots in zip(spread, modes))):
            raise ValueError('Invalid NPC weapon scatter: ' + key)
        geometry = {field: row.get(field, items.params_of(source)[field])
                    for field in ('max_range', 'opt_range', 'end_opt_range')}
        if (any(not isinstance(values, list) or len(values) != len(modes)
                or any(type(value) is not int or value < 0 for value in values)
                for values in geometry.values())
                or any(shots > 0 and geometry['max_range'][mode] == 0
                       or geometry['opt_range'][mode] > geometry['end_opt_range'][mode]
                       for mode, shots in enumerate(modes))):
            raise ValueError('Invalid NPC weapon geometry: ' + key)
        result[source] = MappingProxyType(dict(h_damage_min=tuple(low), h_damage_max=tuple(high),
            fire_modes=tuple(allowed), target_size=tuple(spread),
            **{field: tuple(values) for field, values in geometry.items()}))
    return MappingProxyType(result)


def equip_mob(stats, damage_scale, *, site=False):
    """Plain A item modes; camps use KS, defended sites retain their ST profile."""
    if not stats.can_attack or stats.role not in ('mob', 'boss', 'turret', 'animal'):
        return False
    kind = {'assault': 'assault_rifle', 'machinegun': 'machine_gun'}.get(stats.weapon_class, stats.weapon_class)
    if site and stats.role == 'boss' and kind == 'pistol':
        # Named pistol bosses retain their reviewed, stronger NPC attacks.
        return False
    if not stats.ranged:
        kind = 'knife'
    elif not site:
        import mob_loadouts
        kind = mob_loadouts.weapon_class(stats.type_id, kind)
    weapons = mob_weapons()
    choices = [row for row in weapons.get(kind, ()) if row[0] == stats.level]
    if not choices and kind == 'rifle' and not site:
        # A reviewed sniper keeps the nearest junior rifle when its own
        # tier is absent. Below the first rifle, the native pistol rule wins.
        choices = [row for row in weapons.get(kind, ()) if row[0] <= stats.level]
    if not choices and stats.ranged:
        alternatives = {
            'pistol': ('smg', 'assault_rifle', 'shotgun', 'rifle', 'machine_gun'),
            'shotgun': ('assault_rifle', 'smg', 'machine_gun', 'rifle', 'pistol'),
            'assault_rifle': ('machine_gun', 'smg', 'rifle', 'shotgun', 'pistol'),
            'rifle': ('assault_rifle', 'smg', 'machine_gun', 'shotgun', 'pistol'),
            'smg': ('assault_rifle', 'shotgun', 'machine_gun', 'rifle', 'pistol'),
            'machine_gun': ('assault_rifle', 'smg', 'rifle', 'shotgun', 'pistol'),
        }.get(kind, ())
        if not site:
            # Class gaps must not turn every ordinary gunner into a sniper.
            alternatives = tuple(candidate for candidate in alternatives if candidate != 'rifle')
        if stats.level < min((row[0] for row in weapons.get(kind, ())), default=math.inf):
            alternatives = ('pistol', *alternatives)
        for candidate in alternatives:
            choices = [row for row in weapons.get(candidate, ()) if row[0] == stats.level]
            if choices:
                kind = candidate
                break
    if not choices:
        choices = [row for row in weapons.get(kind, ()) if row[0] <= stats.level]
    if not choices:
        return False
    type_id = max(choices, key=lambda row: (row[0], row[1], -row[2]))[2]
    return equip_selected_weapon(stats, damage_scale, kind, type_id, site=site)


def equip_selected_weapon(stats, damage_scale, kind, type_id, *, site=False):
    """Apply the same ammo and firing modes to default and scripted selections."""
    import items
    import combat
    params = items.params_of(type_id)
    factor = damage_scale / MOB_BALANCE_DIVISOR
    if not site:
        factor = min(1, factor)
        stats.plain_weapon = True
    if stats.role == 'animal':
        # A knife is a damage ceiling, not an item put in an animal's paws.
        stats.dmg_min = max(1, round(min(stats.dmg_min, params['h_damage_min']) * factor))
        stats.dmg_max = max(stats.dmg_min, round(min(stats.dmg_max, params['h_damage_max']) * factor))
        stats.weapon_type_id = stats.loot_ammo_type = None
        if hasattr(stats, 'balanced_modes'):
            del stats.balanced_modes
        return True
    stats.weapon_type_id = type_id
    stats.weapon_class = kind
    if not stats.ranged:
        stats.dmg_min = max(1, round(params['h_damage_min'] * factor))
        stats.dmg_max = max(stats.dmg_min, round(params['h_damage_max'] * factor))
        stats.attack_ap = params['strike_cost']
        stats.attack_time = params['strike_time'] / 1000
        stats.shots, stats.range = 1, 1
        stats.loot_ammo_type = None
        if hasattr(stats, 'balanced_modes'):
            del stats.balanced_modes
        stats.ap_max = max(stats.ap_max, stats.attack_ap)
        return True
    quality = '_ST' if site else '_KS'
    ammo_type = next(t for t in params['comp_array'] if items.catalogue()[t][1].endswith(quality))
    ammo = items.params_of(ammo_type)
    stats.loot_ammo_type = ammo_type
    profile = mob_weapon_damage_overrides().get(type_id, params)
    allowed_modes = profile.get('fire_modes', range(len(params['fire_mods'])))
    modes = []
    for mode, shots in enumerate(params['fire_mods']):
        if mode not in allowed_modes or not shots or not profile['max_range'][mode]:
            continue
        damage = factor * ammo.get('dam_mod', 1)
        stamina = factor * ammo.get('st_mod', 1)
        modes.append(dict(shots=shots, ap=params['fire_costs'][mode], time=params['fire_times'][mode] / 1000,
            reach=math.floor(profile['max_range'][mode] * ammo.get('range_mod', 1) + 1e-9),
            opt_lo=profile['opt_range'][mode], opt_hi=profile['end_opt_range'][mode],
            dmin=max(1, round(profile['h_damage_min'][mode] * damage)),
            dmax=max(1, round(profile['h_damage_max'][mode] * damage)),
            sdmin=round(params.get('st_damage_min', [0, 0, 0])[mode] * stamina),
            sdmax=round(params.get('st_damage_max', [0, 0, 0])[mode] * stamina),
            piercing=ammo.get('piercing', 1), crit=stats.crit, hit=stats.hit,
            cone=combat.cone_of(combat.spread_factor(stats.level, stats.spec), profile['target_size'][mode],
                                ammo.get('acc_mod', 1) or 1, profile['max_range'][mode])))
    stats.balanced_modes = tuple(modes)
    row = max(modes, key=lambda row: row['reach'])
    stats.range, stats.shots = row['reach'], row['shots']
    stats.dmg_min, stats.dmg_max = row['dmin'], row['dmax']
    stats.attack_ap, stats.attack_time = row['ap'], row['time']
    stats.ap_max = max(stats.ap_max, max(row['ap'] for row in modes))
    return True


@lru_cache(maxsize=20)
def ordinary_mob_ap(mob_level):
    """Native player AP with the full, unmodified A set of this level."""
    import inventory
    import items
    import sets
    outfit = max((s for s in sets.SETS.values() if s['variant'] == 'A' and s['level'] <= mob_level),
                 key=lambda s: s['level'], default=None)
    rows = [dict(type_id=outfit['members'][name], root=items.WEAR, slot=slot, brk=1)
            for name, slot in zip(sets.SLOTS, inventory.SET_SLOTS)] if outfit else []
    character = progression.Character()
    character.skill[progression.SHOOTING][0] = mob_level
    character.set_gear(inventory.gear_bonus(rows))
    return character.ap_ceiling


def configure_mob(stats, *, health_scale=1, damage_scale=1, site=False):
    """Only existing combat creatures; harvest objects keep their own rules."""
    if stats.role not in ('mob', 'boss', 'animal', 'turret'):
        return
    original_hp, original_sp = stats.hp_max, stats.sp_max
    references, fallbacks, damage_scales = ordinary_mob_reference()
    if stats.can_attack and stats.role in ('mob', 'animal', 'turret') and not site:
        damage_scale *= damage_scales.get(stats.type_id, 1)
    import caravan_cargo
    # Restored chiefs use the approved level's normal curve, not obsolete 22/30/32 profiles.
    index = (None if stats.type_id in caravan_cargo.CHIEF_LEVELS
             else data()['mobs'].get(str(stats.type_id)))
    if index is None and stats.role == 'mob' and stats.can_attack and not site:
        index = fallbacks.get((stats.level, stats.weapon_class))
    row = data()['mob_records'][index] if index is not None else None
    if row is not None:
        for key in ('level', 'hp_max', 'sp_max', 'ap_max', 'armor', 'dodge', 'hit', 'crit_evade',
                    'crit', 'spec', 'ranged', 'range', 'shots', 'dmg_min', 'dmg_max', 'attack_ap', 'attack_time'):
            setattr(stats, key, row[key])
        stats.weapon_class = row['weapon_class']
        stats.balanced_modes = tuple(row['modes'])
    reference = references.get(stats.level) if stats.role == 'mob' and stats.can_attack and not site else None
    if reference is not None:
        for key, value in reference.items():
            if key != 'damage_per_ap':
                setattr(stats, key, value)
    adjustment = boss_adjustments().get(stats.type_id)
    if adjustment is not None and stats.role == 'boss':
        stats.level = adjustment.get('level', stats.level)
        stats.hp_max = max(1, round(stats.hp_max * adjustment['hp_scale']))
        damage_scale *= adjustment['damage_scale']
    # Apply site multipliers before the common reduction, exactly once.
    # Even creatures absent from the simulator retain the original pool floor.
    stats.hp_max = max(original_hp, round(stats.hp_max * health_scale / MOB_BALANCE_DIVISOR))
    stats.sp_max = max(original_sp, round(stats.sp_max * health_scale / MOB_BALANCE_DIVISOR))
    if reference is not None:
        # Preserve SP, bosses, animals, site copies and weapon damage budgets.
        defence = ordinary_mob_defence().get(stats.level, {})
        stats.hp_max = max(stats.hp_max, defence.get('hp_max', stats.hp_max))
        stats.world_boss_reference_armor = stats.armor
        stats.armor = round(stats.armor * defence.get('armor_mult', 1), 6)
    pools = caravan_cargo.CAMEL_VITALS.get(stats.type_id)
    if pools is not None:
        # Apply the site scale once, after generic/simulator pool calibration.
        stats.hp_max, stats.sp_max = (max(1, round(n * health_scale)) for n in pools)
    # A calibrated profile must not turn a native melee fighter into a gunner.
    if getattr(stats, 'melee_only', False):
        stats.weapon_class, stats.ranged = 'knife', False
    equipped = equip_mob(stats, damage_scale, site=site)
    if not site:
        stats.ap_max = ordinary_mob_ap(stats.level)
    if equipped:
        if not site and stats.role == 'boss':
            cap_world_boss_damage(stats)
        return
    factor = damage_scale / MOB_BALANCE_DIVISOR
    if reference is not None and stats.shots > 0 and stats.attack_ap > 0:
        power = (stats.dmg_min + stats.dmg_max) / 2 * stats.shots / stats.attack_ap
        if power > 0:
            factor *= reference['damage_per_ap'] / power
    stats.dmg_min = max(0, round(stats.dmg_min * factor))
    stats.dmg_max = max(stats.dmg_min, round(stats.dmg_max * factor))
    if row is not None:
        # Never mutate the shared pinned modes: private range clones and
        # another mob of the same type must not accumulate this multiplier.
        modes = []
        for mode in row['modes']:
            factor = damage_scale / MOB_BALANCE_DIVISOR
            if reference is not None:
                power = (mode['dmin'] + mode['dmax']) / 2 * mode['shots'] / max(1, mode['ap'])
                if power > 0:
                    factor *= reference['damage_per_ap'] / power
            modes.append(dict(mode,
                crit=stats.crit, hit=stats.hit,
                dmin=max(1, round(mode['dmin'] * factor)),
                dmax=max(1, round(mode['dmax'] * factor)),
                sdmin=round(mode.get('sdmin', 0) * factor),
                sdmax=round(mode.get('sdmax', 0) * factor)))
        stats.balanced_modes = tuple(modes)
    import items
    if row is not None and row['gun'] in items.catalogue():
        stats.weapon_type_id = row['gun']
        if stats.ranged:
            compatible = items.params_of(row['gun']).get('comp_array', ())
            stats.loot_ammo_type = next((t for t in compatible
                if items.catalogue()[t][1].endswith('_ST')), None)
    if not site and stats.role == 'boss':
        cap_world_boss_damage(stats)


def mob_mode(stats, distance):
    import combat
    choices = []
    modes = getattr(stats, 'balanced_modes', ())
    if getattr(stats, 'prefer_optimal', False):
        # Use the matching burst at short range too. Never force a retreat.
        modes = [row for row in modes if row['opt_lo'] <= distance <= row['opt_hi']] or modes
    for row in modes:
        if distance > row['reach'] or row['ap'] > stats.ap_max:
            continue
        weapon = combat.Weapon(row['shots'], row['dmin'], row['dmax'], row.get('opt_lo', 1),
            row.get('opt_hi', row['reach']), row['reach'], row.get('piercing', 1),
            row.get('cone', 0), row['crit'], None, None,
            sdmin=row.get('sdmin', 0), sdmax=row.get('sdmax', 0), hit_cap=MOB_HIT_CAP)
        worth = combat.hit_probability(weapon.cone, distance, weapon.hit_cap) * (weapon.dmin + weapon.dmax) * weapon.num_shots / max(1, row['ap'])
        choices.append((worth, weapon, row['ap'], row['time']))
    return max(choices, key=lambda entry: entry[0])[1:] if choices else None
