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
    def setUp(self):
        spec = patches(w.Asm, w.UNDEF)
        self.global_ = {}
        self.timers = {}
        def schedule(callback, delay, *args):
            ident = len(self.timers) + 1
            self.timers[ident] = (callback, args)
            return ident
        env = dict(_global=self.global_, String=lambda value: str(value), Number=float, getTimer=lambda: 0,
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
            bag['layouts'] += 1
            card = dict(item=item, getNextHighestDepth=lambda: 1)
            def label(name, *args):
                card[name] = dict(setNewTextFormat=lambda style: None)
            card['createTextField'] = label
            bag['itemList'].push(dict(item=item, item_mc=card))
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

    def test_equal_kits_load_one_icon_and_show_count_separately_from_uses(self):
        bag = self.bag()
        kits = [self.item(i, use_count=1, max_use_count=10) for i in range(100)]
        for item in kits:
            self.add(bag, item)
        self.assertLessEqual(self.drain(bag), 3)
        self.assertEqual(bag['created'], 1)
        card = bag['itemList'][0]['item_mc']
        self.assertEqual(card['__igCountLabel']['text'], '×100')
        self.assertEqual(card['item']['getProp']('use_count'), 1)
        self.assertEqual(card['item']['getProp']('max_use_count'), 10)
        self.assertEqual({i['props']['size'] for i in kits}, {1})
        self.assertEqual(len({i['id'] for i in kits}), 100)

    def test_differing_uses_durability_ceiling_ammo_modes_and_types_never_mix(self):
        for root, field in ((2, 'use_count'), (2, 'max_use_count'), (2, 'size'),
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

    def test_use_repair_and_reloading_split_only_changed_instance_then_rejoin(self):
        for root, field in ((2, 'use_count'), (1, '__break'), (1, 'max_break_cur'),
                            (0, 'ammo_count'), (0, 'cur_mode'), (5, '__break')):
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
                self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['text'], '×3')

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
        self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['text'], '×3')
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
        self.assertEqual(bag['itemList'][0]['item_mc']['__igCountLabel']['text'], '×100')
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
            root = rng.choice((0, 1, 2, 5))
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
                field = 'use_count' if item['rootID'] == 2 else '__break'
                self.update(item, **{field: rng.randrange(1, 6)})
            elif action == 2:
                field = 'ammo_count' if item['rootID'] == 0 else 'max_break_cur'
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
                        key += (member['use_count'], member['max_use_count'], member['size'])
                    else:
                        key += (member['__break'], member['max_break_cur'])
                        if member['rootID'] == 0:
                            key += (member['ammo_count'], member['ammo_type'], member['cur_mode'])
                    expected.add(key)
                self.assertEqual(len(view['itemList']), len(expected), (step, index))
                self.assertEqual(len(view['__igItems']), len(owned))
                self.assertEqual(sum(g['count'] for g in view['__igGroups'].values()), len(owned))
        for view in views:
            self.call('BagInterface', 'kill', view)
        self.assertIsNone(self.global_['__igViews'])


if __name__ == '__main__':
    run_cases(InventoryGroups)
