"""Registered-trophy DI: byte parity with the retained native fallback, one read.

No protocol snapshots are rewritten: disable only the fast helper to use the
original Inventory.ss_get_di lookup/serialization as the comparison oracle.
Real Store records (SQLite/PostgreSQL) and protocol.frame; no sockets or Flash.
"""
import json
from contextlib import nullcontext
from types import SimpleNamespace as NS
import unittest
import uuid
from unittest.mock import patch

import accounts
import inventory
import items
import progression
import protocol
import rooms
import server
import trophies
from testkit import run_cases


class TrophyDIReads(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        token = uuid.uuid4().hex[:10]
        # A disjoint synthetic serial block within AS2's exact 53-bit range.
        # Characters/accounts are unique too: PostgreSQL shares one database
        # across the sequential cases rather than a new :memory: connection.
        self.next_serial = (uuid.uuid4().int & ((1 << 32) - 1)) << 16
        ids = []
        for n in range(2):
            aid, _ = self.store.register('di-%s-%s' % (n, token), 'local')
            cid, _ = self.store.create_character(aid, 'Reader%s%s' % (n, token), 0, '1')
            ids.append(cid)
        self.owner, self.foreign = ids
        patcher = patch.object(server, 'STORE', self.store)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.s = server.Session(NS(write=lambda _: None, get_extra_info=lambda *_: None,
                                   is_closing=lambda: False), 'in-process')
        self.s.char_id, self.s.active = self.owner, self.store.character(self.owner)
        self.s.char = progression.Character.load(self.store, self.owner)
        self.s.npc_session = trophies.SESSION_TROPHY

    def register_rows(self, n=1, owner=None, start=None):
        owner = self.owner if owner is None else owner
        if start is None:
            start = self.next_serial
            self.next_serial += n
        types = (1492, 1493, 1494, 1495, 1496)
        records = [(start+i, types[i % 5], owner, 'Hunter|;=Ж', 20, 20000+i,
                    'Victim;=Ж '+str(i), 18, 'Clan|;Ж', 1700000000+i,
                    1+i % 7, owner, 1700000001+i) for i in range(n)]
        self.store.db.executemany(
            'INSERT INTO trophies(uniq,type_id,killer_id,killer_name,killer_lvl,'
            'victim_id,victim_name,victim_lvl,victim_clan,killed_at,kills,owner,registered_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)', records)
        self.store.db.commit()
        return [dict(uniq=r[0], type_id=r[1], root=items.TROPHY) for r in records]

    def request(self, requests, *, legacy=False):
        raw, statements = [], []
        self.s.send = lambda cmd, **p: raw.append(protocol.frame(cmd, **p))
        context = patch.object(trophies, 'registered_di', return_value=None) if legacy else nullcontext()
        execute = self.store.db.execute
        def traced(sql, args=()):
            statements.append(sql)
            return execute(sql, args)
        # Count actual Store execute calls on both adapters, never replace
        # their results or use the SQLite-only raw trace API.
        with patch.object(self.store.db, 'execute', side_effect=traced):
            with context:
                for request in requests:
                    self.s.inv.ss_get_di(request)
        return raw, sum(sql.lstrip().upper().startswith('SELECT') for sql in statements)

    def parity(self, requests):
        before, _ = self.request(requests, legacy=True)
        after, reads = self.request(requests)
        self.assertEqual(after, before)
        return after, reads

    def lot(self, row, snapshot=None):
        lot = dict(item_uniq=row['uniq'], type_id=row['type_id'], root=row['root'],
                   item_json=json.dumps(snapshot or row), seller=self.foreign,
                   seller_name='Other', currency=0, start_bid=100, buyout=0,
                   fee=0, hours=24, created_at=100, ends_at=9999999999)
        self.store.db.execute('INSERT INTO auction_lots (%s) VALUES (%s)' % (
            ','.join(lot), ','.join('?' for _ in lot)), tuple(lot.values()))
        self.store.db.commit()

    def test_500_and_5000_registered_entries_keep_identical_wire_with_one_select_each(self):
        for n in (500, 5000):
            with self.subTest(entries=n):
                self.store.db.execute('DELETE FROM trophies WHERE owner=?', (self.owner,))
                rows = self.register_rows(n)
                requests = [dict(obj=inventory.oid_of(row)) for row in rows]
                before, old_reads = self.request(requests, legacy=True)
                after, new_reads = self.request(requests)
                self.assertEqual(after, before)
                self.assertEqual((len(after), old_reads, new_reads), (n, 4*n, n))
                self.assertTrue(all(protocol.decode(frame[:-1])[0] == 'ss_di_trophy' for frame in after))
                self.assertEqual(len(self.store.trophies_of(self.owner)), n)
                self.assertEqual(self.store.items_of(self.owner), [])

    def test_public_show_uses_one_snapshot_and_reads_live_slot_changes(self):
        rows = self.register_rows(500, owner=self.foreign)
        def show():
            return trophies.show_of(self.store, self.foreign)

        empty = inventory.EMPTY
        self.assertEqual(show(), [empty] * trophies.START_PLACES)
        self.store.show_trophy(self.foreign, 1, rows[0]['uniq'])
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as read:
            self.assertEqual(str(show()[1]), inventory.oid_of(rows[0]))
            self.assertEqual(read.call_count, 1)
        self.store.db.execute('UPDATE characters SET trophy_places=? WHERE id=?',
                              (9, self.foreign))
        self.store.db.commit()
        self.store.show_trophy(self.foreign, 11, rows[0]['uniq'])
        current = show()
        self.assertEqual(len(current), trophies.MAX_PLACES)
        self.assertEqual(current[1], empty)
        self.assertEqual(str(current[11]), inventory.oid_of(rows[0]))
        self.store.show_trophy(self.foreign, 11, None)
        self.assertEqual(show(), [empty] * trophies.MAX_PLACES)
        self.assertEqual(trophies.show_of(self.store, -1), [])

    def test_foreign_public_and_direct_di_keep_identical_metadata_without_open_collection(self):
        row = self.register_rows(owner=self.foreign)[0]
        self.store.show_trophy(self.foreign, 0, row['uniq'])
        self.s.npc_session = None
        output = []
        self.s.send = lambda cmd, **p: output.append((cmd, p))
        self.s.trophies.ss_get(dict(slot=32, target=rooms.player_id(self.foreign)))
        self.assertEqual(str(output[0][1]['o_list'][0]), inventory.oid_of(row))
        frames, reads = self.parity([dict(obj=inventory.oid_of(row), target=rooms.player_id(self.foreign))])
        self.assertEqual(reads, 1)
        self.assertEqual(protocol.decode(frames[0][:-1])[1]['v_name'], 'Victim;=Ж 0')
        self.assertEqual(len(self.store.trophies_of(self.foreign)), 1)

    def test_physical_unregistered_admin_blank_and_ordinary_inventory_remain_native(self):
        rows = [self.store.create_item(self.owner, 1495, items.TROPHY, slot=inventory.BAG, count=1),
                self.store.create_item(self.foreign, 6230, items.COLD_ARM, slot=inventory.BAG, count=1)]
        rec = trophies.record(self.owner, 'Hunter', 20, self.foreign, 'Other', 18, 1700000000)
        rows.append(self.store.create_trophy(self.owner, inventory.BAG, 1494, items.TROPHY, rec))
        requests = [dict(obj=inventory.oid_of(row)) for row in rows]
        before = self.store.items_of(self.owner)
        frames, _ = self.parity(requests)
        self.assertEqual(len(frames), len(rows))
        self.assertEqual(self.store.items_of(self.owner), before)

    def test_normal_unregistered_trophy_auction_keeps_native_snapshot_words(self):
        rec = trophies.record(self.foreign, 'Seller', 20, self.owner, 'Victim', 18, 1700000000)
        row = self.store.create_trophy(self.foreign, inventory.BAG, 1495, items.TROPHY, rec)
        lot = dict(type_id=row['type_id'], root=row['root'], item_json=json.dumps(row),
                   seller=self.foreign, seller_name='Seller', currency=0, start_bid=100,
                   buyout=0, fee=0, hours=24, created_at=100, ends_at=9999999999)
        created = self.store.auction_list(row['uniq'], self.foreign, lot)
        self.assertIsNone(self.store.item(row['uniq']))
        frames, _ = self.parity([dict(obj=inventory.oid_of(row))])
        self.assertEqual(protocol.decode(frames[0][:-1])[1]['v_name'], 'Victim')
        self.assertEqual(self.store.auction_lot(created['id']), created)
        self.assertIsNone(self.store.trophy(row['uniq'])['registered_at'])

    def test_registered_record_never_overrides_matching_physical_item_or_matching_auction(self):
        physical, auction = self.register_rows(2)
        self.store.db.execute('INSERT INTO items(uniq,char_id,type_id,root,slot,count) VALUES (?,?,?,?,?,?)',
                              (physical['uniq'], self.owner, physical['type_id'], items.TROPHY, inventory.BAG, 123))
        self.lot(auction, dict(auction, uniq=auction['uniq']+999, count=99))
        for row in (physical, auction):
            self.assertIsNone(trophies.registered_di(self.store, row['uniq'], row['type_id'], row['root']))
        frames, _ = self.parity([dict(obj=inventory.oid_of(row)) for row in (physical, auction)])
        # A legacy malformed snapshot's own obj must still win, proving that
        # equality is not merely the registered record producing the same words.
        self.assertEqual(str(protocol.decode(frames[-1][:-1])[1]['obj']),
                         inventory.oid(auction['uniq']+999, auction['type_id'], items.TROPHY))

    def test_mismatching_physical_or_auction_does_not_hide_matching_registered_record(self):
        physical, auction = self.register_rows(2)
        self.store.db.execute('INSERT INTO items(uniq,char_id,type_id,root,slot,count) VALUES (?,?,?,?,?,?)',
                              (physical['uniq'], self.owner, 41, items.TRASH, inventory.BAG, 1))
        self.lot(dict(auction, type_id=41, root=items.TRASH))
        self.store.db.execute('UPDATE auction_lots SET item_json=? WHERE item_uniq=?',
                              ('malformed-json-that-must-not-be-read', auction['uniq']))
        frames, reads = self.parity([dict(obj=inventory.oid_of(row)) for row in (physical, auction)])
        self.assertEqual((len(frames), reads), (2, 2))

    def test_matching_malformed_auction_snapshot_raises_the_same_original_error(self):
        row = self.register_rows()[0]
        self.lot(row)
        self.store.db.execute('UPDATE auction_lots SET item_json=? WHERE item_uniq=?', ('{', row['uniq']))
        request = [dict(obj=inventory.oid_of(row))]
        errors = []
        for legacy in (True, False):
            with self.assertRaises(json.JSONDecodeError) as caught:
                self.request(request, legacy=legacy)
            errors.append((type(caught.exception), str(caught.exception)))
        self.assertEqual(errors[0], errors[1])

    def test_fake_unknown_zero_type_root_mismatch_and_deleted_keep_native_fallback_answers(self):
        kept, deleted = self.register_rows(2)
        self.store.delete_trophy(deleted['uniq'], self.owner)
        requests = [dict(obj=obj) for obj in (
            '0', '', 'not-hex', 'x0', inventory.oid(9999999, 1495, items.TROPHY),
            inventory.oid(9999999, 65534, items.TROPHY),
            inventory.oid(kept['uniq'], 1496, items.TROPHY),
            inventory.oid(kept['uniq'], kept['type_id'], items.TRASH), inventory.oid_of(deleted))]
        frames, _ = self.parity(requests)
        self.assertEqual(len(frames), len(requests))
        self.assertEqual([r['uniq'] for r in self.store.trophies_of(self.owner)], [kept['uniq']])

    def test_repeated_requests_read_fresh_values_and_do_not_cache_deletion_or_wrong_type(self):
        row = self.register_rows()[0]
        request = [dict(obj=inventory.oid_of(row))]
        first, _ = self.parity(request)
        self.store.db.execute('UPDATE trophies SET kills=?, victim_name=? WHERE uniq=?', (17, 'Updated', row['uniq']))
        second, reads = self.parity(request)
        self.assertNotEqual(second, first)
        self.assertEqual((reads, protocol.decode(second[0][:-1])[1]['count']), (1, 17))
        self.store.delete_trophy(row['uniq'], self.owner)
        self.assertIsNone(trophies.registered_di(self.store, row['uniq'], row['type_id'], row['root']))
        self.parity(request)
        self.assertEqual(self.store.trophies_of(self.owner), [])


if __name__ == '__main__':
    run_cases(TrophyDIReads)
