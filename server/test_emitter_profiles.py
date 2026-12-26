"""Approved public emitters: real dose/shot accounting and personal policies."""
import json
import math
import time
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import auction
import barter
import combat
import gold_trade
import inventory
import items
import mail
import progression
import prototype
import repair_policy
import restore_policy
from test_release_battle import BattleFixes
from testkit import run_cases


class EmitterProfiles(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store = self.case.store
        self.frames = self.s.writer.frames
        self.s.over_weight = lambda *_:False

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def ack(self):
        return [p['res'] for c,p in self.frames if c == 'cmdAck']

    def finish_timer(self, timer):
        callback,args = timer._callback,timer._args
        timer.cancel()
        callback(*args)
        return callback,args

    async def test_native_knife_and_pistol_spread_and_owner_shotgun_profile(self):
        knife = items.params_of(items.EMITTER_KNIFE)
        self.assertEqual((knife['h_damage_min'],knife['h_damage_max']), (0,200))
        self.assertEqual((knife['st_damage_min'],knife['st_damage_max']), (0,0))
        self.assertEqual((knife['max_range'],knife['strike_cost'],knife['strike_time']), (1.7,0,600))
        self.assertEqual((knife['max_break_abs'],knife['weight'],knife['cost']), (10000,1531,12000))
        pistol = items.params_of(1569)
        self.assertEqual((pistol['h_damage_min'][0],pistol['h_damage_max'][0]), (200,600))
        self.assertAlmostEqual(pistol['target_size'][0]/pistol['max_range'][0]*100,5.7)
        shotgun = items.params_of(1570)
        self.assertEqual(shotgun['h_damage_min'],[300,250,200])
        self.assertEqual(shotgun['h_damage_max'],[300,250,200])
        self.assertEqual(shotgun['fire_mods'],[3,6,9])
        self.assertEqual(shotgun['fire_times'],[700,900,1200])
        self.assertEqual(shotgun['fire_costs'],[11,20,30])
        self.assertEqual(shotgun['max_range'],[9,9,9])
        self.assertEqual(shotgun['end_opt_range'],[9,9,9])
        self.assertEqual([round(c/r*100,6) for c,r in zip(shotgun['target_size'],shotgun['max_range'])], [7,10,11])

    async def test_real_heal_consumes_one_of_7000_doses_after_600ms_for_existing_ap(self):
        ch,f = self.s.character(),self.s.combat
        ch.attrib[progression.CONSTITUTION] = 100
        ch.attrib[progression.INTELLECT] = 0
        ch.set_skill(progression.MEDICINE,0)
        ch.set_spec(combat.SPEC_SURGERY,0)
        ch.set_spec(combat.SPEC_FIRST_AID,0)
        ch.hp,ch.sp = 10,123
        f.ap = 100
        row = self.s.inv.give_pieces(items.EMITTER_HEALER,1)[0]
        self.assertEqual(row['use_count'],7000)
        self.assertEqual(items.params_of(row['type_id'])['cost'],12000)
        self.frames.clear()
        f.use_heal(dict(obj=inventory.oid_of(row)),inventory.USE_IDLE)
        self.assertEqual(self.ack(),[inventory.RES_OK])
        self.assertEqual([p['duration'] for c,p in self.frames if c == 'actionStart'],[600])
        self.assertEqual((ch.hp,ch.sp,self.store.item(row['uniq'])['use_count']), (10,123,7000))
        before_ap = f.ap
        callback,args = self.finish_timer(f.healing)
        self.assertEqual((ch.hp,ch.sp,f.ap), (510,123,before_ap-6))
        self.assertEqual(self.store.item(row['uniq'])['use_count'],6999)
        # Replay the actual scheduler callback, including its action revision.
        callback(*args)
        self.assertEqual((ch.hp,ch.sp,f.ap), (510,123,before_ap-6))
        self.assertEqual(self.store.item(row['uniq'])['use_count'],6999)
        self.assertFalse(items.heapable(row['type_id']))
        self.assertFalse(items.no_combat(row['type_id']))

    async def test_healer_last_dose_deletes_item_and_failed_consumption_heals_nothing(self):
        ch,f = self.s.character(),self.s.combat
        row = self.s.inv.give_pieces(items.EMITTER_HEALER,1)[0]
        self.store.update_item(row['uniq'],use_count=1)
        ch.hp = 1
        f.use_heal(dict(obj=inventory.oid_of(row)),inventory.USE_IDLE)
        before = ch.hp,f.ap,self.store.item(row['uniq'])
        with patch.object(self.store,'delete_item',side_effect=RuntimeError('dose failure')):
            self.finish_timer(f.healing)
        self.assertEqual((ch.hp,f.ap,self.store.item(row['uniq'])),before)
        f.use_heal(dict(obj=inventory.oid_of(row)),inventory.USE_IDLE)
        self.finish_timer(f.healing)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertGreater(ch.hp,before[0])

    async def test_real_fire_now_uses_1_2_3_batteries_without_new_unit_price(self):
        row = self.s.inv.give_pieces(1570,1)[0]
        self.store.update_item(row['uniq'],slot=inventory.PRIMARY,ammo_type=6190,ammo_count=10)
        f,rc = self.s.combat,self.case.rc
        observed = []
        def burst(shooter,target,hexcell,weapon,live,others,**kw):
            observed.append((weapon.num_shots,live))
            return 0,0,0,False
        with patch.object(rc,'burst',side_effect=burst):
            for mode,(pellets,cost) in enumerate(((3,11),(6,20),(9,30))):
                self.store.update_item(row['uniq'],cur_mode=mode,ammo_count=10,brk=10000)
                f.ap,f.recovery_until = 200,0
                self.frames.clear()
                f.use_fire(dict(obj=inventory.oid_of(row),target='000000001'))
                self.assertEqual(self.ack(),[inventory.RES_OK])
                self.assertEqual([p['num_shots'] for c,p in self.frames if c == 'faAim'],[pellets])
                self.finish_timer(f.aim)
                current = self.store.item(row['uniq'])
                spent = mode + 1
                self.assertEqual((current['ammo_count'],f.ap),(10-spent,200-cost))
                wear=spent*combat.WEAR_PER_ROUND*inventory.wear_multiplier(current,self.s.character())
                self.assertGreaterEqual(current['brk'],10000-math.ceil(wear))
                self.assertLessEqual(current['brk'],10000-math.floor(wear))
        self.assertEqual(observed,[(3,3),(6,6),(9,9)])
        battery = items.params_of(6190)
        self.assertEqual((battery['cost'],battery['sell_num']),(200000,20))
        self.assertEqual(battery['cost']/battery['sell_num'],10000)

    async def test_actual_barter_mail_and_auction_refuse_every_personal_type_without_mutation(self):
        other = self.case.players[1]
        deal = barter.Deal(self.s,other)
        deal.open = True
        barter_ = barter.Barter(self.s,self.store,None)
        mail_ = mail.Mail(self.s,self.store,None)
        auction_ = auction.Auction(self.s,self.store,None)
        purse = self.store.money(self.s.char_id)
        for kind in sorted(items.PERSONAL_EQUIPMENT):
            row = self.s.inv.give_pieces(kind,1)[0]
            before = self.store.item(row['uniq'])
            request = dict(obj=inventory.oid_of(row))
            self.frames.clear()
            barter_.put(deal,deal.proposer,deal.invitee,request)
            self.assertNotEqual(self.ack(),[0],kind)
            self.assertNotIn(row['uniq'],self.s.inv.locked)
            self.frames.clear()
            mail_.sndml(dict(type=mail.LETTER,to='Tester1',item=inventory.oid_of(row)))
            self.assertNotEqual(self.ack(),[0],kind)
            self.frames.clear()
            with patch.object(auction_,'at_auctioneer',return_value=True):
                auction_.create(dict(request,target=1,time=24,a_bid=100,a_buyout=200))
            self.assertNotEqual(self.ack(),[0],kind)
            self.assertEqual(self.store.item(row['uniq']),before)
            self.assertEqual(self.store.money(self.s.char_id),purse)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM auction_lots').fetchone()[0],0)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM mail').fetchone()[0],0)

    async def test_personal_binding_preserves_repair_and_approved_max_restore_tariffs(self):
        self.s.inv.trade = inventory.TradeSession(1,1200)
        for kind in sorted(items.PERSONAL_EQUIPMENT):
            si = items.params_of(kind)
            self.assertEqual(si['exchang'],0)
            self.assertFalse(si.get('quest'))
            self.assertFalse(combat.drops_on_death(kind))
            self.assertEqual(gold_trade.afro_sale_unit(kind,si),0)
            fields = gold_trade.client_fields(kind)
            ceiling = si.get('max_break_abs', 0) // 2
            if kind in repair_policy.SCARCE_EQUIPMENT:
                self.assertEqual(restore_policy.quote(kind, si, ceiling), ('afro', 750000))
                self.assertEqual((fields['a_restore_base'], fields['g_restore_base']),
                                 (1500000, 0))
            elif kind == 1008:
                # The ordinary afro restoration tariff also covers this bound model.
                self.assertEqual(restore_policy.quote(kind, si, ceiling), ('afro', 1875))
                self.assertEqual((fields['a_restore_base'], fields['g_restore_base']), (3750, 0))
            else:
                self.assertIsNone(restore_policy.quote(kind, si, ceiling))
                self.assertEqual((fields['a_restore_base'], fields['g_restore_base']), (0, 0))
            if items.root_of(kind) not in items.BREAKABLE_ROOTS:
                continue
            row = self.s.inv.give_pieces(kind,1)[0]
            self.store.update_item(row['uniq'],brk=0)
            before_money = 2000000
            self.store.set_money(self.s.char_id,before_money,0)
            self.s.character().afro = before_money
            zuberi_full_repairs = {35836: 44531, 35837: 26718, 35838: 53437,
                                   35839: 35625, 35840: 17812}
            expected = (zuberi_full_repairs[kind] if kind in zuberi_full_repairs else
                        150000 if kind == 1547 else
                        750000 if kind in repair_policy.SCARCE_EQUIPMENT else int(si['cost']*.3))
            self.frames.clear()
            self.s.inv.repair(dict(obj=inventory.oid_of(row)),inventory.UPD_REPAIR)
            self.assertEqual(self.ack(),[0],kind)
            self.assertEqual(self.store.money(self.s.char_id)[0],before_money-expected,kind)
            self.assertGreater(self.store.item(row['uniq'])['brk'],0)

    async def test_preexisting_auction_lots_cannot_trade_and_expiry_refunds_bid_and_returns_item(self):
        seller,buyer = self.s,self.case.players[1]
        directory = NS(by_pid=lambda pid:None)
        for kind in (prototype.WEAPON,items.EMITTER_KNIFE):
            row = seller.inv.give_pieces(kind,1)[0]
            now = time.time()
            lot = self.store.auction_list(row['uniq'],seller.char_id,dict(
                type_id=kind,root=row['root'],item_json=json.dumps(mail.snapshot(row)),
                seller=seller.char_id,seller_name=seller.nick,currency=auction.AFRO,
                start_bid=100,buyout=200,fee=0,hours=24,created_at=int(now),ends_at=now+60))
            # A legal bid made before deployment: its money is already escrowed.
            purse = self.store.money(buyer.char_id)
            self.store.auction_rebid(lot['id'],150,buyer.char_id,buyer.nick,
                purse=(buyer.char_id,purse[0]-150,purse[1]),was=auction.standing(lot))
            service = auction.Auction(buyer,self.store,directory)
            for operation in (auction.BID,auction.BUYOUT):
                buyer.writer.frames.clear()
                with patch.object(service,'at_auctioneer',return_value=True):
                    service.op(dict(obj=inventory.oid_of(row),type=operation,amount=170))
                self.assertNotEqual([p['res'] for c,p in buyer.writer.frames if c=='cmdAck'],[0])
            seller_service = auction.Auction(seller,self.store,directory)
            with patch.object(seller_service,'at_auctioneer',return_value=True):
                res,then = seller_service._op(dict(obj=inventory.oid_of(row),type=auction.SELL))
            self.assertNotEqual(res,0)
            before_count = self.store.db.execute('SELECT COUNT(*) FROM mail').fetchone()[0]
            auction.sweep(self.store,directory,now=now+61)
            self.assertEqual(self.store.money(buyer.char_id),(purse[0]-150,purse[1]))
            self.assertIsNone(self.store.auction_lot_by_item(row['uniq']))
            letters = self.store.db.execute('SELECT * FROM mail ORDER BY id').fetchall()
            attachments = [(r['to_char'],json.loads(r['items_json'])) for r in letters if json.loads(r['items_json'])]
            self.assertIn((seller.char_id,[mail.snapshot(row)]),attachments)
            self.assertFalse(any(owner==buyer.char_id for owner,snaps in attachments))
            self.assertEqual(len(letters),before_count+2)
            refund = next(r for r in letters if r['to_char']==buyer.char_id and r['afro']==150)
            buyer.writer.frames.clear()
            mail.Mail(buyer,self.store,directory).uldml(dict(id='%x'%refund['id']))
            self.assertEqual([p['res'] for c,p in buyer.writer.frames if c=='cmdAck'],[0])
            self.assertEqual(self.store.money(buyer.char_id),purse)
            auction.sweep(self.store,directory,now=now+62)
            self.assertEqual(self.store.money(buyer.char_id),purse)
            self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM mail').fetchone()[0],before_count+2)

    async def test_existing_short_resources_and_empty_healer_are_not_refilled(self):
        knife = self.s.inv.give_pieces(items.EMITTER_KNIFE,1)[0]
        self.store.update_item(knife['uniq'],brk=71,max_break_cur=95)
        healer = self.s.inv.give_pieces(items.EMITTER_HEALER,1)[0]
        for charges in (1,0):
            self.store.update_item(healer['uniq'],use_count=charges)
            current = self.store.item(healer['uniq'])
            self.assertEqual(inventory.unfilled(current),{})
            snapshot = mail.snapshot(current)
            self.assertEqual(inventory.unfilled(snapshot),{})
            self.assertEqual(snapshot['use_count'],charges)
        self.assertEqual(inventory.unfilled(self.store.item(knife['uniq'])),{})
        self.assertEqual((self.store.item(knife['uniq'])['brk'],self.store.item(knife['uniq'])['max_break_cur']), (71,95))

    async def test_old_unpaid_mail_offer_is_blocked_then_returned_but_old_gift_is_claimable(self):
        seller,buyer = self.s,self.case.players[1]
        directory = NS(by_pid=lambda pid:None)
        buyer.over_weight = lambda *_:False
        service = mail.Mail(buyer,self.store,directory)
        for kind in (prototype.WEAPON,items.EMITTER_KNIFE):
            for mail_kind in (mail.TRADE,mail.TRADE_EXPRESS):
                row = seller.inv.give_pieces(kind,1)[0]
                snap = mail.snapshot(row)
                self.store.delete_item(row['uniq'])
                letter = self.store.mail_send(buyer.char_id,seller.char_id,mail_kind,
                    'Old offer','test',1000,0,json.dumps([snap]))
                before = self.store.mail_letter(letter['id'])
                purses = self.store.money(seller.char_id),self.store.money(buyer.char_id)
                buyer.writer.frames.clear()
                service.uldml(dict(id='%x'%letter['id']))
                self.assertNotEqual([p['res'] for c,p in buyer.writer.frames if c=='cmdAck'],[0])
                self.assertEqual(self.store.mail_letter(letter['id']),before)
                self.assertEqual((self.store.money(seller.char_id),self.store.money(buyer.char_id)),purses)
                self.assertFalse(any(r['type_id']==kind for r in self.store.items_of(buyer.char_id)))
                service.rmvml(dict(id='%x'%letter['id']))
                returned = self.store.mail_letter(letter['id'])
                self.assertEqual((returned['to_char'],returned['returned'],returned['afro']), (seller.char_id,1,0))
                seller.writer.frames.clear()
                mail.Mail(seller,self.store,directory).uldml(dict(id='%x'%letter['id']))
                self.assertEqual(self.ack(),[0])
                self.assertTrue(any(r['type_id']==kind for r in self.store.items_of(seller.char_id)))
            # An ordinary parcel completed its ownership transfer before this
            # policy; its delivery remains claimable, unlike an unpaid sale.
            row = seller.inv.give_pieces(kind,1)[0]
            snap = mail.snapshot(row)
            self.store.delete_item(row['uniq'])
            gift = self.store.mail_send(buyer.char_id,seller.char_id,mail.LETTER,
                'Old gift','test',0,0,json.dumps([snap]))
            buyer.writer.frames.clear()
            service.uldml(dict(id='%x'%gift['id']))
            self.assertEqual([p['res'] for c,p in buyer.writer.frames if c=='cmdAck'],[0])
            self.assertTrue(any(r['type_id']==kind for r in self.store.items_of(buyer.char_id)))


if __name__ == '__main__':
    run_cases(EmitterProfiles)
