"""Mansion story: real shop, quest requests, native corpses, passages and old saves."""
import json
import random
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import combat
import battle_balance
import inventory
import items
import mobs
import progression
import quests
import server
import travel
import world
from test_bar_recovery import BarRecovery
from test_caravans import ClockLoop
from testkit import run_cases


class Roll(random.Random):
    def random(self): return .1


class MansionRoute(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BarRecovery.asyncSetUp
    asyncTearDown = BarRecovery.asyncTearDown
    at = BarRecovery.at
    entered = BarRecovery.entered
    npc = BarRecovery.npc
    take = BarRecovery.take

    def visit(self, place, actor=None):
        self.at(place)
        self.s.on_map = False
        cell = world.cell_of(place)
        if cell:
            self.s.gx, self.s.gy = cell
        if actor is not None:
            self.s.pos = self.s.room.npc(self.npc(actor))[0]

    def accept(self, kind, actor):
        qid, acks = self.take(kind, actor)
        self.assertEqual(acks, [0], kind)
        return qid

    def finish(self, qid, actor):
        self.frames.clear()
        self.s.pos = self.s.room.npc(self.npc(actor))[0]
        self.s.cmd_q_co(dict(mob=self.npc(actor), q_id=qid, obj_idx=0))
        return [p['res'] for c,p in self.frames if c == 'cmdAck']

    def complete(self, kind, actor, receiver=None):
        qid = self.accept(kind, actor)
        self.assertEqual(self.finish(qid, receiver or actor), [0], kind)
        return qid

    def checkpoint(self, kind):
        self.store.finish_quest(0, self.s.char_id, kind)
        self.s._quest_status_snapshot = None

    def kill_collect(self, kind, *, expected=None):
        rc = combat.room_combat(self.s.room, self.store)
        victim = next(m for m in rc.mobs.values() if m.type_id == kind and m.alive)
        self.s.pos = victim.cell
        clock = ClockLoop()
        with patch.object(combat, 'RNG', Roll(7)), \
                patch('asyncio.get_running_loop', return_value=clock):
            rc.kill(victim, self.s.combat)
            self.s.cmd_ss_create(dict(s_type=0, target=victim.cell))
            self.s.cmd_ss_upd(dict(s_status=3))
        if expected is not None:
            self.assertEqual(self.s.inv.bag_pieces().get(expected), 1)
        self.s.count_bag()

    def staircase(self, side, expected):
        loc = self.s.loc
        self.s.pos = next(c for c,s in travel.exit_sides(loc).items() if s == side)
        target = travel.plan_exit(loc, self.s.pos, self.s.gx, self.s.gy)
        self.assertEqual(target.loc_id, expected)
        self.s.cmd_chWorld(dict(to=1))
        self.assertEqual(self.s.loc.id, expected)

    async def test_level_nine_can_damage_every_required_mansion_story_opponent(self):
        character = progression.Character()
        character.set_skill(progression.SHOOTING, 9)
        shooter = NS(is_player=True, character=lambda: character)
        for kind, expected_level in ((1414, 10), (1413, 11), (1412, 11)):
            with self.subTest(kind=kind):
                stats = mobs.stats(kind)
                self.assertEqual(stats.level, expected_level)
                target = NS(is_player=False, stats=stats, armor=lambda: stats.armor)
                # The real ordinary PvE formula previously reduced 100 to 7
                # at level 9 against these level-12 quest actors.
                for stamina in (stats.sp_max, 0):
                    hp, sp = battle_balance.split(shooter, target, 100, 1, False,
                                                   stamina, ordinary=True)
                    self.assertEqual(hp + sp, 100 if expected_level == 10 else 36)
                    if stamina == 0:
                        self.assertEqual(hp, 100 if expected_level == 10 else 36)

    async def test_native_full_story_without_lockpick_gate_and_one_safe_reward(self):
        # A real normal shop purchase; no quest ingredient is admin-given.
        self.visit(187)
        trader = next((eid,n) for eid,n in self.s.room.npcs.items()
                      if n.root == world.TRADER and 25485 in items.stock_for(n.type_id, 187))
        eid, actor = trader
        self.s.pos = actor.cell
        self.s.inv.open_trade(dict(target=eid))
        stock = items.stock_for(actor.type_id, 187)
        self.frames.clear()
        self.s.inv.buy(dict(obj=format(stock.index(25485), 'x'), param=1), inventory.UPD_BUY)
        self.assertEqual([p['res'] for c,p in self.frames if c == 'cmdAck'], [0])
        self.assertEqual(self.s.inv.bag_pieces().get(25485), 1)
        purse = self.store.money(self.s.char_id)
        self.visit(188, 1415)
        self.complete(450, 1415)
        route = self.accept(451, 1415)
        self.assertEqual(self.finish(route, 1394), [0])
        self.assertEqual(self.s.loc.id, 671)
        self.assertNotIn(3770, self.s.inv.bag_pieces())
        self.assertFalse(self.store.quest_done(self.s.char_id, 452))
        news = self.accept(453, 1416)
        self.assertEqual(self.finish(news, 1262), [0])
        self.assertEqual(self.s.loc.id, 188)
        self.complete(454, 1415)
        poison = self.accept(455, 1415)
        self.visit(220)
        self.kill_collect(1411, expected=3765)
        self.visit(188, 1415)
        self.assertEqual(self.finish(poison, 1415), [0])
        self.complete(456, 1415)
        self.assertEqual(self.s.loc.id, 671)
        self.complete(457, 1264)
        self.assertNotIn(3765, self.s.inv.bag_pieces())
        self.complete(458, 1395)
        self.assertEqual(self.s.loc.id, 188)
        self.complete(459, 1415)
        mine = self.accept(460, 1415)
        self.visit(220)
        self.kill_collect(1412, expected=3766)
        self.visit(188, 1415)
        self.assertEqual(self.finish(mine, 1415), [0])
        self.assertEqual(self.s.loc.id, 672)
        self.complete(461, 1417)
        self.assertNotIn(3766, self.s.inv.bag_pieces())
        self.assertEqual(self.s.loc.id, 219)
        remaining = self.accept(462, 1415)
        for _ in range(6):
            self.kill_collect(1414)
        self.assertEqual(self.finish(remaining, 1415), [0])
        self.assertEqual(self.s.loc.id, 188)
        assault = self.accept(463, 1415)
        self.complete(464, 1394)
        self.assertEqual(self.s.loc.id, 671)
        safe = self.accept(467, 1419)
        self.staircase('b', 1038)
        self.kill_collect(1413, expected=3767)
        self.assertEqual(self.finish(assault, 1418), [0])
        ending = self.accept(466, 1418)
        self.staircase('a', 671)
        self.assertEqual(self.finish(safe, 1419), [0])
        self.assertNotIn(3767, self.s.inv.bag_pieces())
        paid = self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(safe, 1419), [0])
        self.assertEqual(self.store.money(self.s.char_id), paid)
        self.complete(465, 1262)
        self.assertEqual(self.s.loc.id, 188)
        self.assertEqual(self.finish(ending, 1415), [0])
        # All existing cash rewards; no new lockpick charge/reward.
        self.assertEqual(self.store.money(self.s.char_id), (purse[0]+39000, purse[1]))
        self.assertTrue(all(self.store.quest_done(self.s.char_id, q)
                            for q in (450,451,453,454,455,456,457,458,459,460,461,462,463,466,467)))

    async def test_entry_garden_body_safe_and_stairs_are_reachable_in_their_components(self):
        house = world.location(671)
        outside = world.location(188)
        main = travel.plan_quest_way(outside, 451, 5861, 1835)
        garden = travel.plan_quest_way(outside, 456, 5861, 1835)
        for start, actors in ((main.pos, (1416,1262,1419)), (garden.pos, (1264,1395))):
            for actor in actors:
                cell = next(c for c,t in house.spawns if t == actor)
                path = mobs.find_path(house, start,
                    lambda c: progression.within_reach(c, cell, house.width, house.height),
                    {c for c,t in house.spawns}, limit=house.width*house.height)
                self.assertTrue(path, (start, actor))
        stairs = {c for c,s in travel.exit_sides(house).items() if s == 'b'}
        path = mobs.find_path(house, main.pos, lambda c:c in stairs,
                             {c for c,t in house.spawns}, limit=house.width*house.height)
        self.assertTrue(path)
        upper = travel.plan_exit(house, path[-1], 5861, 1835)
        self.assertEqual(upper.loc_id, 1038)
        scene = world.location(upper.loc_id)
        for actor in (1413,1418):
            cell = next(c for c,t in scene.spawns if t == actor)
            path = mobs.find_path(scene, upper.pos,
                lambda c:progression.within_reach(c,cell,scene.width,scene.height),
                {c for c,t in scene.spawns}, limit=scene.width*scene.height)
            self.assertTrue(path, actor)

    async def test_old_451_or_452_progress_can_return_and_finish_body_stage(self):
        for index, old_progress in enumerate((451, 452)):
            self.s = self.case.players[index]
            self.frames = self.s.writer.frames
            self.s.enter_location = self.entered
            self.s.hold_line = lambda *_: None
            self.s.cancel_travel = lambda: None
            self.checkpoint(old_progress)
            self.visit(188, 1394)
            self.complete(464, 1394)
            self.assertEqual(self.s.loc.id, 671)
            self.complete(453, 1416, 1262)
            self.assertEqual(self.s.loc.id, 188)
            self.assertTrue(self.store.quest_done(self.s.char_id, old_progress))

    async def test_optional_legacy_lockpick_source_is_half_and_exit_does_not_gate_main(self):
        self.visit(671, 1262)
        self.checkpoint(451)
        qid = self.accept(452, 1262)
        self.assertNotEqual(self.finish(qid, 1262), [0])
        wanted = quests.wanted_things(self.store, self.s.char_id, {})
        self.assertIn(3770, wanted)
        self.assertIn((3770, .5), mobs.quest_table(1411))
        self.visit(220)
        self.kill_collect(1411, expected=3770)
        self.visit(671, 1262)
        self.assertEqual(self.finish(qid, 1262), [0])
        self.assertEqual(self.s.loc.id, 188)
        self.assertNotIn(3770, self.s.inv.bag_pieces())

    async def test_lost_poison_and_mine_recover_only_before_their_consumer(self):
        for producer, consumer, thing, loc, npc, prerequisite in (
                (455,457,3765,671,1264,456), (460,461,3766,672,1417,460)):
            self.checkpoint(producer)
            if prerequisite != producer:
                self.checkpoint(prerequisite)
            self.visit(loc, npc)
            qid = self.accept(consumer, npc)  # Existing take path performs recovery.
            self.assertEqual(self.s.inv.bag_pieces().get(thing), 1)
            self.s.recover_lost_intermediates(consumer)
            self.assertEqual(self.s.inv.bag_pieces().get(thing), 1)
            self.assertEqual(self.finish(qid, npc), [0])
            self.s.recover_lost_intermediates(consumer)
            self.assertNotIn(thing, self.s.inv.bag_pieces())
            self.visit(loc, npc)
            self.assertNotEqual(self.finish(qid, npc), [0])

    async def test_owned_bank_or_old_mail_prevents_recovery_copy(self):
        self.checkpoint(455)
        self.checkpoint(456)
        self.visit(671, 1264)
        row = self.s.inv.create(3765, 1, slot=inventory.BANK)
        qid = self.accept(457, 1264)
        self.assertNotIn(3765, self.s.inv.bag_pieces())
        self.assertNotEqual(self.finish(qid, 1264), [0])
        snapshot = dict(self.store.item(row['uniq']))
        self.store.delete_item(row['uniq'])
        mail_id = self.store.mail_send(self.s.char_id, 0, 0, 'legacy', '', 0, 0, json.dumps([snapshot]))
        self.s.recover_lost_intermediates(457)
        self.assertNotIn(3765, self.s.inv.bag_pieces())
        self.store.db.execute('DELETE FROM mail WHERE id=?', (mail_id['id'],))
        self.store.db.commit()
        self.s.recover_lost_intermediates(457)
        self.assertEqual(self.s.inv.bag_pieces().get(3765), 1)

    async def test_existing_paid_map_service_supplies_shovel_and_all_five_real_digs_work(self):
        # This is the existing gold-funded alternative to Syan's unavailable
        # fifteen-coin route. Currency is fixture funding, not a new reward.
        self.store.set_money(self.s.char_id, 1000000, 100)
        self.s.char.afro, self.s.char.gold = 1000000, 100
        digs = ((260,68,2096,5504), (261,146,2097,5505), (263,139,2099,5507),
                (265,262,2101,5509), (266,189,2102,5510))
        for kind, place, npc, map_id in digs:
            self.visit(255, 6511)
            qid = self.accept(250, 6511)
            self.frames.clear()
            self.s.cmd_q_co(dict(mob=self.npc(6511), q_id=qid,
                                obj_idx=quests.get(250).rew_obj.index(map_id)))
            self.assertEqual([p['res'] for c,p in self.frames if c == 'cmdAck'], [0])
            self.assertEqual(self.s.inv.bag_pieces().get(map_id), 1)
            self.assertEqual(self.s.inv.bag_pieces().get(3191), 1)
            self.visit(place, npc)
            work = self.accept(kind, npc)
            before = self.s.inv.bag_pieces().get(6152, 0)
            with patch.object(quests, 'RNG', Roll(7)):
                self.assertEqual(self.finish(work, npc), [0])
            self.assertNotIn(map_id, self.s.inv.bag_pieces())
            self.assertNotIn(3191, self.s.inv.bag_pieces())
            self.assertEqual(self.s.inv.bag_pieces().get(6152, 0), before+10)
            paid = self.store.money(self.s.char_id)
            self.assertNotEqual(self.finish(work, npc), [0])
            self.assertEqual(self.store.money(self.s.char_id), paid)
        self.assertEqual(self.store.money(self.s.char_id), (1000000,0))


if __name__ == '__main__':
    run_cases(MansionRoute)
