"""Zero-AP player blades preserve native timing, damage preparation and ownership.

Real in-memory sessions/actions and assembled static frames; no sockets or Flash.
NPC and private training profiles retain their independent original costs.
"""
import copy
import unittest
from unittest.mock import patch

import action_animation
import battle_balance
import combat
import inventory
import item_templates
import items
import mobs
import progression
from test_release_battle import BattleFixes
from testkit import run_cases


class KnifeZeroAP(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.addAsyncCleanup(self.case.asyncTearDown)
        self.a, self.b, self.other = self.case.players
        for skill in self.a.char.skill:
            skill[0] = 20
        for spec in self.a.char.spec:
            spec[0] = 5
        self.b.pos = 1
        self.b.char.hp = self.b.char.stamina = 100000

    def blade(self, type_id=6241):
        return self.a.inv.create(type_id, slot=inventory.PRIMARY)

    def request(self, row, target=None):
        return dict(obj=inventory.oid_of(row) if row else '0',
                    target='1%08x' % (target or self.b).pid)

    async def test_every_ordinary_coldarm_card_is_zero_and_only_cost_differs_from_nonplayer_profile(self):
        covered = []
        for type_id, (root, name) in items.catalogue().items():
            if root != items.COLD_ARM:
                continue
            player = items.params_of(type_id)
            source = items.params_of(type_id, player_blade_cost=False)
            with self.subTest(type_id=type_id, name=name):
                self.assertEqual(items.static_info(type_id)[0], 'ss_si_coldarm')
                self.assertEqual(player['strike_cost'], 0)
                self.assertEqual({k: v for k, v in player.items() if k != 'strike_cost'},
                                 {k: v for k, v in source.items() if k != 'strike_cost'})
                self.assertEqual(items.params_of(type_id), player)
            covered.append(name)
        self.assertGreater(len(covered), 500)
        self.assertTrue(any(name.endswith('_damage_actionpoints') for name in covered))
        self.assertIn('ufo_gun_c', covered)
        self.assertIn('stv_valentine_gold_str', covered)

    async def test_zero_ap_still_waits_and_spam_duplicate_callback_and_recovery_cannot_repeat_damage(self):
        row = self.blade()
        frame = items.params_of(row['type_id'])
        self.a.combat.ap = 0
        request = self.request(row)
        with self.case.at(100), patch.object(self.a.combat, 'prepare_melee', wraps=self.a.combat.prepare_melee) as prepare:
            self.a.combat.use_fire(request)
            timer = self.a.combat.strike
            self.assertIsNotNone(timer)
            callback, args, deadline = timer._callback, timer._args, timer.when()
            self.assertAlmostEqual(deadline - 100, frame['strike_time'] / 1000)
            strength = self.a.char.attr(progression.STRENGTH)
            self.assertEqual(prepare.call_args.args[0],
                             (frame['h_damage_min'] + strength, frame['h_damage_max'] + strength))
            for i in range(1000):
                self.a.combat.use_fire(self.request(row, self.other if i % 2 else self.b))
                self.assertIs(self.a.combat.strike, timer)
                self.assertEqual(timer.when(), deadline)
        self.assertEqual(self.case.store.item(row['uniq'])['brk'], row['brk'])
        self.assertFalse(any(n in ('caHit', 'caMiss') for n, _p in self.a.writer.frames))
        timer.cancel()
        hp = self.b.char.hp
        with self.case.at(deadline), patch.object(combat, 'roll', return_value=True):
            callback(*args)
            callback(*args)
            self.a.combat.use_fire(request)
        self.assertIsNone(self.a.combat.strike)
        self.assertLess(self.b.char.hp, hp)
        self.assertEqual(self.a.combat.ap, 0)
        self.assertEqual(self.case.store.item(row['uniq'])['brk'], row['brk'] - 1)
        self.assertEqual(sum(n == 'caHit' for n, _p in self.a.writer.frames), 1)
        until = self.a.combat.recovery_until
        self.assertAlmostEqual(until - deadline, action_animation.duration_ms(self.a, frame) / 1000)
        with self.case.at(until - .001):
            self.a.combat.use_fire(request)
            self.assertIsNone(self.a.combat.strike)
        with self.case.at(until):
            self.a.combat.use_fire(request)
            self.assertIsNotNone(self.a.combat.strike)

    async def test_ordinary_gold_blueprints_emitter_and_gift_start_at_zero_ap(self):
        for type_id in (6230, 6231, 6232, 6233, 6234, items.EMITTER_KNIFE, 1069):
            with self.subTest(type_id=type_id):
                row = self.blade(type_id)
                self.a.combat.ap = 0
                with self.case.at(100):
                    self.a.combat.use_fire(self.request(row))
                self.assertIsNotNone(self.a.combat.strike)
                self.assertEqual(self.a.combat.ap, 0)
                self.assertEqual(self.case.store.item(row['uniq'])['brk'], row['brk'])
                self.a.combat.cancel_timers()
                self.case.store.update_item(row['uniq'], slot=inventory.BAG)

    async def test_broken_wrong_hand_and_failed_requirements_remain_refused_at_zero_ap(self):
        row = self.blade()
        self.a.combat.ap = 0
        for changes in (dict(brk=0), dict(slot=inventory.BAG)):
            self.case.store.update_item(row['uniq'], **changes)
            with self.case.at(100):
                self.a.combat.use_fire(self.request(row))
            self.assertIsNone(self.a.combat.strike)
            self.assertEqual(self.a.combat.ap, 0)
            self.case.store.update_item(row['uniq'], brk=row['brk'], slot=inventory.PRIMARY)
        self.a.char.spec[combat.SPEC_BLADE][0] = -1
        with self.case.at(100):
            self.a.combat.use_fire(self.request(row))
        self.assertIsNone(self.a.combat.strike)
        self.assertEqual(self.case.store.item(row['uniq'])['brk'], row['brk'])

    async def test_bare_fist_keeps_five_ap_and_refuses_zero_ap(self):
        self.a.combat.ap = 0
        with self.case.at(100):
            self.a.combat.use_fire(self.request(None))
        self.assertFalse(any(n in ('caHit', 'caMiss') for n, _p in self.a.writer.frames))
        self.a.combat.ap = combat.FIST_AP
        with self.case.at(101):
            self.a.combat.use_fire(self.request(None))
        self.assertEqual(self.a.combat.ap, 0)
        self.assertEqual(combat.FIST_AP, 5)
        self.assertEqual(sum(n in ('caHit', 'caMiss') for n, _p in self.a.writer.frames), 1)

    async def test_private_template_card_retains_its_independent_pinned_cost(self):
        private, source = 65534, 6230
        command, params = items.static_info(source, player_blade_cost=False)
        params = dict(params, type=private, strike_cost=13)
        with patch.dict(item_templates._SOURCES, {private: source}), \
                patch.dict(item_templates._FRAMES, {private: (command, params)}):
            self.assertEqual(items.params_of(private)['strike_cost'], 13)
            item = items.params_of(private)
            item['strike_cost'] = 1
            self.assertEqual(items.params_of(private)['strike_cost'], 13)
        self.assertEqual(items.params_of(source)['strike_cost'], 0)

    async def test_npc_melee_profiles_still_pay_the_original_positive_cost(self):
        covered = []
        for type_id, definition in mobs.TYPES.items():
            if definition.get('weapon_class') != 'knife' or definition.get('role', 'mob') != 'mob':
                continue
            mob = mobs.MobStats(int(type_id))
            if mob.weapon_type_id is None or mob.ranged:
                continue
            original = items.params_of(mob.weapon_type_id, player_blade_cost=False)
            self.assertGreater(original['strike_cost'], 0)
            self.assertEqual(mob.attack_ap, original['strike_cost'])
            self.assertEqual(items.params_of(mob.weapon_type_id)['strike_cost'], 0)
            covered.append(int(type_id))
        self.assertGreater(len(covered), 10)


if __name__ == '__main__':
    run_cases(KnifeZeroAP)
