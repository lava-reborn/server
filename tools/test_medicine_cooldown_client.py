"""Execute the short debuff's emitted AVM1; no renderer/network/load."""
import math
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'server'))
from avm_test import Function
from medicine_cooldown_client import patches
import widescreen as w
from testkit import run_cases


class MedicineCooldownClient(unittest.TestCase):
    def test_quantity_purchase_emits_one_native_request_and_one_ack_registration(self):
        sent, ack, rejected = [], [], []
        self.env['lol']['core']['objects'] = dict(Item=dict(HEAL_ITEM=2))
        self.env['lol']['core']['player'] = dict(Trade=dict(UPD_BUY=1, UPD_BUY_GOLD=4))
        self.env['lol']['server'] = dict(mess=dict(CSM_SSUpdate=lambda *args: args),
                                        XMLCCallStack=dict(addCall=lambda *args:ack.append(args)))
        self.env['lol']['data'] = dict(BigUINT=lambda value:value, BigUINTCluster=lambda value:value)
        self.env['Math']['floor'] = math.floor
        gold, maximum = [0], [10]
        item = dict(rootID=2, tradeID=dict(toString=lambda radix:'a'),
                    getProp=lambda key:dict(max_count=maximum[0],g_cost=gold[0]).get(key))
        trade = dict(XMC=dict(Send=lambda message:sent.append(message) or True), transferAck='ack',
                     applyTransfer=rejected.append)
        self.call('__bfMedBuy',trade,item,10)
        gold[0]=5
        maximum[0]=1
        self.call('__bfMedBuy',trade,item,3)
        self.assertEqual(sent,[(1,'a',10),(4,'a',3)])
        self.assertEqual(len(ack),2)
        for n in (0,-1,11,1.5):
            self.call('__bfMedBuy',trade,item,n)
        self.assertEqual(len(sent),2)
        self.assertEqual(rejected,[False]*4)

    def test_point_priced_medicine_keeps_native_currency_handling(self):
        self.env['lol']['core']['objects'] = dict(Item=dict(HEAL_ITEM=2))
        calls = []
        item = dict(rootID=2, getProp=lambda key: 50 if key == 'bg_p_cost' else None)
        trade = dict(__bfMedBuyOrig=lambda *args: calls.append(args))
        self.call('__bfMedBuy', trade, item, 2)
        self.assertEqual(calls, [(item, 2)])

    def test_heal_initialization_reuses_native_heap_without_changing_charged_packs(self):
        objects = self.env['lol']['core']['objects'] = dict(HealItem=dict(prototype={}),
                        Heapable=dict(prototype={'nativeHeap': True}), Item=dict(HEAL_ITEM=2))
        seen = []
        item = dict(__bfMedItemInitOrig=seen.append)
        self.call('__bfMedItemInit', item, dict(max_count=10, use_count=1))
        self.assertIs(objects['HealItem']['prototype']['__proto__'], objects['Heapable']['prototype'])
        self.assertEqual((item['max_count'], item['size']), (10, 1))
        pack = dict(__bfMedItemInitOrig=seen.append)
        self.call('__bfMedItemInit', pack, dict(max_count=1, use_count=20))
        self.assertEqual(pack['max_count'], 1)
        self.assertEqual(seen[-1]['use_count'], 20)

    def test_certificate_single_confirmation_and_removal_on_success(self):
        events, removed, bought = [], [], []
        dialog = dict(addEventListener=lambda *args: events.append(args))
        self.env['lol']['core']['SceneShifter'] = dict(openNewWindow=lambda name: {'query': dict(content=dialog)}[name])
        item = dict(typeID=60121, rootID=2)
        op = dict(fromSlot='stock', toSlot='bag', fromItem=item)
        view = dict(currDDOperation=op, visavisBag_mc='stock', bag_mc='bag', checkAnswer='answer',
                    trade=dict(visavisBag='stock', removeItem=lambda *args: removed.append(args)),
                    __bfTradeBoughtOrig=bought.append)
        self.call('__bfMedQuantity', view)
        self.assertEqual(op['heapNum'], 1)
        self.assertEqual(events, [('click', view, 'answer')])
        self.assertIn('30 G', dialog['label'])
        self.assertFalse(removed)
        gift, coupon = dict(item=dict(typeID=60140)), dict(item=item)
        self.call('__bfTradeBought', view, gift)
        self.assertFalse(removed)
        self.call('__bfTradeBought', view, coupon)
        self.assertEqual(removed, [('stock', item)])
        self.assertEqual(bought, [gift, coupon])

    def test_single_dose_trade_quantity_uses_existing_dialogue_once(self):
        self.env['lol']['core']['objects'] = dict(Item=dict(HEAL_ITEM=2))
        events, calls = [], []
        pan = dict(addEventListener=lambda *args: events.append(args))
        item = dict(rootID=2, getProp=lambda key: 10 if key=='max_count' else 0)
        op = dict(fromSlot='stock', toSlot='bag', fromItem=item)
        view = dict(currDDOperation=op, visavisBag_mc='stock', bag_mc='bag', trader=dict(pmod=1),
                    createExchangePan=lambda *args: pan, exchangeAck='ack', exchangeCancel='cancel',
                    __bfMedQuantityOrig=lambda: calls.append('native'))
        self.call('__bfMedQuantity', view)
        self.assertEqual(pan['maxValue'], 10)
        self.assertEqual([event[0] for event in events], ['exchange','close'])
        self.assertFalse(calls)
        op['heapNum'] = 10
        self.call('__bfMedQuantity', view)
        self.assertEqual(calls, ['native'])

    def test_tree_gift_quantity_window(self):
        self.env['lol']['core']['objects'] = dict(Item=dict(HEAL_ITEM=2))
        pan = dict(addEventListener=lambda *args: None)
        op = dict(fromSlot='stock', toSlot='bag', fromItem=dict(rootID=6, typeID=60140))
        view = dict(currDDOperation=op, visavisBag_mc='stock', bag_mc='bag', trader=dict(pmod=1),
                    createExchangePan=lambda *args: pan, exchangeAck='ack', exchangeCancel='cancel',
                    __bfMedQuantityOrig=lambda: self.fail('missing gift quantity'))
        self.call('__bfMedQuantity', view)
        self.assertEqual(pan['maxValue'], 10)

    def test_nonstackable_buff_uses_purchase_quantity_without_changing_stack_limit(self):
        self.env['lol']['core']['objects'] = dict(Item=dict(HEAL_ITEM=2))
        events = []
        pan = dict(addEventListener=lambda *args: events.append(args))
        item = dict(rootID=2, getProp=lambda key: 1)
        view = dict(currDDOperation=dict(fromSlot='stock', toSlot='bag', fromItem=item),
                    visavisBag_mc='stock', bag_mc='bag', trader=dict(pmod=1),
                    createExchangePan=lambda *args: pan, exchangeAck='ack', exchangeCancel='cancel')
        self.call('__bfMedQuantity', view)
        self.assertEqual(pan['maxValue'], 10)
        self.assertEqual(item['getProp']('max_count'), 1)
        self.assertEqual([event[0] for event in events], ['exchange', 'close'])

    def test_single_dose_counter_uses_only_native_numeric_glyphs_and_keeps_charged_uses(self):
        self.env['lol']['core']['objects'] = dict(Item=dict(HEAL_ITEM=2))
        drawn = []
        card = dict(item=dict(rootID=2, getProp=lambda key: dict(size=7,max_count=10).get(key)),
                    __bfMedAmountOrig=drawn.append)
        for count in (1, 3, 7, 10):
            card['item']['getProp'] = lambda key, n=count: dict(size=n,max_count=10).get(key)
            self.call('__bfMedAmount', card, '1/1')
            self.assertEqual(drawn[-1], str(count))
            # TextCharCreate's numChar atlas supports digits but no suffix
            # " шт.": unknown characters leave the zero frame visible.
            self.assertTrue(all(symbol in '0123456789' for symbol in drawn[-1]))
        card['item']['getProp'] = lambda key: dict(max_count=1, size=1).get(key)
        self.call('__bfMedAmount', card, '19/20')
        self.assertEqual(drawn[-1], '19/20')

    def test_bank_only_buff_heap_draws_its_count_without_changing_bag_stack_limit(self):
        drawn = []
        card = dict(item=dict(rootID=2, getProp=lambda key: dict(size=7, max_count=1).get(key)),
                    __bfMedAmountOrig=drawn.append)
        self.call('__bfMedAmount', card, '1/1')
        self.assertEqual(drawn, ['7'])

    def test_grouped_medicine_keeps_native_uses_when_quantity_has_its_own_badge(self):
        drawn = []
        card = dict(item=dict(rootID=2, getProp=lambda key: dict(size=7, max_count=10).get(key)),
                    __igBag={'enabled': True}, __bfMedAmountOrig=drawn.append)
        self.call('__bfMedAmount', card, '1/20')
        self.assertEqual(drawn, ['1/20'])


    def setUp(self):
        self.now=1000
        self.timers=[]
        self.cleared=[]
        self.draw=[]
        self.created=[]
        self.removed=[]
        self.hints=[]
        self.global_={}
        self.listeners = []
        self.env=dict(_global=self.global_,getTimer=lambda:self.now,String=str,
                      Mouse=dict(addListener=self.listeners.append, removeListener=lambda v: self.listeners.remove(v) if v in self.listeners else None),
                      isNaN=lambda n: n is None or math.isnan(float(n)),
                      Math=dict(ceil=math.ceil,floor=math.floor,min=min,max=max),
                      setInterval=lambda fn,ms:self.timers.append((fn,ms)) or len(self.timers),
                      clearInterval=self.cleared.append,
                      lol=dict(core=dict(effects=dict(DisplayFX=dict(BUFF_WIDTH=44)),
                                         objects=dict(Item=dict(HEAL_ITEM=2))),
                               gpui=dict(HintManager=dict(showHint=lambda *a:self.hints.append(a),
                                                          closeHint=lambda:self.hints.append('closed')))))
        self.functions={}
        for name,params,body in patches(w.Asm,w.UNDEF)['globals']:
            fn=Function(params,body.assemble(),self.env)
            self.functions[name]=fn
            self.global_[name]=fn
        self.view=self.new_view()
        self.connection=dict(__bfMedNotifyOrig=lambda command:None)

    def call(self,name,target=None,*args):
        return self.functions[name].invoke(target,args)

    def new_view(self):
        drawing={name:lambda *a,n=name:self.draw.append((n,a)) for name in
                 ('lineStyle','beginFill','moveTo','lineTo','endFill')}
        def attach(*args):
            icon=dict(EffectIcon=dict(_visible=True),createEmptyMovieClip=lambda *a:drawing,
                      getNextHighestDepth=lambda:10,
                      EstimateTime={'text':''},_height=40,_width=44)
            icon['removeMovieClip']=lambda:self.removed.append(icon)
            self.created.append(icon)
            return icon
        mask = dict(getBounds=lambda view: dict(yMax=210))
        return dict(_parent=dict(_parent=dict(fxPanMask=mask)),
                    core_mc=dict(attachMovie=attach,getNextHighestDepth=lambda:10),
                    debuff_length=2,__bfMedInitOrig=lambda:None,
                    __bfMedEffectsOrig=lambda event:None,__bfMedKillOrig=lambda:None)

    def open_panel(self, view, panel=None):
        panel = {} if panel is None else panel
        def show(opened):
            if opened:
                self.call('__bfMedInit', view)
                panel['content'] = view
            else:
                panel['content'] = None
        panel['__bfShowFXOrig'] = show
        self.call('__bfShowFX', panel, True)
        return panel

    def wheel(self, delta):
        self.assertEqual(len(self.listeners), 1)
        listener = self.listeners[0]
        listener['onMouseWheel'].invoke(listener, [delta])

    def test_real_panel_replacement_and_thirteen_buffs(self):
        def canvas():
            view = self.new_view()
            ids = [150100,150106,150131,150132,150112,150113,150114,
                   150115,150118,150119,150124,150125,150133]
            view.update(master=dict(gamer=dict(effects=dict(getFXArrayLength=lambda: len(ids),
                        getEffect=lambda i: dict(typeID=ids[i])))), _xmouse=15, _ymouse=24,
                        buff_MCs={k:dict(_height=42, timer=k) for k in ids}, debuff_MCs={})
            return view
        old = canvas()
        panel = self.open_panel(old)
        view = canvas()
        self.open_panel(view, panel)
        self.call('__bfMedDetach', old)
        view['__bfFxSingleOrig'] = lambda event: None
        icons = list(view['buff_MCs'].values())
        for delta, top in [(-3,1),(-1,2),(-120,3),(120,2),(1,1),(3,0),(3,0)]:
            self.wheel(delta)
            self.call('__bfFxSingle', view, {})
            self.assertEqual([i for i in icons if i['_visible']], icons[top:top+5])
            self.assertEqual([i['_y'] for i in icons if i['_visible']], [0,42,84,126,168])
        view['_xmouse'] = 53
        for _ in range(12):
            self.wheel(-3)
        self.assertEqual([i for i in icons if i['_visible']], icons[-5:])
        self.call('__bfShowFX', panel, False)
        self.assertFalse(self.listeners)
        self.open_panel(canvas(), panel)
        self.wheel(-3)
        self.assertEqual(panel['content']['__bfBuffTop'], 1)
        self.call('__bfMedKill', panel['content'])
        self.assertFalse(self.listeners)

    def test_effect_mask_controls_capacity_and_empty_wheel_area(self):
        view = self.view
        height = 235
        mask = view['_parent']['_parent']['fxPanMask']
        mask['getBounds'] = lambda canvas: dict(yMax=height)
        ids = list(range(16))
        buffs = {i: dict(_height=43) for i in ids[:8]}
        debuffs = {i: dict(_height=43) for i in ids[8:]}
        view.update(master=dict(gamer=dict(effects=dict(getFXArrayLength=lambda: len(ids),
                    getEffect=lambda i: dict(typeID=ids[i])))), _xmouse=10, _ymouse=223,
                    buff_MCs=buffs, debuff_MCs=debuffs)
        self.open_panel(view)
        self.assertEqual(sum(c['_visible'] for c in buffs.values()), 5)
        for x, tops in [(10, (1, 0)), (55, (1, 1))]:
            view['_xmouse'] = x
            self.wheel(-3)
            self.assertEqual((view['__bfBuffTop'], view['__bfDebuffTop']), tops)
        view['_ymouse'] = height
        self.wheel(-3)
        self.assertEqual(view['__bfDebuffTop'], 1)
        for height, rows in [(196, 4), (270, 6)]:
            self.call('__bfFxLayout', None, view, 0, 0)
            self.assertEqual(sum(c['_visible'] for c in buffs.values()), rows)
        self.call('__bfMedKill', view)

    def test_effect_scroll_overflow_and_removal(self):
        view = self.view
        ids = list(range(60000, 60017))
        clips = {tid: dict(_height=40) for tid in ids}
        view.update(master=dict(gamer=dict(effects=dict(getFXArrayLength=lambda: len(ids),
                    getEffect=lambda i: dict(typeID=ids[i])))), _xmouse=10, _ymouse=18,
                    buff_MCs=clips, debuff_MCs={}, debuff_length=0)
        self.open_panel(view)
        self.assertEqual(len(self.listeners), 1)
        def shown():
            return [i for i in ids if clips[i]['_visible']]
        self.assertEqual(shown(), ids[:5])
        view['_xmouse'] = 100
        self.wheel(-3)
        self.assertEqual(shown(), ids[:5])
        view['_xmouse'] = 10
        for _ in range(20):
            self.wheel(-3)
        self.assertEqual(shown(), ids[-5:])
        self.wheel(3)
        self.assertEqual(shown(), ids[-6:-1])
        del ids[3:]
        self.call('__bfMedEffects', view, {})
        self.assertEqual(shown(), ids)
        self.assertEqual([clips[i]['_y'] for i in ids], [0, 40, 80])
        self.call('__bfMedKill', view)
        self.assertFalse(self.listeners)

    def test_two_columns_with_expiring_cooldowns(self):
        self.env['lol']['utils'] = dict(StringCollector=dict(
            getInstance=lambda: dict(getString=lambda key: dict(string='Ментостимулятор'))))
        for size in (5, 10, 20, 30):
            with self.subTest(size=size):
                view = self.new_view()
                ids = list(range(2 * size))
                buffs = {i: dict(_height=40) for i in ids[:size]}
                debuffs = {i: dict(_height=40) for i in ids[size:]}
                view.update(master=dict(gamer=dict(effects=dict(getFXArrayLength=lambda: len(ids),
                            getEffect=lambda i: dict(typeID=ids[i])))), _xmouse=55, _ymouse=18,
                            buff_MCs=buffs, debuff_MCs=debuffs, debuff_length=size)
                self.open_panel(view)
                self.notify(4000)
                self.call('__bfMedNotify', self.connection, dict(messID='buffCooldown',
                          params=dict(source=3470, time_ms=1800)))
                for _ in range(size):
                    self.wheel(-3)
                self.assertEqual((view['__bfBuffTop'], view['__bfDebuffTop']), (0, size - 3))
                self.assertEqual([c['_y'] for c in self.created[-2:]], [120, 160])
                view['_xmouse'] = 10
                for _ in range(size):
                    self.wheel(-3)
                self.now += 2000
                self.call('__bfMedTick')
                self.assertEqual((view['__bfBuffTop'], view['__bfDebuffTop']), (size - 5, size - 4))
                self.now += 2500
                self.call('__bfMedTick')
                self.assertEqual(view['__bfDebuffTop'], size - 5)
                for column in (buffs, debuffs):
                    self.assertEqual([c['_y'] for c in column.values() if c['_visible']], [0, 40, 80, 120, 160])
                self.call('__bfMedKill', view)
                self.assertFalse(self.listeners)
                self.assertEqual(len(self.cleared), len(self.timers))

    def notify(self,remaining=4000):
        self.call('__bfMedNotify',self.connection,dict(messID='medCooldown',
                  params=dict(time_ms=remaining,description='Усталость после использования боевой медицины')))

    def test_full_vitals_use_native_top_notice_and_never_close_a_later_alert(self):
        opened, closed, timers = [], [], []
        top = dict(close=lambda: closed.append(True))
        def show(name):
            opened.append(name)
            top['content'] = dict(label='')
            return top['content']
        def timeout(owner, callback, delay):
            timers.append((owner, callback, delay))
            return dict(Clear=lambda: timers.clear())
        self.env['lol']['core']['SceneShifter'] = dict(
            _ref=dict(currentScene=dict(topWindow=top)), openNewAlert=show)
        self.env['lol']['utils'] = dict(Timeout=timeout)
        for text in ('Здоровье уже полностью восстановлено.', 'Выносливость уже полностью восстановлена.'):
            self.call('__bfMedNotify', self.connection, dict(messID='medicineNotice', params=dict(message=text)))
            self.assertEqual(top['content']['label'], text)
        self.assertEqual(opened, ['topSimple'])
        self.assertEqual(len(timers), 1)
        owner, callback, delay = timers[0]
        self.assertEqual(delay, 2000)
        callback.invoke(owner, [])
        self.assertEqual(closed, [True])
        top['content'] = dict(label='other')
        callback.invoke(owner, [])
        self.assertEqual(closed, [True])

    def test_buff_icons_expire_independently_and_share_the_medicine_timer(self):
        names = {1003470: 'Ментостимулятор III', 1003476: 'Репарин III'}
        self.env['lol']['utils'] = dict(StringCollector=dict(getInstance=lambda: dict(getString=lambda key: dict(string=names[key]))))
        def notify(source, ms):
            self.call('__bfMedNotify', self.connection, dict(messID='buffCooldown',
                      params=dict(source=source, time_ms=ms)))
        self.call('__bfMedInit', self.view)
        notify(3470, 2000)
        self.now += 500
        notify(3470, 1500)
        notify(3476, 2000)
        self.assertEqual(len(self.created), 2)
        first, second = self.created
        self.assertEqual([i['_y'] for i in self.created], [80, 120])
        self.call('__bfMedHover', first)
        self.assertIn(names[1003470], self.hints[0][0])
        self.notify(4000)
        self.assertEqual([i['_y'] for i in self.created], [120, 160, 80])
        self.assertEqual(len(self.timers), 1)
        self.now += 1500
        self.call('__bfMedTick')
        self.assertEqual(self.removed, [first])
        self.assertEqual(self.hints[-1], 'closed')
        self.assertEqual(second['_y'], 120)
        self.assertEqual(second['EstimateTime']['text'], '00:01')
        self.now += 500
        self.call('__bfMedTick')
        self.assertEqual(self.removed, [first, second])
        self.assertFalse(self.cleared)
        self.now += 2000
        self.call('__bfMedTick')
        self.assertEqual(len(self.cleared), 1)

    def test_single_native_shortcut_counts_down_and_removes_itself_without_polling(self):
        self.call('__bfMedInit',self.view)
        self.notify()
        self.assertEqual(len(self.created),1)
        icon=self.created[0]
        self.assertEqual((icon['_x'],icon['_y']),(35,80))
        self.assertEqual(icon['EstimateTime']['text'],'00:04')
        self.assertEqual([ms for _,ms in self.timers],[100])
        for stamp,text in ((2000,'00:03'),(3000,'00:02'),(4000,'00:01')):
            self.now=stamp
            self.call('__bfMedTick')
            self.assertEqual(icon['EstimateTime']['text'],text)
        self.now=5000
        self.call('__bfMedTick')
        self.assertEqual(self.removed,[icon])
        self.assertIsNone(self.global_['__bfMedTimer'])
        self.assertIsNone(self.view['__bfMedIcon'])

    def test_repeated_server_snapshot_does_not_duplicate_icon_or_timer(self):
        self.call('__bfMedInit',self.view)
        self.notify()
        self.now=1500
        self.notify(3500)
        self.assertEqual(self.global_['__bfMedUntil'],5000)
        self.assertEqual(len(self.created),1)
        self.assertEqual(len(self.timers),1)
        self.assertTrue(self.draw) # cross drawn only on creation

    def test_full_server_cooldown_remains_visible_until_medicine_is_ready(self):
        import battle_medicine
        remaining = int(battle_medicine.COOLDOWN_SECONDS * 1000)
        self.assertEqual(remaining, 6000)
        self.call('__bfMedInit',self.view)
        self.notify(remaining)
        icon=self.created[0]
        self.assertEqual(icon['EstimateTime']['text'],'00:06')
        for stamp,text in ((3000,'00:04'),(5000,'00:02'),(6999,'00:01')):
            self.now=stamp
            self.call('__bfMedTick')
            self.assertEqual(icon['EstimateTime']['text'],text)
            self.assertEqual(self.removed,[])
        self.now=7000
        self.call('__bfMedTick')
        self.assertEqual(self.removed,[icon])
        self.assertIsNone(self.global_['__bfMedTimer'])

    def test_collapse_reopen_and_old_unload_preserve_deadline_and_new_view(self):
        self.call('__bfMedInit',self.view)
        self.notify()
        self.call('__bfMedDetach',self.view)
        self.assertIsNotNone(self.global_['__bfMedTimer'])
        self.assertEqual(self.global_['__bfMedUntil'],5000)
        self.now=2000
        newer=self.new_view()
        self.call('__bfMedInit',newer)
        self.assertEqual(self.created[-1]['EstimateTime']['text'],'00:03')
        timer=self.global_['__bfMedTimer']
        self.call('__bfMedDetach',self.view)
        self.assertIs(self.global_['__bfMedView'],newer)
        self.assertEqual(self.global_['__bfMedTimer'],timer)
        self.call('__bfMedKill',newer)
        self.assertIsNone(self.global_['__bfMedView'])

    def test_minimised_window_catches_up_from_deadline_and_other_effects_keep_position(self):
        self.call('__bfMedInit',self.view)
        self.notify()
        self.view['debuff_length']=3
        self.call('__bfMedEffects',self.view,{})
        self.assertEqual(self.created[0]['_y'],120)
        self.assertEqual(self.view['debuff_length'],3)
        self.now=50000
        self.call('__bfMedTick')
        self.assertEqual(len(self.removed),1)
        self.assertIsNone(self.global_['__bfMedTimer'])

    def test_zero_or_unrelated_notification_preserves_native_dispatch(self):
        seen=[]
        self.connection['__bfMedNotifyOrig']=seen.append
        command=dict(messID='heal',params={})
        self.call('__bfMedNotify',self.connection,command)
        self.assertEqual(seen,[command])
        self.assertEqual(self.timers,[])
        self.call('__bfMedInit',self.view)
        self.notify()
        self.notify(0)
        self.assertEqual(len(self.removed),1)
        self.assertIsNone(self.global_['__bfMedTimer'])

    def test_existing_native_canvas_is_found_without_init_hook(self):
        self.env['lol']['core']['SceneShifter']=dict(_ref=dict(currentScene=dict(
            effectsPan=dict(content=self.view))))
        # Actual canvas already exists; the constructor hook never ran.
        self.notify()
        self.assertIs(self.global_['__bfMedView'],self.view)
        self.assertEqual(len(self.created),1)
        self.assertTrue(self.created[0]['_visible'])
        self.assertEqual(self.created[0]['EstimateTime']['text'],'00:04')

    def test_delayed_timeline_fields_are_drawn_on_next_tick_without_invisible_scaling(self):
        self.call('__bfMedInit',self.view)
        icon=dict(_height=0,_width=0,removeMovieClip=lambda:None)
        self.view['core_mc']['attachMovie']=lambda *a:icon
        self.notify()
        self.assertFalse(icon['_visible'])
        self.assertNotIn('__bfSeconds',icon)
        self.assertIsNotNone(self.global_['__bfMedTimer'])
        drawing={name:lambda *a:None for name in
                 ('lineStyle','beginFill','moveTo','lineTo','endFill')}
        icon.update(_height=40,_width=32,EstimateTime={'text':''},EffectIcon={'_visible':True},
                    createEmptyMovieClip=lambda *a:drawing,getNextHighestDepth=lambda:10)
        self.now=1100
        self.call('__bfMedTick')
        self.assertTrue(icon['_visible'])
        self.assertEqual(icon['_width'],32)
        self.assertEqual(icon['EstimateTime']['text'],'00:04')
        self.assertTrue(icon['__bfMedReady'])

    def test_closed_panel_opened_after_notification_restores_unexpired_icon(self):
        panel=dict(content=None)
        self.env['lol']['core']['SceneShifter']=dict(_ref=dict(currentScene=dict(effectsPan=panel)))
        self.notify()
        self.assertEqual(self.created,[])
        self.assertIsNotNone(self.global_['__bfMedTimer'])
        panel['content']=self.view
        self.now=2000
        self.call('__bfMedTick')
        self.assertEqual(self.created[0]['EstimateTime']['text'],'00:03')

    def test_clock_is_native_gettime_instruction_not_undefined_global_call(self):
        from avm_codegen import Compiler
        compiled=Compiler(w.Asm,w.UNDEF).functions("def clock():\n    return getTimer()\n")
        code=compiled[0][2].assemble()
        self.assertEqual(code[0],0x34)
        self.assertNotIn(b'getTimer\0',code)
        for name,params,body in patches(w.Asm,w.UNDEF)['globals']:
            self.assertNotIn(b'getTimer\0',body.assemble(),name)

    def test_hover_shows_requested_description_and_no_game_action(self):
        self.call('__bfMedInit',self.view)
        self.notify()
        self.call('__bfMedHover',self.created[0])
        self.assertEqual(self.hints[0][0],'Усталость после использования боевой медицины')
        self.call('__bfMedOut',self.created[0])
        self.assertEqual(self.hints[-1],'closed')


if __name__=='__main__':
    run_cases(MedicineCooldownClient)
