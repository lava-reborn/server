"""Current G Zuberi rewards plus legacy Q equipment and maintenance compatibility."""
import copy
from fractions import Fraction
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
BUFFS = (4921, 4941, 3897, 3117, 3211)
MEDICINE = 6906
POINTS = ((251,250,6512,3892,10649), (252,251,6516,3893,10650),
          (253,252,6517,3894,10653), (254,253,6518,3895,10651),
          (255,256,6519,3906,10652))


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

    def test_current_rewards_keep_native_gold_trade_auction_and_death_rules(self):
        import barter
        import mail
        self.assertEqual(quests.get(18480).cost_gold,50)
        self.assertTrue(quests.get(256).repeatable)
        for part in GOLD:
            with self.subTest(piece=part):
                self.assertEqual(items.params_of(part).get('quest'),0)
                self.assertTrue(barter.tradable(part))
                self.assertTrue(gold_trade.transferable(part))
                self.assertTrue(gold_trade.auctionable(part))
                self.assertTrue(mail.postable(part))
                # Purchased G armour is normally kept at death too.
                self.assertFalse(combat.drops_on_death(part))
                self.assertNotIn(part,items.PERSONAL_EQUIPMENT)

    def test_exact_random_boundaries_and_correct_part_of_each_site(self):
        # Category edges express the approved probabilities, independently of
        # the chosen integer denominator in the production data.
        for kind,loc,npc,map_id,part in POINTS:
            q=quests.get(kind)
            with self.subTest(quest=kind):
                self.assertEqual(len(q.rew_random),9)
                total=sum(w for _t,_n,w in q.rew_random)
                expected={part:Fraction(1,8),60042:Fraction(1,4),
                          60045:Fraction(1,4),MEDICINE:Fraction(1,4)}
                expected.update({t:Fraction(1,40) for t in BUFFS})
                self.assertEqual({t:Fraction(w,total) for t,_n,w in q.rew_random},expected)
                self.assertTrue(all(n==1 for _t,n,_w in q.rew_random))
                self.assertEqual(q.draw(Roll(0)),(part,1))
                self.assertEqual(q.draw(Roll(.124999999)),(part,1))
                for low,high,prize in ((.125,.375,60042),(.375,.625,60045),
                                       (.625,.875,MEDICINE),(.875,.9,4921),
                                       (.9,.925,4941),(.925,.95,3897),
                                       (.95,.975,3117),(.975,1.,3211)):
                    self.assertEqual(q.draw(Roll(low)),(prize,1))
                    self.assertEqual(q.draw(Roll(high-1e-9)),(prize,1))
                self.assertEqual(q.wants(),[(map_id,1),(3191,1)])
                self.assertEqual(q.cost_gold,0)
                self.assertEqual(q.rew_gold,0)
                self.assertEqual(q.rew_obj,[])
                self.assertEqual(q.rew_also,[])
                self.assertFalse(any(items.root_of(t)==items.AMMO for t,_n,_w in q.rew_random))

    def test_normal_rewards_live_retail_and_coupon_contents_fit_half_gold_budget(self):
        # Compare actual NPC buy quotes, not g_cost alone: ammo uses sell_num.
        def retail(t,n=1):
            return inventory.buy_price(items.params_of(t),items.root_of(t),n,True)
        for coupon,exchange_id in ((60042,18496),(60045,18499)):
            exchange=quests.get(exchange_id)
            self.assertEqual(exchange.wants(),[(coupon,1)])
            self.assertTrue(exchange.rew_obj)
            prices=[]
            for ammo,count in zip(exchange.rew_obj,exchange.num_rew_obj):
                self.assertEqual(count,20)
                self.assertEqual(items.root_of(ammo),items.AMMO)
                self.assertFalse(items.out_of_game(ammo))
                self.assertFalse(items.acquisition_blocked(ammo))
                self.assertNotIn(ammo,items.TEMPORARILY_DISABLED_AMMUNITION)
                prices.append(retail(ammo,count))
            self.assertGreater(min(prices),0)
            self.assertLessEqual(max(prices),50)
            self.assertLessEqual(retail(coupon),50)
        self.assertEqual(max(retail(t,n) for t,n in zip(
            quests.get(18496).rew_obj,quests.get(18496).num_rew_obj)),20)
        self.assertEqual(max(retail(t,n) for t,n in zip(
            quests.get(18499).rew_obj,quests.get(18499).num_rew_obj)),40)
        self.assertEqual(items.params_of(MEDICINE)['use_count'],20)
        self.assertEqual(inventory.new_fields(MEDICINE)['use_count'],20)
        for t in (MEDICINE,*BUFFS):
            self.assertGreater(retail(t),0)
            self.assertLessEqual(retail(t),50)
            self.assertFalse(items.out_of_game(t))
            self.assertFalse(items.acquisition_blocked(t))
        self.assertEqual(retail(MEDICINE),11)
        self.assertEqual([retail(t) for t in BUFFS],[20,20,10,25,25])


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

    def complete_first_assembly_and_dig(self):
        """Use actual quest hand-ins; only the four prerequisite drops are fixtures."""
        self.at(255,6511)
        qid=self.take(256)
        for material in range(3888,3892):
            self.s.inv.give_pieces(material,1)
        self.s.count_bag()
        self.assertEqual(self.hand_in(qid),[0])
        self.assertTrue(self.store.quest_done(self.s.char_id,256))
        self.at(250,6512)
        dig=self.take(251)
        # Avoid seeding a second helmet into later collection assertions.
        with patch.object(quests,'RNG',Roll(.999999999)):
            self.assertEqual(self.finish(dig),[0])
        self.assertNotIn(3892,self.s.inv.bag_pieces())
        self.assertNotIn(3191,self.s.inv.bag_pieces())

    async def test_purchase_requires_first_assembly_even_for_saved_active_journal(self):
        self.purse(100)
        self.at(255,6511)
        purchase=quests.get(18480)
        self.assertEqual(purchase.need_all,[256])
        self.assertFalse(self.store.quest_done(self.s.char_id,256))
        before=copy.deepcopy(self.s.inv.rows())
        for level in (4,20):
            for skill in self.s.char.skill:
                skill[0]=level
            self.s.char.recalc()
            self.s.char.save(self.store)
            self.assertFalse(self.s.quest_available(purchase))
            self.frames.clear()
            self.s.cmd_q_st(dict(mob=500,q_idx=quests.given_by(6511).index(18480)))
            self.assertNotEqual(self.acks(),[0])
        self.assertFalse(self.store.has_quest(self.s.char_id,18480))
        saved=self.store.take_quest(self.s.char_id,18480,purchase.fresh_progress(),True)
        self.assertNotEqual(self.hand_in(saved),[0])
        self.assertEqual(self.s.inv.rows(),before)
        self.assertEqual(self.store.money(self.s.char_id)[1],100)
        self.assertIsNotNone(self.store.quest(saved))
        self.assertFalse(self.store.quest_done(self.s.char_id,18480))
        self.complete_first_assembly_and_dig()
        self.at(255,6511)
        self.assertTrue(self.s.quest_available(purchase))
        self.assertEqual(self.hand_in(saved),[0])
        self.assertEqual(self.store.money(self.s.char_id)[1],50)
        self.assertEqual(self.s.inv.bag_pieces().get(3892),1)
        self.assertEqual(self.s.inv.bag_pieces().get(3191),1)
        self.assertNotEqual(self.hand_in(saved),[0])
        self.assertEqual(self.store.money(self.s.char_id)[1],50)

    async def test_purchase_each_map_then_dig_each_native_part_without_replay(self):
        self.purse(500)
        self.complete_first_assembly_and_dig()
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
        self.assertTrue(set(GOLD)<=self.s.inv.bag_pieces().keys())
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
        self.assertEqual(self.s.inv.bag_pieces().get(10652),1)
        self.assertEqual(self.store.money(self.s.char_id),before)

    async def test_insufficient_gold_preserves_purse_and_does_not_create_map_or_shovel(self):
        self.purse(49)
        self.complete_first_assembly_and_dig()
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
        self.assertEqual(self.s.inv.bag_pieces().get(10649),1)
        self.assertEqual(self.s.inv.bag_pieces().get(3893),1)

    async def test_repeat_paid_digs_grant_same_ordinary_gold_part_without_lifetime_cap(self):
        import server
        self.purse(200)
        self.complete_first_assembly_and_dig()
        self.assertEqual(server.DAILY_MAX,10)
        daily_before=self.s.daily_available()
        for index in range(2):
            self.at(255,6511)
            bought=self.take(18480)
            self.assertEqual(self.hand_in(bought),[0])
            self.assertEqual(self.store.money(self.s.char_id)[1],200-50*(index+1))
            self.assertEqual(self.s.daily_available(),daily_before-index)
            self.at(250,6512)
            qid=self.take(251)
            self.assertTrue(quests.get(251).repeatable)
            self.assertEqual(quests.get(251).draw(Roll(.124999999)),(10649,1))
            self.assertEqual(quests.get(251).draw(Roll(.125)),(60042,1))
            with patch.object(quests,'RNG',Roll(0)):
                self.assertEqual(self.finish(qid),[0])
            self.assertEqual(self.s.daily_available(),daily_before-index-1)
            current=copy.deepcopy(self.s.inv.rows())
            self.assertNotEqual(self.finish(qid),[0])
            self.assertEqual(self.s.inv.rows(),current)
            self.assertEqual(self.store.money(self.s.char_id)[1],200-50*(index+1))
        rows=[r for r in self.s.inv.rows() if r['type_id']==10649]
        self.assertEqual(len(rows),2)
        self.assertNotEqual(rows[0]['uniq'],rows[1]['uniq'])
        self.assertTrue(all(r['slot']==inventory.BAG for r in rows))
        self.assertFalse(set(PARTS)&self.s.inv.bag_pieces().keys())

    async def test_normal_families_grant_exactly_one_prize_and_both_coupons_redeem(self):
        self.purse(500)
        self.complete_first_assembly_and_dig()
        for roll,prize in ((.125,60042),(.375,60045),(.625,MEDICINE),
                           (.875,4921),(.9,4941),(.925,3897),
                           (.95,3117),(.975,3211)):
            self.at(255,6511)
            bought=self.take(18480)
            self.assertEqual(self.hand_in(bought),[0])
            self.at(250,6512)
            dig=self.take(251)
            expected=self.s.inv.bag_pieces().copy()
            for t,n in ((3892,1),(3191,1)):
                expected[t]-=n
                if not expected[t]:
                    del expected[t]
            expected[prize]=expected.get(prize,0)+1
            with patch.object(quests,'RNG',Roll(roll)):
                self.assertEqual(self.finish(dig),[0])
            self.assertEqual(self.s.inv.bag_pieces(),expected)
            if prize==MEDICINE:
                actual=[r for r in self.s.inv.rows() if r['type_id']==MEDICINE]
                self.assertEqual(len(actual),1)
                self.assertEqual(actual[0]['use_count'],20)
            before=copy.deepcopy(self.s.inv.rows())
            self.assertNotEqual(self.finish(dig),[0])
            self.assertEqual(self.s.inv.rows(),before)
        self.assertEqual(self.s.daily_available(),0)
        self.assertEqual(self.store.money(self.s.char_id)[1],100)
        # These are the existing services at Huxley, usable even when the
        # ten ordinary daily tasks are spent. No new coupon logic is needed.
        self.at(261,5766)
        for coupon,exchange_id in ((60042,18496),(60045,18499)):
            q=quests.get(exchange_id)
            expected=self.s.inv.bag_pieces().copy()
            expected[coupon]-=1
            if not expected[coupon]:
                del expected[coupon]
            expected[q.rew_obj[0]]=expected.get(q.rew_obj[0],0)+20
            ticket=self.take(exchange_id)
            self.assertEqual(self.hand_in(ticket),[0])
            self.assertEqual(self.s.inv.bag_pieces(),expected)
            self.assertNotEqual(self.hand_in(ticket),[0])
        self.assertEqual(self.store.money(self.s.char_id)[1],100)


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



