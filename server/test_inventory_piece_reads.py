"""Fresh filtered piece reads conserve owner, escrow and transaction semantics."""
import unittest
import uuid
from types import SimpleNamespace as NS
from unittest.mock import patch

import accounts
import events
import inventory
import items
import storage
from testkit import run_cases


class InventoryPieceReads(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        token = uuid.uuid4().hex[:8]
        account, _ = self.store.register('piece-reads-' + token, 'test-only')
        self.cid, _ = self.store.create_character(account, 'Piece' + token, 0, '1')
        self.other, _ = self.store.create_character(account, 'Other' + token, 0, '1')
        self.frames = []
        self.s = NS(char_id=self.cid, send=lambda cmd, **p: self.frames.append((cmd, p)))
        self.inv = inventory.Inventory(self.s, self.store)
        self.s.inv = self.inv

    def give(self, type_id=6101, count=1, slot=inventory.BAG, owner=None):
        fields = inventory.new_fields(type_id)
        root = fields.pop('root')
        fields.update(count=count, slot=slot)
        return self.store.create_item(self.cid if owner is None else owner, type_id, root, **fields)

    def unrelated(self, count):
        with storage.atomic(self.store.db):
            for i in range(count):
                self.give(24989, slot=inventory.BAG if i % 2 else inventory.BANK)

    def test_owner_type_slot_filters_match_full_read_and_keep_oldest_order(self):
        for count in (10, 1000):
            with self.subTest(unrelated=count):
                self.unrelated(count)
                self.give(6101, 3)
                self.give(6101, 5, inventory.BANK)
                self.give(6101, 7, inventory.PRIMARY)
                self.give(6101, 9, owner=self.other)
                all_rows = self.store.items_of(self.cid)
                for type_id in (None, 6101, 24989, -1):
                    for slots in (None, (), (inventory.BAG,), (inventory.BANK,),
                                  (inventory.PRIMARY, inventory.BANK)):
                        expected = [r for r in all_rows
                                    if (type_id is None or r['type_id'] == type_id)
                                    and (slots is None or r['slot'] in slots)]
                        self.assertEqual(self.store.items_of(self.cid, type_id=type_id, slots=slots), expected)
                self.assertEqual(self.inv.banked(), [r for r in all_rows if r['slot'] == inventory.BANK])

    def test_reclaim_conserves_stacks_and_skips_foreign_and_locked_escrow(self):
        first = self.give(count=3)
        offered = self.give(count=8)
        self.inv.locked.add(offered['uniq'])
        second = self.give(count=4)
        worn = self.give(count=5, slot=inventory.PRIMARY)
        bank = self.give(count=7, slot=inventory.BANK)
        foreign = self.give(count=11, owner=self.other)
        self.unrelated(1000)
        before_other = self.store.item(foreign['uniq'])
        self.assertEqual(self.inv.reclaim_pieces(6101, 14), 14)
        for row in (first, second, worn):
            self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(self.store.item(bank['uniq'])['count'], 5)
        self.assertEqual(self.store.item(offered['uniq']), offered)
        self.assertEqual(self.store.item(foreign['uniq']), before_other)
        removed = [p['obj'] for cmd, p in self.frames if cmd == 'ss_obj_status']
        self.assertEqual(removed, [inventory.oid_of(row) for row in (first, second, worn)])
        self.assertEqual(len([r for r in self.inv.rows() if r['type_id'] == 24989]), 1000)

    def test_take_partial_stack_uses_oldest_and_never_touches_bank(self):
        first, second = self.give(count=4), self.give(count=8)
        bank = self.give(count=20, slot=inventory.BANK)
        self.assertEqual(self.inv.take_pieces(6101, 6), 6)
        self.assertIsNone(self.store.item(first['uniq']))
        self.assertEqual(self.store.item(second['uniq'])['count'], 6)
        self.assertEqual(self.store.item(bank['uniq']), bank)
        self.assertEqual([cmd for cmd, _p in self.frames], ['ss_obj_status', 'ss_di_heap'])

    def test_nonheapable_rows_count_as_one_piece(self):
        rows = [self.give(6241, count=9, slot=slot)
                for slot in (inventory.BAG, inventory.PRIMARY, inventory.BANK)]
        self.assertFalse(items.heapable(6241))
        self.assertEqual(self.inv.reclaim_pieces(6241, 10), 3)
        self.assertFalse(any(self.store.item(row['uniq']) for row in rows))

    def test_failed_bank_write_rolls_back_bag_body_and_bank_then_fresh_replay_works(self):
        self.give(count=3)
        self.give(count=4, slot=inventory.PRIMARY)
        bank = self.give(count=5, slot=inventory.BANK)
        before = self.inv.rows()
        original = self.store.update_item
        def fail(uniq, **fields):
            if uniq == bank['uniq']:
                raise RuntimeError('bank update rejected')
            return original(uniq, **fields)
        with self.assertRaises(RuntimeError), patch.object(self.store, 'update_item', side_effect=fail):
            with storage.atomic(self.store.db):
                self.inv.reclaim_pieces(6101, 9)
        self.assertEqual(self.inv.rows(), before)
        with storage.atomic(self.store.db):
            self.assertEqual(self.inv.reclaim_pieces(6101, 9), 9)
        self.assertEqual(self.store.item(bank['uniq'])['count'], 3)

    def test_owner_slot_and_lock_changes_are_seen_after_previous_filtered_read(self):
        row = self.give(count=5)
        self.assertEqual(self.store.items_of(self.cid, type_id=6101, slots=(inventory.BAG,)), [row])
        self.store.update_item(row['uniq'], char_id=self.other)
        self.assertEqual(self.inv.take_pieces(6101, 1), 0)
        self.store.update_item(row['uniq'], char_id=self.cid, slot=inventory.BANK)
        self.assertEqual(self.inv.take_pieces(6101, 1), 0)
        self.assertEqual(self.inv.banked(6101)[0]['uniq'], row['uniq'])
        self.store.update_item(row['uniq'], slot=inventory.BAG)
        self.inv.locked.add(row['uniq'])
        self.assertEqual(self.inv.take_pieces(6101, 1), 0)
        self.inv.locked.clear()
        self.assertEqual(self.inv.take_pieces(6101, 1), 1)
        self.assertEqual(self.store.item(row['uniq'])['count'], 4)

    def test_empty_slots_nonpositive_and_unselected_owner_do_not_consume(self):
        row = self.give(count=5)
        for n in (0, -1):
            self.assertEqual(self.inv.take_pieces(6101, n), 0)
            self.assertEqual(self.inv.reclaim_pieces(6101, n), 0)
        self.assertEqual(self.inv.take_pieces(6101, 5, slots=()), 0)
        self.s.char_id = None
        self.assertEqual(self.inv.take_pieces(6101, 5), 0)
        self.assertEqual(self.inv.banked(), [])
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertFalse(self.frames)

    def test_native_location_reclamation_does_not_materialize_unrelated_thousand_rows(self):
        self.unrelated(1000)
        before = self.inv.rows()
        self.s.loc = NS(id=1444)
        # A normal base arrival has no prison armbands and no kept event loans.
        original = self.store.items_of
        materialized = []
        def read(*args, **kwargs):
            rows = original(*args, **kwargs)
            materialized.append(len(rows))
            return rows
        with patch.object(self.store, 'items_of', side_effect=read):
            self.assertEqual(events.take_back(self.s), 0)
        self.assertLessEqual(sum(materialized), 10)
        self.assertEqual(self.inv.rows(), before)
        self.assertFalse(self.frames)


if __name__ == '__main__':
    run_cases(InventoryPieceReads)
