"""Fresh filtered piece reads conserve owner, escrow and transaction semantics."""
import unittest
import uuid
from types import SimpleNamespace as NS
from unittest.mock import patch

import accounts
import combat
import events
import inventory
import items
import progression
import protocol
import sets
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

    def test_combat_equipment_reads_ignore_large_bank_and_follow_live_changes(self):
        self.unrelated(1500)
        ch = progression.Character.load(self.store, self.cid)
        ch.set_skill(progression.SHOOTING, 17)
        self.s.character = lambda: ch
        self.s.room = None
        self.s.combat = NS(amax_sent=None, ap=0, ap_max=100)
        self.s.push_stats = lambda **kwargs: None
        self.s.push_vitals = lambda: None
        pieces = [self.give(t, slot=slot) for slot, t in zip(
            inventory.SET_SLOTS, sets.SETS[11002]['members'].values())]
        gun = self.give(25026, slot=inventory.PRIMARY)
        actor = NS(character=lambda: ch, sess=self.s)
        original = self.store.items_of
        sizes = []

        def read(*args, **kwargs):
            self.assertIsNotNone(kwargs.get('slots'), 'combat materialized the whole inventory')
            rows = original(*args, **kwargs)
            sizes.append(len(rows))
            return rows

        with patch.object(self.store, 'items_of', side_effect=read):
            self.inv.refresh_gear(push=False)
            self.assertEqual(self.inv.in_slot(inventory.PRIMARY), gun)
            armor = combat.Fighter.armor(actor)
            # A different equipped weapon must be seen on the next read.
            self.store.update_item(gun['uniq'], slot=inventory.BANK)
            self.assertIsNone(self.inv.in_slot(inventory.PRIMARY))
            # Breaking a real worn piece must immediately lower armour and
            # recount the partial set, even after earlier filtered reads.
            self.store.update_item(pieces[0]['uniq'], brk=1)
            with patch.object(inventory.RNG, 'choice', side_effect=lambda rows: rows[0]):
                self.inv.wear_worn()
            self.assertEqual(self.store.item(pieces[0]['uniq'])['brk'], 0)
            self.assertLess(combat.Fighter.armor(actor), armor)
        self.assertTrue(sizes)
        self.assertLessEqual(max(sizes), 6)
        self.assertEqual(len([r for r in self.inv.rows() if r['type_id'] == 24989]), 1500)

    def test_carried_read_skips_bank_ranges_and_keeps_legacy_slots_and_fresh_state(self):
        self.unrelated(2000)
        self.give(slot=-1)
        changing = self.give(slot=inventory.BANK + 1)
        self.give(owner=self.other)
        all_rows = self.inv.rows()
        expected = [r for r in all_rows if r['slot'] != inventory.BANK]
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as reads:
            self.assertEqual(self.inv.carried(), expected)
        self.assertEqual(reads.call_count, 1)
        sql, args = reads.call_args.args
        self.assertIn('UNION ALL', sql)
        # Inspect the SQLite plan explicitly; the functional assertions above
        # and below still exercise whichever backend the suite is running on.
        plan_db = storage.SqliteDB(':memory:')
        try:
            plan_db.raw.executescript(accounts.SCHEMA)
            plan = list(plan_db.execute('EXPLAIN QUERY PLAN ' + sql, args))
        finally:
            plan_db.close()
        ranges = [r['detail'] for r in plan if 'SEARCH items' in r['detail']]
        self.assertEqual(len(ranges), 2)
        self.assertTrue(all('slot<?' in r or 'slot>?' in r for r in ranges), ranges)
        self.store.update_item(changing['uniq'], slot=inventory.BANK)
        self.assertNotIn(changing['uniq'], {r['uniq'] for r in self.inv.carried()})
        for type_id in (None, 6101, 24989, -1):
            for slots in (None, (), (inventory.BAG,), (inventory.BANK,),
                          (inventory.BANK, inventory.BAG, -1)):
                current = self.inv.rows()
                expected = [r for r in current if r['slot'] != inventory.BANK
                            and (type_id is None or r['type_id'] == type_id)
                            and (slots is None or r['slot'] in slots)]
                self.assertEqual(self.store.items_of(self.cid, type_id=type_id,
                                 slots=slots, exclude_slot=inventory.BANK), expected)

    def test_multi_slot_reads_keep_serial_order_for_interleaved_equipment_and_stacks(self):
        first = self.give(slot=inventory.PRIMARY)
        second = self.give(count=7)
        third = self.give(slot=inventory.HEAD)
        fourth = self.give(count=9, slot=inventory.PRIMARY)
        self.unrelated(1000)
        slots = (inventory.BAG, inventory.HEAD, inventory.PRIMARY)
        expected = [r for r in self.inv.rows() if r['slot'] in slots]
        self.assertEqual(self.inv.rows(slots=slots), expected)
        self.assertEqual(self.store.items_of(self.cid, type_id=6101, slots=slots),
                         [first, second, third, fourth])
        self.assertEqual(self.inv.in_slot(inventory.PRIMARY), first)

    def test_bag_count_uses_fresh_bag_rows_and_preserves_escrow_rules(self):
        self.unrelated(1000)
        bag = self.give(count=7)
        held = self.give(count=4, slot=inventory.PRIMARY)
        bank = self.give(count=11, slot=inventory.BANK)
        locked = self.give(count=13)
        self.inv.locked.add(locked['uniq'])
        original = self.store.items_of
        with patch.object(self.store, 'items_of', wraps=original) as reads:
            self.assertEqual(self.inv.bag_pieces()[6101], 7)
            self.assertTrue(all(call.kwargs.get('slots') == (inventory.BAG,)
                                for call in reads.call_args_list))
        self.assertEqual(self.inv.bag_pieces({6101}), {6101: 7})
        self.assertEqual(self.inv.bag_pieces(set()), {})
        self.assertEqual(self.inv.bag_pieces(set(range(1000)) | {6101}), {6101: 7})
        self.store.update_item(bag['uniq'], slot=inventory.BANK)
        self.store.update_item(held['uniq'], slot=inventory.BAG)
        self.assertEqual(self.inv.bag_pieces()[6101], 4)
        self.assertEqual(self.inv.bag_pieces({6101}), {6101: 4})
        self.assertEqual(self.store.item(bank['uniq'])['count'], 11)

    def test_own_equipment_matches_full_read_for_every_mask_and_session(self):
        for slot, kind in zip(inventory.SET_SLOTS, sets.SETS[11002]['members'].values()):
            self.give(kind, slot=slot)
        self.give(25026, slot=inventory.PRIMARY)
        self.give(count=7)
        self.give(228, slot=inventory.BANK)
        self.give(count=3)
        self.give(slot=inventory.BANK)
        loot = self.give(owner=self.other)
        self.s.combat = NS(session_items=lambda: [loot])
        before = self.inv.rows()

        def reply(mask):
            self.frames.clear()
            self.inv.ss_get(dict(target=0, slot=mask))
            self.assertEqual(len(self.frames), 1)
            cmd, params = self.frames[0]
            return protocol.frame(cmd, **params)

        for bank in (None, 42):
            self.inv.bank = bank
            for mask in range(32):
                with self.subTest(mask=mask, bank=bank):
                    with patch.object(self.inv, '_own_equipment_rows', return_value=list(before)):
                        expected = reply(mask)
                    self.assertEqual(reply(mask), expected)
        self.assertEqual(self.inv.rows(), before)

    def test_bag_read_skips_bank_and_tracks_transfers_without_a_cache(self):
        foreign = self.give(owner=self.other)
        row = self.give(count=4)
        with storage.atomic(self.store.db):
            for _ in range(500):
                self.give(slot=inventory.BANK)
        oid = inventory.oid_of(row)
        for slot in (inventory.BAG, inventory.BANK, inventory.BAG):
            self.store.update_item(row['uniq'], slot=slot)
            with patch.object(self.inv, 'normalize_magazines', wraps=self.inv.normalize_magazines) as normalize:
                self.inv.ss_get(dict(slot=11))
            self.assertFalse(any(r['slot'] == inventory.BANK for r in normalize.call_args.args[0]))
            self.assertEqual(oid in self.frames[-1][1]['o_list'], slot == inventory.BAG)
            self.assertNotIn(inventory.oid_of(foreign), self.frames[-1][1]['o_list'])

    def test_hands_only_skips_bag_but_still_normalizes_unlocked_legacy_guns(self):
        held = self.give(25026, slot=inventory.PRIMARY)
        self.give(count=7)
        self.give(slot=inventory.BANK)
        gun = self.give(26185)
        ammo = items.params_of(26185)['comp_array'][0]
        self.store.update_item(gun['uniq'], ammo_count=128, ammo_type=ammo)
        mask = inventory.MASK_HANDS
        rows = self.inv._own_equipment_rows(mask)
        self.assertEqual([r['uniq'] for r in rows], [held['uniq'], gun['uniq']])
        self.inv.locked.add(gun['uniq'])
        self.inv.ss_get(dict(slot=mask))
        self.assertEqual(self.store.item(gun['uniq'])['ammo_count'], 128)
        self.inv.locked.clear()
        for _ in range(2):
            self.inv.ss_get(dict(slot=mask))
            self.assertEqual(self.frames[-1][1]['o_list'], self.inv.equipment_list(self.cid, mask))
        self.assertEqual(self.store.item(gun['uniq'])['ammo_count'], 100)
        self.assertEqual([r['count'] for r in self.inv.rows()
                          if r['type_id'] == ammo and r['slot'] == inventory.BAG], [28])
        self.assertEqual([r['uniq'] for r in self.inv._own_equipment_rows(mask)], [held['uniq']])

    def test_bag_read_conserves_banked_legacy_rounds_exactly_once(self):
        gun = self.give(26185, slot=inventory.BANK)
        ammo = items.params_of(26185)['comp_array'][0]
        self.store.update_item(gun['uniq'], ammo_count=128, ammo_type=ammo)
        for _ in range(2):
            self.inv.ss_get(dict(slot=inventory.MASK_BAG))
            self.assertEqual(self.frames[-1][1]['o_list'], [])
        self.assertEqual(self.store.item(gun['uniq'])['ammo_count'], 100)
        self.assertEqual([r['count'] for r in self.inv.banked(ammo)], [28])

    def test_foreign_equipment_masks_keep_wire_bytes_without_reading_the_bank(self):
        target = 1000000 + self.other
        self.s.char_for_entity = lambda pid: self.other if pid == target else None
        self.s.combat = NS(session_items=lambda: [])
        for slot, kind in zip(inventory.SET_SLOTS, sets.SETS[11002]['members'].values()):
            self.give(kind, slot=slot, owner=self.other)
        self.give(25026, slot=inventory.PRIMARY, owner=self.other)
        self.give(count=7, owner=self.other)
        with storage.atomic(self.store.db):
            for _ in range(1000):
                self.give(24989, slot=inventory.BANK, owner=self.other)
        all_rows = self.store.items_of(self.other)
        for mask in range(32):
            with self.subTest(mask=mask):
                self.frames.clear()
                self.inv.shown.clear()
                self.inv.acked.clear()
                # Retain the old full-read path as a serialization oracle.
                with patch.object(self.inv, 'rows', return_value=all_rows):
                    self.inv.ss_get(dict(target=target, slot=mask))
                expected = [protocol.frame(cmd, **p) for cmd, p in self.frames]
                self.frames.clear()
                self.inv.shown.clear()
                self.inv.acked.clear()
                with patch.object(self.store, 'items_of', wraps=self.store.items_of) as reads:
                    self.inv.ss_get(dict(target=target, slot=mask))
                self.assertEqual([protocol.frame(cmd, **p) for cmd, p in self.frames], expected)
                self.assertTrue(all(call.kwargs.get('slots') is not None
                                    and inventory.BANK not in call.kwargs['slots']
                                    for call in reads.call_args_list))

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

    def test_stale_weapon_swap_rolls_back_first_slot_and_never_announces_success(self):
        first = self.give(inventory.STARTER_PISTOL, slot=inventory.PRIMARY)
        other = self.give(inventory.STARTER_PISTOL, slot=inventory.SECONDARY)
        self.store.update_item(other['uniq'], slot=inventory.BAG)
        before = self.inv.rows()
        changes = []
        self.s.character = lambda: NS(level=20)
        self.s.room = None
        self.s.combat = NS(primary_changed=lambda: changes.append(True))
        move = {'obj': inventory.oid_of(first), 'from': inventory.PRIMARY, 'to': inventory.SECONDARY}
        with patch.object(combat.Fighter, 'refuse_recovery', return_value=False), \
                patch.object(inventory, 'wearable', return_value=True):
            with patch.object(self.inv, 'in_slot', return_value=other):
                self.inv.ss_move(move)
            self.assertEqual(self.inv.rows(), before)
            self.assertEqual(self.frames, [('cmdAck', {'res': inventory.RES_REFUSED})])
            self.assertFalse(changes)
            self.store.update_item(other['uniq'], slot=inventory.SECONDARY)
            self.frames.clear()
            self.inv.ss_move(move)
        self.assertEqual(self.store.item(first['uniq'])['slot'], inventory.SECONDARY)
        self.assertEqual(self.store.item(other['uniq'])['slot'], inventory.PRIMARY)
        self.assertEqual(changes, [True])
        self.assertEqual([cmd for cmd, _ in self.frames], ['cmdAck', 'ss_obj_move'])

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
        self.assertLessEqual(len(materialized), 3)
        self.assertLessEqual(sum(materialized), 10)
        self.assertEqual(self.inv.rows(), before)
        self.assertFalse(self.frames)


if __name__ == '__main__':
    run_cases(InventoryPieceReads)
