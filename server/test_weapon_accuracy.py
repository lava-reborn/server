"""Approved chart parity and safe ordinary-firearm curve preparation."""
import copy
import math
import os
import unittest
from types import SimpleNamespace as NS

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import battle_balance
import combat
import inventory
import items
import progression as p
import weapon_accuracy as wa
from testkit import run_cases


SHOP_WEAPONS = (24989, 25022, 25217, 25287, 25803, 25421, 25006, 7051, 7052,
                25185, 25233, 25249, 25319, 25389, 25469, 25485, 25540,
                25784, 25656, 25626, 25925, 26061, 7081)


def prepared(type_id=24989, mode=2, spec=5, skill_bonus=0, acc_mod=1.):
    raw = items.params_of(type_id)
    level = inventory.item_level(type_id)
    ch = p.Character()
    ch.set_skill(p.SHOOTING, level)
    ch.bonus_skills[p.SHOOTING] = skill_bonus
    index = combat.SPEC_OF_WEAPON[raw['weapon_type']]
    ch.set_spec(index, min(spec, 5))
    ch.bonus_specs[index] = max(0, spec - 5)
    weapon = combat.Weapon(raw['fire_mods'][mode], raw['h_damage_min'][mode],
        raw['h_damage_max'][mode], raw['opt_range'][mode], raw['end_opt_range'][mode],
        raw['max_range'][mode], 1, combat.cone_of(combat.spread_factor(
        ch.skill_level(p.SHOOTING), ch.spec_level(index)), raw['target_size'][mode],
        acc_mod, raw['max_range'][mode]), 0, p.SHOOTING, index)
    weapon = battle_balance.weapon(weapon, ch, dict(type_id=type_id, cur_mode=mode),
                                   dict(acc_mod=acc_mod))
    return weapon, ch, raw, level


def curve_for(type_id=24989, mode=2, spec=5, **kwargs):
    weapon, ch, raw, level = prepared(type_id, mode, spec, **kwargs)
    return wa.build(weapon, ch, raw, level, mode), weapon


