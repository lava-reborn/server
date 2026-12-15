"""Scarce quest weapons: declining repairs and expensive, atomic max restoration."""
import contextlib
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import gold_trade
import inventory
import items
import repair_policy
import restore_policy
import storage
import test_mortimer_sales as fixtures
from protocol import encode, decode
from testkit import run_cases

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import widescreen
from avm_test import execute, Function
from restore_price_client import patches


class RareEquipmentRepair(unittest.TestCase):
    give = fixtures.MortimerSales.give

    def setUp(self):
        fixtures.MortimerSales.setUp(self)
        self.s.room.loc = self.s.loc
        self.inv.trade = inventory.TradeSession(1, 123, 36)
        self.store.set_money(self.cid, 10000000, 10000)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)

    def service(self, row, code):
        self.frames.clear()
        self.inv.repair(dict(obj=inventory.oid_of(row)), code)
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def worn(self, t, top=None, brk=0):
        row = self.give(t)
        if top is None:
            top = items.params_of(t)['max_break_abs']
        self.store.update_item(row['uniq'], brk=brk, max_break_cur=top)
        return self.store.item(row['uniq'])

    def test_all_five_weapons_use_factory_scaled_repair_without_sale_price_changes(self):
        original_costs = {1314: 48500, 1547: 12000, 1569: 12000, 1570: 12000, 1571: 240}
        self.assertEqual(repair_policy.SCARCE_EQUIPMENT, frozenset(original_costs))
        for t, cost in original_costs.items():
            with self.subTest(type=t):
                si = items.params_of(t)
                factory = si['max_break_abs']
                full = 150000 if t == 1547 else 750000
                self.assertEqual((si['cost'], si['g_cost'], si['repair_cost'], si['repair_factory_scale']),
                                 (cost, 0, full * 10 // 3, 1))
                row = self.worn(t)
                before = self.store.money(self.cid)
                self.assertEqual(self.service(row, inventory.UPD_REPAIR), [0])
                after = self.store.item(row['uniq'])
                self.assertEqual((after['brk'], after['max_break_cur']), (factory * 9 // 10,) * 2)
                self.assertEqual(self.store.money(self.cid), (before[0] - full, before[1]))
                self.assertEqual(self.service(after, inventory.UPD_REPAIR), [0])
                self.assertEqual(self.store.money(self.cid), (before[0] - full, before[1]))
                self.store.update_item(row['uniq'], brk=0)
                before = self.store.money(self.cid)
                quote = inventory.repair_prices(si, 0, after['max_break_cur'])[0]
                self.assertLess(quote, full)
                self.assertEqual(self.service(row, inventory.UPD_REPAIR), [0])
                self.assertEqual(self.store.money(self.cid), (before[0] - quote, before[1]))

    def test_undeciphered_emitter_repair_tariff_tracks_actual_lost_durability(self):
        si = items.params_of(1547)
        self.assertEqual(si['max_break_abs'], 10000)
        for top, brk, expected in ((10000, 0, 150000), (10000, 5000, 75000),
                                   (10000, 9000, 14999), (5000, 0, 75000),
                                   (5000, 2500, 37500)):
            with self.subTest(top=top, brk=brk):
                self.assertEqual(inventory.repair_prices(si, brk, top)[0], expected)
        # A lower repair tariff must not cheapen maximum-durability restoration.
        self.assertEqual(restore_policy.quote(1547, si, 5000), ('afro', 750000))

    def test_native_wire_repair_quote_matches_all_weapons_ceiling_and_partial_damage(self):
        for t in repair_policy.SCARCE_EQUIPMENT:
            si = items.params_of(t)
            factory = si['max_break_abs']
            for top in sorted({factory, factory * 9 // 10, factory // 2, 1}):
                for brk in sorted({0, top // 2, max(0, top-1)}):
                    row = self.worn(t, top, brk)
                    _, di = decode(encode(inventory.DI_COMMAND[row['root']], **inventory.di_params(row, self.store)))
                    target = dict(si, **di)
                    target['__repairGetPropOrig'] = lambda key: target.get(key)
                    for rate in (.3, .15, .21):
                        env = dict(this=target, prop='cost', lol=dict(gpui=dict(StaffInterface=dict(ssType='repair')),
                            core=dict(GConstatns=dict(gold_repair_mod=50000))))
                        value = execute(widescreen.fn_repair_cost().assemble(), env)
                        price = math.floor(rate * (1 - brk/top) * value * si['repair_mod'])
                        slot, bulk = inventory.repair_window(si, brk, top, rate)
                        self.assertEqual((slot[0], bulk[0]), (price or 1, price), (t, top, brk, rate))

    def test_native_restore_quote_and_server_tariff_match_without_gold(self):
        env = dict(lol=dict(core=dict(GConstatns=dict(gold_restore_price_mod=1))),
                   _global={}, String=str, Math=dict(max=max, round=lambda n: math.floor(n+.5)))
        for name, params, body in patches(widescreen.Asm, widescreen.UNDEF)['globals']:
            env['_global'][name] = Function(list(params), body.assemble(), env)
        native = env['_global']['__restorePrice']
        for t in repair_policy.SCARCE_EQUIPMENT:
            si = items.params_of(t)
            factory = si['max_break_abs']
            fields = gold_trade.client_fields(t)
            self.assertEqual((fields['g_restore_base'], fields['a_restore_base']), (0, 1500000))
            for top in sorted({factory, factory-1, factory//2, 1, 0}):
                item = dict(si, **fields, max_break_cur=top, __break=top)
                item['getProp'] = lambda key: item.get(key)
                panel = dict(repair_slot=dict(item_mc=dict(item=item)), restoreGold_btn={},
                    restoreGoldCost_txt={}, __restoreGoldIcon={}, __restoreAfroIcon={},
                    repairByAfro_btn={}, repairByGold_btn={},
                    repairAfroCost_txt={}, repairGoldCost_txt={})
                native.invoke(None, [panel])
                expected = restore_policy.quote(t, si, top)
                self.assertEqual(expected[0], 'afro')
                if top == factory:
                    self.assertFalse(panel['restoreGold_btn']['enabled'])
                else:
                    self.assertEqual(float(panel['restoreGoldCost_txt']['text']), expected[1])
                    self.assertTrue(panel['restoreGold_btn']['enabled'])
                    self.assertTrue(panel['__restoreAfroIcon']['_visible'])
                    self.assertFalse(panel['__restoreGoldIcon']['_visible'])

    def test_restore_transaction_replay_and_ammo_preservation_all_types(self):
        for t in repair_policy.SCARCE_EQUIPMENT:
            with self.subTest(type=t):
                si = items.params_of(t)
                factory = si['max_break_abs']
                row = self.worn(t, factory//2, brk=factory//2)
                self.store.update_item(row['uniq'], ammo_count=3, ammo_type=6190, cur_mode=0)
                expected = restore_policy.quote(t, si, factory//2)[1]
                before = self.store.money(self.cid)
                self.assertEqual(self.service(row, inventory.UPD_RESTORE), [0])
                after = self.store.item(row['uniq'])
                self.assertEqual((after['brk'], after['max_break_cur']), (factory, factory))
                self.assertEqual((after['type_id'], after['ammo_count'], after['ammo_type']), (t, 3, 6190))
                self.assertEqual(self.store.money(self.cid), (before[0]-expected, before[1]))
                self.assertEqual(self.service(row, inventory.UPD_RESTORE), [0])
                self.assertEqual(self.store.money(self.cid), (before[0]-expected, before[1]))

    def test_restore_full_loss_and_exhausted_ceiling_cannot_revive_for_free(self):
        for t in repair_policy.SCARCE_EQUIPMENT:
            self.assertEqual(restore_policy.quote(t, items.params_of(t), 0), ('afro', 1500000))
            row = self.worn(t, 1)
            before = self.store.money(self.cid)
            self.assertEqual(self.service(row, inventory.UPD_REPAIR), [inventory.RES_BROKEN])
            self.assertEqual(self.store.money(self.cid), before)
            price = restore_policy.quote(t, items.params_of(t), 1)[1]
            self.assertEqual(self.service(row, inventory.UPD_RESTORE), [0])
            self.assertEqual(self.store.money(self.cid), (before[0]-price, before[1]))
            row = self.worn(t, brk=0)
            before = self.store.money(self.cid)
            self.assertEqual(self.service(row, inventory.UPD_RESTORE), [inventory.RES_REFUSED])
            self.assertEqual(self.store.item(row['uniq'])['brk'], 0)
            self.assertEqual(self.store.money(self.cid), before)

    def test_persisted_funds_bank_foreign_and_locked_items_refuse_without_mutation(self):
        row = self.worn(1547, 5000, brk=5000)
        self.store.set_money(self.cid, 749999, 10000)
        self.s.char.afro = 9999999
        self.assertEqual(self.service(row, inventory.UPD_RESTORE), [inventory.RES_NO_MONEY])
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(self.s.char.afro, 749999)
        self.store.set_money(self.cid, 10000000, 10000)
        account, _ = self.store.register('rare-other-owner', 'test-only')
        other, _ = self.store.create_character(account, 'OtherRepair', 0, '1')
        for field, value in (('slot', inventory.BANK), ('char_id', other)):
            original = self.store.item(row['uniq'])[field]
            self.store.update_item(row['uniq'], **{field:value})
            before = self.store.item(row['uniq'])
            purse = self.store.money(self.cid)
            self.assertNotEqual(self.service(row, inventory.UPD_RESTORE), [0])
            self.assertEqual(self.store.item(row['uniq']), before)
            self.assertEqual(self.store.money(self.cid), purse)
            self.store.update_item(row['uniq'], **{field:original})
        self.inv.locked.add(row['uniq'])
        before = self.store.item(row['uniq'])
        self.assertEqual(self.service(row, inventory.UPD_RESTORE), [inventory.RES_NOT_FOUND])
        self.assertEqual(self.store.item(row['uniq']), before)
        self.assertEqual(self.store.money(self.cid), (10000000, 10000))

    def test_write_and_commit_failures_keep_item_charge_atomic(self):
        row = self.worn(1569, 5000, brk=5000)
        before = self.store.item(row['uniq'])
        purse = self.store.money(self.cid)
        with patch.object(self.store, 'update_item', side_effect=RuntimeError('injected')):
            self.assertEqual(self.service(row, inventory.UPD_RESTORE), [inventory.RES_REFUSED])
        self.assertEqual(self.store.item(row['uniq']), before)
        self.assertEqual(self.store.money(self.cid), purse)
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM money_ledger WHERE source='repair'").fetchone()[0], 0)
        original = storage.atomic
        @contextlib.contextmanager
        def lost_reply(db):
            with original(db):
                yield db
            raise storage.CommitError('committed reply lost')
        with patch.object(storage, 'atomic', lost_reply):
            self.assertEqual(self.service(row, inventory.UPD_RESTORE), [])
        self.assertTrue(self.s.closed)
        self.assertEqual((self.store.item(row['uniq'])['brk'],
                          self.store.item(row['uniq'])['max_break_cur']), (10000, 10000))
        self.assertEqual(self.store.money(self.cid), (purse[0]-750000, purse[1]))

    def test_healer_and_other_excluded_rewards_keep_existing_rules(self):
        healer = items.params_of(1572)
        self.assertEqual((healer['use_count'], healer['min_h_rest'], healer['max_h_rest']), (7000, 500, 500))
        self.assertNotIn('max_break_abs', healer)
        self.assertNotIn('repair_cost', healer)
        for t in (2185, 1572, *range(35836, 35841)):
            params = items.params_of(t)
            self.assertIsNone(restore_policy.quote(t, params, 0))
            fields = gold_trade.client_fields(t)
            self.assertEqual((fields['a_restore_base'], fields['g_restore_base']), (0, 0))


if __name__ == '__main__':
    run_cases(RareEquipmentRepair)
