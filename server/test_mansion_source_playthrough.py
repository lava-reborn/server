"""Mansion story through real stock, sources, local walks and native passages.

The fixture supplies initial stats/purse, global relocation, elapsed time and
victories. It never grants story items or completed history in the playthrough.
Legacy-state unit cases explicitly seed old receipts to test admission only.
"""
import copy
import unittest
from unittest.mock import patch

import combat
import inventory
import progression
import quests
import server
import travel
import world
from test_manual_source_playthrough import ManualsFromCaravans
from test_source_chains import SourceChains
from test_release_quest_content import ReleaseQuests
from testkit import run_cases


class MansionStory(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=ManualsFromCaravans.asyncSetUp
    asyncTearDown=ManualsFromCaravans.asyncTearDown
    visit=SourceChains.visit
    level=SourceChains.level
    source=SourceChains.source
    npc=ManualsFromCaravans.npc
    walk_to=ManualsFromCaravans.walk_to
    take=ManualsFromCaravans.take
    finish=ManualsFromCaravans.finish

    def enter(self):
        self.s.cmd_lenter(dict(accept=1))

    def passage(self,kind,npc,destination):
        qid=self.take(kind,npc)
        self.finish(qid,npc)
        self.assertEqual(self.s.loc.id,destination)
        self.enter()
        return qid

    def resurrect_and_reload(self):
        self.s.combat.die(None)
        self.s.combat.resurrect(dict(res_type=combat.RES_GOLD))
        self.assertFalse(self.s.combat.dead)
        # Re-read the durable journal/character as on a new login. No writes
        # to quest history or replacement story items are supplied.
        self.s.char=progression.Character.load(self.store,self.s.char_id)
        self.s.inv=inventory.Inventory(self.s,self.store)

    def cross(self,side,target):
        door=travel.door(self.s.loc.id,side)
        cell=next(c for c in door['cells'] if c not in self.s.loc.obstacles)
        self.walk_to(cell,exact=True);self.simtime+=1000
        self.s.cmd_chWorld(dict(to=1))
        self.assertEqual(self.s.loc.id,target)
        self.enter()

    async def test_full_fresh_story_survives_both_deaths_without_replayed_rewards(self):
        self.level(8)
        self.assertFalse(any(self.store.quest_done(self.s.char_id,t) for t in range(450,468)))
        self.visit(188)
        self.assertFalse(self.s.quest_available(quests.get(18446)))
        self.assertFalse(self.s.quest_available(quests.get(18448)))
        self.visit(187)
        eid=self.npc(1163)
        self.s.writer.frames.clear();self.s.send_npc_info(eid)
        stock=next(p['type_list'] for c,p in self.s.writer.frames if c=='userInfo_Trader')
        self.assertIn(25485,stock)
        self.s.cmd_ss_create(dict(s_type=inventory.SESSION_TRADE,target=eid))
        before=self.s.char.afro
        self.s.cmd_ss_upd(dict(s_status=inventory.UPD_BUY,obj='%x'%stock.index(25485),param=1))
        self.assertEqual(self.s.inv.bag_pieces().get(25485),1)
        self.assertEqual(before-self.s.char.afro,32500)
        self.s.cmd_ss_upd(dict(s_status=inventory.UPD_CLOSE))
        self.visit(188)
        q=self.take(450,1415);self.finish(q,1415)
        q=self.take(451,1415);self.finish(q,1394);self.enter()
        self.assertEqual(self.s.loc.id,671)
        q=self.take(453,1416);self.finish(q,1262);self.enter()
        q=self.take(454,1415);self.finish(q,1415)
        q=self.take(455,1415);self.source(220,{1411},{3765})
        self.visit(188);self.finish(q,1415)
        self.passage(456,1415,671)
        poisoned=self.take(457,1264)
        self.resurrect_and_reload();self.visit(188)
        self.assertTrue(self.store.has_quest(self.s.char_id,457))
        self.assertFalse(self.s.quest_available(quests.get(456)))
        # The old ordinary entrance reaches the other house component.
        self.passage(18446,1415,671)
        self.finish(poisoned,1264)
        self.assertNotIn(3765,self.s.inv.bag_pieces())
        self.passage(458,1395,188)
        snapshot=(copy.deepcopy(self.s.char.skill),self.store.money(self.s.char_id),dict(self.s.inv.bag_pieces()))
        for _ in range(2):
            stale=self.passage(18446,1415,671)
            self.passage(18447,1395,188)
            eid=self.npc(1415);self.s.writer.frames.clear()
            self.s.cmd_q_co(dict(mob=eid,q_id=stale,obj_idx=0))
            self.assertEqual([p['res'] for c,p in self.s.writer.frames if c=='cmdAck'],[server.RES_NO_SUCH])
        self.assertEqual((self.s.char.skill,self.store.money(self.s.char_id),dict(self.s.inv.bag_pieces())),snapshot)
        self.assertFalse(self.s.quest_available(quests.get(456)))
        q=self.take(459,1415);self.finish(q,1415)
        q=self.take(460,1415);self.source(220,{1412},{3766})
        self.visit(188);self.finish(q,1415);self.enter()
        self.assertEqual(self.s.loc.id,672)
        ambush=self.take(461,1417)
        self.resurrect_and_reload();self.visit(188)
        self.assertFalse(self.s.quest_available(quests.get(460)))
        self.passage(18448,1415,672)
        self.finish(ambush,1417);self.enter()
        self.assertEqual(self.s.loc.id,219)
        self.assertNotIn(3766,self.s.inv.bag_pieces())
        # Reopening an already finished ambush still has a safe zero-reward exit.
        self.visit(188);self.passage(18448,1415,672)
        self.passage(18449,1417,219)
        q=self.take(462,1415)
        rc=self.s.room.combat
        guards=[m for m in rc.mobs.values() if m.type_id==1414]
        self.assertEqual(len(guards),6)
        for mob in guards:mob.hp=0;rc.kill(mob,self.s.combat)
        self.finish(q,1415);self.enter()
        q=self.take(463,1415)
        self.passage(464,1394,671)
        safe=self.take(467,1419)
        self.cross('b',1038)
        self.source(1038,{1413},{3767})
        self.finish(q,1418)
        final=self.take(466,1418)
        self.cross('a',671)
        self.finish(safe,1419)
        self.passage(465,1262,188)
        self.finish(final,1415)
        self.assertEqual(self.store.quests(self.s.char_id),[])
        self.assertTrue(all(self.store.quest_done(self.s.char_id,t) for t in range(450,468) if t!=452))
        self.assertFalse(self.s.quest_available(quests.get(466)))
        self.assertFalse(self.s.quest_available(quests.get(467)))
        self.assertEqual(self.s.inv.bag_pieces().get(3767,0),0)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM char_quests_done WHERE char_id=? AND type=456',(self.s.char_id,)).fetchone()['n'],1)


class PassageRecovery(unittest.TestCase):
    setUp=ReleaseQuests.setUp
    at=ReleaseQuests.at
    take=ReleaseQuests.take
    hand_in=ReleaseQuests.hand_in
    done=ReleaseQuests.done

    def level(self,n):
        for skill in self.s.char.skill:skill[0]=n
        self.s.char.recalc();self.s.char.save(self.store)
        self.s._quest_status_snapshot=None

    def test_legacy_admission_requires_actual_story_receipts_and_eight(self):
        for kind,npc,loc,need in ((18446,1415,188,456),(18447,1395,671,458),
                                   (18448,1415,188,460),(18449,1417,672,461)):
            self.at(loc,npc);q=quests.get(kind)
            self.assertFalse(self.s.quest_available(q))
            self.done(need)
            self.level(7);self.assertFalse(self.s.quest_available(q))
            self.level(8);self.assertTrue(self.s.quest_available(q))
            qid=self.take(kind,npc)
            self.level(7);self.assertEqual(self.hand_in(qid),[server.RES_NOT_AVAILABLE])
            self.assertIsNotNone(self.store.quest(qid));self.assertEqual(self.moves,[])
            self.level(8)
            self.assertEqual(self.hand_in(qid),[0]);self.assertEqual(len(self.moves),1)
            self.moves.clear()

    def test_transaction_failure_retries_without_teleport_or_reward_replay(self):
        self.done(456);self.done(458)
        self.at(188,1415)
        q=quests.get(18446);qid=self.take(q.type,1415)
        self.assertFalse(q.pays);self.assertFalse(q.wants());self.assertFalse(q.start_obj)
        self.assertFalse(self.s.counts_daily(q))
        before=(self.store.money(self.cid),copy.deepcopy(self.s.char.skill),dict(self.s.inv.bag_pieces()))
        original=self.store.finish_quest
        def fail_after_write(*args,**kwargs):
            original(*args,**kwargs)
            raise RuntimeError('injected recovery passage write failure')
        with patch.object(self.store,'finish_quest',side_effect=fail_after_write):
            self.assertEqual(self.hand_in(qid),[1])
        self.assertIsNotNone(self.store.quest(qid));self.assertEqual(self.moves,[])
        self.assertEqual((self.store.money(self.cid),self.s.char.skill,dict(self.s.inv.bag_pieces())),before)
        self.assertEqual(self.hand_in(qid),[0]);self.assertEqual(len(self.moves),1)
        self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH]);self.assertEqual(len(self.moves),1)
        # A new passage is offered; the old instance cannot be spent twice.
        again=self.take(q.type,1415);self.assertNotEqual(again,qid)
        self.assertEqual(self.hand_in(again),[0]);self.assertEqual(len(self.moves),2)
        self.assertEqual((self.store.money(self.cid),self.s.char.skill,dict(self.s.inv.bag_pieces())),before)
        self.assertEqual(travel.plan_quest_way(world.location(188),18446,5861,1835),
                         travel.plan_quest_way(world.location(188),456,5861,1835))
        self.assertEqual(travel.plan_quest_way(world.location(188),18448,5861,1835),
                         travel.plan_quest_way(world.location(188),460,5861,1835))

if __name__=='__main__':
    run_cases(MansionStory,PassageRecovery)
