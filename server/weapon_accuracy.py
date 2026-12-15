"""Ordinary-player distance curves approved from the 03.12.2026 charts.

Input cones are fully prepared by combat/battle_balance. This module never
prepares ammunition, applies character bonuses or changes catalogue records.
Only immutable numeric curves and character-independent references are cached.
"""
from collections import namedtuple
from functools import lru_cache
import math


MAX_PROBABILITY = .995
RANGE_EPSILON = 1e-10
PROFILES = (
    (.95, .88, .50, .20), (.965, .925, .68, .30),
    (.98, .956, .81, .40), (.988, .978, .91, .50),
    (.993, .989, .97, .60), (.995, .993, .98, .65),
    (.995, .994, .985, .737),
)


def _finite(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def _clamp(value, low=0., high=MAX_PROBABILITY):
    return max(low, min(high, value))


def validate(curve):
    """Reject unsafe prepared curves; None preserves legacy/NPC/range weapons."""
    if curve is None:
        return
    if not isinstance(curve, tuple) or not 1 <= len(curve) <= 5:
        raise ValueError('Invalid weapon accuracy curve')
    previous_distance, previous_chance = -1., MAX_PROBABILITY
    for pair in curve:
        if (not isinstance(pair, tuple) or len(pair) != 2
                or not all(_finite(value) for value in pair)):
            raise ValueError('Invalid weapon accuracy knot')
        distance, chance = pair
        if not (distance >= 0 and distance > previous_distance
                and 0 <= chance <= previous_chance):
            raise ValueError('Invalid weapon accuracy knot order or chance')
        previous_distance, previous_chance = pair


@lru_cache(maxsize=1024)
def _coefficients(curve):
    """Bounded Hermite geometry, keyed only by an immutable prepared curve."""
    widths = [b[0] - a[0] for a, b in zip(curve, curve[1:])]
    if not widths:
        return (), ()
    secants = [(b[1] - a[1]) / width
               for a, b, width in zip(curve, curve[1:], widths)]
    slopes = [secants[0]]
    for i in range(1, len(curve) - 1):
        if secants[i - 1] * secants[i] <= 0:
            slopes.append(0.)
        else:
            w1, w2 = 2 * widths[i] + widths[i - 1], widths[i] + 2 * widths[i - 1]
            slopes.append((w1 + w2) / (w1 / secants[i - 1] + w2 / secants[i]))
    slopes.append(secants[-1])
    return tuple(widths), tuple(slopes)


def _interpolate(curve, distance):
    """The chart's monotone cubic Hermite interpolation, including end slopes."""
    if distance <= curve[0][0] or len(curve) == 1:
        return curve[0][1]
    if distance >= curve[-1][0]:
        return curve[-1][1]
    widths, slopes = _coefficients(curve)
    i = next(i for i in range(len(widths)) if distance <= curve[i + 1][0])
    t = _clamp((distance - curve[i][0]) / widths[i], 0., 1.)
    t2, t3 = t * t, t * t * t
    return ((2 * t3 - 3 * t2 + 1) * curve[i][1]
            + (t3 - 2 * t2 + t) * widths[i] * slopes[i]
            + (-2 * t3 + 3 * t2) * curve[i + 1][1]
            + (t3 - t2) * widths[i] * slopes[i + 1])


def within_range(distance, max_range):
    """Include a mathematical endpoint despite floating-point hex geometry."""
    return (_finite(distance) and _finite(max_range) and distance >= 0
            and max_range > 0 and distance <= max_range + RANGE_EPSILON)


def in_optimal(distance, low, high):
    return (_finite(distance) and _finite(low) and _finite(high)
            and low - RANGE_EPSILON <= distance <= high + RANGE_EPSILON)


def validate_floor(floor):
    if floor is None:
        return
    if (not isinstance(floor, tuple) or len(floor) != 2
            or not _finite(floor[1]) or floor[1] <= 0 or floor[0] is None):
        raise ValueError('Invalid blueprint accuracy floor')
    validate(floor[0])


def probability(curve, distance, max_range, floor=None):
    """Bounded probability; a negative/non-finite/out-of-range flight cannot hit."""
    if curve is None or not within_range(distance, max_range):
        return 0.
    chance = _clamp(_interpolate(curve, min(distance, max_range)))
    if floor is not None:
        chance = max(chance, probability(floor[0], distance, floor[1]))
    return chance


class _PreparedRay(namedtuple('_PreparedRay',
        'curve aim_distance max_range hit_cap target_size floor near far')):
    """Immutable inverse-curve inputs, owned by a single prepared burst."""
    __slots__ = ()

    def offset(self, sample):
        if not _finite(sample) or not -.5 <= sample <= .5:
            raise ValueError('Invalid accuracy ray input')
        curve, aim_distance, max_range, hit_cap, target_size, floor, near, far = self
        quantile = 2. * abs(sample)
        if quantile == 0:
            return 0.
        if near <= 0:
            # A zero-probability ray is rejected by the caller's quantile gate.
            angle = target_size * quantile / (2. * 1e-12)
        elif quantile <= far:
            angle = target_size * quantile / (2. * max_range * far)
        elif quantile > near:
            angle = target_size * quantile / (2. * min(1., max_range) * near)
        else:
            low, high = min(1., max_range), max_range
            for _ in range(28):
                middle = (low + high) / 2.
                if min(hit_cap, probability(curve, middle, max_range, floor)) > quantile:
                    low = middle
                else:
                    high = middle
            angle = target_size / (low + high)
        return math.copysign(angle * aim_distance, sample)


def prepare_ray(curve, aim_distance, max_range, hit_cap=1., target_size=.3, floor=None):
    """Prepare fixed probabilities once; never cache a weapon across bursts."""
    values = (aim_distance, max_range, hit_cap, target_size)
    if (not all(_finite(value) for value in values)
            or aim_distance < 0 or max_range <= 0 or not 0 < hit_cap <= 1
            or target_size <= 0 or curve is None):
        raise ValueError('Invalid accuracy ray input')
    near = min(hit_cap, probability(curve, min(1., max_range), max_range, floor))
    far = min(hit_cap, probability(curve, max_range, max_range, floor))
    return _PreparedRay(curve, aim_distance, max_range, hit_cap, target_size, floor, near, far)


def ray_offset(curve, sample, aim_distance, max_range, hit_cap=1., target_size=.3,
               floor=None):
    """One quantile -> one straight ray, independent of the selected aim cell.

    The same uniform sample in [-.5,.5] supplies both the sign and probability
    quantile. Callers must also reject that quantile above the per-body hit
    probability, including the cap, and must preserve ordinary wall tracing.
    Do not generate a second random accuracy roll for the same bullet.
    """
    values = (sample, aim_distance, max_range, hit_cap, target_size)
    if (not all(_finite(value) for value in values) or not -.5 <= sample <= .5
            or aim_distance < 0 or max_range <= 0 or not 0 < hit_cap <= 1
            or target_size <= 0 or curve is None):
        raise ValueError('Invalid accuracy ray input')
    quantile = 2. * abs(sample)
    if quantile == 0:
        return 0.
    return prepare_ray(curve, aim_distance, max_range, hit_cap, target_size, floor).offset(sample)


def damage_scale(opt_hi, max_range, distance):
    """The chart's additional tail: unchanged to end-optimal, then down to 70%."""
    if not all(_finite(value) for value in (opt_hi, max_range, distance)):
        raise ValueError('Invalid damage distance')
    if distance <= opt_hi + RANGE_EPSILON:
        return 1.
    tail = _clamp((distance - opt_hi) / max(1., max_range - opt_hi), 0., 1.)
    return 1. - .30 * tail * tail


def _neutral_cone(params, mode, type_level, spec):
    """Prepared cone at shooting=item level, no ammunition/equipment modifiers.

    Keep the existing ordinary single-shot/rifle correction exactly once in
    the denominator; actual weapon.cone already includes that correction.
    """
    import items
    modes = params['fire_mods']
    native_range = params['max_range'][mode]
    if native_range <= 0:
        raise ValueError('Invalid native firearm range')
    factor = max(.1, 2.5 - .0325 * type_level - .15 * spec)
    cone = factor * params['target_size'][mode] / native_range
    kind = params.get('weapon_type')
    if kind in (items.ASSAULT, items.RIFLE) and modes[mode] == 1:
        cone *= .8
    if kind == items.RIFLE:
        cone *= .95
    if not _finite(cone) or cone <= 0:
        raise ValueError('Invalid native firearm spread')
    return cone


@lru_cache(maxsize=7)
def _reference(spec):
    import items
    # RPD III is the approved chart reference. Do not retain/mutate params.
    params = items.params_of(24989)
    mode, level = 2, 16
    return (_neutral_cone(params, mode, level, spec),
            float(params['end_opt_range'][mode]), float(params['max_range'][mode]))


def _adjust(chance, ratio):
    return chance / (chance + (1. - chance) * ratio)


def _knots(pairs, reach):
    """Coalesce boundary knots only for short/custom ranges absent in charts."""
    values = {}
    for distance, chance in pairs:
        if 0 < distance <= reach:
            values[float(distance)] = _clamp(chance)
    result, previous = [], MAX_PROBABILITY
    for distance, chance in sorted(values.items()):
        previous = min(previous, chance)
        result.append((distance, previous))
    curve = tuple(result)
    validate(curve)
    return curve


def _falloff(curve, reach, profile):
    """Reshape distant accuracy, retaining prepared skill/ammo probabilities.

    Distances are fractions of prepared reach, so range improvements and
    ammunition move the shoulder together with the weapon's effective reach.
    Penalties divide hit odds, not hit probabilities; better preparation
    therefore retains its advantage at both new distance anchors.
    The resulting immutable curve also drives native projectile placement.
    """
    if profile is None or reach <= 2:
        return curve
    start, shoulder, shoulder_odds, far_odds = profile
    start *= reach
    shoulder *= reach
    if start <= 2:
        return curve
    pairs = [(distance, chance) for distance, chance in curve if distance <= 2]
    pairs.extend(((start, _interpolate(curve, start)),
                  (shoulder, _adjust(_interpolate(curve, shoulder), shoulder_odds)),
                  (reach, _adjust(_interpolate(curve, reach), far_odds))))
    return _knots(pairs, reach)


def build(weapon, character, params, type_level, mode, neutral_params=None, *, falloff=None, tail_odds=1.):
    """Build immutable knots from the already prepared ordinary firearm.

    Specialisation selects the approved 0..VI profile. Additional effective
    levels, shooting, ammo and blueprints remain present in the actual cone
    and improve/worsen odds once relative to neutral catalogue preparation.
    """
    if (params is None or not params.get('fire_mods') or weapon.max_range <= 0
            or not params.get('target_size') or not params.get('max_range')):
        return None
    values = (weapon.cone, weapon.max_range, weapon.opt_lo, weapon.opt_hi, type_level)
    if not all(_finite(value) for value in values) or weapon.cone < 0:
        raise ValueError('Invalid prepared firearm accuracy')
    if type(mode) is not int or not 0 <= mode < len(params['fire_mods']):
        raise ValueError('Invalid firearm mode')
    if weapon.cone == 0:
        return ((min(1., float(weapon.max_range)), MAX_PROBABILITY),)
    spec_index = getattr(weapon, 'spec', None)
    effective_spec = max(0, character.spec_level(spec_index)) if spec_index is not None else 0
    spec = min(6, int(effective_spec))
    near, second, base_optimal, base_far = PROFILES[spec]
    # A blueprint's narrower catalogue cone is a bonus, not a new neutral.
    neutral = _neutral_cone(neutral_params or params, mode, type_level, spec)
    modifier = weapon.cone / neutral
    near, second = _adjust(near, modifier), _adjust(second, modifier)
    reference, reference_hi, reference_range = _reference(spec)
    optimal = max(0., min(second - .001, _adjust(
        base_optimal, weapon.cone * max(0., weapon.opt_hi) / (reference * reference_hi))))
    far = max(0., min(optimal - .001, max(_adjust(base_far, modifier), _adjust(
        base_far, weapon.cone * weapon.max_range / (reference * reference_range)))))
    reach, hi = weapon.max_range, weapon.opt_hi
    if reach <= 1:
        return ((float(reach), _clamp(near)),)
    if reach <= 2:
        return ((1., _clamp(near)), (float(reach), _clamp(second)))
    if hi <= 2:
        return _knots(((1., near), (2., second), (reach, far)), reach)
    old = _knots(((1., near), (2., second), (hi, optimal), (reach, far)), reach)
    mid = (weapon.opt_lo + hi) / 2.
    middle = min(_interpolate(old, mid), second - .08 * (second - far))
    end = min(middle - .001, optimal - .20 * (optimal - far))
    pairs = [(1., near), (2., second)]
    if 2 < mid < min(hi, reach):
        pairs.append((mid, middle))
    if 2 < hi < reach:
        pairs.append((hi, end))
    if not _finite(tail_odds) or tail_odds < 1:
        raise ValueError('Invalid terminal odds penalty')
    pairs.append((reach, _adjust(far, tail_odds) if hi < reach else end))
    return _falloff(_knots(pairs, reach), reach, falloff)
