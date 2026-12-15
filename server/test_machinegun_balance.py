"""Analytic MG gain limits, original damage bounds and single ammo scaling."""
import copy
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import action_animation
import battle_balance as balance
import combat
import craft
import items
import progression as p
import weapon_accuracy
from testkit import run_cases


class MachinegunBalance(unittest.TestCase):
    def setUp(self):
        self.ch = p.Character()
        self.ch.set_skill(p.SHOOTING, 17)
        for spec in (6, 7):
            self.ch.set_spec(spec, 3)
        self.seat = NS(inv=NS(look=0), active={'sex': 0})
        self.shooter = NS(is_player=True, level=17, character=lambda: self.ch)
        self.target = NS(is_player=True, level=17, character=lambda: self.ch, armor=lambda: 148,
                         crit_evade_ranged=lambda: p.crit_chance(self.ch, items.MACHINEGUN)[1])

    def weapon(self, type_id, mode, ammo):
        si = items.params_of(type_id)
        kind = si['weapon_type']
        spec = combat.SPEC_OF_WEAPON[kind]
        cone = combat.cone_of(combat.spread_factor(self.ch.skill_level(p.SHOOTING), self.ch.spec_level(spec)),
                              si['target_size'][mode], ammo.get('acc_mod', 1), si['max_range'][mode])
        original = combat.Weapon(si['fire_mods'][mode], si['h_damage_min'][mode], si['h_damage_max'][mode],
            si['opt_range'][mode], si['end_opt_range'][mode], si['max_range'][mode],
            ammo.get('piercing', 1), cone, p.crit_chance(self.ch, kind)[0], p.SHOOTING, spec,
            sdmin=si.get('st_damage_min', [0]*3)[mode], sdmax=si.get('st_damage_max', [0]*3)[mode])
        return balance.weapon(original, self.ch, dict(type_id=type_id, cur_mode=mode), ammo)

    def cycle_scores(self, type_id, distance, stamina=0):
        """One whole native magazine plus reload, including its partial pull.

        Keep scores()'s old per-pull reference intact. This separate role
        comparison includes every paid fire AP and the real reload AP/time.
        The static target snapshot matches scores(); this is not a duel sim.
        """
        si = items.params_of(type_id)
        ammo_id = next(t for t in si['comp_array'] if items.catalogue()[t][1].endswith('_EK_G'))
        ammo = items.params_of(ammo_id)
        scores = []
        for mode, shots in enumerate(si['fire_mods']):
            if not shots:
                continue
            weapon = self.weapon(type_id, mode, ammo)
            hit = combat.player_hit_probability(weapon, distance)
            optimal = weapon.opt_lo <= distance <= weapon.opt_hi
            crit = balance.ranged_critical_chance(
                self.shooter, self.target, weapon, optimal, ordinary=True) / 100
            low = (weapon.dmax - weapon.dmin) // 2 + weapon.dmin if optimal else weapon.dmin
            slow = (weapon.sdmax - weapon.sdmin) // 2 + weapon.sdmin if optimal else weapon.sdmin
            scale = (weapon_accuracy.damage_scale(weapon.opt_hi, weapon.max_range, distance)
                     if weapon.accuracy_curve is not None else 1)

            def mean(critical):
                total = 0
                for hp in range(low, weapon.dmax + 1):
                    for sp in range(slow, weapon.sdmax + 1):
                        h, spent = balance.split(self.shooter, self.target,
                            max(1, math.floor(hp * scale)) if hp > 0 else 0,
                            weapon.piercing, critical, stamina, math.floor(sp * scale),
                            rifle=si['weapon_type'] == items.RIFLE, ordinary=True)
                        total += combat.ammunition_damage(weapon, h, spent, stamina,
                            overflow_to_health=not critical, pvp_ranged=True)[0]
                return total / ((weapon.dmax - low + 1) * (weapon.sdmax - slow + 1))

            per_round = hit * ((1 - crit) * mean(False) + crit * mean(True))
            remaining = si['clip_size']
            damage, seconds, ap = 0, si['reload_time'] / 1000, si['reload_cost']
            while remaining:
                fired, consumed = combat.pull(si, mode, remaining)
                remaining -= consumed
                damage += per_round * fired
                aim = si['fire_times'][mode] / 1000
                seconds += aim + action_animation.duration_ms(
                    self.seat, si, fired, aimed_for=aim, mode=mode) / 1000
                # The last short pull still pays the complete native mode cost.
                ap += si['fire_costs'][mode]
            scores.append((damage / seconds,
                           damage / max(seconds, ap / (p.AP_REGEN / .6))))
        return tuple(max(score[index] for score in scores) for index in (0, 1))

    def scores(self, type_id, distance=None, stamina=0, ammo_suffix='_EK_G', *, player=False):
        """Historical per-pull reference or the same calculation with live player accuracy."""
        probability = combat.player_hit_probability if player else combat.weapon_hit_probability
        si = items.params_of(type_id)
        ammo_id = next(t for t in si['comp_array'] if items.catalogue()[t][1].endswith(ammo_suffix))
        ammo = items.params_of(ammo_id)
        scores = []
        for mode, shots in enumerate(si['fire_mods']):
            if not shots:
                continue
            weapon = self.weapon(type_id, mode, ammo)
            sample = max(weapon.opt_lo, min(7, weapon.opt_hi)) if distance is None else distance
            optimal = weapon.opt_lo <= sample <= weapon.opt_hi
            hit = probability(weapon, sample) if sample <= weapon.max_range else 0
            crit = balance.ranged_critical_chance(
                self.shooter, self.target, weapon, optimal, ordinary=True) / 100
            low = (weapon.dmax - weapon.dmin) // 2 + weapon.dmin if optimal else weapon.dmin
            slow = (weapon.sdmax - weapon.sdmin) // 2 + weapon.sdmin if optimal else weapon.sdmin
            scale = (weapon_accuracy.damage_scale(weapon.opt_hi, weapon.max_range, sample)
                     if weapon.accuracy_curve is not None else 1)
            def mean(critical):
                total = 0
                for hp in range(low, weapon.dmax + 1):
                    for sp in range(slow, weapon.sdmax + 1):
                        h, spent = balance.split(self.shooter, self.target,
                            max(1, math.floor(hp * scale)) if hp > 0 else 0, weapon.piercing,
                            critical, stamina, math.floor(sp * scale),
                            rifle=si['weapon_type'] == items.RIFLE, ordinary=True)
                        total += combat.ammunition_damage(weapon, h, spent, stamina,
                            overflow_to_health=not critical, pvp_ranged=True)[0]
                return total / ((weapon.dmax - low + 1) * (weapon.sdmax - slow + 1))
            damage = hit * ((1 - crit) * mean(False) + crit * mean(True)) * shots
            aim = si['fire_times'][mode] / 1000
            seconds = aim + action_animation.duration_ms(self.seat, si, shots, aimed_for=aim, mode=mode) / 1000
            reload = si['reload_time'] / 1000 * shots / si['clip_size']
            scores.append((damage / (seconds + reload),
                           damage / max(seconds + reload, si['fire_costs'][mode] / (p.AP_REGEN / .6))))
        return tuple(max(score[index] for score in scores) for index in (0, 1))

    def test_reviewed_dps_ladder_uses_native_aim_and_reload_without_extra_recovery(self):
        # Native aim, selected mode and amortized reload; no cosmetic pause.
        # Each mode uses its optimal band; fixed distances are checked below.
        # These fixtures include the approved distance curve, not the older
        # cone-only hit probabilities. Ordering/role tests remain independent.
        for variants, targets in (((25006, 24989, 25022), (325.4, 453.1, 644.9)),
                                  ((25007, 24990, 7051, 25023, 7052),
                                   (392.3, 544.3, 603.5, 778.7, 818.4))):
            scores = [self.scores(type_id)[0] for type_id in variants]
            self.assertEqual(scores, sorted(scores))
            for type_id, score, target in zip(variants, scores, targets):
                with self.subTest(type_id=type_id):
                    self.assertAlmostEqual(score, target, delta=.5)
        self.assertAlmostEqual(self.scores(7052, distance=7)[0], 818.4, delta=.5)

    def test_bizon_comparison_preserves_distance_roles_instead_of_forcing_a_class_winner(self):
        for bizon, rpd, aug in ((25540, 24989, 25006), (26177, 24990, 25007)):
            with self.subTest(bizon=bizon):
                self.assertGreater(self.scores(bizon, distance=4)[0], self.scores(aug, distance=4)[0])
                # RPD wins a sustained medium-range exchange through its AP
                # and magazine efficiency; Bizon retains stronger short volleys.
                self.assertGreater(self.scores(rpd, distance=12)[1], self.scores(bizon, distance=12)[1])
                self.assertGreater(self.scores(aug, distance=30)[0], self.scores(rpd, distance=30)[0])
                self.assertGreater(self.scores(aug, distance=30)[1], self.scores(rpd, distance=30)[1])
                self.assertEqual(self.scores(bizon, distance=30)[0], 0)

    def test_more_armour_never_increases_pvp_health_damage(self):
        self.ch.set_skill(p.SHOOTING, 18)
        self.shooter.level = self.target.level = 18
        for ammo in items.params_of(25023)['comp_array']:
            for source in (25023, 25026):
                w = self.weapon(source, 2, items.params_of(ammo))
                for rifle in (False, True):
                    for left in (0, 1, 30, 60, 100, 200):
                        previous = None
                        for armour in range(0, 901):
                            self.target.armor = lambda: armour
                            h, s = balance.split(self.shooter, self.target, 80, w.piercing,
                                                 False, left, rifle=rifle, ordinary=True)
                            hp, sp = combat.ammunition_damage(w, h, s, left,
                                overflow_to_health=True, pvp_ranged=True)
                            self.assertLessEqual(sp, left)
                            if previous is not None:
                                self.assertLessEqual(hp, previous, (ammo, source, rifle, left, armour))
                            if not left:
                                self.assertEqual(hp, math.floor(80 * w.hp_multiplier + 1e-9))
                            previous = hp

    def test_playable_double_upgrades_have_no_point_blank_bonus(self):
        guns = {}
        for rec in craft.rows().values():
            if rec.get('family') != 'upgrade' or items.acquisition_blocked(rec['mod']):
                continue
            if (items.params_of(rec['gun']).get('weapon_type') == items.MACHINEGUN
                    or rec['gun'] in items.FESTIVAL_WEAPONS):
                guns.setdefault(rec['gun'], {})[rec['effect']] = rec['mod']
        self.assertTrue({25023, 25040, 25056} | items.FESTIVAL_WEAPONS <= guns.keys())
        for base, mods in guns.items():
            for effect, combined in (('precision', 'precision_shotrange'), ('damage', 'damage_clipsize')):
                if effect not in mods or combined not in mods:
                    continue
                params = items.params_of(base)
                for mode, shots in enumerate(params['fire_mods']):
                    if not shots:
                        continue
                    for ammo in params['comp_array']:
                        with self.subTest(base=base, mode=mode, ammo=ammo, effect=effect):
                            a, b = [self.weapon(mods[k], mode, items.params_of(ammo))
                                    for k in (effect, combined)]
                            for field in ('dmin', 'dmax', 'sdmin', 'sdmax', 'num_shots',
                                          'hp_multiplier', 'sp_multiplier', 'player_hit_multiplier'):
                                self.assertEqual(getattr(a, field), getattr(b, field))
                            base_weapon = self.weapon(base, mode, items.params_of(ammo))
                            self.assertEqual((a.dmin, a.dmax), (base_weapon.dmin, base_weapon.dmax))
                            bonus = .1 if effect == 'damage' else 0
                            self.assertAlmostEqual(a.hp_multiplier, base_weapon.hp_multiplier + bonus)
                            self.assertAlmostEqual(a.sp_multiplier, base_weapon.sp_multiplier + bonus)
                            self.assertAlmostEqual(combat.weapon_hit_probability(a, 1),
                                                   combat.weapon_hit_probability(b, 1))

    def test_third_mode_range_roles_per_pull_with_exhausted_stamina(self):
        self.ch.set_skill(p.SHOOTING, 18)
        self.shooter.level = self.target.level = 18
        self.target.armor = lambda: 638

        def volley(source, distance):
            ammo = next(t for t in items.params_of(source)['comp_array']
                        if items.catalogue()[t][1].endswith('_EK_G'))
            w = self.weapon(source, 2, items.params_of(ammo))
            self.assertEqual(w.sdmax, 0)
            low = (w.dmin + w.dmax) // 2 if w.opt_lo <= distance <= w.opt_hi else w.dmin
            scale = weapon_accuracy.damage_scale(w.opt_hi, w.max_range, distance)
            damage = sum(combat.ammunition_damage(w, max(1, int(h * scale)), 0, 0)[0]
                         for h in range(low, w.dmax + 1))
            return damage / (w.dmax - low + 1) * w.num_shots * combat.player_hit_probability(w, distance)

        # Limit the 16 -> 17 step even when only the 17 is in its
        # critical band. Compare like-for-like, including damage prints.
        for d in range(1, 10):
            for high, low in ((25023, 24990), (25026, 24993), (7052, 7051)):
                ratio = volley(high, d) / volley(low, d)
                self.assertTrue(1 < ratio <= (1.19 if d <= 4 else 1.43), (high, low, d, ratio))
        for d in range(5, 10):
            self.assertGreater(volley(25026, d), volley(40179, d))
            self.assertGreater(volley(7052, d), volley(24990, d))
        for d in range(10, 16):
            ratio = volley(25023, d) / volley(24990, d)
            self.assertTrue(.85 <= ratio <= 1.08, (d, ratio))
        for d in range(1, 12):
            self.assertGreater(volley(40179, d), volley(40152, d))
        for d in range(20, 23):
            self.assertGreater(volley(40152, d), volley(40179, d))
        for d in range(20, 26):
            self.assertGreater(volley(25052, d), volley(40179, d))

    def test_m60_and_bren_sustained_damage_cross_at_twelve_hexes(self):
        self.ch.set_skill(p.SHOOTING, 18)
        self.shooter.level = self.target.level = 18
        self.target.armor = lambda: 638
        for m60, bren in ((25056, 25040), (40179, 40152)):
            for d in range(1, 26):
                close, far = self.cycle_scores(m60, d)[1], self.cycle_scores(bren, d)[1]
                self.assertGreater(close if d < 12 else far, far if d < 12 else close, (m60, d))

    def test_armour_absorption_tracks_attacker_level_and_remaining_stamina(self):
        self.target.level = 18
        for level, threshold in ((16, 242), (17, 432), (18, 624)):
            self.ch.set_skill(p.SHOOTING, level)
            self.assertEqual(balance.level(self.shooter), level)
            for armour in (0, threshold // 2, threshold - 1, threshold, 900):
                self.target.armor = lambda: armour
                for stamina in (0, 25, 100):
                    for crit in (False, True):
                        hp, sp = balance.split(self.shooter, self.target, 100, 1., crit,
                                               stamina, ordinary=True)
                        hp, sp = combat.final_damage(hp, sp, critical=crit, pvp_ranged=True)
                        absorbed = 0 if crit else min(stamina, 100 * armour // threshold)
                        self.assertEqual((hp, sp), (100 - absorbed, absorbed))

    def test_peak_sustained_damage_progresses_with_bounded_16_to_17_step(self):
        self.ch.set_skill(p.SHOOTING, 18)
        self.shooter.level = self.target.level = 18
        self.target.armor = lambda: 638
        for line in ((24990, 25023, 25056), (7051, 7052, 25040), (24993, 25026, 40179)):
            peaks = [max(self.cycle_scores(source, d)[1] for d in range(1, 36))
                     for source in line]
            self.assertTrue(1.02 < peaks[1] / peaks[0] < 1.10, (line, peaks))
            self.assertGreater(peaks[2], peaks[1], (line, peaks))

    def test_player_magazine_peaks_and_ap_limited_roles(self):
        # Exhausted SP, full paid magazines and EK G. Include the same
        # per-mode hit multiplier as RoomCombat, separate from raw scores().
        self.ch.set_skill(p.SHOOTING, 18)
        self.shooter.level = self.target.level = 18
        for source, distance, peak, sustained in (
                (25026, 5, 575.44, 68.58), (7052, 5, 561.06, 66.86),
                (25056, 10, 716.04, 74.10), (25040, 12, 523.44, 77.05),
                (25052, 12, 531.19, 78.19)):
            with self.subTest(source=source):
                scores = [self.cycle_scores(source, d) for d in range(1, 43)]
                self.assertEqual(max(range(1,43), key=lambda d: scores[d-1][0]), distance)
                self.assertAlmostEqual(scores[distance-1][0], peak, delta=.1)
                self.assertAlmostEqual(scores[distance-1][1], sustained, delta=.1)
        self.assertGreater(self.cycle_scores(25026,5)[1], self.cycle_scores(25056,5)[1])
        self.assertGreater(self.cycle_scores(25056,15)[0], self.cycle_scores(25026,15)[0])
        self.assertGreater(self.cycle_scores(25052,30)[0], self.cycle_scores(25056,30)[0])

    def test_svd16_and_psg18_ladder_in_shared_optimal_band(self):
        self.ch.set_skill(p.SHOOTING, 18)
        self.ch.set_spec(combat.SPEC_OF_WEAPON[items.RIFLE], 3)
        self.target.armor = lambda: 638
        for distance in range(30, 39):
            for stamina in (0, 500):
                with self.subTest(distance=distance, stamina=stamina):
                    scores = [self.cycle_scores(source, distance, stamina)[1]
                              for source in (25804, 7067, 25819, 25821, 25820, 25823)]
                    self.assertTrue(all(a < b for a, b in zip(scores, scores[1:])), scores)

    def test_long_range_ap_efficiency_against_tuned_and_native_mgs(self):
        self.ch.set_skill(p.SHOOTING, 18)
        self.shooter.level = self.target.level = 18
        self.target.armor = lambda: 638
        for kind in (items.ASSAULT, items.RIFLE, items.MACHINEGUN):
            self.ch.set_spec(combat.SPEC_OF_WEAPON[kind], 3)
        self.ch.attrib = [8, 8, 18, 5, 5]
        for distance in (30, 32, 35):
            mg = max(self.cycle_scores(source, distance)[1]
                     for source in (24990, 7051, 25026, 7052, 40179, 25071, 40152, 25052))
            self.assertGreater(self.cycle_scores(25823, distance)[1], mg)
            if distance <= 32:
                self.assertGreater(self.cycle_scores(25291, distance)[1], mg)

    def test_pkm16_keeps_a_bounded_contraband_advantage_over_gold_rpd(self):
        # At 1 m their shot/AP profile is equal. The actual contraband
        # advantage is reload 1.5 s / 4 AP versus RPD's 3 s / 20 AP;
        # compare complete paid cycles instead of inventing extra shot damage.
        pkm_params, rpd_params = items.params_of(7051), items.params_of(24990)
        self.assertEqual((pkm_params['clip_size'], rpd_params['clip_size']), (100, 100))
        self.assertEqual((pkm_params['reload_time'], pkm_params['reload_cost']), (1500, 4))
        self.assertEqual((rpd_params['reload_time'], rpd_params['reload_cost']), (3000, 20))
        # 100 rounds in mode III are 11 full nine-round pulls plus one
        # short pull, each paying 40 AP: 480 + 4 versus 480 + 20.
        self.assertAlmostEqual(self.cycle_scores(7051, 1)[1] /
                               self.cycle_scores(24990, 1)[1], 500 / 484)
        for distance in (1, 4, 7, 12, 18, 24, 30):
            pkm = self.cycle_scores(7051, distance)
            rpd = self.cycle_scores(24990, distance)
            for index in (0, 1):
                with self.subTest(distance=distance, sustained=bool(index)):
                    ratio = pkm[index] / rpd[index]
                    self.assertGreater(ratio, 1)
                    self.assertLessEqual(ratio, 1.5)

    def test_afro_and_gold_m249_beat_matching_rpd_on_medium_and_long_ranges(self):
        # Use the same fixed distance for all modes, with real non-optimal
        # critical chance, damage and range.
        for m249, rpd in ((25022, 24989), (25023, 24990)):
            for distance in (7, 12, 18, 24):
                with self.subTest(m249=m249, distance=distance):
                    self.assertGreater(self.scores(m249, distance)[0], self.scores(rpd, distance)[0])

    def test_m249_beats_matching_rpd_at_close_range_with_and_without_blueprints(self):
        for m249, rpd in ((25022, 24989), (25023, 24990),
                          (25025, 24992), (25026, 24993),
                          (40086, 24995), (40088, 24996),
                          (25025, 25001), (25026, 25002)):
            for distance in (1, 2, 3, 4):
                with self.subTest(m249=m249, rpd=rpd, distance=distance):
                    self.assertGreater(self.scores(m249, distance)[0], self.scores(rpd, distance)[0])

    def test_pkm17_player_scores_at_mode_boundaries(self):
        # Include the distance penalties and the distinct mode II multipliers.
        # Retain the raw reference below so changes to either layer are visible.
        for stamina in (0, 10000):
            for distance in (1, 4, 5, 7, 10, 14, 17, 18, 19, 20, 24, 25, 26, 27, 30, 33):
                with self.subTest(distance=distance, stamina=stamina):
                    base, pkm, upgraded = (self.scores(t, distance, stamina, player=True)
                                           for t in (25023, 7052, 25026))
                    for low, middle, high in zip(base, pkm, upgraded):
                        self.assertGreater(low, 0)
                        self.assertLessEqual(low, middle)
                        self.assertLessEqual(middle, high)
                        self.assertLessEqual(high, 1.051 * middle + 1e-8)
                    self.assertLess(pkm[0], self.scores(7052, distance, stamina)[0])

    def test_pkm17_sits_between_gold_m249_and_its_damage_blueprint(self):
        # Permit 0.1 percentage point for integer post-armour rounding
        # on top of the original 5% gap (5.089% at the worst boundary).
        # Same preparation, ammo, distance, armour and fractional PvP critical
        # roll. Cover both SP phases, effective VI and every relevant boundary.
        distances = (1, 2, 4, 5-1e-8, 5, 7, 10, 15, 16, 17-1e-8, 17,
                     17+1e-8, 19, 19+1e-8, 22, 24, 25, 26, 30, 33)
        spec_index = combat.SPEC_OF_WEAPON[items.MACHINEGUN]
        for spec in (0, 3, 5, 6):
            self.ch.set_spec(spec_index, min(spec, 5))
            self.ch.bonus_specs[spec_index] = int(spec == 6)
            for ammo in ('_KS', '_EK_G'):
                for stamina in (0, 10000):
                    for distance in distances:
                        with self.subTest(spec=spec, ammo=ammo, stamina=stamina, distance=distance):
                            base = self.scores(25023, distance, stamina, ammo)
                            pkm = self.scores(7052, distance, stamina, ammo)
                            upgraded = self.scores(25026, distance, stamina, ammo)
                            for index in (0, 1):
                                self.assertLessEqual(base[index], pkm[index] + 1e-8)
                                self.assertLessEqual(pkm[index], upgraded[index] + 1e-8)
                                self.assertLessEqual(upgraded[index], 1.051 * pkm[index] + 1e-8)

    def test_pkm17_ladder_covers_native_rounds_armour_and_range_boundaries(self):
        # Inputs are independent audit boundary cases, not precomputed DPS
        # outputs. Test the live split, ammunition, critical and distance path.
        cases = (
            (0, 'KS', 5, 0, 0), (0, 'SHK_G', 26.5, 148, 10000),
            (3, 'KS', 29.5, 0, 0), (3, 'EK_G', 16, 148, 0),
            (5, 'EK_G', 26.75, 148, 10000), (6, 'KS', 30.25, 148, 0),
            (0, 'ST', 26-1e-8, 1000, 10000), (3, 'OT', 27+1e-8, 1000, 0),
            (5, 'BB_G', 24, 1000, 10000), (6, 'KS_P', 28-1e-8, 1000, 10000),
            (6, 'OT_PS', 18.5, 1500, 10000), (5, 'SHK_G', 2, 100, 0),
        )
        spec_index = combat.SPEC_OF_WEAPON[items.MACHINEGUN]
        for spec, ammo, distance, armour, stamina in cases:
            with self.subTest(spec=spec, ammo=ammo, distance=distance, armour=armour, stamina=stamina):
                self.ch.set_spec(spec_index, min(spec, 5))
                self.ch.bonus_specs[spec_index] = int(spec == 6)
                self.target.armor = lambda: armour
                base = self.scores(25023, distance, stamina, '_' + ammo)
                pkm = self.scores(7052, distance, stamina, '_' + ammo)
                upgraded = self.scores(25026, distance, stamina, '_' + ammo)
                for index in (0, 1):
                    self.assertLessEqual(base[index], pkm[index] + 1e-8)
                    self.assertLessEqual(pkm[index], upgraded[index] + 1e-8)
                    self.assertLessEqual(upgraded[index], 1.051 * pkm[index] + 1e-8)

    def test_dps_respects_the_live_targets_anticrit_when_stamina_absorbs_damage(self):
        with patch.object(self.target, 'crit_evade_ranged', return_value=0):
            unopposed = self.scores(25026, 5, stamina=10000)[0]
            empty = self.scores(25026, 5)[0]
        with patch.object(self.target, 'crit_evade_ranged', return_value=100):
            defended = self.scores(25026, 5, stamina=10000)[0]
            self.assertAlmostEqual(self.scores(25026, 5)[0], empty)
        self.assertGreater(unopposed, defended)
        self.assertGreater(empty, unopposed)
        self.assertAlmostEqual(self.scores(25026, 4, stamina=10000)[0], 455.2984, delta=.2)
        self.assertAlmostEqual(self.scores(7052, 4, stamina=10000)[0], 445.1914, delta=.2)

    def test_m249_player_crit_stops_at_both_edges_of_each_mode(self):
        for source in (25023, 25026, 25035):
            for mode in range(3):
                w = self.weapon(source, mode, items.params_of(6157))
                for distance in (w.opt_lo - 1, w.opt_lo, w.opt_hi, w.opt_hi + 1):
                    inside = weapon_accuracy.in_optimal(distance, w.opt_lo, w.opt_hi)
                    chance = balance.ranged_critical_chance(
                        self.shooter, self.target, w, inside, ordinary=True)
                    with self.subTest(source=source, mode=mode, distance=distance):
                        self.assertEqual(chance > 0, w.opt_lo <= distance <= w.opt_hi)
                        if not inside:
                            with patch.object(combat, 'roll_fractional') as roll:
                                self.assertFalse(balance.ranged_critical(
                                    self.shooter, self.target, w, inside, ordinary=True))
                                roll.assert_not_called()

    def test_damage_blueprints_preserve_cards_and_add_after_armour_once(self):
        for source in (25026, 40109):
            card = copy.deepcopy(items.params_of(source))
            for mode in range(3):
                for ammo_id in items.params_of(25023)['comp_array']:
                    ammo = items.params_of(ammo_id)
                    base = self.weapon(25023, mode, ammo)
                    upgraded = self.weapon(source, mode, ammo)
                    with self.subTest(source=source, mode=mode, ammo=ammo_id):
                        for field in ('dmin', 'dmax', 'sdmin', 'sdmax', 'crit'):
                            self.assertEqual(getattr(base, field), getattr(upgraded, field))
                        self.assertAlmostEqual(upgraded.hp_multiplier, base.hp_multiplier + .1)
                        self.assertAlmostEqual(upgraded.sp_multiplier, base.sp_multiplier + .1)
                        if ammo_id == 6157:
                            self.assertEqual(combat.ammunition_damage(upgraded, 100, 0, 500), (140, 0))
            self.assertEqual(items.params_of(source), card)
            self.assertGreater(card['h_damage_max'][2], items.params_of(25023)['h_damage_max'][2])

    def test_accuracy_ceilings_cover_all_rpd_blueprints(self):
        expected = {type_id for type_id, (_root, name) in items.catalogue().items()
                    if name.startswith('machine_gun_1_lvl_16')
                    and '_mob' not in name and not items.premium(type_id)}
        caps = balance.weapon_hit_caps()
        self.assertTrue(expected <= set(caps))
        for type_id in expected:
            # These two catalogue variants are shotspeed copies not decoded
            # by craft.mod_of; their reviewed burst ceiling is independent.
            for mode in range(3):
                self.assertEqual(balance.weapon_hit_cap(type_id, mode),
                                 .83 if type_id in (39997, 39999) else .90)
        # Legacy per-mode ceilings remain archived above. Prepared ordinary
        # firearms use the approved curve's 99.5% ceiling instead.
        for type_id in (24990, 7052, 25026, 26177):
            with self.subTest(type_id=type_id):
                weapon = self.weapon(type_id, 2, {})
                self.assertIsNotNone(weapon.accuracy_curve)
                self.assertEqual(weapon.hit_cap, .995)
        # An older weapon still receives the existing over-level penalty.
        self.ch.set_skill(p.SHOOTING, 15)
        self.assertAlmostEqual(self.weapon(24990, 2, {}).hit_cap, .995 * .95)

    def test_all_m249_blueprints_inherit_geometry_without_losing_legacy_advantages(self):
        count = 0
        for type_id, (_root, name) in items.catalogue().items():
            if (not name.startswith('machine_gun_1_lvl_17') or items.premium(type_id)
                    or items.root_of(type_id) != items.FIRE_ARM):
                continue
            actual = items.params_of(type_id)
            if actual['weapon_type'] != items.MACHINEGUN:
                continue
            mod = craft.mod_of(type_id)
            expected = copy.deepcopy(items.params_of(mod[0] if mod else type_id))
            if mod:
                craft._apply(expected, mod[1])
            # Native stronger range/precision variants can exceed the normal
            # blueprint effect. They must never regress below that effect.
            for mode, shots in enumerate(actual['fire_mods']):
                if not shots:
                    continue
                with self.subTest(type_id=type_id, mode=mode):
                    self.assertGreaterEqual(actual['max_range'][mode], expected['max_range'][mode])
                    self.assertLessEqual(actual['target_size'][mode] / actual['max_range'][mode],
                                         expected['target_size'][mode] / expected['max_range'][mode] + 1e-8)
                    self.assertLessEqual(actual['opt_range'][mode], expected['opt_range'][mode])
                    self.assertGreaterEqual(actual['end_opt_range'][mode], expected['end_opt_range'][mode])
            count += 1
        self.assertEqual(count, 24)

    def test_m249_and_pkm_keep_the_original_aim_times_and_ap_costs(self):
        for type_id, times, costs in ((25022, [800, 800, 1000], [25, 32, 39]),
                                      (25023, [800, 800, 1000], [25, 32, 39]),
                                      (7051, [800, 800, 1200], [25, 30, 40]),
                                      (7052, [800, 800, 1000], [25, 32, 39])):
            with self.subTest(type_id=type_id):
                si = items.params_of(type_id)
                self.assertEqual(si['fire_times'], times)
                self.assertEqual(si['fire_costs'], costs)

    def test_rpd_and_m249_blueprints_apply_original_damage_bonus_once(self):
        bases = {24989, 24990, 25022, 25023}
        checked = 0
        for source, (root, _name) in items.catalogue().items():
            if root != items.FIRE_ARM:
                continue
            mod = craft.mod_of(source)
            base, effect = mod if mod else (source, None)
            if base not in bases or items.acquisition_blocked(source):
                continue
            archived = items.wiki()[base]
            current = items.params_of(source)
            factor = 1.1 if effect in ('damage', 'damage_clipsize') else 1
            for field in ('h_damage_min', 'h_damage_max', 'st_damage_min', 'st_damage_max'):
                expected = [int(value * factor + .5) if value else 0 for value in archived[field]]
                with self.subTest(source=source, effect=effect, field=field):
                    self.assertEqual(current[field], expected)
            checked += 1
        self.assertGreaterEqual(checked, 40)

    def test_smuggled_machineguns_keep_original_tables_except_the_reviewed_pkm17(self):
        fixtures = {7051: ([24, 24, 18], [72, 60, 90]),
                    7052: ([28, 31, 36], [78, 81, 99]),
                    7082: ([36, 30, 30], [132, 126, 138]),
                    7053: ([46, 42, 54], [118, 114, 102]),
                    7054: ([78, 66, 60], [138, 114, 108])}
        for type_id, (minimum, maximum) in fixtures.items():
            with self.subTest(type_id=type_id):
                si = items.params_of(type_id)
                self.assertEqual(si['h_damage_min'], minimum)
                self.assertEqual(si['h_damage_max'], maximum)

    def test_pkm17_midpoint_damage_and_geometry_preserve_the_five_percent_ladder(self):
        base = items.params_of(25023)
        fn = items.params_of(25026)
        pkm = items.params_of(7052)
        for field in ('h_damage_min', 'h_damage_max'):
            for lower, middle, higher in zip(base[field], pkm[field], fn[field]):
                self.assertEqual(middle, (lower + higher + 1) // 2)
                self.assertLess(lower, middle)
                self.assertLess(middle, higher)
                self.assertLessEqual(higher, middle * 1.05)
        # Cone size is proportional to maximum range. Equal close-range
        # accuracy avoids multiplying a damage reduction by another hit penalty.
        for mode in range(3):
            fn_weapon = self.weapon(25026, mode, {})
            pkm_weapon = self.weapon(7052, mode, {})
            self.assertAlmostEqual(fn_weapon.cone, pkm_weapon.cone, delta=.00001)
            self.assertEqual(fn_weapon.hit_cap, pkm_weapon.hit_cap)
        self.assertEqual(pkm['max_range'], [33, 25, 26])
        self.assertEqual(pkm['end_opt_range'], [24, 19, 17])
        self.assertAlmostEqual(pkm['target_size'][2] / 26, 1.17581 / 22)
        self.assertEqual(pkm['fire_mods'], fn['fire_mods'])
        self.assertEqual(pkm['fire_times'], fn['fire_times'])
        self.assertEqual(pkm['fire_costs'], fn['fire_costs'])

    def test_pkm17_private_range_keeps_its_frozen_damage(self):
        from training.balance import before_release
        ordinary = items.params_of(7052)
        private = before_release(7052, dict(ordinary))
        self.assertEqual(private['h_damage_min'], [29, 32, 37])
        self.assertEqual(private['h_damage_max'], [81, 84, 103])
        self.assertEqual(ordinary['h_damage_min'], [28, 31, 36])
        self.assertEqual(private['max_range'], [33, 25, 22])
        self.assertEqual(private['end_opt_range'], [24, 19, 15])

    def test_gold_ammo_changes_final_damage_without_changing_bounds_or_crit(self):
        for type_id in (25566, 25943, 25201, 25803, 24990, 26177):
            si = items.params_of(type_id)
            for mode, shots in enumerate(si['fire_mods']):
                if not shots:
                    continue
                original = self.weapon(type_id, mode, dict(dam_mod=1, st_mod=1))
                explosive = self.weapon(type_id, mode, dict(cost=0, g_cost=2, dam_mod=1.3, st_mod=1.3))
                for field in original._fields:
                    if field not in ('hp_multiplier', 'sp_multiplier'):
                        self.assertEqual(getattr(explosive, field), getattr(original, field), field)
                for critical in (False, True):
                    for stamina in (0, 1000):
                        hp, sp = balance.split(self.shooter, self.target, original.dmax,
                            original.piercing, critical, stamina, original.sdmax, ordinary=True)
                        self.assertEqual(combat.ammunition_damage(explosive, hp, sp, stamina),
                                         (int(hp*13//10), min(stamina, int(sp*13//10))))
                self.assertEqual(combat.ammunition_damage(explosive, 0, 10, 5), (0, 5))

    def test_preparation_strips_gold_modifiers_once_and_keeps_ordinary_ammo(self):
        weapon = combat.Weapon(3, 100, 200, 1, 5, 20, 1, .1, 20, p.SHOOTING, 7)
        ammo = dict(cost=0, g_cost=2, dam_mod=1.3, st_mod=.8, acc_mod=.8, range_mod=1.1)
        prepared, stripped = combat.prepare_ammunition(weapon, ammo)
        self.assertEqual(combat.prepare_ammunition(prepared, stripped), (prepared, stripped))
        self.assertEqual((prepared.hp_multiplier, prepared.sp_multiplier), (1.3, .8))
        self.assertEqual((ammo['dam_mod'], ammo['st_mod']), (1.3, .8))
        self.assertEqual((stripped['acc_mod'], stripped['range_mod']), (.8, 1.1))
        ordinary = dict(ammo, cost=10, g_cost=0)
        self.assertEqual(combat.prepare_ammunition(weapon, ordinary), (weapon, ordinary))

    def test_range_can_still_disable_ammo_bonuses_explicitly(self):
        from training.arena import TrainingFighter
        from training.rules import Rules
        weapon = combat.Weapon(1, 100, 200, 1, 5, 20, 1, .1, 20, p.SHOOTING, 7)
        ammo = dict(cost=0, g_cost=2, dam_mod=1.3, st_mod=1.3)
        for enabled in (False, True):
            actor = NS(sess=NS(ground=NS(rules=Rules(ammo_modifiers=enabled, combat_v2=False))))
            result = TrainingFighter.prepare_weapon(actor, weapon, ammo)
            self.assertEqual((result.dmin, result.dmax, result.crit), (100, 200, 20))
            self.assertEqual(result.hp_multiplier, 1.3 if enabled else 1)

    def test_post_ammo_fields_are_validated_before_accepting_an_attack(self):
        weapon = combat.Weapon(1, 100, 100, 1, 5, 20, 1, .1, 20, p.SHOOTING, 7)
        for field in ('hp_multiplier', 'sp_multiplier'):
            for value in (-1, float('inf'), float('nan'), True, None, '1.3'):
                with self.subTest(field=field, value=value):
                    bad = weapon._replace(**{field: value})
                    with self.assertRaises(ValueError):
                        combat.checked_weapon(weapon, bad)
                    with self.assertRaises(ValueError):
                        combat.checked_weapon(bad, bad)


if __name__ == '__main__':
    run_cases(MachinegunBalance)
