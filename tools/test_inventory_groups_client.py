"""Execute emitted grouping bytecode; models/OIDs never become UI quantities."""
import math
import random
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from inventory_groups_client import patches
from testkit import run_cases
import widescreen as w


class InventoryGroups(unittest.TestCase):
    def test_bag_and_staff_close_detach_nested_input_listeners(self):
        keys, mouse = [], []
        self.env['Key']['removeListener'] = keys.append
        self.env['Mouse']['removeListener'] = mouse.append
        pan = dict(frame=dict(active=True), mouseListener=dict(active=True))
        bag = dict(bagPan=pan, __igKillOrig=lambda: None)
        self.call('BagInterface', 'kill', bag)
        self.helper('__igReleaseBag', None, bag)
        self.assertEqual(keys, [pan, pan['frame']] * 2)
        self.assertEqual(mouse, [pan['mouseListener']] * 2)

    def setUp(self):
        spec = patches(w.Asm, w.UNDEF)
        self.global_ = {}
        self.timers = {}
        self.next_timer = 0
        def schedule(callback, delay, *args):
            ident = self.next_timer
            self.next_timer += 1
            self.timers[ident] = (callback, args)
            return ident
        def avm_string(value):
            # Flash has one Number type. A bank delta and a later DI must
            # give the same group key for one charge (Python 1.0 vs 1).
            return str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)
        env = dict(_global=self.global_, String=avm_string, Number=float, getTimer=lambda: 0,
                   Key=dict(removeListener=lambda owner: None), Mouse=dict(removeListener=lambda owner: None),
                   setInterval=schedule, clearInterval=lambda ident: self.timers.pop(ident, None),
                   TextFormat=lambda: {}, lol={}, Math=dict(max=max, min=min, ceil=math.ceil, floor=math.floor))
        self.env = env
        for name, args, body in spec['globals']:
            self.global_[name] = Function(args, body.assemble(), env)
        self.functions = {(path[-1], method): self.global_[
            next(name for name, args, body in spec['globals'] if body is wrapped)]
            for path, method, keep, params, wrapped in spec['wraps']}

    def call(self, cls, method, obj, *args):
        return self.functions[cls, method].invoke(obj, args)

    def helper(self, name, obj, *args):
        return self.global_[name].invoke(obj, args)

    def item(self, ident, type_id=6067, root=2, **props):
        values = dict(quest=0, use_count=5, max_use_count=5, size=1,
                      __break=100, max_break_cur=100, ammo_count=0,
                      ammo_type=0, cur_mode=0, _weight=100)
        values.update(props)
        item = dict(id=ident, typeID=type_id, rootID=root, inited=True,
                    props=values, listeners=[])
        item.update(values)
        def listen(event, owner, callback):
            row = (owner, callback)
            if not any(a is owner and b is callback for a, b in item['listeners']):
                item['listeners'].append(row)
        def unlisten(event, owner, callback):
            item['listeners'][:] = [(a, b) for a, b in item['listeners']
                                    if not (a is owner and b is callback)]
        item.update(addEventListener=listen, removeEventListener=unlisten,
                    __igItemUpdateOrig=lambda param: None)
        # Native Heapable.weight consumes the unit weight received in DI.
        item['getProp'] = lambda name: (values['_weight'] * values['size']
                                       if name == 'weight' else values.get(name))
        return item

    def update(self, item, **props):
        item['props'].update(props)
        item.update(props)
        for owner, callback in item['listeners'][:]:
            callback.invoke(owner, [dict(target=item)])
        self.call('Item', 'itemUpdate', item, props)

    def bag(self, enabled=True):
        bag = dict(__igEnabled=enabled, itemList=Arr(), itemStack=Arr(),
                   bagPan=dict(content={}), created=0, removed=0, layouts=0)
        def queue(item, pos=None, *unused):
            bag['itemStack'].push(dict(item=item, pos=pos))
        def draw(item, pos=None):
            bag['created'] += 1
            self.call('BagInterface', 'align', bag)
            card = dict(item=item, amount_mc=dict(_x=135, _y=64), getNextHighestDepth=lambda: 1)
            def label(linkage, name, depth):
                self.assertEqual(linkage, 'textCharCreate')
                counter = dict(swapDepths=lambda depth: counter.update(depth=depth))
                def paint(value):
                    counter.update(value=value, paints=counter.get('paints', 0) + 1)
                counter['showValue'] = paint
                card[name] = counter
            card['attachMovie'] = label
            card['__igShowAmountOrig'] = lambda value: card.update(amount=value)
            card['showAmount'] = lambda value: self.call('ItemContainer', 'showAmount', card, value)
            row = dict(item=item, item_mc=card)
            if pos is not None and pos < len(bag['itemList']):
                bag['itemList'].splice(pos, 0, row)
            else:
                bag['itemList'].push(row)
            bag['bagPan']['content']['item'+str(item['id'])] = card
        def pump():
            entry = bag['itemStack'].shift()
            if entry:
                self.call('BagInterface', '__addItem', bag, entry['item'], entry['pos'])
        def remove(item):
            for entry in list(bag['itemList']):
                if entry['item'] is item:
                    bag['itemList'].remove(entry)
                    bag['bagPan']['content'].pop('item'+str(item['id']))
                    bag['removed'] += 1
                    bag['layouts'] += 1
                    break
        def clear():
            for entry in list(bag['itemList']):
                remove(entry['item'])
        bag.update(__igQueueOrig=queue, __igDrawOrig=draw,
                   __igAlignOrig=lambda: bag.update(layouts=bag['layouts'] + 1),
                   __igPumpOrig=pump, __igRemoveOrig=remove,
                   __igClearOrig=clear, __igWeightOrig=lambda: 999,
                   __igKillOrig=lambda: None,
                   removeAllItems=lambda: self.call('BagInterface', 'removeAllItems', bag))
        return bag

    def add(self, bag, item):
        self.call('BagInterface', 'addItem', bag, item)

    def drain(self, bag):
        frames = 0
        while bag['itemStack']:
            self.call('BagInterface', '_addItem', bag)
            frames += 1
            self.assertLess(frames, 10001)
        return frames

    def open_panel(self, slots):
        owner = dict(slots=slots)
        for key, bag in slots.items():
            owner[key + '_mc'] = bag
        def populate(target):
            for item in target['items']:
                self.add(slots[target['id']], item)
        owner.update(__igInitBagOrig=populate, __igStaffKillOrig=lambda: 'closed',
                     __igMailPageKillOrig=lambda: 'page closed')
        return owner

    def personal_view(self, items, categories=(0,)):
        bag = self.bag(False)
        bag.update(alignEnabled=True, __addItem=self.functions['BagInterface', '__addItem'],
                   sortMask=Arr([int(i in categories) for i in range(10)]))
        panel = self.open_panel(dict(bag=bag))
        panel.update(__igEquipInitOrig=lambda: None,
                     bagInfo=lambda: bag.update(shown=len(bag['sortList'])),
                     __igMaskOrig=lambda obj: bag.update(sortMask=obj['sortMask']),
                     __igMaskBagOrig=lambda obj: None)
        target = dict(id='bag', items=items, getItems=lambda: items)
        self.call('EquipInterface', 'init', panel)
        self.call('StaffInterface', 'initBag', panel, target)
        return panel, bag

    def change_mask(self, panel, *categories):
        mask = Arr([int(i in categories) for i in range(10)])
        self.call('EquipInterface', 'changeMask', panel, dict(sortMask=mask))

    def test_first_visible_snapshot_item_is_available_in_first_frame(self):
        for hidden in (63, 64, 65, 500):
            items = Arr([self.item(i, 100+i, 1) for i in range(hidden)] +
                        [self.item(hidden, 25319, 0), self.item(hidden+1, 25319, 0)])
            panel, bag = self.personal_view(items)
            self.call('BagInterface', '_addItem', bag)
            self.assertIs(bag['itemList'][0]['item'], items[hidden])
            if hidden >= 64:
                self.assertIs(bag['itemList'][1]['item'], items[hidden + 1])
            self.change_mask(panel, 0, 1)
            self.drain(bag)
            self.assertEqual([row['item']['id'] for row in bag['itemList']], list(range(len(items))))
            self.assertEqual(bag['created'], len(items))

    def test_snapshot_preview_is_scoped_to_native_fill_even_after_error(self):
        items = Arr([self.item(i, 100+i, 1) for i in range(90)])
        panel, bag = self.personal_view(items)
        self.assertIsNone(bag.get('__igPreview'))
        gun = self.item(90, 25319, 0)
        items.append(gun)
        self.add(bag, gun)
        self.assertIs(bag['itemStack'][-1]['item'], gun)
        self.drain(bag)
        self.assertIs(bag['itemList'][0]['item'], gun)
        self.call('BagInterface', 'removeAllItems', bag)
        def fail(target):
            raise RuntimeError('interrupted snapshot')
        panel['__igInitBagOrig'] = fail
        with self.assertRaises(RuntimeError):
            self.call('StaffInterface', 'initBag', panel, dict(id='bag', getItems=lambda: items))
        self.assertFalse(bag.get('__igSnapshot'))
        self.assertIsNone(bag.get('__igPreview'))

    def test_snapshot_priority_keeps_group_head_and_pending_transfers(self):
        items = Arr([self.item(i, 100+i, 1) for i in range(90)] +
                    [self.item(90), self.item(91), self.item(92)])
        panel, bag = self.personal_view(items, (2,))
        self.assertIs(bag['itemStack'][0]['item'], items[90])
        self.drain(bag)
        self.assertEqual(bag['__igItems']['i90']['group']['units'], 3)
        self.assertEqual(bag['created'], 1)
        transfer = self.item(93, 999, 1)
        items.append(transfer)
        self.add(bag, transfer)
        items.extend(self.item(i, 500+i, 1) for i in range(94, 175))
        items.append(self.item(175, 6067, 2, use_count=3))
        self.call('StaffInterface', 'initBag', panel, bag['__igModel'])
        self.assertIs(bag['itemStack'][0]['item'], transfer)
        self.drain(bag)
        self.assertEqual(bag['created'], 3)

    def test_snapshot_priority_leaves_quest_filter_and_unready_head_in_order(self):
        for categories, ready in (((0, 7), True), ((0,), False)):
            items = Arr([self.item(i, 100+i, 1) for i in range(90)] + [self.item(90, 25319, 0)])
            items[-1]['inited'] = ready
            _, bag = self.personal_view(items, categories)
            self.assertIs(bag['itemStack'][0]['item'], items[0])

    def test_empty_filter_reveals_indexed_card_before_remaining_snapshot_only(self):
        for transfer in (False, True):
            items = Arr([self.item(i, 100+i, 1) for i in range(129)])
            panel, bag = self.personal_view(items)
            self.call('BagInterface', '_addItem', bag)
            self.assertFalse(bag['itemList'])
            self.assertEqual(len(bag['itemStack']), 65)
            if transfer:
                incoming = self.item(201, 301, 1)
                items.append(incoming)
                self.call('BagInterface', 'addItem', bag, incoming)
            self.change_mask(panel, 1)
            self.change_mask(panel, 1)
            self.assertEqual(len(bag['itemStack']), len(items))
            self.assertIs(bag['itemStack'][0]['item'], items[64 if transfer else 0])
            self.drain(bag)
            self.assertEqual([r['item']['id'] for r in bag['itemList']], [i['id'] for i in items])
            self.assertEqual(bag['created'], len(items))

    def test_equipment_late_weapon_skips_hidden_cards_but_keeps_all_weight(self):
        items = Arr([self.item(i, 100+i, 1) for i in range(108)] + [self.item(108, 25319, 0)])
        panel, bag = self.personal_view(items)
        self.assertEqual(self.drain(bag), 2)
        self.assertEqual(bag['created'], 1)
        self.assertEqual(self.call('BagInterface', 'getTotalItemWeight', bag), 10900)
        gun = bag['itemList'][0]['item_mc']
        self.assertIs(gun['item'], items[-1])
        self.change_mask(panel, 0, 1)
        self.change_mask(panel, 0, 1)
        self.assertEqual(len(bag['itemStack']), 108)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], list(range(109)))
        self.assertIs(bag['itemList'][-1]['item_mc'], gun)
        self.assertEqual(bag['created'], 109)

    def test_equipment_filter_during_load_and_transfer_preserves_model_order(self):
        items = Arr([self.item(i, 100+i, i % 2) for i in range(9)])
        panel, bag = self.personal_view(items)
        self.functions['BagInterface', '_addItem'].closure['getTimer'] = lambda: bag['created'] * 4
        self.call('BagInterface', '_addItem', bag)
        self.change_mask(panel, 1)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], [0, 1, 3, 5, 7])
        # A transfer can enable another category via the native changeMask event.
        new = self.item(20, 200, 0)
        items.insert(2, new)
        self.call('BagInterface', 'addItem', bag, new, 2)
        self.drain(bag)
        self.assertIs(bag['itemList'][2]['item'], new)
        bag['sortMask'][0] = 1
        self.call('EquipInterface', 'changeMaskBag', panel, dict(sortMask=bag['sortMask']))
        removed = items.pop(3)
        self.call('BagInterface', 'removeItem', bag, removed)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], [i['id'] for i in items])
        self.assertNotIn('i2', bag['__igItems'])

    def test_empty_filter_initializes_counter_without_creating_a_card(self):
        for items in (Arr(), Arr([self.item(1)])):
            panel, bag = self.personal_view(items)
            self.drain(bag)
            self.assertEqual((bag['shown'], bag['created']), (0, 0))
            self.call('StaffInterface', 'kill', panel)
            self.assertFalse(bag.get('__igModel'))

    def test_refilling_after_last_removal_registers_the_view_once(self):
        items = Arr([self.item(1)])
        panel, bag = self.personal_view(items)
        for i in range(2, 6):
            self.drain(bag)
            self.call('BagInterface', 'removeItem', bag, items.pop())
            items.append(self.item(i))
            self.add(bag, items[-1])
            self.assertEqual(len(self.global_['__igViews']), 1)
        self.call('StaffInterface', 'kill', panel)
        self.assertFalse(self.global_.get('__igViews'))
        self.assertFalse(bag['itemStack'])

    def test_equipment_late_info_and_reclassification_reveal_once(self):
        weapon = self.item(1, 2001, 0, quest=1)
        pending = self.item(2, 2002, 0)
        pending['inited'] = False
        panel, bag = self.personal_view(Arr([weapon, pending]))
        self.drain(bag)
        self.assertEqual(bag['created'], 0)
        self.assertTrue(bag['__igItems']['i1']['deferred'])
        self.update(weapon, quest=0)
        self.update(pending, inited=True)
        self.change_mask(panel, 0)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], [1, 2])
        self.assertEqual(bag['created'], 2)

    def test_equipment_batch_respects_budget_and_never_batches_live_adds(self):
        items = Arr([self.item(i, 100+i, 0) for i in range(5)])
        panel, bag = self.personal_view(items)
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual((bag['created'], bag['layouts']), (2, 1))
        self.functions['BagInterface', '_addItem'].closure['getTimer'] = lambda: bag['created'] * 4
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual((bag['created'], bag['layouts']), (3, 2))
        self.drain(bag)
        self.functions['BagInterface', '_addItem'].closure['getTimer'] = lambda: 0
        for i in range(5, 7):
            items.append(self.item(i, 100+i, 0))
            self.add(bag, items[-1])
        self.assertEqual(self.drain(bag), 2)
        self.assertEqual((bag['created'], bag['layouts']), (7, 6))

    def test_hidden_stack_promotion_quest_and_teardown(self):
        items = Arr([self.item(1), self.item(2, quest=1), self.item(3), self.item(4)])
        panel, bag = self.personal_view(items, (7,))
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], [2])
        self.call('BagInterface', 'removeItem', bag, items.pop(0))
        self.drain(bag)
        self.assertEqual(bag['created'], 1)
        self.change_mask(panel, 2)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], [2, 3])
        self.assertEqual(bag['__igItems']['i3']['group']['units'], 2)
        self.call('StaffInterface', 'kill', panel)
        self.assertFalse(bag.get('__igModel'))
        self.assertFalse(bag.get('__igDeferred'))
        self.assertFalse(bag['itemStack'])
        self.assertFalse(self.global_.get('__igViews'))

    def test_mask_churn_cancels_pending_cards_without_discarding_records(self):
        rng = random.Random(117)
        items = Arr([self.item(i, 2000+i, rng.randrange(7), quest=int(i % 11 == 0))
                     for i in range(45)])
        panel, bag = self.personal_view(items)
        for _ in range(45):
            visible = rng.sample(range(8), rng.randrange(9))
            self.change_mask(panel, *visible)
            for _ in range(rng.randrange(4)):
                if bag['itemStack']:
                    self.call('BagInterface', '_addItem', bag)
            if rng.randrange(4) == 0:
                self.drain(bag)
                needed = [it['id'] for it in items if (7 if it['quest'] else it['rootID']) in visible]
                self.assertEqual([r['item']['id'] for r in bag['itemList']
                                  if r['item']['id'] in needed], needed)
        self.change_mask(panel, *range(8))
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], list(range(45)))
        self.assertEqual(bag['created'], 45)

    def test_loot_both_sides_promote_real_items_and_clear_pending_draws(self):
        for root, type_id in ((2, 6067), (2, 6043), (3, 2258), (4, 6097)):
            with self.subTest(root=root):
                left, right = self.bag(False), self.bag(False)
                panel = self.open_panel(dict(bag=left, lootBag=right))
                items = [self.item(i, type_id, root) for i in range(10)]
                for key, rows in (('bag', items[:7]), ('lootBag', items[7:])):
                    self.call('StaffInterface', 'initBag', panel, dict(id=key, items=rows))
                    self.drain(panel['slots'][key])
                def counts():
                    self.assertEqual([len(v['itemList']) for v in (left, right)], [1, 1])
                    return [v['__igFirst']['group']['units'] for v in (left, right)]
                self.assertEqual(counts(), [7, 3])
                self.call('BagInterface', 'removeItem', right, items[7])
                self.add(left, items[7])
                self.add(left, items[7])  # equipment and loot may both notify
                self.drain(left)
                self.drain(right)
                self.assertEqual(counts(), [8, 2])
                self.assertIs(right['itemList'][0]['item'], items[8])
                self.call('BagInterface', 'removeItem', right, items[8])
                self.assertEqual(self.call('StaffInterface', 'kill', panel), 'closed')
                self.assertIsNone(self.global_['__igViews'])
                for view in (left, right):
                    self.drain(view)
                    self.assertEqual(view['itemList'], [])

    def test_empty_personal_bag_groups_later_items_but_offers_stay_individual(self):
        for key in ('visavisBag', 'myBarterList', 'visavisBarterList', 'attachments'):
            bag, other = self.bag(False), self.bag(False)
            panel = self.open_panel({'bag': bag, key: other})
            for name, view in panel['slots'].items():
                self.call('StaffInterface', 'initBag', panel, dict(id=name, items=[]))
                for i in range(3):
                    self.add(view, self.item(i))
                self.drain(view)
            self.assertEqual([len(view['itemList']) for view in (bag, other)], [1, 3])
            self.assertEqual(self.call('MailInterface', 'killNewLetterPage', panel), 'page closed')
            self.assertIsNone(self.global_['__igViews'])

    def test_registration_close_releases_bag_without_grouping_trophies(self):
        bag = self.bag(False)
        panel = self.open_panel(dict(bag=bag))
        panel['__igTrophyKillOrig'] = lambda: 'closed'
        items = [self.item(i, 9000, 6) for i in range(2)]
        self.call('StaffInterface', 'initBag', panel, dict(id='bag', items=items))
        self.drain(bag)
        self.assertEqual(len(bag['itemList']), 2)
        self.assertEqual(self.call('RegTrophyInterface', 'kill', panel), 'closed')
        self.assertIsNone(self.global_['__igViews'])

    def bank_view(self):
        from bank_client import patches as bank_patches
        for name, args, body in bank_patches(w.Asm, w.UNDEF)['globals']:
            self.global_[name] = Function(args, body.assemble(), self.env)
        bank = dict(visavisBag=dict(getItem=lambda oid: None))
        owner = dict(bank=bank, bag_mc=self.bag(), visavisBag_mc=self.bag())
        mask = [True] * 11
        for view in (owner['bag_mc'], owner['visavisBag_mc']):
            def native(item, pos, bag=view, draw=view['__igDrawOrig']):
                if not bag['firstAttaching']:
                    mask[item['rootID']] = True
                draw(item, pos)
            view.update(__bkOwner=owner, firstAttaching=False, sortMask=mask,
                        __igDrawOrig=native)
        return owner

    def receive(self, owner, delta):
        self.helper('__bkDelta', owner['bank'], dict(param=dict(
            s_status=7, bank_delta='old:0', bag_delta=delta)))

    def test_bank_filter_prioritizes_both_panes_and_only_its_own_unsent_reads(self):
        owner = self.bank_view()
        bank, bag = owner['visavisBag_mc'], owner['bag_mc']
        owner['bank']['__bkQuests'] = {'t228': True}
        for item in (self.item(1, 11289, 1), self.item(2, 228, 4), self.item(3, 6096, 3),
                     self.item(4, 6156, 3), self.item(5, 6043, 2)):
            self.add(bank, item)
        for item in (self.item(6, 11289, 1), self.item(7, 6096, 3), self.item(8, 25566, 0)):
            self.add(bag, item)
        bag['__igItems']['i8']['received'] = True
        def di(n):
            return dict(name='ss_get_di', propList=dict(obj='x' + str(n)))
        def si(t):
            return dict(name='ss_get_si', propList=dict(type=t))
        original = [si(11289), di(1), di(99), si(228), di(2), si(6096), di(3), di(7), di(4), di(5)]
        queue = Arr(original)
        self.env['lol']['core'] = dict(objects=dict(ItemFactory=dict(callStack=queue, callCount=5)))
        def focus(category):
            owner['sortMask'] = Arr(i == category for i in range(8))
            self.helper('__bkFocus', None, owner)
            self.assertIs(queue[2], original[2])
            self.assertCountEqual(list(map(id, queue)), list(map(id, original)))
            return [e['item']['id'] for e in bank['itemStack']]
        self.assertEqual(focus(3), [3, 4, 1, 2, 5])
        self.assertEqual([e['item']['id'] for e in bag['itemStack']], [8, 7, 6])
        self.assertEqual(queue[:5], [si(6096), di(3), di(99), di(7), di(4)])
        self.assertEqual(focus(7), [2, 3, 4, 1, 5])
        self.assertEqual(queue[:2], [si(228), di(2)])
        self.assertEqual(focus(2), [5, 2, 3, 4, 1])
        self.assertEqual(queue[0], di(5))
        self.assertEqual(focus(3), [3, 4, 5, 2, 1])
        # Weapon root 0 is a valid category, unlike an unrelated request.
        queue.extend([si(25566), di(8)])
        original.extend(queue[-2:])
        focus(0)
        self.assertEqual(queue[:2], [si(25566), di(8)])
        self.assertEqual(self.env['lol']['core']['objects']['ItemFactory']['callCount'], 5)

    def test_paged_withdrawals_keep_live_cards_scroll_and_stack_position(self):
        owner = self.bank_view()
        bag = owner['visavisBag_mc']
        bar = dict(_parent=owner, query=dict(text=''))
        owner.update(__bkBar=bar, doLater=lambda *a: None, bagInfo=lambda: None,
                     ddOperation_arr=Arr())
        owner['bank']['transferStack'] = Arr()
        mask = Arr([1]*8 + [0, 0])
        state = dict(rows=Arr(), hits=Arr(), size=24, page=1, query='', showAll=False,
                     mask=self.helper('__bpMaskKey', None, mask))
        bag.update(__addItem=self.functions['BagInterface', '__addItem'],
                   __bp=state, sortMask=mask, pressOut=lambda: self.fail('page cleared'))
        items = [self.item(i, 100+i, 1) for i in range(75)]
        items[30] = self.item(30, 6096, 3, size=5)
        for item in items + [self.item(99, 6096, 3, size=7)]:
            self.add(bag, item)
        self.drain(bag)
        def ids():
            return [row['item']['id'] for row in bag['itemList']]
        self.assertEqual(ids(), list(range(24, 48)))
        cards = {row['item']['id']: row['item_mc'] for row in bag['itemList']}
        bag['currSelectItem'] = cards[40]
        bag['bagPan']['vBar'] = dict(__position=64)
        pump = bag['__igPumpOrig']
        def native():
            pump()
            if not bag['itemStack'] and bag.get('attaching'):
                bag['bagPan']['vBar']['__position'] = 0
            bag['attaching'] = bool(bag['itemStack'])
        bag['__igPumpOrig'] = native
        mask[1] = True
        self.update(items[30], size=3)
        self.assertIs(bag['itemList'][6]['item_mc'], cards[30])
        for batch, expected in [([35], [48]), ([30], [99]), ([25, 42], [49, 50])]:
            for ident in batch:
                self.call('BagInterface', 'removeItem', bag, items[ident])
            self.helper('__bpRefresh', bar)
            self.assertEqual([e['item']['id'] for e in bag['itemStack']], expected)
            self.drain(bag)
            self.assertEqual(state['page'], 1)
            self.assertEqual(ids(), [n['item']['id'] for n in state['hits'][24:48]])
            self.assertEqual(bag['bagPan']['vBar']['__position'], 64)
            self.assertIs(bag['currSelectItem'], cards[40])
            for row in bag['itemList']:
                if row['item']['id'] in cards:
                    self.assertIs(row['item_mc'], cards[row['item']['id']])
        self.assertEqual((bag['created'], bag['removed']), (28, 4))

    def test_late_search_names_shift_page_without_losing_live_cards(self):
        owner = self.bank_view()
        bag = owner['visavisBag_mc']
        bar = dict(_parent=owner, query=dict(text='sword'))
        owner.update(__bkBar=bar, doLater=lambda *a: None, bagInfo=lambda: None,
                     ddOperation_arr=Arr())
        owner['bank']['transferStack'] = Arr()
        mask = Arr([1]*8 + [0, 0])
        state = dict(rows=Arr(), hits=Arr(), size=24, page=1, query='sword', showAll=False,
                     mask=self.helper('__bpMaskKey', None, mask))
        bag.update(__addItem=self.functions['BagInterface', '__addItem'],
                   __bp=state, sortMask=mask, pressOut=lambda: self.fail('page cleared'))
        items = [self.item(i, 100+i, 1, name='0' if i in (2, 3) else 'sword') for i in range(75)]
        for item in items:
            self.add(bag, item)
        self.drain(bag)
        selected = bag['itemList'][5]['item_mc']
        bag['currSelectItem'] = selected
        bag['bagPan']['vBar'] = dict(__position=64)
        for i in (2, 3):
            self.update(items[i], name='sword')
        self.call('BagInterface', 'removeItem', bag, items[35])
        self.helper('__bpRefresh', bar)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']],
                         [i for i in range(24, 49) if i != 35])
        self.assertIs(bag['currSelectItem'], selected)
        self.assertEqual(bag['bagPan']['vBar']['__position'], 64)
        self.assertEqual((bag['created'], bag['removed']), (26, 2))
        self.assertIsNone(bag['__igItems']['i49']['card'])

    def test_bank_batches_both_panes_in_order_and_aligns_once_per_frame(self):
        owner = self.bank_view()
        for bag in (owner['bag_mc'], owner['visavisBag_mc']):
            for i in range(9):
                self.add(bag, self.item(i, root=1))
            for frame, count in enumerate((4, 8, 9), 1):
                self.call('BagInterface', '_addItem', bag)
                self.assertEqual((bag['created'], bag['layouts']), (count, frame))
                self.assertEqual([row['item']['id'] for row in bag['itemList']], list(range(count)))
            self.assertFalse(bag['itemStack'])
            self.call('BagInterface', 'align', bag)
            self.assertEqual(bag['layouts'], 4)
        other = self.bag()
        for i in range(5):
            self.add(other, self.item(i, root=1))
        self.assertEqual((self.drain(other), other['layouts']), (5, 5))

    def test_bank_slow_card_yields_and_pending_layout_survives_attach_failure(self):
        bag = self.bank_view()['visavisBag_mc']
        for i in range(5):
            self.add(bag, self.item(i, root=1))
        env = self.functions['BagInterface', '_addItem'].closure
        clock = iter((0, 3))
        env['getTimer'] = lambda: next(clock)
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual((bag['created'], bag['layouts'], len(bag['itemStack'])), (1, 1, 4))
        env['getTimer'] = lambda: 0
        draw = bag['__igDrawOrig']
        def fail(item, pos):
            if item['id'] == 2:
                raise RuntimeError('attach')
            draw(item, pos)
        bag['__igDrawOrig'] = fail
        with self.assertRaises(RuntimeError):
            self.call('BagInterface', '_addItem', bag)
        self.assertFalse(bag['__igPumping'])
        self.assertEqual((bag['created'], bag['layouts']), (2, 2))
        bag['__igDrawOrig'] = draw
        self.drain(bag)
        self.assertEqual(sorted(row['item']['id'] for row in bag['itemList']), list(range(5)))
        self.assertEqual(bag['layouts'], 3)

    def test_bank_late_cards_on_both_sides_preserve_selected_categories(self):
        owner = self.bank_view()
        for bag in (owner['bag_mc'], owner['visavisBag_mc']):
            item = self.item('late', inited=False)
            self.add(bag, item)
            self.drain(bag)
            bag['sortMask'][2] = False
            self.update(item, inited=True)
            self.drain(bag)
            self.assertFalse(bag['sortMask'][2])
            self.assertEqual(bag['created'], 1)
            bag['sortMask'][2] = True
            self.assertTrue(owner['bag_mc']['sortMask'][2])

    def test_bank_late_selected_card_follows_pending_withdrawals_before_background(self):
        owner = self.bank_view()
        bag = owner['bag_mc']
        self.env['lol']['core'] = dict(objects=dict(ItemFactory=dict(callStack=Arr())))
        late = self.item('late', type_id=6067, inited=False)
        for i in range(120):
            self.add(bag, self.item(i, type_id=11289, root=1))
        self.add(bag, late)
        owner['sortMask'] = Arr(i == 2 for i in range(8))
        self.helper('__bkFocus', None, owner)
        self.call('BagInterface', '_addItem', bag)
        background = [entry['item']['id'] for entry in bag['itemStack']]
        self.add(bag, self.item('first', type_id=6059))
        self.add(bag, self.item('second', type_id=6043))
        self.receive(owner, 'first:1,second:1')
        self.update(late, inited=True)
        self.assertEqual([entry['item']['id'] for entry in bag['itemStack']],
                         ['first', 'second', 'late'] + background)
        self.drain(bag)
        self.assertEqual(bag['created'], 123)

    def test_bank_split_draws_next_frame_and_merges_without_duplicate_cards(self):
        owner = self.bank_view()
        bag = owner['bag_mc']
        for i in range(120):
            self.add(bag, self.item(i, root=1))
        item = self.item('split', root=3, inited=False, size=None)
        item['updateProperties'] = lambda p: self.update(item, inited=True, **p)
        self.add(bag, item)
        self.receive(owner, 'split:17')
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual(bag['created'], 1)
        card = bag['bagPan']['content']['itemsplit']
        self.assertEqual(float(card['amount']), 17)
        self.assertEqual([e['item']['id'] for e in bag['itemStack']], list(range(120)))
        self.receive(owner, 'split:23')
        self.receive(owner, 'split:23')
        self.assertEqual(float(card['amount']), 23)
        self.drain(bag)
        self.assertEqual(bag['created'], 121)

    def test_bank_split_medicine_draws_before_di_and_stays_one_card(self):
        owner = self.bank_view()
        bag = owner['bag_mc']
        for i in range(120):
            self.add(bag, self.item(i, root=1))
        med = self.item('med', type_id=6059, inited=False, size=None,
                        use_count=None, max_use_count=1)
        med['updateProperties'] = lambda p: self.update(med, inited=True, **p)
        self.add(bag, med)
        self.receive(owner, 'med:3:1:75')
        self.call('BagInterface', '_addItem', bag)
        card = bag['bagPan']['content']['itemmed']
        self.assertEqual((card['amount'], med['use_count'], med['weight']), ('3', 1, 75))
        self.assertEqual(len(bag['itemStack']), 120)
        self.update(med, size=3, use_count=1, weight=75)
        self.drain(bag)
        self.assertEqual(bag['created'], 121)
        self.assertIs(bag['bagPan']['content']['itemmed'], card)
        self.assertEqual(card['amount'], '3')

    def test_bank_pending_kit_keeps_priority_after_properties_arrive(self):
        owner = self.bank_view()
        bag = owner['bag_mc']
        kit = self.item('kit', inited=False)
        self.add(bag, kit)
        self.receive(owner, 'kit:1')
        self.drain(bag)
        self.assertEqual(bag['created'], 0)
        self.add(bag, self.item('other', root=1))
        self.update(kit, inited=True)
        self.call('BagInterface', '_addItem', bag)
        self.assertIs(bag['itemList'][0]['item'], kit)
        self.call('BagInterface', 'removeItem', bag, kit)
        self.drain(bag)
        self.assertEqual(list(bag['bagPan']['content']), ['itemother'])

    def test_equal_kits_load_one_icon_and_show_count_separately_from_uses(self):
        bag = self.bag()
        kits = [self.item(i, use_count=1, max_use_count=10) for i in range(100)]
        for item in kits:
            self.add(bag, item)
        frames = self.drain(bag)
        self.assertLessEqual(frames, 3)
        self.assertEqual(bag['created'], 1)
        card = bag['itemList'][0]['item_mc']
        self.assertEqual(card['__igCountLabel']['value'], '100')
        self.assertEqual(card['__igCountLabel']['attachText'], 'numChar')
        self.assertLessEqual(card['__igCountLabel']['paints'], frames)
        self.assertIsNone(bag['__igPaintQueue'])
        self.assertEqual((card['__igCountLabel']['_x'], card['__igCountLabel']['_y']), (135, 52))
        self.assertEqual(card['item']['getProp']('use_count'), 1)
        self.assertEqual(card['item']['getProp']('max_use_count'), 10)
        self.assertEqual({i['props']['size'] for i in kits}, {1})
        self.assertEqual(len({i['id'] for i in kits}), 100)

    def test_differing_uses_durability_ceiling_ammo_modes_and_types_never_mix(self):
        for root, field in ((2, 'use_count'), (2, 'max_use_count'),
                            (0, '__break'), (1, 'max_break_cur'), (5, '__break'),
                            (0, 'ammo_count'), (0, 'ammo_type'), (0, 'cur_mode')):
            with self.subTest(root=root, field=field):
                bag = self.bag()
                first = self.item(1, root=root)
                second = self.item(2, root=root)
                second['props'][field] += 1
                second[field] = second['props'][field]
                self.add(bag, first); self.add(bag, second)
                self.drain(bag)
                self.assertEqual(bag['created'], 2)
        bag = self.bag()
        for item in (self.item(1), self.item(2, type_id=60055),
                     self.item(3, root=6), self.item(4, root=6),
                     self.item(5, quest=1), self.item(6, quest=1)):
            self.add(bag, item)
        self.drain(bag)
        self.assertEqual(bag['created'], 6)

    def test_one_physical_medicine_heap_shows_quantity_separately_from_uses(self):
        bag = self.bag()
        kit = self.item(1, use_count=1, max_use_count=20, size=7)
        self.add(bag, kit)
        self.drain(bag)
        card = bag['itemList'][0]['item_mc']
        self.assertEqual(card['__igCountLabel']['value'], '7')
        self.assertEqual((kit['use_count'], kit['max_use_count'], kit['size']), (1, 20, 7))
        self.update(kit, size=1)
        self.drain(bag)
        single = bag['itemList'][0]['item_mc']
        self.assertFalse(single.get('__igCountLabel', {}).get('_visible', False))

    def test_compact_bank_quantity_and_uses_stay_inside_card_after_late_update(self):
        for slot in ('visavisBag_mc', 'bag_mc'):
            bag = self.bank_view()[slot]
            bag['typeOfList'] = 'list'
            kit = self.item(1, use_count=4, max_use_count=10, size=1)
            self.add(bag, kit)
            self.drain(bag)
            card = bag['itemList'][0]['item_mc']
            card['amount_mc']['_y'] = 6
            for n in (5, 12, 1, 2, 1):
                self.update(kit, size=n)
                self.drain(bag)
                label = card['__igCountLabel']
                self.assertEqual(label['_visible'], n > 1)
                if n > 1:
                    self.assertEqual(label['value'], str(n))
                    self.assertGreaterEqual(label['_y'], 0)
                    self.assertLessEqual(label['_y'] + 7, card['amount_mc']['_y'])
                    self.assertLessEqual(card['amount_mc']['_y'] + 7, 18)
                else:
                    self.assertEqual(card['amount_mc']['_y'], 6)
                self.assertEqual(kit['use_count'], 4)

    def test_late_native_card_update_keeps_quantity_above_artwork(self):
        bag = self.bag()
        for i in range(2):
            self.add(bag, self.item(i))
        self.drain(bag)
        card = bag['itemList'][0]['item_mc']
        calls = []
        card['__igCardUpdateOrig'] = lambda event: calls.append(event) or 'native'
        card['getNextHighestDepth'] = lambda: 10
        card['amount_mc']['_y'] = 18
        self.assertEqual(self.call('ItemContainer', 'itemUpdate', card, 'late'), 'native')
        label = card['__igCountLabel']
        self.assertEqual((label['value'], label['depth'], label['_y']), ('2', 10, 6))
        self.assertEqual(calls, ['late'])

    def test_failed_leader_creation_recovers_group_on_next_update(self):
        for failures in (1, 2):
            bag = self.bag()
            first, second = self.item(1), self.item(2)
            self.add(bag, first)
            self.add(bag, second)
            draw = bag['__igDrawOrig']
            removed = []
            def fail(item, pos):
                content = bag['bagPan']['content']
                content['item1'] = dict(kill=lambda: removed.append(1),
                                        removeMovieClip=lambda: content.pop('item1'))
                raise RuntimeError('attachIcon')
            bag['__igDrawOrig'] = fail
            for _ in range(failures):
                with self.assertRaisesRegex(RuntimeError, 'attachIcon'):
                    self.drain(bag)
            self.assertEqual(len(removed), failures)
            if failures == 2:
                self.assertFalse(bag['itemStack'])
            bag['__igDrawOrig'] = draw
            self.update(second, size=3)
            self.update(first, size=2)
            self.drain(bag)
            self.assertEqual(len(bag['itemList']), 1)
            self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['value'], '5')
            bag['removeAllItems']()

    def test_native_pump_failure_releases_paint_batch_and_later_updates_work(self):
        bag = self.bag()
        members = [self.item(i + 1) for i in range(2)]
        for item in members:
            self.add(bag, item)
        self.drain(bag)
        original = bag['__igPumpOrig']
        def fail():
            self.update(members[1], size=7)
            raise RuntimeError('artwork unavailable')
        bag['__igPumpOrig'] = fail
        with self.assertRaisesRegex(RuntimeError, 'artwork unavailable'):
            self.call('BagInterface', '_addItem', bag)
        card = bag['itemList'][0]['item_mc']
        self.assertFalse(bag['__igPumping'])
        self.assertIsNone(bag['__igPaintQueue'])
        self.assertEqual(card['__igCountLabel']['value'], '8')
        bag['__igPumpOrig'] = original
        self.update(members[1], size=3)
        self.assertEqual(card['__igCountLabel']['value'], '4')

    def test_counter_paint_failure_does_not_leave_other_groups_permanently_queued(self):
        bag = self.bag()
        members = [self.item(i+1, use_count=1 if i < 2 else 3) for i in range(4)]
        for item in members:
            self.add(bag, item)
        self.drain(bag)
        first, second = [entry['item_mc'] for entry in bag['itemList']]
        paint = first['__igCountLabel']['showValue']
        first['__igCountLabel']['showValue'] = lambda value: (_ for _ in ()).throw(RuntimeError('glyph unavailable'))
        def updates():
            self.update(members[1], size=7)
            self.update(members[3], size=7)
        bag['__igPumpOrig'] = updates
        with self.assertRaisesRegex(RuntimeError, 'glyph unavailable'):
            self.call('BagInterface', '_addItem', bag)
        self.assertFalse(bag['__igPumping'])
        self.assertIsNone(bag['__igPaintQueue'])
        self.assertTrue(all(not group['paintQueued'] for group in bag['__igGroups'].values()))
        first['__igCountLabel']['showValue'] = paint
        bag['__igPumpOrig'] = lambda: self.update(members[3], size=9)
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual(second['__igCountLabel']['value'], '10')

    def test_different_physical_heap_sizes_sum_without_changing_action_target(self):
        for root in (2, 3, 4):
            with self.subTest(root=root):
                bag = self.bag()
                members = [self.item(i + 1, root=root, size=size)
                           for i, size in enumerate((7, 100, 3))]
                for item in members:
                    self.add(bag, item)
                self.drain(bag)
                self.assertEqual(len(bag['itemList']), 1)
                card = bag['itemList'][0]['item_mc']
                counter = lambda c: c['__igCountLabel']['value'] if root == 2 else c['amount']
                self.assertEqual(counter(card), '110')
                self.assertIs(card['item'], members[0])
                self.assertEqual(card['item']['size'], 7)
                self.update(members[1], size=20)
                self.assertEqual(counter(card), '30')
                # A deferred native repaint still reports the aggregate.
                if root != 2:
                    card['showAmount']('7')
                    self.assertEqual(counter(card), '30')
                self.call('BagInterface', 'removeItem', bag, members[0])
                self.drain(bag)
                card = bag['itemList'][0]['item_mc']
                self.assertIs(card['item'], members[1])
                self.assertEqual(counter(card), '23')
                self.assertEqual([item['size'] for item in members], [7, 20, 3])

    def test_large_visual_quantity_has_no_physical_heap_limit_and_uses_stay_separate(self):
        bag = self.bag()
        members = [self.item(i + 1, size=9999, use_count=1, max_use_count=20)
                   for i in range(120)]
        for item in members:
            self.add(bag, item)
        self.drain(bag)
        card = bag['itemList'][0]['item_mc']
        self.assertEqual(card['__igCountLabel']['value'], str(120 * 9999))
        self.update(members[50], use_count=2)
        self.drain(bag)
        self.assertEqual(len(bag['itemList']), 2)
        self.assertEqual(card['__igCountLabel']['value'], str(119 * 9999))
        self.assertEqual((card['item']['use_count'], card['item']['max_use_count']), (1, 20))

    def test_single_dose_buffs_and_afro_medicine_use_native_quantity_row(self):
        for type_id in (3112, 6043):
            bag = self.bag()
            for ident, size in enumerate((1, 3, 1)):
                self.add(bag, self.item(ident + 1, type_id=type_id, size=size,
                                       use_count=1, max_use_count=1))
            self.drain(bag)
            card = bag['itemList'][0]['item_mc']
            self.assertEqual(card['amount'], '5')
            self.assertNotIn('__igCountLabel', card)
            card['showAmount']('1/1')
            self.assertEqual(card['amount'], '5')
            self.assertEqual(card['item']['size'], 1)

    def test_special_identities_and_non_inventory_actions_keep_native_quantities(self):
        bag = self.bag()
        for ident, root, quest in ((1, 4, 1), (2, 4, 1), (3, 6, 0), (4, 6, 0),
                                   (5, -2, 0), (6, -2, 0)):
            self.add(bag, self.item(ident, root=root, quest=quest))
        self.drain(bag)
        self.assertEqual(len(bag['itemList']), 6)
        native = dict(item=self.item(7, root=4, size=3),
                      __igShowAmountOrig=lambda value: value)
        self.assertEqual(self.call('ItemContainer', 'showAmount', native, '3'), '3')

    def test_using_medicine_splits_only_changed_instance_then_rejoins_equal_uses(self):
        for root, field in ((2, 'use_count'),):
            with self.subTest(root=root, field=field):
                bag = self.bag()
                a, b, c = [self.item(i, root=root) for i in range(3)]
                for item in (a, b, c): self.add(bag, item)
                self.drain(bag)
                original = b['props'][field]
                # Maximum uses are static per type; other states arrive in DI.
                self.update(b, **{field: original + 1})
                self.drain(bag)
                self.assertEqual(len(bag['itemList']), 2)
                self.assertEqual(a['props'][field], original)
                self.assertEqual(c['props'][field], original)
                self.update(b, **{field: original})
                self.drain(bag)
                self.assertEqual(len(bag['itemList']), 1)
                self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['value'], '3')

    def test_weapons_armour_pouches_and_melee_always_have_individual_cards(self):
        for root, type_id in ((0, 25516), (0, 60055), (1, 11289),
                              (1, 3577), (1, 5613), (5, 5615)):
            with self.subTest(root=root, type_id=type_id):
                bag = self.bag()
                members = [self.item(i + 1, type_id=type_id, root=root) for i in range(3)]
                for item in members:
                    self.add(bag, item)
                self.drain(bag)
                self.assertEqual([entry['item']['id'] for entry in bag['itemList']], [1, 2, 3])
                self.update(members[1], __break=50, max_break_cur=90, ammo_count=7)
                self.drain(bag)
                self.assertEqual([entry['item']['id'] for entry in bag['itemList']], [1, 2, 3])
                self.assertTrue(all(not entry['item_mc'].get('__igCountLabel')
                                    for entry in bag['itemList']))
                self.assertEqual(members[0]['__break'], 100)
                self.assertEqual(members[2]['__break'], 100)

    def test_removal_death_and_takeover_promote_one_real_oid_without_ghosts(self):
        bag = self.bag()
        items = [self.item(i) for i in range(6)]
        for item in items: self.add(bag, item)
        self.drain(bag)
        # A server death drop can remove any subset, including hidden items.
        for i in (4, 0, 3):
            self.call('BagInterface', 'removeItem', bag, items[i])
        self.drain(bag)
        self.assertEqual(len(bag['itemList']), 1)
        self.assertEqual(bag['itemList'][0]['item']['id'], 1)
        self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['value'], '3')
        for i in (1, 2, 5):
            self.call('BagInterface', 'removeItem', bag, items[i])
        self.drain(bag)
        self.assertEqual(bag['itemList'], [])
        self.assertEqual(bag['__igItems'], {})
        self.assertEqual(bag['__igGroups'], {})
        self.assertTrue(all(not item['listeners'] for item in items))

    def test_pending_removal_and_late_item_info_cannot_resurrect_a_card(self):
        bag = self.bag()
        a, b = self.item(1), self.item(2)
        for item in (a, b):
            item['inited'] = False
            self.add(bag, item)
        b['inited'] = True
        a['inited'] = True
        self.update(a); self.update(b)
        self.call('BagInterface', 'removeItem', bag, a)
        self.update(a, use_count=1)
        self.drain(bag)
        self.assertEqual([r['item']['id'] for r in bag['itemList']], [2])
        self.call('BagInterface', 'removeAllItems', bag)
        self.assertFalse(a['listeners'] or b['listeners'])
        self.assertEqual(bag['itemStack'], [])

    def test_bulk_clear_and_close_do_not_promote_hidden_items_or_leak_listeners(self):
        for method in ('removeAllItems', 'kill'):
            bag = self.bag()
            items = [self.item(i) for i in range(100)]
            for item in items: self.add(bag, item)
            self.drain(bag)
            self.call('BagInterface', method, bag)
            self.drain(bag)
            self.assertEqual((bag['created'], bag['removed']), (1, 1))
            self.assertIsNone(bag['__igFirst'])
            self.assertTrue(all(not item['listeners'] for item in items))

    def test_bags_and_bank_views_are_isolated_and_non_inventory_windows_stay_native(self):
        item = self.item(1)
        bag, bank, trade = self.bag(), self.bag(), self.bag(False)
        for view in (bag, bank, trade): self.add(view, item); self.drain(view)
        self.call('BagInterface', 'kill', bag)
        self.assertEqual(len(item['listeners']), 0)
        self.assertEqual(len(self.global_['__igViews']), 1)
        self.update(item, use_count=2)
        self.drain(bank)
        self.assertEqual(bank['itemList'][0]['item']['getProp']('use_count'), 2)
        self.assertEqual(trade['created'], 1)
        self.assertEqual(self.call('BagInterface', 'getTotalItemWeight', trade), 999)

    def test_weight_and_quantity_are_additive_without_changing_instance_fields(self):
        bag = self.bag()
        for i in range(20): self.add(bag, self.item(i, use_count=1, max_use_count=10, _weight=11))
        self.drain(bag)
        self.assertEqual(self.call('BagInterface', 'getTotalItemWeight', bag), 20 * 11)
        node = bag['__igFirst']
        self.assertEqual(node['item']['props']['_weight'], 11)
        item = self.item(100, use_count=1, max_use_count=10, _weight=11, size=3)
        self.assertEqual(item['getProp']('weight'), 33)

    def test_map_relog_waits_for_real_transport_art_once_and_cleans_up_on_close(self):
        for close_early in (False, True):
            artwork = []
            item = self.item(42, root=7, type_id=8, res=None)
            card = dict(item=item, name_txt={}, __igCardUpdateOrig=lambda e: None,
                        __igAttachIconOrig=lambda vehicle: artwork.append(vehicle['getProp']('res')))
            card['itemUpdate'] = self.functions['ItemContainer', 'itemUpdate']
            item['addEventListener'] = lambda event, owner: item['listeners'].append(owner)
            item['removeEventListener'] = lambda event, owner: item['listeners'].remove(owner)
            panel = dict(transport_mc=card, __igMarksKillOrig=lambda: None,
                         __igMarksInitOrig=lambda: self.call('ItemContainer', 'attachIcon', card, item))
            self.call('MarksAndPlayersPan', 'init', panel)
            self.assertEqual(artwork, [])
            self.assertIs(item['listeners'][0], card)
            if close_early:
                self.call('MarksAndPlayersPan', 'kill', panel)
            item['props']['res'] = 3
            for _ in range(2):
                self.call('ItemContainer', 'itemUpdate', card, dict(target=item))
            self.assertEqual(artwork, [] if close_early else [3])
            if not close_early:
                self.call('MarksAndPlayersPan', 'kill', panel)
            self.assertFalse(item['listeners'])
            self.assertIsNone(card['__igWaitingIcon'])

    def test_already_loaded_vehicle_and_other_cards_use_native_icon_immediately(self):
        for on_map, root, resource in ((True, 7, 5), (False, 7, None), (False, 1, None)):
            card = dict(__igMapTransport=on_map, __igAttachIconOrig=lambda i: i['id'])
            item = self.item(12, root=root, res=resource)
            self.assertEqual(self.call('ItemContainer', 'attachIcon', card, item), 12)

    def test_retired_cards_remove_both_native_item_listeners(self):
        removed = []
        card = dict(item=dict(removeEventListener=lambda *args: removed.append(args)),
                    attachAmmoMode=object(), __igBag=object(),
                    __igCardKillOrig=lambda: 'native-result')
        self.assertEqual(self.call('ItemContainer', 'kill', card), 'native-result')
        self.assertEqual(len(removed), 2)
        self.assertEqual(removed[0], ('itemUpdate', card))
        self.assertEqual(removed[1], ('itemUpdate', card, card['attachAmmoMode']))
        self.assertIsNone(card['__igBag'])

    def test_bulk_medicine_registration_sorts_once_without_delaying_available_items(self):
        class List(Arr):
            sorts = 0
            def sortOn(self, field, flags=0):
                self.sorts += 1
                self.sort(key=lambda row: float(row[field]) if flags == 16 else str(row[field]))
        events = []
        owner = dict(healArr=List(), eatArr=List(), dispatchEvent=events.append,
                     __igAddHealOrig=lambda item: events.append('wait-for-data'),
                     __igEquipKillOrig=lambda: None)
        for i in range(1000):
            self.call('PersEquip', 'addHealItem', owner,
                      self.item(i, max_h_rest=(9, 100, 25)[i % 3], max_st_rest=100))
        self.assertEqual(len(owner['healArr']), 1000)
        self.assertEqual(len(owner['eatArr']), 1000)
        self.assertEqual(owner['healArr'].sorts, 0)
        self.assertEqual(events, [])
        self.assertEqual(len(self.timers), 1)
        fn, args = next(iter(self.timers.values()))
        fn.invoke(None, args)
        self.assertEqual(owner['healArr'].sorts, 1)
        self.assertEqual(owner['eatArr'].sorts, 1)
        self.assertEqual(owner['healArr'][0]['max_h_rest'], 9)
        self.assertEqual(owner['healArr'][-1]['max_h_rest'], 100)
        self.assertEqual(self.timers, {})
        self.assertEqual(events, [dict(type='updateHealItem'), dict(type='updateEatItem')])
        self.call('PersEquip', 'addHealItem', owner, self.item(1001, max_h_rest=10))
        self.assertEqual(len(self.timers), 1)
        self.call('PersEquip', 'kill', owner)
        self.assertEqual(self.timers, {})

    def test_unloaded_medicine_keeps_native_registration_callback(self):
        events = []
        item = self.item(1)
        item['inited'] = False
        owner = dict(__igAddHealOrig=events.append)
        self.call('PersEquip', 'addHealItem', owner, item)
        self.assertEqual(events, [item])
        self.assertEqual(self.timers, {})

    def test_bag_snapshot_recounts_worn_sets_once_and_preserves_every_native_item(self):
        for gamer in (True, False):
            calls, sets = [], []
            bag = dict(getItems=lambda: [])
            owner = dict(isGamer=gamer, bag=bag,
                         createItem=lambda oid, remote: dict(id=str(oid), remote=remote),
                         addItem=lambda *args: calls.append(args),
                         checkFullSet=lambda: sets.append(True))
            self.call('PersEquip', 'parseBag', owner, Arr(range(1000)))
            self.assertEqual(len(calls), 1000)
            self.assertEqual(sets, [True])
            self.assertTrue(all(call[0] is bag and call[2:] == (None, False) for call in calls))
            self.assertEqual([call[1] for call in calls],
                             [dict(id=str(i), remote=not gamer) for i in range(1000)])

    def test_large_snapshot_uses_one_shot_identity_check_only_inside_native_add(self):
        rows = Arr([dict(id='already')])
        checks = []
        def check(item):
            checks.append(item['id'])
            return any(row['id'] == item['id'] for row in rows)
        bag = dict(getItems=lambda: rows, itemList=rows, __igExistsOrig=check)
        def add(slot, item, *_):
            self.assertFalse(self.call('Bag', 'chekExist', slot, item))
            rows.append(item)
            self.assertTrue(self.call('Bag', 'chekExist', slot, item))
        owner = dict(isGamer=True, bag=bag, createItem=lambda oid, remote: dict(id=oid),
                     addItem=add, checkFullSet=lambda: None)
        ids = ['already'] + [str(i) for i in range(500)]
        self.call('PersEquip', 'parseBag', owner, Arr(ids + ids))
        self.assertEqual([row['id'] for row in rows], ids)
        self.assertEqual(checks, ids[1:])
        self.assertIsNone(bag.get('__igChecked'))

    def test_failed_or_changed_snapshot_falls_back_to_native_duplicate_check(self):
        rows, checks = Arr(), []
        bag = dict(getItems=lambda: rows, itemList=rows, __igExistsOrig=checks.append)
        def add(slot, item, *_):
            if item['id'] == '0':
                rows.extend([item, dict(id='extra')])
                return
            self.call('Bag', 'chekExist', slot, item)
            raise RuntimeError('interrupted')
        owner = dict(isGamer=True, bag=bag, createItem=lambda oid, remote: dict(id=str(oid)),
                     addItem=add, checkFullSet=lambda: None)
        with self.assertRaises(RuntimeError):
            self.call('PersEquip', 'parseBag', owner, Arr(range(100)))
        self.assertEqual(checks, [dict(id='1')])
        self.assertIsNone(bag.get('__igChecked'))
        rows.clear()
        with self.assertRaises(RuntimeError):
            self.call('PersEquip', 'parseBag', owner, Arr(range(1, 100)))
        self.assertIsNone(bag.get('__igChecked'))

    def test_repeat_snapshot_does_not_duplicate_quick_medicine_or_native_add_events(self):
        existing = dict(id='1')
        added = []
        owner = dict(isGamer=True, bag=dict(getItems=lambda: [existing]),
                     createItem=lambda oid, remote: dict(id=str(oid)),
                     addItem=lambda slot, item, *args: added.append(item['id']),
                     checkFullSet=lambda: None)
        self.call('PersEquip', 'parseBag', owner, Arr([1, 1, 2, 2, 3, 3]))
        self.assertEqual(added, ['2', '3'])

    def test_only_successfully_loaded_full_owned_snapshot_satisfies_first_request(self):
        for gamer in (True, False):
            for mask in (0, 1, 2, 3, 8, 9, 10, 11, 15, 27, 31):
                calls = []
                owner = dict(isGamer=gamer, first=False,
                             __igEquipmentAckOrig=lambda obj: calls.append(obj) or 'native')
                self.assertEqual(self.call('PersEquip', 'ss_ack', owner, dict(data=mask)), 'native')
                self.assertEqual(owner['first'], gamer and mask % 16 in (11, 15))
                self.assertEqual(len(calls), 1)
        def fail(obj):
            raise RuntimeError('invalid snapshot')
        owner = dict(isGamer=True, first=False, __igEquipmentAckOrig=fail)
        with self.assertRaises(RuntimeError):
            self.call('PersEquip', 'ss_ack', owner, dict(data=11))
        self.assertFalse(owner['first'])

    def test_weight_panel_uses_live_unit_weights_and_reads_each_static_type_once(self):
        reads, maximum, shown = [], [], []
        kits = [self.item(i, _weight=(30, 90, 150)[i % 3]) for i in range(1000)]
        for item in kits:
            item['getProp'] = lambda name: self.fail('dynamic unit weight should be read directly')
        # Two hundred unmodified pieces of the same type share static weight;
        # an instance override must not enter that cache or affect its twins.
        gear = [self.item(2000+i, type_id=1234, root=1) for i in range(200)]
        for item in gear:
            item.pop('_weight')
            item['getProp'] = lambda name: reads.append(name) or 100
        override = self.item(3000, type_id=1234, root=1, _weight=75)
        equipment = dict(bag=dict(getItems=lambda: kits+gear), primaryItem=override,
                         secondary={}, head={}, armor={}, camouflage={}, legs={}, boots={}, belt={})
        self.env['lol'].update(core=dict(Master=dict(getInstance=lambda:
                              dict(gamer=dict(attributes=dict(max_weight=50000))))))
        panel = dict(__igWeightReady=True, equipment=equipment, calcMaxWeight=lambda: maximum.append(True),
                     kilo=dict(showValue=lambda *args: shown.append(args)),
                     gramm=dict(showValue=lambda *args: shown.append(args)))
        self.call('WeightPan', 'count', panel)
        expected = 89940 + 20000 + 75
        self.assertEqual(panel['curWeight'], expected)
        self.assertEqual(reads, ['_weight'])
        self.assertEqual(maximum, [True])
        self.assertEqual(shown, [('110', 2), ('15', None, 3)])
        # A later pass sees new instance weights without a persistent cache.
        kits[0]['_weight'] = 1
        self.call('WeightPan', 'count', panel)
        self.assertEqual(panel['curWeight'], expected - 29)
        self.assertEqual(len(reads), 2)

    def test_weight_refresh_coalesces_and_releases_handle_zero(self):
        self.env['lol']['core'] = dict(SceneShifter=dict(_ref=dict(UIPanels={})))
        for _ in range(100):
            self.helper('__igScheduleWeight', None)
        self.assertEqual(list(self.timers), [0])
        fn, args = self.timers[0]
        fn.invoke(None, args)
        self.assertFalse(self.timers)

    def test_initial_weight_waits_for_child_widgets_and_close_detaches_exact_sources(self):
        detached, counted = [], []
        panel = dict(equipment=dict(removeEventListener=lambda *args: detached.append(args)),
                     count=lambda: counted.append(True))
        self.call('WeightPan', 'count', panel)
        self.call('WeightPan', 'count', panel)
        self.assertEqual(counted, [])
        self.assertEqual(len(self.timers), 1)
        callback, args = next(iter(self.timers.values()))
        callback.invoke(None, args)
        self.assertEqual(counted, [True])
        self.assertEqual(self.timers, {})
        owner = dict(weightPan=panel, __igEquipInterfaceKillOrig=lambda: 'native')
        self.assertEqual(self.call('EquipInterface', 'kill', owner), 'native')
        self.assertEqual([row[0] for row in detached], ['addItem', 'removeItem'])
        self.assertTrue(all(row[1] is panel and row[2] is panel['count'] for row in detached))
        self.assertIsNone(panel['equipment'])
        self.call('WeightPan', 'count', panel)
        self.assertEqual(self.timers, {})
        # A window closed before its first draw cancels the sole timer too.
        early = dict(equipment=None, count=lambda: self.fail('closed panel draw'))
        self.call('WeightPan', 'count', early)
        self.assertEqual(len(self.timers), 1)
        self.helper('__igDisposeWeight', None, early)
        self.assertEqual(self.timers, {})

    def test_child_window_cleanup_can_call_parent_without_saved_method_recursion(self):
        calls = []
        owner = dict(weightPan=None)
        owner['__igTradeInterfaceKillOrig'] = lambda: calls.append('parent') or 'done'
        def child():
            calls.append('child')
            return self.call('TradeInterface', 'kill', owner)
        owner['__igBarterInterfaceKillOrig'] = child
        self.assertEqual(self.call('BarterInterface', 'kill', owner), 'done')
        self.assertEqual(calls, ['child', 'parent'])

    def test_bank_late_snapshot_cards_keep_filter_but_transfers_still_reveal(self):
        left, right = self.bag(), self.bag()
        panel = self.open_panel(dict(bag=left, visavisBag=right))
        panel['bank'] = dict(open=True)
        mask = Arr([True] * 11)
        flips = []
        for i, bag in enumerate((left, right)):
            original = bag['__igDrawOrig']
            def native(item, pos, bag=bag, draw=original):
                if not bag['firstAttaching']:
                    mask[item['rootID']] = True
                    flips.append(item['id'])
                draw(item, pos)
            bag.update(firstAttaching=True, sortMask=mask, __igDrawOrig=native)
            item = self.item(10+i, use_count=None)
            self.call('StaffInterface', 'initBag', panel,
                      dict(id=('bag', 'visavisBag')[i], items=[item]))
            self.drain(bag)
            bag['firstAttaching'] = False  # native queue drained before DI
            mask[2] = False
            self.update(item, use_count=1)
            self.drain(bag)
            self.assertFalse(mask[2])
            self.assertFalse(bag['firstAttaching'])
            self.assertEqual(len(bag['itemList']), 1)
        self.add(left, self.item(90, type_id=777))
        self.drain(left)
        self.assertTrue(mask[2])
        self.assertEqual(flips, [90])

    def test_buff_static_completion_waits_for_uses_and_ignores_removed_items(self):
        left, right = self.bag(), self.bag()
        items = [self.item(i, type_id=3561, quest=None, max_use_count=None,
                           use_count=None) for i in (4, 5)]
        for bag, item in zip((left, right), items):
            self.add(bag, item)
            self.drain(bag)
        self.call('BagInterface', 'removeItem', right, items[1])
        def initialize(obj, root):
            for item in items:
                item['props'].update(quest=0, max_use_count=1)
        self.call('ItemFactory', 'initializeItem', dict(__igStaticOrig=initialize),
                  dict(param=dict(type=3561)), 2)
        for bag in (left, right):
            self.assertNotIn('pendingt3561', bag['__igTypes'])
            self.assertFalse(bag['itemStack'])
        for item in items:
            self.update(item, use_count=1)
        self.drain(left)
        self.drain(right)
        self.assertEqual(len(left['itemList']), 1)
        self.assertFalse(right['itemList'])

    def test_withdrawn_buffs_finish_when_static_fields_follow_early_notification(self):
        bag = self.bag()
        buffs = [self.item(i, type_id=3561, quest=None, max_use_count=None,
                           use_count=None) for i in (1, 2, 3)]
        for item in buffs:
            self.add(bag, item)
        self.drain(bag)
        for item in buffs:
            self.update(item, use_count=1)
        self.call('BagInterface', 'removeItem', bag, buffs[2])
        def initialize(obj, root):
            # Item.initialize dispatches its name update before assigning quest.
            for item in buffs:
                item['props']['max_use_count'] = 1
                self.update(item)
                item['props']['quest'] = 0
        factory = dict(__igStaticOrig=initialize)
        for _ in range(2):
            self.call('ItemFactory', 'initializeItem', factory, dict(param=dict(type=3561)), 2)
            self.drain(bag)
            self.assertEqual(len(bag['itemList']), 1)
            self.assertEqual(bag['itemList'][0]['item_mc']['amount'], '2')
            self.assertNotIn('i3', bag['__igItems'])

    def test_metadata_pump_bounds_work_and_unknown_cards_wait_for_real_state(self):
        bag = self.bag()
        items = [self.item(i) for i in range(1, 101)]
        for item in items:
            item['inited'] = False
            self.add(bag, item)
        self.drain(bag)
        self.assertEqual(bag['created'], 0)
        for item in items:
            item['inited'] = True
            self.update(item)
        self.drain(bag)
        self.assertEqual(bag['created'], 1)
        self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['value'], '100')
        bag = self.bag()
        for i in range(1, 101): self.add(bag, self.item(i))
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual(bag['created'], 1)
        previous = len(bag['itemStack'])
        clock = iter((0, 5, 10))
        self.functions['BagInterface', '_addItem'].closure['getTimer'] = lambda: next(clock)
        self.call('BagInterface', '_addItem', bag)
        self.assertEqual(previous - len(bag['itemStack']), 2)

    def test_seeded_bank_moves_repairs_uses_and_removals_keep_every_instance(self):
        rng = random.Random(713)
        views = [self.bag(), self.bag()]
        living, next_id = {}, 1

        def create():
            nonlocal next_id
            root = rng.choice((0, 1, 2, 3, 4, 5))
            # Different source/personal types cannot share a card.
            item = self.item(next_id, type_id=60000 + root * 10 + rng.randrange(2), root=root)
            next_id += 1
            destination = rng.randrange(2)
            living[item['id']] = (item, destination)
            self.add(views[destination], item)

        for _ in range(60):
            create()
        for step in range(350):
            item, source = rng.choice(list(living.values()))
            action = rng.randrange(5)
            if action == 0:
                self.call('BagInterface', 'removeItem', views[source], item)
                living[item['id']] = item, 1 - source
                self.add(views[1-source], item)
            elif action == 1:
                field = ('size' if item['rootID'] in (3, 4) else
                         'use_count' if item['rootID'] == 2 else '__break')
                self.update(item, **{field: rng.randrange(1, 6)})
            elif action == 2:
                field = ('size' if item['rootID'] in (2, 3, 4) else
                         'ammo_count' if item['rootID'] == 0 else 'max_break_cur')
                self.update(item, **{field: rng.randrange(5, 8)})
            elif action == 3:
                self.call('BagInterface', 'removeItem', views[source], item)
                living.pop(item['id'])
                create()
            else:
                # Duplicate snapshots cannot create a second model/card.
                self.add(views[source], item)
            for index, view in enumerate(views):
                self.drain(view)
                expected = set()
                owned = [i for i, owner in living.values() if owner == index]
                for member in owned:
                    key = (member['typeID'], member['rootID'])
                    if member['rootID'] == 2:
                        key += (member['use_count'], member['max_use_count'])
                    elif member['rootID'] in (0, 1, 5):
                        key += (member['id'],)
                    expected.add(key)
                self.assertEqual(len(view['itemList']), len(expected), (step, index))
                self.assertEqual(len(view['__igItems']), len(owned))
                self.assertEqual(sum(g['count'] for g in view['__igGroups'].values()), len(owned))
                self.assertEqual(sum(g['units'] for g in view['__igGroups'].values()),
                                 sum(item['size'] if item['rootID'] in (2, 3, 4) else 1
                                     for item in owned))
        for view in views:
            self.call('BagInterface', 'kill', view)
        self.assertIsNone(self.global_['__igViews'])


if __name__ == '__main__':
    run_cases(InventoryGroups)
