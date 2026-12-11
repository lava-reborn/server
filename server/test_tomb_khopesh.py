"""Restored native khopesh: private daily corpse, condition, policy and replay."""
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import combat
import gold_trade
import inventory
import items
import mail
import mobs
import restore_policy
import transmutation as tm
from test_caravans import ClockLoop
from test_transmutation import TransmutationCore
from testkit import run_cases


class Dice(random.Random):
    def __init__(self, value=0, upper=False):
        super().__init__(7)
        self.value, self.upper, self.rolls = value, upper, 0

    def random(self):
        self.rolls += 1
        return self.value

    def randint(self, lo, hi):
        return hi if self.upper else lo


class TombKhopesh(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = TransmutationCore.asyncSetUp
    asyncTearDown = TransmutationCore.asyncTearDown
    at = TransmutationCore.at
    entered = TransmutationCore.entered
    npc = TransmutationCore.npc
    take = TransmutationCore.take
    finish = TransmutationCore.finish
    altar = TransmutationCore.altar
    unlocked = TransmutationCore.unlocked
    accept = TransmutationCore.accept

    def pack(self):
        self.unlocked()
        self.altar()
        self.accept()
        return self.s.room, self.s.room.combat

    def weapon_rows(self):
        return [r for r in self.store.on_ground(combat.LOOT_OWNER)
                if self.store.item(r['uniq'])['type_id'] == tm.KHOPESH]

    def kill(self, rc, mob, *, draw=0, scanner=1, upper=False):
        mob.scanner_multiplier = scanner
        clock = ClockLoop()
        with patch.object(mobs, 'loot_for', return_value=[]), \
                patch.object(combat, 'RNG', Dice(draw, upper)), \
                patch('asyncio.get_running_loop', return_value=clock):
            rc.kill(mob, None)
        return clock

    async def test_native_model_g18_stats_and_only_exact_release_exception(self):
        p, ref = items.params_of(tm.KHOPESH), items.params_of(6271)
        self.assertEqual(items.catalogue()[tm.KHOPESH], (items.COLD_ARM, 'khopesh'))
        fields = ('h_damage_min', 'h_damage_max', 'st_damage_min', 'st_damage_max',
                  'strike_cost', 'strike_time', 'strike_mod', 'max_range',
                  'max_break_abs', 'need_skills_m', 'need_skills',
                  'need_specs_m', 'need_specs', 'repair_cost', 'g_cost')
        self.assertEqual({k:p[k] for k in fields}, {k:ref[k] for k in fields})
        self.assertTrue(combat.gold_item(tm.KHOPESH))
        self.assertFalse(combat.drops_on_death(tm.KHOPESH))
        self.assertFalse(items.acquisition_blocked(tm.KHOPESH))
        self.assertFalse(items.acquisition_blocked(6271))  # Retail Kukri G18 is now released too.
        self.assertTrue(gold_trade.transferable(tm.KHOPESH))
        self.assertTrue(gold_trade.auctionable(tm.KHOPESH))
        self.assertTrue(mail.postable(tm.KHOPESH))
        self.assertFalse(gold_trade.protected(tm.KHOPESH, p))
        self.assertEqual(gold_trade.sale_unit(tm.KHOPESH, p), 0)
        # A narrow release exception must not turn it into regular NPC stock.
        for trader in items.stock_table():
            self.assertNotIn(tm.KHOPESH, items.stock_for(trader))
        for ceiling in (3000, 1800, 1200):
            self.assertEqual(inventory.repair_prices(p, ceiling//2, ceiling),
                             inventory.repair_prices(ref, ceiling//2, ceiling))
            self.assertEqual(restore_policy.quote(tm.KHOPESH, p, ceiling),
                             restore_policy.quote(6271, ref, ceiling))
        ch = self.s.character()
        ch.set_skill(0, 15)
        ch.spec[1][0] = 4
        row = dict(type_id=tm.KHOPESH, root=items.COLD_ARM)
        self.assertIsNone(inventory.weapon_requirement_error(row, ch))
        ch.spec[1][0] = 3
        self.assertIsNotNone(inventory.weapon_requirement_error(row, ch))

    async def test_exact_native_pack_thresholds_one_slot_and_scanner_cap(self):
        room, rc = self.pack()
        for mob in rc.mobs.values():
            for scanner in (1, 1.5, 2, 3, 100):
                mob.scanner_multiplier = scanner
                threshold = tm.KHOPESH_CHANCES[mob.type_id] * min(2, scanner)
                with self.subTest(kind=mob.type_id, scanner=scanner):
                    dice = Dice(threshold - 1e-8)
                    self.assertEqual(tm.guard_loot(room, mob, dice), [(tm.KHOPESH, 1)])
                    self.assertEqual(dice.rolls, 1)
                    self.assertEqual(tm.guard_loot(room, mob, Dice(threshold)), [])
        for kind in (2038, 2039):
            native = mobs.Mob(999999, kind, 100)
            # The same native types outside the quest-created private pack are not carriers.
            for candidate in (room, NS(key=716), NS(key=(733, self.s.char_id, 0))):
                dice = Dice()
                self.assertEqual(tm.guard_loot(candidate, native, dice), [])
                self.assertEqual(dice.rolls, 0)
        self.assertNotIn(tm.KHOPESH, dict(mobs.loot_for(mobs.stats(2038), Dice(1), loc_id=716)))

    async def test_real_corpse_and_native_pickup_preserve_worn_uid_and_condition(self):
        room, rc = self.pack()
        victim = next(m for m in rc.mobs.values() if m.type_id == 2038)
        self.kill(rc, victim, scanner=3)
        ground = self.weapon_rows()
        self.assertEqual(len(ground), 1)
        row = self.store.item(ground[0]['uniq'])
        self.assertEqual((row['max_break_cur'], row['brk']), (1200, 600))
        self.assertEqual((ground[0]['loc'], ground[0]['gx'], ground[0]['gy']), room.key)
        self.s.pos = victim.cell
        self.s.cmd_ss_create(dict(s_type=0, target=victim.cell))
        self.s.cmd_ss_upd(dict(s_status=3))
        own = self.store.item(row['uniq'])
        self.assertEqual((own['char_id'], own['slot'], own['type_id']),
                         (self.s.char_id, inventory.BAG, tm.KHOPESH))
        self.assertEqual((own['max_break_cur'], own['brk']), (1200, 600))
        self.assertEqual(self.s.inv.bag_pieces()[tm.KHOPESH], 1)

    async def test_upper_condition_is_sixty_percent_not_factory_new(self):
        room, rc = self.pack()
        chief = next(m for m in rc.mobs.values() if m.type_id == 2039)
        self.kill(rc, chief, upper=True)
        row = self.store.item(self.weapon_rows()[0]['uniq'])
        self.assertEqual((row['max_break_cur'], row['brk']), (1800, 1800))
        self.assertEqual(tm.khopesh_fields(41, Dice()), {})

    async def test_stale_guard_and_replayed_materialization_do_not_reroll(self):
        room, rc = self.pack()
        mob = next(iter(rc.mobs.values()))
        self.kill(rc, mob)
        first = self.weapon_rows()
        self.assertEqual(len(first), 1)
        stale = mobs.Mob(999999, mob.type_id, mob.home)
        stale.transmutation_cycle = mob.transmutation_cycle
        with patch.object(tm, 'guard_loot', side_effect=AssertionError('second roll')):
            rc.materialize_loot(mob)
            rc.materialize_loot(stale)
        self.assertEqual(self.weapon_rows(), first)

    async def test_corpse_sql_failure_rolls_back_daily_claim_and_weapon_then_retries(self):
        room, rc = self.pack()
        mob = next(iter(rc.mobs.values()))
        spot = tm.guard_spot(room, mob)
        def fail(*args, **kwargs):
            raise RuntimeError('ground SQL failed after weapon insert')
        with patch.object(self.store, 'lay_down', side_effect=fail):
            clock = self.kill(rc, mob)
        self.assertFalse(getattr(mob, '_loot_materialized', False))
        pending = mob._corpse_timer
        self.assertIsNotNone(pending)
        self.assertFalse(pending.cancelled)
        self.assertFalse(self.store.boss_kills([spot]))
        self.assertFalse(self.weapon_rows())
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM items WHERE type_id=?',
                                              (tm.KHOPESH,)).fetchone()['n'], 0)
        with patch.object(mobs, 'loot_for', return_value=[]), \
                patch.object(combat, 'RNG', Dice()), \
                patch('asyncio.get_running_loop', return_value=clock):
            clock.fire(pending)
        self.assertTrue(mob._corpse_done)
        self.assertIsNone(mob._corpse_timer)
        self.assertTrue(mob.away)
        self.assertEqual(len(self.weapon_rows()), 1)
        self.assertEqual(self.store.boss_kills([spot])[spot], mob.transmutation_cycle)

    async def test_grey_coast_and_ordinary_copy_cannot_produce_khopesh(self):
        room, rc = self.pack()
        mob = next(iter(rc.mobs.values()))
        with patch.object(mobs, 'loot_for', return_value=[]), patch.object(combat, 'RNG', Dice()):
            mob.loot_multiplier = 0
            self.assertEqual(rc.drop_loot(mob), [])
            mob.loot_multiplier = 1
            with patch('coasts.without_loot', return_value=True):
                self.assertEqual(rc.drop_loot(mob), [])
            ordinary = mobs.Mob(999999, mob.type_id, mob.home)
            self.assertEqual(rc.drop_loot(ordinary), [])
        self.assertFalse(self.weapon_rows())


if __name__ == '__main__':
    run_cases(TombKhopesh)
