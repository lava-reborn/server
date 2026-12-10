"""Cash surrender is transactional and never creates a collection entry."""
import unittest
from unittest.mock import patch

import inventory
import items
import quests
import rooms
import progression
import trophies
import world
import test_quest_transactions as transactions
from testkit import run_cases

given_by = quests.given_by


class TrophySurrender(unittest.TestCase):
    def test_restored_city_butchers_have_native_staff_and_accept_foreign_trophies(self):
        native = world.location(164)
        for loc, x, y in ((1446, 5881, 2005), (1447, 6184, 1976)):
            with self.subTest(location=loc):
                self.assertEqual(world.location_at(x, y), loc)
                restored = world.location(loc)
                self.assertEqual((restored.width, restored.height), (native.width, native.height))
                for npc in trophies.BUTCHERS:
                    self.visit(loc, npc)
                    self.assertTrue(all(kind in given_by(npc) for kind in trophies.SURRENDERS))
                    row = self.trophy(killer=self.cid + 100000, victim=loc * 10000 + npc)
                    before = self.s.char.afro, self.s.char.rep
                    self.finish(self.take())
                    self.assertEqual((self.s.char.afro, self.s.char.rep), (before[0] + 2500, before[1]))
                    self.assertIsNone(self.store.item(row['uniq']))
                    self.assertEqual(self.store.trophies_of(self.cid), [])
                    for kind in (268, 269, 18481):
                        self.assertNotIn(kind, given_by(npc))

    def setUp(self):
        transactions.QuestTransactions.setUp(self)
        quests.given_by.side_effect = given_by
        self.wall = 2_000_000_000
        self.enterContext(patch('time.time', lambda: self.wall))
        self.s.trophies = trophies.Collection(self.s, self.store)
        self.visit()

    def visit(self, place=164, npc=939):
        self.s.loc = world.location(place)
        self.s.room = rooms.Room(self.s.loc, rooms.IdAllocator(), world.mob_types())
        self.eid, actor = next((eid, n) for eid, n in self.s.room.npcs.items() if n.type_id == npc)
        self.s.on_map, self.s._pos = False, actor.cell
        self.s.live_cell = lambda: self.s.pos
        self.npc = npc
        self.frames.clear()

    def trophy(self, type_id=trophies.EAR, killer=None, victim=900001):
        killer = self.cid if killer is None else killer
        rec = trophies.record(killer, 'Hunter%d' % killer, 10, victim, 'Victim', 10, t=self.wall)
        return self.store.create_trophy(self.cid, inventory.BAG, type_id, items.TROPHY, rec)

    def take(self, kind=18482):
        self.s.cmd_q_st(dict(mob=self.eid, q_idx=given_by(self.npc).index(kind)))
        return next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)

    def finish(self, qid):
        self.s.cmd_q_co(dict(mob=self.eid, q_id=qid, obj_idx=0))

    def register(self, row):
        self.s.inv.open_trade(dict(target=self.eid))
        self.s.trophies.register(dict(obj=inventory.oid_of(row)))

    def test_owner_prices_all_parts_and_only_native_butchers(self):
        expected = {1495: 2500, 1494: 3000, 1493: 5000, 1492: 5000, 1496: 3500}
        for kind, (type_id, price) in trophies.SURRENDERS.items():
            q = quests.get(kind)
            self.assertEqual(price, expected[type_id])
            self.assertEqual(q.rew_afro, price)
            self.assertEqual(set(q.give), trophies.BUTCHERS)
            self.assertEqual(set(q.take), trophies.BUTCHERS)
            self.assertTrue(q.repeatable and q.service)
            self.assertFalse(q.rew_xp or q.rew_spec_xp or q.per_day)
            self.assertFalse(q.account_equipment_rewards)
            row = self.trophy(type_id, victim=kind)
            before = self.s.char.afro, self.s.char.rep
            skills = [s[:] for s in self.s.char.skill]
            self.finish(self.take(kind))
            self.assertEqual(self.s.char.afro, before[0] + price)
            self.assertEqual(self.s.char.rep, before[1] + 1)
            self.assertEqual(self.s.char.skill, skills)
            self.assertIsNone(self.store.item(row['uniq']))
            receipt = self.store.trophy(row['uniq'])
            self.assertIsNone(receipt['registered_at'])
            self.assertEqual(receipt['owner'], 0)
            self.assertEqual(receipt['paid_at'], self.wall)
            persisted = progression.Character.load(self.store, self.cid)
            self.assertEqual((persisted.afro, persisted.rep), (self.s.char.afro, self.s.char.rep))
        self.assertEqual(self.store.trophies_of(self.cid), [])
        self.assertEqual(self.store.shown_trophies(self.cid), {})

    def test_foreign_trophy_pays_cash_without_crediting_either_character(self):
        account = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(account, 'OtherCharacter', 0, '1')
        row = self.trophy(killer=peer)
        before = self.s.char.afro, self.s.char.rep
        self.finish(self.take())
        self.assertEqual((self.s.char.afro, self.s.char.rep), (before[0] + 2500, before[1]))
        self.assertEqual(self.store.character(peer)['rep'], 0)
        self.assertIsNone(self.store.trophy(row['uniq'])['paid_at'])
        self.assertFalse(self.store.trophy_paid_since(peer, 900001, self.wall - 3600))
        self.assertEqual(self.store.trophies_of(self.cid), [])

    def test_registration_and_surrender_share_the_pair_hour_in_both_directions(self):
        for register_first in (True, False):
            victim = 900010 + int(register_first)
            first = self.trophy(victim=victim)
            before = self.s.char.rep
            if register_first:
                self.register(first)
            else:
                self.finish(self.take())
            self.assertEqual(self.s.char.rep, before + 1)
            second = self.trophy(victim=victim)
            if register_first:
                self.finish(self.take())
            else:
                self.register(second)
            self.assertEqual(self.s.char.rep, before + 1)
            self.wall += 3600
            self.trophy(victim=victim)
            self.finish(self.take())
            self.assertEqual(self.s.char.rep, before + 2)

    def test_double_hand_in_and_retry_after_failed_reward(self):
        row = self.trophy()
        qid = self.take()
        before = self.s.char.afro, self.s.char.rep
        with patch.object(self.s.char, 'add_money', side_effect=RuntimeError('reward unavailable')):
            self.finish(qid)
        self.assertEqual((self.s.char.afro, self.s.char.rep), before)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertIsNone(self.store.trophy(row['uniq'])['paid_at'])
        self.assertFalse(self.store.quest_done(self.cid, 18482))
        self.finish(qid)
        paid = self.s.char.afro, self.s.char.rep
        self.assertEqual(paid, (before[0] + 2500, before[1] + 1))
        self.finish(qid)
        self.assertEqual((self.s.char.afro, self.s.char.rep), paid)
        self.assertEqual(self.store.trophies_of(self.cid), [])

    def test_untracked_trophy_is_not_consumed_and_cancellation_does_not_pay(self):
        blank = self.s.inv.create(trophies.EAR)
        qid = self.take()
        before = self.s.char.afro, self.s.char.rep
        self.finish(qid)
        self.assertIsNotNone(self.store.item(blank['uniq']))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual((self.s.char.afro, self.s.char.rep), before)
        real = self.trophy()
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertIsNotNone(self.store.item(real['uniq']))
        self.assertEqual((self.s.char.afro, self.s.char.rep), before)
        self.finish(self.take())
        self.assertIsNone(self.store.item(real['uniq']))
        self.assertIsNotNone(self.store.item(blank['uniq']))

    def test_ordinary_registrar_cannot_cash_out_a_carried_exchange(self):
        row = self.trophy()
        qid = self.take()
        before = self.s.char.afro, self.s.char.rep
        self.visit(49, 156)
        self.finish(qid)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual((self.s.char.afro, self.s.char.rep), before)
        self.visit()
        self.finish(qid)
        self.assertIsNone(self.store.item(row['uniq']))

    def test_registration_failure_rolls_back_its_shared_reward_receipt(self):
        row = self.trophy()
        before = self.s.char.afro, self.s.char.rep
        with patch.object(self.s, 'send_player_info', side_effect=RuntimeError('reply preparation failed')):
            self.register(row)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertEqual((self.s.char.afro, self.s.char.rep), before)
        self.assertIsNone(self.store.trophy(row['uniq'])['paid_at'])
        self.finish(self.take())
        self.assertEqual(self.s.char.rep, before[1] + 1)


if __name__ == '__main__':
    run_cases(TrophySurrender)
