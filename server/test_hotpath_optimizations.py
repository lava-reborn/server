"""Exact legacy-output parity and bounded caches for ordinary item/shot hot paths."""
import copy
import math
import unittest
from unittest.mock import patch

import inventory
import item_templates
import items
import repair_policy
import weapon_accuracy as wa
from test_weapon_accuracy import SHOP_WEAPONS, curve_for
from testkit import run_cases


def legacy_interpolate(curve, distance):
    """Frozen pre-optimization interpolation: preserve floating-point operations."""
    if distance <= curve[0][0] or len(curve) == 1:
        return curve[0][1]
    if distance >= curve[-1][0]:
        return curve[-1][1]
    widths = [b[0] - a[0] for a, b in zip(curve, curve[1:])]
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
    i = next(i for i in range(len(widths)) if distance <= curve[i + 1][0])
    t = wa._clamp((distance - curve[i][0]) / widths[i], 0., 1.)
    t2, t3 = t * t, t * t * t
    return ((2 * t3 - 3 * t2 + 1) * curve[i][1]
            + (t3 - 2 * t2 + t) * widths[i] * slopes[i]
            + (-2 * t3 + 3 * t2) * curve[i + 1][1]
            + (t3 - t2) * widths[i] * slopes[i + 1])


def cases():
    result = []
    for type_id in SHOP_WEAPONS:
        for mode, shots in enumerate(items.params_of(type_id)['fire_mods']):
            if shots:
                for spec in range(7):
                    curve, weapon = curve_for(type_id, mode, spec)
                    result.append((curve, weapon.max_range))
    return result


def row_for(type_id, **changes):
    row = dict(uniq=17, type_id=type_id, root=items.root_of(type_id), count=1,
               brk=10, max_break_cur=20, ammo_count=5, ammo_type=6092,
               cur_mode=0, use_count=3)
    row.update(changes)
    return row


