"""Canonical Zuberi carriers through real drops, loot pickup and quest requests."""
import random
import unittest
from unittest.mock import patch
import combat,inventory,items,mobs,names,progression,quests,rooms,server,world
from test_bar_recovery import BarRecovery,contact_npc
from test_caravans import ClockLoop
from test_zuberi_excavations import POINTS,GOLD
from testkit import run_cases
CANON=((1562,85,3888),(1563,88,3889),(1564,92,3890),(1565,93,3891))
LEGACY={3888:(313,314),3889:(327,),3890:(360,361),3891:(328,)}
class Dice(random.Random):
    def __init__(self,value):super().__init__(7);self.value=value
    def random(self):return self.value

class ZuberiCarriers(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=BarRecovery.asyncSetUp
    asyncTearDown=BarRecovery.asyncTearDown
    at=BarRecovery.at
    entered=BarRecovery.entered
    npc=BarRecovery.npc
    take=BarRecovery.take
    def accept(self,kind,npc):
        qid,acks=self.take(kind,npc)
        self.assertEqual(acks,[0]);self.assertIsNotNone(qid);return qid
    def finish(self,qid,npc,choice=0):
        contact_npc(self.s,self.npc(npc))
        self.frames.clear();self.s.cmd_q_co(dict(mob=self.npc(npc),q_id=qid,obj_idx=choice))
        return [p['res'] for c,p in self.frames if c=='cmdAck']
    def kill_and_collect(self,kind,loc,expected):
        self.at(loc)
        room=self.s.room;rc=combat.room_combat(room,self.store)
        target=next(m for m in rc.mobs.values() if m.type_id==kind)
        self.s.pos=target.cell
        clock=ClockLoop()
        with patch('asyncio.get_running_loop',return_value=clock),patch.object(combat,'RNG',Dice(.499)):
            rc.kill(target,self.s.combat)
            self.s.cmd_ss_create(dict(s_type=0,target=target.cell))
            self.s.cmd_ss_upd(dict(s_status=3))
            # Advance the actual corpse/ordinary-respawn callbacks; no real wait.
            corpse=next(h for h in clock.handles if h.callback==rc.corpse_gone)
            clock.fire(corpse)
            respawn=next(h for h in clock.handles if h.callback==rc.respawn)
            clock.fire(respawn)
        self.assertEqual(self.s.inv.bag_pieces().get(expected),1)
        self.assertTrue(target.alive)
        wanted=quests.wanted_things(self.store,self.s.char_id,self.s.inv.bag_pieces())
        self.assertNotIn(expected,wanted)
        self.assertNotIn((expected,1),mobs.quest_roll(kind,wanted,Dice(0)))
        self.s.count_bag()

    async def test_four_native_drops_to_all_five_maps_and_full_ordinary_gold_set(self):
        ch=self.s.character();ch.set_skill(progression.SHOOTING,20);ch.save(self.store)
        original=self.store.money(self.s.char_id)
        for index,(dig,place,npc,map_id,piece) in enumerate(POINTS):
            self.at(255);qid=self.accept(256,6511)
            for kind,loc,part in CANON:self.kill_and_collect(kind,loc,part)
            self.at(255)
            self.assertEqual(self.finish(qid,6511,index),[0])
            self.assertFalse(set(range(3888,3892))&self.s.inv.bag_pieces().keys())
            self.assertEqual(self.s.inv.bag_pieces().get(map_id),1)
            self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
            self.assertNotEqual(self.finish(qid,6511,index),[0])
            self.at(place);work=self.accept(dig,npc)
            with patch.object(quests,'RNG',Dice(0)):
                self.assertEqual(self.finish(work,npc),[0])
            self.assertEqual(self.s.inv.bag_pieces().get(piece),1)
            self.assertNotIn(map_id,self.s.inv.bag_pieces())
            self.assertNotIn(3191,self.s.inv.bag_pieces())
            self.assertNotEqual(self.finish(work,npc),[0])
        self.assertTrue(set(GOLD)<=self.s.inv.bag_pieces().keys())
        self.assertEqual(self.store.money(self.s.char_id),original)

    async def test_existing_progress_and_fragments_remain_usable(self):
        self.at(255);qid=self.accept(256,6511)
        for part in (3888,3889,3890):self.s.inv.give_pieces(part,1)
        self.s.count_bag();old=self.store.quest(qid)
        self.kill_and_collect(1565,93,3891)
        self.at(255)
        self.assertEqual(self.finish(qid,6511,0),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(3892),1)
        self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
        self.assertIsNotNone(old)

    async def test_exact_half_chance_scanner_grey_and_legacy_sources(self):
        for kind,loc,part in CANON:
            self.at(loc)
            self.assertIn(kind,{r.type_id for r in self.s.room.npcs.values()})
            self.assertEqual(dict(mobs.quest_table(kind))[part],.5)
            self.assertEqual(mobs.quest_roll(kind,{part},Dice(.499)),[(part,1)])
            self.assertEqual(mobs.quest_roll(kind,{part},Dice(.5)),[])
            self.assertEqual(mobs.quest_roll(kind,set(),Dice(0)),[])
            for scanner in (1,3):
                self.assertIn((part,1),mobs.loot_for(mobs.MobStats(kind),Dice(.499),{part},loc_id=loc,multiplier=0,scanner_multiplier=scanner))
                self.assertNotIn((part,1),mobs.loot_for(mobs.MobStats(kind),Dice(.5),{part},loc_id=loc,multiplier=0,scanner_multiplier=scanner))
            self.assertTrue(mobs.quest_drop_survives_cutoff(part))
            for legacy in LEGACY[part]:self.assertEqual(dict(mobs.quest_table(legacy))[part],.5)
        self.assertEqual(mobs.MobStats(1562).level,8)
        self.assertIn('Ганс Грубер',names.text(1562))
        clue=quests.get(256).texts[quests.START]
        for word in ('Ганс','Санденс','Бутч','Вильям','5993:1721','5880:1844','5868:1854','5883:2035'):
            self.assertIn(word,clue)
        self.assertEqual(quests.get(256).rew_obj,[3892,3893,3894,3895,3906])

if __name__=='__main__':run_cases(ZuberiCarriers)
