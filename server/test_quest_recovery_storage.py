"""Festival migration and restoration persistence on SQLite and PostgreSQL."""
import os
import threading
import unittest
import uuid
from types import SimpleNamespace as NS

os.environ.setdefault('LAVA_DB', ':memory:')
import accounts
import inventory
import items
import maghrib_tokens
import progression
import storage
from testkit import run_cases


class RecoveryStorage(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store()
        self.addCleanup(self.store.close)
        aid, error = self.store.register('rec-' + uuid.uuid4().hex[:12], 'local-test')
        self.assertIsNone(error)
        self.cid, _ = self.store.create_character(aid, 'R' + uuid.uuid4().hex[:15], 0, '1')
        self.store.set_money(self.cid, 100000, 10000)

    def session(self, store):
        ch = progression.Character.load(store, self.cid)
        s = NS(char_id=self.cid, character=lambda: ch, room=None, send=lambda *a, **kw: None,
               send_player_info=lambda: None)
        s.inv = inventory.Inventory(s, store)
        return s

    def worn(self):
        fields = inventory.new_fields(26061)
        fields.update(brk=0, max_break_cur=750)
        return self.store.create_item(self.cid, 26061, fields.pop('root'), **fields)

    def test_restore_persists_exact_item_and_one_charge(self):
        row = self.worn()
        self.store.update_item(row['uniq'], ammo_count=3)
        s = self.session(self.store)
        s.inv.restore(dict(obj=inventory.oid_of(row)))
        s.inv.restore(dict(obj=inventory.oid_of(row)))
        after = self.store.item(row['uniq'])
        self.assertEqual((after['type_id'], after['char_id'], after['ammo_count'],
                          after['brk'], after['max_break_cur']), (26061, self.cid, 3, 1500, 1500))
        self.assertEqual(self.store.money(self.cid), (59375, 10000))
        charged = self.store.db.execute("SELECT afro,gold FROM money_ledger WHERE char_id=? AND source='repair'",
                                         (self.cid,)).fetchall()
        self.assertEqual([(r['afro'], r['gold']) for r in charged], [(-40625, 0)])
        if storage.using_postgres(self.store.db):
            other = accounts.Store()
            try:
                self.assertEqual(other.item(row['uniq']), after)
                self.assertEqual(other.money(self.cid), (59375, 10000))
            finally:
                other.close()

    def test_two_restore_requests_charge_once(self):
        row = self.worn()
        if not storage.using_postgres(self.store.db):
            for _ in range(2):
                self.session(self.store).inv.restore(dict(obj=inventory.oid_of(row)))
            self.assertEqual(self.store.money(self.cid), (59375, 10000))
            return
        start = threading.Barrier(2)
        failures = []

        def restore():
            store = accounts.Store()
            try:
                s = self.session(store)
                start.wait(timeout=10)
                s.inv.restore(dict(obj=inventory.oid_of(row)))
            except Exception as error:
                failures.append(str(error))
            finally:
                store.close()

        workers = [threading.Thread(target=restore) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(20)
        self.assertFalse(any(worker.is_alive() for worker in workers))
        self.assertEqual(failures, [])
        self.assertEqual(self.store.money(self.cid), (59375, 10000))
        charged = self.store.db.execute("SELECT COUNT(*) AS n FROM money_ledger WHERE char_id=? AND source='repair'",
                                         (self.cid,)).fetchone()
        self.assertEqual(charged['n'], 1)

    def test_migration_rolls_back_as_a_unit_and_preserves_instance(self):
        qid = self.store.take_quest(self.cid, 224, {'obj_num': [17]}, False)
        other = self.store.take_quest(self.cid, 233, {'obj_num': [1, 0, 0, 0]}, False)
        with self.assertRaises(RuntimeError):
            with storage.atomic(self.store.db):
                accounts.preserve_maghrib_festival(self.store.db)
                raise RuntimeError('after migration update')
        self.assertEqual(self.store.quest(qid)['type'], 224)
        old = dict(self.store.quest(qid), type=maghrib_tokens.LEGACY_QUEST)
        with storage.atomic(self.store.db):
            accounts.preserve_maghrib_festival(self.store.db)
        self.assertEqual(dict(self.store.quest(qid)), old)
        self.assertEqual(self.store.quest(other)['type'], 233)


if __name__ == '__main__':
    run_cases(RecoveryStorage)
