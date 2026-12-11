"""Run emitted layout wrappers without launching Flash or the game server."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from avm_test import Arr, Function
from inventory_layout_client import patches
from inventory_controls_client import patches as control_patches
from testkit import run_cases
import widescreen as w


class InventoryLayout(unittest.TestCase):
    def setUp(self):
        self.functions = {(path[-1], method): Function(args, body.assemble(), {})
                          for path, method, _, args, body in patches(w.Asm, w.UNDEF)['wraps']}

    def call(self, cls, method, obj, *args):
        return self.functions[cls, method].invoke(obj, args)

    def bag(self, size, mode='icon'):
        cards = [dict(id=i, kind=i % 3, alive=True) for i in range(size)]
        bag = dict(itemList=Arr(cards), sortList=Arr(cards), mode=mode,
                   layouts=0, visits=0, removed=[], visible=[], mask={0, 1, 2})

        def align():
            bag['layouts'] += 1
            bag['visits'] += len(bag['itemList'])
            bag['visible'] = [c['id'] for c in bag['itemList'] if c['kind'] in bag['mask']]
            bag['sortList'] = Arr(c for c in bag['itemList'] if c['kind'] in bag['mask'])

        def remove(card):
            # Native __removeItem order: unlisten/kill, splice, remove clip,
            # align, then dispatch the per-item remove event.
            card['alive'] = False
            bag['itemList'].remove(card)
            bag['align']()
            bag['removed'].append(card['id'])
            if bag.get('onRemoved'):
                bag['onRemoved'](card)

        def clear():
            while bag['itemList']:
                remove(bag['itemList'][0])

        bag.update(__ilAlignOrig=align, __ilRemoveAllOrig=clear, remove=remove,
                   align=lambda: self.call('BagInterface', 'align', bag),
                   removeAllItems=lambda: self.call('BagInterface', 'removeAllItems', bag))
        return bag

    def staff(self, bag, cards, window='EquipInterface'):
        target = dict(id='bag', getItems=lambda: cards)
        owner = dict(window=window, slots=dict(bag=bag))

        def clear(model):
            for card in model['getItems']():
                bag['remove'](card)

        owner['__ilClearBagOrig'] = clear
        return owner, target

    def test_bulk_clear_coalesces_layout_at_different_sizes_and_keeps_each_event(self):
        for size in (0, 1, 10, 100, 1000):
            with self.subTest(size=size):
                bag = self.bag(size)
                cards = list(bag['itemList'])
                bag['removeAllItems']()
                self.assertEqual(bag['layouts'], int(size > 0))
                self.assertEqual(bag['visits'], 0)
                self.assertEqual(bag['removed'], list(range(size)))
                self.assertTrue(all(not c['alive'] for c in cards))
                self.assertEqual(bag['itemList'], [])
                self.assertFalse(bag.get('__ilClearing'))

    def test_staff_partial_clear_keeps_remaining_filtered_icons_and_list_rows(self):
        for window in ('EquipInterface', 'TradeInterface', 'BarterInterface',
                       'BankInterface', 'LootInterface', 'RepairInterface'):
            for mode in ('icon', 'list'):
                with self.subTest(window=window, mode=mode):
                    bag = self.bag(30, mode)
                    bag['mask'] = {1}
                    owner, target = self.staff(bag, list(bag['itemList'][:10]), window)
                    self.call('StaffInterface', 'clearBag', owner, target)
                    self.assertEqual(bag['layouts'], 1)
                    self.assertEqual(bag['visits'], 20)
                    self.assertEqual(bag['visible'], [i for i in range(10, 30) if i % 3 == 1])
                    self.assertEqual(bag['removed'], list(range(10)))
                    self.assertTrue(all(c['alive'] for c in bag['itemList']))

    def test_single_removal_and_later_filter_or_addition_align_immediately(self):
        bag = self.bag(4)
        bag['remove'](bag['itemList'][0])
        self.assertEqual(bag['layouts'], 1)
        bag['removeAllItems']()
        self.assertEqual(bag['layouts'], 2)
        bag['itemList'].append(dict(id=9, kind=1, alive=True))
        bag['align']()
        self.assertEqual(bag['visible'], [9])
        bag['mask'] = {0}
        bag['align']()
        self.assertEqual(bag['visible'], [])
        self.assertEqual(bag['layouts'], 4)

    def test_nested_clear_and_reentrant_other_container_do_not_leak_flags(self):
        bag, other = self.bag(6), self.bag(3)
        owner, target = self.staff(bag, list(bag['itemList'][:2]))
        def nested(card):
            if card['id'] == 0:
                other['removeAllItems']()
                bag['removeAllItems']()
        bag['onRemoved'] = nested
        # Use the remaining original item only once after the nested clear.
        target['getItems'] = lambda: [bag['itemList'][0]]
        self.call('StaffInterface', 'clearBag', owner, target)
        self.assertEqual((bag['layouts'], other['layouts']), (1, 1))
        self.assertEqual(sorted(bag['removed']), list(range(6)))
        self.assertFalse(bag.get('__ilClearing'))
        self.assertFalse(other.get('__ilClearing'))

    def test_native_error_restores_flag_flushes_partial_clear_and_still_propagates(self):
        for method in ('removeAllItems', 'clearBag'):
            with self.subTest(method=method):
                bag = self.bag(4)
                def fail(*args):
                    bag['remove'](bag['itemList'][0])
                    raise RuntimeError('native removal failed')
                if method == 'clearBag':
                    owner, target = self.staff(bag, list(bag['itemList']))
                    owner['__ilClearBagOrig'] = fail
                    action = lambda: self.call('StaffInterface', method, owner, target)
                else:
                    bag['__ilRemoveAllOrig'] = fail
                    action = bag['removeAllItems']
                with self.assertRaisesRegex(RuntimeError, 'native removal failed'):
                    action()
                self.assertFalse(bag.get('__ilClearing'))
                self.assertEqual(bag['layouts'], 1)
                self.assertEqual(bag['visible'], [1, 2, 3])
                bag['remove'](bag['itemList'][0])
                self.assertEqual(bag['layouts'], 2)

    def test_non_bag_slot_keeps_the_native_clear_path_and_result(self):
        owner = dict(slots=dict(primary={}), __ilClearBagOrig=lambda target: target['id'])
        self.assertEqual(self.call('StaffInterface', 'clearBag', owner, dict(id='primary')), 'primary')

    def test_inventory_control_card_cleanup_still_runs_for_every_removed_card(self):
        spec = control_patches(w.Asm, w.UNDEF)
        body = next((args, body) for path, method, _, args, body in spec['wraps']
                    if path[-1] == 'BagInterface' and method == '__removeItem')
        cleanup = Function(body[0], body[1].assemble(), {})
        bag = self.bag(12)
        cards = list(bag['itemList'])
        # Control wrapper operates on native rows; preserve its actual bytecode.
        for card in cards:
            card['item_mc'] = dict(__icBag=bag)
        bag['__icRemoveItemOrig'] = lambda index: bag['remove'](bag['itemList'][index])
        def clear():
            while bag['itemList']:
                cleanup.invoke(bag, [0])
        bag['__ilRemoveAllOrig'] = clear
        bag['removeAllItems']()
        self.assertTrue(all(c['item_mc']['__icBag'] is None for c in cards))
        self.assertEqual(bag['layouts'], 1)
        self.assertEqual(len(bag['removed']), 12)


if __name__ == '__main__':
    run_cases(InventoryLayout)
