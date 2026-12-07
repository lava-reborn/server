"""One daily combat contract through existing NPCs in all three cities."""
import json
import unittest
from unittest.mock import patch

import mobs
import progression
import quests
import rooms
import server
import world
import test_quest_transactions as transactions
from test_quest_state import contact
from testkit import run_cases

given_by = quests.given_by
CONTRACT = 18481


class FlayerContract(unittest.TestCase):
    def setUp(self):
        transactions.QuestTransactions.setUp(self)
        quests.given_by.side_effect = given_by
        self.q = quests.get(CONTRACT)
        for idx in range(len(self.s.char.skill)):
            self.s.char.set_skill(idx, 10)
        self.s.char.recalc()
        self.s.char.save(self.store)
        self.s.active = self.store.character(self.cid)
        self.wall = 1796662800
        self.enterContext(patch('time.time', lambda: self.wall))

    def visit(self, place, npc):
        self.s.loc = world.location(place)
        contact(self.s, npc, root=world.TRADER)
        self.frames.clear()

    def take(self, place=164, npc=939):
        self.visit(place, npc)
        self.s.cmd_q_st(dict(mob=1, q_idx=given_by(npc).index(CONTRACT)))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        return next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == CONTRACT)

    def ready(self):
        qid = self.take()
        for kind in (158, 348, 349, 350, 351, 352, 353, 354, 355, 356, 357, 359):
            quests.kill_progress(self.store, self.cid, kind)
        return qid

    def snapshot(self):
        return self.s.char.afro, tuple(self.s.char.skill[i][1] for i in (0, 1))

    def test_native_city_contacts_targets_and_deferred_story_are_correct(self):
        for place, expected in ((164, {939, 940, 941, 942, 943, 1132}), (49, {156}), (126, {740})):
            room = rooms.Room(world.location(place), rooms.IdAllocator(), world.mob_types())
            present = {n.type_id for n in room.npcs.values()}
            self.assertTrue(expected <= present)
            self.assertTrue(expected <= set(self.q.give) & set(self.q.take))
        targets = set(self.q.mobs_kill) | set(self.q.kill_also)
        self.assertEqual(targets, {158, *range(348, 360)})
        self.assertTrue(all(mobs.stats(t).level <= 12 for t in targets))
        self.assertEqual((self.q.level, self.q.per_day, self.q.rew_afro), (10, 1, 2000))
        self.assertFalse(self.q.account_equipment_rewards)
        self.assertFalse(self.q.service)
        for kind in (268, 269):
            self.assertFalse(quests.get(kind).give)
            self.assertFalse(quests.get(kind).take)

    def test_only_active_targets_count_and_mixed_kills_allow_one_cross_city_payment(self):
        self.assertEqual(quests.kill_progress(self.store, self.cid, 348), [])
        qid = self.take()
        for kind in (360, 361, 591, 407, 0):
            self.assertEqual(quests.kill_progress(self.store, self.cid, kind), [])
        for kind in (158, *range(348, 359)):
            quests.kill_progress(self.store, self.cid, kind)
        row = self.store.quest(qid)
        self.assertEqual(json.loads(row['progress_json'])['kill_num'], [12])
        self.assertEqual(quests.kill_progress(self.store, self.cid, 359), [])
        before = self.snapshot()
        self.visit(126, 740)
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.snapshot(), (before[0] + 2000, (before[1][0] + 100, before[1][1] + 100)))
        paid = self.snapshot()
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertEqual(self.snapshot(), paid)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0, server.RES_NO_SUCH])

    def test_daily_limit_is_shared_between_issuers_and_new_day_starts_at_zero(self):
        qid = self.ready()
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        for place, npc in ((164, 939), (49, 156), (126, 740)):
            self.visit(place, npc)
            self.assertFalse(self.s.quest_available(self.q))
            self.s.cmd_q_st(dict(mob=1, q_idx=given_by(npc).index(CONTRACT)))
            self.assertFalse(any(r['type'] == CONTRACT for r in self.store.quests(self.cid)))
        self.wall += 86400
        qid = self.take(49, 156)
        self.assertEqual(json.loads(self.store.quest(qid)['progress_json'])['kill_num'], [0])
        before = self.snapshot()
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.snapshot(), before)

    def test_reward_failure_rolls_back_money_xp_history_and_preserves_a_retry(self):
        qid = self.ready()
        before = self.snapshot()
        with patch.object(self.s, 'pay_xp', side_effect=RuntimeError('XP unavailable')):
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertEqual(self.snapshot(), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(self.cid, CONTRACT))
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.s.char.afro, before[0] + 2000)
        self.assertTrue(self.store.quest_done(self.cid, CONTRACT))

    def test_level_gate_and_active_contract_are_shared_across_city_contacts(self):
        for idx in range(len(self.s.char.skill)):
            self.s.char.set_skill(idx, 9)
        self.visit(49, 156)
        self.assertFalse(self.s.quest_available(self.q))
        self.s.char.set_skill(progression.SHOOTING, 10)
        self.assertTrue(self.s.quest_available(self.q))
        self.take(49, 156)
        self.visit(126, 740)
        # A carried quest stays visible at every taker for progress/hand-in.
        self.assertTrue(self.s.quest_available(self.q))
        self.s.cmd_q_st(dict(mob=1, q_idx=given_by(740).index(CONTRACT)))
        self.assertEqual(sum(r['type'] == CONTRACT for r in self.store.quests(self.cid)), 1)


if __name__ == '__main__':
    run_cases(FlayerContract)
