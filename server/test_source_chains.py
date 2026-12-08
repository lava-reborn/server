"""Bounded magazine, academy, bar and Boer acquisition/hand-in playthroughs.

Victories, elapsed respawn/day time and travel between audited places are
fixtures. Native mobs, loot, ground pickup and quest transactions are real;
letters, pages, materials and completed history are never fixture grants.
"""
import time
import unittest
import boundary_world,inventory,quests,travel,world
import test_manual_source_playthrough as manuals
from testkit import run_cases
from unittest.mock import patch

class SourceChains(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=manuals.ManualsFromCaravans.asyncSetUp
    asyncTearDown=manuals.ManualsFromCaravans.asyncTearDown
    npc=manuals.ManualsFromCaravans.npc
    walk_to=manuals.ManualsFromCaravans.walk_to
    take=manuals.ManualsFromCaravans.take
    finish=manuals.ManualsFromCaravans.finish

    def visit(self,loc):
        if loc!=615:
            return manuals.ManualsFromCaravans.visit(self,loc)
        manuals.ManualsFromCaravans.visit(self,156)
        door=travel.door(156,'b')
        cell=next(c for c in door['cells'] if c not in self.s.loc.obstacles)
        self.walk_to(cell,exact=True)
        self.simtime+=1000
        self.s.writer.frames.clear();self.s.cmd_chWorld(dict(to=1))
        self.assertEqual(self.s.loc.id,615)
        self.s.cmd_lenter(dict(accept=1))

    def level(self,n):
        for skill in self.s.char.skill:skill[0]=n
        self.s.char.recalc();self.s.char.save(self.store)

    def source(self,loc,types,desired):
        self.visit(loc)
        rc=self.s.room.combat
        targets=[m for m in rc.mobs.values() if m.type_id in types]
        self.assertTrue(targets,('native source missing',loc,types))
        # Hostile-pack victory is supplied, acquisition and transactions are real.
        for m in list(rc.mobs.values()):
            if m.alive:
                m.hp=0;rc.kill(m,self.s.combat)
        for trial in range(500):
            if not any(t in quests.wanted_things(self.store,self.s.char_id,self.s.inv.bag_pieces()) for t in desired):return trial
            m=targets[trial%len(targets)]
            if trial>=len(targets):
                # Elapsed ordinary respawn time is controlled, not the drop RNG.
                m.away=False;rc.respawn(m)
                self.assertTrue(m.alive)
                m.hp=0;rc.kill(m,self.s.combat)
            rc.materialize_loot(m)
            bag=rc.loot.get(m.cell)
            if bag is None:continue
            rows=[dict(self.store.item(u)) for u in list(bag.uniqs)]
            wanted=[r for r in rows if r['type_id'] in desired]
            if not wanted:continue
            self.walk_to(m.cell)
            self.s.combat.open_loot(dict(target=m.cell))
            for row in wanted:
                self.s.writer.frames.clear()
                self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(row)))
                self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0])
        self.fail(('bounded acquisition exhausted',loc,desired))

    def magazine_sources(self, first):
        routes = {
            420: (((5969,1723), {259,260,261,262,263,266,267}),
                  ((5977,1726), {271,272,273,274,276,277,278,280})),
            424: (((5993,1720), {301,302,304,306,308}),
                  ((5879,1843), {315,316,317,318,319,321,322})),
            428: (((5867,1853), set(range(348,356))),
                  ((5882,2034), {362,363,364,365,366,367})),
            432: (((5921,2010), {395,396,397,398}),
                  ((5921,2010), {399,401,403,405})),
        }
        for i, (cell, types) in enumerate(routes[first]):
            self.source(world.pack(*cell), types, {first+i*2, first+i*2+1})

    async def test_magazine_all_sixteen_pages_and_four_parts_then_one_final_reward(self):
        self.level(2);self.visit(37)
        qid=self.take(231,106);self.finish(qid,106)
        final=self.take(232,106)
        def status(qt):
            self.s.writer.frames.clear();self.s.cmd_q_status(dict(q_type=qt))
            return next(p['status'] for c,p in self.s.writer.frames if c=='q_status')
        for qt in range(233,237):
            self.visit(37)
            self.assertEqual(status(qt),1,('current chapter',qt))
            for later in range(qt+1,237):
                self.assertEqual(status(later),0,('future chapter must wait',later))
            qid=self.take(qt,106)
            wanted={t for t,n in quests.get(qt).wants()}
            self.magazine_sources(min(wanted))
            self.visit(37);self.finish(qid,106)
        # Old players who lost a chapter can use the repeatable assembly;
        # a missing input cannot pay the once-only final or consume its peers.
        third=next(r for r in self.s.inv.rows() if r['type_id']==418)
        self.store.delete_item(third['uniq']);self.s.count_bag()
        purse=self.store.money(self.s.char_id)
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=self.npc(106),q_id=final,obj_idx=0))
        self.assertNotEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0])
        self.assertEqual(self.store.money(self.s.char_id),purse)
        self.assertEqual({t:n for t,n in self.s.inv.bag_pieces().items() if 416<=t<=419},
                         {416:1,417:1,419:1})
        self.assertEqual(status(235),1)
        replacement=self.take(235,106)
        self.magazine_sources(428)
        self.visit(37);self.finish(replacement,106)
        # Selection/login reload uses persisted quest history and the current
        # inventory, not a cached chapter entitlement or a display flag.
        self.s.char.save(self.store);self.s.load_character(self.s.char_id)
        self.assertEqual(status(232),1)
        self.assertTrue(all(self.store.quest_done(self.s.char_id,t) for t in range(233,237)))
        self.assertEqual({t:n for t,n in self.s.inv.bag_pieces().items() if 416<=t<=419},
                         {416:1,417:1,418:1,419:1})
        purse=self.store.money(self.s.char_id)
        self.finish(final,106)
        self.assertEqual(self.store.money(self.s.char_id),(purse[0]+75000,purse[1]))
        self.assertFalse(set(range(416,420))&self.s.inv.bag_pieces().keys())
        self.assertEqual(status(232),0)
        self.s.writer.frames.clear();self.s.cmd_q_co(dict(mob=self.npc(106),q_id=final,obj_idx=0))
        self.assertNotEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0])

    async def test_academy_real_entry_three_dailies_from_actual_patrols(self):
        self.level(16);self.visit(127)
        entry=self.take(965,1421);self.finish(entry,1421)
        self.assertEqual(self.s.loc.id,1295);self.s.cmd_lenter(dict(accept=1))
        kinds=((967,1425,world.pack(6209,1985),{1027},4203,0,200000),
               (18420,1427,world.pack(6209,1985),{1027,1028},60040,8,50000),
               (18421,1427,world.pack(6159,1974),{766,767},60041,9,50000))
        for qt,npc,loc,types,material,spec,xp in kinds:
            self.visit(1295);qid=self.take(qt,npc)
            before=self.s.char.spec[spec][1]
            self.source(loc,types,{material})
            self.visit(1295);self.finish(qid,npc)
            self.assertNotIn(material,self.s.inv.bag_pieces())
            self.assertEqual(self.s.char.spec[spec][1],before+xp)
            self.assertFalse(self.s.quest_available(quests.get(qt)))

    def enter_bar(self):
        self.visit(79);qid=self.take(18401,804);self.finish(qid,804)
        self.assertEqual(self.s.loc.id,1010);self.s.cmd_lenter(dict(accept=1))

    async def test_bar_real_entrance_both_named_targets_parcel_and_two_once_rewards(self):
        self.level(12);self.s.char.premium=1;self.s.char.premium_until=time.time()+86400;self.s.char.save(self.store)
        self.enter_bar();qid=self.take(18440,806);self.finish(qid,806)
        debt=self.take(18441,807)
        # The installed map uses per-cell instances; CI's native fixture
        # uses the original source scenes, not an invented extra carrier.
        self.source(48113626 if boundary_world.manifest() else 136,{800},{2187})
        self.enter_bar();self.finish(debt,807)
        self.assertEqual(self.s.inv.bag_pieces().get(60055),1)
        start=self.take(18442,808)
        self.visit(36);self.finish(start,49)
        parcel=self.take(18443,49)
        self.assertEqual(self.s.inv.bag_pieces().get(2188),1)
        self.enter_bar();self.finish(parcel,808)
        end=self.take(18444,808)
        self.source(48433097 if boundary_world.manifest() else 134,{801},{2189})
        self.enter_bar();self.finish(end,808)
        self.assertEqual(self.s.inv.bag_pieces().get(2185),1)
        self.assertFalse({t:n for t,n in self.s.inv.bag_pieces().items() if t in (2187,2188,2189)},dict(bag=self.s.inv.bag_pieces(),rows=[dict(r) for r in self.s.inv.rows()]))
        for qt in (18440,18441,18442,18443,18444):self.assertTrue(self.store.quest_done(self.s.char_id,qt))

    def finish_choice(self,qid,npc,index):
        eid=self.npc(npc);self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=eid,q_id=qid,obj_idx=index))
        self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0],('finish choice',qid,index))

    async def test_boer_all_four_archives_real_sources_lost_letter_recovered_to_other_oasis(self):
        self.level(16);self.visit(127)
        qid=self.take(886,1757);self.finish(qid,1757)
        first=self.take(887,1757)
        slots=quests.get(887).objs
        sources={1749:168,1750:132,1751:263,1752:156}
        for item,number,types in slots:
            native=next(t for t in types if t in sources)
            self.source(sources[native],{native},{item})
        self.visit(127);self.finish_choice(first,1757,0)
        self.assertEqual(self.s.inv.bag_pieces().get(4193),1)
        # Only the actual previously earned letter is removed. No fabricated
        # quest history or replacement letters are supplied by the fixture.
        original=next(r for r in self.s.inv.rows() if r['type_id']==4193)
        self.store.delete_item(original['uniq']);self.s.count_bag()
        recovery=self.take(18431,1757);self.finish(recovery,1757)
        self.assertEqual(self.s.inv.bag_pieces().get(4194),1)
        self.assertNotIn(4193,self.s.inv.bag_pieces())
        # One earned unused right cannot produce a second replacement.
        self.assertFalse(self.s.quest_available(quests.get(18430)))
        branches=((1,76),(0,62),(2,195),(3,196))
        finals=[]
        for attempt,(index,oasis) in enumerate(branches):
            if attempt:
                self.visit(127)
                # Subsequent letter collections are once daily. Only elapsed
                # day boundaries are controlled, never completion history.
                with patch.object(self.s,'day_start',return_value=self.s.day_start()+86400*attempt):
                    again=self.take(888,1757)
                    self.source(615,{930,931},set(range(4189,4193)))
                    self.visit(127);self.finish_choice(again,1757,index)
            self.visit(oasis)
            rock=1753+index;archive_step=889+index
            qid=self.take(archive_step,rock);self.finish(qid,rock)
            self.assertEqual(self.s.inv.bag_pieces().get(4197+index),1)
            self.visit(127);final=893+index
            qid=self.take(final,1757)
            reward=quests.get(final).rew_obj[0]
            before=self.s.inv.bag_pieces().get(reward,0)
            self.finish(qid,1757)
            self.assertEqual(self.s.inv.bag_pieces().get(reward,0),before+100)
            self.assertNotIn(4197+index,self.s.inv.bag_pieces())
            self.s.writer.frames.clear()
            self.s.cmd_q_co(dict(mob=self.npc(1757),q_id=qid,obj_idx=0))
            self.assertNotEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[0])
            self.assertEqual(self.s.inv.bag_pieces().get(reward,0),before+100)
            self.assertFalse(self.s.quest_available(quests.get(final)))
            self.assertFalse(self.s.quest_available(quests.get(18430+index)))
            finals.append(final)
        self.assertTrue(all(self.store.quest_done(self.s.char_id,q) for q in range(889,897)))
        self.assertEqual(len(finals),4)


if __name__ == '__main__':
    run_cases(SourceChains)
