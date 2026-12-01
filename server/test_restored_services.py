"""Approved voucher/cargo services: sequential native hand-ins, fees and rollback."""
import random
import time
import unittest
from unittest.mock import patch

import caravan_cargo
import barter
import combat
import gold_trade
import inventory
import items
import mobs
import names
import progression
import quests
import rooms
import world
from test_release_battle import BattleFixes
from testkit import run_cases


class RestoredServices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store = self.case.store
        self.frames = self.s.writer.frames
        self.s.over_weight = lambda *_: False

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def at(self, loc, kind):
        location = world.location(loc)
        cell = next(cell for cell, t in location.spawns if t == kind)
        self.s.loc = self.case.room.loc = location
        self.s.room = self.case.room
        self.s.pos = cell
        self.case.room.npcs = {500: rooms.NPC(cell, kind, world.COMMONER)}

    def status(self, value, seconds=1000):
        ch = self.s.character()
        ch.premium = value
        ch.premium_until = time.time() + seconds
        ch.save(self.store)

    def acks(self):
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def take(self, kind):
        self.frames.clear()
        npc = self.s.npc_type(500)
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(npc).index(kind)))
        self.assertEqual(self.acks(), [0], kind)
        return next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == kind)

    def finish(self, qid, **extra):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=qid, obj_idx=0, **extra))
        return self.acks()

    async def test_voucher_once_for_both_statuses_including_renewal_upgrade_and_replay(self):
        for self.s in self.case.players[:2]:
            self.frames = self.s.writer.frames
            self.s.over_weight = lambda *_: False
            self.at(1010, 806)
            self.status(1 if self.s is self.case.players[0] else 2)
            before = self.store.money(self.s.char_id)
            issue = self.take(quests.BAR_VOUCHER_ISSUE)
            self.assertEqual(self.finish(issue), [0])
            self.assertEqual(self.s.inv.bag_pieces().get(2186), 1)
            payout = self.take(quests.BAR_VOUCHER_PAYOUT)
            self.assertEqual(self.finish(payout), [0])
            self.assertEqual(self.store.money(self.s.char_id), (before[0], before[1] + 1000))
            self.assertNotIn(2186, self.s.inv.bag_pieces())
            self.assertFalse(combat.drops_on_death(2186))
            self.assertEqual(items.params_of(2186)['cost'], 0)
            self.assertFalse(barter.tradable(2186))
            self.assertNotEqual(self.finish(payout), [0])
            self.status(2, 100000)
            for kind in (quests.BAR_VOUCHER_ISSUE, quests.BAR_VOUCHER_PAYOUT):
                self.assertFalse(self.s.quest_available(quests.get(kind)))

    async def test_voucher_level_and_persisted_status_rechecked_before_payment(self):
        self.at(1010, 806)
        self.status(1)
        self.s.character().set_skill(progression.SHOOTING, 11)
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_PAYOUT)))
        self.s.character().set_skill(progression.SHOOTING, 12)
        self.s.character().save(self.store)
        self.s.inv.give_pieces(2186, 1)  # Existing unclaimed native voucher.
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))
        payout = self.take(quests.BAR_VOUCHER_PAYOUT)
        before = self.store.money(self.s.char_id)
        self.store.db.execute('UPDATE characters SET premium_until=? WHERE id=?',
                              (time.time()-1, self.s.char_id))
        self.store.db.commit()
        self.assertNotEqual(self.finish(payout), [0])
        self.assertEqual(self.store.money(self.s.char_id), before)
        self.assertEqual(self.s.inv.bag_pieces().get(2186), 1)
        self.status(2)
        self.assertEqual(self.finish(payout), [0])

    async def test_issue_failure_rolls_back_receipt_and_does_not_replace_deleted_voucher(self):
        self.at(1010, 806)
        self.status(1)
        issue = self.take(quests.BAR_VOUCHER_ISSUE)
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('test rollback')):
            self.assertNotEqual(self.finish(issue), [0])
        self.assertFalse(self.store.quest_done(self.s.char_id, quests.BAR_VOUCHER_ISSUE))
        self.assertIsNotNone(self.store.quest(issue))
        self.assertEqual(self.finish(issue), [0])
        voucher = next(r for r in self.s.inv.rows() if r['type_id'] == 2186)
        self.s.inv.use_delete(dict(obj=inventory.oid_of(voucher)))
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))

    async def test_open_every_chapter_then_assemble_all_eleven_books(self):
        self.s.character().afro = 2000000
        self.s.character().save(self.store)
        before = self.store.money(self.s.char_id)[0]
        seen = set()
        spent = 0
        self.at(36, 6763)
        for pack, kind in caravan_cargo.OPENING_QUESTS.items():
            quest = quests.get(kind)
            self.assertFalse(quest.per_day)
            self.assertTrue(quest.service)
            self.assertEqual(quest.level, 0)
            self.assertEqual(quest.cost_afro, caravan_cargo.OPENING_FEES[pack])
            for chapter, num, weight in quest.rew_random:
                self.assertEqual((num, weight), (1, 1))
                self.s.inv.give_pieces(pack, 1)
                qid = self.take(kind)
                with patch.object(quests.RNG, 'choices', return_value=[(chapter, 1, 1)]):
                    self.assertEqual(self.finish(qid), [0])
                self.assertNotEqual(self.finish(qid), [0])
                self.assertEqual(self.s.inv.bag_pieces().get(chapter), 1)
                self.assertNotIn(pack, self.s.inv.bag_pieces())
                seen.add(chapter)
                self.assertTrue(combat.drops_on_death(chapter))
                spent += quest.cost_afro
        self.assertEqual(len(seen), 66)
        self.assertEqual(self.store.money(self.s.char_id)[0], before-spent)
        self.at(52, 6764)
        for kind in range(368, 379):
            quest = quests.get(kind)
            self.assertTrue(all(t in seen for t, _n in quest.wants()))
            qid = self.take(kind)
            self.assertEqual(self.finish(qid), [0])
            self.assertEqual(self.s.inv.bag_pieces().get(quest.rew_obj[0]), 1)
            spent += 25000
        self.assertEqual(self.store.money(self.s.char_id)[0], before-spent)
        self.assertFalse(seen.intersection(self.s.inv.bag_pieces()))

    async def test_missing_pack_money_and_failed_reward_never_spend_inputs(self):
        self.at(36, 6763)
        qid = self.take(18406)
        before = self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid), [0])
        self.s.inv.give_pieces(4881, 1)
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('test rollback')):
            self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.money(self.s.char_id), before)
        self.assertEqual(self.s.inv.bag_pieces().get(4881), 1)
        self.assertIsNotNone(self.store.quest(qid))
        self.s.character().afro = 4999
        self.s.character().save(self.store)
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(4881), 1)

    async def test_each_native_camel_drops_exactly_one_pack_after_scanner_and_tables(self):
        for camel, pack in caravan_cargo.CAMEL_CARGO.items():
            stats = mobs.stats(camel)
            self.assertEqual(stats.level, {1949:8,1950:12,1951:16,1952:18}[camel])
            for scanner in (1, 3):
                loot = mobs.loot_for(stats, random.Random(12), killer_level=stats.level,
                                     multiplier=scanner, scanner_multiplier=scanner)
                self.assertEqual([(t,n) for t,n in loot if t in caravan_cargo.PACKS], [(pack,1)])
            self.assertTrue(items.params_of(pack)['exchang'])
            self.assertTrue(barter.tradable(pack))
            self.assertTrue(gold_trade.auctionable(pack))
            self.assertFalse(combat.drops_on_death(pack))
            gray = mobs.loot_for(stats, random.Random(12), killer_level=stats.level + 6)
            self.assertFalse(set(t for t, _n in gray) & caravan_cargo.PACKS)
            self.assertIn('Не выпадает', names.text(items.DESC_ID_OFFSET+pack))
        self.assertEqual(caravan_cargo.with_cargo([(4881,3),(4882,1),(2258,2)],1949),
                         [(2258,2),(4881,1)])


if __name__ == '__main__':
    run_cases(RestoredServices)
