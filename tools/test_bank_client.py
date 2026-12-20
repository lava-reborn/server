"""Execute bank AVM1 helpers; no real player, database or load simulation."""
import math
import sys
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from testkit import run_cases
import widescreen as w
from bank_client import patches
from client_lifecycle import patches as lifecycle


class BankClient(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.keys = dict(checkFilter=lambda s: s == 'dialogue',
                         removeEventListener=lambda *a: self.calls.append('unsubscribe'))
        self.env = dict(_global={}, Number=float, String=str, Math=dict(ceil=lambda n: n),
                        lol=dict(core=dict(SceneShifter=dict(hotKeyManager=self.keys)),
                                 services=dict(HotKeyEvent=dict(KEY_PRESS='press', CTRL='ctrl', SHIFT='shift')),
                                 gpui=dict(DDEvents=dict(TRANSFER_SUCCESS='success', TRANSFER_ERROR='error'))))
        self.functions = {}
        for name, args, body in patches(w.Asm,w.UNDEF)['globals'] + lifecycle(w.Asm,w.UNDEF)['globals']:
            fn = Function(args,body.assemble(),self.env)
            self.functions[name] = self.env['_global'][name] = fn

    def call(self,name,obj,*args):
        return self.functions[name].invoke(obj,args)

    def test_bank_controls_fit_the_free_footer_under_storage(self):
        # Native BankInterface coordinates. Weight ends at y=385. Keep the
        # controls inside the footer, clear of the frame and corner rivet.
        bar = dict(createEmptyMovieClip=lambda *args: {}, getNextHighestDepth=lambda: 1)
        owner = dict(createEmptyMovieClip=lambda *args: bar, getNextHighestDepth=lambda: 1,
                     sortMask=Arr([1]*8+[0, 0]), visavisBag_mc=dict(_x=260),
                     increaseBank_btn=dict(_y=411))
        regions = {}

        def place(name, x, y, width, height):
            left, top = x + bar['_x'], y + bar['_y']
            self.assertTrue(254 <= left < left + width <= 458, name)
            self.assertTrue(385 <= top < top + height <= 428, name)
            for key, (x0, y0, x1, y1) in regions.items():
                self.assertTrue(left >= x1 or left + width <= x0 or top >= y1 or top + height <= y0,
                                (key, name))
            regions[name] = left, top, left + width, top + height
            return {}

        self.env['_global']['__bpText'] = lambda clip, name, x, y, w, *a: place(name, x, y, w, 19)
        self.env['_global']['__bpButton'] = lambda clip, name, x, y, action: place(name, x, y, 38 if action == 'all' else 24, 18)
        self.call('__bpInit', None, owner)
        self.assertEqual(set(regions), {'caption', 'query', 'clearBtn', 'firstBtn', 'prevBtn',
                                        'counter', 'allBtn', 'nextBtn', 'lastBtn'})

    def test_bank_navigation_edges_are_visibly_disabled(self):
        state, bag, bar = self.page_fixture()
        owner = bag['__bkOwner']
        owner.update(__bpInfoOrig=lambda: None, visavisBagInfo_txt={})
        bar.update(firstBtn={}, prevBtn={}, nextBtn={}, lastBtn={}, reader={}, counter={})
        for count, page, before, after in ((0, 0, False, False), (24, 0, False, False),
                                            (49, 0, False, True), (49, 1, True, True),
                                            (49, 2, True, False)):
            state.update(page=page, hits=Arr([None] * count))
            self.call('__bpInfo', owner)
            for key, enabled in (('firstBtn', before), ('prevBtn', before),
                                 ('nextBtn', after), ('lastBtn', after)):
                self.assertEqual(bar[key]['enabled'], enabled)
                self.assertEqual(bar[key]['_alpha'] == 100, enabled)

    def test_snapshot_keeps_earlier_delta_and_adds_each_oid_once(self):
        rows = Arr([dict(id='old')])
        bank = dict(visavisBag=dict(getItems=lambda: rows),
                    createItem=lambda oid: dict(id=oid) if oid else None,
                    dispatchEvent=lambda e: self.calls.append(e['item']['id']))
        for _ in range(2):
            self.call('__bpParse', bank, Arr(['old', 'a', 'a', '', 'c']))
        self.assertEqual(self.calls, ['a', 'c'])
        self.assertEqual([r['id'] for r in rows], ['old', 'a', 'c'])

    def test_push_during_load_keeps_dispatch_and_never_leaves_negative_debt(self):
        factory = dict(callCount=2)

        def native():
            self.calls.append(factory['callCount'])
            factory['callCount'] -= 1

        factory['__itemCompleteOrig'] = native
        fn = Function((), w.fn_item_complete().assemble(), self.env)
        # Withdrawal, real reply and final static/dynamic reply in either order.
        for remaining in (1, 0, 0, 0):
            fn.invoke(factory, [])
            self.assertEqual(factory['callCount'], remaining)
        self.assertEqual(self.calls, [2, 1, 0, 0])

    def test_prefetch_stops_at_foreign_reads_and_during_transfers(self):
        queue = Arr([dict(name='ss_get_di', propList=dict(obj='xabc')) for _ in range(30)])
        factory = dict(callCount=5, callStack=queue, sendCall=queue.shift)
        self.env['lol']['core'].update(objects=dict(ItemFactory=factory),
                                       Master=dict(getInstance=lambda: dict(currentState=1), LOCAL_STATE=1))
        bank = dict(transferStack=Arr(), __bkPending=True)
        bag = dict(__bp=dict(page=0), __igItems=dict(iabc=dict(id='abc')), __igTypes=dict(category42=0))
        owner = dict(visavisBag_mc=bag, bank=bank, ddOperation_arr=Arr(), bagInfo=lambda: None)
        reader = dict(_parent=dict(_parent=owner))
        self.call('__bpRead', reader)
        self.assertEqual(len(queue), 30)
        bank['__bkPending'] = False
        self.call('__bpRead', reader)
        self.assertEqual(len(queue), 11)
        queue.insert(0, dict(name='ss_get_di', propList=dict(obj='xother')))
        queue.insert(0, dict(name='ss_get_si', propList=dict(type=42)))
        self.call('__bpRead', reader)
        self.assertEqual((len(queue), queue[0]['propList']['obj']), (12, 'xother'))
        self.assertEqual(factory['callCount'], 5)  # Only native sendCall owns this counter.

    def page_fixture(self):
        self.env['Math'].update(ceil=math.ceil, min=min, max=max)
        state = dict(rows=Arr(), hits=Arr(), size=24, page=0, query='')
        bar = dict(query=dict(text=''), allBtn=dict(label={}), reader={})
        owner = dict(__bkBar=bar, doLater=lambda *a: None, bagInfo=lambda: None,
                     ddOperation_arr=Arr(), bank=dict(transferStack=Arr()))
        bar['_parent'] = owner
        stack = Arr()
        bag = dict(__bp=state, __bkOwner=owner, itemList=Arr(), itemStack=stack,
                   sortMask=Arr([1]*8+[0, 0]), bagPan=dict(vBar={}, setPosition=lambda *a: None),
                   pressOut=lambda: None, clearSelectList=lambda: None, __igClearOrig=lambda: None,
                   __igQueueOrig=lambda item: stack.push(item))
        owner['visavisBag_mc'] = bag
        return state, bag, bar

    def test_paged_search_includes_late_matches_and_honours_categories(self):
        state, bag, bar = self.page_fixture()
        nodes = []
        for i in range(49):
            props = dict(name='Фляга' if i in (0, 26, 48) else 'Вода', quest=i == 26)
            node = dict(item=dict(id=i, rootID=2, getProp=props.get), snapshot=True)
            nodes.append(node)
            self.assertEqual(self.call('__bpAccept', None, bag, node), i < 24)
        self.assertEqual(len(state['hits']), 49)
        self.call('__bpClick', dict(_parent=bar, action='last'))
        self.assertEqual([item['id'] for item in bag['itemStack']], [48])
        self.call('__bpDetach', None, bag, nodes[-1])
        self.call('__bpRefresh', bar)
        self.assertEqual((len(state['hits']), state['page']), (48, 1))
        bag['sortMask'][7] = 0
        bar['query']['text'] = 'фЛя'
        self.call('__bpChanged', bar['query'] | dict(_parent=bar))
        self.call('__bpRefresh', bar)
        self.assertEqual((state['page'], len(state['hits'])), (0, 1))
        self.assertTrue(self.call('__bpAccept', None, bag, nodes[-1]))
        self.assertEqual([n['item']['id'] for n in state['hits']], [0, 48])
        bar['query']['text'] = 'ничего'
        self.call('__bpRefresh', bar)
        self.assertEqual((len(state['hits']), state['page']), (0, 0))

    def test_search_reuses_rows_and_compacts_multiple_gaps_in_order(self):
        state, bag, bar = self.page_fixture()
        rows = state['rows']
        for i in range(50):
            node = dict(item=dict(id=i, rootID=2, getProp={'name': 'Вода'}.get), snapshot=True)
            self.call('__bpAccept', None, bag, node)
        bar['query']['text'] = 'вод'
        self.call('__bpRefresh', bar)
        self.assertIs(state['rows'], rows)
        for i in (0, 17, 49):
            self.call('__bpDetach', None, bag, rows[i])
        self.call('__bpRefresh', bar)
        self.assertEqual([n['item']['id'] for n in state['hits']],
                         [i for i in range(50) if i not in (0, 17, 49)])
        self.assertEqual([n['__bpRow'] for n in state['rows']], list(range(1, 48)))

    def test_continuous_bank_view_restores_page_and_blocks_navigation(self):
        state, bag, bar = self.page_fixture()
        owner = bag['__bkOwner']
        owner.update(__bpInfoOrig=lambda: None, visavisBagInfo_txt={})
        bar.update(firstBtn={}, prevBtn={}, nextBtn={}, lastBtn={}, reader={}, counter={})
        nodes = []
        for i in range(55):
            node = dict(item=dict(id=i, rootID=2, getProp={'name': 'Фляга'}.get), snapshot=True)
            nodes.append(node)
            self.call('__bpAccept', None, bag, node)
        state['page'] = 1
        def click(action):
            self.call('__bpClick', dict(_parent=bar, action=action))

        owner['bank']['__bkPending'] = True
        click('all')
        self.assertFalse(state.get('showAll'))
        owner['bank']['__bkPending'] = False
        click('all')
        self.call('__bpInfo', owner)
        self.assertEqual([x['id'] for x in bag['itemStack']], list(range(55)))
        self.assertEqual(bar['allBtn']['label']['text'], 'По 24')
        self.assertEqual(bar['counter']['text'], '55')
        for action in ('first', 'prev', 'next', 'last'):
            self.assertFalse(bar[action+'Btn']['enabled'])
            click(action)
        self.assertEqual(state['page'], 1)
        self.assertTrue(self.call('__bpAccept', None, bag,
                                  dict(item=dict(id=55, rootID=2, getProp={}.get), snapshot=True)))
        bag['itemStack'].clear()
        for node in nodes:
            node['__bpQueued'] = False
        click('all')
        self.call('__bpInfo', owner)
        self.assertEqual(bar['allBtn']['label']['text'], 'Все')
        self.assertEqual(bar['counter']['text'], '2/3')
        self.assertEqual([x['id'] for x in bag['itemStack']], list(range(24, 48)))

    def test_continuous_search_removal_and_late_item_keep_correct_results(self):
        state, bag, bar = self.page_fixture()
        state['showAll'] = True
        bar['query']['text'] = 'фЛя'
        self.call('__bpChanged', bar['query'] | dict(_parent=bar))
        self.call('__bpRefresh', bar)
        for i in range(60):
            node = dict(item=dict(id=i, rootID=2, getProp={'name': 'Фляга' if i % 2 else 'Вода'}.get),
                        snapshot=True)
            self.assertEqual(self.call('__bpAccept', None, bag, node), bool(i % 2))
        self.assertEqual(len(state['hits']), 30)
        self.call('__bpDetach', None, bag, node)
        self.call('__bpRefresh', bar)
        self.assertEqual(len(state['hits']), 29)
        self.assertEqual(bag['itemStack'], [])
        bag['sortMask'][2] = 0
        self.call('__bpRefresh', bar)
        self.assertFalse(state['hits'])
        self.assertTrue(state['showAll'])

    def test_all_during_initial_reads_indexes_first_then_appends_missing_cards_once(self):
        state, bag, bar = self.page_fixture()
        reader = bar['reader']
        reader['_parent'] = bar
        factory = dict(callCount=1, callStack=Arr())
        self.env['lol']['core'].update(objects=dict(ItemFactory=factory),
                                       Master=dict(getInstance=lambda: dict(currentState=1), LOCAL_STATE=1))
        self.call('__bpRead', reader)
        self.call('__bpClick', dict(_parent=bar, action='all'))
        for i in range(60):
            node = dict(item=dict(id=i, rootID=2, getProp={}.get), snapshot=True)
            visible = self.call('__bpAccept', None, bag, node)
            self.assertEqual(visible, i < 24)
            if visible:
                node['card'] = dict(id=i)
        self.assertEqual(len(state['hits']), 60)
        self.assertFalse(bag['itemStack'])
        factory['callCount'] = 0
        self.call('__bpRead', reader)
        self.assertFalse(state['indexing'])
        self.call('__bpQueueAll', None, bag)
        self.assertEqual([it['id'] for it in bag['itemStack']], list(range(24, 60)))
        self.assertTrue(reader['reading'])
        bag['itemStack'].clear()
        self.call('__bpRead', reader)
        self.assertFalse(reader['reading'])
        self.assertIsNone(reader['onEnterFrame'])

    def test_active_transfer_defers_refresh_and_preserves_group_position(self):
        state, bag, bar = self.page_fixture()
        second = dict(item=dict(id=2, rootID=3))
        first = dict(item=dict(id=1, rootID=3, getProp=dict(name='Патроны').get),
                     snapshot=True, next=second)
        self.call('__bpAccept', None, bag, first)
        self.call('__bpDetach', None, bag, first)
        bag['__bkOwner']['bank']['__bkAwaitingDelta'] = True
        self.call('__bpRefresh', bar)
        self.assertEqual(bag['itemStack'], [])
        self.assertTrue(bar['onEnterFrame'])
        bag['__bkOwner']['bank']['__bkAwaitingDelta'] = False
        self.call('__bpRefresh', bar)
        self.assertIs(state['hits'][0], second)
        self.assertEqual([row['id'] for row in bag['itemStack']], [2])

    def test_bank_popup_uses_visible_total_for_drag_and_double_click(self):
        for slot in ('bag', 'visavisBag'):
            for physical, total in ((1, 20), (10, 13), (7, 110)):
                item = dict(id='one', heapSize=physical)
                card = dict(item=item)
                source = dict(id=slot, __igItems=dict(ione=dict(card=card, group=dict(count=2, units=total))))
                op = dict(fromSlot=source, fromItemMc=card, fromItem=item, toSlot=dict(id='other'))
                pan = dict(maxValue=physical, addEventListener=lambda *args: None)
                owner = dict(currDDOperation=op, ddFlag=True, __bkExchangeOrig=lambda *args: pan,
                             dragItemMc=dict(kill=lambda: None, removeMovieClip=lambda: None))
                owner['createExchangePan'] = lambda *args: self.call('__bkExchange', owner, *args)
                self.call('__bkMouseUp', owner)
                self.assertEqual(pan['maxValue'], total)
                self.assertEqual(op['__bkExpected'], total)
                self.assertTrue(pan['__bkQuantity'])

    def test_multi_select_sends_whole_visible_groups_in_order_even_after_refusal(self):
        def operation():
            op = {}
            op.update(setFrom=lambda item, slot, card: op.update(
                fromItem=item, fromSlot=slot, fromItemMc=card),
                setTo=lambda _, slot: op.update(toSlot=slot))
            return op
        self.env['lol']['gpui']['DDOperation'] = operation
        for src, dst in (('bag', 'visavisBag'), ('visavisBag', 'bag')):
            with self.subTest(source=src):
                cards = Arr([dict(item=dict(id=str(i), heapSize=n))
                             for i, n in enumerate((1, 10, 7, 1))])
                source = dict(id=src, __igItems={
                    'i0': dict(card=cards[0], group=dict(count=20, units=20)),
                    'i1': dict(card=cards[1], group=dict(count=2, units=13))})
                dest = dict(id=dst)
                queued, events = [], []
                bank = dict(transferStack=Arr(), getSlot={src: source, dst: dest}.get,
                            requestTranfer=queued.append, dispatchEvent=lambda e: events.append(e['type']))
                bank['transferItem'] = lambda *a: self.call('__bkTransfer', bank, *a)
                op = dict(fromItemMc_arr=cards, fromSlot=source, toSlot=dest, group=True)
                panel = dict(currDDOperation=op, ddOperation_arr=Arr(), bank=bank)
                self.call('__bkSendTransfer', panel)
                self.assertEqual(len(queued), 1)
                for ok in (True, False, True, True):
                    self.call('__bkApply', bank, ok)
                self.assertEqual([o['heapNum'] for o in queued], [
                    dict(units=20, expected=20), dict(units=13, expected=13), 7, 1])
                self.assertEqual([o['item']['id'] for o in queued], ['0', '1', '2', '3'])
                self.assertTrue(all(o['from'] is source and o['to'] is dest for o in queued))
                self.assertEqual(events, ['success', 'error', 'success', 'success'])
                self.assertFalse(bank['transferStack'])
                self.assertIsNone(panel['currDDOperation'])

    def test_bulk_delta_compacts_once_preserves_order_and_replays_without_events(self):
        class Rows(Arr):
            splices = 0
            def splice(self, start, count):
                self.splices += 1
                return super().splice(start, count)
        def create(oid):
            return dict(id=oid, rootID=1)
        rows = Rows(create(str(i)) for i in range(600))
        keep = list(rows[1::2])
        bag = dict(getItems=lambda: rows)
        events = []
        bank = dict(visavisBag=bag, createItem=create, dispatchEvent=events.append)
        delta = [str(i)+':0' for i in range(0, 600, 2)] + ['600:1', '601:1']
        for _ in range(2):
            self.call('__bkDelta', bank, dict(param=dict(s_status=7, bank_delta=','.join(delta))))
        self.assertEqual(rows.splices, 1)
        self.assertEqual(rows, keep + [create('600'), create('601')])
        self.assertTrue(all(a is b for a,b in zip(rows, keep)))
        self.assertEqual([e['type'] for e in events], ['removeItem']*300+['addItem']*2)
        self.assertTrue(all(e['slot'] is bag for e in events))

    def test_cancel_group_quantity_unlocks_card_without_sending(self):
        self.env['lol']['core']['SceneShifter']['closeWindow'] = self.calls.append
        op = dict(__bkExpected=20, failedOperation=lambda: self.calls.append('unlock'))
        panel = dict(currDDOperation=op, dropEnabled=False,
                     sendTransferToServer=lambda: self.fail('unexpected transfer'))
        self.call('__bkCancel', panel, dict(target=dict(removeEventListener=lambda *a: None)))
        self.assertEqual(self.calls, ['exchange', 'unlock'])
        self.assertIsNone(panel['currDDOperation'])
        self.assertTrue(panel['dropEnabled'])

    def test_release_over_bank_or_bag_scrollbar_cancels_once_without_transfer(self):
        for source in (dict(id='bag'), dict(id='bank')):
            for target in (source, None):
                for group in (False, True):
                    self.calls.clear()
                    op = dict(fromSlot=source, toSlot=target, group=group, fromItem=dict(heapSize=20),
                              failedOperation=lambda: self.calls.append('unblock'))
                    panel = dict(ddFlag=True, currDDOperation=op, onMouseMove=True,
                                 dragItemMc=dict(kill=lambda: None, removeMovieClip=lambda: None),
                                 sendTransferToServer=lambda: self.calls.append('send'),
                                 createExchangePan=lambda *args: self.calls.append('dialogue'))
                    self.call('__bkMouseUp', panel)
                    self.call('__bkMouseUp', panel)
                    self.assertEqual(self.calls, ['unblock'])
                    self.assertIsNone(panel['currDDOperation'])
                    self.assertFalse(panel['ddFlag'])
                    self.assertIsNone(panel['onMouseMove'])

    def test_f_selects_all_without_submitting_or_using_medicine(self):
        pan = dict(__bkQuantity=True,maxValue=1234,right_txt=dict(text='1'),changedRight=lambda: self.calls.append('changed'))
        self.call('__bkSelectAll',pan,dict(code=70))
        self.assertEqual(pan['right_txt']['text'],1234)
        self.assertEqual(self.calls,['changed'])
        self.call('__bkSelectAll',pan,dict(code=70))
        self.assertEqual(self.calls,['changed'])
        self.keys['checkFilter'] = lambda _: False
        self.call('__bkSelectAll',pan,dict(code=70))
        self.assertEqual(self.calls,['changed'])
        pan['__bkQuantity'] = False
        self.keys['checkFilter'] = lambda _: True
        self.call('__bkSelectAll',pan,dict(code=70))
        self.assertEqual(self.calls,['changed'])

    def test_e_confirms_quantity_once_and_only_in_bank_dialogue(self):
        pan = dict(__bkQuantity=True, right_txt=dict(text='12'),
                   sendObj=lambda: self.calls.append('submit'))
        self.keys['checkFilter'] = lambda _: False
        self.call('__bkSelectAll', pan, dict(code=69))
        self.assertEqual(self.calls, [])
        self.keys['checkFilter'] = lambda _: True
        pan['__bkQuantity'] = False
        self.call('__bkSelectAll', pan, dict(code=69))
        self.assertEqual(self.calls, [])
        pan['__bkQuantity'] = True
        self.call('__bkSelectAll', pan, dict(code=69))
        self.call('__bkSelectAll', pan, dict(code=69))
        self.assertEqual(self.calls, ['submit'])
        self.assertEqual(pan['right_txt']['text'], '12')

    def test_caption_uses_heading_font_and_native_text_rendering(self):
        import copy
        field = dict(setNewTextFormat=lambda f: None,
                     setTextFormat=lambda f: self.calls.append(copy.copy(f)))
        heading_format = dict(font='Arial', size=11, bold=True,
                              color=0xAAA68A, align='left')
        heading = dict(_width=170, _height=18, _x=20, embedFonts=True,
                       antiAliasType='advanced', gridFitType='pixel',
                       sharpness=0, thickness=0, textColor=0xAAA68A,
                       filters=['native shadow'],
                       getTextFormat=lambda: copy.copy(heading_format))
        hint = dict(caption=field,
                    createTextField=lambda *a: self.calls.append(a))
        pan = dict(__bkQuantity=True, label_txt=heading, apply_btn=dict(_y=120),
                   __bkQuantityInitOrig=lambda: None,
                   getNextHighestDepth=lambda: 10,
                   createEmptyMovieClip=lambda *a: hint)
        self.keys['addEventListener'] = lambda *a: None
        self.call('__bkQuantityInit', pan)
        self.assertEqual(field['text'], 'Выбрать всё [F]')
        self.assertEqual(self.calls[-1], dict(heading_format, align='center'))
        for key in ('embedFonts', 'antiAliasType', 'gridFitType', 'sharpness',
                    'thickness', 'textColor', 'filters'):
            self.assertEqual(field[key], heading[key])
        self.assertFalse(field['selectable'])
        self.assertEqual(hint['_y'], 97)

    def test_closed_quantity_panel_removes_caption_and_listener(self):
        pan = dict(__bkQuantity=True,
                   __bkHint=dict(removeMovieClip=lambda: self.calls.append('clip')),
                   __bkQuantityKillOrig=lambda: self.calls.append('native'))
        self.call('__bkQuantityKill', pan)
        self.assertEqual(self.calls, ['unsubscribe', 'clip', 'native'])
        self.assertFalse(pan['__bkQuantity'])
        self.call('__bkSelectAll', pan, dict(code=69))
        self.assertEqual(self.calls, ['unsubscribe', 'clip', 'native'])

    def test_reopen_starts_empty_even_if_npc_still_has_the_withdrawn_item(self):
        old = dict(rows=['old'])
        own = dict(rows=['mine'])
        self.env['lol']['core']['player'] = dict(Bag=lambda name: dict(id=name, rows=[]))
        conn = dict(removeEventListener=lambda *args: self.calls.append(args))
        bank = dict(XMC=conn, bag=own, visavisBag=old,
                    __bkCreateSessionOrig=lambda: bank['visavisBag'])
        fresh = self.call('__bkCreateSession', bank)
        self.assertEqual(fresh, dict(id='visavisBag', rows=[]))
        self.assertIs(bank['bag'], own)
        self.assertEqual(old['rows'], ['old'])
        self.assertEqual(self.calls, [('ss_upd', conn, self.functions['__bkLateDelta'])])

    def test_close_catches_late_transfer_before_or_after_ack_without_retaining_bank(self):
        queue = Arr()
        calls = dict(cmdAck=dict(commandList=queue))
        self.env['lol']['server'] = dict(XMLCCallStack=dict(callList=calls))
        conn = dict(addEventListener=lambda *args: self.calls.append(args))
        for pending, accepted in [(False, False), (True, False), (False, True)]:
            self.calls.clear()
            bank = dict(XMC=conn, __bkPending=pending, __bkAwaitingDelta=accepted,
                        __bkSessionKillOrig=lambda: self.calls.append('kill'))
            if pending:
                bank['transferAck'] = 'transfer'
                queue.append(dict(handler=bank, handlerFunc='transfer', data='old'))
            self.call('__bkSessionKill', bank)
            watch = [('ss_upd', conn, self.functions['__bkLateDelta'])]
            self.assertEqual(self.calls, (watch if accepted else []) + ['kill'])
            if pending:
                entry = queue.pop()
                self.assertIs(entry['handler'], conn)
                self.assertNotIn('data', entry)
                for res in (3, 0):
                    self.calls.clear()
                    entry['handlerFunc'].invoke(conn, [dict(param=dict(res=res))])
                    self.assertEqual(self.calls, watch if res == 0 else [])

    def test_closed_bank_applies_only_positive_cached_stack_sizes(self):
        def update(fields):
            item['heapSize'] = fields['size']
            self.calls.append(fields['size'])
        item = dict(rootID=4, heapSize=7, updateProperties=update)
        cache = dict(stack=item, removed=item, gear=dict(rootID=1))
        self.env['lol']['core']['objects'] = dict(ItemFactory=dict(getItem=cache.get))
        conn = dict(removeEventListener=lambda *args: self.calls.append(args[0]))
        self.call('__bkLateDelta', conn, dict(param=dict(s_status=4, obj='abc')))
        self.assertEqual(self.calls, [])
        for count in (5, 6):
            delta = f'removed:0,stack:{count},missing:2,gear:1,stack:{count}'
            self.call('__bkLateDelta', conn, dict(param=dict(s_status=7, bank_delta=delta)))
            self.assertEqual(item['heapSize'], count)
        self.assertEqual(self.calls, ['ss_upd', 5, 'ss_upd', 6])

    def test_transfer_ack_never_predicts_item_or_stack_mutation(self):
        panel=dict(__bkPending=True,transferStack=Arr([dict(item='old')]),
                   dispatchEvent=lambda e: self.calls.append(e['type']))
        self.call('__bkApply',panel,True)
        self.assertEqual(panel['transferStack'],[])
        self.assertEqual(self.calls,['success'])
        self.assertFalse(panel['__bkPending'])

    def test_shift_outside_bank_keeps_original_selection(self):
        self.call('__bkShift',dict(__bkShiftOrig=lambda e: self.calls.append(e)),dict(target=1))
        self.assertEqual(self.calls,[dict(target=1)])

    def test_duplicate_bank_size_does_not_refresh_item_twice(self):
        item=dict(rootID=4, heapSize=120)
        def update(props):
            self.calls.append(props['size'])
            item['heapSize']=props['size']
        item['updateProperties']=update
        bank=dict(visavisBag=dict(getItem=lambda oid:item),
                  __bkDeltaOrig=lambda obj:self.calls.append('native'))
        event=dict(param=dict(s_status=7,bank_delta='abc:120'))
        self.call('__bkDelta',bank,event)
        self.assertEqual(self.calls,[])
        event['param']['bank_delta']='abc:125'
        self.call('__bkDelta',bank,event)
        self.call('__bkDelta',bank,event)
        self.assertEqual(self.calls,[125])

    def test_bank_buff_delta_updates_size_once_and_keeps_individual_bag_policy(self):
        item = dict(rootID=2, heapSize=1, max_count=1)
        def update(fields):
            item['heapSize'] = fields['size']
            self.calls.append(fields)
        item['updateProperties'] = update
        bank = dict(visavisBag=dict(getItem=lambda oid: item))
        event = dict(param=dict(s_status=7, bank_delta='buff:2'))
        self.call('__bkDelta', bank, event)
        self.call('__bkDelta', bank, event)
        self.assertEqual(self.calls, [dict(size=2.0)])
        self.assertEqual(item['max_count'], 1)


    def test_mixed_scanner_and_intux_deltas_keep_distinct_ids_without_duplicate_rows(self):
        rows = {}
        def create(oid):
            item = dict(id=oid, rootID=2, heapSize=1, max_count=1)
            def update(fields):
                item['heapSize'] = fields['size']
                self.calls.append(('size', oid, fields['size']))
            item['updateProperties'] = update
            return item
        models = Arr()
        def event(e):
            item = e['item']
            if e['type'] == 'addItem':
                rows[item['id']] = item
            else:
                rows.pop(item['id'])
        bag = dict(getItems=lambda: models)
        bank = dict(visavisBag=bag, createItem=create, dispatchEvent=event)
        delta = dict(param=dict(s_status=7,
                     bank_delta='scanner-short:200,scanner-long:50,intux-50:3,intux-70:2'))
        self.call('__bkDelta', bank, delta)
        first = dict(rows)
        self.call('__bkDelta', bank, delta)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual({oid: item['heapSize'] for oid, item in rows.items()},
                         {'scanner-short': 200, 'scanner-long': 50, 'intux-50': 3, 'intux-70': 2})
        self.assertTrue(all(rows[oid] is item for oid, item in first.items()))
        self.assertTrue(all(item['max_count'] == 1 for item in rows.values()))
        delta['param']['bank_delta'] = 'scanner-short:199,intux-50:0'
        self.call('__bkDelta', bank, delta)
        self.call('__bkDelta', bank, delta)
        self.assertEqual(len(rows), 3)
        self.assertEqual(len(self.calls), 5)
        self.assertEqual(rows['scanner-short']['heapSize'], 199)
        self.assertEqual(rows['scanner-long']['heapSize'], 50)
        self.assertEqual(rows['intux-70']['heapSize'], 2)

    def test_filter_lookup_does_not_accumulate_modifier_entries(self):
        class Filter(Arr):
            def concat(self,other):
                return Arr(list(self)+list(other))
        base=Filter(['eat'])
        for _ in range(100):
            self.assertEqual(self.call('__lcFilter',dict(locationArr=base),'location'),['eat','ctrl','shift'])
        self.assertEqual(base,['eat'])

    def test_lifecycle_filter_preserves_real_stats_hotkey_wrapper(self):
        events = self.env['lol']['services']['HotKeyEvent']
        for name in ('FILTER0', 'FILTER1', 'FILTER2', 'FILTER3', 'FILTER4',
                     'PERS_INFO', 'CANCEL', 'CHAT_IN_FOCUS', 'COPY_LOG'):
            events[name] = name
        original = Function(('str',), w.fn_panel_hotkey_filter().assemble(), self.env)
        filters = dict(__lcFilterOrig=original)
        result = self.call('__lcFilter', filters, 'persInfo')
        self.assertIn('CANCEL', result)
        self.assertIn('PERS_INFO', result)
        result.push('stale')
        self.assertNotIn('stale', self.call('__lcFilter', filters, 'persInfo'))


if __name__ == '__main__':
    run_cases(BankClient)
