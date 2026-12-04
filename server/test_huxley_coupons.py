"""Huxley's paid coupons: native handlers, exact rounds and native resale."""
import math
import json
from fractions import Fraction
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import barter
import auction
import combat
import gold_trade
import holdings
import inventory
import items
import own_items
import progression
import quests
import server
import world
from test_bar_recovery import BarRecovery
from test_release_battle import Writer
from testkit import run_cases


HUXLEY = 5766
# coupon, purchase, redemption, amount, discount, choices
CONTRACTS = [
    (60042, 18490, 18496, 20, 20, tuple(range(6140, 6152))),
    (60043, 18491, 18497, 300, 30, tuple(range(6140, 6152))),
    (60044, 18492, 18498, 5000, 50, tuple(range(6140, 6152))),
    (60045, 18493, 18499, 20, 20, tuple(range(6152, 6176))),
    (60046, 18494, 18500, 300, 30, tuple(range(6152, 6176))),
    (60047, 18495, 18501, 5000, 50, tuple(range(6152, 6176))),
]


class HuxleyCoupons(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BarRecovery.asyncSetUp
    asyncTearDown = BarRecovery.asyncTearDown
    at = BarRecovery.at
    entered = BarRecovery.entered
    npc = BarRecovery.npc
    take = BarRecovery.take

    def visit(self):
        self.at(261)
        self.s.on_map = False
        self.s.pos = self.s.room.npc(self.npc(HUXLEY))[0]
        self.s.gx, self.s.gy = world.cell_of(261)
        self.store.set_money(self.s.char_id, 1000000, 1000000)
        self.s.char.afro, self.s.char.gold = 1000000, 1000000

    def acks(self):
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def accept(self, kind):
        qid, acks = self.take(kind, HUXLEY)
        self.assertEqual(acks, [0], kind)
        return qid

    def finish(self, qid, choice=0, npc=None):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=self.npc(HUXLEY) if npc is None else npc,
                            q_id=qid, obj_idx=choice))
        return self.acks()

    def cancel(self, qid):
        self.frames.clear()
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertEqual(self.acks(), [0])

    def state(self):
        return self.s.inv.rows(), self.store.money(self.s.char_id)

    def buy(self, contract):
        coupon, purchase, _redemption, _n, _discount, _ammo = contract
        qid = self.accept(purchase)
        before = self.s.inv.bag_pieces().get(coupon, 0)
        self.assertEqual(self.finish(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(coupon, 0), before + 1)
        return qid

    def relog(self):
        old = self.s
        fresh = server.Session(Writer(), 'coupon-relogin')
        fresh.char_id = old.char_id
        fresh.active = dict(self.store.character(old.char_id))
        fresh.char = progression.Character.load(self.store, old.char_id)
        fresh.hold_line = lambda _: None
        fresh.cancel_travel = lambda: None
        fresh.enter_location = self.entered
        fresh.over_weight = lambda *_: False
        self.case.players.append(fresh)
        self.s = fresh
        self.frames = fresh.writer.frames
        self.at(261)
        self.s.on_map = False
        self.s.pos = self.s.room.npc(self.npc(HUXLEY))[0]
        self.s.gx, self.s.gy = world.cell_of(261)

    async def test_native_counter_series_icons_trade_and_actual_price_contracts(self):
        self.visit()
        self.assertEqual(world.cell_of(261), (5862, 1836))
        self.assertEqual(self.s.room.npc(self.npc(HUXLEY))[2], world.TRADER)
        self.assertFalse(set((6294, 6295, 6296)) & set(items.stock_for(HUXLEY, self.s.loc.id)))
        own = own_items.load()
        for coupon, purchase, redemption, amount, discount, ammo in CONTRACTS:
            with self.subTest(coupon=coupon):
                si = items.params_of(coupon)
                self.assertEqual(items.root_of(coupon), items.TRASH)
                self.assertEqual((si['quest'], si['exchang'], si['cost'], si['g_cost']), (0, 1, 0, 0))
                self.assertTrue(barter.tradable(coupon))
                self.assertTrue(gold_trade.auctionable(coupon))
                self.assertEqual(combat.drops_on_death(coupon), combat.drops_on_death(6294))
                self.assertEqual(own[coupon]['like'], {20: 6294, 300: 6295, 5000: 6296}[amount])
                buy, redeem = quests.get(purchase), quests.get(redemption)
                self.assertTrue(buy.service and redeem.service and buy.repeatable and redeem.repeatable)
                self.assertEqual((buy.level, redeem.level), (0, 0))
                self.assertEqual(buy.reward_item(0), (coupon, 1))
                self.assertEqual(redeem.rew_obj, list(ammo))
                self.assertFalse(set(redeem.rew_obj) & set(range(6176, 6188)))
                for index, kind in enumerate(ammo):
                    full = inventory.buy_price(items.params_of(kind), items.AMMO, amount, gold=True)
                    self.assertEqual(buy.cost_gold, math.ceil(Fraction(full * (100 - discount), 100)))
                    self.assertEqual(redeem.reward_item(index), (kind, amount))

    async def test_all_six_native_purchases_exact_rounds_money_wire_and_replay(self):
        self.visit()
        for contract in CONTRACTS:
            coupon, purchase, redemption, amount, _discount, ammo = contract
            with self.subTest(coupon=coupon):
                money = self.store.money(self.s.char_id)
                paid = self.buy(contract)
                self.assertEqual(self.store.money(self.s.char_id), (money[0], money[1] - quests.get(purchase).cost_gold))
                before = self.state()
                self.assertNotEqual(self.finish(paid), [0])
                self.assertEqual(self.state(), before)
                qid = self.accept(redemption)
                chosen = ammo[-1]  # EK/BB service also reaches its last BB calibre.
                before_count = self.s.inv.bag_pieces().get(chosen, 0)
                self.assertEqual(self.finish(qid, len(ammo) - 1), [0])
                self.assertEqual(self.s.inv.bag_pieces().get(chosen, 0) - before_count, amount)
                self.assertNotIn(coupon, self.s.inv.bag_pieces())
                added = [p for c, p in self.frames if c == 'ss_obj_status' and p.get('status') == 1]
                added_rows = [self.store.item(inventory.parse_oid(str(p['obj']).lstrip('x'))[0]) for p in added]
                self.assertEqual(sum(r['count'] for r in added_rows if r['type_id'] == chosen), amount)
                added_ids = {str(p['obj']) for p in added}
                self.assertEqual(sum(p['size'] for c, p in self.frames
                                     if c == 'ss_di_heap' and str(p['obj']) in added_ids), amount)
                after = self.state()
                self.assertNotEqual(self.finish(qid, len(ammo) - 1), [0])
                self.assertEqual(self.state(), after)

    async def test_every_ot_ek_bb_calibre_can_be_selected_as_twenty_pieces(self):
        self.visit()
        for contract in (CONTRACTS[0], CONTRACTS[3]):
            for index, kind in enumerate(contract[-1]):
                with self.subTest(ammo=kind):
                    self.buy(contract)
                    before = self.s.inv.bag_pieces().get(kind, 0)
                    qid = self.accept(contract[2])
                    self.assertEqual(self.finish(qid, index), [0])
                    self.assertEqual(self.s.inv.bag_pieces().get(kind, 0) - before, 20)

    async def test_cancel_and_fresh_session_keep_paid_coupon_without_second_charge(self):
        self.visit()
        contract = CONTRACTS[4]
        untouched = self.state()
        self.cancel(self.accept(contract[1]))
        self.assertEqual(self.state(), untouched)
        self.buy(contract)
        paid = self.store.money(self.s.char_id)
        self.cancel(self.accept(contract[2]))
        self.assertEqual(self.s.inv.bag_pieces().get(contract[0]), 1)
        self.relog()
        self.assertEqual(self.s.inv.bag_pieces().get(contract[0]), 1)
        self.assertEqual(self.finish(self.accept(contract[2]), 0), [0])
        self.assertEqual(self.store.money(self.s.char_id), paid)
        self.assertEqual(self.s.inv.bag_pieces().get(contract[-1][0]), 300)

    async def test_paid_coupon_can_be_auctioned_once_without_reissue_or_money_credit(self):
        self.visit()
        self.buy(CONTRACTS[0])
        row = next(r for r in self.s.inv.rows() if r['type_id'] == CONTRACTS[0][0])
        house = auction.Auction(self.s, self.store, SimpleNamespace(by_pid=lambda _pid: None))
        # Isolate the auction item transaction; the auctioneer route is an
        # existing separately covered service, not a second Huxley counter.
        house.at_auctioneer = lambda _p: True
        request = dict(obj=inventory.oid_of(row), time=24, a_bid=100, a_buyout=200)
        before = self.store.money(self.s.char_id)
        self.assertEqual(house._create(request)[0], 0)
        self.assertNotEqual(house._create(request)[0], 0)
        self.assertNotIn(CONTRACTS[0][0], self.s.inv.bag_pieces())
        lots = self.store.auction_active(0)
        self.assertEqual([(r['type_id'], json.loads(r['item_json'])['count']) for r in lots],
                         [(CONTRACTS[0][0], 1)])
        after = self.store.money(self.s.char_id)
        self.assertLessEqual(after[0], before[0])
        self.assertEqual(after[1], before[1])

    async def test_short_gold_wrong_coupon_wrong_choice_or_npc_spends_nothing(self):
        self.visit()
        contract = CONTRACTS[-1]
        qid = self.accept(contract[1])
        self.store.set_money(self.s.char_id, 1000000, quests.get(contract[1]).cost_gold - 1)
        self.s.char.gold = quests.get(contract[1]).cost_gold - 1
        before = self.state()
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.state(), before)
        self.cancel(qid)
        self.s.inv.give_pieces(CONTRACTS[2][0], 1)  # OT does not pay for EK/BB.
        self.s.inv.give_pieces(6296, 1)  # A legacy universal coupon is not recoloured.
        qid = self.accept(contract[2])
        before = self.state()
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.state(), before)
        self.s.inv.give_pieces(contract[0], 1)
        for choice, npc in ((-1, None), (24, None), (0, 999999)):
            before = self.state()
            self.assertNotEqual(self.finish(qid, choice, npc), [0])
            self.assertEqual(self.state(), before)

    async def test_purchase_fee_and_redemption_input_rollback_without_success_frames(self):
        self.visit()
        contract = CONTRACTS[0]
        purchase = self.accept(contract[1])
        before = self.state()
        with patch.object(self.s, 'push_money', side_effect=RuntimeError('after coupon fee')):
            self.assertNotEqual(self.finish(purchase), [0])
        self.assertEqual(self.state(), before)
        self.assertIsNotNone(self.store.quest(purchase))
        self.assertFalse(any(c == 'ss_obj_status' and p.get('status') == 1 for c, p in self.frames))
        self.assertEqual(self.finish(purchase), [0])
        redemption = self.accept(contract[2])
        before = self.state()
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('after coupon input')):
            self.assertNotEqual(self.finish(redemption), [0])
        self.assertEqual(self.state(), before)
        self.assertIsNotNone(self.store.quest(redemption))
        self.assertFalse(any(c == 'ss_obj_status' and p.get('status') == 1 for c, p in self.frames))
        self.assertEqual(self.finish(redemption), [0])

    async def test_existing_universal_coupons_redeem_but_sb_and_new_supply_stay_closed(self):
        self.visit()
        for i, amount in enumerate((20, 300, 5000)):
            for offset, expected in ((0, 6140), (1, 6152), (2, 6164)):
                self.s.inv.give_pieces(6294 + i, 1)
                before = self.s.inv.bag_pieces().get(expected, 0)
                qid = self.accept(491 + i * 4 + offset)
                self.assertEqual(self.finish(qid), [0])
                self.assertEqual(self.s.inv.bag_pieces().get(expected, 0) - before, amount)
            self.assertEqual((quests.get(494 + i * 4).give, quests.get(494 + i * 4).take), ([], []))

    async def test_real_npc_cashout_keeps_native_sum_spent_gold_and_replay_protection(self):
        self.visit()
        for contract in (CONTRACTS[2], CONTRACTS[5]):
            self.buy(contract)
            self.assertEqual(self.finish(self.accept(contract[2])), [0])
            row = next(r for r in self.s.inv.rows() if r['type_id'] == contract[-1][0] and r['count'] >= 5000)
            self.s.inv.trade = inventory.TradeSession(self.npc(HUXLEY), HUXLEY, self.s.loc.id)
            request = dict(obj=inventory.oid_of(row), param=5000)
            self.frames.clear()
            self.s.inv.quote_gold_sale(request)
            quote = next(p for c, p in self.frames if c == 'cmdAck')
            self.assertEqual(quote['res'], 0)
            self.assertEqual(quote['price'], 1750000 if contract[0] == 60044 else 2058825)
            before = self.store.money(self.s.char_id)
            self.frames.clear()
            self.s.inv.sell(dict(request, sale_token=quote['token'], confirmation='ПРОДАТЬ'))
            self.assertEqual(self.acks(), [0])
            self.assertEqual(self.store.money(self.s.char_id), (before[0] + quote['price'], before[1]))
            after = self.state()
            self.frames.clear()
            self.s.inv.sell(dict(request, sale_token=quote['token'], confirmation='ПРОДАТЬ'))
            self.assertNotEqual(self.acks(), [0])
            self.assertEqual(self.state(), after)
        self.buy(CONTRACTS[0])
        coupon = next(r for r in self.s.inv.rows() if r['type_id'] == CONTRACTS[0][0])
        before = self.state()
        self.frames.clear()
        self.s.inv.sell(dict(obj=inventory.oid_of(coupon), param=1))
        self.assertNotEqual(self.acks(), [0])
        self.assertEqual(self.state(), before)

    async def test_real_paid_base_cashout_keeps_native_sums_and_cannot_replay(self):
        self.visit()
        base = holdings.site_at(609)
        clan = self.store.clan_create(self.s.char_id, 'CouponBase', 'coupon-base', '', None)
        self.store.holding_set(base.key, clan, 'admin', slot=1000, when=1000)
        self.store.db.execute('UPDATE clan_holdings SET paid_until=? WHERE site=?',
                              (1000 + 7 * 86400, base.key))
        self.store.db.commit()
        for contract, expected in ((CONTRACTS[2], 2125000), (CONTRACTS[5], 2500000)):
            self.visit()
            gold_before = self.store.money(self.s.char_id)[1]
            self.buy(contract)
            self.assertEqual(self.finish(self.accept(contract[2])), [0])
            self.assertEqual(self.store.money(self.s.char_id)[1],
                             gold_before - quests.get(contract[1]).cost_gold)
            row = next(r for r in self.s.inv.rows() if r['type_id'] == contract[-1][0] and r['count'] == 5000)
            self.at(609)  # Native supply NPCs are in the base interior, not surface118.
            self.s.on_map = False
            eid, actor = next((eid, n) for eid, n in self.s.room.npcs.items()
                              if n.type_id in base.traders and n.root == world.TRADER)
            self.s.pos = actor.cell
            self.s.inv.trade = inventory.TradeSession(eid, actor.type_id, self.s.loc.id)
            with patch.object(holdings.bosses, 'clock', return_value=2000):
                self.assertEqual(self.s.inv.current_trade_rates()['smod'], .85)
                request = dict(obj=inventory.oid_of(row), param=5000)
                self.frames.clear()
                self.s.inv.quote_gold_sale(request)
                quote = next(p for c, p in self.frames if c == 'cmdAck')
                self.assertEqual((quote['res'], quote['price']), (0, expected))
                before = self.store.money(self.s.char_id)
                self.frames.clear()
                self.s.inv.sell(dict(request, sale_token=quote['token'], confirmation='ПРОДАТЬ'))
                self.assertEqual(self.acks(), [0])
                self.assertEqual(self.store.money(self.s.char_id), (before[0] + expected, before[1]))
                after = self.state()
                self.frames.clear()
                self.s.inv.sell(dict(request, sale_token=quote['token'], confirmation='ПРОДАТЬ'))
                self.assertNotEqual(self.acks(), [0])
                self.assertEqual(self.state(), after)


if __name__ == '__main__':
    run_cases(HuxleyCoupons)
