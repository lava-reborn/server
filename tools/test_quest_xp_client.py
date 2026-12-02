"""Execute quest XP AVM1: full level-up deltas once, native combat delegation."""
import sys
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parent),
               str(Path(__file__).resolve().parents[1] / 'server')]
import widescreen as w
from avm_test import Arr, Function
from quest_xp_client import patches
from testkit import run_cases


class QuestXPClient(unittest.TestCase):
    def setUp(self):
        self.globals = {}
        self.env = dict(_global=self.globals, lol=dict(core=dict(player=dict(
            PersAttributes=dict(INCREASE_SKILL='skill', INCREASE_SPEC='spec')))))
        # Compile and assemble the real SOURCE. Unsupported compiler syntax
        # must fail this suite before a client build reaches the same code.
        self.methods = {name: Function(params, body.assemble(), self.env)
                        for _path, name, _keep, params, body in patches(w.Asm, w.UNDEF)['wraps']}
        self.raw_events, self.native_callbacks = [], []
        self.messages, self.war_queue = [], []
        self.native_info_calls, self.native_info_flags = [], []
        self.bonus_calls, self.war_calls = [], []
        self.native_bonus = Arr([75, 25])
        self.updates = {}
        self.attrs = dict(skillNumber=0, specNumber=0,
                          __questXPInfoOrig=self.native_info,
                          __questXPSkillOrig=self.native_callback,
                          __questXPSpecOrig=self.native_callback,
                          dispatchEvent=self.dispatch)
        self.service = dict(__questXPBonusOrig=self.native_split,
                            __questXPWarStateOrig=self.native_war)

    def native_split(self, value):
        self.bonus_calls.append(value)
        return self.native_bonus

    def native_war(self):
        self.war_calls.append(True)
        return True

    def native_callback(self, event):
        self.native_callbacks.append(event)
        parts = self.methods['getRealAndBonus'].invoke(self.service, [event['value']])
        self.assertIsInstance(parts, Arr)
        message = (event['type'], event['id'], parts[0], parts[1])
        queue = self.methods['warState'].invoke(self.service, [])
        (self.war_queue if queue else self.messages).append(message)

    def dispatch(self, event):
        self.raw_events.append(event)
        method = 'increase_skill_func' if event['type'] == 'skill' else 'increase_spec_func'
        self.methods[method].invoke(self.attrs, [event])

    def native_info(self, obj):
        self.native_info_calls.append(obj)
        self.native_info_flags.append((self.globals.get('__questXPPlain'),
                                       self.globals.get('__questXPHold')))
        # Minimal native-setter fixture: install received card values and fire
        # its remainder-only event. Delta reconstruction stays entirely in AVM1.
        for field, update in self.updates.items():
            current = self.attrs[field]
            kind = 'skill' if field.startswith('skill') else 'spec'
            xp = 'xp_skills' if kind == 'skill' else 'xp_specs'
            before = current.get(xp)
            current.update(update)
            if before is not None and current[xp] > before:
                self.dispatch(dict(type=kind, id=int(field[5:] if kind == 'skill' else field[4:]),
                                   value=current[xp] - before))

    def card(self, kind, level, xp, maximum):
        field = kind + '0'
        suffix = 'skills' if kind == 'skill' else 'specs'
        self.attrs[field] = dict(value=level, **{'xp_' + suffix: xp,
                                                'xp_max_' + suffix: maximum})
        self.attrs[kind + 'Number'] = 1

    def info(self, updates, quest=True):
        self.updates = updates
        obj = dict(param=dict(quest_xp=1) if quest else {})
        self.methods['rp_info'].invoke(self.attrs, [obj])
        self.assertIs(self.native_info_calls[-1], obj)

    def test_two_hundred_thousand_spec_xp_and_120000_remainder_notify_once(self):
        self.card('spec', 2, 0, 80000)
        self.info(dict(spec0=dict(value=3, xp_specs=120000, xp_max_specs=640000)))
        self.assertEqual(self.messages, [('spec', 0, 200000, 0)])
        self.assertEqual([e['value'] for e in self.raw_events], [120000, 200000])
        self.assertEqual(len(self.native_callbacks), 1)
        self.assertEqual(self.native_info_flags, [(True, True)])
        self.assertEqual((self.bonus_calls, self.war_calls, self.war_queue), ([], [], []))

    def test_multiple_skill_and_spec_levels_use_distinct_double_and_eightfold_thresholds(self):
        self.card('skill', 0, 40, 100)
        self.card('spec', 0, 200, 1250)
        self.info(dict(skill0=dict(value=3, xp_skills=20, xp_max_skills=800),
                       spec0=dict(value=3, xp_specs=500, xp_max_specs=640000)))
        # Skill: 100+200+400-40+20. Spec: 1250+10000+80000-200+500.
        self.assertEqual(self.messages, [('skill', 0, 680, 0), ('spec', 0, 91550, 0)])
        self.assertEqual(len(self.native_callbacks), 2)
        self.assertEqual(self.war_queue, [])

    def test_lower_levelup_remainder_is_reported_but_repeated_and_decreased_xp_are_silent(self):
        self.card('spec', 2, 75000, 80000)
        after = dict(spec0=dict(value=3, xp_specs=5000, xp_max_specs=640000))
        self.info(after)
        self.assertEqual(self.messages, [('spec', 0, 10000, 0)])
        self.assertEqual(len(self.raw_events), 1)
        self.info(after)
        self.info(dict(spec0=dict(value=3, xp_specs=4999, xp_max_specs=640000)))
        self.assertEqual(self.messages, [('spec', 0, 10000, 0)])
        self.assertEqual(len(self.native_callbacks), 1)

    def test_ordinary_rp_info_keeps_native_bonus_and_combat_queue(self):
        self.card('spec', 2, 0, 80000)
        self.info(dict(spec0=dict(value=2, xp_specs=100, xp_max_specs=80000)), quest=False)
        self.assertEqual(self.messages, [])
        self.assertEqual(self.war_queue, [('spec', 0, 75, 25)])
        self.assertEqual(self.bonus_calls, [100])
        self.assertEqual(self.war_calls, [True])
        self.assertEqual(len(self.raw_events), 1)
        self.assertEqual(len(self.native_callbacks), 1)
        self.assertEqual(self.native_info_flags, [(False, None)])

    def test_bonus_and_war_state_delegate_outside_quest_and_stay_plain_inside_it(self):
        result = self.methods['getRealAndBonus'].invoke(self.service, [100])
        self.assertIs(result, self.native_bonus)
        self.assertTrue(self.methods['warState'].invoke(self.service, []))
        self.globals['__questXPPlain'] = True
        self.assertEqual(self.methods['getRealAndBonus'].invoke(self.service, [200000]), Arr([200000, 0]))
        self.assertFalse(self.methods['warState'].invoke(self.service, []))
        self.assertEqual((self.bonus_calls, self.war_calls), ([100], [True]))

    def test_hold_suppresses_both_native_listeners_without_altering_event_identity(self):
        self.globals['__questXPHold'] = True
        skill = dict(type='skill', id=2, value=100)
        spec = dict(type='spec', id=8, value=100)
        for method, event in (('increase_skill_func', skill), ('increase_spec_func', spec)):
            self.methods[method].invoke(self.attrs, [event])
        self.assertEqual(self.native_callbacks, [])
        self.globals['__questXPHold'] = False
        for method, event in (('increase_skill_func', skill), ('increase_spec_func', spec)):
            self.methods[method].invoke(self.attrs, [event])
        self.assertEqual(len(self.native_callbacks), 2)
        self.assertIs(self.native_callbacks[0], skill)
        self.assertIs(self.native_callbacks[1], spec)

    def test_previous_plain_and_hold_flags_are_restored_after_quest_and_ordinary_frames(self):
        self.card('spec', 2, 0, 80000)
        self.globals.update(__questXPPlain='outer-plain', __questXPHold='outer-hold')
        self.info(dict(spec0=dict(value=2, xp_specs=50000, xp_max_specs=80000)))
        self.assertEqual(self.messages, [('spec', 0, 50000, 0)])
        self.assertEqual(self.globals, dict(__questXPPlain='outer-plain', __questXPHold='outer-hold'))
        self.info({}, quest=False)
        self.assertEqual(self.native_info_flags[-1], (False, 'outer-hold'))
        self.assertEqual(self.globals, dict(__questXPPlain='outer-plain', __questXPHold='outer-hold'))


if __name__ == '__main__':
    run_cases(QuestXPClient)
