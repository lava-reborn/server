"""Per-projectile burst bounds, level progression and blueprint inheritance."""
import copy
import math
import unittest
from functools import lru_cache
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import action_animation
import battle_balance
import combat
import craft
import inventory
import items
import mobs
import progression
import equipment_release
import shop_bands
import weapon_accuracy
from testkit import run_cases
from training.balance import before_release


@lru_cache(maxsize=1)
def retail_automatic_types():
    """Placed sellers' live stock, plus supported mods of those base guns."""
    sold = set()
    for location in set(shop_bands.CITY_OF) | set(shop_bands.OASIS_MARKETS):
        for trader in equipment_release.sellers_at(location):
            sold.update(items.stock_for(trader, location))
    result = set()
    for source, (root, _name) in items.catalogue().items():
        if (root != items.FIRE_ARM or items.out_of_game(source)
                or items.acquisition_blocked(source)):
            continue
        mod = craft.mod_of(source)
        base = mod[0] if mod else source
        if base not in sold:
            continue
        params = items.params_of(source)
        if (params['weapon_type'] in (items.SMG, items.ASSAULT, items.MACHINEGUN)
                or params['weapon_type'] == items.PISTOL and max(params['fire_mods']) > 1):
            result.add(source)
    return frozenset(result)


@lru_cache(maxsize=8192)
def automatic_mode_metrics(source, distance, skill=17, spec_level=3, suffix='_KS', accuracy=None):
    """Expected unarmoured hits and a native complete-magazine/AP cycle."""
    params = items.params_of(source)
    if accuracy is not None:
        params = copy.deepcopy(params)
        params['target_size'] = accuracy[0]
    character = progression.Character()
    character.set_skill(progression.SHOOTING, skill)
    spec = combat.SPEC_OF_WEAPON[params['weapon_type']]
    character.set_spec(spec, spec_level)
    ammo_id = next(t for t in params['comp_array'] if items.catalogue()[t][1].endswith(suffix))
    ammo = items.params_of(ammo_id)
    session = NS(inv=NS(look=0), active={'sex': 0})
    result = []
    for mode, shots in enumerate(params['fire_mods']):
        if not shots:
            continue
        weapon = combat.Weapon(shots, params['h_damage_min'][mode], params['h_damage_max'][mode],
            params['opt_range'][mode], params['end_opt_range'][mode], params['max_range'][mode],
            ammo.get('piercing', 1),
            combat.cone_of(combat.spread_factor(skill, spec_level), params['target_size'][mode],
                           ammo.get('acc_mod', 1), params['max_range'][mode]),
            0, progression.SHOOTING, spec)
        weapon = battle_balance.weapon(weapon, character, dict(type_id=source, cur_mode=mode), ammo)
        if accuracy is not None:
            # Retain level penalties while restoring the reviewed old ceiling.
            native_cap = (.995 if weapon.accuracy_curve is not None
                          else battle_balance.weapon_hit_cap(source, mode))
            weapon = weapon._replace(hit_cap=weapon.hit_cap * accuracy[1][mode] / native_cap,
                                     accuracy_curve=None)
        if distance > weapon.max_range:
            continue
        low = weapon.dmin
        if weapon.opt_lo <= distance <= weapon.opt_hi:
            low += (weapon.dmax - low) // 2
        scale = (weapon_accuracy.damage_scale(weapon.opt_hi, weapon.max_range, distance)
                 if weapon.accuracy_curve is not None else 1)
        mean = sum(max(1, math.floor(value * scale)) if value > 0 else 0
                   for value in range(low, weapon.dmax + 1)) / (weapon.dmax - low + 1)
        per_shot = mean * combat.weapon_hit_probability(weapon, distance)
        remaining = params['clip_size']
        seconds, ap = params['reload_time'] / 1000, params['reload_cost']
        while remaining:
            live, rounds = combat.pull(params, mode, remaining)
            remaining -= rounds
            # The last partial pull still pays the complete mode AP cost.
            ap += params['fire_costs'][mode]
            seconds += params['fire_times'][mode] / 1000
            seconds += action_animation.duration_ms(session, params, live, mode=mode) / 1000
        cycle = max(seconds, ap / (progression.AP_REGEN / .6))
        result.append(dict(mean=per_shot * shots, dps=per_shot * params['clip_size'] / cycle))
    return tuple(result)


