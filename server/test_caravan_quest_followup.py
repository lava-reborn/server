"""Approved cargo pools and reported errands through native quest/loot handlers."""
import random
import unittest
from unittest.mock import patch

import barter
import battle_balance
import caravan_cargo
import combat
import gold_trade
import inventory
import items
import mobs
import names
import orig_texts
import progression
import quests
import rooms
import server
import storage
import travel
import world
from test_release_battle import BattleFixes
from testkit import run_cases


class QuestFollowup(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store, self.rc = self.case.store, self.case.rc
        self.frames = self.s.writer.frames
        self.s.over_weight = lambda *_: False
        self.s.hand_in_way = lambda *_: None

    async def asyncTearDown(self):
        for bag in self.rc.loot.values():
            if bag.expiry:
                bag.expiry.cancel()
        await self.case.asyncTearDown()

    def at(self, place, npc):
        loc = world.location(place)
        cell = next(cell for cell, t in loc.spawns if t == npc)
        self.s.loc = self.case.room.loc = loc
        self.s.pos = cell
        self.case.room.npcs = {500: rooms.NPC(cell, npc, world.COMMONER)}

    def take(self, kind):
        self.frames.clear()
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(self.s.npc_type(500)).index(kind)))
        self.assertEqual(self.acks(), [0], kind)
        return next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == kind)

    def acks(self):
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def finish(self, qid):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=qid, obj_idx=0))
        return self.acks()

    def done(self, kind):
        self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                              (self.s.char_id, kind, 1))
        self.store.db.commit()
        self.s._quest_status_snapshot = None

    def collect(self, mob_type, wanted_item, seed=3, place=None):
        rng = random.Random(seed)
        if place is not None:
            native=rooms.Room(world.location(place),rooms.IdAllocator(),server.MOB_TYPES)
            source=next(n for n in native.npcs.values() if n.type_id==mob_type and n.root==world.MOB)
            self.s.loc=self.case.room.loc=native.loc
            self.s.pos=source.cell
        self.assertIn(mob_type,server.MOB_TYPES)
        for _ in range(150):
            wanted = quests.wanted_things(self.store, self.s.char_id, self.s.inv.bag_pieces())
            target=mobs.Mob(999,mob_type,self.s.pos)
            target.quest_wants=self.rc.quest_wants(target,self.s.combat)
            self.assertIn(wanted_item,target.quest_wants)
            target.loot_level=20
            target.loot_multiplier=0
            target.scanner_multiplier=3
            with patch.object(combat,'RNG',rng):
                rows=self.rc.drop_loot(target)
            if rows:
                self.rc.add_to_bag(self.s.pos,rows)
                self.s.combat.open_loot(dict(target=self.s.pos))
                self.s.cmd_ss_upd(dict(s_status=3))
            self.s.count_bag()
            if wanted_item in self.s.inv.bag_pieces():
                self.assertNotIn(wanted_item, quests.wanted_things(
                    self.store, self.s.char_id, self.s.inv.bag_pieces()))
                return
        self.fail('Missing quest drop: %s' % wanted_item)

    async def test_native_water_chain_from_huxley_through_stone_root_and_water(self):
        # All prior steps handed in in order, not a pre-completed journal.
        steps = [(564,261,5766,261,5766), (565,261,5766,284,2193),
                 (566,284,2193,285,2194), (567,285,2194,285,2194),
                 (568,285,2195,284,2193), (569,284,2193,284,2193)]
        for kind, start, giver, end, taker in steps:
            self.at(start,giver)
            qid=self.take(kind)
            self.at(end,taker)
            self.assertEqual(self.finish(qid),[0],kind)
        for kind, drop in ((570,5734),(571,5735)):
            self.at(284,2193)
            qid=self.take(kind)
            self.assertNotEqual(self.finish(qid),[0])
            camp=rooms.Room(world.location(88 if kind==570 else 92),
                            rooms.IdAllocator(),server.MOB_TYPES)
            source=next(n.type_id for n in camp.npcs.values() if n.root==world.MOB
                        and any(obj==drop for obj,_chance in quests.quest_drops(n.type_id)))
            # Runtime filler slots count as real fighters; the XML alone is insufficient.
            self.collect(source,drop,place=camp.loc.id)
            self.at(284,2193)
            self.assertEqual(self.finish(qid),[0])
        self.at(284,2193)
        qid=self.take(572)
        self.at(251,6516)
        self.assertEqual(self.finish(qid),[0])
        qid=self.take(573)
        self.assertEqual(self.finish(qid),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(5736),1)
        self.at(284,2193)
        qid=self.take(574)
        self.assertNotEqual(self.finish(qid),[0])
        self.collect(857,2265,place=189)
        self.at(284,2193)
        self.assertEqual(self.finish(qid),[0])
        self.assertNotIn(5736,self.s.inv.bag_pieces())
        self.assertNotIn(2265,self.s.inv.bag_pieces())
        self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[])
        self.at(285,2195)
        qid=self.take(575)
        self.at(284,2193)
        self.assertEqual(self.finish(qid),[0])
        self.assertNotIn(5738,self.s.inv.bag_pieces())
        self.assertNotEqual(self.finish(qid),[0])

    async def test_legacy_missing_stone_recovery_no_extra_reward_or_other_item_loss(self):
        self.done(573)
        self.at(284,2193)
        self.s.inv.give_pieces(2265,1)
        self.s.inv.give_pieces(41,3)
        before=self.store.money(self.s.char_id)
        qid=self.take(574)
        self.assertEqual(self.s.inv.bag_pieces().get(5736),1)
        self.assertTrue(any(c=='ss_obj_status' for c,_ in self.frames))
        for _ in range(3):
            self.s.recover_water_stone()
        self.assertEqual(self.s.inv.bag_pieces().get(5736),1)
        self.assertEqual(self.finish(qid),[0])
        self.assertNotEqual(self.finish(qid),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(41),3)
        self.assertEqual(self.store.money(self.s.char_id),before)
        self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[])

    async def test_stone_recovery_checks_all_storage_and_rolls_back(self):
        self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[])
        self.done(573)
        for slot in (inventory.BAG,inventory.BANK):
            self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[5736])
            row=next(r for r in self.store.items_of(self.s.char_id) if r['type_id']==5736)
            self.store.update_item(row['uniq'],slot=slot)
            self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[])
            self.store.delete_item(row['uniq'])
        with self.assertRaises(RuntimeError):
            with storage.atomic(self.store.db):
                self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[5736])
                raise RuntimeError('failed transaction')
        self.assertFalse(any(r['type_id']==5736 for r in self.store.items_of(self.s.char_id)))
        self.assertFalse(combat.drops_on_death(5736))
        self.assertFalse(barter.tradable(5736))
        self.assertFalse(gold_trade.auctionable(5736))
        self.assertEqual(gold_trade.afro_sale_unit(5736,items.params_of(5736)),0)

    async def test_active_soap_and_rope_survive_gray_cutoff_without_extra_loot(self):
        self.at(104,1657)
        qid=self.take(219)
        self.collect(695,3940,place=120)
        # Native level-seven valuable carriers retain their existing table.
        carrier=next(int(t) for t,info in mobs.TYPES.items()
                     if info['role']=='mob' and info['level']==7 and info['spawn_locations']
                     and mobs.stats(int(t)).level==7)
        self.collect(carrier,6942)
        self.at(104,1657)
        self.assertEqual(self.s.inv.bag_pieces().get(3940),1)
        self.assertEqual(self.s.inv.bag_pieces().get(6942),1)
        before=self.store.money(self.s.char_id)[0]
        self.assertEqual(self.finish(qid),[0])
        self.assertEqual(self.store.money(self.s.char_id)[0],before+300)
        self.assertNotEqual(self.finish(qid),[0])
        for kind in (695,carrier):
            self.assertEqual(mobs.loot_for(mobs.stats(kind),random.Random(1),(),
                                          killer_level=20,multiplier=0),[])

    async def test_optional_lockpick_exit_uses_real_legacy_source(self):
        self.done(451)
        self.at(671,1262)
        qid=self.take(452)
        self.collect(1411,3770,place=220)
        self.at(671,1262)
        self.assertEqual(self.finish(qid),[0])
        self.assertNotEqual(self.finish(qid),[0])
        self.assertEqual(quests.strings()[quests.get(452).string_id(quests.START)],
                         orig_texts.quests()[452]['start'])
        self.assertEqual(travel.quest_way(world.location(671), 452)['target_loc_id'], 188)


class CamelPools(unittest.TestCase):
    def test_exact_native_profiles_without_touching_other_creatures(self):
        expected={1949:(3000,350),1950:(6000,700),1951:(12000,1000),1952:(18000,1500)}
        self.assertEqual(caravan_cargo.CAMEL_VITALS,expected)
        for kind,pools in expected.items():
            self.assertEqual((mobs.stats(kind).hp_max,mobs.stats(kind).sp_max),pools)
            scaled=mobs.MobStats(kind)
            battle_balance.configure_mob(scaled,health_scale=2,site=True)
            self.assertEqual((scaled.hp_max,scaled.sp_max),tuple(2*n for n in pools))
            spawned=mobs.Mob(999,kind,0)
            self.assertEqual((spawned.hp,spawned.sp),pools)
        self.assertNotIn(816,caravan_cargo.CAMEL_VITALS)  # Quest camel remains.


if __name__=='__main__':
    run_cases(QuestFollowup,CamelPools)
