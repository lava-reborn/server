"""Mvamba keeps dropping bound pouches with ordinary unrestricted pickup."""
import logging
import random
import time
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

logging.disable(logging.CRITICAL)
import accounts
import auction
import barter
import combat
import gold_trade
import inventory
import items
import mail
import mobs
import names
import personal_loot
import storage
from test_ground_transfer_atomic import GroundTransfers as GroundFixture
from test_gold_commerce import GoldCommerce as TradeFixture
from testkit import run_cases


class PersonalPouches(unittest.TestCase):
    make_room_combat = GroundFixture.make_room_combat
    pickup = GroundFixture.pickup

    def setUp(self):
        GroundFixture.setUp(self)
        self.messages = []
        self.sess.answer = self.messages.append
        self.aid = self.store.character(self.cid)['account_id']

    def put(self, type_id=60056, count=1):
        params = items.params_of(type_id)
        row = self.store.create_item(0, type_id, items.root_of(type_id), count=count,
            brk=params.get('max_break_abs', 0), max_break_cur=params.get('max_break_abs', 0))
        until = {row['uniq']: time.time() + 900}
        self.store.lay_down(until, self.rc.place, 0)
        self.rc.add_to_bag(0, [row], until)
        self.frames.clear()
        return row

    def result(self):
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def test_native_weighted_drop_keeps_one_personal_pouch_every_kill(self):
        self.assertEqual(mobs.one_of_groups(1406), [[(60056, 3.), (60057, 1.)]])
        rng = random.Random(1406)
        drops = [[t for t, n in mobs.loot_for(mobs.stats(1406), rng)
                  if t in personal_loot.POUCHES] for _ in range(1000)]
        self.assertEqual({len(d) for d in drops}, {1})
        self.assertTrue(.70 < sum(d == [60056] for d in drops) / len(drops) < .80)

    def test_personal_stats_and_gold_repair_match_bought_model_but_all_transfers_are_blocked(self):
        for personal, public in personal_loot.POUCHES.items():
            with self.subTest(personal=personal):
                original, bound = items.params_of(public), items.params_of(personal)
                identity = {'type', 'exchang', 'sell_mod', 'gold_trade_restricted'}
                self.assertEqual({k:v for k,v in original.items() if k not in identity},
                                 {k:v for k,v in bound.items() if k not in identity})
                fields = gold_trade.client_fields(personal)
                self.assertEqual([fields[k] for k in ('a_sale_unit', 'g_sale_unit', 'g_transfer', 'g_auction')], [0]*4)
                self.assertFalse(barter.tradable(personal))
                self.assertFalse(mail.postable(personal))
                self.assertFalse(gold_trade.auctionable(personal))
                self.assertTrue(combat.gold_item(personal))
                self.assertEqual(names.ALL[bound['name']], names.ALL[original['name']])
                self.assertEqual(names.ALL[bound['desc']], names.ALL[original['desc']])
                self.assertTrue(gold_trade.transferable(public))
                self.assertGreater(gold_trade.sale_unit(public, original), 0)
                self.assertNotIn(personal, items.with_gold_pouches([3581, 3582]))
                self.assertNotIn(personal, items._shop_stock(1204, 102))

    def test_repeated_pickup_of_each_kind_is_allowed(self):
        for type_id in personal_loot.POUCHES:
            for _ in range(3):
                row = self.put(type_id)
                self.pickup(row)
                self.assertEqual(self.result(), [0])
                self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
        self.assertFalse(self.messages)

    def test_real_corpse_pipeline_materializes_bound_drop(self):
        mob = NS(type_id=1406, stats=mobs.stats(1406), quest_wants=())
        with patch.object(combat.transmutation, 'guard_loot', return_value=[]):
            for seed in range(10):
                with patch.object(combat, 'RNG', random.Random(seed)):
                    rows = self.rc.drop_loot(mob)
                pouches = [r for r in rows if r['type_id'] in personal_loot.POUCHES]
                self.assertEqual(len(pouches), 1)
                self.assertEqual(pouches[0]['char_id'], 0)
                self.assertFalse({3603, 3604} & {r['type_id'] for r in rows})

    def test_take_all_picks_duplicates_and_ordinary_loot_in_both_protocols(self):
        for partial in (0, 1):
            rows = [self.put(), self.put(), self.put(60057), self.put(6094, 5)]
            combat.Fighter.ss_upd(self.fighter, {'s_status':3, 'partial':partial})
            self.assertEqual(self.result(), [0])
            for row in rows:
                self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
            self.assertNotIn(0, self.rc.loot)
        self.assertFalse(self.messages)

    def test_second_character_on_same_account_can_pick_same_kind(self):
        self.pickup(self.put())
        second, _ = self.store.create_character(self.aid, 'Another', 0, '1')
        self.assertIsNotNone(second)
        row = self.put()
        self.store.pick_up([row['uniq']], second, inventory.BAG)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], second)


class PersonalPouchCommerce(unittest.TestCase):
    setUp = TradeFixture.setUp
    give = TradeFixture.give
    sell = TradeFixture.sell

    def test_npc_sale_and_auction_refused_without_item_or_money_changes(self):
        house = auction.Auction(self.s, self.store, NS(by_pid=lambda pid: None))
        house.at_auctioneer = lambda p: True
        for type_id in personal_loot.POUCHES:
            row = self.give(type_id)
            before = self.store.money(self.cid)
            self.assertNotEqual(self.sell(row, 1), 0)
            self.assertNotEqual(house._create(dict(obj=inventory.oid_of(row), time=24, a_bid=1, a_buyout=2))[0], 0)
            self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
            self.assertEqual(self.store.money(self.cid), before)
            self.assertFalse(self.store.auction_active(0))

    def test_mail_and_barter_handlers_refuse_bound_pouches(self):
        aid, _ = self.store.register('pouch-recipient', 'test-only')
        recipient, _ = self.store.create_character(aid, 'Recipient', 0, '1')
        box = mail.Mail(self.s, self.store, NS(by_pid=lambda pid: None))
        table = barter.Barter(self.s, self.store, None)
        for type_id in personal_loot.POUCHES:
            row = self.give(type_id)
            before = self.store.money(self.cid), self.inv.rows()
            for kind in (mail.LETTER, mail.LETTER_EXPRESS, mail.TRADE, mail.TRADE_EXPRESS):
                self.frames.clear()
                box.sndml(dict(to='Recipient', type=kind, item=inventory.oid_of(row)))
                self.assertEqual(self.frames, [('cmdAck', {'res':mail.RES_REFUSED})])
                self.assertFalse(self.store.mail_inbox(recipient))
            me = NS(items={})
            self.frames.clear()
            table.put(NS(open=True), me, None, dict(obj=inventory.oid_of(row)))
            self.assertEqual(self.frames, [('cmdAck', {'res':barter.RES_CANT})])
            self.assertFalse(me.items)
            self.assertNotIn(row['uniq'], self.inv.locked)
            self.assertEqual((self.store.money(self.cid), self.inv.rows()), before)


if __name__ == '__main__':
    run_cases(PersonalPouches, PersonalPouchCommerce)
