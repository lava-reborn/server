"""One-time durability corrections preserve state, valuation and ownership."""
import copy
import json
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import accounts
import auction
import craft
import gold_trade
import inventory
import items
import mail
import progression
import restore_policy
import storage
import test_gold_commerce as commerce_fixtures
from training import balance as training_balance
import weapon_durability_migration as migration
from testkit import run_cases


class WeaponDurabilityMigration(unittest.TestCase):
    def setUp(self):
        self.db = storage.SqliteDB(':memory:')
        self.addCleanup(self.db.close)
        self.db.create_schema(accounts.SCHEMA)
        self.changes = migration.factory_changes()

    def give(self, source, brk, ceiling, **changes):
        fields = dict(type_id=source, root=items.FIRE_ARM, char_id=1,
                      slot=inventory.BAG, count=1, brk=brk, max_break_cur=ceiling,
                      ammo_count=7, ammo_type=6092, cur_mode=1, use_count=0)
        fields.update(changes)
        keys = tuple(fields)
        uniq = self.db.insert('INSERT INTO items (' + ','.join(keys) + ') VALUES ('
                              + ','.join('?' for _key in keys) + ')', tuple(fields.values()), returning='uniq')
        return dict(self.db.execute('SELECT * FROM items WHERE uniq=?', (uniq,)).fetchone())

    def mail(self, records):
        return self.db.insert('INSERT INTO mail(to_char,from_char,sent_at,items_json) VALUES(1,2,1,?)',
                              (json.dumps(records),))

    def lot(self, record):
        return self.db.insert('INSERT INTO auction_lots(item_uniq,type_id,root,item_json,seller,'
                              'seller_name,start_bid,hours,created_at,ends_at) VALUES(?,?,?,?,1,?,100,24,1,999)',
                              (record['uniq'], record['type_id'], record['root'], json.dumps(record), 'owner'))

    def run_migration(self):
        self.db.commit()
        return accounts.run_once(self.db, migration.MIGRATION, migration.migrate)

    def snapshot(self):
        return {table: [dict(row) for row in self.db.execute('SELECT * FROM ' + table).fetchall()]
                for table in ('items', 'mail', 'auction_lots', 'char_training_profiles', 'migrations')}

    def test_factories_follow_declarations_and_preserve_base_prices_and_frozen_types(self):
        self.assertEqual(len(self.changes), 8)
        frozen = copy.deepcopy(training_balance.before_release_data())
        for source, (old, new) in self.changes.items():
            base, effect = craft.mod_of(source)
            before, after = items.params_of(base), items.params_of(source)
            with self.subTest(source=source):
                self.assertEqual(old, items.wiki()[source]['max_break_abs'])
                self.assertEqual(effect, 'attrition_x2')
                self.assertEqual(new, before['max_break_abs'] * craft.EFFECTS[effect]['wear'])
                self.assertGreater(new, old)
                for field in ('cost', 'g_cost', 'repair_cost'):
                    self.assertEqual(after.get(field), before.get(field))
                self.assertEqual(training_balance.before_release(source, copy.deepcopy(after))['max_break_abs'], old)
                self.assertEqual(inventory.new_fields(source)['brk'], new)
                self.assertEqual(inventory.new_fields(source)['max_break_cur'], new)
        self.assertEqual(training_balance.before_release_data(), frozen)

    def test_future_corrections_cannot_join_an_already_committed_batch(self):
        path = migration.Path(craft.DATA) / 'weaponcraft_corrections.json'
        document = json.loads(path.read_text(encoding='utf-8'))
        document['items']['999999999'] = dict(from_effect=['max_break_abs'],
                                              durability_migration='future-durability-batch')
        with patch.object(migration.Path, 'read_text', return_value=json.dumps(document)):
            self.assertEqual(migration.factory_changes(), self.changes)
        with patch.object(migration.Path, 'read_text', return_value=json.dumps(dict(items={}))), \
                self.assertRaisesRegex(ValueError, 'Missing versioned'):
            migration.factory_changes()

    def test_scaling_preserves_factory_share_and_quality_without_reviving_broken_items(self):
        for source, (old, new) in self.changes.items():
            for ceiling in (0, 1, 3, 7, old // 3, old - 1, old):
                for brk in sorted({0, ceiling // 3, ceiling // 2, ceiling}):
                    current, top = migration.proportional_state(brk, ceiling, old, new)
                    with self.subTest(source=source, brk=brk, ceiling=ceiling):
                        self.assertLessEqual(current, top)
                        self.assertLessEqual(top, new)
                        self.assertGreaterEqual(current * old, brk * new)
                        self.assertGreaterEqual(top * old, ceiling * new)
                        self.assertLess(current * old - brk * new, old * 2)
                        self.assertLess(top * old - ceiling * new, old)
                        self.assertEqual(current == 0, brk == 0)
                        if ceiling:
                            self.assertGreaterEqual(current * ceiling, brk * top)
                        if brk == ceiling:
                            self.assertEqual(current, top)
                        if ceiling == old:
                            self.assertEqual(top, new)

    def test_buy_resale_repair_and_restore_follow_the_same_prices_after_scaling(self):
        for source, (old, new) in self.changes.items():
            after = items.params_of(source)
            before = dict(after, max_break_abs=old)
            for ceiling in (1, 3, old // 2, old - 1, old):
                for brk in sorted({0, ceiling // 3, ceiling}):
                    current, top = migration.proportional_state(brk, ceiling, old, new)
                    row = dict(root=items.FIRE_ARM, brk=brk, max_break_cur=ceiling)
                    scaled = dict(row, brk=current, max_break_cur=top)
                    with self.subTest(source=source, brk=brk, ceiling=ceiling):
                        self.assertGreaterEqual(gold_trade.sale_quality(scaled, after) + 1e-12,
                                                gold_trade.sale_quality(row, before))
                        old_prices = inventory.repair_prices(before, brk, ceiling)
                        new_prices = inventory.repair_prices(after, current, top)
                        self.assertLessEqual(new_prices[0], old_prices[0])
                        self.assertLessEqual(new_prices[1], old_prices[1])
                        if old_prices[2] is not None:
                            self.assertLessEqual(new_prices[2], old_prices[2])
                        old_quote = restore_policy.quote(source, before, ceiling)
                        new_quote = restore_policy.quote(source, after, top)
                        self.assertIsNotNone(old_quote)
                        self.assertIsNotNone(new_quote)
                        expected_currency = 'afro' if source in (25274, 25296, 25430, 25812) else 'gold'
                        self.assertEqual(old_quote[0], expected_currency)
                        self.assertEqual(new_quote[0], expected_currency)
                        self.assertLessEqual(new_quote[1], old_quote[1])
                        if ceiling == old // 2:
                            half_quotes = {25274: ('afro', 142750), 25275: ('gold', 1266),
                                           25296: ('afro', 168500), 25297: ('gold', 1639),
                                           25430: ('afro', 51750), 25431: ('gold', 250),
                                           25812: ('afro', 168500), 25813: ('gold', 1639)}
                            self.assertEqual(old_quote, half_quotes[source])
                            self.assertEqual(new_quote, old_quote)
                        for gold in (False, True):
                            self.assertEqual(inventory.buy_price(before, items.FIRE_ARM, 1, gold),
                                             inventory.buy_price(after, items.FIRE_ARM, 1, gold))

    def test_all_storage_scales_once_without_changing_other_fields_or_private_profiles(self):
        originals = []
        for index, (source, (old, new)) in enumerate(self.changes.items()):
            for owner, slot in ((1, inventory.BAG), (1, inventory.PRIMARY),
                                (1, inventory.BANK), (0, inventory.BAG)):
                originals.append(self.give(source, old // 3, old * 3 // 4, char_id=owner, slot=slot))
        unaffected = self.give(25656, 10, 100)
        source = next(iter(self.changes))
        old, new = self.changes[source]
        attachment = dict(originals[0], uniq=999, type_id=source, brk=old // 3, max_break_cur=old // 2)
        untouched = dict(attachment, type_id=900000001)
        mail_id = self.mail([attachment, untouched])
        lot_id = self.lot(dict(attachment, uniq=1000))
        profile = json.dumps(dict(gear={str(source): 1}, inventory=[untouched]))
        self.db.execute('INSERT INTO char_training_profiles(char_id,data) VALUES(1,?)', (profile,))
        self.assertTrue(self.run_migration())
        for original in originals:
            expected = dict(original)
            expected['brk'], expected['max_break_cur'] = migration.proportional_state(
                original['brk'], original['max_break_cur'], *self.changes[original['type_id']])
            self.assertEqual(dict(self.db.execute('SELECT * FROM items WHERE uniq=?', (original['uniq'],)).fetchone()), expected)
        self.assertEqual(dict(self.db.execute('SELECT * FROM items WHERE uniq=?', (unaffected['uniq'],)).fetchone()), unaffected)
        received = json.loads(self.db.execute('SELECT items_json FROM mail WHERE id=?', (mail_id,)).fetchone()['items_json'])
        expected = dict(attachment)
        expected['brk'], expected['max_break_cur'] = migration.proportional_state(attachment['brk'], attachment['max_break_cur'], old, new)
        self.assertEqual(received, [expected, untouched])
        lot = json.loads(self.db.execute('SELECT item_json FROM auction_lots WHERE id=?', (lot_id,)).fetchone()['item_json'])
        self.assertEqual(lot, dict(expected, uniq=1000))
        self.assertEqual(self.db.execute('SELECT data FROM char_training_profiles WHERE char_id=1').fetchone()['data'], profile)
        fresh = self.give(source, new, new)
        snapshot = self.snapshot()
        self.assertFalse(self.run_migration())
        self.assertEqual(self.snapshot(), snapshot)
        self.assertEqual(dict(self.db.execute('SELECT * FROM items WHERE uniq=?', (fresh['uniq'],)).fetchone()), fresh)

    def test_bounded_pages_preserve_sparse_and_negative_keys_across_all_storages(self):
        source = next(iter(self.changes))
        old, new = self.changes[source]
        expected = migration.proportional_state(old // 3, old // 2, old, new)
        originals = [self.give(source, old // 3, old // 2) for _ in range(5)]
        sparse = (-7, 11, 101, 990, 10009)
        for row, key in zip(originals, sparse):
            self.db.execute('UPDATE items SET uniq=? WHERE uniq=?', (key, row['uniq']))
            row['uniq'] = key
        letters = [self.mail([row]) for row in originals]
        lots = [self.lot(row) for row in originals]
        for table, ids in (('mail', letters), ('auction_lots', lots)):
            for prior, key in zip(ids, sparse):
                self.db.execute('UPDATE ' + table + ' SET id=? WHERE id=?', (key, prior))
        batches = []
        execute = self.db.executemany
        def bounded(sql, rows):
            self.assertTrue(self.db.raw.in_transaction)
            self.assertLessEqual(len(rows), 2)
            batches.append(len(rows))
            return execute(sql, rows)
        with patch.object(migration, 'BATCH_SIZE', 2), patch.object(self.db, 'executemany', bounded):
            self.assertTrue(self.run_migration())
        self.assertEqual(batches, [2, 2, 1] * 3)
        for row in self.db.execute('SELECT * FROM items ORDER BY uniq').fetchall():
            self.assertEqual((row['brk'], row['max_break_cur']), expected)
        for table, field in (('mail', 'items_json'), ('auction_lots', 'item_json')):
            rows = self.db.execute('SELECT * FROM ' + table + ' ORDER BY id').fetchall()
            self.assertEqual([row['id'] for row in rows], list(sparse))
            for row in rows:
                snapshot = json.loads(row[field])
                snapshot = snapshot[0] if isinstance(snapshot, list) else snapshot
                self.assertEqual((snapshot['brk'], snapshot['max_break_cur']), expected)
                self.assertEqual(snapshot['uniq'], row['id'])
        before = self.snapshot()
        self.assertFalse(self.run_migration())
        self.assertEqual(self.snapshot(), before)

    def test_invalid_late_page_rolls_back_prior_batches_and_marker(self):
        source = next(iter(self.changes))
        old, _new = self.changes[source]
        row = self.give(source, old // 3, old // 2)
        for _ in range(4):
            self.mail([row])
        bad = self.mail([])
        self.db.execute('UPDATE mail SET items_json=? WHERE id=?', ('{broken', bad))
        before = self.snapshot()
        with patch.object(migration, 'BATCH_SIZE', 2), \
                patch.object(self.db, 'executemany', wraps=self.db.executemany) as writes:
            with self.assertRaisesRegex(ValueError, 'mail'):
                self.run_migration()
        self.assertGreaterEqual(writes.call_count, 3)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(accounts.ran(self.db, migration.MIGRATION))

    def test_invalid_affected_state_rolls_back_items_snapshots_and_marker(self):
        source = next(iter(self.changes))
        old, _new = self.changes[source]
        good = self.give(source, old // 3, old)
        self.mail([dict(good, brk=old + 1)])
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'mail'):
            self.run_migration()
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(accounts.ran(self.db, migration.MIGRATION))

    def test_malformed_attachments_abort_without_rewriting_or_committing_marker(self):
        source = next(iter(self.changes))
        old, _new = self.changes[source]
        self.give(source, old // 2, old)
        letter = self.mail([])
        self.db.execute('UPDATE mail SET items_json=? WHERE id=?', ('{broken', letter))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'mail'):
            self.run_migration()
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(accounts.ran(self.db, migration.MIGRATION))

    def test_affected_auction_snapshot_mismatch_rolls_back_earlier_writes(self):
        source = next(iter(self.changes))
        old, _new = self.changes[source]
        good = self.give(source, old // 3, old)
        lot_id = self.lot(dict(good, uniq=999))
        invalid = dict(good, uniq=999, type_id=25656)
        self.db.execute('UPDATE auction_lots SET item_json=? WHERE id=?', (json.dumps(invalid), lot_id))
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'auction_lots'):
            self.run_migration()
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(accounts.ran(self.db, migration.MIGRATION))

    def test_invalid_numbers_and_incompatible_old_factories_are_rejected(self):
        for state in ((-1, 10, 100, 200), (11, 10, 100, 200), (1, 101, 100, 200),
                      (1, 10, 100, 99), (0, 0, 0, 100), (True, 1, 100, 200),
                      (1.0, 10, 100, 200), (1, '10', 100, 200)):
            with self.subTest(state=state), self.assertRaises(ValueError):
                migration.proportional_state(*state)
        source = next(iter(self.changes))
        with self.assertRaises(ValueError):
            migration._scaled(dict(type_id=str(source), brk=1, max_break_cur=1), self.changes, 'mail 1')


class MigratedDurabilityTransactions(unittest.TestCase):
    give = commerce_fixtures.GoldCommerce.give
    sell = commerce_fixtures.GoldCommerce.sell
    quote = commerce_fixtures.GoldCommerce.quote
    confirmed = commerce_fixtures.GoldCommerce.confirmed
    run_migration = WeaponDurabilityMigration.run_migration
    snapshot = WeaponDurabilityMigration.snapshot

    def setUp(self):
        commerce_fixtures.GoldCommerce.setUp(self)
        self.db = self.store.db
        self.changes = migration.factory_changes()
        self.store.set_money(self.cid, 10000000, 10000)

    def legacy_gun(self, source, broken=False):
        old, _new = self.changes[source]
        row = self.give(source)
        self.store.update_item(row['uniq'], brk=0 if broken else old // 4,
                               max_break_cur=old // 2, ammo_count=3,
                               ammo_type=items.params_of(source)['comp_array'][0], cur_mode=0)
        return self.store.item(row['uniq'])

    def house(self, sess=None):
        house = auction.Auction(sess or self.s, self.store, NS(by_pid=lambda pid: None))
        house.at_auctioneer = lambda p: True
        return house

    def claim_once(self, sess, letter, original):
        box = mail.Mail(sess, self.store, NS(by_pid=lambda pid: None))
        before_ids = {row['uniq'] for row in sess.inv.rows()}
        purse = self.store.money(sess.char_id)
        self.frames.clear()
        box.uldml(dict(id=str(letter['id'])))
        self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'], [0])
        received = [row for row in sess.inv.rows() if row['uniq'] not in before_ids]
        self.assertEqual(len(received), 1)
        new = self.changes[original['type_id']][1]
        expected = dict(original, uniq=received[0]['uniq'], char_id=sess.char_id,
                        slot=inventory.BAG, brk=0 if original['brk'] == 0 else new // 4,
                        max_break_cur=new // 2)
        self.assertEqual(mail.snapshot(received[0]), expected)
        self.assertEqual(self.store.mail_letter(letter['id'])['items_json'], '[]')
        inventory_after = sess.inv.rows()
        self.frames.clear()
        box.uldml(dict(id=str(letter['id'])))
        codes = [p['res'] for cmd, p in self.frames if cmd == 'cmdAck']
        self.assertEqual(len(codes), 1)
        self.assertNotEqual(codes[0], 0)
        self.assertEqual(sess.inv.rows(), inventory_after)
        self.assertEqual(self.store.money(sess.char_id), purse)

    def assert_migration_is_spent(self):
        before = self.snapshot()
        self.assertFalse(self.run_migration())
        self.assertEqual(self.snapshot(), before)

    def test_migrated_mail_delivers_worn_and_broken_guns_once_without_resetting_ammunition(self):
        letters = []
        for source in self.changes:
            for broken in (False, True):
                row = self.legacy_gun(source, broken)
                snap = mail.snapshot(row)
                self.store.delete_item(row['uniq'])
                letter = self.store.mail_send(self.cid, 0, mail.LETTER, 'legacy', 'legacy',
                                              0, 0, json.dumps([snap]))
                letters.append((letter, snap))
        self.assertTrue(self.run_migration())
        for letter, snap in letters:
            with self.subTest(source=snap['type_id'], broken=snap['brk'] == 0):
                self.claim_once(self.s, letter, snap)
        self.assert_migration_is_spent()

    def test_migrated_auction_cancellation_returns_every_worn_variant_by_mail_once(self):
        house = self.house()
        originals = []
        for source in self.changes:
            row = self.legacy_gun(source)
            originals.append(mail.snapshot(row))
            self.assertEqual(house._create(dict(obj=inventory.oid_of(row), time=24,
                                                 a_bid=1000, a_buyout=2000))[0], 0)
        self.assertTrue(self.run_migration())
        for snap in originals:
            with self.subTest(source=snap['type_id']):
                request = dict(obj=inventory.oid_of(snap), type=auction.TAKEOFF)
                self.assertEqual(house._op(request)[0], 0)
                self.assertNotEqual(house._op(request)[0], 0)
                letters = [row for row in self.store.mail_inbox(self.cid)
                           if row['items_json'] != '[]']
                self.assertEqual(len(letters), 1)
                self.claim_once(self.s, letters[0], snap)
        self.assert_migration_is_spent()

    def test_migrated_auction_buyout_delivers_to_another_owner_once_and_pays_seller_once(self):
        house = self.house()
        originals = []
        for source in self.changes:
            row = self.legacy_gun(source)
            originals.append(mail.snapshot(row))
            self.assertEqual(house._create(dict(obj=inventory.oid_of(row), time=24,
                                                 a_bid=1000, a_buyout=2000))[0], 0)
        self.assertTrue(self.run_migration())
        aid, _ = self.store.register('durability-buyer', 'test-only')
        bidder, _ = self.store.create_character(aid, 'DurabilityBuyer', 0, '1')
        self.store.set_money(bidder, 1000000, 10000)
        buyer = copy.copy(self.s)
        buyer.char_id, buyer.active = bidder, self.store.character(bidder)
        buyer.char = progression.Character.load(self.store, bidder)
        buyer.inv = inventory.Inventory(buyer, self.store)
        buyer.send_player_info = lambda: self.frames.append(('money', dict(
            afro=buyer.char.afro, gold=buyer.char.gold)))
        buyer_house = self.house(buyer)
        for snap in originals:
            with self.subTest(source=snap['type_id']):
                request = dict(obj=inventory.oid_of(snap), type=auction.BUYOUT)
                purse = self.store.money(bidder)
                self.assertEqual(buyer_house._op(request)[0], 0)
                self.assertEqual(self.store.money(bidder), (purse[0] - 2000, purse[1]))
                self.assertNotEqual(buyer_house._op(request)[0], 0)
                self.assertEqual(self.store.money(bidder), (purse[0] - 2000, purse[1]))
                letters = [row for row in self.store.mail_inbox(bidder)
                           if row['items_json'] != '[]']
                self.assertEqual(len(letters), 1)
                self.claim_once(buyer, letters[0], snap)
        self.assertFalse(any(row['type_id'] in self.changes for row in self.inv.rows()))
        self.assertEqual(sum(row['afro'] for row in self.store.mail_inbox(self.cid)), 16000)
        self.assert_migration_is_spent()

    def test_migrated_a_and_g_guns_still_repair_and_sell_through_real_handlers(self):
        repair_rows, sale_rows = [], []
        for source in (25430, 25431):
            repair_rows.append(self.legacy_gun(source))
            sale_rows.append(self.legacy_gun(source))
        self.assertTrue(self.run_migration())
        for original in repair_rows:
            with self.subTest(action='repair', source=original['type_id']):
                row = self.store.item(original['uniq'])
                params = items.params_of(row['type_id'])
                price = inventory.repair_prices(params, row['brk'], row['max_break_cur'])[0]
                purse = self.store.money(self.cid)
                self.frames.clear()
                self.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_REPAIR)
                self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'], [0])
                self.assertEqual(self.store.money(self.cid), (purse[0] - price, purse[1]))
                repaired = self.store.item(row['uniq'])
                expected = dict(row, brk=params['max_break_abs'] * 45 // 100,
                                max_break_cur=params['max_break_abs'] * 45 // 100)
                self.assertEqual(repaired, expected)
        for original in sale_rows:
            with self.subTest(action='sale', source=original['type_id']):
                row = self.store.item(original['uniq'])
                params = items.params_of(row['type_id'])
                gold = row['type_id'] == 25431
                unit = gold_trade.sale_unit(row['type_id'], params) if gold else (
                    gold_trade.afro_sale_unit(row['type_id'], params))
                expected = int(unit / 4)
                purse = self.store.money(self.cid)
                if gold:
                    request, quote = self.quote(row)
                    self.assertEqual(quote['price'], expected)
                    self.assertEqual(self.confirmed(request, quote), 0)
                    self.assertNotEqual(self.confirmed(request, quote), 0)
                else:
                    self.assertEqual(self.sell(row, 1), 0)
                    self.assertNotEqual(self.sell(row, 1), 0)
                self.assertIsNone(self.store.item(row['uniq']))
                self.assertEqual(self.store.money(self.cid), (purse[0] + expected, purse[1]))
        self.assert_migration_is_spent()


if __name__ == '__main__':
    run_cases(WeaponDurabilityMigration, MigratedDurabilityTransactions)
