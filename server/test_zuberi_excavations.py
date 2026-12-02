"""Targeted Zuberi purchases/digs, native Q equipment and ordinary maintenance."""
import copy
import json
import random
from pathlib import Path
import unittest
from unittest.mock import patch

import combat
import gold_trade
import inventory
import items
import mob_equipment_loot
import names
import progression
import quests
import repair_policy
import restore_policy
import setcraft
import sets
import storage
import world
from test_caravan_quest_followup import QuestFollowup
from testkit import run_cases

PARTS = (35836, 35837, 35838, 35839, 35840)
GOLD = (10649, 10650, 10651, 10652, 10653)
POINTS = ((251,250,6512,3892,35836), (252,251,6516,3893,35837),
          (253,252,6517,3894,35840), (254,253,6518,3895,35838),
          (255,256,6519,3906,35839))


class Roll(random.Random):
    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


class ZuberiProfiles(unittest.TestCase):
    def test_native_five_slots_have_exact_current_gold_stats_and_their_own_lore(self):
        fields = ('armor_class','max_break_abs','weight','bonus_hp','bonus_st',
                  'bonus_od','bonus_cp','bonus_ce','need_attribs_m','need_attribs',
                  'need_skills_m','need_skills','need_specs_m','need_specs')
        for index, (q,g) in enumerate(zip(PARTS,GOLD)):
            a,b = items.params_of(q),items.params_of(g)
            with self.subTest(piece=q):
                self.assertEqual({k:a.get(k) for k in fields},{k:b.get(k) for k in fields})
                self.assertEqual(a['slot_type'], (0,1,2,4,5)[index])
                self.assertEqual(a['set_type'],11111)
                self.assertIn('Зубери', names.ALL[items.STRING_ID_OFFSET+q])
                self.assertNotEqual(names.ALL[items.DESC_ID_OFFSET+q],names.ALL[items.DESC_ID_OFFSET+g])
                self.assertIn('Bs_U_LVL_10_Q_mod00',items.catalogue()[q][1])
                self.assertEqual((a['cost'],a['g_cost'],a['exchang']), (0,0,0))
                self.assertFalse(items.premium(q))

    def test_separate_cumulative_set_bonus_never_combines_with_gold(self):
        self.assertEqual(sets.bonuses(PARTS),sets.bonuses(GOLD))
        self.assertEqual(sets.pieces(PARTS),( {11111:5}))
        mixed = (PARTS[0],PARTS[1],GOLD[2],GOLD[3],GOLD[4])
        self.assertEqual(sets.pieces(mixed),{11111:2,11184:3})
        # A full Q set's actual equipped bonuses equal the G set, not twice it.
        def worn(types):
            return [dict(type_id=t,root=items.WEAR,slot=slot,brk=1)
                    for t,slot in zip(types,inventory.SET_SLOTS)]
        self.assertEqual(inventory.gear_bonus(worn(PARTS)),inventory.gear_bonus(worn(GOLD)))
        self.assertEqual(sets.look(PARTS), sets.look(GOLD))
        self.assertEqual(sets.look(mixed),0)

    def test_personal_policy_blocks_all_transfers_and_random_retail_acquisition(self):
        import mail
        for q in PARTS:
            with self.subTest(piece=q):
                self.assertFalse(gold_trade.transferable(q))
                self.assertFalse(gold_trade.auctionable(q))
                self.assertTrue(gold_trade.protected(q,items.params_of(q)))
                self.assertFalse(mail.postable(q))
                self.assertFalse(combat.drops_on_death(q))
                self.assertFalse(mob_equipment_loot.random_drop_allowed(q))
                self.assertIn(q,items.REWARD_ONLY_EQUIPMENT)
                self.assertIsNone(setcraft.chain_of(q))
        for giver in (38,39,93,6511):
            self.assertFalse(set(PARTS)&set(items.stock_for(giver)))

    def test_ordinary_repair_matches_gold_without_enabling_maximum_restore(self):
        for q,g in zip(PARTS,GOLD):
            a,b=items.params_of(q),items.params_of(g)
            factory=a['max_break_abs']
            self.assertEqual(a['repair_cost'],b['repair_cost'])
            for ceiling in (factory,factory//2):
                for brk in (0,ceiling//2,ceiling):
                    with self.subTest(piece=q,ceiling=ceiling,brk=brk):
                        # Same actual repair currency amounts as G; restore is separate.
                        self.assertEqual(inventory.repair_prices(a,brk,ceiling)[:2],
                                         inventory.repair_prices(b,brk,ceiling)[:2])
                        self.assertIsNone(restore_policy.quote(q,a,ceiling))
                        wire=gold_trade.client_fields(q)
                        self.assertEqual(wire['a_restore_base'],0)
                        self.assertEqual(wire['g_restore_base'],0)

    def test_exact_random_boundaries_and_correct_part_of_each_site(self):
        for kind,loc,npc,map_id,part in POINTS:
            q=quests.get(kind)
            with self.subTest(quest=kind):
                self.assertEqual(q.draw(Roll(0)),(part,1))
                self.assertEqual(q.draw(Roll(.124999999)),(part,1))
                self.assertEqual(q.draw(Roll(.125)),(6156,2))
                self.assertEqual(q.draw(Roll(.324999999)),(6156,2))
                self.assertEqual(q.draw(Roll(.325)),(6905,1))
                self.assertEqual(q.draw(Roll(.999999999)),(6905,1))
                self.assertEqual(q.wants(),[(map_id,1),(3191,1)])
                self.assertEqual(q.cost_gold,0)
                self.assertEqual(q.rew_gold,0)


class ZuberiPlaythrough(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=QuestFollowup.asyncSetUp
    asyncTearDown=QuestFollowup.asyncTearDown
    at=QuestFollowup.at
    take=QuestFollowup.take
    finish=QuestFollowup.finish
    acks=QuestFollowup.acks

    def purse(self, gold):
        self.s.char.gold=gold
        self.s.char.save(self.store)

    def hand_in(self, qid, choice=0):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=500,q_id=qid,obj_idx=choice))
        return self.acks()

    async def test_purchase_each_map_then_dig_each_native_part_without_replay(self):
        self.purse(500)
        for index,(kind,loc,npc,map_id,part) in enumerate(POINTS):
            self.at(255,6511)
            qid=self.take(18480)
            choice=quests.get(18480).rew_obj.index(map_id)
            self.assertEqual(self.hand_in(qid,choice),[0])
            self.assertEqual(self.s.inv.bag_pieces().get(map_id),1)
            self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
            self.assertEqual(self.store.money(self.s.char_id)[1],500-50*(index+1))
            self.assertNotEqual(self.hand_in(qid,choice),[0])
            self.at(loc,npc)
            dig=self.take(kind)
            with patch.object(quests,'RNG',Roll(0)):
                self.assertEqual(self.finish(dig),[0])
            bag=self.s.inv.bag_pieces()
            self.assertEqual(bag.get(part),1)
            self.assertNotIn(map_id,bag)
            self.assertNotIn(3191,bag)
            self.assertNotEqual(self.finish(dig),[0])
            self.assertEqual(self.s.inv.bag_pieces().get(part),1)
        self.assertTrue(set(PARTS)<=self.s.inv.bag_pieces().keys())
        self.assertEqual(self.store.money(self.s.char_id)[1],250)

    async def test_unrelated_maps_keep_the_original_price_and_free_fragments_have_no_fee(self):
        self.purse(100)
        old=quests.get(250)
        self.assertEqual(old.cost_gold,20)
        self.assertFalse(set(old.rew_obj)&{3892,3893,3894,3895,3906})
        self.at(255,6511)
        qid=self.take(250)
        self.assertEqual(self.hand_in(qid),[0])
        self.assertEqual(self.store.money(self.s.char_id)[1],80)
        free=self.take(256)
        self.assertNotEqual(self.finish(free),[0])
        for material in range(3888,3892):
            self.s.inv.give_pieces(material,1)
        self.s.count_bag()
        before=self.store.money(self.s.char_id)
        self.assertEqual(self.hand_in(free,4),[0])
        self.assertEqual(self.store.money(self.s.char_id),before)
        self.assertEqual(self.s.inv.bag_pieces().get(3906),1)
        # Both routes hand out one tool per map. Digging always consumes it.
        self.assertEqual(self.s.inv.bag_pieces().get(3191),2)
        self.assertFalse(set(range(3888,3892))&self.s.inv.bag_pieces().keys())
        self.assertNotEqual(self.hand_in(free,4),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(3191),2)
        self.assertEqual(quests.get(256).rew_obj,[3892,3893,3894,3895,3906])
        self.assertEqual(quests.get(256).cost_gold,0)
        self.assertEqual(quests.get(256).wants(),[(3888,1),(3889,1),(3890,1),(3891,1)])
        self.assertEqual(gold_trade.afro_sale_unit(3191,items.params_of(3191)),0)
        self.assertEqual(gold_trade.sale_unit(3191,items.params_of(3191)),0)
        self.at(256,6519)
        dig=self.take(255)
        with patch.object(quests,'RNG',Roll(0)):
            self.assertEqual(self.finish(dig),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
        self.assertNotIn(3906,self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(35839),1)
        self.assertEqual(self.store.money(self.s.char_id),before)

    async def test_insufficient_gold_preserves_purse_and_does_not_create_map_or_shovel(self):
        self.purse(49)
        self.at(255,6511)
        qid=self.take(18480)
        before=self.s.inv.rows()
        self.assertNotEqual(self.hand_in(qid),[0])
        self.assertEqual(self.s.inv.rows(),before)
        self.assertEqual(self.store.money(self.s.char_id)[1],49)

    async def test_no_map_or_wrong_map_cannot_dig_and_rollback_preserves_inputs(self):
        self.at(250,6512)
        qid=self.take(251)
        self.s.inv.give_pieces(3893,1)
        self.s.inv.give_pieces(3191,1)
        self.s.count_bag()
        self.assertNotEqual(self.finish(qid),[0])
        self.s.inv.give_pieces(3892,1)
        self.s.count_bag()
        before=copy.deepcopy(self.s.inv.rows())
        with patch.object(self.s.inv,'give_pieces',side_effect=RuntimeError('reward write failed')), \
                patch.object(quests,'RNG',Roll(0)):
            self.assertNotEqual(self.finish(qid),[0])
        self.assertEqual(self.s.inv.rows(),before)
        self.assertFalse(self.store.quest_done(self.s.char_id,251))
        with patch.object(quests,'RNG',Roll(0)):
            self.assertEqual(self.finish(qid),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(35836),1)
        self.assertEqual(self.s.inv.bag_pieces().get(3893),1)

    async def test_duplicate_is_a_personal_spare_not_a_second_set_bonus(self):
        self.at(250,6512)
        for _ in range(2):
            self.s.inv.give_pieces(3892,1)
            self.s.inv.give_pieces(3191,1)
            self.s.count_bag()
            qid=self.take(251)
            with patch.object(quests,'RNG',Roll(0)):
                self.assertEqual(self.finish(qid),[0])
        rows=[r for r in self.s.inv.rows() if r['type_id']==35836]
        self.assertEqual(len(rows),2)
        self.assertNotEqual(rows[0]['uniq'],rows[1]['uniq'])
        self.assertTrue(all(r['slot']==inventory.BAG for r in rows))


class ZuberiMaintenance(unittest.TestCase):
    def setUp(self):
        from test_mortimer_sales import MortimerSales
        MortimerSales.setUp(self)
        self.s.room.loc=self.s.loc
        self.inv.trade=inventory.TradeSession(1,123,36)
        self.store.set_money(self.cid,1000000,10000)
        self.s.char.afro,self.s.char.gold=1000000,10000

    def send_repair(self,row,code):
        self.frames.clear()
        self.inv.repair(dict(obj=inventory.oid_of(row)),code)
        return [p['res'] for cmd,p in self.frames if cmd=='cmdAck']

    def test_actual_broken_piece_repair_charges_shown_amount_and_reduces_ceiling(self):
        for q in PARTS:
            row=self.inv.give_pieces(q,1)[0]
            params=items.params_of(q)
            factory=params['max_break_abs']
            self.store.update_item(row['uniq'],brk=0,max_break_cur=factory)
            row=self.store.item(row['uniq'])
            before=self.store.money(self.cid)
            shown=inventory.repair_prices(params,0,factory)[0]
            self.assertGreater(shown,0)
            self.assertEqual(self.send_repair(row,inventory.UPD_REPAIR),[0])
            after=self.store.item(row['uniq'])
            self.assertEqual((after['brk'],after['max_break_cur']), (factory*9//10,)*2)
            self.assertEqual(self.store.money(self.cid),(before[0]-shown,before[1]))
            self.assertEqual(after['type_id'],q)
            self.assertEqual(after['char_id'],self.cid)

    def test_actual_restore_and_npc_sale_refuse_without_item_or_money_changes(self):
        for q in PARTS:
            row=self.inv.give_pieces(q,1)[0]
            self.store.update_item(row['uniq'],brk=1,max_break_cur=10)
            row=dict(self.store.item(row['uniq']))
            before=self.store.money(self.cid)
            self.assertNotEqual(self.send_repair(row,inventory.UPD_RESTORE),[0])
            self.frames.clear()
            self.inv.sell(dict(obj=inventory.oid_of(row),param=1))
            self.assertNotEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
            self.assertEqual(dict(self.store.item(row['uniq'])),row)
            self.assertEqual(self.store.money(self.cid),before)


if __name__=='__main__':
    run_cases(ZuberiProfiles,ZuberiPlaythrough,ZuberiMaintenance)
