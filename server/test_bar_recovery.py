"""Native bar passages, live status gates and transactional Chakki exchange."""
import time
import unittest
from unittest.mock import patch

import items
import names
import progression
import quests
import rooms
import server
import travel
import world
from test_release_battle import BattleFixes
from testkit import run_cases


def contact_npc(sess, eid):
    """Local approach is a fixture here; quest rights and mutations remain native."""
    entry, loc = sess.room.npc(eid), sess.loc
    blocked = loc.obstacles | {n.cell for n in sess.room.npcs.values()}
    sess.pos = next(cell for cell in progression.hex_neighbours(entry[0], loc.width, loc.height)
                    if cell not in blocked)


class BarRecovery(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store = self.case.store
        self.frames = self.s.writer.frames
        self.rooms = rooms.Rooms(world.mob_types())
        self.s.hold_line = lambda _: None
        self.s.cancel_travel = lambda: None
        self.s.enter_location = self.entered
        self.s.over_weight = lambda *_: False
        self.at(quests.BAR_STREET)

    async def asyncTearDown(self):
        self.s.cancel_way()
        await self.case.asyncTearDown()

    def at(self, loc):
        self.s.loc = world.location(loc)
        self.s.room = self.rooms.get(loc)
        self.s.pos = 59 * self.s.loc.width + 7
        self.s.gx, self.s.gy = world.cell_of(quests.BAR_STREET)

    def entered(self):
        # Keep the real passage's chosen destination; omit socket scene loading.
        self.s.room = self.rooms.get(self.s.loc.id)
        self.store.save_position(self.s.char_id, self.s.loc.id, self.s.pos,
                                 self.s.gx, self.s.gy, False)

    def status(self, level, seconds=86400):
        ch = self.s.character()
        ch.premium = level
        ch.premium_until = time.time() + seconds if level else None
        ch.save(self.store)

    def npc(self, kind):
        return next(n for n, rec in self.s.room.npcs.items() if rec.type_id == kind)

    def take(self, kind, npc):
        contact_npc(self.s, self.npc(npc))
        self.frames.clear()
        self.s.cmd_q_st(dict(mob=self.npc(npc), q_idx=quests.given_by(npc).index(kind)))
        acks = [p['res'] for c, p in self.frames if c == 'cmdAck']
        return next((r['q_id'] for r in self.store.quests(self.s.char_id)
                     if r['type'] == kind), None), acks

    def finish(self, qid, npc):
        contact_npc(self.s, self.npc(npc))
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=self.npc(npc), q_id=qid, obj_idx=0))
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    async def test_native_actors_and_two_passages_have_safe_arrivals(self):
        self.assertIn(804, {n.type_id for n in self.rooms.get(79).npcs.values()})
        inside = {n.type_id for n in self.rooms.get(1010).npcs.values()}
        self.assertTrue({805, 806, 807, 808} <= inside)
        self.assertFalse(set(range(809, 814)) & inside)
        self.assertEqual(names.text(805), 'Джонни Вышибала')
        self.assertEqual(names.text(806), 'Бармен Чакки')
        self.assertEqual(items.stock_for(806, 1010), [])
        self.assertTrue(travel.no_map(1010))
        for loc, kind, target in ((79, quests.BAR_ENTRY, 1010), (1010, quests.BAR_EXIT, 79)):
            dest = travel.plan_quest_way(world.location(loc), kind, *world.cell_of(79))
            self.assertEqual(dest.loc_id, target)
            self.assertEqual((dest.gx, dest.gy), world.cell_of(79))
            self.assertNotIn(dest.pos, world.location(target).obstacles)
            self.assertNotIn(dest.pos, {p for p, _ in world.location(target).spawns})

    async def test_both_statuses_enter_and_expired_status_can_leave(self):
        for level in (1, 2):
            self.at(79)
            self.status(level)
            purse = self.store.money(self.s.char_id)
            qid, acks = self.take(quests.BAR_ENTRY, 804)
            self.assertEqual(acks, [0])
            self.assertEqual(self.finish(qid, 804), [0])
            self.assertEqual(self.s.loc.id, 1010)
            self.status(level, seconds=-1)
            qid, acks = self.take(quests.BAR_EXIT, 805)
            self.assertEqual(acks, [0])
            self.assertEqual(self.finish(qid, 805), [0])
            self.assertEqual(self.s.loc.id, 79)
            self.assertEqual(self.store.money(self.s.char_id), purse)

    async def test_status_rechecked_at_take_handin_and_held_transfer(self):
        quest = quests.get(quests.BAR_ENTRY)
        self.status(0)
        self.assertFalse(self.s.quest_available(quest))
        self.assertNotEqual(self.take(quests.BAR_ENTRY, 804)[1], [0])
        self.status(1)
        qid, _ = self.take(quests.BAR_ENTRY, 804)
        # Simulate expiry/revocation in storage while the session is stale.
        self.store.db.execute('UPDATE characters SET premium_until=? WHERE id=?',
                              (time.time() - 1, self.s.char_id))
        self.store.db.commit()
        self.assertFalse(self.s.quest_available(quest))
        self.assertNotEqual(self.finish(qid, 804), [0])
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.loc.id, 79)
        self.status(1)
        self.s.hold_line = lambda _: ('test_fight', '')
        self.assertEqual(self.finish(qid, 804), [0])
        self.assertIsNotNone(self.s.way)
        self.s.way.cancel()
        self.s.way = None
        self.store.db.execute('UPDATE characters SET premium=0 WHERE id=?', (self.s.char_id,))
        self.store.db.commit()
        self.s.hold_line = lambda _: None
        self.s.follow_way(quest, self.s.room)
        self.assertEqual(self.s.loc.id, 79)

    async def test_wrong_location_refuses_entry_and_other_quests_need_no_status(self):
        self.status(2)
        self.at(1010)
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_ENTRY)))
        self.status(0)
        self.assertTrue(self.s.quest_available(quests.get(quests.BAR_EXIT)))
        self.assertTrue(self.s.bar_entry_allowed(quests.get(259)))

    async def test_ten_coins_one_map_shovel_and_replay(self):
        self.at(1010)
        qid, acks = self.take(259, 806)
        self.assertEqual(acks, [0])
        self.s.inv.give_pieces(46652, 9)
        self.s.inv.give_pieces(286, 2)
        purse = self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid, 806), [0])
        self.assertEqual(self.s.inv.bag_pieces()[46652], 9)
        self.s.inv.give_pieces(46652, 1)
        self.assertEqual(self.finish(qid, 806), [0])
        bag = self.s.inv.bag_pieces()
        self.assertNotIn(46652, bag)
        self.assertEqual(sum(bag.get(t, 0) for t in range(5504, 5511)), 1)
        self.assertEqual((bag[3191], bag[286]), (1, 2))
        self.assertEqual(self.store.money(self.s.char_id), purse)
        self.assertNotEqual(self.finish(qid, 806), [0])
        self.assertEqual(self.s.inv.bag_pieces(), bag)

    async def test_every_offered_map_can_be_dug_at_its_native_npc(self):
        routes = {5504: (260, 68, 2096), 5505: (261, 146, 2097),
                  5507: (263, 139, 2099), 5509: (265, 262, 2101),
                  5510: (266, 189, 2102)}
        exchange = quests.get(259)
        self.assertEqual({t for t, _, _ in exchange.rew_random}, set(routes))
        self.assertTrue(all(n == w == 1 for _, n, w in exchange.rew_random))
        for map_id, (kind, loc, npc) in routes.items():
            self.at(1010)
            self.s.inv.give_pieces(46652, 10)
            qid, acks = self.take(259, 806)
            self.assertEqual(acks, [0])
            with patch.object(exchange, 'draw', return_value=(map_id, 1)):
                self.assertEqual(self.finish(qid, 806), [0])
            self.at(loc)
            self.assertIsNotNone(world.cell_of(loc))
            self.s.pos = self.s.room.npc(self.npc(npc))[0]
            qid, acks = self.take(kind, npc)
            self.assertEqual(acks, [0])
            self.assertEqual(self.finish(qid, npc), [0])
            self.assertNotIn(map_id, self.s.inv.bag_pieces())
            self.assertNotIn(3191, self.s.inv.bag_pieces())

    async def test_failed_reward_rolls_back_coins_and_history(self):
        self.at(1010)
        self.s.inv.give_pieces(46652, 10)
        qid, _ = self.take(259, 806)
        create = self.store.create_item

        def broken(*args, **kwargs):
            if args[1] in range(5504, 5511):
                raise RuntimeError('injected reward write failure')
            return create(*args, **kwargs)

        with patch.object(self.store, 'create_item', side_effect=broken):
            self.assertNotEqual(self.finish(qid, 806), [0])
        self.assertEqual(self.s.inv.bag_pieces(), {46652: 10})
        self.assertFalse(self.store.quest_done(self.s.char_id, 259))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.finish(qid, 806), [0])


if __name__ == '__main__':
    run_cases(BarRecovery)
