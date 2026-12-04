"""Personal statues: real command/storage paths and recoverable legacy escrow."""
import json
import time
from types import SimpleNamespace as NS
import unittest

import auction
import barter
import combat
import inventory
import items
import mail
from protocol import decode
from test_ground_transfer_atomic import GroundTransfers
from test_mail_gold_loot import MailGoldLootTests
import transmutation as tm
from testkit import run_cases


class StatueOwnership(unittest.TestCase):
    setUp=MailGoldLootTests.setUp
    give=MailGoldLootTests.give
    state=MailGoldLootTests.state

    def house(self):
        value=auction.Auction(self.s,self.store,self.directory)
        value.at_auctioneer=lambda p:True
        return value

    def legacy_lot(self,fig,expired=False,bid=False):
        row=self.give(fig)
        lot=self.store.auction_list(row['uniq'],self.cid,dict(type_id=fig,root=row['root'],item_json=json.dumps(mail.snapshot(row)),
            seller=self.cid,seller_name=self.s.nick,currency=auction.AFRO,start_bid=100,buyout=200,
            fee=25,hours=24,created_at=int(time.time())-10,ends_at=time.time()+(-1 if expired else 1000)))
        if bid:
            self.store.auction_rebid(lot['id'],100,self.recipient,'Recipient')
            lot=self.store.auction_lot(lot['id'])
        return lot

    def test_commands_refuse_barter_mail_auction_and_npc_sale_without_loss(self):
        dealer=barter.Barter(self.s,self.store,self.directory)
        deal=barter.Deal(self.s,NS(char_id=self.recipient,nick='Recipient'))
        deal.open=True;dealer.deal=deal
        for fig in tm.FIGURES:
            row=self.give(fig)
            before=self.state()
            self.frames.clear()
            command,params=decode('ss_upd;s_status=3;obj=x%s;'%inventory.oid_of(row))
            self.assertTrue(dealer.ss_upd(params))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=barter.RES_CANT)))
            self.assertEqual(self.state(),before)
            self.assertFalse(deal.side(self.s).items)
            for kind in (mail.LETTER,mail.LETTER_EXPRESS,mail.TRADE,mail.TRADE_EXPRESS):
                self.frames.clear()
                cmd,params=decode('sndml;to=@Recipient@;subj=@test@;body=@test@;type=%d;item=x%s;'%(kind,inventory.oid_of(row)))
                getattr(self.s,'cmd_'+cmd)(params)
                self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_REFUSED)))
                self.assertEqual(self.state(),before)
            house=self.house()
            self.frames.clear()
            house.create(dict(obj=inventory.oid_of(row),time=24,a_bid=100,a_buyout=200))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=auction.RES_REFUSED)))
            self.assertEqual(self.state(),before)
            self.inv.trade=inventory.TradeSession(1,81,self.s.loc.id)
            self.frames.clear();self.inv.sell(dict(obj=inventory.oid_of(row),param=1))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=inventory.RES_REFUSED)))
            self.assertEqual(self.state(),before)

    def test_primary_mob_ground_pickup_works_but_manual_redrop_is_refused(self):
        g=GroundTransfers();g.setUp();self.addCleanup(g.doCleanups)
        for fig in tm.FIGURES:
            row=g.give(source=fig)
            g.store.update_item(row['uniq'],char_id=combat.LOOT_OWNER)
            row=g.store.item(row['uniq'])
            until={row['uniq']:time.time()+combat.LOOT_LIFETIME}
            g.store.lay_down(until,g.rc.place,0)
            g.rc.add_to_bag(0,[row],until)
            g.frames.clear();g.fighter.loot=0
            self.assertTrue(g.pickup(row))
            self.assertEqual([p['res'] for c,p in g.frames if c=='cmdAck'],[0])
            owned=g.store.item(row['uniq']);self.assertEqual(owned['char_id'],g.cid)
            g.frames.clear();self.assertTrue(g.drop(owned))
            self.assertNotEqual([p['res'] for c,p in g.frames if c=='cmdAck'],[0])
            self.assertEqual(g.store.item(row['uniq']),owned)
            self.assertEqual(g.store.on_ground(combat.LOOT_OWNER),[])

    def test_figure_pickup_preserves_both_owned_and_loot_ids_until_reload(self):
        g=GroundTransfers();g.setUp();self.addCleanup(g.doCleanups)
        for fig in tm.FIGURES:
            owned=g.give(count=1,source=fig)
            row=g.give(count=1,source=fig)
            g.store.update_item(row['uniq'],char_id=combat.LOOT_OWNER)
            row=g.store.item(row['uniq'])
            until={row['uniq']:time.time()+combat.LOOT_LIFETIME}
            g.store.lay_down(until,g.rc.place,0);g.rc.add_to_bag(0,[row],until)
            g.frames.clear();g.fighter.loot=0
            self.assertTrue(g.pickup(row))
            self.assertEqual([p['res'] for c,p in g.frames if c=='cmdAck'],[0])
            self.assertEqual(g.store.item(owned['uniq']),owned)
            self.assertEqual(g.store.item(row['uniq']),dict(row,char_id=g.cid))
            self.assertEqual(g.store.on_ground(combat.LOOT_OWNER),[])

    def test_all_figures_keep_native_heap_limit_and_single_piece_quest_consumption(self):
        for fig in tm.FIGURES:
            self.assertEqual(items.root_of(fig),items.TRASH)
            self.assertTrue(items.heapable(fig))
            self.assertEqual(items.params_of(fig)['max_count'],100)
            first=self.give(fig,3);donor=self.give(fig,2)
            self.inv.ss_heap_c(dict(obj=inventory.oid_of(first),trg=inventory.oid_of(donor),num=2))
            self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
            self.assertIsNone(self.store.item(donor['uniq']))
            self.assertEqual(self.store.item(first['uniq'])['count'],5)
            self.frames.clear()
            self.inv.ss_heap_c(dict(obj=inventory.oid_of(first),num=1))
            self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'],[0])
            self.assertEqual(sorted(r['count'] for r in self.inv.rows() if r['type_id']==fig),[1,4])
            self.frames.clear()
            self.inv.normalize_transmutation_figures()
            self.assertEqual(self.frames,[])
            self.assertEqual(self.store.item(first['uniq'])['count'],5)
            self.assertEqual(self.inv.take_pieces(fig,1),1)
            self.assertEqual(self.store.item(first['uniq'])['count'],4)
            self.assertEqual([c for c,p in self.frames],['ss_di_heap'])
            self.frames.clear()

    def test_legacy_foreign_parcel_and_cod_are_preserved_without_payment(self):
        for fig in tm.FIGURES:
            for kind in (mail.LETTER,mail.TRADE,mail.TRADE_EXPRESS):
                fields=inventory.new_fields(fig);root=fields.pop('root')
                row=self.store.create_item(self.recipient,fig,root,**fields)
                snap=mail.snapshot(row);self.store.delete_item(row['uniq'])
                letter=self.store.mail_send(self.cid,self.recipient,kind,'old','old',100,0,json.dumps([snap]))
                before=self.state();self.frames.clear()
                self.s.cmd_uldml(dict(id=str(letter['id'])))
                self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_REFUSED)))
                self.assertEqual(self.state(),before)

    def test_already_paid_legacy_auction_purchase_belongs_to_recipient_once(self):
        for fig in tm.FIGURES:
            fields=inventory.new_fields(fig);root=fields.pop('root')
            row=self.store.create_item(self.recipient,fig,root,**fields)
            lot=self.store.auction_list(row['uniq'],self.recipient,
                dict(type_id=fig,root=root,item_json=json.dumps(mail.snapshot(row)),
                     seller=self.recipient,seller_name='Recipient',currency=auction.AFRO,
                     start_bid=100,buyout=200,fee=25,hours=24,
                     created_at=int(time.time())-10,ends_at=time.time()+1000))
            purse=self.store.money(self.cid)
            # This sale committed before the new personal-item policy. Its
            # server-generated letter still records the seller in the snapshot.
            self.store.auction_close(lot['id'],auction.settle(lot,self.cid,200,self.s.nick),
                                     purse=(self.cid,purse[0]-200,purse[1]))
            letter=next(r for r in self.store.mail_inbox(self.cid)
                        if json.loads(r['items_json']))
            self.assertEqual((letter['from_char'],json.loads(letter['items_json'])[0]['char_id']),
                             (mail.SYSTEM_SENDER,self.recipient))
            self.assertEqual(self.store.money(self.cid),(purse[0]-200,purse[1]))
            count=sum(r['count'] for r in self.inv.rows() if r['type_id']==fig)
            self.frames.clear();self.box.uldml(dict(id=str(letter['id'])))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_OK)))
            self.assertEqual(sum(r['count'] for r in self.inv.rows() if r['type_id']==fig),count+1)
            self.assertEqual(self.store.money(self.cid),(purse[0]-200,purse[1]))
            self.assertEqual(json.loads(self.store.mail_letter(letter['id'])['items_json']),[])
            # The claim has no additional payment, refund or replay award.
            self.frames.clear();self.box.uldml(dict(id=str(letter['id'])))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_NOTHING_TO_TAKE)))
            self.assertEqual(sum(r['count'] for r in self.inv.rows() if r['type_id']==fig),count+1)
            self.assertEqual(self.store.money(self.cid),(purse[0]-200,purse[1]))

    def test_primary_take_all_collects_all_five_and_cannot_relay_them_to_ground(self):
        g=GroundTransfers();g.setUp();self.addCleanup(g.doCleanups)
        rows=[]
        for fig in tm.FIGURES:
            row=g.give(source=fig);g.store.update_item(row['uniq'],char_id=combat.LOOT_OWNER)
            rows.append(g.store.item(row['uniq']))
        until={r['uniq']:time.time()+combat.LOOT_LIFETIME for r in rows}
        g.store.lay_down(until,g.rc.place,0);g.rc.add_to_bag(0,rows,until)
        g.frames.clear();g.fighter.loot=0
        self.assertTrue(g.pickup())
        self.assertEqual([p['res'] for c,p in g.frames if c=='cmdAck'],[0])
        self.assertEqual({r['type_id'] for r in g.inv.rows()},set(tm.FIGURES))
        for row in g.inv.rows():
            g.frames.clear();self.assertTrue(g.drop(row))
            self.assertNotEqual([p['res'] for c,p in g.frames if c=='cmdAck'],[0])
        self.assertEqual(g.store.on_ground(combat.LOOT_OWNER),[])

    def test_owner_return_parcels_remain_claimable_for_all_five_figures(self):
        for fig in tm.FIGURES:
            for sender,returned in ((self.recipient,True),(mail.SYSTEM_SENDER,False)):
                row=self.give(fig);snap=mail.snapshot(row);self.store.delete_item(row['uniq'])
                letter=self.store.mail_send(self.cid,sender,mail.LETTER,'return','return',0,0,json.dumps([snap]))
                if returned:self.store.mail_update(letter['id'],returned=1)
                self.frames.clear();self.s.cmd_uldml(dict(id=str(letter['id'])))
                self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_OK)))
                self.assertEqual(json.loads(self.store.mail_letter(letter['id'])['items_json']),[])
                self.assertTrue(any(r['type_id']==fig for r in self.inv.rows()))

    def test_legacy_live_auction_blocks_payment_and_sell_but_allows_takeoff(self):
        for fig in tm.FIGURES:
            lot=self.legacy_lot(fig,bid=True);house=self.house()
            before=(self.state(),dict(self.store.auction_lot(lot['id'])))
            self.assertEqual(house.pay_lot(lot,200,True),(auction.RES_REFUSED,None))
            self.assertEqual(house.sell(lot),(auction.RES_REFUSED,None))
            self.assertEqual((self.state(),dict(self.store.auction_lot(lot['id']))),before)
            res,then=house.takeoff(lot);self.assertEqual(res,0)
            letter=next(r for r in self.store.mail_inbox(self.cid) if json.loads(r['items_json']))
            self.frames.clear();self.box.uldml(dict(id=str(letter['id'])))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_OK)))
            self.assertTrue(any(r['type_id']==fig for r in self.inv.rows()))

    def test_legacy_expired_auction_refunds_bid_and_returns_statue_to_owner(self):
        for fig in tm.FIGURES:
            lot=self.legacy_lot(fig,expired=True,bid=True)
            auction.sweep(self.store,self.directory)
            self.assertIsNone(self.store.auction_lot(lot['id']))
            refund=[r for r in self.store.mail_inbox(self.recipient) if r['afro']==100]
            self.assertTrue(refund)
            letter=next(r for r in self.store.mail_inbox(self.cid) if json.loads(r['items_json']))
            self.frames.clear();self.box.uldml(dict(id=str(letter['id'])))
            self.assertEqual(self.frames[0],('cmdAck',dict(res=mail.RES_OK)))


if __name__=='__main__':run_cases(StatueOwnership)
