"""Short real-database bank transactions: quantities, state, rollback and weight."""
import unittest
import uuid
import logging
logging.disable(logging.CRITICAL)
from types import SimpleNamespace as NS
from unittest.mock import patch

import accounts
import bank_storage
import combat
import inventory
import items
import world
from testkit import run_cases


class BankStacks(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        aid, _ = self.store.register('bank-' + uuid.uuid4().hex[:12], 'test-only')
        self.cid, _ = self.store.create_character(aid, 'Bank' + uuid.uuid4().hex[:10], 0, '1')
        self.frames = []
        self.sess = NS(char_id=self.cid, send=lambda c, **p: self.frames.append((c,p)),
                       say=lambda text: None, character=lambda: NS(max_weight=lambda: 1_000_000))
        self.sess.loc = NS(id=35, width=20, height=20)
        self.sess.on_map, self.sess.live_cell = False, lambda: 0
        self.sess.room = NS(loc=self.sess.loc, npc=lambda eid:
                            (0, 729, world.COMMONER) if eid == 1 else None)
        self.inv = inventory.Inventory(self.sess, self.store)
        self.inv.bank = 1
        self.inv.bank_max = lambda: 1_000_000

    def make(self, count, slot=inventory.BAG, type_id=2258, **state):
        fields = inventory.new_fields(type_id)
        root = fields.pop('root')
        fields.update(slot=slot, count=count, **state)
        return self.store.create_item(self.cid, type_id, root, **fields)

    def move(self, row, n, putting=True):
        return bank_storage.transfer(self.inv, inventory.oid_of(row), n, row['count'], putting)

    def test_bank_filter_hint_is_scoped_deduplicated_and_keeps_native_order(self):
        self.make(1, inventory.BAG, type_id=253)
        self.make(1, inventory.BANK, type_id=228)
        self.make(1, inventory.BANK, type_id=228)
        self.make(7, inventory.BANK, type_id=6096)
        mask = inventory.MASK_BAG | inventory.MASK_SESSION
        expected = self.inv.equipment_list(self.cid, mask)
        with patch.object(self.inv, 'rows', wraps=self.inv.rows) as reads:
            self.inv.ss_get({'slot': mask})
            self.assertEqual(reads.call_count, 1)
        self.assertEqual(self.frames, [('ss_ack', dict(o_list=expected, bank_quests=inventory.Str('228,253')))])
        self.inv.ss_get({'slot': inventory.MASK_BAG})
        self.assertNotIn('bank_quests', self.frames[-1][1])

    def test_repeated_bank_list_reuses_flags_but_reads_current_items(self):
        row = self.make(1, inventory.BANK, type_id=228)
        self.make(1, inventory.BAG, type_id=6096)
        mask = inventory.MASK_BAG | inventory.MASK_SESSION
        inventory._bank_quest_type.cache_clear()
        self.addCleanup(inventory._bank_quest_type.cache_clear)
        with patch.object(items, 'params_of', wraps=items.params_of) as params:
            self.inv.ss_get({'slot': mask})
            self.assertEqual(self.frames[-1][1]['bank_quests'], '228')
            params.reset_mock()
            self.inv.ss_get({'slot': mask})
            self.assertEqual(self.frames[-1], self.frames[-2])
            params.assert_not_called()
        self.store.delete_item(row['uniq'])
        self.inv.ss_get({'slot': mask})
        self.assertNotIn('bank_quests', self.frames[-1][1])
        self.assertNotIn(inventory.oid_of(row), self.frames[-1][1]['o_list'])

    def test_reopen_after_failure_merges_once_and_reads_current_weight(self):
        self.make(3, inventory.BANK)
        self.make(4, inventory.BANK)
        self.make(1, inventory.BANK, type_id=6072, use_count=4)
        with patch.object(self.inv, 'bank_weight', side_effect=RuntimeError('missing data')):
            self.inv.open_bank(dict(target=1))
        self.assertIsNone(self.inv.bank)
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])
        for count in range(1, 13):
            self.make(count, inventory.BANK)
            grams = self.inv.bank_weight()
            self.frames.clear()
            with patch.object(self.inv, 'banked', side_effect=AssertionError('second read')):
                self.inv.open_bank(dict(target=1))
            self.assertEqual(self.frames, [
                ('cmdAck', dict(res=inventory.RES_OK)),
                ('ss_upd', dict(s_status=inventory.BANK_MAX, obj=inventory.BigUInt('%x' % self.inv.bank_max()))),
                ('ss_upd', dict(s_status=inventory.BANK_CUR, obj=inventory.BigUInt('%x' % grams))),
            ])
            self.assertEqual(len(self.inv.banked()), 2)
            self.inv.bank_upd(dict(s_status=inventory.BANK_CLOSE))

    def test_multi_selection_capacity_refuses_only_the_group_that_does_not_fit(self):
        full = [self.make(1, type_id=6072) for _ in range(20)]
        partial = [self.make(1, type_id=6072, use_count=4) for _ in range(13)]
        full_weight = sum(map(inventory.weight_of, full))
        total = self.inv.total_weight()

        def move(rows, putting):
            return bank_storage.transfer(self.inv, inventory.oid_of(rows[0]), len(rows),
                                         len(rows), putting, grouped=True)

        self.inv.bank_max = lambda: total - 1
        move(full, True)
        with self.assertRaises(bank_storage.Refused):
            move(partial, True)
        self.assertEqual(self.inv.bank_weight(), full_weight)
        self.assertEqual([self.store.item(r['uniq']) for r in partial], partial)
        self.inv.bank_max = lambda: total
        move(partial, True)
        self.inv.carry_limit = lambda: total - 1
        move(partial, False)
        with self.assertRaises(bank_storage.Refused):
            move(full, False)
        self.assertEqual(self.inv.bank_weight(), full_weight)
        self.inv.carry_limit = lambda: total
        move(full, False)
        self.assertEqual(self.inv.banked(), [])
        self.assertEqual(self.inv.total_weight(), total)
        self.assertEqual([self.store.item(r['uniq']) for r in full + partial], full + partial)

    def test_holiday_buns_stale_group_then_one_and_all(self):
        buns = [self.make(1, type_id=60132) for _ in range(28)]
        request = dict(obj=inventory.oid_of(buns[0]), bank_count=1, bank_group=1,
                       bank_expected=27, bank_request=1)
        self.inv.bank_put(request)
        self.assertEqual(self.inv.banked(), [])
        self.inv.bank_put(dict(request, bank_expected=28, bank_request=2))
        self.assertEqual(len(self.inv.banked()), 1)
        self.inv.bank_put(dict(request, obj=inventory.oid_of(buns[-1]), bank_count=27, bank_request=3))
        self.assertEqual([r['count'] for r in self.inv.banked()], [28])
        self.inv.bank_get(dict(request, bank_count=28, bank_expected=28, bank_request=4))
        self.assertEqual(self.inv.banked(), [])
        rows = [r for r in self.inv.carried() if r['type_id'] == 60132]
        self.assertEqual(sum(r['count'] for r in rows), 28)
        self.assertTrue(all(r['use_count'] == 1 for r in rows))

    def test_visual_kits_move_by_quantity_both_ways_without_pooling_charges(self):
        full = [self.make(1, type_id=6072) for _ in range(20)]
        partial = self.make(1, type_id=6072, use_count=4)
        weight = self.inv.total_weight()
        request = dict(obj=inventory.oid_of(full[0]), bank_count=7, bank_group=1,
                       bank_expected=20, bank_request=1)
        self.inv.bank_put(request)
        self.inv.bank_put(request)
        self.assertEqual(len(self.inv.banked()), 7)
        self.assertEqual(self.inv.bank_weight(), 7 * 523)
        self.assertEqual(self.inv.total_weight(), weight - 7 * 523)
        self.inv.bank_get(dict(request, bank_count=7, bank_expected=7, bank_request=2))
        self.assertEqual(self.inv.banked(), [])
        self.assertEqual([self.store.item(r['uniq']) for r in full], full)
        self.assertEqual(self.store.item(partial['uniq']), partial)
        self.assertEqual(self.inv.total_weight(), weight)

    def test_visual_quantity_crosses_physical_limits_without_losing_units(self):
        for tid, sizes, take in ((6059, (10, 3), 12), (2258, (100, 8), 105),
                                 (6097, (7, 100, 3), 108), (3470, (1,) * 8, 6)):
            with self.subTest(tid=tid):
                rows = [self.make(n, type_id=tid) for n in sizes]
                weight = self.inv.total_weight()
                result = bank_storage.transfer(self.inv, inventory.oid_of(rows[0]), take,
                                               sum(sizes), True, grouped=True)
                self.assertEqual(result.bank_weight, self.inv.bank_weight())
                self.assertEqual(self.inv.total_weight() + result.bank_weight, weight)
                bank = self.inv.banked(tid)
                self.assertEqual([r['count'] for r in bank], [take])
                self.move(bank[0], take, False)
                self.assertEqual(sum(r['count'] for r in self.inv.carried() if r['type_id'] == tid), sum(sizes))
                self.assertEqual(self.inv.total_weight(), weight)

    def test_visual_stale_locked_overweight_and_write_failure_leave_every_id_untouched(self):
        rows = [self.make(1, type_id=6072) for _ in range(3)]
        def move(expected=3):
            return bank_storage.transfer(self.inv, inventory.oid_of(rows[0]), 3, expected,
                                         True, grouped=True)
        with self.assertRaises(bank_storage.Refused):
            move(4)
        self.inv.locked.add(rows[1]['uniq'])
        with self.assertRaises(bank_storage.Refused):
            move()
        self.inv.locked.clear()
        self.inv.bank_max = lambda: 3 * 523 - 1
        with self.assertRaises(bank_storage.Refused):
            move()
        self.inv.bank_max = lambda: 3 * 523
        real = self.store.update_item
        def fail(uniq, **fields):
            if uniq == rows[-1]['uniq']:
                raise RuntimeError('last kit failed')
            return real(uniq, **fields)
        with patch.object(self.store, 'update_item', fail), self.assertRaises(RuntimeError):
            move()
        self.assertEqual(self.store.items_of(self.cid), rows)

    def test_withdrawal_skips_stack_reserved_for_trade(self):
        reserved = self.make(10)
        self.inv.locked.add(reserved['uniq'])
        self.move(self.make(20, inventory.BANK), 20, False)
        self.assertEqual(self.store.item(reserved['uniq']), reserved)
        self.assertEqual(sorted(r['count'] for r in self.inv.rows(slots=(inventory.BAG,))), [10, 20])

    def test_withdrawal_reports_committed_bag_ids_for_merge_reuse_and_split(self):
        existing = self.make(90)
        source = self.make(150, inventory.BANK)
        self.inv.bank_get(dict(obj=inventory.oid_of(source), bank_count=150,
                               bank_expected=150, bank_request=1))
        rows = self.store.items_of(self.cid)
        self.assertEqual(sorted(r['count'] for r in rows), [40, 100, 100])
        self.assertTrue(all(r['slot'] == inventory.BAG for r in rows))
        delta, = [p for c, p in self.frames if c == 'ss_upd' and p['s_status'] == 7]
        self.assertCountEqual(str(delta['bag_delta']).split(','),
                              [inventory.oid_of(r) + ':' + str(r['count']) for r in rows])
        self.assertEqual(str(delta['bank_delta']), inventory.oid_of(source) + ':0')
        added = [str(p['obj']) for c, p in self.frames if c == 'ss_obj_status']
        self.assertCountEqual(added, [inventory.oid_of(r) for r in rows
                                      if r['uniq'] != existing['uniq']])

    def test_split_medicine_delta_has_committed_doses_and_unit_weight(self):
        source = self.make(10, inventory.BANK, type_id=6059)
        request = dict(obj=inventory.oid_of(source), bank_count=3,
                       bank_expected=10, bank_request=1)
        self.inv.bank_get(request)
        self.inv.bank_get(request)  # Retries must not create another stack.
        taken, = self.inv.carried()
        self.assertNotEqual(taken['uniq'], source['uniq'])
        self.assertEqual((self.store.item(source['uniq'])['count'], taken['count']), (7, 3))
        delta, = [p for c, p in self.frames if c == 'ss_upd' and p['s_status'] == 7]
        self.assertEqual(str(delta['bank_delta']), inventory.oid_of(source) + ':7')
        info = inventory.di_params(taken)
        self.assertEqual(str(delta['bag_delta']),
                         f"{inventory.oid_of(taken)}:3:{info['use_count']}:{info['weight']}")
        self.assertFalse(any(c == 'ss_di_heal' for c, _ in self.frames))

    def test_put_merges_and_get_splits_to_bag_limit_without_loss(self):
        a = self.make(100, inventory.BANK)
        b = self.make(50)
        self.move(b, 50)
        rows = self.store.items_of(self.cid)
        self.assertEqual([(r['slot'],r['count']) for r in rows], [(inventory.BANK,150)])
        self.move(rows[0], 150, False)
        self.assertEqual(sorted(r['count'] for r in self.store.items_of(self.cid)), [50,100])

    def test_transfer_reuses_static_weights_but_next_command_reads_fresh_parameters(self):
        for _ in range(25):
            self.make(1,inventory.BANK)
        incoming = self.make(1)
        original = items.params_of
        with patch.object(items,'params_of',wraps=original) as params:
            result = self.move(incoming,1)
        self.assertLessEqual(params.call_count,3)
        self.assertEqual(result.bank_weight,26*original(2258)['weight'])
        changed = dict(original(2258),weight=10)
        incoming = self.make(1)
        with patch.object(items,'params_of',return_value=changed):
            self.assertEqual(self.move(incoming,1).bank_weight,270)

    def test_cached_weights_match_legacy_for_each_root_stack_and_legacy_root_mismatch(self):
        weights = {}
        for type_id in (2258,6097,7104,6067,25026,10019):
            for root in (items.root_of(type_id),items.HEAL,items.TRASH):
                for count in (1,5,100):
                    row = dict(type_id=type_id,root=root,count=count)
                    self.assertEqual(inventory.weight_of(row,unit_weights=weights),inventory.weight_of(row))

    def test_inventory_weight_passes_keep_slots_and_read_new_units_on_the_next_pass(self):
        self.make(2,inventory.BANK)
        self.make(3,inventory.BANK)
        self.make(7)
        unit=items.params_of(2258)['weight']
        with patch.object(items,'params_of',wraps=items.params_of) as params:
            self.assertEqual(self.inv.bank_weight(),5*unit)
        self.assertEqual(params.call_count,1)
        self.assertEqual(self.inv.total_weight(),7*unit)
        with patch.object(items,'params_of',return_value=dict(weight=10)):
            self.assertEqual(self.inv.bank_weight(),50)
            self.assertEqual(self.inv.total_weight(),70)

    def test_every_timed_buff_consolidates_in_bank_and_returns_as_individual_bag_items(self):
        import effects
        for type_id in effects.definitions():
            if items.root_of(type_id) != items.HEAL:
                continue
            with self.subTest(type_id=type_id):
                self.assertFalse(items.heapable(type_id))
                first = self.make(1, type_id=type_id)
                second = self.make(1, type_id=type_id)
                before_money = self.store.money(self.cid)
                self.move(first, 1)
                self.move(second, 1)
                bank = [row for row in self.store.items_of(self.cid) if row['type_id'] == type_id]
                self.assertEqual([(row['slot'], row['count']) for row in bank], [(inventory.BANK, 2)])
                self.assertEqual(inventory.weight_of(bank[0]), items.params_of(type_id)['weight'] * 2)
                self.move(bank[0], 1, False)
                bank = next(row for row in self.store.items_of(self.cid) if row['type_id'] == type_id and row['slot'] == inventory.BANK)
                self.move(bank, 1, False)
                rows = [row for row in self.store.items_of(self.cid) if row['type_id'] == type_id]
                self.assertEqual([(row['slot'], row['count']) for row in rows], [(inventory.BAG, 1)] * 2)
                self.assertEqual({row['use_count'] for row in rows}, {first['use_count']})
                self.assertEqual(self.store.money(self.cid), before_money)
                for row in rows:
                    self.store.delete_item(row['uniq'])

    def test_buff_withdrawal_rollback_preserves_doses_character_and_request_retry(self):
        row = self.make(4, inventory.BANK, 3561)
        before = self.store.items_of(self.cid)
        character = self.store.character(self.cid)
        create = self.store.create_item
        calls = []
        def fail_second(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('second individual buff write failed')
            return create(*args, **kwargs)
        request = dict(obj=inventory.oid_of(row), bank_count=4, bank_expected=4, bank_request=1)
        with patch.object(self.store, 'create_item', side_effect=fail_second), patch.object(inventory.log, 'exception'):
            self.inv.bank_get(request)
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual(self.store.character(self.cid), character)
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])
        # A rolled-back request has no committed token: the same request may succeed once.
        self.inv.bank_get(request)
        self.inv.bank_get(request)
        self.assertEqual([(r['slot'], r['count']) for r in self.store.items_of(self.cid)], [(inventory.BAG, 1)] * 4)
        self.assertEqual(self.store.character(self.cid), character)

    def test_legacy_withdrawal_cannot_put_a_bank_buff_heap_in_the_bag(self):
        row = self.make(3, inventory.BANK, 3561)
        self.inv.bank_legacy_transfer(dict(obj=inventory.oid_of(row)), False)
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(self.frames[-1], ('cmdAck', dict(res=inventory.RES_REFUSED)))


    def test_buff_payment_and_instances_commit_or_roll_back_together_on_both_databases(self):
        type_id = 3561
        self.store.set_money(self.cid, 12345, 1_000_000)
        ch = NS(afro=12345, gold=1_000_000, max_weight=lambda: 1_000_000)
        self.sess.character = lambda: ch
        self.sess.send_player_info = lambda: None
        self.inv.trade = inventory.TradeSession(1, 1188, 36)
        with patch.object(items, 'stock_for', return_value=[type_id]), \
                patch.object(self.inv, 'current_trade_rates', return_value=dict(pmod=1, smod=.7, rmod=1)):
            for _ in range(2):
                self.inv.buy(dict(obj='0', param=1), inventory.UPD_BUY_GOLD)
                self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'][-1], inventory.RES_OK)
            rows = self.store.items_of(self.cid)
            self.assertEqual([(row['slot'], row['count']) for row in rows], [(inventory.BAG, 1)] * 2)
            self.assertEqual(self.store.money(self.cid), (12345, 1_000_000-2*items.params_of(type_id)['g_cost']))
            before = self.store.money(self.cid)
            create = self.store.create_item
            writes = 0
            def fail_second(*args, **kwargs):
                nonlocal writes
                writes += 1
                if writes == 2:
                    raise RuntimeError('second purchased buff failed')
                return create(*args, **kwargs)
            self.frames.clear()
            with patch.object(self.store, 'create_item', side_effect=fail_second), \
                    patch.object(inventory.log, 'exception'):
                self.inv.buy(dict(obj='0', param=2), inventory.UPD_BUY_GOLD)
            self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])
            self.assertEqual(self.store.money(self.cid), before)
            self.assertEqual(self.store.items_of(self.cid), rows)
            self.assertEqual((ch.afro, ch.gold), before)

    def test_partial_transfer_preserves_remaining_source_and_all_state(self):
        row = self.make(70, use_count=5)
        self.move(row, 20)
        self.assertEqual(self.store.item(row['uniq'])['count'], 50)
        self.assertEqual({r['use_count'] for r in self.store.items_of(self.cid)}, {5})
        self.assertEqual(sum(r['count'] for r in self.store.items_of(self.cid)),70)

    def test_changed_charges_and_equipment_never_consolidate(self):
        self.make(10, inventory.BANK, use_count=1)
        self.make(10, inventory.BANK, use_count=2)
        self.make(1, inventory.BANK, 25562)
        self.make(1, inventory.BANK, 25562)
        bank_storage.consolidate(self.store, self.cid, inventory.BANK)
        self.assertEqual(len(self.store.items_of(self.cid)),4)

    def test_overweight_refuses_both_directions_without_mutations(self):
        row = self.make(20)
        original = self.store.items_of(self.cid)
        self.inv.bank_max = lambda: 0
        with self.assertRaises(bank_storage.Refused):
            self.move(row, 10)
        self.assertEqual(self.store.items_of(self.cid),original)
        self.store.update_item(row['uniq'],slot=inventory.BANK)
        row = self.store.item(row['uniq'])
        self.inv.carry_limit = lambda: 0
        with self.assertRaises(bank_storage.Refused):
            self.move(row, 10, False)
        self.assertEqual(self.store.item(row['uniq']), row)

    def test_failure_after_destination_update_rolls_everything_back(self):
        self.make(20, inventory.BANK)
        row = self.make(20)
        before = self.store.items_of(self.cid)
        with patch.object(self.store, 'delete_item', side_effect=RuntimeError('injected')):
            with self.assertRaises(RuntimeError):
                self.move(row, 20)
        self.assertEqual(self.store.items_of(self.cid),before)

    def test_repeated_and_stale_quantity_requests_cannot_duplicate(self):
        row = self.make(50)
        p = dict(obj=inventory.oid_of(row),bank_count=10,bank_expected=50,bank_request=1)
        self.inv.bank_put(p)
        self.inv.bank_put(p)
        p['bank_request'] = 2
        self.inv.bank_put(p)
        self.assertEqual(sorted((r['slot'],r['count']) for r in self.store.items_of(self.cid)),
                         [(inventory.BAG,40),(inventory.BANK,10)])
        self.assertEqual([p['res'] for c,p in self.frames if c=='cmdAck'], [0,0,inventory.RES_REFUSED])

    def test_reconnect_restarts_bank_tokens_without_replaying_an_old_success(self):
        # A fresh Flash instance restarts its global counter at one, while
        # the disconnected body's Inventory survives the reconnect window.
        for type_id in items.GOLD_INGOTS:
            with self.subTest(type_id=type_id):
                row = self.make(3, type_id=type_id)
                request = dict(obj=inventory.oid_of(row), bank_count=1,
                               bank_expected=3, bank_request=1)
                self.inv.bank_put(request)
                self.assertEqual(self.store.item(row['uniq'])['count'], 2)
                before = self.store.items_of(self.cid)
                self.inv.close()
                self.assertEqual(self.store.items_of(self.cid), before)
                self.inv.bank = 1
                request['bank_expected'] = 2
                self.inv.bank_upd(dict(request, s_status=inventory.BANK_PUT))
                self.assertEqual(self.store.item(row['uniq'])['count'], 1)
                after = self.store.items_of(self.cid)
                # Retries still apply at most once on the new connection.
                self.inv.bank_upd(dict(request, s_status=inventory.BANK_PUT))
                self.assertEqual(self.store.items_of(self.cid), after)
                self.assertEqual(self.frames[-1], ('cmdAck', dict(res=inventory.RES_OK)))
                self.inv.close()
                self.inv.bank = 1

    def test_reconnect_allows_withdrawal_with_reused_token_and_different_signature(self):
        row = self.make(3, type_id=4796)
        request = dict(obj=inventory.oid_of(row), bank_count=3,
                       bank_expected=3, bank_request=1)
        self.inv.bank_put(request)
        self.inv.close()
        self.inv.bank = 1
        self.inv.bank_upd(dict(request, s_status=inventory.BANK_GET))
        self.assertEqual([(r['slot'], r['count']) for r in self.store.items_of(self.cid)],
                         [(inventory.BAG, 3)])
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0, 0])

    def test_reconnect_does_not_mistake_a_new_put_for_an_old_identical_success(self):
        row = self.make(3, type_id=4797)
        request = dict(obj=inventory.oid_of(row), bank_count=3,
                       bank_expected=3, bank_request=1)
        self.inv.bank_put(request)
        self.inv.bank_get(dict(request, bank_request=2))
        self.inv.close()
        self.inv.bank = 1
        self.inv.bank_upd(dict(request, s_status=inventory.BANK_PUT))
        self.assertEqual([(r['slot'], r['count']) for r in self.store.items_of(self.cid)],
                         [(inventory.BANK, 3)])
        before = self.store.items_of(self.cid)
        self.inv.bank_upd(dict(request, s_status=inventory.BANK_PUT))
        self.assertEqual(self.store.items_of(self.cid), before)

    def test_closing_bank_window_keeps_current_connection_replay_protection(self):
        row = self.make(3, type_id=7620)
        request = dict(obj=inventory.oid_of(row), bank_count=1,
                       bank_expected=3, bank_request=1)
        self.inv.bank_put(request)
        self.inv.bank_upd(dict(s_status=inventory.BANK_CLOSE))
        before = self.store.items_of(self.cid)
        self.inv.open_bank(dict(target=1))
        # A window reopen on the same connection must not accept a reused
        # token with a changed quantity snapshot.
        self.inv.bank_upd(dict(request, bank_expected=2, s_status=inventory.BANK_PUT))
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual(self.frames[-1], ('cmdAck', dict(res=inventory.RES_REFUSED)))

    def test_boss_gold_bars_put_get_merge_reopen_and_stale_counts_preserve_total(self):
        for type_id in items.GOLD_INGOTS:
            with self.subTest(type_id=type_id):
                first = self.make(2, type_id=type_id)
                second = self.make(3, type_id=type_id)
                for token, row in enumerate((first, second), 1):
                    self.inv.bank_upd(dict(s_status=inventory.BANK_PUT,
                        obj=inventory.oid_of(row), bank_count=row['count'],
                        bank_expected=row['count'], bank_request=token))
                bank_storage.consolidate(self.store, self.cid, inventory.BANK)
                bank = [r for r in self.store.items_of(self.cid) if r['type_id'] == type_id]
                self.assertEqual([(r['slot'], r['count']) for r in bank], [(inventory.BANK, 5)])
                request = dict(s_status=inventory.BANK_GET, obj=inventory.oid_of(bank[0]),
                               bank_count=3, bank_expected=5, bank_request=3)
                self.inv.bank_upd(request)
                before = self.store.items_of(self.cid)
                self.inv.bank_upd(dict(request, bank_request=4))
                self.assertEqual(self.store.items_of(self.cid), before)
                self.assertEqual(sum(r['count'] for r in before if r['type_id'] == type_id), 5)
                self.assertEqual(sorted((r['slot'], r['count']) for r in before
                                        if r['type_id'] == type_id),
                                 [(inventory.BAG, 3), (inventory.BANK, 2)])
                # Only this scenario's rows and request ids belong to it.
                for row in before:
                    self.store.delete_item(row['uniq'])
                self.inv.close()
                self.inv.bank = 1

    def assert_committed_result(self, before, result):
        after={r['uniq']:r for r in self.store.items_of(self.cid)}
        expected=[(before.get(u),after.get(u)) for u in sorted(before.keys() | after.keys())
                  if before.get(u)!=after.get(u)]
        self.assertEqual(result.changes,expected)
        self.assertEqual(result.bank_weight,
                         sum(inventory.weight_of(r) for r in after.values() if r['slot']==inventory.BANK))

    def test_committed_delta_and_weight_match_actual_rows_through_partial_and_full_moves(self):
        self.make(80, inventory.BANK)
        source=self.make(70)
        for putting,n in ((True,30),(False,15),(True,25),(False,140)):
            rows=self.store.items_of(self.cid)
            slot=inventory.BAG if putting else inventory.BANK
            row=next(r for r in rows if r['slot']==slot)
            n=min(n,row['count'])
            before={r['uniq']:r for r in rows}
            result=self.move(row,n,putting)
            self.assert_committed_result(before,result)
            self.assertEqual(sum(r['count'] for r in self.store.items_of(self.cid)),150)
        gear=self.make(1,type_id=25562)
        before={r['uniq']:r for r in self.store.items_of(self.cid)}
        self.assert_committed_result(before,self.move(gear,1))

    def test_consolidation_error_rolls_back_every_stack(self):
        self.make(10,inventory.BANK)
        self.make(20,inventory.BANK)
        self.make(30,inventory.BANK)
        before=self.store.items_of(self.cid)
        execute=self.store.db.execute
        def fail_delete(sql,args=()):
            result=execute(sql,args)
            if sql.startswith('DELETE FROM items'):
                raise RuntimeError('injected after donor batch delete')
            return result
        with patch.object(self.store.db,'execute',side_effect=fail_delete):
            with self.assertRaises(RuntimeError):
                bank_storage.consolidate(self.store,self.cid,inventory.BANK)
        self.assertEqual(self.store.items_of(self.cid),before)

    def test_large_consolidation_batches_deletes_and_rolls_back_a_later_batch_failure(self):
        for _ in range(402):
            self.make(1,inventory.BANK)
        before=self.store.items_of(self.cid)
        execute=self.store.db.execute
        deletes=[]
        def fail_second_batch(sql,args=()):
            result=execute(sql,args)
            if sql.startswith('DELETE FROM items'):
                deletes.append(1)
                if len(deletes)==2:
                    raise RuntimeError('second donor batch failed after deletion')
            return result
        with patch.object(self.store.db,'execute',side_effect=fail_second_batch):
            with self.assertRaises(RuntimeError):
                bank_storage.consolidate(self.store,self.cid,inventory.BANK)
        self.assertEqual(self.store.items_of(self.cid),before)
        with patch.object(self.store.db,'execute',wraps=execute) as queries:
            bank_storage.consolidate(self.store,self.cid,inventory.BANK)
        self.assertEqual(sum(call.args[0].startswith('DELETE FROM items') for call in queries.call_args_list),3)
        self.assertEqual([(r['uniq'],r['count']) for r in self.store.items_of(self.cid)],[(before[0]['uniq'],402)])

    def test_consolidation_preserves_integer_boundaries_and_row_identity(self):
        first=self.make(bank_storage.MAX_COUNT-5,inventory.BANK)
        self.make(3,inventory.BANK)
        overflow=self.make(10,inventory.BANK)
        self.make(20,inventory.BANK)
        bank_storage.consolidate(self.store,self.cid,inventory.BANK)
        rows=self.store.items_of(self.cid)
        self.assertEqual([(r['uniq'],r['count']) for r in rows],
                         [(first['uniq'],bank_storage.MAX_COUNT-2),(overflow['uniq'],30)])

    def test_bank_never_enters_death_losses_and_100_stack_does_not_increase_loss(self):
        row = self.make(100,inventory.BANK)
        self.assertEqual(combat.death_losses([row]),[])
        two_old = sum(combat.bag_share(dict(row,slot=inventory.BAG,count=50)) for _ in range(2))
        one_new = combat.bag_share(dict(row,slot=inventory.BAG))
        self.assertEqual((two_old,one_new),(34,33))


    def test_scanner_and_intux_variants_remain_distinct_after_reopen_and_round_trip(self):
        import effects
        types = effects.SCANNERS + effects.EXPERIENCE_UP
        for type_id in types:
            self.make(2, inventory.BANK, type_id)
            self.move(self.make(1, type_id=type_id), 1)
        # Reopening is idempotent, including the serials advertised to the client.
        before = self.store.items_of(self.cid)
        for _ in range(3):
            bank_storage.consolidate(self.store, self.cid, inventory.BANK)
            self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual({r['type_id']: r['count'] for r in before}, dict.fromkeys(types, 3))
        for row in before:
            self.move(row, 3, False)
        rows = self.store.items_of(self.cid)
        for type_id in types:
            group = [r for r in rows if r['type_id'] == type_id]
            self.assertEqual([(r['slot'], r['count']) for r in group], [(inventory.BAG, 1)] * 3)
        self.assertEqual(len({r['uniq'] for r in rows}), len(types) * 3)

    def test_bank_buffs_have_no_catalogue_stack_cap_and_preserve_overflow(self):
        import effects
        self.inv.bank_max = lambda: 10**18
        for type_id in effects.SCANNERS + effects.EXPERIENCE_UP:
            with self.subTest(type_id=type_id):
                first = self.make(bank_storage.MAX_COUNT - 1, inventory.BANK, type_id)
                for _ in range(3):
                    self.move(self.make(1, type_id=type_id), 1)
                bank_storage.consolidate(self.store, self.cid, inventory.BANK)
                rows = [r for r in self.store.items_of(self.cid) if r['type_id'] == type_id]
                self.assertEqual([r['count'] for r in rows], [bank_storage.MAX_COUNT, 2])
                self.assertEqual(rows[0]['uniq'], first['uniq'])
                self.assertEqual(sum(r['count'] for r in rows), bank_storage.MAX_COUNT + 2)

    def test_no_buff_state_field_is_lost_or_merged_with_a_different_state(self):
        original = self.make(1, inventory.BANK, 3561)
        for field in bank_storage.STATE:
            row = self.make(1, type_id=3561)
            self.store.update_item(row['uniq'], **{field: row[field] + 1})
            row = self.store.item(row['uniq'])
            self.move(row, 1)
            self.assertEqual(self.store.item(row['uniq']), dict(row, slot=inventory.BANK))
        bank_storage.consolidate(self.store, self.cid, inventory.BANK)
        self.assertEqual(self.store.item(original['uniq']), original)
        self.assertEqual(len(self.store.items_of(self.cid)), len(bank_storage.STATE) + 1)

    def test_buying_every_buff_leaves_bank_untouched_and_charges_exact_delivered_quantity(self):
        import effects
        self.sess.send_player_info = lambda: None
        self.inv.trade = inventory.TradeSession(1, 1188, 36)
        ch = NS(afro=0, gold=0, max_weight=lambda: 1_000_000)
        self.sess.character = lambda: ch
        for type_id in effects.definitions():
            si = items.params_of(type_id)
            if items.root_of(type_id) != items.HEAL or not si:
                continue
            for gold in (False, True):
                if not si.get('g_cost' if gold else 'cost'):
                    continue
                with self.subTest(type_id=type_id, gold=gold):
                    self.store.set_money(self.cid, 100_000_000, 1_000_000)
                    before_money = self.store.money(self.cid)
                    ch.afro, ch.gold = before_money
                    bank = self.make(5, inventory.BANK, type_id)
                    before_ids = {r['uniq'] for r in self.store.items_of(self.cid)}
                    with patch.object(items, 'stock_for', return_value=[type_id]), \
                            patch.object(self.inv, 'current_trade_rates', return_value=dict(pmod=.9, smod=.7, rmod=1)):
                        self.frames.clear()
                        self.inv.buy(dict(obj='0', param=2), inventory.UPD_BUY_GOLD if gold else inventory.UPD_BUY)
                    self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'], [inventory.RES_OK])
                    bought = [r for r in self.store.items_of(self.cid) if r['uniq'] not in before_ids]
                    self.assertEqual([(r['type_id'], r['slot'], r['count']) for r in bought],
                                     [(type_id, inventory.BAG, 1)] * 2)
                    self.assertEqual(self.store.item(bank['uniq']), bank)
                    expected_money = list(before_money)
                    expected_money[int(gold)] -= inventory.buy_price(si, items.HEAL, 2, gold, .9)
                    self.assertEqual(self.store.money(self.cid), tuple(expected_money))
                    self.assertEqual((ch.afro, ch.gold), tuple(expected_money))
                    for row in bought:
                        self.move(row, 1)
                    bank = self.store.item(bank['uniq'])
                    self.assertEqual(bank['count'], 7)
                    self.move(bank, 2, False)
                    rows = [r for r in self.store.items_of(self.cid) if r['type_id'] == type_id]
                    self.assertEqual(sorted((r['slot'], r['count']) for r in rows),
                                     sorted([(inventory.BANK, 5)] + [(inventory.BAG, 1)] * 2))
                    self.assertEqual(self.store.money(self.cid), tuple(expected_money))
                    for row in rows:
                        self.store.delete_item(row['uniq'])

    def test_forged_wrong_slot_locked_and_stale_buff_transfers_change_nothing(self):
        row = self.make(5, inventory.BANK, 3561)
        aid, _ = self.store.register('other-' + uuid.uuid4().hex[:12], 'test-only')
        other, _ = self.store.create_character(aid, 'Other' + uuid.uuid4().hex[:10], 0, '1')
        foreign = self.store.create_item(other, 3561, items.HEAL, slot=inventory.BANK, count=5)
        forged = inventory.oid_of(dict(row, type_id=3789))
        before = self.store.items_of(self.cid)
        for obj, n, expected, putting in ((inventory.oid_of(foreign), 1, 5, False),
                (forged, 1, 5, False), (inventory.oid_of(row), 1, 5, True),
                (inventory.oid_of(row), 1, 4, False), (inventory.oid_of(row), 0, 5, False),
                (inventory.oid_of(row), 6, 5, False)):
            with self.subTest(obj=obj, n=n, expected=expected, putting=putting):
                with self.assertRaises(bank_storage.Refused):
                    bank_storage.transfer(self.inv, obj, n, expected, putting)
                self.assertEqual(self.store.items_of(self.cid), before)
        self.inv.locked.add(row['uniq'])
        with self.assertRaises(bank_storage.Refused):
            self.move(row, 1, False)
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual(self.store.item(foreign['uniq']), foreign)

    def test_same_token_cannot_be_reused_for_another_buff_or_direction(self):
        first = self.make(1, type_id=3561)
        second = self.make(1, type_id=3789)
        request = dict(obj=inventory.oid_of(first), bank_count=1, bank_expected=1, bank_request=1)
        self.inv.bank_put(request)
        before = self.store.items_of(self.cid)
        self.inv.bank_put(dict(request, obj=inventory.oid_of(second)))
        self.inv.bank_get(request)
        self.inv.bank_put(request)
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'],
                         [inventory.RES_OK, inventory.RES_REFUSED, inventory.RES_REFUSED, inventory.RES_OK])

    def test_login_figure_heaps_use_catalogue_cap_and_keep_surviving_ids(self):
        expected = []
        for type_id in sorted(items.TRANSMUTATION_FIGURES):
            first = self.make(60, type_id=type_id)
            self.make(20, type_id=type_id)
            self.make(20, type_id=type_id)
            tail = self.make(1, type_id=type_id)
            expected.extend(((first['uniq'], 100), (tail['uniq'], 1)))
        before_weight = self.inv.total_weight()
        self.inv.normalize_transmutation_figures()
        rows = self.store.items_of(self.cid)
        self.assertEqual([(r['uniq'], r['count']) for r in rows], expected)
        self.assertEqual(self.inv.total_weight(), before_weight)
        self.assertEqual(self.frames, [])
        self.inv.normalize_transmutation_figures()
        self.assertEqual(self.store.items_of(self.cid), rows)
        self.assertEqual(self.frames, [])

    def test_login_figure_heaps_preserve_state_locks_owner_bank_and_legacy_overflow(self):
        type_id = min(items.TRANSMUTATION_FIGURES)
        first = self.make(1, type_id=type_id)
        donor = self.make(2, type_id=type_id)
        for field in bank_storage.STATE:
            self.make(1, type_id=type_id, **{field: 1})
        locked = self.make(4, type_id=type_id)
        self.inv.locked.add(locked['uniq'])
        self.make(101, type_id=type_id)
        self.make(102, type_id=type_id)
        self.make(3, inventory.BANK, type_id)
        self.make(1)
        self.make(1)
        aid, _ = self.store.register('figure-' + uuid.uuid4().hex[:12], 'test-only')
        other, _ = self.store.create_character(aid, 'Figure' + uuid.uuid4().hex[:10], 0, '1')
        foreign = self.store.create_item(other, type_id, items.TRASH, slot=inventory.BAG, count=2)
        before = {r['uniq']: r for r in self.store.items_of(self.cid)}
        expected = dict(before)
        expected[first['uniq']] = dict(first, count=3)
        del expected[donor['uniq']]
        self.inv.normalize_transmutation_figures()
        self.assertEqual({r['uniq']: r for r in self.store.items_of(self.cid)}, expected)
        self.assertEqual(self.store.item(foreign['uniq']), foreign)
        self.assertEqual(self.inv.locked, {locked['uniq']})
        self.assertEqual(self.frames, [])

    def test_login_figure_consolidation_error_rolls_back_every_row(self):
        type_id = min(items.TRANSMUTATION_FIGURES)
        for _ in range(3):
            self.make(1, type_id=type_id)
        before = self.store.items_of(self.cid)
        execute = self.store.db.execute
        def fail_delete(sql,args=()):
            result=execute(sql,args)
            if sql.startswith('DELETE FROM items'):
                raise RuntimeError('figure donor batch delete failed')
            return result
        with patch.object(self.store.db,'execute',side_effect=fail_delete):
            with self.assertRaises(RuntimeError):
                self.inv.normalize_transmutation_figures()
        self.assertEqual(self.store.items_of(self.cid), before)
        self.assertEqual(self.frames, [])

    def test_personal_figure_bank_heaps_withdraw_at_native_bag_limit(self):
        self.inv.bank_max = self.inv.carry_limit = lambda: 10**18
        before_money = self.store.money(self.cid)
        for type_id in sorted(items.TRANSMUTATION_FIGURES):
            first = self.make(60, inventory.BANK, type_id, use_count=3)
            source = self.make(70, type_id=type_id, use_count=3)
            self.move(source, 70)
            merged = self.store.item(first['uniq'])
            self.assertEqual((merged['slot'], merged['count']), (inventory.BANK, 130))
            self.assertIsNone(self.store.item(source['uniq']))
            with self.assertRaises(bank_storage.Refused):
                self.move(source, 70)
            self.move(merged, 130, False)
            rows = [r for r in self.store.items_of(self.cid) if r['type_id'] == type_id]
            self.assertEqual(sorted(r['count'] for r in rows), [30, 100])
            self.assertEqual({r['slot'] for r in rows}, {inventory.BAG})
            self.assertEqual({r['use_count'] for r in rows}, {3})
        self.assertEqual(self.store.money(self.cid), before_money)

    def test_concurrent_withdrawals_of_one_buff_stack_commit_only_once(self):
        from concurrent.futures import ThreadPoolExecutor
        from pathlib import Path
        import tempfile
        import threading
        # Two independent connections to the same database, also on SQLite.
        with tempfile.TemporaryDirectory(prefix='lava-bank-race-') as temporary:
            path = str(Path(temporary) / 'race.sqlite')
            store = accounts.Store(path)
            try:
                aid, _ = store.register('race-' + uuid.uuid4().hex[:12], 'test-only')
                cid, _ = store.create_character(aid, 'Race' + uuid.uuid4().hex[:10], 0, '1')
                row = store.create_item(cid, 3561, items.HEAL, slot=inventory.BANK, count=5, use_count=1)
                money = store.money(cid)
                ready = threading.Barrier(2)
                def withdraw():
                    connection = accounts.Store(path)
                    try:
                        inv = inventory.Inventory(NS(char_id=cid, character=lambda: NS(max_weight=lambda: 1_000_000)), connection)
                        ready.wait(timeout=15)
                        try:
                            bank_storage.transfer(inv, inventory.oid_of(row), 3, 5, False)
                            return True
                        except bank_storage.Refused:
                            return False
                    finally:
                        connection.close()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    futures = [pool.submit(withdraw) for _ in range(2)]
                    self.assertEqual(sorted(f.result(timeout=30) for f in futures), [False, True])
                rows = store.items_of(cid)
                self.assertEqual(sorted((r['slot'], r['count']) for r in rows),
                                 sorted([(inventory.BANK, 2)] + [(inventory.BAG, 1)] * 3))
                self.assertEqual(store.money(cid), money)
            finally:
                store.close()


if __name__ == '__main__':
    run_cases(BankStacks)
