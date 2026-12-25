"""Native PvP crit routing, permanent investment, buff grades and XP relief."""
import copy
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import battle_balance as balance
import combat
import effects
import items
import progression as p
import sets
from testkit import run_cases


def character():
    ch = p.Character()
    ch.set_skill(p.SHOOTING, 17)
    ch.set_skill(p.MELEE, 17)
    for spec in range(2, 8):
        ch.set_spec(spec, 3)
    ch.set_gear(sets.zero())
    return ch


class PvPCriticalBalance(unittest.TestCase):
    def test_vaccine_direct_points(self):
        def player():
            ch = character()
            return NS(is_player=True, character=lambda: ch, crit_evade_ranged=lambda: 40,
                      sess=NS(effects=NS(active={}, clock=lambda: 1)))
        a, b = player(), player()
        weapon = NS(base_crit=40, crit=40)
        def chance(optimal=True):
            return balance.ranged_critical_chance(a, b, weapon, optimal, ordinary=True)
        base = chance()
        a.sess.effects.active['barmaley_vaccine'] = NS(deadline=601)
        self.assertAlmostEqual(chance(), base + 25)
        self.assertEqual(chance(False), 0)
        self.assertEqual(balance.critical_chance(a, NS(is_player=False), 40), 65)
        with patch.object(combat, 'roll_fractional') as roll:
            balance.melee_critical(a, b, 0, ordinary=True)
            boosted = roll.call_args.args[0]
            b.sess.effects.active['barmaley_vaccine'] = NS(deadline=601)
            balance.melee_critical(a, b, 0, ordinary=True)
            self.assertAlmostEqual(boosted - roll.call_args.args[0], 25)
        self.assertAlmostEqual(chance(), base)
        a.sess.effects.active.clear()
        self.assertEqual(chance(), 3)
        weapon.base_crit = weapon.crit = 80
        self.assertAlmostEqual(chance(), balance.pvp_critical_chance(80, 40) - 25)
        b.sess.effects.active['barmaley_vaccine'].deadline = 1
        self.assertAlmostEqual(chance(), balance.pvp_critical_chance(80, 40))

    def test_floor_ceiling_and_non_optimal_distance(self):
        for cp in (0, 5, 20, 100, 10000):
            for ce in (0, 5, 20, 100, 10000):
                for attack, defence in ((0, 0), (30, 0), (0, 30), (10000, 10000)):
                    chance = balance.pvp_critical_chance(cp, ce, attack, defence)
                    self.assertGreaterEqual(chance, 3)
                    self.assertLessEqual(chance, 90)
                    self.assertEqual(balance.pvp_critical_chance(cp, ce, attack, defence, False), 0)

    def test_contest_calibration_and_defence_can_counter_large_attack_ratings(self):
        self.assertAlmostEqual(balance.pvp_critical_chance(40, 40), 25)
        self.assertAlmostEqual(balance.pvp_critical_chance(60, 40), 36.5041222428)
        self.assertAlmostEqual(balance.pvp_critical_chance(40, 60), 18.0788111952)
        self.assertLess(balance.pvp_critical_chance(100, 300),
                        balance.pvp_critical_chance(100, 0) / 2)
        self.assertEqual(balance.pvp_critical_chance(10000, 0), 90)
        self.assertEqual(balance.pvp_critical_chance(10000, 0, optimal=False), 0)
        self.assertEqual(balance.pvp_critical_chance(0, 10000), 3)

    def test_weak_attack_does_not_receive_a_free_25_percent_chance(self):
        self.assertEqual(balance.pvp_critical_chance(0, 0), 3)
        # Native level-one pistol ratings before gear/specialisation growth.
        self.assertAlmostEqual(balance.pvp_critical_chance(15.25, 5.5), 19.0270927853)
        self.assertLess(balance.pvp_critical_chance(5, 5), balance.pvp_critical_chance(40, 40))
        for rating in (0, 5, 40, 100, 1000):
            self.assertAlmostEqual(balance.pvp_critical_chance(rating, rating, 30, 4),
                                   balance.pvp_critical_chance(rating + 15, rating + 60/17))

    def test_moderate_temporary_ratings(self):
        chance = balance.pvp_critical_chance
        for bonus, effective in ((10, 7.5), (20, 12), (30, 15), (50, 18.75)):
            self.assertAlmostEqual(chance(40, 40, bonus), chance(40 + effective, 40))
            self.assertAlmostEqual(chance(40, 40, 0, bonus), chance(40, 40 + effective))

    def test_fractional_percent_roll_preserves_sub_percent_improvements(self):
        for draw, chance, expected in ((.25, 25, False), (.25, 25.01, True),
                                       (0, 0, False), (.999999, 100, True)):
            rng = NS(random=lambda: draw)
            self.assertEqual(combat.roll_fractional(chance, rng), expected)
        with patch.object(combat.RNG, 'random', return_value=.2501):
            self.assertFalse(combat.roll_fractional(balance.pvp_critical_chance(40, 40)))
            self.assertTrue(combat.roll_fractional(balance.pvp_critical_chance(40.1, 40)))

    def test_extra_permanent_ratings_and_ordinary_pills_still_help_high_rating_builds(self):
        for cp, ce in ((10, 10), (40, 40), (100, 100), (300, 300), (1000, 1000)):
            chance = balance.pvp_critical_chance(cp, ce)
            self.assertGreater(balance.pvp_critical_chance(cp + 1, ce), chance)
            self.assertLess(balance.pvp_critical_chance(cp, ce + 1), chance)
            self.assertGreater(balance.pvp_critical_chance(cp, ce, 4), chance)
            self.assertLess(balance.pvp_critical_chance(cp, ce, 0, 4), chance)

    def test_top_alpha_and_omega_each_have_a_measurable_effect_on_high_level_ratings(self):
        chance = balance.pvp_critical_chance(100, 80)
        alpha = balance.pvp_critical_chance(100, 80, 30)
        omega = balance.pvp_critical_chance(100, 80, 0, 30)
        self.assertGreater(alpha - chance, 1)
        self.assertGreater(chance - omega, 1)
        self.assertGreater(balance.pvp_critical_chance(100, 80, 4), chance)
        self.assertLess(balance.pvp_critical_chance(100, 80, 0, 4), chance)
        self.assertAlmostEqual(alpha, balance.pvp_critical_chance(115, 80))
        self.assertAlmostEqual(omega, balance.pvp_critical_chance(100, 95))

    def test_permanent_growth_has_full_weight_and_temporary_power_tapers(self):
        base = balance.pvp_critical_chance(100, 80)
        trained = balance.pvp_critical_chance(130, 80)
        pill = balance.pvp_critical_chance(100, 80, 30)
        strongest = balance.pvp_critical_chance(100, 80, 100000)
        self.assertGreater(trained, base)
        self.assertGreater(pill, base)
        self.assertLess(pill - base, trained - base)
        self.assertLess(strongest, trained)
        self.assertLess(balance.pvp_critical_chance(100, 90), base)
        self.assertLess(balance.pvp_critical_chance(100, 80, 0, 30), base)

    def test_permanent_ratings_never_hurt_even_near_the_probability_bounds(self):
        for temporary_cp, temporary_ce in ((0,0),(30,0),(0,30),(30,30)):
            for opponent in (0,20,100,1000):
                values = [balance.pvp_critical_chance(cp,opponent,temporary_cp,temporary_ce)
                          for cp in range(0,2001,5)]
                self.assertTrue(all(a <= b for a,b in zip(values,values[1:])))
                values = [balance.pvp_critical_chance(opponent,ce,temporary_cp,temporary_ce)
                          for ce in range(0,2001,5)]
                self.assertTrue(all(a >= b for a,b in zip(values,values[1:])))

    def test_invalid_permanent_crit_snapshot_is_rejected_before_attack_acceptance(self):
        weapon = combat.Weapon(1,10,20,1,10,20,1,1,10,p.SHOOTING,2)
        for bad in (True,float('nan'),float('inf'),-1,11):
            with self.assertRaises(ValueError):
                combat.checked_weapon(weapon,weapon._replace(base_crit=bad))

    def test_all_ordinary_alpha_and_omega_grades_keep_distinct_benefits(self):
        for key, grades in (('cp', ((4181, 3116, 3118, 4182), (3115, 3117, 3119, 4183))),
                            ('ce', ((3208, 3210, 3212, 4184), (3209, 3211, 3213, 4185)))):
            for ids in grades:
                values = [effects.definition(i)['bonuses'][key] for i in ids]
                chances = [balance.pvp_critical_chance(100, 80, v if key == 'cp' else 0,
                           v if key == 'ce' else 0) for v in values]
                for first, second in zip(chances, chances[1:]):
                    self.assertGreater(second if key == 'cp' else first,
                                       first if key == 'cp' else second)

    def test_temporary_crit_removes_every_attribute_and_flat_rating_once(self):
        ch = character()
        ch.effects = effects.zero()
        ch.effects['attribs'] = [3, 3, 0, 2, 3]
        ch.effects['cp'], ch.effects['ce'] = 30, 30
        for kind in (items.PISTOL, items.SHOTGUN, items.ASSAULT, items.RIFLE, items.MACHINEGUN, items.SMG, p.OTHER_FIREARM):
            permanent = copy.deepcopy(ch)
            permanent.effects = effects.zero()
            permanent.set_gear(sets.zero())
            ch.set_gear(sets.zero())
            full = p.crit_chance(ch, kind)
            base = p.crit_chance(permanent, kind)
            extra = p.temporary_crit(ch, kind)
            self.assertEqual(tuple(a-b for a,b in zip(full,base)), extra)

    def test_native_weapon_snapshots_permanent_crit_and_preserves_shot_after_buff_expiry(self):
        ch = character()
        base = p.crit_chance(ch, items.PISTOL)[0]
        ch.effects = effects.zero()
        ch.effects['cp'] = 30
        ch.effects['attribs'][p.AGILITY] = 3
        ch.set_gear(sets.zero())
        cp = p.crit_chance(ch, items.PISTOL)[0]
        raw = combat.Weapon(1, 10, 20, 1, 10, 20, 1, 1, cp, p.SHOOTING, 2)
        weapon = balance.weapon(raw, ch, dict(type_id=25637, cur_mode=0), {})
        self.assertEqual(weapon.base_crit, base)
        target_ch = character()
        target = NS(is_player=True, character=lambda: target_ch,
                    crit_evade_ranged=lambda: p.crit_chance(target_ch, items.PISTOL)[1])
        shooter = NS(is_player=True, character=lambda: ch)
        with patch.object(combat, 'roll_fractional', side_effect=lambda chance: chance), \
                patch.object(combat, 'roll', side_effect=lambda chance: chance):
            before = balance.ranged_critical(shooter, target, weapon, True, ordinary=True)
            ch.effects = effects.zero()
            ch.set_gear(sets.zero())
            after = balance.ranged_critical(shooter, target, weapon, True, ordinary=True)
            self.assertEqual(after, before)
            self.assertEqual(balance.ranged_critical(shooter, target, weapon, False, ordinary=True), 0)
            legacy = balance.ranged_critical(shooter, target, weapon, True)
            self.assertEqual(legacy, max(0, min(100, cp - target.crit_evade_ranged())))

    def test_analytic_ranged_probability_is_exactly_the_live_roll_probability(self):
        ch, victim = character(), character()
        victim.effects = effects.zero()
        victim.effects['ce'] = 30
        victim.set_gear(sets.zero())
        shooter = NS(is_player=True, character=lambda: ch)
        target = NS(is_player=True, character=lambda: victim,
                    crit_evade_ranged=lambda: p.crit_chance(victim, items.MACHINEGUN)[1])
        raw = combat.Weapon(1, 10, 20, 1, 10, 20, 1, 1,
                            p.crit_chance(ch, items.MACHINEGUN)[0], p.SHOOTING, 6)
        weapon = balance.weapon(raw, ch, dict(type_id=25026, cur_mode=0), {})
        for ordinary, optimal in ((True, True), (True, False), (False, True)):
            chance = balance.ranged_critical_chance(shooter, target, weapon, optimal, ordinary=ordinary)
            method = 'roll_fractional' if ordinary else 'roll'
            other = 'roll' if ordinary else 'roll_fractional'
            with patch.object(combat, method, return_value=True) as roll, \
                    patch.object(combat, other) as untouched:
                if not optimal:
                    self.assertEqual(chance, 0)
                    self.assertFalse(balance.ranged_critical(shooter, target, weapon, optimal, ordinary=ordinary))
                    roll.assert_not_called()
                    untouched.assert_not_called()
                    continue
                self.assertTrue(balance.ranged_critical(shooter, target, weapon, optimal, ordinary=ordinary))
                roll.assert_called_once_with(chance)
                untouched.assert_not_called()
        with patch.object(combat, 'roll') as roll:
            self.assertFalse(balance.ranged_critical(shooter, target, weapon, False))
            roll.assert_not_called()  # preserve the private range's RNG sequence

    def test_native_melee_uses_the_same_curve_without_changing_private_rules(self):
        ch, victim = character(), character()
        a = NS(is_player=True, character=lambda: ch)
        b = NS(is_player=True, character=lambda: victim)
        raw = combat.melee_crit(ch, 1) - combat.melee_crit_evade(victim)
        with patch.object(combat, 'roll_fractional', side_effect=lambda chance: chance), \
                patch.object(combat, 'roll', side_effect=lambda chance: chance):
            current = balance.melee_critical(a, b, raw, ordinary=True)
            self.assertEqual(current, balance.pvp_critical_chance(combat.melee_crit(ch,1),
                                                               combat.melee_crit_evade(victim)))
            self.assertEqual(balance.melee_critical(a, b, raw), max(0, min(100, raw)))

    def test_temporary_intellect_uses_every_point_for_damage_and_healing(self):
        for rate in (balance.DAMAGE_PER_INTELLECT, balance.HEAL_PER_INTELLECT):
            ch = character()
            ch.effects = effects.zero()
            values = []
            for extra in (1, 3, 5):
                ch.effects['attribs'][p.INTELLECT] = extra
                boosted = balance.attribute_multiplier(ch, rate)
                self.assertAlmostEqual(boosted, 1 + rate * (ch.attr(p.INTELLECT) - balance.INTELLECT_BASE))
                values.append(boosted)
                trained = character()
                trained.attrib[p.INTELLECT] += extra
                self.assertEqual(balance.attribute_multiplier(trained, rate), boosted)
            self.assertLess(values[0], values[1])
            self.assertLess(values[1], values[2])

    def test_approved_xp_relief_preserves_start_and_all_gap_rewards(self):
        self.assertEqual(p.COMBAT_XP_BASE[:11], (20,23.75,30.0751,38.2775,50.1567,66.1157,
                         86.8385,115.2115,153.11,203.2552,252.58061816))
        for level, base in ((11, 363.0088964189), (12, 512.1589986209), (13, 712.3213673975), (14, 885.1855761029), (15, 1100.0), (16, 1589.0)):
            for gap, factor in ((-4,0),(-3,.15),(-2,.30),(-1,.70),(0,890/1100),(1,980/1100),(2,1),(3,1.1),(4,1.2)):
                self.assertAlmostEqual(p.combat_mob_xp(level+gap,level),base*factor)
                self.assertAlmostEqual(p.combat_mob_xp(level+gap,level,.25),base*factor/4)
        self.assertTrue(all(a < b for a,b in zip(p.COMBAT_XP_BASE[:16],p.COMBAT_XP_BASE[1:17])))


if __name__ == '__main__':
    run_cases(PvPCriticalBalance)
