"""Finite Lewis family balance, progression and blueprint regressions."""
import copy
import unittest
from unittest.mock import patch

import battle_balance
import combat
import craft
import items
import progression as p
import weapon_accuracy as wa
from test_original_weapon_balance import character, prepared_weapon


def weapon(source=25145, spec=4, ammo=6111):
    ch = character(spec=min(spec, 5), intellect=5)
    ch.set_skill(p.SHOOTING, 17)
    ch.bonus_specs[combat.SPEC_OF_WEAPON[items.params_of(source)['weapon_type']]] = max(0, spec-5)
    return prepared_weapon(source, 0, ch, items.params_of(ammo))


class LewisAccuracy(unittest.TestCase):
    def test_owner_landmarks_without_changing_native_damage_or_cadence(self):
        raw = items.params_of(25145)
        self.assertEqual((raw['h_damage_min'][0], raw['h_damage_max'][0]), (10, 70))
        self.assertEqual((raw['fire_times'][0], raw['fire_mods'][0]), (1100, 9))
        self.assertEqual((raw['opt_range'][0], raw['end_opt_range'][0], raw['max_range'][0]), (10, 25, 32))
        w = weapon()
        # Native 97-round magazine: eleven aims, firing recovery and one reload
        # total 16.55 seconds. Optimal unmodified ST bullets average 55 damage.
        for distance, expected in ((15, 312), (20, 210), (25, 189)):
            dps = combat.weapon_hit_probability(w, distance) * 55 * 97 / 16.55
            self.assertAlmostEqual(dps, expected, delta=2)

    def test_released_upgrades_have_same_damage_and_accuracy_as_base(self):
        base = weapon()
        for source in (25146, 25147):
            upgraded = weapon(source)
            self.assertEqual(upgraded.accuracy_curve, base.accuracy_curve)
            self.assertEqual((upgraded.dmin, upgraded.dmax), (base.dmin, base.dmax))
        self.assertEqual(items.params_of(25146)['fire_costs'][0], 32)
        self.assertEqual(items.params_of(25147)['weight'], 8850)

    def test_specialisation_and_all_compatible_ammunition_remain_monotone(self):
        for ammo in items.params_of(25145)['comp_array']:
            previous = None
            for spec in range(7):
                w = weapon(spec=spec, ammo=ammo)
                wa.validate(w.accuracy_curve)
                values = [combat.weapon_hit_probability(w, w.max_range*i/64) for i in range(1, 65)]
                self.assertTrue(all(0 <= v <= .995 for v in values))
                self.assertTrue(all(b <= a+1e-12 for a, b in zip(values, values[1:])))
                if previous is not None:
                    self.assertTrue(all(b+1e-12 >= a for a, b in zip(previous, values)))
                previous = values
                self.assertEqual(combat.weapon_hit_probability(w, w.max_range+.001), 0)

    def test_all_accuracy_blueprints_retain_their_base_envelope(self):
        base = weapon()
        for source in items.catalogue():
            modification = craft.mod_of(source)
            if not modification or modification[0] != 25145:
                continue
            upgraded = weapon(source)
            for distance in range(1, 33):
                self.assertGreaterEqual(combat.weapon_hit_probability(upgraded, distance)+1e-12,
                                        combat.weapon_hit_probability(base, distance))

    def test_other_machineguns_keep_their_preexisting_curves(self):
        for source in (24990, 25023, 7052):
            current = weapon(source)
            with patch.object(battle_balance, 'weapon_accuracy_falloffs', return_value={}):
                before = weapon(source)
            self.assertEqual(current, before)

    def test_preparation_does_not_mutate_shared_tables_or_profile(self):
        params = copy.deepcopy(items.params_of(25145))
        profile = battle_balance.weapon_accuracy_falloffs()[25145]
        for source in (25145, 25146, 25147, 25148):
            weapon(source)
        self.assertEqual(items.params_of(25145), params)
        self.assertEqual(battle_balance.weapon_accuracy_falloffs()[25145], profile)


if __name__ == '__main__':
    unittest.main()
