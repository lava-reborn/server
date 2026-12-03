"""Prototype's limited resource, declining repair quote and native UI parity."""
import math
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import accounts
import gold_trade
import inventory
import items
import progression
import prototype
import restore_policy
from protocol import encode, decode
from testkit import run_cases

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import widescreen
from avm_test import execute


class PrototypeRepair(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        aid, _ = self.store.register('prototype-repair', 'test-only')
        self.cid, _ = self.store.create_character(aid, 'ProtoRepair', 0, '1')
        self.store.set_money(self.cid, 5000000, 100000)
        self.char = progression.Character.load(self.store, self.cid)
        self.frames = []
        self.s = NS(char_id=self.cid, character=lambda: self.char,
                    send=lambda c, **p: self.frames.append((c, p)),
                    send_player_info=lambda: None, say=lambda *_: None)
        self.inv = inventory.Inventory(self.s, self.store)
        self.inv.trade = inventory.TradeSession(1, 1200)
        self.row = self.inv.create(prototype.WEAPON)

    def repair(self):
        self.frames.clear()
        self.inv.repair(dict(obj=inventory.oid_of(self.row)), inventory.UPD_REPAIR)
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def test_full_repairs_charge_750k_then_decline_with_the_ceiling_and_replay_is_free(self):
        for top, expected, after in ((30, 750000, 27), (27, 675000, 24), (24, 600000, 21)):
            self.store.update_item(self.row['uniq'], brk=0, max_break_cur=top)
            before = self.store.money(self.cid)
            self.assertEqual(self.repair(), [inventory.RES_OK])
            current = self.store.item(self.row['uniq'])
            self.assertEqual((current['brk'], current['max_break_cur']), (after, after))
            self.assertEqual(self.store.money(self.cid), (before[0]-expected, before[1]))
            self.assertEqual(self.char.afro, before[0]-expected)
            paid = self.store.money(self.cid)
            self.assertEqual(self.repair(), [inventory.RES_OK])
            self.assertEqual(self.store.money(self.cid), paid)
        self.assertEqual(items.params_of(prototype.WEAPON)['cost'], 48500)

    def test_partial_repair_and_existing_workshop_discounts(self):
        self.store.update_item(self.row['uniq'], brk=15, max_break_cur=30)
        before = self.store.money(self.cid)
        self.assertEqual(self.repair(), [inventory.RES_OK])
        self.assertEqual(self.store.money(self.cid), (before[0]-375000, before[1]))
        si = items.params_of(prototype.WEAPON)
        self.assertEqual(inventory.repair_prices(si, 0, 30, 0.15)[0], 375000)
        self.assertEqual(inventory.repair_prices(si, 0, 30, 0.21)[0], 525000)

    def test_native_client_quote_matches_server_for_every_remaining_ceiling(self):
        si = items.params_of(prototype.WEAPON)
        for top in range(1, 31):
            for brk in sorted({0, top//2, top-1}):
                self.store.update_item(self.row['uniq'], brk=brk, max_break_cur=top)
                row = self.store.item(self.row['uniq'])
                dynamic = inventory.di_params(row, self.store)
                # The actual encoded/decoded DI, not a higher-precision Python float.
                _, dynamic = decode(encode('ss_di_fire_arm', **dynamic))
                target = dict(si)
                target.update(dynamic)
                target['__repairGetPropOrig'] = lambda key: target.get(key)
                for rate in (0.3, 0.15, 0.21):
                    env = dict(this=target, prop='cost',
                        lol=dict(gpui=dict(StaffInterface=dict(ssType='repair')),
                                 core=dict(GConstatns=dict(gold_repair_mod=50000))))
                    value = execute(widescreen.fn_repair_cost().assemble(), env)
                    client = math.floor(rate * (1-brk/top) * value * si['repair_mod'])
                    slot, bulk = inventory.repair_window(si, brk, top, rate)
                    self.assertEqual((slot[0], bulk[0]), (client or 1, client), (top, brk, rate))
        self.assertEqual(items.params_of(prototype.WEAPON)['repair_cost'], 2500000)

    def test_failed_write_rolls_back_money_durability_and_ledger(self):
        self.store.update_item(self.row['uniq'], brk=0)
        before = self.store.item(self.row['uniq'])
        purse = self.store.money(self.cid)
        with patch.object(self.store, 'update_item', side_effect=RuntimeError('repair failed')):
            self.assertEqual(self.repair(), [inventory.RES_REFUSED])
        self.assertEqual(self.store.item(self.row['uniq']), before)
        self.assertEqual(self.store.money(self.cid), purse)
        self.assertEqual(self.store.db.execute(
            "SELECT COUNT(*) FROM money_ledger WHERE source='repair'").fetchone()[0], 0)

    def test_insufficient_money_and_exhausted_ceiling_cannot_revive_weapon(self):
        self.store.set_money(self.cid, 749999, 0)
        self.store.update_item(self.row['uniq'], brk=0)
        before = self.store.item(self.row['uniq'])
        self.assertEqual(self.repair(), [inventory.RES_NO_MONEY])
        self.assertEqual(self.store.item(self.row['uniq']), before)
        self.store.update_item(self.row['uniq'], brk=0, max_break_cur=1)
        before = self.store.item(self.row['uniq'])
        self.assertEqual(self.repair(), [inventory.RES_BROKEN])
        self.assertEqual(self.store.item(self.row['uniq']), before)

    def test_rare_weapons_use_expensive_afro_restore_and_healer_is_not_breakable(self):
        for t in (prototype.WEAPON, items.EMITTER_KNIFE, 1569, 1570, 1571):
            params = items.params_of(t)
            factory = params['max_break_abs']
            self.assertEqual(restore_policy.quote(t, params, 0), ('afro', 1500000))
            fields = gold_trade.client_fields(t)
            self.assertEqual((fields['a_restore_base'], fields['g_restore_base']), (1500000, 0))
        self.assertIsNone(restore_policy.quote(items.EMITTER_HEALER,
            items.params_of(items.EMITTER_HEALER), 0))


if __name__ == '__main__':
    run_cases(PrototypeRepair)
