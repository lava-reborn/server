"""Retired flayer contract: no offers or stale payout; trophy exchanges stay open."""
import unittest
from unittest.mock import patch

import quests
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

    def snapshot(self):
        return self.s.char.afro, tuple(self.s.char.skill[i][1] for i in (0, 1))

    def test_contract_is_not_offered_by_any_former_contact(self):
        self.assertFalse(self.q.give)
        self.assertFalse(self.q.take)
        self.assertTrue(quests.acquisition_blocked(self.q))
        for place, npc in ((164, 939), (164, 940), (164, 941), (164, 942),
                           (164, 943), (164, 1132), (49, 156), (126, 740)):
            self.visit(place, npc)
            self.assertNotIn(CONTRACT, given_by(npc))
            self.assertFalse(self.s.quest_available(self.q))
        for kind in (268, 269):
            self.assertFalse(quests.get(kind).give)
            self.assertFalse(quests.get(kind).take)
        for kind in range(18482, 18487):
            self.assertTrue(quests.get(kind).give)
            self.assertTrue(quests.get(kind).take)
            self.assertFalse(quests.acquisition_blocked(quests.get(kind)))

    def test_old_completed_instance_cannot_pay_but_can_be_cancelled(self):
        qid = self.store.take_quest(self.cid, CONTRACT, {'kill_num': [12]}, False)
        before = self.snapshot()
        for place, npc in ((164, 939), (49, 156), (126, 740)):
            self.visit(place, npc)
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertNotEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
            self.assertEqual(self.snapshot(), before)
            self.assertIsNotNone(self.store.quest(qid))
            self.assertFalse(self.store.quest_done(self.cid, CONTRACT))
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.snapshot(), before)


if __name__ == '__main__':
    run_cases(FlayerContract)
