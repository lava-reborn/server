"""Approved bar rewards and Maurizio purchases through real quest handlers."""
import random
import unittest
from unittest.mock import patch

import barter
import battle_balance
import combat
import equipment_release
import gold_trade
import inventory
import items
import mob_equipment_loot
import mobs
import quests
import world
from test_bar_recovery import BarRecovery
from testkit import run_cases


class LastRoll(random.Random):
    def random(self):
        return .999999999


class RestoredBarChains(unittest.IsolatedAsyncioTestCase):
    # Share the established in-memory native-room fixture, without inheriting
    # its test methods or replacing the NPC interaction/quest transaction code.
    asyncSetUp = BarRecovery.asyncSetUp
    asyncTearDown = BarRecovery.asyncTearDown
    at = BarRecovery.at
    entered = BarRecovery.entered
    status = BarRecovery.status
    npc = BarRecovery.npc
    take = BarRecovery.take
    finish = BarRecovery.finish

    def visit(self, place, kind):
        self.at(place)
        self.s.pos = self.s.room.npc(self.npc(kind))[0]
        cell = world.cell_of(place)
        if cell:
            self.s.gx, self.s.gy = cell

    def level(self, value):
        for skill in self.s.char.skill:
            skill[0] = value
        self.s.char.recalc()
        self.s.char.save(self.store)

    def purse(self, afro, gold=0):
        self.store.set_money(self.s.char_id, afro, gold)
        self.s.char.afro, self.s.char.gold = afro, gold

    def accepted(self, kind, npc):
        qid, ack = self.take(kind, npc)
        self.assertEqual(ack, [0], kind)
        self.assertIsNotNone(qid)
        return qid

    def drinks(self):
        self.visit(1010, 806)
        qid = self.accepted(18440, 806)
        before = self.store.money(self.s.char_id)
        effects_before = self.store.effects_for(self.s.char_id)
        self.assertEqual(self.finish(qid, 806), [0])
        self.assertEqual(self.store.money(self.s.char_id), (before[0] - 10000, before[1]))
        self.assertEqual(self.store.effects_for(self.s.char_id), effects_before)
        return qid

    def drop(self, mob, item):
        wanted = quests.wanted_things(self.store, self.s.char_id, self.s.inv.bag_pieces())
        rows = mobs.loot_for(mobs.stats(mob), LastRoll(), wanted,
                             killer_level=20, multiplier=0)
        return [(kind, count) for kind, count in rows if kind == item]

    def collect(self, mob, item):
        rows = self.drop(mob, item)
        self.assertEqual(rows, [(item, 1)])
        # The real drop table supplied this pickup; no quest/history is forged.
        self.s.inv.give_pieces(item, 1)
        self.s.count_bag()
        self.assertEqual(self.drop(mob, item), [])

    async def test_anabelle_level_ten_one_drink_ring_and_one_uzi(self):
        self.level(9)
        self.status(1)
        self.visit(1010, 806)
        self.assertNotEqual(self.take(18440, 806)[1], [0])
        self.level(10)
        self.visit(1010, 807)
        self.assertNotEqual(self.take(18441, 807)[1], [0])
        self.assertEqual(self.drop(800, 2187), [])
        drinks = self.drinks()
        after_drinks = self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(drinks, 806), [0])
        self.assertNotEqual(self.take(18440, 806)[1], [0])
        self.assertEqual(self.store.money(self.s.char_id), after_drinks)
        self.visit(1010, 807)
        qid = self.accepted(18441, 807)
        self.assertNotEqual(self.finish(qid, 807), [0])
        self.assertEqual(mobs.stats(800).level, 10)
        self.collect(800, 2187)
        self.assertEqual(self.finish(qid, 807), [0])
        self.assertNotIn(2187, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(60055), 1)
        self.assertNotEqual(self.finish(qid, 807), [0])
        self.assertNotEqual(self.take(18441, 807)[1], [0])
        self.assertEqual(self.s.inv.bag_pieces().get(60055), 1)
        self.assertEqual(self.drop(800, 2187), [])
        self.assertEqual(self.store.money(self.s.char_id), after_drinks)

    async def test_jay_level_eleven_parcel_retake_cobra_only_and_single_glasses(self):
        self.level(10)
        self.status(1)
        self.drinks()
        paid = self.store.money(self.s.char_id)
        self.visit(1010, 808)
        self.assertNotEqual(self.take(18442, 808)[1], [0])
        self.level(11)
        first = self.accepted(18442, 808)
        self.assertEqual(self.drop(801, 2189), [])
        self.visit(36, 49)
        self.assertEqual(self.finish(first, 49), [0])
        self.level(10)
        self.assertNotEqual(self.take(18443, 49)[1], [0])
        self.level(11)
        parcel = self.accepted(18443, 49)
        self.assertEqual(self.s.inv.bag_pieces().get(2188), 1)
        self.assertFalse(combat.drops_on_death(2188))
        self.assertFalse(barter.tradable(2188))
        # A genuinely lost parcel can be obtained by cancelling and retaking.
        row = next(r for r in self.s.inv.rows() if r['type_id'] == 2188)
        self.store.delete_item(row['uniq'])
        self.frames.clear()
        self.s.cmd_q_ca(dict(q_id=parcel))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertFalse(self.store.quest_done(self.s.char_id, 18443))
        parcel = self.accepted(18443, 49)
        self.assertEqual(self.s.inv.bag_pieces().get(2188), 1)
        self.visit(1010, 808)
        self.assertEqual(self.finish(parcel, 808), [0])
        self.assertNotIn(2188, self.s.inv.bag_pieces())
        self.level(10)
        self.assertNotEqual(self.take(18444, 808)[1], [0])
        self.level(11)
        final = self.accepted(18444, 808)
        self.assertEqual((mobs.stats(801).level, mobs.stats(802).level), (12, 10))
        self.assertEqual(self.drop(802, 2189), [])
        self.collect(801, 2189)
        self.assertFalse(combat.drops_on_death(2189))
        self.assertFalse(barter.tradable(2189))
        self.assertFalse(gold_trade.auctionable(2189))
        self.assertEqual(gold_trade.afro_sale_unit(2189, items.params_of(2189)), 0)
        self.assertEqual(self.finish(final, 808), [0])
        self.assertNotIn(2189, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(2185), 1)
        self.assertNotEqual(self.finish(final, 808), [0])
        self.assertNotEqual(self.take(18444, 808)[1], [0])
        self.assertEqual(self.s.inv.bag_pieces().get(2185), 1)
        self.assertEqual(self.drop(801, 2189), [])
        self.assertEqual(self.store.money(self.s.char_id), paid)
        row = dict(type_id=2185, root=items.WEAR)
        self.assertFalse(inventory.wearable(row, 11))
        self.assertTrue(inventory.wearable(row, 12))
        self.assertTrue(barter.tradable(2185))
        self.assertTrue(gold_trade.auctionable(2185))
        self.assertFalse(combat.drops_on_death(2185))
        self.assertFalse(equipment_release.available(2185))
        self.assertFalse(mob_equipment_loot.random_drop_allowed(2185))
        self.assertFalse(quests.get(264).give or quests.get(264).take)

    async def test_maurizio_commoner_purchase_is_level_zero_repeatable_and_atomic(self):
        self.level(0)
        self.purse(500000)
        self.visit(60, 6522)
        npc = self.s.room.npcs[self.npc(6522)]
        self.assertEqual(npc.root, world.COMMONER)
        self.assertEqual(world.cell_of(60), (5978, 1735))
        for place in (35, 104):
            self.assertNotIn(1573, items.stock_for(81, place))
        qid = self.accepted(18445, 6522)
        self.purse(249999)
        self.assertNotEqual(self.finish(qid, 6522), [0])
        self.assertEqual(self.store.money(self.s.char_id), (249999, 0))
        self.assertNotIn(1573, self.s.inv.bag_pieces())
        self.purse(500000)
        self.assertEqual(self.finish(qid, 6522), [0])
        self.assertEqual(self.store.money(self.s.char_id), (250000, 0))
        self.assertEqual(self.s.inv.bag_pieces().get(1573), 1)
        self.assertNotEqual(self.finish(qid, 6522), [0])
        self.assertEqual(self.store.money(self.s.char_id), (250000, 0))
        second = self.accepted(18445, 6522)
        self.assertEqual(self.finish(second, 6522), [0])
        self.assertEqual(self.store.money(self.s.char_id), (0, 0))
        self.assertEqual(self.s.inv.bag_pieces().get(1573), 2)

    async def test_maurizio_failed_reward_preserves_fee_and_allows_retry(self):
        self.purse(250000)
        self.visit(60, 6522)
        qid = self.accepted(18445, 6522)
        original = self.store.create_item

        def broken(*args, **kwargs):
            row = original(*args, **kwargs)
            if args[1] == 1573:
                raise RuntimeError('injected purchase reward write failure')
            return row

        with patch.object(self.store, 'create_item', side_effect=broken):
            self.assertNotEqual(self.finish(qid, 6522), [0])
        self.assertEqual(self.store.money(self.s.char_id), (250000, 0))
        self.assertNotIn(1573, self.s.inv.bag_pieces())
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.finish(qid, 6522), [0])
        self.assertEqual(self.store.money(self.s.char_id), (0, 0))
        self.assertEqual(self.s.inv.bag_pieces().get(1573), 1)

    async def test_restored_p_uses_both_current_statuses_and_does_not_open_other_p(self):
        self.level(10)
        row = dict(type_id=25423, root=items.FIRE_ARM)
        for status in (1, 2):
            self.status(status)
            self.assertIsNone(inventory.weapon_requirement_error(row, self.s.character()))
            self.status(status, seconds=-1)
            self.assertIsNotNone(inventory.weapon_requirement_error(row, self.s.character()))
        self.status(0)
        self.assertIsNotNone(inventory.weapon_requirement_error(row, self.s.character()))
        self.assertIsNone(inventory.weapon_requirement_error(dict(row, type_id=25421), self.s.character()))
        self.status(2)
        closed = next(t for t, (root, _name) in items.catalogue().items()
                      if root == items.FIRE_ARM and items.premium(t)
                      and items.out_of_game(t) and not items.retired(t))
        self.assertTrue(items.out_of_game(closed))
        self.assertIsNotNone(items.residence_gear_use_error(closed, self.s.character()))
        self.assertFalse(equipment_release.available(25423))
        self.assertFalse(mob_equipment_loot.random_drop_allowed(25423))


