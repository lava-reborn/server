"""UFO discovery, personal lifetime choice and paid supply via native handlers."""
import json
import unittest
from unittest.mock import patch

import inventory
import items
import names
import progression
import quests
import server
import ufo_quests as ufo
import world
from test_bar_recovery import BarRecovery
from test_release_battle import Writer
from testkit import run_cases


class UFOQuestChain(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BarRecovery.asyncSetUp
    asyncTearDown = BarRecovery.asyncTearDown
    at = BarRecovery.at
    entered = BarRecovery.entered
    npc = BarRecovery.npc
    take = BarRecovery.take

    def visit(self, place, actor):
        self.at(place)
        self.s.on_map = False
        self.s.pos = self.s.room.npc(self.npc(actor))[0]
        self.s.gx, self.s.gy = world.cell_of(place)

    def level(self, value):
        for skill in self.s.char.skill:
            skill[0] = value
        self.s.char.recalc()
        self.s.char.save(self.store)

    def purse(self, afro=1000000, gold=1000):
        self.store.set_money(self.s.char_id, afro, gold)
        self.s.char.afro, self.s.char.gold = afro, gold

    def accept(self, kind, actor):
        qid, acks = self.take(kind, actor)
        self.assertEqual(acks, [0])
        self.assertIsNotNone(qid)
        return qid

    def finish(self, qid, actor, choice=0, eid=None):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=self.npc(actor) if eid is None else eid,
                            q_id=qid, obj_idx=choice))
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def open_battery_shop(self):
        self.visit(50,ufo.MASTER)
        eid=self.npc(ufo.MASTER)
        self.frames.clear()
        self.s.send_npc_info(eid)
        info=next(p for c,p in self.frames if c=='userInfo_Trader')
        self.assertEqual(info['type_list'],[ufo.BATTERY])
        self.assertEqual((info['can_trade'],info['can_repair']),(1,0))
        self.assertNotIn(ufo.BATTERY_PURCHASE,info['give_quests'])
        self.assertIn(ufo.CONVERT,info['give_quests'])
        self.s.cmd_ss_create(dict(s_type=inventory.SESSION_TRADE,target=eid))
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
        self.assertIsNotNone(self.s.inv.trade)
        self.frames.clear()

    def buy_batteries(self, count, status=inventory.UPD_BUY):
        self.frames.clear()
        self.s.cmd_ss_upd(dict(s_status=status,obj='0',param=count))
        return [p['res'] for c,p in self.frames if c=='cmdAck']

    def cancel(self, qid):
        self.frames.clear()
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])

    def ready_conversion(self):
        self.level(10)
        self.purse()
        self.visit(50, ufo.MASTER)
        knife = self.s.inv.give_pieces(ufo.KNIFE, 1)[0]
        self.s.inv.give_pieces(ufo.KIT, 1)
        return knife, self.accept(ufo.CONVERT, ufo.MASTER)

    def snapshot(self):
        return (self.s.inv.rows(), self.store.money(self.s.char_id),
                [(r['q_id'],r['type'],r['progress_json']) for r in self.store.quests(self.s.char_id)])

    def relog(self):
        # A fresh native Session and Character read persisted entitlement and
        # instances; this fixture deliberately omits only socket scene loading.
        old = self.s
        fresh = server.Session(Writer(), 'local-relogin')
        fresh.char_id = old.char_id
        fresh.active = dict(self.store.character(old.char_id))
        fresh.char = progression.Character.load(self.store,old.char_id)
        fresh.hold_line = lambda _: None
        fresh.cancel_travel = lambda: None
        self.case.players.append(fresh)
        self.s = fresh
        self.frames = fresh.writer.frames

    async def test_level_ten_route_crate_without_killgate_one_find_cancel_and_relog(self):
        self.level(9)
        self.visit(36,ufo.BARRY)
        self.assertNotEqual(self.take(ufo.LEAD,ufo.BARRY)[1],[0])
        self.level(10)
        first=self.accept(ufo.LEAD,ufo.BARRY)
        self.visit(123,ufo.BOX)
        self.assertEqual(self.finish(first,ufo.BOX),[0])
        self.assertEqual(world.cell_of(123),(6102,1848))
        self.assertEqual(sum(t==98 for _c,t in self.s.loc.spawns),4)
        self.assertEqual(names.text(ufo.BOX),'Неопознанный ящик')
        qid=self.accept(ufo.FIND,ufo.BOX)
        self.cancel(qid)
        self.assertNotIn(ufo.KNIFE,self.s.inv.bag_pieces())
        qid=self.accept(ufo.FIND,ufo.BOX)
        self.assertEqual(self.finish(qid,ufo.BOX),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(ufo.KNIFE),1)
        self.assertNotEqual(self.finish(qid,ufo.BOX),[0])
        self.s.inv.take_pieces(ufo.KNIFE,1)
        self.relog()
        self.visit(123,ufo.BOX)
        self.assertNotEqual(self.take(ufo.FIND,ufo.BOX)[1],[0])
        self.assertNotIn(ufo.KNIFE,self.s.inv.bag_pieces())

    async def test_each_of_three_choices_consumes_one_old_knife_kit_and_ten_gold(self):
        for index,form in enumerate(ufo.FORMS):
            with self.subTest(form=form):
                self.s=self.case.players[index]
                self.frames=self.s.writer.frames
                knife,qid=self.ready_conversion()
                before=self.store.money(self.s.char_id)
                self.assertEqual(self.finish(qid,ufo.MASTER,index),[0])
                self.assertEqual(self.store.money(self.s.char_id),(before[0],before[1]-1000))
                self.assertIsNone(self.store.item(knife['uniq']))
                self.assertEqual(self.s.inv.bag_pieces().get(form),1)
                self.assertNotIn(ufo.KIT,self.s.inv.bag_pieces())
                self.assertNotIn(1571,self.s.inv.bag_pieces())
                self.assertNotEqual(self.finish(qid,ufo.MASTER,index),[0])

    async def test_fresh_player_barry_crate_maurizio_purchase_master_and_battery(self):
        self.level(10)
        self.purse(300000,1000)
        self.visit(36,ufo.BARRY)
        route=self.accept(ufo.LEAD,ufo.BARRY)
        self.visit(123,ufo.BOX)
        self.assertEqual(self.finish(route,ufo.BOX),[0])
        found=self.accept(ufo.FIND,ufo.BOX)
        self.assertEqual(self.finish(found,ufo.BOX),[0])
        self.visit(50,ufo.MASTER)
        research=self.accept(ufo.CONVERT,ufo.MASTER)
        self.assertNotEqual(self.finish(research,ufo.MASTER,0),[0])
        self.visit(60,6522)
        bought=self.accept(18445,6522)
        self.assertEqual(self.finish(bought,6522),[0])
        self.assertEqual(self.store.money(self.s.char_id),(50000,1000))
        self.visit(50,ufo.MASTER)
        self.assertEqual(self.finish(research,ufo.MASTER,0),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(1569),1)
        self.assertNotIn(ufo.KNIFE,self.s.inv.bag_pieces())
        self.assertNotIn(ufo.KIT,self.s.inv.bag_pieces())
        self.assertEqual(self.store.money(self.s.char_id),(50000,0))
        self.assertNotIn(ufo.BATTERY,self.s.inv.bag_pieces())
        self.open_battery_shop()
        self.assertEqual(self.buy_batteries(1),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(ufo.BATTERY),1)
        self.assertEqual(self.store.money(self.s.char_id),(40000,0))

    async def test_insufficient_money_missing_kit_invalid_choice_and_lower_level_preserve_inputs(self):
        knife,qid=self.ready_conversion()
        self.purse(gold=999)
        before=self.snapshot()
        self.assertNotEqual(self.finish(qid,ufo.MASTER),[0])
        self.assertEqual(self.snapshot(),before)
        self.purse()
        self.s.inv.take_pieces(ufo.KIT,1)
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid,ufo.MASTER),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.s.inv.give_pieces(ufo.KIT,1)
        for choice in (-1,3,999):
            before=self.s.inv.rows(),self.store.money(self.s.char_id)
            self.assertNotEqual(self.finish(qid,ufo.MASTER,choice),[0])
            self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.level(9)
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid,ufo.MASTER),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)

    async def test_cancel_does_not_spend_knife_kit_gold_or_reset_wear(self):
        knife,qid=self.ready_conversion()
        self.store.update_item(knife['uniq'],brk=25,max_break_cur=2500)
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.cancel(qid)
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.assertFalse(self.store.quest_done(self.s.char_id,ufo.CONVERT))
        qid=self.accept(ufo.CONVERT,ufo.MASTER)
        self.assertEqual(self.finish(qid,ufo.MASTER,2),[0])

    async def test_old_duplicate_instances_and_deleted_form_cannot_convert_again_after_relog(self):
        knife,qid=self.ready_conversion()
        q=quests.get(ufo.CONVERT)
        old=self.store.take_quest(self.s.char_id,q.type,q.fresh_progress(),False)
        self.assertEqual(self.finish(qid,ufo.MASTER),[0])
        self.s.inv.take_pieces(ufo.FORMS[0],1)
        self.s.inv.give_pieces(ufo.KNIFE,1)
        self.s.inv.give_pieces(ufo.KIT,1)
        self.purse()
        self.relog()
        self.visit(50,ufo.MASTER)
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(old,ufo.MASTER,1),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.assertNotEqual(self.take(ufo.CONVERT,ufo.MASTER)[1],[0])

    async def test_existing_form_in_bank_mail_or_auction_blocks_old_find_and_conversion(self):
        self.level(10)
        self.purse()
        self.store.finish_quest(0,self.s.char_id,ufo.LEAD)
        self.visit(123,ufo.BOX)
        find=self.accept(ufo.FIND,ufo.BOX)
        self.visit(50,ufo.MASTER)
        conversion=self.accept(ufo.CONVERT,ufo.MASTER)
        self.s.inv.give_pieces(ufo.KIT,1)
        for index,place in enumerate(('bank','mail','auction')):
            with self.subTest(place=place):
                row=self.s.inv.create(ufo.FORMS[index],1,slot=inventory.BANK)
                if place=='mail':
                    self.store.delete_item(row['uniq'])
                    self.store.mail_send(self.s.char_id,0,0,'legacy','',0,0,json.dumps([dict(row)]))
                elif place=='auction':
                    # Preserve a pre-binding legacy lot exactly as the Store
                    # does; new personal forms cannot be listed by handlers.
                    lot=dict(item_uniq=row['uniq'],type_id=row['type_id'],root=row['root'],
                             item_json=json.dumps(dict(row)),seller=self.s.char_id,
                             seller_name='Legacy',currency=0,start_bid=1,buyout=0,
                             fee=0,hours=24,created_at=1,ends_at=2)
                    self.assertTrue(self.store.auction_list(row['uniq'],self.s.char_id,lot))
                self.visit(123,ufo.BOX)
                before=self.s.inv.rows(),self.store.money(self.s.char_id)
                self.assertNotEqual(self.finish(find,ufo.BOX),[0])
                self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
                self.s.inv.give_pieces(ufo.KNIFE,1)
                before=self.s.inv.rows(),self.store.money(self.s.char_id)
                self.visit(50,ufo.MASTER)
                self.assertNotEqual(self.finish(conversion,ufo.MASTER,index),[0])
                self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
                self.store.db.execute('DELETE FROM items WHERE uniq=?',(row['uniq'],))
                self.store.db.execute('DELETE FROM mail WHERE to_char=?',(self.s.char_id,))
                self.store.db.execute('DELETE FROM auction_lots WHERE seller=?',(self.s.char_id,))
                self.store.db.commit()
                self.s.inv.take_pieces(ufo.KNIFE,1)

    async def test_history_of_any_known_form_reward_blocks_old_conversion_before_inputs(self):
        knife,qid=self.ready_conversion()
        legacy=dict(type=18599,kind='del_obj',obj=0,name='Legacy choice',
                    give=[ufo.MASTER],take=[ufo.MASTER],rew_obj=[1571],num_rew_obj=[1])
        with patch.dict(quests.QUESTS,{18599:quests.Quest(legacy)}):
            self.store.finish_quest(0,self.s.char_id,18599)
            before=self.s.inv.rows(),self.store.money(self.s.char_id)
            self.assertNotEqual(self.finish(qid,ufo.MASTER),[0])
            self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)

    async def test_rollback_restores_items_fee_and_entitlement_without_success_frames(self):
        knife,qid=self.ready_conversion()
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        with patch.object(self.s,'push_money',side_effect=RuntimeError('after fee save')):
            self.assertNotEqual(self.finish(qid,ufo.MASTER,1),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(self.s.char_id,ufo.CONVERT))
        self.assertFalse(any(c=='ss_obj_status' and p.get('status')==1 for c,p in self.frames))
        self.assertEqual(self.finish(qid,ufo.MASTER,1),[0])

    async def test_wrong_actor_stale_id_and_remote_handin_cannot_spend_inputs(self):
        knife,qid=self.ready_conversion()
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid,ufo.MASTER,eid=999999),[0])
        self.s.pos=0
        self.assertNotEqual(self.finish(qid,ufo.MASTER),[0])
        self.visit(60,6522)
        self.assertNotEqual(self.finish(qid,6522),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)

    async def test_shop_one_and_full_pack_charge_exactly_and_keep_native_compatibility(self):
        self.level(0)
        self.purse(500000,0)
        self.open_battery_shop()
        si=items.params_of(ufo.BATTERY)
        self.assertEqual((si['sell_num'],si['cost']),(20,200000))
        self.assertEqual(inventory.buy_price(si,items.AMMO,1),10000)
        self.assertEqual(inventory.buy_price(si,items.AMMO,20),200000)
        self.assertEqual(self.buy_batteries(1),[0])
        self.assertEqual(self.store.money(self.s.char_id),(490000,0))
        self.assertEqual(self.s.inv.bag_pieces().get(ufo.BATTERY),1)
        self.assertEqual(self.buy_batteries(20),[0])
        self.assertEqual(self.store.money(self.s.char_id),(290000,0))
        self.assertEqual(self.s.inv.bag_pieces().get(ufo.BATTERY),21)
        for weapon in (1569,1570):
            self.assertIn(ufo.BATTERY,items.params_of(weapon)['comp_array'])
        self.assertNotIn(ufo.BATTERY_PURCHASE,quests.given_by(ufo.MASTER))
        self.assertFalse(ufo.available(self.s,quests.get(ufo.BATTERY_PURCHASE),self.store))

    async def test_shop_no_money_overload_and_wrong_currency_preserve_purse_and_items(self):
        self.purse(9999,10000)
        self.open_battery_shop()
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.assertEqual(self.buy_batteries(1),[inventory.RES_NO_MONEY])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.assertEqual(self.buy_batteries(1,inventory.UPD_BUY_GOLD),[inventory.RES_REFUSED])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.purse(1000000,10000)
        with patch.object(self.s.inv,'carry_limit',return_value=0):
            before=self.s.inv.rows(),self.store.money(self.s.char_id)
            self.assertEqual(self.buy_batteries(20),[inventory.RES_OVERLOAD])
            self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)

    async def test_shop_failed_create_rolls_back_money_and_sale_cannot_profit(self):
        self.purse(1000000,0)
        self.open_battery_shop()
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        with patch.object(self.s.inv,'create',side_effect=RuntimeError('test rollback')):
            self.assertEqual(self.buy_batteries(20),[inventory.RES_REFUSED])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        self.assertEqual(self.buy_batteries(20),[0])
        battery=next(r for r in self.s.inv.rows() if r['type_id']==ufo.BATTERY)
        self.frames.clear()
        self.s.cmd_ss_upd(dict(s_status=inventory.UPD_SELL,obj=inventory.oid_of(battery),param=20))
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
        self.assertLess(self.store.money(self.s.char_id)[0],1000000)
        self.assertNotIn(ufo.BATTERY,self.s.inv.bag_pieces())

    async def test_legacy_battery_service_and_forged_repair_are_refused(self):
        self.level(10);self.purse()
        self.open_battery_shop()
        q=quests.get(ufo.BATTERY_PURCHASE)
        old=self.store.take_quest(self.s.char_id,q.type,q.fresh_progress(),False)
        before=self.s.inv.rows(),self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(old,ufo.MASTER),[0])
        self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)
        # The new ammo counter must not accidentally add repair/restoration.
        row=self.s.inv.give_pieces(25566,1)[0]
        self.store.update_item(row['uniq'],brk=1,max_break_cur=10)
        for code in (inventory.UPD_REPAIR,inventory.UPD_REPAIR_GOLD,inventory.UPD_RESTORE):
            before=self.s.inv.rows(),self.store.money(self.s.char_id)
            self.frames.clear()
            self.s.cmd_ss_upd(dict(s_status=code,obj=inventory.oid_of(row)))
            self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[inventory.RES_REFUSED])
            self.assertEqual((self.s.inv.rows(),self.store.money(self.s.char_id)),before)


if __name__=='__main__':
    run_cases(UFOQuestChain)
