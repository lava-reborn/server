"""Caravan reward totals through native damage-time and death-settlement XP."""
import copy
import os
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import caravan_cargo
import caravans
import combat
import mobs
import progression as p
from test_combat_xp_cap import CombatXpCap
from testkit import run_cases


class CaravanExperience(unittest.TestCase):
    def setUp(self):
        calendar = patch.object(p, 'combat_calendar_multiplier', return_value=1)
        calendar.start()
        self.addCleanup(calendar.stop)
        self.fixture = CombatXpCap()

    def fighter(self, level, premium=0, char_id=1):
        f, ch, spec = self.fixture.fighter(level, premium)
        f.sess.char_id, f.sess.combat, f.sess.closed = char_id, f, False
        return f, ch, spec

    def target(self, type_id):
        return NS(type_id=type_id, level=mobs.stats(type_id).level,
                  stats=mobs.stats(type_id), xp_ledger={}, alive=True)

    def settle(self, mob, *fighters):
        return combat.RoomCombat.settle_xp(NS(room=NS(players=[f.sess for f in fighters])), mob)

    def total(self, ch, spec):
        return self.fixture.spec_total(ch, spec) + ch.xp_carry.get(('spec', spec), 0)

    def test_native_camels_and_chiefs_pay_three_ordinary_kills_at_every_skill_level(self):
        for type_id in sorted(caravan_cargo.BONUS_XP_TYPES):
            target = self.target(type_id)
            self.assertEqual(target.stats.xp_mult, 1)
            self.assertEqual(target.stats.kill_xp_multiplier, 3)
            for level in range(21):
                f, _ch, _spec = self.fighter(level)
                for share in (.125, .5, 1):
                    with self.subTest(type_id=type_id, skill=level, share=share):
                        expected = 3 * p.combat_mob_xp(target.level, level, share)
                        self.assertAlmostEqual(f.xp_reward(p.SHOOTING, share, target), expected)

    def test_guards_animals_and_bosses_keep_native_multipliers_at_the_cap(self):
        guards = {t for _c, group, _b in caravans.KINDS.values() for t in group}
        animal = next(int(t) for t, info in mobs.TYPES.items()
                      if info.get('role') == 'animal' and int(t) not in caravan_cargo.BONUS_XP_TYPES)
        for type_id in sorted(guards | {animal, 98}):
            target = self.target(type_id)
            self.assertEqual(target.stats.kill_xp_multiplier, 1)
            f, _ch, _spec = self.fighter(target.level)
            self.assertAlmostEqual(f.xp_reward(p.SHOOTING, 1, target),
                p.combat_mob_xp(target.level, target.level, xp_mult=target.stats.xp_mult))
        ordinary_boss = NS(level=20, stats=NS(role='boss', xp_mult=3))
        for level in (17, 18):
            f, _ch, _spec = self.fighter(level)
            self.assertAlmostEqual(f.xp_reward(p.SHOOTING, 1, ordinary_boss), 2524 * 3)

    def test_two_players_share_one_reward_and_second_settlement_cannot_repeat_it(self):
        for type_id in (1949, 1944):
            level = min(mobs.stats(type_id).level, p.COMBAT_SKILL_CAP)
            first, a, spec_a = self.fighter(level, char_id=1)
            second, b, spec_b = self.fighter(level, char_id=2)
            target = self.target(type_id)
            first.award_xp(p.SHOOTING, spec_a, 75, target)
            second.award_xp(p.SHOOTING, spec_b, 25, target)
            self.assertEqual(self.total(a, spec_a), 0)
            self.assertEqual(self.total(b, spec_b), 0)
            self.settle(target, first, second)
            full = 3 * p.combat_mob_xp(target.level, level)
            self.assertAlmostEqual(self.total(a, spec_a), full * .75)
            self.assertAlmostEqual(self.total(b, spec_b), full * .25)
            before = copy.deepcopy((a.rows(), b.rows(), a.xp_carry, b.xp_carry))
            self.settle(target, first, second)
            self.assertEqual((a.rows(), b.rows(), a.xp_carry, b.xp_carry), before)
            if level == p.COMBAT_SKILL_CAP:
                self.assertEqual(a.skill[p.SHOOTING][1], 0)
                self.assertEqual(b.skill[p.SHOOTING][1], 0)

    def test_complete_native_caravan_totals_one_or_two_camels(self):
        for kind, (camel, guards, chief) in caravans.KINDS.items():
            for count in (1, 2):
                level = min(mobs.stats(camel).level, p.COMBAT_SKILL_CAP)
                fighter, ch, spec = self.fighter(level)
                types = [camel, *guards] * count + [chief]
                expected = sum(p.combat_mob_xp(mobs.stats(t).level, level)
                    * (3 if t in caravan_cargo.BONUS_XP_TYPES else 1) for t in types)
                for t in types:
                    target = self.target(t)
                    fighter.award_xp(p.SHOOTING, spec, 100, target)
                    self.settle(target, fighter)
                with self.subTest(kind=kind, camels=count):
                    self.assertAlmostEqual(self.total(ch, spec), expected)

    def test_premium_and_weekend_apply_once_to_the_caravan_reward(self):
        for type_id in (1949, 1944):
            target = self.target(type_id)
            level = min(target.level, p.COMBAT_SKILL_CAP)
            for premium, bonus in p.PREMIUM_XP_BONUS.items():
                f, _ch, _spec = self.fighter(level, premium=premium)
                with patch.object(p, 'combat_calendar_multiplier', return_value=1.5):
                    self.assertAlmostEqual(f.xp_reward(p.SHOOTING, 1, target),
                        3 * p.combat_mob_xp(target.level, level) * (1.5 + bonus))


if __name__ == '__main__':
    run_cases(CaravanExperience)