class WeaponModeBalance(unittest.TestCase):
    def test_longer_third_burst_never_has_less_total_damage_than_second(self):
        checked = 0
        for source, (root, name) in items.catalogue().items():
            if (root != items.FIRE_ARM or items.out_of_game(source)
                    or items.acquisition_blocked(source)):
                continue
            params = items.params_of(source)
            shots = params['fire_mods']
            # A third aimed single shot is a different role, not a longer burst.
            if len(shots) < 3 or not 0 < shots[1] < shots[2]:
                continue
            for field in ('h_damage_min', 'h_damage_max'):
                with self.subTest(source=source, field=field):
                    self.assertGreaterEqual(params[field][2] * shots[2],
                                            params[field][1] * shots[1])
            checked += 1
        self.assertGreater(checked, 100)

    def test_player_weapon_improvements_do_not_increase_existing_npc_pressure(self):
        # Frozen current-main outputs, covering ordinary mobs, a capped boss,
        # a senior boss and the separate site pipeline. Independent NPC
        # budgets must survive changes to the player weapon catalogue.
        expected = {
            (False, 1027): [(31, 44)],
            (False, 1029): [(25, 40)],
            (False, 374): [(6, 8)],
            (False, 5641): [(25, 40)],
            (True, 1027): [(35, 49)],
            (True, 1029): [(28, 45)],
            (True, 374): [(59, 88)],
            (True, 5641): [(28, 45)],
        }
        player_before = {source: copy.deepcopy(items.params_of(source))
                         for source in (25287, 25288, 25319, 25320)}
        for (site, source), bounds in expected.items():
            stats = mobs.MobStats(source, balanced=not site)
            if site:
                battle_balance.configure_mob(stats, site=True)
            with self.subTest(site=site, source=source):
                self.assertEqual([(row['dmin'], row['dmax'])
                                  for row in stats.balanced_modes], bounds)
                if stats.weapon_type_id in (25287, 25319):
                    self.assertEqual([row['shots'] for row in stats.balanced_modes], [3])
                    self.assertIsNone(battle_balance.mob_mode(stats, stats.range + 1))
        self.assertEqual(set(battle_balance.mob_weapon_damage_overrides()), {
            24989, 25006, 25150, 25185, 25217, 25249, 25265, 25287, 25303, 25319,
            25341, 25357, 25373, 25389,
            25405, 25437, 25453, 25469, 25485, 25514, 25540,
            25596, 25636, 25646, 25656, 25671, 25681, 25691,
            25707, 25755, 25771, 25784, 25803,
            25110, 25819, 25835, 26695, 26698, 26865})
        for source, params in player_before.items():
            self.assertEqual(items.params_of(source), params)
        self.assertEqual(items.params_of(25287)['h_damage_max'], [170, 74, 49])
        self.assertEqual(items.params_of(25319)['h_damage_max'], [175, 79, 51])

    def test_npc_bullets_have_independent_scatter_and_can_miss_at_close_range(self):
        stats = mobs.MobStats(1029)
        weapon, cost, delay = battle_balance.mob_mode(stats, 1)
        self.assertEqual((weapon.num_shots, cost, delay), (3, 24, .7))
        self.assertEqual(weapon.hit_cap, .95)
        self.assertEqual(combat.hit_probability(0, 1, weapon.hit_cap), .95)
        room = combat.RoomCombat.__new__(combat.RoomCombat)
        room.room = NS(loc=NS(width=128, height=2, obstacles=set()))
        room.bodies = lambda *_args: {}
        room.ranged_critical = lambda *_args: False
        room.bullet_damage = lambda *_args: (10, 0)
        shooter = NS(cell=0, is_player=False, stats=stats)
        target = Mock(cell=1, is_player=True, sp_now=lambda: 100)
        with patch.object(combat, 'bullet_offset', side_effect=(0, .151, 0)) as scatter, \
                patch.object(combat, 'shot_wall', return_value=None), \
                patch.object(combat, 'bodies_between', return_value=[]), \
                patch.object(combat, 'flight', return_value=([], ('faMiss', {}))), \
                patch.object(combat.holdings, 'defender_friendly', return_value=False):
            pairs, struck = room.resolve(shooter, target, target.cell, weapon, 3)
        self.assertEqual(scatter.call_count, 3)
        self.assertEqual(len(pairs), 3)
        self.assertEqual(struck[target][:3], [20, 0, 2])

    def test_mode_accuracy_limits_are_applied_without_changing_other_modes(self):
        for source, caps in ((25150, (1, 1, .78)), (25166, (1, 1, .78)),
                             (25201, (1, .85, .70)), (25217, (1, .87, .70)),
                             (25303, (.91, 1, 1))):
            params = items.params_of(source)
            ch = progression.Character()
            ch.set_skill(progression.SHOOTING, inventory.item_level(source))
            for mode, expected in enumerate(caps):
                weapon = combat.Weapon(params['fire_mods'][mode], 10, 20, 1, 5, 25,
                                       1, .1, 0, progression.SHOOTING, 7)
                prepared = battle_balance.weapon(weapon, ch, dict(type_id=source, cur_mode=mode), {})
                with self.subTest(source=source, mode=mode):
                    # Preserve the archived per-mode data; the approved live
                    # curve replaces those independent ordinary-player caps.
                    self.assertEqual(battle_balance.weapon_hit_cap(source, mode), expected)
                    self.assertIsNotNone(prepared.accuracy_curve)
                    self.assertEqual(prepared.hit_cap, .995)
        self.assertEqual(battle_balance.weapon_hit_cap(7052, 2), 1)
        with self.assertRaises(ValueError):
            battle_balance.weapon_hit_cap(25201, -1)

    def test_prepared_bursts_have_a_stronger_trigger_in_their_distance_role(self):
        # A longer burst needs a useful distance role, not more HP damage at
        # every hex. Optimal intervals and scatter may favour a shorter mode.
        comparisons = 0
        for source in sorted(retail_automatic_types()):
            params = items.params_of(source)
            if not 1 <= inventory.item_level(source) <= 17:
                continue
            pairs = [(left, right) for left, right in ((0, 1), (1, 2))
                     if 0 < params['fire_mods'][left] < params['fire_mods'][right]]
            if not pairs:
                continue
            for skill, spec_level, suffix in ((inventory.item_level(source), 3, '_KS'),
                                             (20, 5, '_KS'),
                                             (inventory.item_level(source), 3, '_ST'),
                                             (inventory.item_level(source), 3, '_EK_G')):
                ch = progression.Character()
                ch.set_skill(progression.SHOOTING, skill)
                spec = combat.SPEC_OF_WEAPON[params['weapon_type']]
                ch.set_spec(spec, spec_level)
                ammo_id = next(t for t in params['comp_array']
                               if items.catalogue()[t][1].endswith(suffix))
                ammo = items.params_of(ammo_id)
                weapons = {}
                for mode, shots in enumerate(params['fire_mods']):
                    if shots:
                        native = combat.Weapon(shots, params['h_damage_min'][mode],
                            params['h_damage_max'][mode], params['opt_range'][mode],
                            params['end_opt_range'][mode], params['max_range'][mode],
                            ammo.get('piercing', 1),
                            combat.cone_of(combat.spread_factor(skill, spec_level),
                                params['target_size'][mode], ammo.get('acc_mod', 1),
                                params['max_range'][mode]), 0, progression.SHOOTING, spec)
                        weapons[mode] = battle_balance.weapon(native, ch,
                            dict(type_id=source, cur_mode=mode), ammo)
                for left, right in pairs:
                    shorter, longer = weapons[left], weapons[right]
                    points = {*range(1, 8), max(1, longer.opt_lo), longer.opt_hi}
                    winning_distances = []
                    for distance in sorted(points):
                        if distance > min(shorter.max_range, longer.max_range):
                            continue
                        def expected(weapon):
                            low = weapon.dmin
                            if weapon.opt_lo <= distance <= weapon.opt_hi:
                                low += (weapon.dmax - low) // 2
                            scale = (weapon_accuracy.damage_scale(weapon.opt_hi, weapon.max_range, distance)
                                     if weapon.accuracy_curve is not None else 1)
                            mean = sum(max(1, math.floor(value * scale)) if value > 0 else 0
                                       for value in range(low, weapon.dmax + 1)) / (weapon.dmax - low + 1)
                            return (mean * weapon.num_shots
                                    * combat.weapon_hit_probability(weapon, distance))
                        if expected(longer) > expected(shorter):
                            winning_distances.append(distance)
                        comparisons += 1
                    with self.subTest(source=source, skill=skill, spec=spec_level,
                                      ammo=ammo_id, modes=(left, right)):
                        self.assertGreaterEqual(len(winning_distances), 2,
                            'Longer burst has no stronger shared-distance role')
        self.assertGreater(comparisons, 1000)

    def assert_level_roles(self, kind, minimum):
        names = craft._by_name()
        bases = [source for source in retail_automatic_types()
                 if craft.mod_of(source) is None
                 and items.params_of(source)['weapon_type'] == kind
                 and inventory.item_level(source) >= minimum]
        effects = (None, *sorted({mod[1] for source in retail_automatic_types()
                                 if (mod := craft.mod_of(source)) and mod[0] in bases}))
        comparisons = 0
        for gold in (False, True):
            for effect in effects:
                selected = {}
                for base in bases:
                    name = items.catalogue()[base][1]
                    if name.endswith('_gold') != gold:
                        continue
                    source = base if effect is None else names.get(
                        name.removesuffix('_gold') + '_mod_' + effect
                        + ('_gold' if gold else ''))
                    if source is not None:
                        selected.setdefault(inventory.item_level(base), []).append(source)
                for low, high in zip(sorted(selected), sorted(selected)[1:]):
                    # Include the senior weapon's exclusive reach as a real
                    # advantage; a close-range alternative may lose there.
                    maximum = max(max(items.params_of(t)['max_range']) for t in selected[high])
                    for skill, spec, suffix in ((17, 3, '_KS'), (20, 5, '_KS'),
                                                (17, 3, '_ST'), (17, 3, '_EK_G')):
                        # A stronger first volley and a stronger sustained
                        # exchange are different valid roles. Confirm one
                        # consistent metric on adjacent cells, not a single
                        # favourable rounded value or unrelated range samples.
                        points = sorted({1, 3, 5, 7, 10, 12, 15, 20, 25, 30,
                                         max(1, maximum - 1), maximum})
                        def metrics(level, distance):
                            return [row for t in selected[level]
                                    for row in automatic_mode_metrics(t, distance, skill, spec, suffix)]
                        role_windows = []
                        for distance in (d for d in points if d < maximum):
                            for metric in ('mean', 'dps'):
                                def wins(at):
                                    lower, upper = metrics(low, at), metrics(high, at)
                                    return upper and (not lower or max(r[metric] for r in upper)
                                                       > max(r[metric] for r in lower) + 1e-8)
                                if wins(distance) and wins(distance + 1):
                                    role_windows.append((metric, distance, distance + 1))
                            comparisons += 1
                        with self.subTest(kind=kind, gold=gold, effect=effect,
                                          levels=(low, high), skill=skill, spec=spec, ammo=suffix):
                            self.assertTrue(role_windows,
                                'Senior tier has no first-volley, sustained-cycle or reach interval')
        self.assertGreater(comparisons, 2000)

    def test_retail_smg_levels_retain_a_complete_magazine_or_range_advantage(self):
        self.assert_level_roles(items.SMG, minimum=8)

    def test_ump13_keeps_its_volley_and_weight_role_without_forcing_a_sustain_buff(self):
        # At saturated short-range accuracy, MP5's lower AP cost can be
        # 0.4% more efficient. UMP instead gives a stronger opening volley
        # and a lighter weapon; changing raw damage to erase this is unwarranted.
        self.assertLess(items.params_of(25514)['weight'], items.params_of(25469)['weight'])
        for distance in (2, 3):
            previous = [row for source in (25469, 25485)
                        for row in automatic_mode_metrics(source, distance)]
            current = automatic_mode_metrics(25514, distance)
            with self.subTest(distance=distance):
                self.assertGreater(max(row['mean'] for row in current),
                                   max(row['mean'] for row in previous) * 1.09)
                ratio = max(row['dps'] for row in current) / max(row['dps'] for row in previous)
                self.assertGreater(ratio, .99)
                self.assertLess(ratio, 1)

    def test_f2000_keeps_a_senior_distance_role_and_the_close_machinegun_tradeoff(self):
        names = craft._by_name()
        effects = (None, *sorted({mod[1] for source in retail_automatic_types()
                                  if (mod := craft.mod_of(source)) and mod[0] in (25319, 25320)}))
        def variant(base, effect):
            if effect is None:
                return base
            name = items.catalogue()[base][1]
            return names.get(name.removesuffix('_gold') + '_mod_' + effect
                             + ('_gold' if name.endswith('_gold') else ''))
        for source, machinegun, peers in ((25319, 25022, (25287, 25303)),
                                           (25320, 25023, (25288, 25304))):
            for distance in (1, 3):
                with self.subTest(source=source, distance=distance, role='close machinegun'):
                    self.assertLess(max(r['dps'] for r in automatic_mode_metrics(source, distance)),
                                    max(r['dps'] for r in automatic_mode_metrics(machinegun, distance)))
            for skill, spec, suffix in ((17, 3, '_KS'), (20, 5, '_KS'),
                                        (17, 3, '_ST'), (17, 3, '_EK_G')):
                for effect in effects:
                    selected = variant(source, effect)
                    if selected is None:
                        continue
                    params = items.params_of(selected)
                    ammo_id = next(t for t in params['comp_array']
                                   if items.catalogue()[t][1].endswith(suffix))
                    reach = math.floor(max(params['max_range'])
                                       * items.params_of(ammo_id).get('range_mod', 1) + 1e-9)
                    winning_distances = []
                    # Check actual contiguous roles. The old sparse list
                    # skipped the entire 8..11 m winning band after approval
                    # of the distance curve, despite a real useful interval.
                    for distance in range(1, reach + 1):
                        upper = automatic_mode_metrics(selected, distance, skill, spec, suffix)
                        lower = [row for peer in peers if (other := variant(peer, effect))
                                 for row in automatic_mode_metrics(other, distance, skill, spec, suffix)]
                        if not upper:
                            continue
                        if not lower or max(r['dps'] for r in upper) >= max(r['dps'] for r in lower):
                            winning_distances.append(distance)
                    with self.subTest(source=source, effect=effect, skill=skill, spec=spec, ammo=suffix):
                        self.assertTrue(any(b == a + 1 for a, b in zip(
                            winning_distances, winning_distances[1:])),
                            'F2000 has no meaningful shared-distance role')

    def test_f2000_cap_followup_is_bounded_without_scaling_damage_or_geometry(self):
        # Restore base damage first. Main used 80% burst caps; raising them
        # to 100% can add at most 100/80 hits with otherwise identical inputs.
        checked = 0
        for source in sorted(retail_automatic_types()):
            mod = craft.mod_of(source)
            base = mod[0] if mod else source
            if base not in (25319, 25320):
                continue
            params = items.params_of(source)
            accuracy = (tuple(params['target_size']), (.95, .8, .8))
            for distance in (1, 3, 7, 12, 15, 25, 28):
                before = automatic_mode_metrics(source, distance, accuracy=accuracy)
                # This invariant isolates the former cap change. Compare
                # identical legacy scatter on both sides; approved curve
                # effects are exercised by the live role tests above.
                after = automatic_mode_metrics(source, distance, accuracy=(
                    tuple(params['target_size']), tuple(
                        battle_balance.weapon_hit_cap(source, mode) for mode in range(3))))
                with self.subTest(source=source, distance=distance):
                    self.assertEqual(len(after), len(before))
                    for old, new in zip(before, after):
                        self.assertGreaterEqual(new['mean'] + 1e-8, old['mean'])
                        self.assertLessEqual(new['mean'], old['mean'] / .8 + 1e-8)
                        self.assertGreaterEqual(new['dps'] + 1e-8, old['dps'])
                        self.assertLessEqual(new['dps'], old['dps'] / .8 + 1e-8)
            checked += 1
        self.assertEqual(checked, 26)

    def test_non_retail_event_accuracy_keeps_native_values(self):
        native = {26276: [.5, .804, 1.45], 26279: [.399, .804, 1.45],
                  26282: [.352, .804, 1.45], 26285: [.448, .804, 1.45]}
        reviewed = retail_automatic_types()
        self.assertIn(25453, reviewed)  # Thompson A is sold in Abri.
        self.assertIn(25454, reviewed)
        for source, target_size in native.items():
            with self.subTest(source=source):
                self.assertNotIn(source, reviewed)
                self.assertEqual(items.params_of(source)['target_size'], target_size)

    def test_reviewed_second_modes_keep_the_middle_burst_role_without_a_forced_ratio(self):
        for source in (25166, 25167, 25217, 25218, 25265, 25266,
                       25287, 25288, 25319, 25320):
            params = items.params_of(source)
            for field in ('h_damage_min', 'h_damage_max'):
                first, second, third = [value * count for value, count
                                        in zip(params[field], params['fire_mods'])]
                with self.subTest(source=source, field=field):
                    self.assertLess(first, second)
                    self.assertLess(second, third)
                    self.assertLessEqual(params[field][1], params[field][0])
            self.assertLessEqual(params['fire_costs'][0], params['fire_costs'][1])
            self.assertLessEqual(params['fire_costs'][1], params['fire_costs'][2])

    def test_galil_and_g3_keep_reviewed_per_projectile_bounds(self):
        for source, minimum, maximum in ((25201, 22, 38), (25202, 26, 46),
                                         (25217, 29, 49), (25218, 35, 59)):
            with self.subTest(source=source):
                params = items.params_of(source)
                self.assertEqual(params['fire_mods'], [1, 3, 6])
                self.assertEqual((params['h_damage_min'][2], params['h_damage_max'][2]),
                                 (minimum, maximum))
                self.assertLess(params['h_damage_max'][2], params['h_damage_max'][0])
                self.assertGreater(maximum * 6, params['h_damage_max'][0])

    def test_released_bursts_never_outdamage_the_strongest_single_projectile(self):
        checked = 0
        for source, (root, name) in items.catalogue().items():
            if (root != items.FIRE_ARM or items.out_of_game(source)
                    or items.acquisition_blocked(source)):
                continue
            params = items.params_of(source)
            if params['weapon_type'] == items.SHOTGUN:
                continue  # Pellets are simultaneous; their budget is not an automatic burst.
            shots = params['fire_mods']
            singles = [mode for mode, count in enumerate(shots) if count == 1]
            if not singles:
                continue  # Machine guns have no aimed single-shot reference.
            lo, hi = params['h_damage_min'], params['h_damage_max']
            ceiling = max(hi[mode] for mode in singles)
            mean = max(lo[mode] + hi[mode] for mode in singles)
            for mode, count in enumerate(shots):
                if count <= 1:
                    continue
                with self.subTest(source=source, mode=mode):
                    self.assertLessEqual(hi[mode], ceiling)
                    self.assertLessEqual(lo[mode] + hi[mode], mean)
                checked += 1
        self.assertGreater(checked, 600)

    def test_assault_levels_keep_a_role_advantage_with_equal_blueprints_and_ammunition(self):
        # Nominal per-bullet minima need not rise in every mode: range,
        # optimal distance, scatter, AP and reload jointly define the role.
        self.assert_level_roles(items.ASSAULT, minimum=12)

    def test_affected_blueprints_keep_their_declared_damage_bonus(self):
        bases = {25166, 25167, 25201, 25202, 25217, 25218,
                 25265, 25266, 25469, 25470, 25636, 25637,
                 25287, 25288, 25319, 25320,
                 24989, 24990, 25006, 25007, 25341, 25342, 25357, 25358,
                 25373, 25374, 25389, 25390, 25421, 25422, 25437, 25438,
                 25453, 25454, 25514, 25515, 25540, 26177}
        checked = 0
        for source, (root, name) in items.catalogue().items():
            mod = craft.mod_of(source) if root == items.FIRE_ARM else None
            if not mod or mod[0] not in bases:
                continue
            base, effect = mod
            expected = copy.deepcopy(items.params_of(base))
            craft._apply(expected, effect)
            actual = items.params_of(source)
            for field in ('h_damage_min', 'h_damage_max'):
                with self.subTest(source=source, field=field):
                    self.assertEqual(actual[field], expected[field])
            checked += 1
        self.assertGreater(checked, 100)

    def test_frozen_range_profiles_are_preserved(self):
        frozen = copy.deepcopy(battle_balance.data()['equipment'])
        for source in (25201, 25202, 25217, 25218, 25265, 25266,
                       25287, 25288, 25319, 25320):
            ordinary = items.params_of(source)
            fixed = frozen.get(str(source), {})
            original = before_release(source, copy.deepcopy(ordinary))
            for field in ('h_damage_min', 'h_damage_max'):
                self.assertEqual(original[field], items.wiki()[source][field])
                self.assertIsNot(original[field], ordinary[field])
            # Original main-game damage may now equal the frozen profile.
            # Independence is about mutation/dispatch, not unequal numbers.
            original['h_damage_min'][0] += 1
            self.assertEqual(items.params_of(source), ordinary)
            self.assertEqual(battle_balance.data()['equipment'].get(str(source), {}), fixed)

    def test_real_resolver_applies_base_and_blueprint_once_per_projectile(self):
        character = progression.Character()
        character.skill[progression.SHOOTING][0] = 20
        shooter = NS(cell=0, level=20, is_player=True, character=lambda: character)
        target = Mock(cell=1, level=20, is_player=True, character=lambda: character,
                      armor=lambda: 0, sp_now=lambda: 0,
                      vitals=lambda: {'hcur': 50, 'hmax': 100})
        room = combat.RoomCombat.__new__(combat.RoomCombat)
        room.room = NS(loc=NS(width=128, height=2, obstacles=set()))
        room.bodies = lambda *_args: {}
        room.ranged_critical = lambda *_args: False
        checked = 0
        with patch.object(combat, 'bullet_offset', return_value=0), \
                patch.object(combat, 'shot_wall', return_value=None), \
                patch.object(combat, 'bodies_between', return_value=[]), \
                patch.object(combat, 'flight', return_value=([], ('faMiss', {}))), \
                patch.object(combat.holdings, 'defender_friendly', return_value=False):
            for source, (root, name) in items.catalogue().items():
                if (root != items.FIRE_ARM or items.out_of_game(source)
                        or items.acquisition_blocked(source)):
                    continue
                params = items.params_of(source)
                for mode, shots in enumerate(params['fire_mods']):
                    if not shots:
                        continue
                    weapon = combat.Weapon(shots, params['h_damage_min'][mode],
                        params['h_damage_max'][mode], params['opt_range'][mode],
                        params['end_opt_range'][mode], params['max_range'][mode],
                        1, .001, 0, progression.SHOOTING,
                        combat.SPEC_OF_WEAPON.get(params['weapon_type']))
                    prepared = battle_balance.weapon(weapon, character,
                        dict(type_id=source, cur_mode=mode), {})
                    base, effect = craft.mod_of(source) or (source, None)
                    damage_mod = effect in ('damage', 'damage_clipsize')
                    raw = items.params_of(base) if damage_mod else params
                    self.assertEqual((prepared.dmin, prepared.dmax),
                        (max(1, raw['h_damage_min'][mode]), max(1, raw['h_damage_max'][mode])), (source, mode))
                    self.assertAlmostEqual(prepared.hp_multiplier, 1.1 if damage_mod else 1)
                    # Isolate the HP channel from stamina overflow in this fixture.
                    prepared = prepared._replace(sdmin=0, sdmax=0)
                    low = prepared.dmin
                    if prepared.opt_lo <= 1 <= prepared.opt_hi:
                        low += (prepared.dmax - low) // 2
                    for upper, expected in ((False, low), (True, prepared.dmax)):
                        if damage_mod:
                            expected = expected * 11 // 10
                        choose = (lambda lo, hi: hi) if upper else (lambda lo, hi: lo)
                        with patch.object(combat.RNG, 'randint', side_effect=choose):
                            pairs, struck = room.resolve(shooter, target, target.cell, prepared, shots)
                        with self.subTest(source=source, mode=mode, upper=upper):
                            self.assertEqual(struck[target][:3], [expected * shots, 0, shots])
                            self.assertEqual(len(pairs), shots)
                            self.assertEqual([fate[1] for _, fates in pairs for fate in fates],
                                             [expected] * shots)
                    checked += 1
        self.assertGreater(checked, 1000)

    def test_fire_modes_costs_and_timing_are_unchanged(self):
        fixtures = ((25166, [16, 21, 26], [800, 700, 800]),
                    (25201, [18, 18, 24], [800, 700, 800]),
                    (25217, [19, 21, 24], [800, 700, 800]),
                    (25469, [14, 20, 0], [450, 450, 0]),
                    (25636, [12, 20, 0], [400, 500, 0]),
                    (25287, [22, 23, 30], [800, 700, 800]),
                    (25319, [23, 24, 31], [800, 700, 800]))
        for source, costs, times in fixtures:
            for selected in (source, craft._by_name()[items.catalogue()[source][1] + '_gold']):
                with self.subTest(source=selected):
                    params = items.params_of(selected)
                    self.assertEqual(params['fire_costs'], costs)
                    self.assertEqual(params['fire_times'], times)


if __name__ == '__main__':
    run_cases(WeaponModeBalance)