class OldTreasureMaps(unittest.IsolatedAsyncioTestCase):
    asyncSetUp=QuestFollowup.asyncSetUp
    asyncTearDown=QuestFollowup.asyncTearDown
    at=QuestFollowup.at
    take=QuestFollowup.take
    finish=QuestFollowup.finish
    acks=QuestFollowup.acks
    purse=ZuberiPlaythrough.purse
    hand_in=ZuberiPlaythrough.hand_in
    POINTS=((260,68,2096,5504),(261,146,2097,5505),(263,139,2099,5507),
            (265,262,2101,5509),(266,189,2102,5510))

    def test_exact_old_pool_keeps_category_chances_and_hidden_maps_closed(self):
        expected={7620:(1,Fraction(1,20)),6152:(10,Fraction(1,8)),
                  6164:(10,Fraction(1,8)),6905:(1,Fraction(7,10))}
        for qt,loc,npc,map_id in self.POINTS:
            q=quests.get(qt);total=sum(w for t,n,w in q.rew_random)
            self.assertEqual({t:(n,Fraction(w,total))for t,n,w in q.rew_random},expected)
            self.assertEqual(q.wants(),[(map_id,1),(3191,1)])
            for value,prize in ((.025,(7620,1)),(.1125,(6152,10)),
                                (.2375,(6164,10)),(.65,(6905,1))):
                self.assertEqual(q.draw(Roll(value)),prize)
        self.assertEqual(set(quests.get(250).rew_obj),{row[3] for row in self.POINTS})
        self.assertEqual(quests.get(250).cost_gold,20)
        for qt in (262,264):
            self.assertFalse(quests.get(qt).give)
            self.assertFalse(quests.get(qt).take)
        for t in (6152,6164):
            self.assertEqual(items.root_of(t),items.AMMO)
            self.assertIsNone(items.ammunition_use_error(t))

    async def test_native_purchase_all_five_maps_awards_ten_ek_or_bb_once_and_consumes_tools(self):
        self.purse(200)
        for qt,loc,npc,map_id in self.POINTS:
            for roll,ammo in ((.1125,6152),(.2375,6164)):
                self.at(255,6511)
                before=self.store.money(self.s.char_id)
                purchase=self.take(250)
                choice=quests.get(250).rew_obj.index(map_id)
                self.assertEqual(self.hand_in(purchase,choice),[0])
                self.assertEqual(self.store.money(self.s.char_id),(before[0],before[1]-20))
                self.at(loc,npc);dig=self.take(qt)
                counts=dict(self.s.inv.bag_pieces())
                with patch.object(quests,'RNG',Roll(roll)):
                    self.assertEqual(self.finish(dig),[0])
                after=self.s.inv.bag_pieces()
                self.assertEqual(after.get(ammo,0)-counts.get(ammo,0),10)
                other=6164 if ammo==6152 else 6152
                self.assertEqual(after.get(other,0),counts.get(other,0))
                self.assertNotIn(map_id,after);self.assertNotIn(3191,after)
                self.assertNotEqual(self.finish(dig),[0])
                self.assertEqual(self.s.inv.bag_pieces(),after)
        self.assertEqual(self.s.inv.bag_pieces().get(6152),50)
        self.assertEqual(self.s.inv.bag_pieces().get(6164),50)
        self.assertEqual(self.store.money(self.s.char_id)[1],0)
        self.assertEqual(self.s.daily_available(),0)
        # The global cap applies to hand-in; accepting the next task remains
        # possible. A capped hand-in must not consume its map or shovel.
        self.s.inv.give_pieces(5504,1);self.s.inv.give_pieces(3191,1)
        self.at(68,2096);capped=self.take(260)
        before=copy.deepcopy(self.s.inv.rows())
        self.assertNotEqual(self.finish(capped),[0])
        self.assertEqual(self.s.inv.rows(),before)
        self.assertIsNotNone(self.store.quest(capped))

    async def test_failed_ammo_grant_rolls_back_map_shovel_and_history_then_retries_once(self):
        self.purse(20);self.at(255,6511)
        purchase=self.take(250)
        self.assertEqual(self.hand_in(purchase,quests.get(250).rew_obj.index(5504)),[0])
        self.at(68,2096);dig=self.take(260)
        before=copy.deepcopy(self.s.inv.rows())
        with patch.object(quests,'RNG',Roll(.2375)),patch.object(
                self.s.inv,'give_pieces',side_effect=RuntimeError('ammo reward failed')):
            self.assertNotEqual(self.finish(dig),[0])
        self.assertEqual(self.s.inv.rows(),before)
        self.assertFalse(self.store.quest_done(self.s.char_id,260))
        self.assertIsNotNone(self.store.quest(dig))
        with patch.object(quests,'RNG',Roll(.2375)):
            self.assertEqual(self.finish(dig),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(6164),10)
        self.assertNotIn(5504,self.s.inv.bag_pieces())
        self.assertNotIn(3191,self.s.inv.bag_pieces())
        self.assertNotEqual(self.finish(dig),[0])

if __name__=='__main__':
    run_cases(ZuberiProfiles,ZuberiPlaythrough,ZuberiMaintenance,OldTreasureMaps)
