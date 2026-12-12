"""Authenticated audit trail, retention, legacy migration and both SQL schemas."""
import asyncio
import os
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ['LAVA_DB'] = ':memory:'
os.environ.pop('LAVA_DB_URL', None)

import accounts
import login_history
import storage
from testkit import run_cases


class LoginHistory(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store.temporary()
        self.addCleanup(self.store.close)
        self.owner, _ = self.store.register('audit-owner', 'test')
        self.other, _ = self.store.register('audit-peer', 'test')
        self.at = 1700000000.

    def rows(self):
        return [dict(row) for row in self.store.db.execute('SELECT * FROM login_history ORDER BY id')]

    def test_exact_identity_reconnects_are_coalesced_but_changes_are_recorded(self):
        insert = self.store.record_login
        self.assertEqual(insert(self.owner, self.at, '192.0.2.1', 'a'*32, True), 1)
        self.assertEqual(insert(self.owner, self.at+29, '192.0.2.1', 'a'*32, True), 0)
        self.assertEqual(insert(self.owner, self.at+31, '192.0.2.1', 'a'*32, True), 1)
        for owner, ip, device, gateway in (
                (self.other, '192.0.2.1', 'a'*32, True),
                (self.owner, '192.0.2.2', 'a'*32, True),
                (self.owner, '192.0.2.1', 'b'*32, True),
                (self.owner, '192.0.2.1', '', False)):
            self.assertEqual(insert(owner, self.at+32, ip, device, gateway), 1)
        self.assertEqual(len(self.rows()), 6)
        self.assertEqual(self.rows()[0]['via_gateway'], 1)
        self.assertEqual(self.rows()[-1]['via_gateway'], 0)

    def test_historical_devices_are_distinct_account_scoped_and_time_bounded(self):
        for owner, at, device in ((self.owner, self.at, 'a'*32),
                                  (self.owner, self.at+60, 'a'*32),
                                  (self.owner, self.at, ''),
                                  (self.owner, self.at-100, 'b'*32),
                                  (self.other, self.at, 'c'*32)):
            self.store.record_login(owner, at, '', device, bool(device))
        self.assertEqual(self.store.login_devices(self.owner, self.at), ['a'*32])

    def test_retention_boundary_is_exact_and_deletion_is_bounded(self):
        boundary = self.at - login_history.RETENTION
        for i in range(7):
            self.store.record_login(self.owner, boundary-1-i, str(i), '', False)
        self.store.record_login(self.owner, boundary, 'keep', '', False)
        self.store.record_login(self.owner, self.at, 'current', '', False)
        self.assertEqual(self.store.prune_login_history(boundary, limit=3), 3)
        self.assertEqual(len(self.rows()), 6)
        self.assertEqual(self.store.prune_login_history(boundary, limit=3), 3)
        self.assertEqual(self.store.prune_login_history(boundary, limit=3), 1)
        self.assertEqual([r['ip'] for r in self.rows()], ['keep', 'current'])

    def test_sqlite_indexes_and_translated_postgres_indexes(self):
        names = {r['name'] for r in self.store.db.execute('PRAGMA index_list(login_history)')}
        wanted = {'login_history_account_at', 'login_history_ip_at',
                  'login_history_device_at', 'login_history_at'}
        self.assertTrue(wanted <= names)
        ddl = '\n'.join(storage.pg_schema(accounts.SCHEMA))
        for name in wanted:
            self.assertIn(name, ddl)
        for query, params, index in (
                ('account_id=? AND at>=?', (self.owner, self.at), 'login_history_account_at'),
                ('device_id=? AND at>=?', ('a'*32, self.at), 'login_history_device_at'),
                ('ip=? AND at>=?', ('192.0.2.1', self.at), 'login_history_ip_at')):
            plan = str([tuple(row) for row in self.store.db.execute(
                'EXPLAIN QUERY PLAN SELECT id FROM login_history WHERE '+query, params)])
            self.assertIn(index, plan)

    def test_large_device_history_checks_every_key_without_sqlite_binding_overflow(self):
        keys = [('device', '%032x' % i) for i in range(1200)]
        self.store.extend_boss_scope_locks(keys[-3:], 7, self.at+180, self.at)
        found = self.store.boss_scope_locks(keys, self.at)
        self.assertEqual({row['scope_key'] for row in found}, {key[1] for key in keys[-3:]})

    def test_scope_extension_is_atomic_and_keeps_each_existing_owner(self):
        keys = [('account', str(self.owner)), ('device', 'a'*32), ('ip', '192.0.2.1')]
        rows = self.store.extend_boss_scope_locks(keys, 7, self.at+180, self.at)
        self.assertEqual(len(rows), 3)
        rows = self.store.extend_boss_scope_locks(keys, 8, self.at+190, self.at+10)
        self.assertEqual({row['char_id'] for row in rows}, {7})
        with self.assertRaises(ValueError):
            with storage.atomic(self.store.db):
                self.store.extend_boss_scope_locks(keys, 9, self.at+400, self.at+200)
                raise ValueError('rollback')
        self.assertEqual({r['deadline'] for r in self.store.boss_scope_locks(keys, self.at)}, {self.at+190})
        self.assertEqual(self.store.prune_boss_switch_locks(self.at+190, limit=2), 2)
        self.assertEqual(self.store.prune_boss_switch_locks(self.at+190, limit=2), 1)

    def test_legacy_account_lock_migrates_once_without_stealing_new_scope(self):
        db = self.store.db
        db.execute('CREATE TABLE account_boss_switch_locks(account_id INTEGER PRIMARY KEY, char_id INTEGER, deadline REAL)')
        db.execute('INSERT INTO account_boss_switch_locks VALUES (?, ?, ?)', (self.owner, 7, self.at+180))
        db.execute("DELETE FROM migrations WHERE name='boss-switch-scopes-2026-12-12'")
        db.commit()
        accounts.migrate(db)
        self.assertEqual(self.store.boss_switch_lock(self.owner), dict(char_id=7, deadline=self.at+180))
        self.store.extend_boss_switch_lock(self.owner, 8, self.at+400, self.at+200)
        accounts.migrate(db)
        self.assertEqual(self.store.boss_switch_lock(self.owner), dict(char_id=8, deadline=self.at+400))

    def test_history_and_scope_locks_survive_file_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'audit.db')
            store = accounts.Store(path)
            try:
                owner, _ = store.register('audit-file', 'test')
                store.record_login(owner, self.at, '192.0.2.1', 'a'*32, True)
                keys = [('account', str(owner)), ('device', 'a'*32), ('ip', '192.0.2.1')]
                store.extend_boss_scope_locks(keys, 7, self.at+180, self.at)
            finally:
                store.close()
            store = accounts.Store(path)
            try:
                self.assertEqual(store.login_devices(owner, self.at), ['a'*32])
                self.assertEqual(len(store.boss_scope_locks(keys, self.at+179.999)), 3)
                self.assertEqual(store.boss_scope_locks(keys, self.at+180), [])
            finally:
                store.close()

    def test_maintenance_yields_between_full_batches_and_can_be_cancelled(self):
        calls = []
        class FakeStore:
            def prune_login_history(self, before, *, limit):
                calls.append(('history', before, limit))
                return limit if len(calls) == 1 else 0
            def prune_boss_switch_locks(self, now, *, limit):
                calls.append(('locks', now, limit))
                return 0
        async def sleep(delay):
            calls.append(('sleep', delay))
            if delay == 3600:
                raise asyncio.CancelledError
        with patch.object(login_history.time, 'time', return_value=self.at), \
                patch.object(login_history.asyncio, 'sleep', side_effect=sleep):
            with self.assertRaises(asyncio.CancelledError):
                asyncio.run(login_history.maintain(FakeStore()))
        self.assertEqual([call[0] for call in calls], ['history', 'sleep', 'history', 'locks', 'sleep'])
        self.assertEqual(calls[0][1:], (self.at-login_history.RETENTION, 500))


if __name__ == '__main__':
    run_cases(LoginHistory)
