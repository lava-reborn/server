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
               send_player_info=lambda: None, say=lambda text: None)
        s.inv = inventory.Inventory(s, store)
        return s

    def repaired(self):
        fields = inventory.new_fields(26061)
        fields.update(brk=750, max_break_cur=750)
        return self.store.create_item(self.cid, 26061, fields.pop('root'), **fields)

    def test_restore_persists_exact_item_and_one_charge(self):
        row = self.repaired()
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

    def test_worn_restore_refuses_without_item_money_or_ledger_changes(self):
        row = self.repaired()
        factory = items.params_of(row['type_id'])['max_break_abs']
        self.store.update_item(row['uniq'], brk=0, max_break_cur=factory-1, ammo_count=3)
        row = self.store.item(row['uniq'])
        s = self.session(self.store)
        frames = []
        s.send = lambda cmd, **p: frames.append((cmd, p))
        for _ in range(2):
            s.inv.restore(dict(obj=inventory.oid_of(row)))
        self.assertEqual(frames, [('cmdAck', dict(res=inventory.RES_REFUSED))]*2)
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(self.store.money(self.cid), (100000, 10000))
        self.assertEqual(self.store.db.execute(
            "SELECT COUNT(*) AS n FROM money_ledger WHERE char_id=? AND source='repair'",
            (self.cid,)).fetchone()['n'], 0)

    def test_two_restore_requests_charge_once(self):
        row = self.repaired()
        if not storage.using_postgres(self.store.db):
            for _ in range(2):
                self.session(self.store).inv.restore(dict(obj=inventory.oid_of(row)))
            self.assertEqual(self.store.money(self.cid), (59375, 10000))
            after = self.store.item(row['uniq'])
            self.assertEqual((after['brk'], after['max_break_cur']), (1500, 1500))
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
        after = self.store.item(row['uniq'])
        self.assertEqual((after['brk'], after['max_break_cur']), (1500, 1500))
        charged = self.store.db.execute("SELECT COUNT(*) AS n FROM money_ledger WHERE char_id=? AND source='repair'",
                                         (self.cid,)).fetchone()
        self.assertEqual(charged['n'], 1)

    def test_migration_rolls_back_as_a_unit_and_preserves_instance(self):
        qid = self.store.take_quest(self.cid, 18400, {'obj_num': [17]}, False)
        other = self.store.take_quest(self.cid, 233, {'obj_num': [1, 0, 0, 0]}, False)
        before = dict(self.store.quest(qid))
        with self.assertRaises(RuntimeError):
            with storage.atomic(self.store.db):
                accounts.preserve_maghrib_festival(self.store.db)
                raise RuntimeError('after migration update')
        self.assertEqual(dict(self.store.quest(qid)), before)
        with storage.atomic(self.store.db):
            accounts.preserve_maghrib_festival(self.store.db)
        self.assertEqual(dict(self.store.quest(qid)), dict(before, type=224))
        self.assertEqual(self.store.quest(other)['type'], 233)

    def test_retired_mauser_history_closes_the_single_exchange_without_touching_items(self):
        for kind in (223, 230, 18400):
            self.store.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                                  (self.cid, kind, 123456))
        self.store.db.commit()
        qids = [self.store.take_quest(self.cid, kind, {'obj_num': [30]}, True)
                for kind in (224, 230, 18400)]
        other = self.store.take_quest(self.cid, 233, {'obj_num': [1, 0, 0, 0]}, False)
        self.session(self.store).inv.give_pieces(maghrib_tokens.ORDINARY, 60)
        before = self.store.items_of(self.cid)
        history = [dict(r) for r in self.store.db.execute(
            'SELECT * FROM char_quests_done WHERE char_id=? ORDER BY id', (self.cid,))]
        with storage.atomic(self.store.db):
            accounts.preserve_maghrib_festival(self.store.db)
        with storage.atomic(self.store.db):
            accounts.preserve_maghrib_festival(self.store.db)
        self.assertTrue(all(self.store.quest(qid) is None for qid in qids))
        self.assertEqual(self.store.quest(other)['type'], 233)
        self.assertEqual(self.store.items_of(self.cid), before)
        after = [dict(r) for r in self.store.db.execute(
            'SELECT * FROM char_quests_done WHERE char_id=? ORDER BY id', (self.cid,))]
        self.assertEqual(after, [dict(r, type=224) if r['type'] in (230, 18400) else r
                                 for r in history])


if __name__ == '__main__':
    run_cases(RecoveryStorage)
