"""Exercise reported quest chains against real tables and transactional handlers."""
import os
import random
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

os.environ['LAVA_DB'] = ':memory:'
os.environ.pop('LAVA_DB_URL', None)
import accounts
import inventory
import mobs
import progression
import quests
import rooms
import server
import travel
import world
from test_quest_state import session
from testkit import run_cases


class ReleaseQuests(unittest.TestCase):
    def test_garden_entrance_reaches_fridge_without_using_the_main_house_component(self):
        house = world.location(671)
        fridge = next(c for c,t in house.spawns if t == 1264)
        corpse = next(c for c,t in house.spawns if t == 1416)
        garden = travel.plan_quest_way(world.location(188), 456, 5862, 1836)
        main = travel.plan_quest_way(world.location(188), 452, 5862, 1836)
        reaches = lambda start,target: mobs.find_path(house, start,
            lambda c: progression.within_reach(c,target,house.width,house.height),
            {c for c,t in house.spawns}, limit=house.width*house.height)
        path = reaches(garden.pos, fridge)
        self.assertTrue(path and progression.within_reach(path[-1],fridge,house.width,house.height))
        path = reaches(main.pos, corpse)
        self.assertTrue(path and progression.within_reach(path[-1],corpse,house.width,house.height))
        self.assertNotEqual(garden.pos, main.pos)
        back = travel.plan_quest_way(house, 458, 5862, 1836)
        self.assertEqual(back.loc_id, 188)

    def test_bad_explicit_return_pair_is_refused_instead_of_using_another_door(self):
        with self.assertRaises(travel.Refused):
            travel.door_arrival(world.location(671), 188, return_quest=999999)

    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.enterContext(patch.object(server, 'STORE', self.store))
        self.addCleanup(self.store.close)
        aid, _ = self.store.register('releasequest', 'local-secret')
        self.cid, _ = self.store.create_character(aid, 'releasequest', 0, '1')
        self.s = session(self.store, level=20, char_id=self.cid)
        self.s.char = progression.Character.load(self.store, self.cid)
        for skill in self.s.char.skill:
            skill[0] = 20
        self.s.char.afro = 100000
        self.s.char.recalc()
        self.s.char.save(self.store)
        self.s.active = self.store.character(self.cid)
        self.s.transport, self.s.closed, self.s.room = None, False, None
        self.s.gx, self.s.gy = 0, 0
        self.s.fee_shown, self.s.skill_shown = {}, {}
        self.frames, self.moves = [], []
        self.s.send = lambda cmd, **p:self.frames.append((cmd,p))
        self.s.over_weight = lambda *_args:False
        self.s.hand_in_way = lambda *args:self.moves.append(args)

    def at(self, loc, npc):
        self.s.loc = world.location(loc)
        self.s.npc_type = lambda _eid:npc

    def give(self, type_id, count=1, slot=inventory.BAG):
        fields = inventory.new_fields(type_id, count)
        root = fields.pop('root')
        fields['slot'] = slot
        return self.store.create_item(self.cid, type_id, root, **fields)

    def done(self, type_id):
        self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                              (self.cid,type_id,1))
        self.store.db.commit()
        self.s._quest_status_snapshot = None

    def take(self, type_id, npc):
        self.frames.clear()
        self.s.cmd_q_st(dict(mob=1,q_idx=quests.given_by(npc).index(type_id)))
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
        return next(r['q_id'] for r in self.store.quests(self.cid) if r['type']==type_id)

    def hand_in(self, qid):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=1,q_id=qid,obj_idx=0))
        return [p['res'] for c,p in self.frames if c=='cmdAck']

    def test_shovel_requires_note_in_bag_and_rewards_once(self):
        self.at(107,2011)
        self.give(5512,slot=inventory.BANK)
        qid=self.take(258,2011)
        self.assertEqual(self.hand_in(qid),[server.RES_NOT_READY])
        self.assertNotIn(3191,self.s.inv.bag_pieces())
        self.give(5512)
        self.assertEqual(self.hand_in(qid),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
        self.assertNotIn(5512,self.s.inv.bag_pieces())
        self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH])
        self.assertEqual(self.s.inv.bag_pieces().get(3191),1)

    def test_door_requires_prior_quest_and_lockpick_and_commits_before_way(self):
        self.at(188,1394)
        self.assertFalse(self.s.quest_available(quests.get(452)))
        self.done(451)
        qid=self.take(452,1394)
        self.assertEqual(self.hand_in(qid),[server.RES_NOT_READY])
        self.assertEqual(self.moves,[])
        self.give(3770)
        self.assertEqual(self.hand_in(qid),[0])
        self.assertIsNone(self.store.quest(qid))
        self.assertNotIn(3770,self.s.inv.bag_pieces())
        self.assertEqual(len(self.moves),1)
        self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH])

    def test_door_chain_obtains_lockpick_from_an_actual_manticore_spawn(self):
        self.at(188,1415)
        self.give(25485)
        first=self.take(450,1415)
        self.assertEqual(self.hand_in(first),[0])
        second=self.take(451,1415)
        self.at(188,1394)
        self.assertEqual(self.hand_in(second),[0])
        third=self.take(452,1394)
        base=rooms.Room(world.location(220), rooms.IdAllocator(), server.MOB_TYPES)
        self.assertTrue(any(npc.type_id==1411 and npc.root==world.MOB for npc in base.npcs.values()))
        rng=random.Random(7)
        for _ in range(20):
            wanted=quests.wanted_things(self.store,self.cid,self.s.inv.bag_pieces())
            for t,n in mobs.loot_for(mobs.stats(1411),rng,wanted,loc_id=220,killer_level=20):
                if t==3770:
                    self.s.inv.give_pieces(t,n)
            if self.s.inv.bag_pieces().get(3770):
                break
        self.assertEqual(self.s.inv.bag_pieces().get(3770),1)
        self.assertNotIn(3770,quests.wanted_things(self.store,self.cid,self.s.inv.bag_pieces()))
        self.assertEqual(self.hand_in(third),[0])
        self.assertEqual(len(self.moves),1)
        self.assertEqual(travel.quest_way(self.s.loc,452)['target_loc_id'],671)
        self.assertEqual(self.hand_in(third),[server.RES_NO_SUCH])
        self.assertEqual(len(self.moves),1)

    def test_sorcerer_note_really_opens_the_wifes_shovel_exchange(self):
        self.at(105,2010)
        qid=self.take(257,2010)
        self.assertEqual(self.hand_in(qid),[server.RES_NOT_READY])
        self.give(46652,15)  # exchange input; acquisition of 15 coins is a separate audit
        self.assertEqual(self.hand_in(qid),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(5512),1)
        self.at(107,2011)
        shovel=self.take(258,2011)
        self.assertEqual(self.hand_in(shovel),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
        self.assertNotIn(5512,self.s.inv.bag_pieces())

    def test_journal_assembly_is_available_after_231_and_consumes_four_parts_once(self):
        self.at(35,106)
        self.done(231)
        self.assertTrue(self.s.quest_available(quests.get(232)))
        qid=self.take(232,106)
        for part in (416,417,418):
            self.give(part)
        self.assertEqual(self.hand_in(qid),[server.RES_NOT_READY])
        self.give(419)
        self.assertEqual(self.hand_in(qid),[0])
        self.assertTrue(all(t not in self.s.inv.bag_pieces() for t in (416,417,418,419)))
        self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH])
        self.assertFalse(self.s.quest_available(quests.get(232)))

    def test_paid_dongola_abri_ride_preserves_pass_and_charges_once_per_trip(self):
        self.at(49,156)
        self.s.char.afro,self.s.char.gold=200,7
        self.s.char.save(self.store)
        self.give(6547)
        before=self.s.inv.bag_pieces()
        q=quests.get(18100)
        self.assertTrue(q.service)
        self.assertEqual(q.loc,quests.get(282).loc)
        self.assertEqual(q.wants(),[])
        self.assertEqual((q.cost_afro,q.cost_gold,q.pays),(100,0,False))
        self.assertEqual(quests.get(282).wants(),[(6547,1)])
        self.assertEqual(travel.quest_way(self.s.loc,18100)['target_loc_id'],187)
        for remaining in (100,0):
            qid=self.take(18100,156)
            self.assertEqual(self.store.money(self.cid),(remaining+100,7))
            self.assertEqual(self.hand_in(qid),[0])
            self.assertEqual(self.store.money(self.cid),(remaining,7))
            self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH])
            self.assertEqual(self.store.money(self.cid),(remaining,7))
        self.assertEqual(len(self.moves),2)
        self.assertEqual(self.s.inv.bag_pieces(),before)
        exported=quests.strings()
        self.assertTrue(all(exported.get(key) for key in q.string_ids()))
        self.assertIn('100 афро',exported[q.string_id(quests.START)])

    def test_paid_trip_refuses_insufficient_afro_even_with_a_pass(self):
        self.at(49,156)
        self.s.char.afro,self.s.char.gold=99,100
        self.s.char.save(self.store)
        self.give(6547)
        before=self.s.inv.bag_pieces()
        qid=self.take(18100,156)
        self.assertEqual(self.hand_in(qid),[server.RES_NO_MONEY])
        self.assertEqual(self.store.money(self.cid),(99,100))
        self.assertEqual(self.s.inv.bag_pieces(),before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.moves,[])

    def test_existing_pass_routes_still_take_only_the_requested_pass(self):
        for loc,npc,qtype,ticket,target in ((49,156,282,6547,187),(187,1179,281,6546,49)):
            with self.subTest(quest=qtype):
                self.at(loc,npc)
                self.s.char.afro,self.s.char.gold=0,0
                self.s.char.save(self.store)
                self.give(ticket)
                qid=self.take(qtype,npc)
                self.assertEqual(self.hand_in(qid),[0])
                self.assertEqual(self.store.money(self.cid),(0,0))
                self.assertNotIn(ticket,self.s.inv.bag_pieces())
                self.assertEqual(travel.quest_way(self.s.loc,qtype)['target_loc_id'],target)

    def test_abri_dongola_cash_route_still_charges_100_without_consuming_pass(self):
        self.at(187,1179)
        self.s.char.afro,self.s.char.gold=100,3
        self.s.char.save(self.store)
        self.give(6546)
        q=quests.get(275)
        self.assertEqual((q.cost_afro,q.cost_gold,q.wants()),(100,0,[]))
        qid=self.take(275,1179)
        self.assertEqual(self.hand_in(qid),[0])
        self.assertEqual(self.store.money(self.cid),(0,3))
        self.assertEqual(self.s.inv.bag_pieces().get(6546),1)
        self.assertEqual(travel.quest_way(self.s.loc,275)['target_loc_id'],49)

    def test_unfulfilled_paid_trip_returns_fare_once(self):
        self.at(49,156)
        self.s.char.afro,self.s.char.gold=100,3
        self.s.char.save(self.store)
        qid=self.take(18100,156)
        self.s.way,self.s.way_quest=None,None
        self.s.on_map=False
        self.s.combat=NS(dead=False)
        self.s.hold_line=lambda _verb:None
        self.s.say=lambda _text:None
        self.s.hand_in_way=server.Session.hand_in_way.__get__(self.s)
        plan=travel.plan_quest_way(self.s.loc,18100,0,0)
        # Precheck succeeds, but the destination becomes unavailable after commit.
        with patch.object(travel,'plan_quest_way',side_effect=[plan,travel.Refused('unavailable')]):
            self.assertEqual(self.hand_in(qid),[0])
        self.assertEqual(self.store.money(self.cid),(100,3))
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH])
        self.assertEqual(self.store.money(self.cid),(100,3))

    def test_paid_ride_cannot_be_taken_at_another_location_or_npc(self):
        self.at(187,156)
        self.s.cmd_q_st(dict(mob=1,q_idx=quests.given_by(156).index(18100)))
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[server.RES_NOT_AVAILABLE])
        self.assertFalse(self.store.quests(self.cid))

    def test_gold_services_require_level_three_for_new_and_old_active_quests(self):
        for qtype in (9, 10, *range(301, 308)):
            with self.subTest(quest=qtype):
                q = quests.get(qtype)
                self.assertEqual(q.level, 3)
                self.at(612 if qtype == 9 else 36, q.give[0])
                for item, number in q.wants():
                    self.give(item, number)
                for skill in self.s.char.skill:
                    skill[0] = 0
                self.s.char.recalc()
                before = (self.store.money(self.cid), self.s.inv.bag_pieces())
                for level in (0, 2):
                    self.s.char.set_skill(progression.SHOOTING, level)
                    self.assertFalse(self.s.quest_available(q))
                    self.frames.clear()
                    self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(q.give[0]).index(qtype)))
                    self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'],
                                     [server.RES_NOT_AVAILABLE])
                progress = q.bag_progress(self.s.inv.bag_pieces())
                qid = self.store.take_quest(self.cid, qtype, progress, q.is_complete(progress))
                self.assertFalse(self.s.quest_available(q))
                self.assertFalse(self.s.quest_available(q, self.s.quest_status_state(qtype)))
                self.assertEqual(self.hand_in(qid), [server.RES_NOT_AVAILABLE])
                self.assertEqual((self.store.money(self.cid), self.s.inv.bag_pieces()), before)
                self.assertIsNotNone(self.store.quest(qid))
                self.assertFalse(self.store.quest_done(self.cid, qtype))
                # Any skill reaching three is sufficient; no administrator
                # cancellation or second copy is needed for the old journal.
                self.s.char.set_skill(progression.MEDICINE, 3)
                self.assertTrue(self.s.quest_available(q))
                self.assertTrue(self.s.quest_available(q, self.s.quest_status_state(qtype)))
                self.assertEqual(self.hand_in(qid), [0])
                self.assertIsNone(self.store.quest(qid))

    def cinema_prefix(self):
        for qtype, loc, npc, given in ((208, 37, 1685, 3939), (209, 37, 1685, None),
                                       (210, 36, 49, None), (211, 70, 1691, None)):
            self.at(loc, npc)
            qid = self.take(qtype, npc)
            if given:
                self.give(given)
            dest, taker = ((36, 49) if qtype == 209 else
                           (70, 1691) if qtype == 210 else (37, 1685))
            self.at(dest, taker)
            self.assertEqual(self.hand_in(qid), [0])

    def test_cinema_one_drop_route_rewards_syringe_once(self):
        self.cinema_prefix()
        self.assertEqual(self.s.inv.bag_pieces().get(3957), 1)
        for qtype, loc, giver, taker in ((212, 37, 1685, 1692),
                                        (214, 70, 1691, 1691), (215, 37, 1685, 1685)):
            self.at(loc, giver)
            qid = self.take(qtype, giver)
            self.at(loc, taker)
            self.assertEqual(self.hand_in(qid), [0])
            self.assertEqual(self.hand_in(qid), [server.RES_NO_SUCH])
        self.assertEqual(self.s.inv.bag_pieces().get(3552), 1)
        self.assertFalse(self.s.quest_available(quests.get(218)))
        self.assertEqual(quests.recover_cinema(self.store, self.cid), [])
        self.assertIn('20', quests.get(215).texts[3])

    def test_cinema_two_drop_route_has_real_safe_passages_and_finishes(self):
        self.cinema_prefix()
        self.at(37, 1685)
        qid = self.take(213, 1685)
        self.at(37, 1692)
        self.assertEqual(self.hand_in(qid), [0])
        self.at(70, 1691)
        qid = self.take(216, 1691)
        self.assertEqual(self.hand_in(qid), [0])
        destination = travel.plan_quest_way(self.s.loc, 216, 5967, 1727)
        self.assertEqual(destination.loc_id, 688)
        self.assertNotIn(destination.pos, world.location(688).obstacles)
        self.assertTrue(travel.no_map(688))
        self.at(688, 1691)
        qid = self.take(217, 1691)
        self.assertEqual(sum(t == 1694 for _cell, t in self.s.loc.spawns), 4)
        # A death/old save outside the ghost map must not strand this branch.
        self.at(70, 1691)
        again = self.take(216, 1691)
        self.assertEqual(self.s.inv.bag_pieces().get(3959), 1)
        self.assertEqual(self.hand_in(again), [0])
        self.at(688, 1691)
        for _ in range(4):
            quests.kill_progress(self.store, self.cid, 1694)
        self.assertEqual(self.hand_in(qid), [0])
        self.assertFalse(self.s.quest_available(quests.get(216)))
        back = travel.plan_quest_way(self.s.loc, 217, 5967, 1727)
        self.assertEqual(back.loc_id, 70)
        self.assertNotIn(back.pos, world.location(70).obstacles)
        self.at(70, 1691)
        qid = self.take(218, 1691)
        self.at(37, 1685)
        self.assertEqual(self.hand_in(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(3552), 1)
        self.assertFalse(self.s.quest_available(quests.get(215)))

    def test_cinema_lost_tokens_recover_once_without_duplication_or_final_reissue(self):
        for producer, consumer, token in ((211, 212, 3957), (212, 214, 3958), (213, 216, 3959)):
            with self.subTest(producer=producer):
                self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (self.cid,))
                self.store.db.execute('DELETE FROM items WHERE char_id=?', (self.cid,))
                self.done(producer)
                self.assertEqual(quests.recover_cinema(self.store, self.cid), [token])
                self.assertEqual(quests.recover_cinema(self.store, self.cid), [])
                row = next(r for r in self.store.items_of(self.cid) if r['type_id'] == token)
                self.store.update_item(row['uniq'], slot=inventory.BANK)
                self.assertEqual(quests.recover_cinema(self.store, self.cid), [])
                self.store.delete_item(row['uniq'])
                self.done(consumer)
                if consumer == 216:
                    self.done(217)  # Returning after a death remains possible until this step.
                self.assertNotIn(token, quests.recover_cinema(self.store, self.cid))
        self.done(218)
        self.assertEqual(quests.recover_cinema(self.store, self.cid), [])
        self.assertNotIn(3552, self.s.inv.bag_pieces())
        for qtype in (215, 216, 218):
            q = quests.get(qtype)
            self.assertFalse(self.s.quest_available(q))
            self.assertFalse(self.s.quest_available(q, self.s.quest_status_state(qtype)))

    def test_cinema_duplicate_journal_and_conflicting_active_branch_are_repaired(self):
        self.done(211)
        self.done(212)
        for t in (211, 213, 216):
            self.store.take_quest(self.cid, t, {}, False)
        quests.recover_cinema(self.store, self.cid)
        self.assertEqual(self.store.quests(self.cid), [])
        self.assertEqual(self.s.inv.bag_pieces().get(3958), 1)

    def test_cinema_recovery_rolls_back_items_and_journal_together(self):
        self.done(211)
        qid = self.store.take_quest(self.cid, 211, {}, True)
        before = [dict(r) for r in self.store.quests(self.cid)]
        with patch.object(self.store, 'create_item', side_effect=RuntimeError('storage failure')):
            with self.assertRaises(RuntimeError):
                quests.recover_cinema(self.store, self.cid)
        self.assertEqual([dict(r) for r in self.store.quests(self.cid)], before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertNotIn(3957, self.s.inv.bag_pieces())

    def test_nubian_return_remains_closed_from_level_three_even_if_taken_earlier(self):
        self.at(41, 30)
        q = quests.get(44)
        self.assertEqual(q.max_level, 2)
        for skill in self.s.char.skill:
            skill[0] = 0
        self.s.char.set_skill(progression.SHOOTING, 2)
        self.assertTrue(self.s.quest_available(q))
        qid = self.take(q.type, 30)
        self.s.char.set_skill(progression.SHOOTING, 3)
        self.assertFalse(self.s.quest_available(q))
        self.assertEqual(self.hand_in(qid), [server.RES_NOT_AVAILABLE])
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.moves, [])


if __name__ == '__main__':
    run_cases(ReleaseQuests)
