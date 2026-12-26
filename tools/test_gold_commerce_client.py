"""Execute emitted AVM1: quote confirmation, price display and queue order."""
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import widescreen as w
import inventory
import items
from avm_test import Function, Arr
from gold_commerce_client import patches
from protocol import decode
from testkit import run_cases


class GoldCommerceClient(unittest.TestCase):
    def test_auction_only_permission_does_not_enable_direct_exchange(self):
        alerts = []
        props = dict(g_transfer=0, g_auction=1, g_auction_base=15, max_break_cur=0)
        item = dict(getProp=lambda key: props.get(key))
        panel = dict(currDDOperation=dict(fromItem=item), createAlert=alerts.append,
                     __gcAuctionCheckOrig=lambda: 'native')
        self.assertTrue(self.methods['checkDragItem'].invoke(panel, []))
        self.assertEqual(props['g_transfer'], 0)
        props['g_auction'] = 0
        self.assertFalse(self.methods['checkDragItem'].invoke(panel, []))
        self.assertEqual(len(alerts), 1)
        del props['g_auction']
        props['g_transfer'] = 1
        self.assertTrue(self.methods['checkDragItem'].invoke(panel, []))
        del props['g_transfer']
        self.assertEqual(self.methods['checkDragItem'].invoke(panel, []), 'native')

    def test_item_initialization_copies_the_separate_auction_permission(self):
        item = dict(__gcInitializeOrig=lambda obj: None)
        self.methods['initialize'].invoke(item, [dict(g_transfer=0, g_auction=1)])
        self.assertEqual((item['g_transfer'], item['g_auction']), (0, 1))

    def setUp(self):
        self.calls, self.sent, self.transfers = [], [], []
        self.pan = {}
        self.windows = dict(trade=dict(instance=dict(content=self.pan)), query=dict(instance=None))
        self.env = dict(_global=dict(__moActive=lambda: False), String=str,
                        TextFormat=lambda font, size: dict(font=font, size=size),
                        Selection=dict(setFocus=lambda field: None),
                        Math=dict(floor=math.floor, ceil=math.ceil, min=min, max=max),
                        lol=dict(gpui=dict(StaffInterface=dict(ssType='trade')),
                                 core=dict(SceneShifter=dict(_ref=dict(UIPanels=self.windows),
                            closeWindow=lambda name: self.calls.append(('close', name)))),
                                 server=dict(XMLCCallStack=dict(addCall=lambda *args: self.calls.append(args)),
                                             mess=dict(CSM_SSUpdate=self.message)),
                                 data=dict(BigUINT=lambda x: 'x' + str(x), BigUINTCluster=lambda x: x)))
        spec = patches(w.Asm, w.UNDEF)
        for name, params, body in spec['globals']:
            self.env['_global'][name] = Function(params, body.assemble(), self.env)
        self.methods = {name: Function(params, body.assemble(), self.env)
                        for _, name, _, params, body in spec['wraps']}

    def message(self, status, obj, n):
        data = dict(s_status=status, obj=obj, param=n)
        data['addProp'] = lambda key, value: data.update({key: value})
        return data

    def item(self, **overrides):
        props = dict(name='Remington 11-87 (G)', g_sale_unit=362950, max_break_cur=200, max_break_abs=200, __break=100,
                     size=1, g_transfer=1, g_auction_base=138125, max_use_count=0)
        props.update(overrides)
        return dict(id='165db00', rootID=0, itemName='Remington 11-87 (G)', getProp=lambda name: props.get(name))

    def trade(self):
        trade = dict(__gcSellOrig=lambda *args: self.calls.append(('native', args)),
                     XMC=dict(Send=lambda message: self.sent.append(message) or True),
                     __gcQuote=lambda obj: None,
                     applyTransfer=lambda success: self.transfers.append(success),
                     transferAck=lambda obj: None)
        self.pan['trade'] = trade
        return trade

    def test_prices_and_commissions_match_server_with_wear_and_quantity(self):
        values = []
        card = dict(showItemSellMod=True, showHeapCount=True, attachIconEnabled=True,
                    __gcShowCostOrig=lambda *a: None,
                    price_mc=dict(gotoAndStop=lambda frame: None,
                                  fontContainer=dict(showValue=values.append)))
        self.methods['showCost'].invoke(card, [self.item(), 'left'])
        self.assertEqual(values, [181475])
        ui = dict(lotSlot=dict(item=self.item(size=2)), rateA_txt=dict(text='100'),
                  buyoutA_txt=dict(text=''), curTime_btn=2, time24_btn=2, time48_btn=3,
                  info_txt=dict(setTextFormat=lambda fmt: None), tf={},
                  __gcCommissionOrig=lambda: self.fail('unexpected native commission'))
        self.methods['checkComission'].invoke(ui, [])
        self.assertEqual(ui['info_txt']['htmlText'], '\rКомиссия: 19338 А')

    def test_auction_quotes_ammo_by_round_for_a_and_g_boxes(self):
        import auction
        import gold_trade
        for kind, pack in ((6096, 20), (6104, 60), (6156, 20000)):
            fields = gold_trade.client_fields(kind)
            unit = inventory.as_sent(fields['g_auction_base'])
            self.assertEqual(unit, pack / 20)
            for size in (1, 19, 20, 21, 100, 5000):
                item = self.item(size=size, cost=items.params_of(kind)['cost'],
                                 g_sale_unit=fields['g_sale_unit'], g_auction_base=unit)
                item['rootID'] = items.AMMO
                ui = dict(lotSlot=dict(item=item), rateA_txt=dict(text='185000'),
                          buyoutA_txt=dict(text='185000'), time24_btn=72, time48_btn=168,
                          info_txt=dict(setTextFormat=lambda fmt: None), tf={},
                          __gcCommissionOrig=lambda: self.fail('unexpected pack price'))
                for hours, percent in ((24, 5), (72, 7), (168, 9)):
                    ui['curTime_btn'] = hours
                    self.methods['checkComission'].invoke(ui, [])
                    fee = math.ceil(pack * size * percent / (20 * 100))
                    self.assertEqual(auction.afro_fee(unit, size, hours, ammo=True), fee)
                    self.assertEqual(ui['info_txt']['htmlText'], f'\rКомиссия: {fee} А')

    def test_discounted_a_g_consumable_cards_show_exact_purchase_total(self):
        cases = (
            (2, True, 4, 1, .03), (2, True, 4, 10, .30), (2, True, 1, 1, .01),
            (2, False, 13, 1, 12), (2, False, 13, 10, 120),
            (2, False, 9, 1, 8), (2, False, 2, 1, 1), (2, False, 1, 1, 1),
            (2, True, 2, 1, .01),
            (3, True, 2, 1, .01), (3, True, 2, 100, 1),
            (3, True, 1, 1, .01), (3, True, 1, 100, 1),
            (3, False, .65, 1, 1), (3, False, .65, 100, 100),
        )
        for root, gold, price, count, expected in cases:
            with self.subTest(root=root, gold=gold, price=price, count=count):
                values, frames = [], []
                item = self.item(size=count, cost=0 if gold else price, g_cost=price if gold else 0)
                item['rootID'] = root
                card = dict(showItemSellMod=False, showHeapCount=True, attachIconEnabled=True,
                            showPriseInGold=True, cost_mod=.9, __gcShowCostOrig=lambda *a: None,
                            price_mc=dict(gotoAndStop=frames.append, fontContainer=dict(showValue=values.append)))
                self.methods['showCost'].invoke(card, [item, 'left'])
                self.assertEqual((values, frames), ([expected], [2 if gold else 1]))
                self.assertEqual(card['mainCost'], expected)
                self.assertEqual(card['costType'], 'Золото' if gold else 'Афро')

    def test_minimum_cent_discount_is_visible_in_quantity_dialogue_immediately(self):
        exchange = dict(mainSize='rightNum', rightNum=1, cost_num=4, cost_mod=.9,
                        showCostInGold=True, sell_bool=False, money_mc=dict(info_txt=dict(text='native')),
                        __gcCountMoneyOrig=lambda: None)
        exchange['countMoney'] = lambda: self.methods['countMoney'].invoke(exchange, [])
        ui = dict(__gcExchangeOrig=lambda *args: exchange)
        item = self.item(g_cost=4)
        item['rootID'] = 2
        self.methods['createExchangePan'].invoke(ui, [item, '', .9, True, False])
        self.assertEqual(float(exchange['money_mc']['info_txt']['text']), .03)
        for count, expected in ((2, .06), (10, .30)):
            exchange['rightNum'] = count
            exchange['countMoney']()
            self.assertEqual(float(exchange['money_mc']['info_txt']['text']), expected)
        # The minimum cut applies to each cartridge, including bulk buys.
        exchange['__gcBuyRoot'] = 3
        exchange['cost_num'] = 2
        for count, expected in ((1, .01), (100, 1)):
            exchange['rightNum'] = count
            exchange['countMoney']()
            self.assertEqual(float(exchange['money_mc']['info_txt']['text']), expected)

    def test_base_stock_tooltips_show_one_local_unit_price_without_changing_nominal(self):
        self.pan['trader'] = dict(pmod=.9, type_list=Arr([60011]))
        for root, gold, price, count, unit in (
                (2, True, 4, 10, .03), (2, False, 13, 10, 12),
                (3, True, 1, 5000, .01), (3, False, .65, 100, 1)):
            with self.subTest(root=root, gold=gold):
                item = self.item(cost=0 if gold else price, g_cost=price if gold else 0, size=count)
                item.update(rootID=root, typeID=60011, tradeID=0)
                rows = Arr()
                panel = dict(item=item, __gcAddCostOrig=lambda arr: arr.push(Arr(['Базовая цена:', price])))
                self.methods['addCost'].invoke(panel, [rows])
                self.assertEqual(rows[0][1], price)
                self.assertEqual(len(rows), 2)
                self.assertEqual(rows[1][0], 'Цена на клан базе:')
                self.assertEqual(float(rows[1][1].split()[0]), unit)
                self.assertEqual(item['getProp']('g_cost' if gold else 'cost'), price)

    def test_base_purchase_tooltip_cannot_leak_to_bag_another_shop_or_repair(self):
        item = self.item(cost=13, size=10)
        item.update(rootID=2, typeID=6057, tradeID=0)
        for scene, modifier, index in (('trade', .9, None), ('trade', 1, 0),
                                        ('repair', .9, 0), ('trade', .9, 1)):
            with self.subTest(scene=scene, modifier=modifier, index=index):
                self.env['lol']['gpui']['StaffInterface']['ssType'] = scene
                self.pan['trader'] = dict(pmod=modifier, type_list=Arr([6057, 6063]))
                item['tradeID'] = index
                rows = Arr()
                panel = dict(item=item, __gcAddCostOrig=lambda arr: arr.push(Arr(['Базовая цена:', 13])))
                self.methods['addCost'].invoke(panel, [rows])
                self.assertEqual(len(rows), 1)

    def test_every_base_consumable_tooltip_matches_the_authoritative_purchase_price(self):
        checked = 0
        for loc, suppliers in ((609, (714, 1013, 2018)), (1443, (5240, 1013, 2018))):
            for supplier in suppliers:
                stock = items.stock_for(supplier, loc)
                self.pan['trader'] = dict(pmod=.9, type_list=Arr(stock))
                for index, tid in enumerate(stock):
                    root = items.root_of(tid)
                    if root not in (items.HEAL, items.AMMO):
                        continue
                    si = items.params_of(tid)
                    cost, gold_cost = si['cost'], si['g_cost']
                    if root == items.AMMO:
                        cost = inventory.js_round(cost * 1000 / (si['sell_num'] or 1)) / 1000
                        gold_cost = inventory.js_round(gold_cost / (si['sell_num'] or 1))
                    item = self.item(cost=cost, g_cost=gold_cost)
                    item.update(rootID=root, typeID=tid, tradeID=index)
                    for count in (1, 10, 100) if root == items.AMMO else (1, 10):
                        with self.subTest(location=loc, supplier=supplier, type=tid, count=count):
                            shown = self.env['_global']['__gcBaseBuyPrice'].invoke(None, [item, count])
                            value = float(shown.split()[0]) * (100 if gold_cost else 1)
                            self.assertAlmostEqual(value, inventory.buy_price(si, root, count, bool(gold_cost), .9))
                            checked += 1
        self.assertGreater(checked, 400)

    def test_purchase_price_override_keeps_ordinary_cards_gear_and_sale_routes_native(self):
        for root, modifier, scene in ((2, 1, 'trade'), (0, .9, 'trade'), (1, .9, 'trade'), (2, .9, 'repair')):
            values, native = [], []
            self.env['lol']['gpui']['StaffInterface']['ssType'] = scene
            item = self.item(g_cost=4)
            item['rootID'] = root
            card = dict(showItemSellMod=False, showHeapCount=True, attachIconEnabled=True,
                        showPriseInGold=True, cost_mod=modifier,
                        __gcShowCostOrig=lambda *a: native.append(a),
                        price_mc=dict(gotoAndStop=lambda *args: None, fontContainer=dict(showValue=values.append)))
            self.methods['showCost'].invoke(card, [item, 'left'])
            self.assertEqual(len(native), 1)
            self.assertEqual(values, [])

    def test_late_trader_rates_reprice_both_existing_and_future_cards(self):
        calls = []
        def bag(tag):
            card = dict(item=self.item(), priceEnabled=True, attachIconEnabled=True, price_mc={})
            # A real native card has a nonempty price movie clip.
            card['price_mc']['fontContainer'] = {}
            card['showCost'] = lambda item, align: calls.append((tag, card['cost_mod'], card['showItemSellMod'], align))
            return dict(itemList=Arr([dict(item_mc=card)]))
        trader = dict(smod=.7, pmod=1, __esTraderInfoOrig=lambda obj: trader.update(obj['param']))
        self.pan.update(trader=trader, bag_mc=bag('own'), visavisBag_mc=bag('stock'),
                        __gcTradeInitOrig=lambda: None)
        self.methods['init'].invoke(self.pan, [])
        self.methods['userInfo'].invoke(trader, [dict(param=dict(smod=.85, pmod=.9))])
        self.assertEqual(calls[-2:], [('own', .85, True, 'center'), ('stock', .9, False, 'center')])
        self.assertEqual((self.pan['cost_mod'], self.pan['bag_mc']['cost_mod']), (.85, .85))
        self.methods['userInfo'].invoke(trader, [dict(param=dict(smod=.7, pmod=1))])
        self.assertEqual(calls[-2:], [('own', .7, True, 'center'), ('stock', 1, False, 'center')])

    def test_reused_loot_cards_draw_current_buyback_even_with_stale_side_and_rate(self):
        # The same inventory cards at a city trader, then a paid base, then
        # back in town. Native copies of rate/side must not decide the quote.
        for nominal, count in ((360, 1), (2400, 2), (340, 1), (380, 1)):
            item = self.item(g_sale_unit=0, g_base_sale_unit=0,
                             a_sale_unit=round(nominal * .7, 6),
                             a_base_sale_unit=round(nominal * .85, 6), size=count,
                             max_break_cur=0, max_break_abs=0)
            item['rootID'] = 4
            values, native = [], []
            card = dict(showItemSellMod=False, cost_mod=1, showHeapCount=True,
                        attachIconEnabled=True,
                        price_mc=dict(gotoAndStop=lambda frame: None,
                                      fontContainer=dict(showValue=values.append)))
            card['__gcShowCostOrig'] = lambda *args: native.append(
                (card['showItemSellMod'], card['cost_mod']))
            for rate in (.7, .85, .7):
                self.pan['trader'] = dict(smod=rate, pmod=.9 if rate == .85 else 1)
                self.methods['showCost'].invoke(card, [item, 'center'])
                self.assertEqual(values[-1], math.floor(round(nominal * rate, 6) * count))
                self.assertEqual(native[-1], (True, rate))

    def test_reused_shop_card_uses_purchase_rate_and_never_buyback(self):
        self.pan['trader'] = dict(smod=.85, pmod=.9)
        item = self.item(g_cost=4)
        item.update(rootID=2, tradeID=0)
        values = []
        card = dict(showItemSellMod=True, cost_mod=.7, showHeapCount=True,
                    showPriseInGold=True, attachIconEnabled=True,
                    __gcShowCostOrig=lambda *args: None,
                    price_mc=dict(gotoAndStop=lambda frame: None,
                                  fontContainer=dict(showValue=values.append)))
        self.methods['showCost'].invoke(card, [item, 'center'])
        self.assertEqual((card['showItemSellMod'], card['cost_mod'], values),
                         (False, .9, [.03]))

    def test_base_buyback_annotation_distinguishes_loot_gear_and_valuables(self):
        self.pan['trader'] = dict(smod=.85)
        for root, expected, unit in ((4, '85% вместо 70%', 85), (0, 'Обычная: 70%', 70),
                                     (1, 'Обычная: 70%', 70), (5, 'Обычная: 70%', 70)):
            item = self.item(g_sale_unit=0, a_sale_unit=70, a_base_sale_unit=unit,
                             max_break_abs=100, max_break_cur=100, __break=100)
            item['rootID'] = root
            rows = Arr([])
            self.methods['addCost'].invoke(dict(item=item, __gcAddCostOrig=lambda arr: None), [rows])
            self.assertEqual(rows[0][1], str(unit) + ' Афро')
            self.assertIn(expected, rows[1][1])
        rows = Arr([])
        item = self.item(mortimer_only=1)
        item['rootID'] = 4
        self.methods['addCost'].invoke(dict(item=item, __gcAddCostOrig=lambda arr: None), [rows])
        self.assertEqual(len(rows), 0)

    def test_paid_base_selects_static_base_price_without_corrupting_cached_ordinary_price(self):
        item = self.item(g_sale_unit=700, g_base_sale_unit=850, size=2)
        unit = self.env['_global']['__gcSaleUnit']
        for smod, expected in ((0.7, 700), (0.85, 850), (0.7, 700)):
            self.pan['trader'] = dict(smod=smod)
            self.assertEqual(unit.invoke(None, [item]), expected)
        self.pan['trader'] = dict(smod=0.85)
        self.assertEqual(unit.invoke(None, [self.item(g_sale_unit=700, g_base_sale_unit=850, a_sale_cap=600)]), 600)
        self.assertEqual(unit.invoke(None, [self.item(g_sale_unit=0, g_base_sale_unit=0,
                                                       a_sale_unit=140, a_base_sale_unit=170)]), 170)

    def test_base_card_and_exchange_use_same_wear_quantity_and_capped_price(self):
        self.pan['trader'] = dict(smod=0.85)
        item = self.item(g_sale_unit=700, g_base_sale_unit=850, size=3)
        values = []
        card = dict(showItemSellMod=True, showHeapCount=True, attachIconEnabled=True,
                    __gcShowCostOrig=lambda *a: None,
                    price_mc=dict(gotoAndStop=lambda frame: None,
                                  fontContainer=dict(showValue=values.append)))
        self.methods['showCost'].invoke(card, [item, 'left'])
        self.assertEqual(values, [1275])
        exchange = {}
        ui = dict(__gcExchangeOrig=lambda *a: exchange)
        self.methods['createExchangePan'].invoke(ui, [item, '', 0, False, True])
        self.assertEqual((exchange['cost_num'], exchange['cost_mod'], exchange['showCostInGold']),
                         (850, 0.5, False))

    def test_initialized_base_fields_are_static_and_do_not_replace_normal_units(self):
        item = dict(__gcInitializeOrig=lambda obj: None)
        self.methods['initialize'].invoke(item, [dict(a_sale_unit=70, g_sale_unit=0,
                                                       a_base_sale_unit=85, g_base_sale_unit=0)])
        self.assertEqual((item['a_sale_unit'], item['a_base_sale_unit']), (70, 85))

    def test_valuables_are_rejected_outside_mortimer_even_with_stale_base_flags(self):
        self.pan['trader'] = dict(smod=0.85, base_gold_buyer=True)
        item = self.item(g_sale_unit=0, base_loot_gold=5, mortimer_only=1, size=3)
        item['rootID'] = 4
        ui = dict(__gcCheckSellOrig=lambda item: 'native')
        self.assertEqual(self.methods['checkSellItem'].invoke(ui, [item]),
                         'Ценности принимает только Мортимер')
        self.assertNotIn('__gcBaseLoot', self.env['_global'])
        card = dict(showItemSellMod=True, price_mc=dict(_visible=True),
                    __gcShowCostOrig=lambda *args: None)
        self.methods['showCost'].invoke(card, [item, 'left'])
        self.assertFalse(card['price_mc']['_visible'])
        self.env['_global']['__moActive'] = lambda: True
        self.assertEqual(self.methods['checkSellItem'].invoke(ui, [item]), 'native')

    def test_item_initialization_preserves_the_authoritative_mortimer_only_flag(self):
        item = dict(__gcInitializeOrig=lambda obj: None)
        self.methods['initialize'].invoke(item, [dict(mortimer_only=1)])
        self.assertEqual(item['mortimer_only'], 1)
        self.methods['initialize'].invoke(item, [dict(mortimer_only=0)])
        self.assertEqual(item['mortimer_only'], 0)

    def test_blueprint_without_durability_can_sell_and_tooltip_says_yes(self):
        for gold in (False,True):
            item=self.item(bp_sell=1,g_sale_unit=180000 if gold else 0,__break=0,cost=0 if gold else 4000)
            item['rootID']=3
            item['itemName']='Чертёж'
            ui=dict(__gcCheckSellOrig=lambda item:'native refusal')
            self.assertIsNone(self.methods['checkSellItem'].invoke(ui,[item]))
            lines=Arr()
            annotation=dict(item=item,__gcAddSellOrig=lambda arr:arr.push(['Допустимость продажи','Нет']))
            self.methods['addSell'].invoke(annotation,[lines])
            self.assertEqual(lines,[['Допустимость продажи','Да']])
        broken=self.item(__break=0)
        self.assertIsNotNone(self.methods['checkSellItem'].invoke(ui,[broken]))

    def test_single_gold_sale_skips_old_prompt_but_still_requests_quote(self):
        trade = self.trade()
        item = self.item(g_cost=1037)
        bag, counter = object(), object()
        ui = dict(bag_mc=bag, visavisBag_mc=counter,
                  currDDOperation=dict(fromSlot=bag, toSlot=counter, fromItem=item),
                  __gcAskSaleOrig=lambda: self.fail('duplicate native confirmation'),
                  tryToSendTransferToServer=lambda: self.methods['sell'].invoke(trade, [item, 1]))
        self.methods['askTradeItem'].invoke(ui, [])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]['sale_stage'], '@quote@')
        self.assertNotIn('confirmation', self.sent[0])

    def test_group_sales_keep_legacy_confirmation_only_when_still_needed(self):
        bag, counter = object(), object()
        calls = []
        ui = dict(bag_mc=bag, visavisBag_mc=counter,
                  __gcAskSaleOrig=lambda: calls.append('native'),
                  tryToSendTransferToServer=lambda: calls.append('quote'))
        for group, expected in (
            ([self.item(g_cost=1037)], 'quote'),
            ([self.item(g_cost=1037), self.item(g_cost=0, g_sale_unit=0)], 'quote'),
            ([self.item(g_cost=1037), self.item(g_cost=100, g_sale_unit=0)], 'native'),
            ([self.item(g_cost=0, g_sale_unit=0)], 'native')):
            ui['currDDOperation'] = dict(fromSlot=bag, toSlot=counter,
                                        fromItemMc_arr=[dict(item=item) for item in group])
            self.methods['askTradeItem'].invoke(ui, [])
            self.assertEqual(calls[-1], expected)
        self.env['_global']['__moActive'] = lambda: True
        self.methods['askTradeItem'].invoke(ui, [])
        self.assertEqual(calls[-1], 'native')

    def test_sale_asks_for_quote_and_does_not_send_sale_confirmation_immediately(self):
        trade = self.trade()
        self.methods['sell'].invoke(trade, [self.item(), 1])
        self.assertEqual(self.sent[0]['sale_stage'], '@quote@')
        self.assertNotIn('confirmation', self.sent[0])
        self.assertEqual(self.calls[-1][0], 'cmdAck')
        # Strings must use the actual wire escaping expected by protocol.py.
        _, params = decode('ss_upd;s_status=2;obj=x165db00;param=1;sale_stage=@quote@;')
        self.assertEqual(params['sale_stage'], 'quote')

    def test_quote_opens_typed_confirmation_with_native_window_and_readable_input(self):
        trade = self.trade()
        trade.update(__gcPending=dict(item=self.item(), n=1), __gcAnswer=lambda event: None)
        fields = []
        dialog = dict(alert_txt=dict(_y=10, _height=100, textHeight=96, _x=20, _width=250),
                      resize=lambda: None,
                      apply_btn=dict(_y=200), cancel_btn=dict(_y=200),
                      back_mc=dict(bottom_mc=dict(_y=190), middle_mc=dict(_y=15, _height=20)),
                      getNextHighestDepth=lambda: 42,
                      addEventListener=lambda *args: self.calls.append(args))
        def create_field(name, depth, x, y, width, height):
            dialog[name] = dict(setNewTextFormat=fields.append)
        dialog['createTextField'] = create_field
        self.env['lol']['core']['SceneShifter']['openNewWindow'] = lambda name: dict(content=dialog)
        self.env['TextFormat'] = lambda font, size: dict(font=font, size=size)
        self.env['Selection'] = dict(setFocus=lambda field: None)
        # Functions retain a snapshot of globals, just like other AVM tests.
        params, body = next((p, b) for _, n, _, p, b in patches(w.Asm, w.UNDEF)['wraps'] if n == '__gcQuote')
        Function(params, body.assemble(), self.env).invoke(trade, [dict(param=dict(res=0, token='abc', price=181475, count=1))])
        self.assertIn('Remington 11-87 (G)', dialog['label'])
        self.assertIn('181475', dialog['label'])
        self.assertEqual(dialog['__gcInput']['type'], 'input')
        self.assertEqual(dialog['__gcInput']['maxChars'], 7)
        self.assertEqual(fields, [dict(font='Tahoma', size=12)])

    def test_cancel_or_wrong_word_restores_transfer_without_a_sale_frame(self):
        for success, word in ((False, 'ПРОДАТЬ'), (True, ''), (True, 'продать')):
            trade = self.trade()
            dialog = dict(__gcInput=dict(text=word), removeEventListener=lambda *args: None)
            trade.update(__gcDialog=dialog, __gcPending=dict(item=self.item(), n=1, token='abc'),
                         __gcAnswer=lambda event: None)
            self.methods['__gcAnswer'].invoke(trade, [dict(target=dialog, success=success)])
            self.assertEqual(self.sent, [])
            self.assertEqual(self.transfers[-1], False)

    def test_correct_confirmation_sends_original_count_token_and_exact_word(self):
        trade = self.trade()
        dialog = dict(__gcInput=dict(text='ПРОДАТЬ'), removeEventListener=lambda *args: None)
        trade.update(__gcDialog=dialog, __gcPending=dict(item=self.item(), n=3, token='123abc'),
                     __gcAnswer=lambda event: None)
        self.methods['__gcAnswer'].invoke(trade, [dict(target=dialog, success=True)])
        self.assertEqual(self.sent[-1]['param'], 3)
        self.assertEqual(self.sent[-1]['sale_token'], '@123abc@')
        self.assertEqual(self.sent[-1]['confirmation'], '@ПРОДАТЬ@')
        self.assertEqual(self.calls[-1][0], 'cmdAck')

    def test_npc_window_change_cancels_confirmation(self):
        trade = self.trade()
        dialog = dict(__gcInput=dict(text='ПРОДАТЬ'), removeEventListener=lambda *args: None)
        trade.update(__gcDialog=dialog, __gcPending=dict(item=self.item(), n=1, token='abc'),
                     __gcAnswer=lambda event: None)
        self.pan['trade'] = {}
        self.methods['__gcAnswer'].invoke(trade, [dict(target=dialog, success=True)])
        self.assertEqual(self.sent, [])
        self.assertEqual(self.transfers, [False])

    def test_catalogue_drop_only_submits_to_player_bag(self):
        calls = []
        panel = dict(visavisBag_mc='shop', bag_mc='bag',
                     __gcSendOrig=lambda: calls.append('send'))
        for target in ('shop', None, 'outside'):
            panel['currDDOperation'] = dict(fromSlot='shop', toSlot=target,
                                            failedOperation=lambda: calls.append('unlock'))
            self.methods['sendTransferToServer'].invoke(panel, [])
            self.assertIsNone(panel['currDDOperation'])
        for source, target in (('shop', 'bag'), ('bag', 'shop'), ('bag', 'bag')):
            panel['currDDOperation'] = dict(fromSlot=source, toSlot=target)
            self.methods['sendTransferToServer'].invoke(panel, [])
        self.assertEqual(calls, ['unlock'] * 3 + ['send'] * 3)

    def test_rejected_purchase_leaves_stock_in_place_and_starts_next(self):
        self.env['lol']['gpui']['DDEvents'] = dict(TRANSFER_ERROR='failed')
        first = {'from': 'shop', 'fromPos': 4, 'pos': 0}
        second = {'from': 'bag'}
        trade = dict(visavisBag='shop', transferStack=Arr([first, second]), __gcBusy=True,
                     dispatchEvent=self.calls.append, requestTranfer=self.calls.append,
                     __gcApplyOrig=lambda ok: self.fail('unexpected native restock'))
        self.methods['applyTransfer'].invoke(trade, [False])
        self.assertEqual(self.calls, [dict(type='failed'), second])
        self.assertEqual(trade['transferStack'], [second])
        self.assertFalse(trade['__gcBusy'])

    def test_successful_purchase_and_failed_sale_keep_native_processing(self):
        for source, success in (('shop', True), ('bag', False), ('bag', True)):
            queue = Arr([{'from': source}])
            trade = dict(visavisBag='shop', transferStack=queue,
                         __gcApplyOrig=lambda ok: self.calls.append((queue.shift()['from'], ok)))
            self.methods['applyTransfer'].invoke(trade, [success])
            self.assertEqual(self.calls.pop(), (source, success))

    def test_cancel_quantity_and_server_rejection_unlock_only_their_own_items(self):
        for cancel_first in (True, False):
            alert = {}
            self.env['lol']['core']['SceneShifter']['openNewWindow'] = lambda name: dict(content=alert)
            queued = dict(failedOperation=lambda: self.calls.append('old'))
            current = dict(failedOperation=lambda: self.calls.append('new'))
            panel = dict(currDDOperation=current, ddOperation_arr=Arr([queued]),
                         trade=dict(__nyReason='Лимит'))
            error = self.methods['moveItemError']
            if cancel_first:
                error.invoke(panel, [])
                self.assertEqual(panel['ddOperation_arr'], [queued])
                self.assertFalse(alert)
            error.invoke(panel, [dict(type='failed')])
            self.assertEqual(alert['label'], 'Лимит')
            if not cancel_first:
                self.assertIs(panel['currDDOperation'], current)
                error.invoke(panel, [])
            self.assertEqual(self.calls, ['new', 'old'] if cancel_first else ['old', 'new'])
            self.calls.clear()
            self.assertFalse(panel['ddOperation_arr'])
            self.assertIsNone(panel['currDDOperation'])

    def test_bulk_transfers_are_serialized_without_shifting_another_sale(self):
        started = []
        trade = dict(__gcRequestOrig=started.append, transferStack=Arr(['one', 'two']),
                     __gcApplyOrig=lambda success: trade['transferStack'].pop(0))
        trade['requestTranfer'] = lambda obj: self.methods['requestTranfer'].invoke(trade, [obj])
        trade['requestTranfer']('one')
        trade['requestTranfer']('two')
        self.assertEqual(started, ['one'])
        self.methods['applyTransfer'].invoke(trade, [False])
        self.assertEqual(started, ['one', 'two'])

    def test_binding_fields_do_not_rewrite_purchase_or_repair_prices(self):
        item = dict(__gcGetPropOrig=lambda key: dict(cost=0, g_cost=1037, g_transfer=1, repair_cost=138125).get(key))
        for prop, expected in (('cost', 0), ('g_cost', 1037), ('repair_cost', 138125), ('exchang', 1)):
            self.assertEqual(self.methods['getProp'].invoke(item, [prop]), expected)



    def test_a_and_g_sale_display_include_lost_factory_ceiling(self):
        for item, expected in (
            (self.item(max_break_abs=1500, max_break_cur=750, __break=375), 90737),
            (self.item(g_sale_unit=0, a_sale_unit=22750, max_break_abs=1500,
                       max_break_cur=750, __break=375), 5687),
        ):
            values = []
            card = dict(showItemSellMod=True, showHeapCount=True, attachIconEnabled=True,
                        __gcShowCostOrig=lambda *args: None,
                        price_mc=dict(gotoAndStop=lambda frame: None,
                                      fontContainer=dict(showValue=values.append)))
            self.methods['showCost'].invoke(card, [item, 'left'])
            self.assertEqual(values, [expected])

    def test_auction_damage_gate_retains_current_ceiling_rule(self):
        for brk, expected in ((100, False), (120, True)):
            item = self.item(max_break_abs=1500, max_break_cur=750, __break=brk)
            panel = dict(currDDOperation=dict(fromItem=item),
                         createAlert=lambda message: None)
            self.assertEqual(self.methods['checkDragItem'].invoke(panel, []), expected)


if __name__ == '__main__':
    run_cases(GoldCommerceClient)