class HotpathOptimizations(unittest.TestCase):
    def test_all_shop_curves_are_bitwise_equal_to_uncached_interpolation(self):
        prepared = cases()
        self.assertEqual(len(prepared), 51 * 7)
        prepared += [(((.5, .8),), .5), (((1., .9), (2., .9), (3., .2)), 3.),
                     (((1., .9), (1.1, .9), (1.2, .8), (2., .8)), 2.)]
        for curve, reach in prepared:
            distances = [reach * i / 100 for i in range(101)]
            distances += [x + delta for x, _p in curve for delta in (-1e-10, 0., 1e-10)]
            for distance in distances:
                self.assertEqual(wa._interpolate(curve, distance),
                                 legacy_interpolate(curve, distance), (curve, distance))

    def test_actual_rays_keep_exact_quantiles_floor_caps_and_28_steps(self):
        prepared = [curve_for(t, m, spec) for t, m in ((24989, 2), (25803, 2), (25303, 2))
                    for spec in (0, 3, 5, 6)]
        inputs = [(c, -.5 + (i + .5) / 100, aim, w.max_range, cap, floor)
                  for c, w in prepared for i in range(100)
                  for aim, cap, floor in ((0., 1., None), (17., .85, None),
                       (40., 1., (prepared[0][0], prepared[0][1].max_range)))]
        def outputs():
            return [wa.ray_offset(c, s, aim, reach, cap, floor=floor)
                    for c, s, aim, reach, cap, floor in inputs]
        before = copy.deepcopy(inputs)
        cached = outputs()
        with patch.object(wa, '_interpolate', side_effect=legacy_interpolate):
            uncached = outputs()
        self.assertEqual(cached, uncached)
        self.assertEqual(inputs, before)
        curve, weapon = curve_for()
        with patch.object(wa, 'probability', wraps=wa.probability) as probability:
            wa.ray_offset(curve, .4, 17., weapon.max_range)
        self.assertEqual(probability.call_count, 2 + 28)

    def test_coefficient_cache_is_bounded_immutable_and_evicts_without_changing_output(self):
        wa._coefficients.cache_clear()
        self.addCleanup(wa._coefficients.cache_clear)
        first = ((1., .99), (2., .7), (5., .3))
        original = wa._interpolate(first, 1.5)
        coefficients = wa._coefficients(first)
        self.assertTrue(all(isinstance(part, tuple) for part in coefficients))
        with self.assertRaises(TypeError):
            coefficients[0][0] = 0
        for i in range(1200):
            curve = ((1., .99), (2. + (i + 1) / 10000., .7), (5., .3))
            wa._interpolate(curve, 1.5)
        info = wa._coefficients.cache_info()
        self.assertEqual((info.maxsize, info.currsize), (1024, 1024))
        self.assertEqual(wa._interpolate(first, 1.5), original)
        self.assertEqual(wa._coefficients.cache_info().misses, info.misses + 1)
        self.assertEqual(wa._coefficients(((1., .8),)), ((), ()))
        with self.assertRaises(TypeError):
            wa._coefficients([[1., .9], [2., .5]])

    def test_ordinary_dynamic_cards_do_not_reassemble_static_parameters(self):
        types = (24989, 25303, 25803, 10649, 10651, 6092)
        rows = [row_for(t) for t in types]
        expected = []
        for row in rows:
            result = dict(obj=inventory.BigUInt(inventory.oid_of(row)))
            if row['root'] == items.HEAL:
                result.update(use_count=row['use_count'], size=row['count'])
            elif items.heapable(row['type_id']):
                result['size'] = row['count']
            else:
                result.update({'break': row['brk'], 'max_break_cur': row['max_break_cur']})
                if row['root'] == items.FIRE_ARM:
                    result.update(ammo_count=row['ammo_count'], ammo_type=row['ammo_type'],
                                  cur_mode=row['cur_mode'])
            expected.append(result)
        with patch.object(items, 'params_of', side_effect=AssertionError('static card rebuilt')):
            self.assertEqual([inventory.di_params(row) for row in rows], expected)

    def test_medicine_dynamic_weight_reads_one_card_and_preserves_static_factory(self):
        row = row_for(6049, use_count=1)
        original = copy.deepcopy(items.params_of(6049))
        with patch.object(items, 'params_of', wraps=items.params_of) as params:
            fields = inventory.di_params(row)
        self.assertEqual(params.call_count, 1)
        self.assertEqual(fields['weight'], 75)
        self.assertEqual(fields['use_count'], 1)
        self.assertEqual(items.params_of(6049), original)

    def test_all_scarce_models_and_private_sources_keep_live_ceiling_quotes(self):
        for type_id in sorted(repair_policy.SCARCE_EQUIPMENT):
            command, params = items.static_info(type_id)
            factory = params['max_break_abs']
            original = copy.deepcopy(params)
            # Private templates are supplied by the owning mode, with their
            # own params, while source identity selects the special tariff.
            alias = 65000
            private = dict(params, type=alias, max_break_abs=factory * 2)
            with patch.dict(item_templates._SOURCES, {alias: type_id}), \
                    patch.dict(item_templates._FRAMES, {alias: (command, private)}):
                for t, si in ((type_id, params), (alias, private)):
                    for top in (0, 1, factory // 2, factory):
                        row = row_for(t, max_break_cur=top)
                        before = copy.deepcopy(row)
                        actual = inventory.di_params(row)
                        self.assertEqual(actual['repair_cost'], inventory.repair_base_price(si, top))
                        self.assertEqual(row, before)
                self.assertEqual(params, original)
                self.assertEqual(item_templates._FRAMES[alias][1], private)
            self.assertEqual(items.params_of(type_id), original)

    def test_ordinary_private_source_avoids_static_card_without_leaking_rare_quote(self):
        alias, source = 65000, 24989
        with patch.dict(item_templates._SOURCES, {alias: source}):
            row = row_for(alias)
            with patch.object(items, 'params_of', side_effect=AssertionError('static card rebuilt')):
                fields = inventory.di_params(row)
            self.assertNotIn('repair_cost', fields)
            self.assertEqual((fields['ammo_count'], fields['cur_mode']), (5, 0))


if __name__ == '__main__':
    run_cases(HotpathOptimizations)
