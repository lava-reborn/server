"""A/G/P ceiling restoration, rollback/replay protection and client quotes."""
import contextlib
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import test_mortimer_sales as fixtures
import inventory
import items
import gold_trade
import restore_policy
import storage
from testkit import run_cases

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import widescreen
from avm_test import Function
from restore_price_client import patches


class RestorePrice(unittest.TestCase):
    give = fixtures.MortimerSales.give

    def test_p_half_tariff_matches_client_and_actual_afro_charge(self):
        import residence_gear
        client = RestoreClient()
        client.setUp()
        for type_id in (25673, 25676, 10069, 60055, 60058):
            params = items.params_of(type_id)
            factory = params['max_break_abs']
            ceiling = factory * 9 // 10
            expected = math.floor(residence_gear.shop_price(type_id) * .5 *
                                  (factory - ceiling) / factory + .5)
            self.assertEqual(restore_policy.quote(type_id, params, ceiling), ('afro', expected))
            for function in client.methods.values():
                panel = client.panel(0, factory, ceiling, gold_trade.client_fields(type_id)['a_restore_base'])
                function.invoke(panel, [])
                self.assertEqual(float(panel['restoreGoldCost_txt']['text']), expected)
            self.store.set_money(self.cid, 10000000, 10000)
            self.s.char.afro, self.s.char.gold = 10000000, 10000
            row = self.give(type_id)
            self.store.update_item(row['uniq'], brk=ceiling, max_break_cur=ceiling)
            row = self.store.item(row['uniq'])
            self.assertEqual(self.restore(row), [0])
            self.assertEqual(self.store.money(self.cid), (10000000 - expected, 10000))
            self.assertEqual(self.store.item(row['uniq'])['max_break_cur'], factory)
            self.assertEqual(self.store.item(row['uniq'])['brk'], factory)
            self.assertEqual(self.restore(row), [0])
            self.assertEqual(self.store.money(self.cid), (10000000 - expected, 10000))

    def setUp(self):
        fixtures.MortimerSales.setUp(self)
        self.s.room.loc = self.s.loc
        self.s.say = lambda text: self.frames.append(('userMsg', dict(entry=text)))
        self.inv.trade = inventory.TradeSession(1, 123, 36)
        self.store.set_money(self.cid, 12345, 10000)
        self.s.char.gold = 10000

    def repaired(self, type_id=26075):
        row = self.give(type_id)
        factory = items.params_of(type_id)['max_break_abs']
        self.store.update_item(row['uniq'], brk=factory // 2, max_break_cur=factory // 2)
        return self.store.item(row['uniq'])

    def restore(self, row):
        self.frames.clear()
        self.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_RESTORE)
        return [p['res'] for cmd, p in self.frames if cmd == 'cmdAck']

    def test_proportional_prices_and_rounding(self):
        params = dict(g_cost=1000, max_break_abs=200)
        for ceiling, expected in ((200, 0), (150, 250), (100, 500), (50, 750), (0, 1000)):
            self.assertEqual(restore_policy.price(params, ceiling), expected)
        self.assertEqual(restore_policy.price(dict(g_cost=1037, max_break_abs=1500), 750), 519)
        self.assertEqual(restore_policy.price(dict(g_cost=1, max_break_abs=1500), 1499), 1)
        for ceiling in (-1, 201):
            self.assertIsNone(restore_policy.price(params, ceiling))

    def test_gun_and_armour_restore_once_without_changing_ammo_or_modification(self):
        vest = next(t for t, (_, name) in items.catalogue().items()
                    if name == 'armor_Set_M_LVL_8_G_mod00')
        for type_id in (26075, 25804, 26062, vest, 6232):
            with self.subTest(type_id=type_id):
                row = self.repaired(type_id)
                ammo = 3 if row['root'] == items.FIRE_ARM else 0
                self.store.update_item(row['uniq'], ammo_count=ammo)
                row = self.store.item(row['uniq'])
                params = items.params_of(type_id)
                expected = math.floor(params['g_cost'] * .5 + .5)
                before = self.store.money(self.cid)
                self.assertEqual(self.restore(row), [0])
                after = self.store.item(row['uniq'])
                self.assertEqual((after['brk'], after['max_break_cur']),
                                 (params['max_break_abs'], params['max_break_abs']))
                self.assertEqual((after['type_id'], after['ammo_count']), (type_id, ammo))
                self.assertEqual(self.store.money(self.cid), (before[0], before[1] - expected))
                self.assertEqual(self.restore(row), [0])
                self.assertEqual(self.store.money(self.cid), (before[0], before[1] - expected))

    def test_golden_khopesh_restores_with_gold_at_repair_npc_without_reopening_cashout(self):
        type_id = 5269
        params = items.params_of(type_id)
        factory = params['max_break_abs']
        self.assertEqual((params['g_cost'], gold_trade.client_fields(type_id)['g_restore_base']), (800, 800))
        self.assertEqual(gold_trade.client_fields(type_id)['a_restore_base'], 0)
        for ceiling, expected in ((factory // 2, 400), (factory * 9 // 10, 80), (0, 800)):
            with self.subTest(ceiling=ceiling):
                row = self.give(type_id)
                self.store.update_item(row['uniq'], brk=ceiling, max_break_cur=ceiling)
                self.store.set_money(self.cid, 12345, 10000)
                self.s.char.afro, self.s.char.gold = 12345, 10000
                self.assertEqual(restore_policy.quote(type_id, params, ceiling), ('gold', expected))
                self.assertEqual(self.restore(row), [0])
                restored = self.store.item(row['uniq'])
                self.assertEqual((restored['brk'], restored['max_break_cur']), (factory, factory))
                self.assertEqual(self.store.money(self.cid), (12345, 10000 - expected))
                self.assertEqual(self.restore(restored), [0])
                self.assertEqual(self.store.money(self.cid), (12345, 10000 - expected))
                self.assertEqual(gold_trade.sale_unit(type_id, params), 0)
        row = self.give(type_id)
        self.store.update_item(row['uniq'], brk=factory // 2, max_break_cur=factory // 2)
        row = self.store.item(row['uniq'])
        self.store.set_money(self.cid, 10000000, 399)
        self.assertEqual(self.restore(row), [inventory.RES_NO_MONEY])
        self.assertEqual(self.store.item(row['uniq'])['max_break_cur'], factory // 2)
        self.assertEqual(self.store.money(self.cid), (10000000, 399))
        self.store.set_money(self.cid, 12345, 10000)
        with patch.object(self.store, 'update_item', side_effect=RuntimeError('khopesh rollback')):
            self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
        self.assertEqual(self.store.item(row['uniq'])['max_break_cur'], factory // 2)
        self.assertEqual(self.store.money(self.cid), (12345, 10000))

    def test_full_ceiling_does_not_give_free_repair(self):
        row = self.give(26075)
        self.store.update_item(row['uniq'], brk=1)
        row = self.store.item(row['uniq'])
        self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
        self.assertEqual(self.store.item(row['uniq'])['brk'], 1)
        self.assertEqual(self.store.money(self.cid), (12345, 10000))

    def test_one_lost_ceiling_point_requires_repair_without_money_or_buyback_changes(self):
        import eden_shop
        for type_id in (25421, 25422, 25423, 60055, 60058, 6230, 6232, 10069):
            params = items.params_of(type_id)
            factory = params['max_break_abs']
            ceiling = factory - 1
            for current in (0, ceiling // 2, ceiling):
                with self.subTest(type_id=type_id, current=current):
                    self.store.set_money(self.cid, 10**9, 10**7)
                    row = self.give(type_id)
                    self.store.update_item(row['uniq'], brk=current, max_break_cur=ceiling)
                    row = self.store.item(row['uniq'])
                    value = eden_shop.sale_price(row, 1)
                    currency, price = restore_policy.quote(type_id, params, ceiling)
                    purse = self.store.money(self.cid)
                    ledger = list(self.store.ledger(self.cid))
                    self.assertGreater(price, 0)
                    if current != ceiling:
                        self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
                        self.assertEqual(self.store.item(row['uniq']), row)
                        self.assertEqual(self.store.money(self.cid), purse)
                        self.assertEqual(list(self.store.ledger(self.cid)), ledger)
                        self.assertEqual(eden_shop.sale_price(self.store.item(row['uniq']), 1), value)
                        self.assertTrue(any('сначала отремонтируйте' in p.get('entry', '')
                                            for cmd, p in self.frames if cmd == 'userMsg'))
                        continue
                    self.assertEqual(self.restore(row), [0])
                    restored = dict(row, brk=factory, max_break_cur=factory)
                    self.assertEqual(self.store.item(row['uniq']), restored)
                    expected = (purse[0] - price, purse[1]) if currency == 'afro' else (
                        purse[0], purse[1] - price)
                    self.assertEqual(self.store.money(self.cid), expected)
                    self.assertEqual(self.restore(restored), [0])
                    self.assertEqual(self.store.item(row['uniq']), restored)
                    self.assertEqual(self.store.money(self.cid), expected)

    def test_repair_then_restore_factory_condition_survives_another_repair(self):
        for type_id in (25027, 25421, 25422, 25423, 60055, 60058, 6230, 6232, 10069):
            with self.subTest(type_id=type_id):
                self.store.set_money(self.cid, 10**9, 10**7)
                factory = items.params_of(type_id)['max_break_abs']
                row = self.give(type_id)
                self.store.update_item(row['uniq'], brk=factory//3, max_break_cur=factory*9//10)
                row = self.store.item(row['uniq'])
                self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
                self.frames.clear()
                self.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_REPAIR)
                self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'], [0])
                repaired = self.store.item(row['uniq'])
                self.assertEqual(repaired['brk'], repaired['max_break_cur'])
                purse = self.store.money(self.cid)
                currency, price = restore_policy.quote(type_id, items.params_of(type_id), repaired['max_break_cur'])
                self.assertEqual(self.restore(row), [0])
                restored = dict(repaired, brk=factory, max_break_cur=factory)
                self.assertEqual(self.store.item(row['uniq']), restored)
                expected = (purse[0]-price, purse[1]) if currency == 'afro' else (purse[0], purse[1]-price)
                self.assertEqual(self.store.money(self.cid), expected)
                self.frames.clear()
                self.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_REPAIR)
                self.assertEqual(self.store.item(row['uniq']), restored)
                self.assertEqual(self.store.money(self.cid), expected)

    def test_only_exhausted_zero_of_one_bypasses_repair_prerequisite(self):
        for type_id in (25421, 25422, 25423, 60055, 6230, 6232, 10069):
            for current, ceiling in ((0, 0), (0, 1), (0, 2), (1, 2), (-1, 1), (2, 1)):
                with self.subTest(type_id=type_id, current=current, ceiling=ceiling):
                    self.store.set_money(self.cid, 10**9, 10**7)
                    row = self.give(type_id)
                    self.store.update_item(row['uniq'], brk=current, max_break_cur=ceiling)
                    row = self.store.item(row['uniq'])
                    purse = self.store.money(self.cid)
                    allowed = (current, ceiling) in ((0, 0), (0, 1))
                    self.assertEqual(self.restore(row), [0 if allowed else inventory.RES_REFUSED])
                    if allowed:
                        factory = items.params_of(type_id)['max_break_abs']
                        self.assertEqual(self.store.item(row['uniq']), dict(row, brk=factory, max_break_cur=factory))
                        currency, price = restore_policy.quote(type_id, items.params_of(type_id), ceiling)
                        self.assertEqual(self.store.money(self.cid),
                            (purse[0]-price, purse[1]) if currency == 'afro' else (purse[0], purse[1]-price))
                    else:
                        self.assertEqual(self.store.item(row['uniq']), row)
                        self.assertEqual(self.store.money(self.cid), purse)

    def test_afro_standard_and_blueprint_prices_for_players_without_status(self):
        import craft
        modified = next(t for t in items.catalogue() if craft.mod_of(t)
                        and craft.mod_of(t)[0] == 26061)
        armour = next(t for t, (root, name) in items.catalogue().items()
                      if name == 'armor_Set_M_LVL_8_A_mod00')
        for type_id, modifier in ((26061, 2.5), (modified, 5), (armour, 2.5), (6230, 2.5)):
            with self.subTest(type_id=type_id):
                self.store.set_money(self.cid, 1000000, 10000)
                self.s.char.premium = 0
                row = self.repaired(type_id)
                params = dict(items.params_of(type_id), g_cost=1037)
                expected = math.floor(params['cost'] * modifier * .5 + .5)
                with patch.object(items, 'params_of', wraps=items.params_of) as lookup:
                    real = lookup._mock_wraps
                    lookup.side_effect = lambda t: params if t == type_id else real(t)
                    self.assertEqual(self.restore(row), [0])
                after = self.store.item(row['uniq'])
                self.assertEqual((after['brk'], after['max_break_cur']),
                                 (params['max_break_abs'], params['max_break_abs']))
                self.assertEqual(after['type_id'], type_id)
                self.assertEqual(self.store.money(self.cid), (1000000 - expected, 10000))
                self.assertEqual(self.restore(row), [0])
                self.assertEqual(self.store.money(self.cid), (1000000 - expected, 10000))
                self.assertEqual(gold_trade.client_fields(type_id)['g_restore_base'], 0)
                self.assertEqual(gold_trade.client_fields(type_id)['a_restore_base'],
                                 params['cost'] * modifier)

    def test_afro_insufficient_funds_and_rollback_preserve_item_and_gold(self):
        row = self.repaired(26061)
        quote = restore_policy.quote(26061, items.params_of(26061), row['max_break_cur'])
        self.assertEqual(quote, ('afro', 40625))
        self.store.set_money(self.cid, 40624, 10000)
        self.s.char.afro = 999999
        self.assertEqual(self.restore(row), [inventory.RES_NO_MONEY])
        self.assertEqual(self.store.item(row['uniq'])['brk'], row['max_break_cur'])
        self.assertEqual(self.s.char.afro, 40624)
        self.store.set_money(self.cid, 100000, 10000)
        with patch.object(self.store, 'update_item', side_effect=RuntimeError('injected')):
            self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
        self.assertEqual(self.store.money(self.cid), (100000, 10000))
        self.assertEqual(self.store.item(row['uniq'])['max_break_cur'], row['max_break_cur'])

    def test_afro_full_ceiling_and_quest_props_cannot_be_restored(self):
        row = self.give(26061)
        self.store.update_item(row['uniq'], brk=1)
        self.assertEqual(self.restore(self.store.item(row['uniq'])), [inventory.RES_REFUSED])
        for type_id in (25666, 60010):
            self.assertEqual(restore_policy.afro_base_price(type_id, items.params_of(type_id)), 0)
        self.assertEqual(self.store.item(row['uniq'])['brk'], 1)
        self.assertEqual(self.store.money(self.cid), (12345, 10000))

    def test_insufficient_persisted_balance_does_not_change_item(self):
        row = self.repaired()
        self.store.set_money(self.cid, 12345, 518)
        self.s.char.gold = 999999
        self.assertEqual(self.restore(row), [inventory.RES_NO_MONEY])
        self.assertEqual(self.store.item(row['uniq'])['brk'], row['max_break_cur'])
        self.assertEqual(self.store.money(self.cid), (12345, 518))
        self.assertEqual(self.s.char.gold, 518)

    def test_success_uses_persisted_balance_and_records_one_charge(self):
        import server
        self.frames.clear()
        server.Session.cmd_ss_get_si(self.s, dict(type=26075))
        self.assertEqual(self.frames[-1][1]['g_restore_base'], 1037)
        row = self.repaired()
        self.s.char.gold = 0
        self.assertEqual(self.restore(row), [0])
        self.assertEqual(self.s.char.gold, 9481)
        self.assertEqual(self.store.money(self.cid), (12345, 9481))
        paid = self.store.db.execute(
            "SELECT gold FROM money_ledger WHERE char_id=? AND source='repair'", (self.cid,)).fetchall()
        self.assertEqual([r['gold'] for r in paid], [-519])

    def test_item_write_failure_rolls_back_money_and_ledger(self):
        row = self.repaired()
        with patch.object(self.store, 'update_item', side_effect=RuntimeError('injected')):
            self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
        self.assertEqual(self.store.money(self.cid), (12345, 10000))
        self.assertEqual(self.s.char.gold, 10000)
        self.assertEqual(self.store.item(row['uniq'])['max_break_cur'], row['max_break_cur'])
        paid = self.store.db.execute(
            "SELECT gold FROM money_ledger WHERE char_id=? AND source='repair'", (self.cid,)).fetchall()
        self.assertEqual(paid, [])

    def test_bank_item_cannot_be_restored_by_forged_request(self):
        row = self.repaired()
        self.store.update_item(row['uniq'], slot=inventory.BANK)
        self.assertEqual(self.restore(row), [inventory.RES_NOT_FOUND])
        self.assertEqual(self.store.money(self.cid), (12345, 10000))

    def test_uncertain_commit_reloads_balance_before_exit(self):
        row = self.repaired()
        original = storage.atomic

        @contextlib.contextmanager
        def lost_reply(db):
            with original(db):
                yield db
            raise storage.CommitError('committed but reply lost')

        with patch.object(storage, 'atomic', lost_reply):
            self.assertEqual(self.restore(row), [])
        self.assertTrue(self.s.closed)
        self.assertEqual(self.store.money(self.cid), (12345, 9481))
        self.assertEqual(self.s.char.gold, 9481)
        self.assertEqual((self.store.item(row['uniq'])['brk'],
                          self.store.item(row['uniq'])['max_break_cur']), (1500, 1500))


    def test_named_quest_rewards_refuse_max_restore_in_both_tariffs_without_consumption(self):
        for type_id in (2185, 1572):
            with self.subTest(type_id=type_id):
                params = items.params_of(type_id)
                priced = dict(params, cost=42000, g_cost=1000, quest=0, max_break_abs=1750)
                self.assertEqual(restore_policy.base_price(type_id, priced), 0)
                self.assertEqual(restore_policy.afro_base_price(type_id, priced), 0)
                self.assertIsNone(restore_policy.quote(type_id, priced, 875))
                fields = gold_trade.client_fields(type_id)
                self.assertEqual((fields['a_restore_base'], fields['g_restore_base']), (0, 0))
                row = self.give(type_id)
                factory = params.get('max_break_abs') or 1750
                self.store.update_item(row['uniq'], brk=factory // 2, max_break_cur=factory // 2)
                row = self.store.item(row['uniq'])
                purse = self.store.money(self.cid)
                codes = self.restore(row)
                self.assertEqual(len(codes), 1)
                self.assertNotEqual(codes[0], 0)
                self.assertEqual(self.store.item(row['uniq']), row)
                self.assertEqual(self.store.money(self.cid), purse)

    def test_migrated_variants_restore_with_server_quotes_and_atomic_currency_charges(self):
        import accounts
        import weapon_durability_migration as migration
        changes = migration.factory_changes()
        self.store.set_money(self.cid, 10000000, 10000)
        rows = []
        for type_id, (old, _new) in changes.items():
            row = self.give(type_id)
            self.store.update_item(row['uniq'], brk=0, max_break_cur=old // 2,
                                   ammo_count=3, ammo_type=items.params_of(type_id)['comp_array'][0])
            rows.append(self.store.item(row['uniq']))
        self.store.db.commit()
        self.assertTrue(accounts.run_once(self.store.db, migration.MIGRATION, migration.migrate))
        for original in rows:
            type_id = original['type_id']
            with self.subTest(type_id=type_id):
                row = self.store.item(original['uniq'])
                params = items.params_of(type_id)
                self.assertEqual((row['brk'], row['max_break_cur']),
                                 (0, params['max_break_abs'] // 2))
                self.store.update_item(row['uniq'], brk=row['max_break_cur'])
                row = self.store.item(row['uniq'])
                currency, price = restore_policy.quote(type_id, params, row['max_break_cur'])
                self.assertEqual(currency, 'afro' if type_id in (25274, 25296, 25430, 25812) else 'gold')
                purse = self.store.money(self.cid)
                if type_id in (25430, 25431):
                    with patch.object(self.store, 'update_item', side_effect=RuntimeError('injected')):
                        self.assertEqual(self.restore(row), [inventory.RES_REFUSED])
                    self.assertEqual(self.store.money(self.cid), purse)
                    self.assertEqual(self.store.item(row['uniq']), row)
                self.assertEqual(self.restore(row), [0])
                expected = (purse[0] - price, purse[1]) if currency == 'afro' else (
                    purse[0], purse[1] - price)
                self.assertEqual(self.store.money(self.cid), expected)
                self.assertEqual((self.s.char.afro, self.s.char.gold), expected)
                restored = dict(row, brk=params['max_break_abs'], max_break_cur=params['max_break_abs'])
                self.assertEqual(self.store.item(row['uniq']), restored)
                self.assertEqual(self.restore(row), [0])
                self.assertEqual(self.store.money(self.cid), expected)
                self.assertEqual(self.store.item(row['uniq']), restored)
        ledger = self.store.db.execute("SELECT afro,gold FROM money_ledger WHERE char_id=? AND source='repair'",
                                       (self.cid,)).fetchall()
        self.assertEqual(len(ledger), 8)
        inventory_after, purse_after = self.inv.rows(), self.store.money(self.cid)
        self.assertFalse(accounts.run_once(self.store.db, migration.MIGRATION, migration.migrate))
        self.assertEqual(self.inv.rows(), inventory_after)
        self.assertEqual(self.store.money(self.cid), purse_after)


class RestoreClient(unittest.TestCase):
    def setUp(self):
        self.env = dict(_global={}, String=str,
                        Math=dict(max=max, round=lambda x: math.floor(x + .5)),
                        lol=dict(core=dict(GConstatns=dict(gold_restore_price_mod=1))))
        spec = patches(widescreen.Asm, widescreen.UNDEF)
        for name, params, body in spec['globals']:
            self.env['_global'][name] = Function(params, body.assemble(), self.env)
        self.methods = {method: Function(params, body.assemble(), self.env)
                        for _, method, _, params, body in spec['wraps']
                        if method in ('init', 'repairCostCount', 'onDoubleClick', 'drop')}
        self.lifecycle = {method: Function(params, body.assemble(), self.env)
                          for _, method, _, params, body in spec['wraps']
                          if method in ('initObjects', 'itemOut')}
        self.bulk = {method: Function(params, body.assemble(), self.env)
                     for _, method, _, params, body in spec['wraps']
                     if method in ('_repairAllItemByAfro', '_repairAllItemByGold', 'repAllAck',
                                   'countAllRepairAfroCost', 'countAllRepairGoldCost', 'kill')}

    def panel(self, base, factory, ceiling, afro=0, current=None):
        props = dict(__break=ceiling if current is None else current, g_restore_base=base, a_restore_base=afro, max_break_abs=factory, max_break_cur=ceiling)
        return dict(repair_slot=dict(item_mc=dict(item=dict(getProp=lambda key: props.get(key)))),
                    restoreGold_btn=dict(enabled=False), restoreGoldCost_txt=dict(text='old'),
                    repairByAfro_btn=dict(enabled=True), repairByGold_btn=dict(enabled=True),
                    repairAfroCost_txt=dict(text='1'), repairGoldCost_txt=dict(text='.01'),
                    __restoreGoldIcon=dict(_visible=True), __restoreAfroIcon=dict(_visible=False),
                    __restoreInitOrig=lambda: None,
                    __restoreCountOrig=lambda: None, __restoreDoubleClickOrig=lambda: None,
                    __restoreDropOrig=lambda: None)

    def test_emitted_client_price_matches_server_for_each_slot_path(self):
        from gold_commerce_client import patches as commerce_patches
        params, body = next((p, b) for _, name, _, p, b in
                            commerce_patches(widescreen.Asm, widescreen.UNDEF)['wraps']
                            if name == 'initialize')
        target = dict(__gcInitializeOrig=lambda obj: None)
        Function(params, body.assemble(), self.env).invoke(target, [dict(g_restore_base=1037, a_restore_base=81250)])
        self.assertEqual(target['g_restore_base'], 1037)
        self.assertEqual(target['a_restore_base'], 81250)
        for method, function in self.methods.items():
            for base, factory in ((1037, 1500), (300, 1250), (1, 3000)):
                for ceiling in (0, 1, factory // 4, factory // 2, factory - 1, factory):
                    with self.subTest(method=method, base=base, ceiling=ceiling):
                        panel = self.panel(base, factory, ceiling)
                        function.invoke(panel, [])
                        expected = restore_policy.price(dict(g_cost=base, max_break_abs=factory), ceiling)
                        self.assertEqual(panel['restoreGold_btn']['enabled'], ceiling < factory)
                        if ceiling < factory:
                            self.assertEqual(float(panel['restoreGoldCost_txt']['text']), expected / 100)

    def test_afro_quote_and_currency_switch_use_native_icons(self):
        for method, function in self.methods.items():
            for multiplier in (2.5, 5):
                for ceiling in (0, 1, 750, 1499):
                    panel = self.panel(0, 1500, ceiling, 32500 * multiplier)
                    function.invoke(panel, [])
                    expected = restore_policy.price(dict(cost=32500, max_break_abs=1500),
                                                    ceiling, multiplier, currency='afro')
                    self.assertEqual(float(panel['restoreGoldCost_txt']['text']), expected)
                    self.assertTrue(panel['__restoreAfroIcon']['_visible'])
                    self.assertFalse(panel['__restoreGoldIcon']['_visible'])
                    panel['repair_slot']['item_mc']['item'] = None
                    function.invoke(panel, [])
                    self.assertFalse(panel['__restoreAfroIcon']['_visible'])
                    self.assertFalse(panel['restoreGold_btn']['enabled'])

    def test_worn_items_disable_restore_in_every_slot_path_except_exhausted_zero_of_one(self):
        for method, function in self.methods.items():
            for afro in (0, 81250):
                for ceiling in (0, 1, 2, 750, 1499, 1500):
                    for current in sorted({-1, 0, max(0, ceiling-1), ceiling, ceiling+1}):
                        with self.subTest(method=method, afro=afro, ceiling=ceiling, current=current):
                            panel = self.panel(1037 if not afro else 0, 1500, ceiling, afro, current)
                            function.invoke(panel, [])
                            expected = ceiling < 1500 and restore_policy.ready(current, ceiling)
                            self.assertEqual(panel['restoreGold_btn']['enabled'], expected)
                            if not expected:
                                self.assertEqual(panel['restoreGoldCost_txt']['text'], '')

    def test_empty_and_invalid_slot_do_not_enable_restore(self):
        for base, factory, ceiling in ((0, 1500, 750), (1037, 0, 0), (1037, 1500, -1), (1037, 1500, 1501)):
            panel = self.panel(base, factory, ceiling)
            self.methods['repairCostCount'].invoke(panel, [])
            self.assertFalse(panel['restoreGold_btn']['enabled'])
        panel['repair_slot']['item_mc']['item'] = None
        self.methods['repairCostCount'].invoke(panel, [])
        self.assertFalse(panel['restoreGold_btn']['enabled'])

    def test_reopening_repair_lists_repaired_items_without_changing_bulk_repair_candidates(self):
        def item(current, ceiling, base=1037):
            return self.panel(base, 1500, ceiling, current=current)['repair_slot']['item_mc']['item']
        worn, head, hand, bagged, fresh, excluded = (
            item(100, 750), item(750, 750), item(1000, 1000), item(0, 0),
            item(1500, 1500), item(750, 750, 0))
        listed = []
        panel = dict(master=dict(gamer=dict(equipment=dict(
            slots_arr=[dict(item=head), dict(item=fresh), dict(item=excluded), dict(item=None)],
            action_arr=[dict(item=hand)], bag=dict(itemList=[worn, bagged])))),
            bag_mc=dict(addItem=listed.append), __restoreObjectsOrig=lambda: listed.append(worn))
        self.lifecycle['initObjects'].invoke(panel, [])
        self.assertEqual(listed, [worn, head, hand, bagged])
        self.assertEqual(len({id(value) for value in listed}), 4)
        spec = patches(widescreen.Asm, widescreen.UNDEF)
        self.assertTrue(all(path == ('gpui', 'RepairInterface') for path, *_ in spec['wraps']))
        self.assertFalse(any(method == 'getBreakedItems' for _, method, *_ in spec['wraps']))
        # Switching icon/list view keeps the selected item in its repair slot;
        # it must not also acquire a second card in the rebuilt list.
        listed.clear()
        panel['repair_slot'] = dict(item_mc=dict(item=head))
        self.lifecycle['initObjects'].invoke(panel, [])
        self.assertEqual(listed, [worn, hand, bagged])

    def test_failed_selected_repair_is_not_queued_again_on_refresh(self):
        from avm_test import Arr
        selected = self.bulk_item(1)
        other = self.bulk_item(2)
        queue = Arr()
        panel = dict(master=dict(gamer=dict(equipment=dict(
            slots_arr=[], action_arr=[], bag=dict(itemList=[])))),
            repair_slot=dict(item_mc=dict(item=selected)), bag_mc=dict(itemStack=queue),
            __restoreObjectsOrig=lambda: queue.extend([dict(item=selected), dict(item=other)]))
        self.lifecycle['initObjects'].invoke(panel, [])
        self.assertEqual(queue, [dict(item=other)])
        self.assertEqual(panel['bag_mc']['totalStackLength'], 1)

    def test_repair_animation_keeps_restorable_item_selected_then_factory_restore_exits(self):
        for afro in (0, 81250):
            panel = self.panel(1037 if not afro else 0, 1500, 750, afro)
            out = []
            panel['__restoreItemOutOrig'] = lambda: out.append('native animation')
            panel['repairCostCount'] = lambda: self.methods['repairCostCount'].invoke(panel, [])
            self.lifecycle['itemOut'].invoke(panel, [])
            self.assertEqual(out, [])
            self.assertEqual(panel['repair_slot']['_alpha'], 100)
            self.assertTrue(panel['restoreGold_btn']['enabled'])
            self.assertFalse(panel['repairByAfro_btn']['enabled'])
            self.assertFalse(panel['repairByGold_btn']['enabled'])
            self.assertEqual(panel['repairAfroCost_txt']['text'], '')
            # The next explicit restoration's DI makes the item factory fresh.
            panel['repair_slot']['item_mc']['item'] = self.panel(
                1037 if not afro else 0, 1500, 1500, afro)['repair_slot']['item_mc']['item']
            self.lifecycle['itemOut'].invoke(panel, [])
            self.assertEqual(out, ['native animation'])

    def bulk_fixture(self, rows, rejected=()):
        sent, callbacks, refreshes, alerts = [], [], [], []
        def send(message):
            sent.append(message)
            return message[1] not in rejected
        def alert(name):
            alerts.append(name)
            return dict(content={})
        self.env['Math']['floor'] = math.floor
        self.env['lol'].update(
            data=dict(BigUINT=lambda oid: oid, BigUINTCluster=lambda oid: oid),
            server=dict(mess=dict(CSM_SSUpdate=lambda code, oid: (code, oid)),
                        XMLCCallStack=dict(addCall=lambda *args: callbacks.append(args))))
        self.env['lol']['core'].update(
            player=dict(Trade=dict(UPD_REPAIR=3, UPD_REPAIR_GOLD=5)),
            SceneShifter=dict(closeWindow=lambda name: None, openNewWindow=alert))
        panel = dict(master=dict(gamer=dict(equipment=dict(getBreakedItems=lambda: rows))),
                     cost_mod=1, calcGoldCostFromAfroCost=lambda value: value / 100,
                     dropTarget=dict(XMC=dict(Send=send)), bag_mc={}, __restoreKillOrig=lambda: None,
                     repAllAck=self.bulk['repAllAck'], clearObjects=lambda: refreshes.append('clear'),
                     doLater=refreshes.append)
        return panel, sent, callbacks, refreshes, alerts

    def bulk_item(self, oid, current=5, ceiling=10):
        props = dict(__break=current, max_break_cur=ceiling, cost=100)
        return dict(oID=oid, getProp=props.get, getCurQuality=lambda: current / ceiling)

    def test_bulk_repair_waits_for_mixed_replies_and_excludes_exhausted_items(self):
        for method, code in (('_repairAllItemByAfro', 3), ('_repairAllItemByGold', 5)):
            rows = [self.bulk_item(i) for i in (1, 2, 3)] + [self.bulk_item(4, 0, 1)]
            panel, sent, callbacks, refreshes, alerts = self.bulk_fixture(rows)
            self.assertEqual(self.bulk['countAllRepairAfroCost'].invoke(panel, []), 150)
            self.assertEqual(self.bulk['countAllRepairGoldCost'].invoke(panel, []), 1.5)
            event = dict(success=False, target=dict(removeEventListener=lambda *args: None))
            self.bulk[method].invoke(panel, [event])
            self.assertFalse(sent)
            event['success'] = True
            self.bulk[method].invoke(panel, [event])
            self.bulk[method].invoke(panel, [event])
            self.assertEqual(sent, [(code, 3), (code, 2), (code, 1)])
            self.assertEqual(len(callbacks), 3)
            for (cmd, target, handler, batch), res in zip(callbacks, ('16', '0', '0')):
                self.assertEqual(cmd, 'cmdAck')
                self.assertFalse(refreshes or alerts)
                handler.invoke(target, [dict(data=batch, param=dict(res=res))])
            self.assertEqual(refreshes, ['clear', 'initObjects'])
            self.assertEqual(alerts, ['alert'])
            self.assertIsNone(panel['__restoreBatch'])

    def test_bulk_repair_waits_for_both_items_when_only_one_card_is_visible(self):
        selected, visible = self.bulk_item(1), self.bulk_item(2)
        panel, sent, callbacks, refreshes, alerts = self.bulk_fixture([selected, visible])
        panel['repair_slot'] = dict(item_mc=dict(item=selected))
        panel['bag_mc']['itemList'] = [dict(item=visible)]
        panel['__restoreBulkAckOrig'] = lambda event: self.fail('native handler unsubscribes early')
        self.env['_global']['__restoreSendBulk'].invoke(None, [panel, 3])
        self.assertEqual(len(sent), 2)
        self.assertEqual(len(callbacks), 2)
        for _, target, handler, batch in callbacks:
            self.assertFalse(refreshes)
            handler.invoke(target, [dict(data=batch, param=dict(res='0'))])
        self.assertEqual(refreshes, ['clear', 'initObjects', 'repairCostCount'])
        self.assertIsNone(panel['__restoreBatch'])
        self.assertFalse(alerts)

    def test_bulk_repair_counts_only_accepted_sends_and_ignores_retired_panels(self):
        for rejected, close in (((), False), ((1,), False), ((1, 2), False), ((), True)):
            rows = [self.bulk_item(1), self.bulk_item(2)]
            panel, sent, callbacks, refreshes, alerts = self.bulk_fixture(rows, rejected)
            send = self.env['_global']['__restoreSendBulk']
            send.invoke(None, [panel, 3])
            self.assertEqual(len(callbacks), 2 - len(rejected))
            if close:
                self.bulk['kill'].invoke(panel, [])
            for _, target, handler, batch in callbacks:
                handler.invoke(target, [dict(data=batch, param=dict(res='0'))])
            self.assertEqual(refreshes, [] if close else ['clear', 'initObjects'])
            self.assertEqual(alerts, ['alert'] if rejected else [])
            rows.clear()
            send.invoke(None, [panel, 3])
            self.assertEqual(len(sent), 2)


if __name__ == '__main__':
    run_cases(RestorePrice, RestoreClient)