class WeaponAccuracy(unittest.TestCase):
    def test_all_23_shop_models_51_modes_and_seven_effective_levels(self):
        count = 0
        for type_id in SHOP_WEAPONS:
            raw = items.params_of(type_id)
            for mode, shots in enumerate(raw['fire_mods']):
                if not shots:
                    continue
                count += 1
                previous_spec = None
                for spec in range(7):
                    with self.subTest(type_id=type_id, mode=mode, spec=spec):
                        curve, weapon = curve_for(type_id, mode, spec)
                        wa.validate(curve)
                        probabilities = [wa.probability(curve, 1 + (weapon.max_range - 1) * i / 100.,
                                                        weapon.max_range) for i in range(101)]
                        self.assertTrue(all(0 <= value <= .995 for value in probabilities))
                        self.assertTrue(all(b <= a + 1e-12 for a, b in zip(probabilities, probabilities[1:])))
                        if previous_spec is not None:
                            self.assertTrue(all(a <= b + 1e-10 for a, b in zip(previous_spec, probabilities)))
                        previous_spec = probabilities
                        self.assertAlmostEqual(probabilities[0], wa.PROFILES[spec][0], places=12)
                        self.assertAlmostEqual(wa.probability(curve, 2, weapon.max_range),
                                               wa.PROFILES[spec][1], places=12)
                        self.assertEqual(wa.probability(curve, weapon.max_range + .00001,
                                                        weapon.max_range), 0)
        self.assertEqual(count, 51)

    def test_approved_rpd_iii_landmarks_match_chart(self):
        curve, weapon = curve_for()
        for distance, expected in ((1, .995), (2, .993), (12.5, .96556), (15, .914), (20, .65)):
            self.assertAlmostEqual(wa.probability(curve, distance, weapon.max_range), expected, places=10)
        curve, weapon = curve_for(spec=6)
        self.assertAlmostEqual(wa.probability(curve, 20, weapon.max_range), .737, places=12)

    def test_ammunition_and_prepared_spread_change_odds_once(self):
        ordinary, weapon = curve_for()
        for modifier in (.5, .8, 1.2, 2.):
            curve, _ = curve_for(acc_mod=modifier)
            expected = .993 / (.993 + .007 * modifier)
            self.assertAlmostEqual(wa.probability(curve, 2, weapon.max_range), min(.995, expected), places=12)
            for distance in (2, 12.5, 15, 20):
                change = wa.probability(curve, distance, weapon.max_range) - wa.probability(ordinary, distance, weapon.max_range)
                self.assertGreaterEqual(change * (1 - modifier), -1e-12)
        # RPD is the chart reference: worse ammo also lowers the far floor.
        worse, _ = curve_for(acc_mod=2.)
        self.assertAlmostEqual(wa.probability(worse, 20, 20), .65 / (.65 + .35 * 2), places=12)

    def test_blueprint_envelope_preserves_base_hits_in_the_real_ray(self):
        from test_original_weapon_balance import character, prepared_weapon
        for base, modified, mode, ammo_id in ((25437, 38715, 1, 6152),
                                               (25803, 41961, 0, 6155),
                                               (25303, 25309, 2, None)):
            ammo = items.params_of(ammo_id) if ammo_id else {}
            plain = prepared_weapon(base, mode, character(), ammo)
            upgraded = prepared_weapon(modified, mode, character(), ammo)
            self.assertIsNotNone(upgraded.accuracy_floor)
            for i in range(201):
                distance = 1 + (plain.max_range - 1) * i / 200
                before = combat.weapon_hit_probability(plain, distance)
                after = combat.weapon_hit_probability(upgraded, distance)
                self.assertGreaterEqual(after + 1e-12, before)
                self.assertLessEqual(after, .995)
                for quantile in (before - .0001, after - .0001):
                    offset = wa.ray_offset(upgraded.accuracy_curve, quantile / 2,
                        1., upgraded.max_range, upgraded.hit_cap,
                        floor=upgraded.accuracy_floor)
                    self.assertLessEqual(abs(offset * distance), .15 + 1e-8)
            self.assertEqual(combat.weapon_hit_probability(upgraded, upgraded.max_range + .001), 0)

    def test_blueprint_envelope_and_finite_range_are_validated(self):
        curve, weapon = curve_for()
        for invalid in ((), (None, 20), (curve, 0), (curve, math.nan), [curve, 20]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                combat.checked_weapon(weapon, weapon._replace(accuracy_floor=invalid))
        for delta, expected in ((4e-15, True), (1e-6, False)):
            self.assertEqual(wa.within_range(20 + delta, 20), expected)
            self.assertEqual(wa.probability(curve, 20 + delta, 20) > 0, expected)

    def test_skill_and_pouch_bonuses_and_levels_beyond_vi_are_retained(self):
        baseline, weapon = curve_for()
        skill, _ = curve_for(skill_bonus=3)
        pouch, _ = curve_for(spec=6)
        above, _ = curve_for(spec=7)
        for distance in (2, 12.5, 15, 20):
            self.assertGreaterEqual(wa.probability(skill, distance, weapon.max_range), wa.probability(baseline, distance, weapon.max_range))
            self.assertGreaterEqual(wa.probability(pouch, distance, weapon.max_range), wa.probability(baseline, distance, weapon.max_range))
            self.assertGreaterEqual(wa.probability(above, distance, weapon.max_range), wa.probability(pouch, distance, weapon.max_range))
        # A blueprint/other bonus already present in cone is handled as one modifier.
        raw_weapon, ch, raw, level = prepared()
        blueprint = wa.build(raw_weapon._replace(cone=raw_weapon.cone * .8), ch, raw, level, 2)
        ammo, _ = curve_for(acc_mod=.8)
        for distance in (1, 2, 10, 15, 20):
            self.assertAlmostEqual(wa.probability(blueprint, distance, 20), wa.probability(ammo, distance, 20), places=12)

    def test_no_specialisation_uses_zero_and_retains_shooting_bonus(self):
        weapon, ch, raw, level = prepared(spec=0)
        none = wa.build(weapon._replace(spec=None), ch, raw, level, 2)
        zero = wa.build(weapon, ch, raw, level, 2)
        self.assertEqual(none, zero)
        improved = wa.build(weapon._replace(spec=None, cone=weapon.cone * .8), ch, raw, level, 2)
        self.assertGreater(wa.probability(improved, 10, weapon.max_range), wa.probability(none, 10, weapon.max_range))

    def test_short_and_custom_ranges_have_unique_safe_knots(self):
        weapon, ch, raw, level = prepared()
        for reach, lo, hi in ((.5, 0, .2), (1, 0, 1), (1.5, 0, 1), (2, 0, 2),
                              (3, 0, 1), (3, 1, 2), (3, 0, 3), (3, 1, 5), (10, 0, 3)):
            with self.subTest(reach=reach, lo=lo, hi=hi):
                curve = wa.build(weapon._replace(max_range=reach, opt_lo=lo, opt_hi=hi), ch, raw, level, 2)
                wa.validate(curve)
                samples = [wa.probability(curve, reach * i / 100., reach) for i in range(101)]
                self.assertTrue(all(math.isfinite(value) and 0 <= value <= .995 for value in samples))
                self.assertTrue(all(a >= b - 1e-12 for a, b in zip(samples, samples[1:])))
                self.assertEqual(wa.probability(curve, reach + 1e-9, reach), 0)

    def test_prepared_state_and_shared_catalogue_are_not_mutated_or_cached(self):
        weapon, ch, raw, level = prepared()
        before = copy.deepcopy(raw), copy.deepcopy(ch.__dict__), weapon
        first = wa.build(weapon, ch, raw, level, 2)
        other = wa.build(weapon._replace(cone=weapon.cone * 2), ch, raw, level, 2)
        again = wa.build(weapon, ch, raw, level, 2)
        self.assertEqual(first, again)
        self.assertNotEqual(first, other)
        self.assertIsNot(first, again)
        self.assertEqual((raw, ch.__dict__, weapon), before)
        self.assertLessEqual(wa._reference.cache_info().currsize, 7)

    def test_validation_rejects_bad_curve_and_bad_preparation(self):
        wa.validate(None)
        bad = ((), [], ((1., .9), (1., .8)), ((2., .9), (1., .8)), ((1., .9), (2., .91)),
               ((1., 1.),), ((1., -.01),), ((math.nan, .8),), ((1., math.inf),), ((True, .8),))
        for curve in bad:
            with self.subTest(curve=curve), self.assertRaises(ValueError):
                wa.validate(curve)
        weapon, ch, raw, level = prepared()
        for field in ('cone', 'max_range', 'opt_lo', 'opt_hi'):
            for bad_value in (math.inf, math.nan, True):
                with self.subTest(field=field, bad=bad_value), self.assertRaises(ValueError):
                    wa.build(weapon._replace(**{field: bad_value}), ch, raw, level, 2)
        with self.assertRaises(ValueError):
            wa.build(weapon._replace(cone=-1), ch, raw, level, 2)
        self.assertIsNone(wa.build(weapon, ch, None, level, 2))
        self.assertIsNone(wa.build(weapon._replace(max_range=0), ch, raw, level, 2))
        curve = wa.build(weapon._replace(cone=0), ch, raw, level, 2)
        wa.validate(curve)
        for distance in (-1, math.nan, math.inf):
            self.assertEqual(wa.probability(curve, distance, 20), 0)

    def test_interpolation_is_continuous_with_continuous_slope(self):
        curve, weapon = curve_for()
        epsilon = 1e-5
        for distance, expected in curve[1:-1]:
            left = wa.probability(curve, distance - epsilon, weapon.max_range)
            right = wa.probability(curve, distance + epsilon, weapon.max_range)
            self.assertAlmostEqual(left, expected, places=5)
            self.assertAlmostEqual(right, expected, places=5)
            self.assertAlmostEqual((expected - left) / epsilon, (right - expected) / epsilon, places=5)

    def test_ray_quantile_matches_curve_independent_of_aim_cell(self):
        for type_id, mode in ((24989, 2), (25803, 2), (25421, 1), (7081, 0)):
            curve, weapon = curve_for(type_id, mode)
            for cap in (.995, .85, .3):
                for quantile in (.001, .05, .22, .52, .7, .9, .98, .997):
                    for sign in (-1, 1):
                        sample = sign * quantile / 2
                        angle = wa.ray_offset(curve, sample, 1., weapon.max_range, cap)
                        for aim in (1., 3., 7., weapon.max_range + 5.):
                            self.assertAlmostEqual(wa.ray_offset(curve, sample, aim,
                                weapon.max_range, cap) / aim, angle, places=12)
                        for distance in (.5, 1., 2., weapon.opt_hi, weapon.max_range):
                            expected = quantile <= min(cap, wa.probability(curve, distance, weapon.max_range))
                            geometry = abs(angle * distance) <= .15
                            gated = geometry and expected
                            self.assertEqual(gated, expected, (type_id, mode, cap, quantile, distance))
                        self.assertEqual(math.copysign(1, angle), sign)

    def test_ray_rejects_bad_inputs_and_supports_perfect_and_short_curves(self):
        curve, weapon = curve_for()
        self.assertEqual(wa.ray_offset(curve, 0., 10, 20), 0.)
        for patch in (dict(sample=.6), dict(sample=math.nan), dict(aim_distance=-1),
                      dict(max_range=0), dict(hit_cap=0), dict(hit_cap=1.1),
                      dict(target_size=0), dict(curve=None)):
            values = dict(curve=curve, sample=.25, aim_distance=10, max_range=20)
            values.update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                wa.ray_offset(**values)
        for curve, reach in ((((.5, .8),), .5), (((1., .995), (2., .995)), 2.),
                             (((1., 0.), (2., 0.)), 2.)):
            for sample in (-.5, -.2, 0., .2, .5):
                self.assertTrue(math.isfinite(wa.ray_offset(curve, sample, 10, reach)))

    def test_damage_multiplier_is_pure_bounded_and_only_after_end_optimal(self):
        for hi, reach in ((15, 20), (38, 42), (1, 1), (2, 1)):
            self.assertEqual(wa.damage_scale(hi, reach, 0), 1.)
            self.assertEqual(wa.damage_scale(hi, reach, hi), 1.)
            self.assertAlmostEqual(wa.damage_scale(hi, reach, hi + max(1, reach - hi) / 2), .925)
            self.assertAlmostEqual(wa.damage_scale(hi, reach, hi + max(1, reach - hi)), .70)
            self.assertAlmostEqual(wa.damage_scale(hi, reach, hi + 100), .70)
        for bad in (math.nan, math.inf, True):
            with self.assertRaises(ValueError):
                wa.damage_scale(15, 20, bad)


if __name__ == '__main__':
    run_cases(WeaponAccuracy)
