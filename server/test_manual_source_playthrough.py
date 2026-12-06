"""Native caravan loot -> opened cargo -> all eleven books -> actual exams.

Victories and elapsed walking/respawn time are controlled. No page, cargo or
book is granted by the fixture: the production loot/ground/quest APIs create it.
Global-map relocation is a fixture after a separate route audit; native room
loading, local walking and pickup are real. This does not measure fight difficulty.
Initial money, skills and learned specialisations are fixtures, not a levelling test.
"""
import asyncio
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock,patch

import caravans
import combat
import inventory
import mobs
import movement
import progression
import quests
import rooms
import server
import travel
import world
import test_release_battle as battle_fixture
from testkit import run_cases


class ManualsFromCaravans(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case=battle_fixture.BattleFixes();await self.case.asyncSetUp()
        self.s=self.case.players[0];self.store=self.case.store
        self.s.leave_room()
        self.manager=rooms.Rooms(server.MOB_TYPES)
        self.wall=1700000000
        self.cm=caravans.Caravans(self.manager,self.store,clock=lambda:self.wall,rng=random.Random(4927))
        for key,value in (('ROOMS',self.manager),('CARAVANS',self.cm),
                          ('ONLINE',rooms.Directory()),('GMAP',NS(leave=Mock(),moved=Mock(),enter=Mock())),
                          ('PARTIES',NS(online=Mock(),party_of=lambda s:None)),
                          ('CLANS',NS(online=Mock(),entered=Mock())),
                          ('broadcast_online_count',Mock())):
            self.enterContext(patch.object(server,key,value))
        self.enterContext(patch.object(combat,'RNG',random.Random(620122)))
        self.enterContext(patch.object(quests,'RNG',random.Random(927455)))
        self.s.training_resume_char=self.s.char_id
        for skill in self.s.char.skill:skill[0]=8
        for spec in (0,1,2,3,4,5,6,7,8,9,10):self.s.char.set_spec(spec,3)
        self.s.char.recalc();self.s.char.afro=15000000;self.s.char.gold=10000
        self.s.char.save(self.store)
        loop=asyncio.get_running_loop()
        self.simtime=loop.time()
        self.enterContext(patch.object(loop,'time',side_effect=lambda:self.simtime))

    async def asyncTearDown(self):
        self.cm.disarm(self.s)
        for room in self.manager.rooms.values():
            rc=room.combat
            if rc is not None:
                if rc.timer:rc.timer.cancel()
                for bag in rc.loot.values():
                    if bag.expiry:bag.expiry.cancel()
            clock=getattr(room,'motion',None)
            if clock and clock.timer:clock.timer.cancel()
        await self.case.asyncTearDown()

    def walk_to(self,cell,*,exact=False):
        room=self.s.room
        goals=lambda c:c==cell if exact else progression.within_reach(c,cell,room.loc.width,room.loc.height)
        blocked=movement.get(room).occupied(exclude=self.s)
        path=mobs.find_path(room.loc,self.s.live_cell(),goals,blocked,limit=20000)
        self.assertIsNotNone(path,('local path',room.loc.id,cell))
        for attempt in range(100):
            if len(path)<=1:break
            if self.s.combat.ap<1:
                self.simtime+=1
                room.combat._step()
            steps=min(len(path)-1,max(1,int(self.s.combat.ap)))
            self.s.move_in_location(dict(path=path[:steps+1]))
            self.simtime+=(steps+1)*mobs.HEX_MS/1000+1
            movement.get(room).advance(self.simtime)
            room.combat._step()
            path=mobs.find_path(room.loc,self.s.live_cell(),goals,
                movement.get(room).occupied(exclude=self.s),limit=20000)
            self.assertIsNotNone(path)
        self.assertTrue(goals(self.s.live_cell()),('not reached',room.loc.id,cell,self.s.live_cell()))

    def visit_base(self):
        self.visit(52)

    def visit(self,loc):
        # The independent road audit proves the native named locations from town.
        if self.s.room is not None:self.s.leave_room()
        self.s.loc=world.location(loc);self.s.pos=travel.arrival_cell(self.s.loc,travel.W)
        self.s.gx,self.s.gy=(world.cell_of(loc) or (world.cell_of(127) if loc==1295 else world.unpack(loc)));self.s.on_map=False
        self.s.enter_location();self.s.cmd_lenter(dict(accept=1))

    def npc(self,t):
        eid=next(eid for eid,n in self.s.room.npcs.items() if n.type_id==t)
        self.walk_to(self.s.room.npc(eid)[0]);return eid

    def take(self,t,npc):
        eid=self.npc(npc);self.s.writer.frames.clear()
        self.s.cmd_q_st(dict(mob=eid,q_idx=quests.given_by(npc).index(t)))
        ack=[p['res'] for c,p in self.s.writer.frames if c=='cmdAck']
        self.assertEqual(ack,[0],('take',t))
        return next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type']==t)

    def finish(self,qid,npc):
        eid=self.npc(npc);self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=0))
        self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0],('finish',qid))

    def farm_one_generation(self,kind):
        if self.s.room is not None:self.s.leave_room()
        marks=[c for c,k in self.cm.marks.items() if k==kind]
        cell=min(marks,key=lambda c:abs(c[0]-world.cell_of(52)[0])+abs(c[1]-world.cell_of(52)[1]))
        self.wall+=1801
        self.s.on_map=True;self.s.gx,self.s.gy=cell[0]+.5,cell[1]+.5
        self.s.leg=None
        room=self.cm.start(self.s,cell)
        self.assertIsNotNone(room,('caravan source',kind,cell))
        self.s.cmd_lenter(dict(accept=1))
        rc=room.combat
        actors=[m for m in rc.mobs.values() if self.cm.is_actor(m) and m.alive]
        self.assertTrue(actors)
        camels=[m for m in actors if m.type_id in (1949,1950,1951,1952)]
        # These are actual actors of the shared persisted generation. Only
        # combat victory is supplied; death, quest loot and ground writes are real.
        for mob in actors:
            mob.hp=0
            rc.kill(mob,self.s.combat)
        for mob in camels:
            rc.materialize_loot(mob)
            self.assertIn(mob.cell,rc.loot,('camel loot',mob.type_id,mob.cell))
            bag=rc.loot[mob.cell]
            rows=[dict(self.store.item(u)) for u in bag.uniqs]
            packs=[r for r in rows if r['type_id'] in (4881,4882,4883,4884)]
            self.assertEqual(len(packs),1)
            self.walk_to(mob.cell)
            self.s.combat.open_loot(dict(target=mob.cell))
            self.s.writer.frames.clear()
            self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(packs[0])))
            self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0])
        return len(camels)

    def bank_duplicate_pages(self):
        # Keep both copies needed by the real book/exam hand-ins. Natural
        # duplicate draws go to the actual town bank before another trip.
        kept, duplicates = {}, []
        for row in self.s.inv.rows():
            kind, count = row['type_id'], row['count']
            if row['slot'] != inventory.BAG or not 5041 <= kind <= 5106:
                continue
            needed = min(count, max(0, 2 - kept.get(kind, 0)))
            kept[kind] = kept.get(kind, 0) + needed
            if count > needed:
                duplicates.append((row, count - needed))
        if not duplicates:
            return
        self.visit(35)
        banker = self.npc(729)
        self.s.writer.frames.clear()
        self.s.cmd_ss_create(dict(target=banker, s_type=inventory.SESSION_BANK))
        self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'], [0])
        for row, count in duplicates:
            weight = self.s.inv.pieces_weight(row['type_id'], count)
            while self.s.inv.bank_weight() + weight > self.s.inv.bank_max():
                capacity = self.s.inv.bank_max()
                self.s.writer.frames.clear()
                self.s.cmd_ss_upd(dict(s_status=inventory.BANK_INCREASE))
                self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'], [0])
                self.assertEqual(self.s.inv.bank_max(), capacity + inventory.BANK_STEP)
            self.s.writer.frames.clear()
            self.s.cmd_ss_upd(dict(s_status=inventory.BANK_PUT, obj=inventory.oid_of(row),
                bank_count=count, bank_expected=row['count'],
                bank_request=getattr(self.s.inv, '_bank_last_request', 0) + 1))
            self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'], [0])
        self.s.cmd_ss_upd(dict(s_status=inventory.BANK_CLOSE))

    async def test_native_sources_supply_all_66_chapters_and_all_22_exams_consume_real_books(self):
        self.visit_base();intro=self.take(367,72);self.finish(intro,72)
        pages=set(range(5041,5107))
        source={kind:q for kind,q in zip(('maghrib_8','slavers_12','military_16','special_18'),range(18406,18410))}
        for kind,opening in source.items():
            pool={t for t,n,w in quests.get(opening).rew_random}
            trips=0
            while any(self.s.inv.bag_pieces().get(p,0)<2 for p in pool):
                trips+=1;self.assertLessEqual(trips,200,('bounded natural draws',kind))
                self.farm_one_generation(kind)
                self.visit(36)
                pack=quests.get(opening).wants()[0][0]
                while self.s.inv.bag_pieces().get(pack,0):
                    qid=self.take(opening,quests.get(opening).give[0])
                    self.finish(qid,quests.get(opening).take[0])
                self.bank_duplicate_pages()
        self.assertTrue(all(self.s.inv.bag_pieces().get(p,0)>=2 for p in pages))
        self.visit_base()
        # A later student meets both the exam's character and Shooting gates.
        self.s.char.set_skill(progression.SHOOTING,16);self.s.char.save(self.store)
        for qtype in range(368,379):
            q=quests.get(qtype)
            for _ in range(2):
                qid=self.take(qtype,6764);self.finish(qid,6764)
            self.assertEqual(self.s.inv.bag_pieces().get(q.rew_obj[0]),2)
        for qtype in range(379,401):
            q=quests.get(qtype);spec=q.requires_spec[0]
            before=self.s.char.spec[spec][1]
            purse=self.store.money(self.s.char_id)
            qid=self.take(qtype,q.give[0]);self.finish(qid,q.take[0])
            self.assertEqual(self.s.char.spec[spec][1],before+q.rew_spec_xp[0][1])
            self.assertEqual(self.store.money(self.s.char_id),(purse[0]-q.cost_afro,purse[1]-q.cost_gold))
        self.assertFalse(set(range(4312,4323))&self.s.inv.bag_pieces().keys())


if __name__ == '__main__':
    run_cases(ManualsFromCaravans)
