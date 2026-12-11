"""Veterans recycle real low-level caravan drops at native mountain benches."""
import copy
import os
import random
import unittest
from unittest.mock import patch

os.environ['LAVA_DB']=':memory:'
os.environ.pop('LAVA_DB_URL',None)

from testkit import run_cases
import caravan_loot
import combat
import craft
import inventory
import items
import mobs
import progression
import quests
import rooms
import server
import world
from test_caravan_loot import FixedRandom
from test_release_battle import BattleFixes


class SalvageConditions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=BattleFixes();await self.case.asyncSetUp()
        self.s=self.case.players[0];self.store=self.case.store;self.rc=self.case.rc
        self.s.over_weight=lambda *_:False
        self.s.hand_in_way=lambda *_:None

    async def asyncTearDown(self):
        for bag in self.rc.loot.values():
            if bag.expiry:bag.expiry.cancel()
        await self.case.asyncTearDown()

    def acks(self):
        return[p['res']for c,p in self.s.writer.frames if c=='cmdAck']

    def level(self,level):
        for s in self.s.char.skill:s[0]=level
        self.s.char.recalc();self.s.char.set_spec(11,0);self.s.char.save(self.store)

    def bench(self,kind):
        q=quests.get(kind);npc=q.give[0]
        for loc in (599,624,625):
            room=rooms.Room(world.location(loc),rooms.IdAllocator(),server.MOB_TYPES)
            found=next(((eid,n)for eid,n in room.npcs.items()if n.type_id==npc),None)
            if found:break
        self.assertIsNotNone(found)
        self.s.loc=room.loc;self.s.room=room;self.s.pos=found[1].cell
        self.s.gx,self.s.gy=world.cell_of(loc)
        return found[0],npc

    async def test_real_random_low_tier_drops_pickup_then_recycle_at_eight_twelve_eighteen(self):
        for level,carrier,seed in ((8,1930,71),(12,1935,73),(18,1945,79)):
            with self.subTest(level=level,carrier=carrier):
                self.level(level)
                self.s.room=self.case.room;self.s.loc=self.case.room.loc;self.s.pos=0
                pool=caravan_loot.weapon_types(mobs.stats(carrier))
                # Randomly select among genuine low-tier candidates. At12/18
                # these were blocked solely by the player's old city cap.
                low=[t for t in pool if inventory.item_level(t)<=8]
                chosen=random.Random(seed).choice(low)
                target=mobs.Mob(999,carrier,self.s.pos)
                target.quest_wants=();target.blueprint_killer_level=level
                target.loot_multiplier=target.scanner_multiplier=1
                with patch.object(combat,'RNG',FixedRandom(.02,weapon=chosen)):
                    rows=self.rc.drop_loot(target)
                gun=next(r for r in rows if r['type_id']==chosen)
                self.assertEqual(gun['brk'],0)
                self.rc.add_to_bag(self.s.pos,rows)
                self.s.combat.open_loot(dict(target=self.s.pos))
                self.s.writer.frames.clear();self.s.cmd_ss_upd(dict(s_status=3))
                self.assertEqual(self.acks(),[0])
                self.assertEqual(self.store.item(gun['uniq'])['char_id'],self.s.char_id)
                self.s.cmd_ss_upd(dict(s_status=0))
                w,l=craft.salvageable(chosen)
                q=next(quests.get(t)for t in range(10500,10528)
                       if(s:=craft.salvage_of(quests.get(t)))['weapon']==w and s['levels'][0]<=l<=s['levels'][1])
                eid,npc=self.bench(q.type)
                self.s.writer.frames.clear();self.s.cmd_q_st(dict(mob=eid,q_idx=quests.given_by(npc).index(q.type)))
                self.assertEqual(self.acks(),[0])
                qid=next(r['q_id']for r in self.store.quests(self.s.char_id)if r['type']==q.type)
                before=self.s.inv.bag_pieces();money=self.store.money(self.s.char_id)
                skill=copy.deepcopy(self.s.char.skill[progression.INDUSTRY])
                rank,xp,_cap=self.s.char.spec[11]
                total_before=xp+sum(progression.spec_xp_max(i) for i in range(rank))
                self.s.writer.frames.clear();self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
                self.assertEqual(self.acks(),[0])
                self.assertIsNone(self.store.item(gun['uniq']))
                self.assertEqual(sum(self.s.inv.bag_pieces().get(t,0)-before.get(t,0)for t,_n,_w in q.rew_random),1)
                self.assertEqual(self.store.money(self.s.char_id),(money[0]-q.cost_afro,money[1]))
                self.assertEqual(self.s.char.skill[progression.INDUSTRY],skill)
                rank,xp,_cap=self.s.char.spec[11]
                total_after=xp+sum(progression.spec_xp_max(i) for i in range(rank))
                self.assertEqual(total_after-total_before,dict(q.rew_spec_xp)[11])
                after=self.s.inv.rows(),self.store.money(self.s.char_id)
                self.s.writer.frames.clear();self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
                self.assertNotEqual(self.acks(),[0])
                self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),after)

    async def test_unlearned_recycling_and_old_instance_after_forgetting_cannot_spend(self):
        self.level(18)
        self.s.inv.give_pieces(25566,1)
        row=next(r for r in self.s.inv.rows()if r['type_id']==25566)
        self.store.update_item(row['uniq'],brk=0)
        eid,npc=self.bench(10500)
        self.s.char.set_spec(11,-1);self.s.char.save(self.store)
        self.s.writer.frames.clear();self.s.cmd_q_st(dict(mob=eid,q_idx=quests.given_by(npc).index(10500)))
        self.assertNotEqual(self.acks(),[0])
        self.s.char.set_spec(11,0);self.s.char.save(self.store)
        self.s.writer.frames.clear();self.s.cmd_q_st(dict(mob=eid,q_idx=quests.given_by(npc).index(10500)))
        self.assertEqual(self.acks(),[0])
        qid=next(r['q_id']for r in self.store.quests(self.s.char_id)if r['type']==10500)
        self.s.char.set_spec(11,-1);self.s.char.save(self.store)
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.s.writer.frames.clear();self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
        self.assertNotEqual(self.acks(),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)

    def test_caravan_salvage_and_assembly_open_but_other_master_services_stay_closed(self):
        benches=[(quests.get(t),craft.salvage_of(quests.get(t)))for t in range(10500,10528)]
        for carrier in caravan_loot.BROKEN_WEAPON_CARRIERS:
            for gun in caravan_loot.weapon_types(mobs.stats(carrier)):
                w,l=craft.salvageable(gun)
                matching=[(q,spec) for q,spec in benches if spec['weapon']==w
                          and spec['levels'][0]<=l<=spec['levels'][1]]
                self.assertTrue(matching,(carrier,gun))
                city_min={'halfa':0,'abri':8,'dongola':9,'abu_hamed':16}
                minimum=min(city_min[spec['key'].split(':')[1]]for q,spec in matching)
                for level in (0,8,9,12,16,17,20):
                    self.assertEqual(any(q.level<=level and not q.over_cap(level)
                        and not quests.acquisition_blocked(q)and spec['weapon']==w
                        and spec['levels'][0]<=l<=spec['levels'][1]for q,spec in benches),
                        level>=minimum,(carrier,gun,level))
        assemblies=set()
        for kind,spec in craft.rows().items():
            q=quests.get(kind)
            if q and spec.get('family')=='assembly':
                self.assertEqual(quests.acquisition_blocked(q), items.acquisition_blocked(spec['gun']))
                assemblies.add(kind)
            elif q and spec.get('family')!='salvage'and quests.DISABLED_MOUNTAIN_TRAIL_NPCS.intersection(q.give+q.take):
                self.assertTrue(quests.acquisition_blocked(q))
        self.assertEqual(assemblies,quests.MOUNTAIN_ASSEMBLY_QUESTS)

    async def test_native_assembly_needs_every_part_and_cannot_pay_twice(self):
        q = quests.get(10600)
        self.level(8)
        eid, npc = self.bench(q.type)
        parts = [(t, n) for t, n, _mobs in q.objs]
        for type_id, count in parts[:-1]:
            self.s.inv.give_pieces(type_id, count)
        self.s.writer.frames.clear()
        self.s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(npc).index(q.type)))
        self.assertEqual(self.acks(), [0])
        qid = next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == q.type)
        before = self.s.inv.bag_pieces()
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertNotEqual(self.acks(), [0])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.s.inv.give_pieces(*parts[-1])
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(self.acks(), [0])
        after = self.s.inv.bag_pieces()
        self.assertEqual(after.get(q.rew_obj[0]), 1)
        self.assertTrue(all(not after.get(t) for t, _n in parts))
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertNotEqual(self.acks(), [0])
        self.assertEqual(self.s.inv.bag_pieces(), after)

    async def test_released_level18_assemblies_at_native_abu_benches(self):
        recipes = [(quests.get(kind), spec) for kind, spec in craft.rows().items()
                   if spec.get('family') == 'assembly'
                   and spec.get('gun') in (25039, 25055, 25819)
                   and spec['key'].split(':')[1] == 'abu_hamed']
        self.assertEqual({spec['gun'] for _q, spec in recipes}, {25039, 25055, 25819})
        self.level(18)
        for q, spec in recipes:
            with self.subTest(gun=spec['gun']):
                eid, npc = self.bench(q.type)
                parts = [(t, n) for t, n, _mobs in q.objs]
                for type_id, count in parts[:-1]:
                    self.s.inv.give_pieces(type_id, count)
                self.s.writer.frames.clear()
                self.s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(npc).index(q.type)))
                self.assertEqual(self.acks(), [0])
                qid = next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == q.type)
                before = self.s.inv.bag_pieces()
                self.s.writer.frames.clear()
                self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
                self.assertNotEqual(self.acks(), [0])
                self.assertEqual(self.s.inv.bag_pieces(), before)
                self.s.inv.give_pieces(*parts[-1])
                self.s.writer.frames.clear()
                self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
                self.assertEqual(self.acks(), [0])
                after = self.s.inv.bag_pieces()
                self.assertEqual(after.get(spec['gun'], 0), before.get(spec['gun'], 0) + 1)
                self.assertTrue(all(not after.get(t) for t, _n in parts))
                self.s.writer.frames.clear()
                self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
                self.assertNotEqual(self.acks(), [0])
                self.assertEqual(self.s.inv.bag_pieces(), after)

    async def test_native_abu_bench_consumes_only_broken_afro_m60(self):
        self.level(18)
        weapon, level = craft.salvageable(25055)
        q = next(quests.get(kind) for kind, spec in craft.rows().items()
                 if spec.get('family') == 'salvage' and spec['weapon'] == weapon
                 and spec['levels'][0] <= level <= spec['levels'][1])
        eid, npc = self.bench(q.type)
        protected = [self.s.inv.create(t) for t in (25055, 25056, 25057)]
        for row in protected[1:]:
            self.store.update_item(row['uniq'], brk=0)
        self.s.writer.frames.clear()
        self.s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(npc).index(q.type)))
        self.assertEqual(self.acks(), [0])
        qid = next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == q.type)
        before = self.s.inv.rows(), self.store.money(self.s.char_id)
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertNotEqual(self.acks(), [0])
        self.assertEqual((self.s.inv.rows(), self.store.money(self.s.char_id)), before)
        broken = self.s.inv.create(25055)
        self.store.update_item(broken['uniq'], brk=0)
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(self.acks(), [0])
        self.assertIsNone(self.store.item(broken['uniq']))
        self.assertTrue(all(self.store.item(row['uniq']) is not None for row in protected))
        after = self.s.inv.rows(), self.store.money(self.s.char_id)
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertNotEqual(self.acks(), [0])
        self.assertEqual((self.s.inv.rows(), self.store.money(self.s.char_id)), after)


if __name__=='__main__':run_cases(SalvageConditions)
