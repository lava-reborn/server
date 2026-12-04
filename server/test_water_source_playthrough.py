"""Full water/soap route with native sources, purchases, walking and hand-ins.

Only initial stats/purse, global relocation, time and victories are fixtures.
No story item or completed receipt is granted; the previously earned stone
is intentionally lost once to reproduce the legacy recovery path.
"""
import inventory,mobs,quests,server,world
from test_source_chains import SourceChains
from test_manual_source_playthrough import ManualsFromCaravans
from testkit import run_cases
import unittest
class WaterSources(unittest.IsolatedAsyncioTestCase):
 asyncSetUp=ManualsFromCaravans.asyncSetUp
 asyncTearDown=ManualsFromCaravans.asyncTearDown
 visit=SourceChains.visit
 level=SourceChains.level
 source=SourceChains.source
 npc=ManualsFromCaravans.npc
 walk_to=ManualsFromCaravans.walk_to
 take=ManualsFromCaravans.take
 finish=ManualsFromCaravans.finish
 def buy(self,loc,npc,items):
  self.visit(loc);eid=self.npc(npc);self.s.writer.frames.clear();self.s.send_npc_info(eid)
  stock=next(p['type_list'] for c,p in self.s.writer.frames if c=='userInfo_Trader')
  self.s.cmd_ss_create(dict(s_type=inventory.SESSION_TRADE,target=eid))
  for item in items:
   assert item in stock,(loc,npc,item,stock)
   self.s.writer.frames.clear();self.s.cmd_ss_upd(dict(s_status=inventory.UPD_BUY,obj='%x'%stock.index(item),param=1))
   assert [p['res'] for c,p in self.s.writer.frames if c=='cmdAck']==[0],self.s.writer.frames
  self.s.cmd_ss_upd(dict(s_status=inventory.UPD_CLOSE))
 async def test_full_water_and_soap_sources_with_lost_earned_stone(self):
  self.level(8);steps=[]
  assert not any(self.store.quest_done(self.s.char_id,q) for q in range(564,580))
  for qt,a,n,b,m in [(564,261,5766,261,5766),(565,261,5766,284,2193),(566,284,2193,285,2194),(567,285,2194,285,2194),(568,285,2195,284,2193),(569,284,2193,284,2193)]:
   self.visit(a);q=self.take(qt,n);self.visit(b);self.finish(q,m);steps.append(qt)
  for qt,loc,types,item in [(570,88,set(range(315,327)),5734),(571,92,set(range(348,360)),5735)]:
   self.visit(284);q=self.take(qt,2193);self.source(loc,types,{item});self.visit(284);self.finish(q,2193);steps.append(qt)
  self.visit(284);q=self.take(572,2193);self.visit(251);self.finish(q,6516);steps.append(572)
  q=self.take(573,6516);self.finish(q,6516);steps.append(573)
  # Simulate the old missing earned stone, not an entitlement/history grant.
  stone=next(r for r in self.store.items_of(self.s.char_id) if r['type_id']==5736)
  self.store.delete_item(stone['uniq']);self.s.count_bag()
  self.visit(284);q=self.take(574,2193);assert self.s.inv.bag_pieces().get(5736)==1
  self.source(189,{857},{2265});self.visit(284)
  # The same recovery also works for an already active old574 at hand-in.
  stone=next(r for r in self.store.items_of(self.s.char_id) if r['type_id']==5736)
  self.store.delete_item(stone['uniq']);self.s.count_bag()
  self.finish(q,2193);steps.append(574)
  self.assertEqual(quests.recover_water_stone(self.store,self.s.char_id),[])
  self.visit(285);q=self.take(575,2195);self.visit(284);self.finish(q,2193);steps.append(575)
  self.visit(261);q=self.take(576,5766);self.visit(283);self.finish(q,2196);steps.append(576)
  q=self.take(577,2196)
  self.buy(187,1164,[5740,5741,5742]);self.buy(289,2390,[7039])
  rag=self.take(524,2369);self.finish(rag,2369)
  assert self.s.inv.bag_pieces().get(7049)==1
  self.visit(283);self.finish(q,2196);steps.append(577)
  q=self.take(578,2196);self.finish(q,2196);steps.append(578)
  q=self.take(579,2196);self.visit(261);self.finish(q,5766);steps.append(579)
  assert not any(self.s.inv.bag_pieces().get(t,0) for t in (5736,2265,5738,5739))
  self.visit(104);soap=self.take(219,1657)
  self.source(120,{695},{3940})
  self.visit(87)
  types={m.type_id for m in self.s.room.combat.mobs.values() if m.stats.level==7}
  assert types
  native=(sorted(types),87)
  self.source(87,types,{6942})
  self.visit(104);self.finish(soap,1657)
  assert self.store.quest_done(self.s.char_id,219)
  self.assertEqual(steps,list(range(564,580)))
  self.assertEqual(self.store.quests(self.s.char_id),[])
  self.assertFalse(self.s.quest_available(quests.get(579)))
  self.assertFalse(self.s.quest_available(quests.get(219)))

if __name__=='__main__':
 run_cases(WaterSources)
