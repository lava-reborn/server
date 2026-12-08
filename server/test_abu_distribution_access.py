"""Public Abu warehouse distribution keeps the gold claim owner-only."""
import unittest

import event_access
import events
import holdings
import server
from test_warehouse_box_visibility import WarehouseBoxVisibility as Fixture
from testkit import run_cases


class AbuDistributionAccess(unittest.TestCase):
    own = Fixture.own
    room = Fixture.room
    boxes = Fixture.boxes
    player = Fixture.player
    ready = Fixture.ready

    def setUp(self):
        Fixture.setUp(self)
        self.site = holdings.site('wh_ah_center')

    def test_public_entry_does_not_authorize_a_foreign_gold_claim(self):
        self.own()
        room, rc = self.room()
        self.cid, _ = self.store.create_character(self.aid, 'ForeignVisitor', 0, '1')
        sess, frames = self.player(room)
        events.keep(rc)
        [(eid, _)] = self.boxes(room)
        self.assertIsNone(event_access.denied(self.store, self.site.loc,
                          sess.skill_level(), char_id=self.cid, room=room, now=self.clock))
        event_access.evict(rc)
        self.assertIs(sess.room, room)
        qid = self.store.take_quest(self.cid, self.site.gold_quest, {}, True)
        before = sess.inv.bag_pieces()
        frames.clear()
        sess.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertNotEqual([p['res'] for c, p in frames if c == 'cmdAck'], [0])
        self.assertEqual(sess.inv.bag_pieces(), before)
        self.assertFalse(self.store.holding_gold_claimed(self.site.key, sess.day_start()))

    def test_owner_still_receives_seven_gold_once_through_native_handler(self):
        sess, frames, room, rc, eid, qid = self.ready()
        sess.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual([p['res'] for c, p in frames if c == 'cmdAck'], [0])
        self.assertEqual(sess.inv.bag_pieces(), {4796: 1, 7620: 2})
        self.assertTrue(self.store.holding_gold_claimed(self.site.key, sess.day_start()))
        frames.clear()
        sess.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual([p['res'] for c, p in frames if c == 'cmdAck'], [server.RES_NO_SUCH])
        self.assertEqual(sess.inv.bag_pieces(), {4796: 1, 7620: 2})


if __name__ == '__main__':
    run_cases(AbuDistributionAccess)
