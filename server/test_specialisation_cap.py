"""Specialisation V freezes new XP without deleting saved progress or gear bonuses."""
import copy
import os
import unittest
from types import SimpleNamespace as NS

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import accounts
import combat
import progression as p
from testkit import run_cases


class SpecialisationCap(unittest.TestCase):
    EMPTY = {'skills': set(), 'specs': set(), 'attribs': set()}

    def test_all_maxed_specialisations_reject_new_action_quest_and_raw_xp(self):
        for index in range(p.SPECS):
            for level in (5, 6):
                for existing_xp in (0, 123, 40960000, 50000000):
                    with self.subTest(index=index, level=level, xp=existing_xp):
                        ch = p.Character()
                        ch.spec[index] = [level, existing_xp, p.spec_xp_max(level)]
                        ch.xp_carry[('spec', index)] = .75
                        before = copy.deepcopy((ch.spec, ch.attrib, ch.xp_carry))
                        for premium in (0, 1, 2):
                            ch.premium = premium
                            self.assertEqual(ch.gain_spec_xp(index, 100000000), self.EMPTY)
                            self.assertEqual(ch.gain_spec_xp(index, 100000000, premium=False), self.EMPTY)
                            self.assertEqual(ch.add_spec_xp(index, 100000000), self.EMPTY)
                            self.assertEqual(ch.carry_spec_xp(index, .9), 0)
                        self.assertEqual((ch.spec, ch.attrib, ch.xp_carry), before)

    def test_crossing_v_only_consumes_the_needed_xp_for_every_specialisation(self):
        for index in range(p.SPECS):
            for award in (1, 2, 100000000):
                with self.subTest(index=index, award=award):
                    ch = p.Character()
                    ch.set_skill(p.SHOOTING, 17)
                    ch.set_spec(index, 4)
                    ch.spec[index][1] = p.spec_xp_max(4) - 1
                    changed = ch.gain_spec_xp(index, award, premium=False)
                    self.assertEqual(ch.spec[index], [5, 0, p.spec_xp_max(5)])
                    self.assertEqual(changed['specs'], {index})
                    attr = p.SPEC_ATTRIB[index]
                    if attr is not None:
                        self.assertEqual(ch.attrib[attr], p.START_ATTRIB + 5)
                    self.assertEqual(ch.gain_spec_xp(index, 1), self.EMPTY)

    def test_huge_single_award_from_zero_stops_at_v(self):
        ch = p.Character()
        ch.set_spec(2, 0)
        ch.add_spec_xp(2, 10**12)
        self.assertEqual(ch.spec[2], [5, 0, p.spec_xp_max(5)])
        frame = ch.rp_info(specs={2})
        self.assertEqual(frame['a_specs'], [5])
        self.assertEqual(frame['xp_specs'], [0])
        self.assertGreater(frame['xp_max_specs'][0], 0)

    def test_skill_keeps_its_existing_share_when_specialisation_is_full(self):
        for spec_on_top, expected in ((False, 50), (True, 100)):
            ch = p.Character()
            ch.set_skill(p.SHOOTING, 1)
            ch.set_spec(2, 5)
            ch.spec[2][1] = 12345678
            changed = ch.gain_xp(p.SHOOTING, 100, spec_idx=2,
                                 spec_on_top=spec_on_top, premium=False)
            self.assertEqual(ch.spec[2][1], 12345678)
            self.assertEqual(changed['specs'], set())
            self.assertEqual(ch.skill[p.SHOOTING], [1, expected, p.skill_xp_max(1)])

    def test_gear_bonus_above_v_does_not_stop_learning_base_iv(self):
        ch = p.Character()
        ch.set_skill(p.SHOOTING, 1)
        ch.set_spec(2, 4)
        ch.bonus_specs[2] = 2
        self.assertEqual(ch.spec_level(2), 6)
        ch.gain_spec_xp(2, 100, premium=False)
        self.assertEqual(ch.spec[2][:2], [4, 100])
        ch.gain_spec_xp(2, p.spec_xp_max(4), premium=False)
        self.assertEqual(ch.spec[2][:2], [5, 0])
        self.assertEqual(ch.spec_level(2), 7)
        self.assertEqual(ch.gain_spec_xp(2, 100), self.EMPTY)
        self.assertEqual(ch.spec_level(2), 7)

    def test_lower_levels_keep_fractional_xp_and_unlearned_specs_do_not_learn(self):
        ch = p.Character()
        ch.set_skill(p.SHOOTING, 1)
        self.assertEqual(ch.gain_spec_xp(2, 100000000), self.EMPTY)
        self.assertEqual(ch.spec[2][0], -1)
        ch.set_spec(2, 4)
        self.assertEqual([ch.carry_spec_xp(2, .5) for _ in range(2)], [0, 1])
        ch.gain_spec_xp(2, 100, premium=False)
        self.assertEqual(ch.spec[2][:2], [4, 100])

    def test_negative_admin_adjustments_still_work_below_the_cap(self):
        ch = p.Character()
        ch.set_spec(2, 5)
        ch.add_spec_xp(2, -1)
        self.assertEqual(ch.spec[2][:2], [4, p.spec_xp_max(4) - 1])
        ch.add_spec_xp(2, 1)
        self.assertEqual(ch.spec[2][:2], [5, 0])

    def test_saved_v_and_legacy_vi_and_their_existing_xp_survive_reload_unchanged(self):
        store = accounts.Store(':memory:')
        self.addCleanup(store.close)
        account, error = store.register('spec-freeze', 'secret')
        self.assertIsNone(error)
        char_id, _ = store.create_character(account, 'SpecFreeze', 0, '45676')
        ch = p.Character.load(store, char_id)
        for index, level in ((2, 5), (3, 6)):
            ch.spec[index] = [level, 50000000, p.spec_xp_max(level)]
        ch.save(store)
        rows = store.load_stats(char_id)
        before = copy.deepcopy((ch.spec, ch.attrib))
        for _ in range(2):
            ch = p.Character.load(store, char_id)
            self.assertEqual((ch.spec, ch.attrib), before)
            for index in (2, 3):
                self.assertEqual(ch.gain_spec_xp(index, 100000000), self.EMPTY)
            ch.save(store)
        self.assertEqual(store.load_stats(char_id), rows)

    def test_actual_combat_settlement_at_full_skill_and_spec_sends_no_xp_update(self):
        ch = p.Character()
        ch.set_skill(p.SHOOTING, p.COMBAT_SKILL_CAP)
        ch.set_spec(2, 5)
        ch.spec[2][1] = 45000000
        ch.xp_carry[('spec', 2)] = .9
        before = copy.deepcopy((ch.spec, ch.attrib, ch.skill, ch.xp_carry))
        fighter = combat.Fighter.__new__(combat.Fighter)
        fighter.sess = NS(character=lambda: ch)
        fighter.stats_changed = lambda changed: self.fail('No XP should be reported at cap')
        target = NS(stats=NS(role='mob'))
        for _ in range(20):
            fighter.credit_xp(p.SHOOTING, 2, 1, target, reward=1000000.9)
        self.assertEqual((ch.spec, ch.attrib, ch.skill, ch.xp_carry), before)


if __name__ == '__main__':
    run_cases(SpecialisationCap)