class RestoredUziProfile(unittest.TestCase):
    def test_p_is_ten_percent_over_restored_a_with_native_geometry_and_current_g(self):
        afro, gold, premium = (items.params_of(t) for t in (25421, 25422, 25423))
        self.assertEqual((afro['h_damage_min'], afro['h_damage_max']), ([21, 14, 0], [69, 34, 0]))
        self.assertEqual((premium['h_damage_min'], premium['h_damage_max']), ([23, 15, 0], [76, 37, 0]))
        for field in ('h_damage_min', 'h_damage_max'):
            self.assertEqual(premium[field], [int(value * 1.10 + .5) for value in afro[field]])
        self.assertEqual(premium['fire_mods'], [1, 4, 0])
        self.assertEqual((gold['h_damage_min'], gold['h_damage_max']), ([25, 17, 0], [83, 42, 0]))
        for field in ('fire_mods', 'fire_costs', 'fire_times', 'opt_range', 'end_opt_range',
                      'max_range', 'target_size', 'reload_cost', 'reload_time', 'clip_size', 'comp_array'):
            self.assertEqual(premium[field], afro[field], field)
        for mode in (0, 1):
            self.assertEqual(battle_balance.weapon_hit_cap(25421, mode), .8)
            self.assertEqual(battle_balance.weapon_hit_cap(25423, mode), .8)


if __name__ == '__main__':
    run_cases(RestoredBarChains, RestoredUziProfile)
