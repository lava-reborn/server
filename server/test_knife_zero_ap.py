"""Cold-weapon hits on caravan camels cost zero AP; other costs stay native.

Real in-memory sessions/actions and assembled static frames; no sockets or Flash.
Timing, wear, NPC profiles and private training costs remain independent.
"""
import copy
import unittest
from unittest.mock import patch

import battle_balance
import combat
import inventory
import item_templates
import items
import mobs
import progression
import rooms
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
        self.b.pos = 20
        self.b.char.hp = self.b.char.stamina = 100000
        self.camel = mobs.Mob(150, 1949, 1)
        self.camel.stats = copy.copy(self.camel.stats)
        self.camel.stats.hp_max = self.camel.hp = 100000
        self.case.rc.mobs[self.camel.eid] = self.camel
        self.case.room.npcs[self.camel.eid] = rooms.NPC(1, self.camel.type_id, 0)
        self.case.rc._arm = lambda: None

    def blade(self, type_id=6241):
        return self.a.inv.create(type_id, slot=inventory.PRIMARY)

    def request(self, row, target=None):
        target = target or self.camel
        ident = target.eid if isinstance(target, mobs.Mob) else target.pid
        return dict(obj=inventory.oid_of(row) if row else '0', target='1%08x' % ident)

    async def test_coldarm_cards_keep_native_costs_and_do_not_bake_in_the_target_discount(self):
        covered = []
        for type_id, (root, name) in items.catalogue().items():
            if root != items.COLD_ARM:
                continue
            player = items.params_of(type_id)
            with self.subTest(type_id=type_id, name=name):
                command, static = items.static_info(type_id)
                self.assertEqual(command, 'ss_si_coldarm')
                self.assertGreaterEqual(player['strike_cost'], 0)
                self.assertEqual(static['strike_cost'], player['strike_cost'])
                self.assertEqual(items.params_of(type_id), player)
            covered.append(name)
        self.assertGreater(len(covered), 500)
        self.assertTrue(any(name.endswith('_damage_actionpoints') for name in covered))
        self.assertIn('ufo_gun_c', covered)
        self.assertIn('stv_valentine_gold_str', covered)
        self.assertEqual([items.params_of(t)['strike_cost']
                          for t in (6230, 6231, 6232, 6233, 6234, 6241, items.EMITTER_KNIFE, 1069)],
                         [6, 6, 6, 4, 4, 8, 0, 1])

    async def test_zero_ap_still_waits_and_spam_duplicate_callback_cannot_repeat_damage(self):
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
        hp = self.camel.hp
        with self.case.at(deadline), patch.object(combat, 'roll', return_value=True):
            callback(*args)
            callback(*args)
        self.assertIsNone(self.a.combat.strike)
        self.assertLess(self.camel.hp, hp)
        self.assertEqual(self.a.combat.ap, 0)
        self.assertEqual(self.case.store.item(row['uniq'])['brk'], row['brk'] - 1)
        self.assertEqual(sum(n == 'caHit' for n, _p in self.a.writer.frames), 1)
        until = self.a.combat.recovery_until
        self.assertEqual(until, deadline)  # No extra delay after the real strike.
        with self.case.at(until):
            self.a.combat.use_fire(request)
            self.assertIsNotNone(self.a.combat.strike)
            next_timer = self.a.combat.strike
            callback(*args)  # The old hit cannot consume the new strike.
            self.assertIs(self.a.combat.strike, next_timer)
            self.assertEqual(sum(n == 'caHit' for n, _p in self.a.writer.frames), 1)

    async def test_ordinary_gold_blueprints_emitter_and_gift_hit_camel_at_zero_ap(self):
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

    async def test_other_mob_and_pvp_keep_the_blades_native_ap_cost(self):
        self.camel.cell = 2
        self.case.room.npcs[self.camel.eid] = rooms.NPC(2, self.camel.type_id, 0)
        ordinary = mobs.Mob(151, 1, 1)
        self.case.rc.mobs[ordinary.eid] = ordinary
        self.case.room.npcs[ordinary.eid] = rooms.NPC(1, ordinary.type_id, 0)
        row = self.blade()
        cost = items.params_of(row['type_id'])['strike_cost']
        self.assertGreater(cost, 0)
        self.assertEqual(self.a.combat.mob_info(self.camel.eid)['free_melee'], 1)
        self.assertFalse(self.a.combat.mob_info(ordinary.eid).get('free_melee'))
        for i, target in enumerate((ordinary, self.b)):
            with self.subTest(target=type(target).__name__):
                self.a.combat.ap = 0
                with self.case.at(100 + i * 10):
                    self.a.combat.use_fire(self.request(row, target))
                self.assertIsNone(self.a.combat.strike)
                self.a.combat.ap = cost
                with self.case.at(100 + i * 10):
                    self.a.combat.use_fire(self.request(row, target))
                    timer = self.a.combat.strike
                self.assertIsNotNone(timer)
                callback, args, deadline = timer._callback, timer._args, timer.when()
                timer.cancel()
                with self.case.at(deadline), patch.object(combat, 'roll', return_value=False):
                    callback(*args)
                self.assertEqual(self.a.combat.ap, 0)

    async def test_private_template_card_retains_its_independent_pinned_cost(self):
        private, source = 65534, 6230
        command, params = items.static_info(source)
        params = dict(params, type=private, strike_cost=13)
        with patch.dict(item_templates._SOURCES, {private: source}), \
                patch.dict(item_templates._FRAMES, {private: (command, params)}):
            self.assertEqual(items.params_of(private)['strike_cost'], 13)
            item = items.params_of(private)
            item['strike_cost'] = 1
            self.assertEqual(items.params_of(private)['strike_cost'], 13)
        self.assertEqual(items.params_of(source)['strike_cost'], 6)

    async def test_npc_melee_profiles_still_pay_the_original_positive_cost(self):
        covered = []
        for type_id, definition in mobs.TYPES.items():
            if definition.get('weapon_class') != 'knife' or definition.get('role', 'mob') != 'mob':
                continue
            mob = mobs.MobStats(int(type_id))
            if mob.weapon_type_id is None or mob.ranged:
                continue
            original = items.params_of(mob.weapon_type_id)
            self.assertGreater(original['strike_cost'], 0)
            self.assertEqual(mob.attack_ap, original['strike_cost'])
            covered.append(int(type_id))
        self.assertGreater(len(covered), 10)


if __name__ == '__main__':
    run_cases(KnifeZeroAP)
