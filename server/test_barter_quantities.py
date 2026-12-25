"""Real split/offer/ready handlers conserve gold bars, UIDs and both purses."""
import os
from pathlib import Path
import sqlite3
import tempfile
from types import SimpleNamespace as NS
import unittest
import uuid
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ.setdefault('LAVA_DB', ':memory:')
import accounts
import barter
import inventory
from protocol import decode
import server
import storage
from test_release_battle import BattleFixes
from testkit import run_cases


class BarterQuantities(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.folder = Path(tempfile.gettempdir()) / ('barter-' + uuid.uuid4().hex)
        self.folder.mkdir()
        self.path = str(self.folder / 'barter.sqlite')
        old = self.case.store
        target = sqlite3.connect(self.path)
        old.db.raw.backup(target)
        target.close()
        self.store = self.case.store = accounts.Store(self.path)
        self.case.rc.store = self.store
        server.STORE = self.store
        for seat in self.case.players:
            for value in vars(seat).values():
                if getattr(value, 'store', None) is old:
                    value.store = self.store
        old.close()
        self.a, self.b = self.case.players[:2]
        for index, seat in enumerate((self.a, self.b)):
            seat.char.gold = 1000 + index * 100
            seat.char.save(self.store)
        self.b.pos = self.a.pos
        self.now = 100

    async def asyncTearDown(self):
        await self.case.asyncTearDown()
        for path in self.folder.iterdir():
            path.unlink()
        self.folder.rmdir()

    def send(self, seat, wire):
        seat.writer.frames.clear()
        command, params = decode(wire)
        with patch.object(barter.time, 'monotonic', return_value=self.now):
            seat.handle(command, params)
        return seat.writer.frames[:]

    def upd(self, seat, code, row=None):
        obj = inventory.oid_of(row) if row is not None else '0'
        return self.send(seat, 'ss_upd;s_status=%d;obj=x%s;' % (code, obj))

    def bars(self, seat, count=1):
        return seat.inv.create(4796, count=count)

    def rows(self, store=None):
        db = (store or self.store).db
        return [dict(row) for row in db.execute(
            'SELECT * FROM items WHERE type_id=4796 ORDER BY uniq').fetchall()]

    def state(self, store=None):
        store = store or self.store
        return self.rows(store), [store.money(s.char_id) for s in (self.a, self.b)]

    def reopened(self):
        other = accounts.Store(self.path)
        try:
            return self.state(other)
        finally:
            other.close()

    def open(self):
        # Invitation/window mechanics have their own socket suite. No content,
        # split, confirmation or persistence handler is replaced here.
        deal = barter.Deal(self.a, self.b)
        deal.open = True
        self.a.barter.deal = self.b.barter.deal = deal
        return deal

    def offer(self, seat, row):
        frames = self.upd(seat, barter.UPD_TO_BUFFER, row)
        self.assertEqual([p['res'] for c, p in frames if c == 'cmdAck'], [0])
        self.assertIn(row['uniq'], seat.inv.locked)

    def confirm(self):
        self.now += barter.READY_SETTLE + 1
        self.upd(self.a, barter.UPD_APPLY)
        self.upd(self.b, barter.UPD_APPLY)

    def split(self, seat, row, left):
        frames = self.send(seat, 'ss_heap_c;obj=x%s;num=%d;' % (inventory.oid_of(row), left))
        self.assertEqual([p['res'] for c, p in frames if c == 'cmdAck'], [0])
        new_ids = [inventory.parse_oid(p['obj'])[0] for c, p in frames
                   if c == 'ss_obj_status' and p['status'] == 1]
        self.assertEqual(len(new_ids), 1)
        remainder = self.store.item(new_ids[0])
        original = self.store.item(row['uniq'])
        self.assertEqual((original['count'], remainder['count']), (row['count'] - left, left))
        detail = {inventory.parse_oid(p['obj'])[0]: p['size'] for c, p in frames if c == 'ss_di_heap'}
        self.assertEqual(detail, {original['uniq']: original['count'], remainder['uniq']: left})
        self.assertEqual(frames[0], ('cmdAck', dict(res=0)))
        return original, remainder

    def assert_conserved(self, expected, total):
        self.assertEqual(self.state(), expected)
        self.assertEqual(self.reopened(), expected)
        self.assertEqual(sum(r['count'] for r in self.rows()), total)

    async def test_gift_gems_and_ammo_barter(self):
        self.open()
        for tid, qty in ((6949, 6), (6155, 75)):
            row, = self.a.inv.give_stacked(tid, qty + 4)
            offered, kept = self.split(self.a, row, 4)
            self.offer(self.a, offered)
            self.a.inv.give_stacked(tid, 3)
            self.assertEqual(self.store.item(kept['uniq'])['count'], 7)
        self.confirm()
        for tid, qty in ((6949, 6), (6155, 75)):
            self.assertEqual(self.b.inv.bag_pieces()[tid], qty)
            self.assertEqual(self.a.inv.bag_pieces()[tid], 7)

    async def test_joe_reward_weapons_and_khopesh_transfer_natively_with_wear_ammo_and_uids_preserved(self):
        import items
        owned = []
        weapons = items.MAGHRIB_WEAPON_REWARDS | {5269, 25146, 25147}
        self.assertTrue(weapons <= items.NO_NPC_BUYBACK)
        for type_id in sorted(weapons):
            row = self.a.inv.give_pieces(type_id, 1)[0]
            si = items.params_of(type_id)
            fields = dict(brk=si['max_break_abs'] // 3,
                          max_break_cur=si['max_break_abs'] * 2 // 3)
            if row['root'] == items.FIRE_ARM:
                fields.update(ammo_type=si['comp_array'][0], ammo_count=2)
            self.store.update_item(row['uniq'], **fields)
            owned.append(dict(self.store.item(row['uniq'])))
        money = [self.store.money(seat.char_id) for seat in (self.a, self.b)]
        self.open()
        for row in owned:
            self.offer(self.a, row)
        self.confirm()
        reopened = accounts.Store(self.path)
        try:
            for row in owned:
                expected = dict(row, char_id=self.b.char_id)
                self.assertEqual(dict(self.store.item(row['uniq'])), expected)
                self.assertEqual(dict(reopened.item(row['uniq'])), expected)
                self.assertNotIn(row['uniq'], self.a.inv.locked)
        finally:
            reopened.close()
        self.assertEqual([self.store.money(seat.char_id) for seat in (self.a, self.b)], money)
        self.upd(self.a, barter.UPD_APPLY)
        self.upd(self.b, barter.UPD_APPLY)
        for row in owned:
            self.assertEqual(dict(self.store.item(row['uniq'])), dict(row, char_id=self.b.char_id))

    async def test_personal_new_year_items_cannot_be_offered(self):
        import items
        import new_year as ny
        rows = [self.a.inv.give_pieces(tid, 1)[0]
                for tid in (ny.BANANA, ny.BARMALEY_VACCINE, items.FROST_HAT)]
        self.open()
        for row in rows:
            frames = self.upd(self.a, barter.UPD_TO_BUFFER, row)
            self.assertTrue(any(c == 'cmdAck' and p['res'] != 0 for c, p in frames))
            self.assertNotIn(row['uniq'], self.a.inv.locked)
            self.assertEqual(self.store.item(row['uniq'])['char_id'], self.a.char_id)

    async def test_two_separate_uids_offer_one_preserves_the_other_uid(self):
        offered, untouched = self.bars(self.a), self.bars(self.a)
        money = self.state()[1]
        self.open()
        self.offer(self.a, offered)
        self.confirm()
        self.assertEqual(self.store.item(offered['uniq'])['char_id'], self.b.char_id)
        self.assertEqual(self.store.item(untouched['uniq']), untouched)
        self.assert_conserved((self.rows(), money), 2)

    async def test_native_two_to_one_split_ack_details_offer_original_uid_and_reopen(self):
        original, remainder = self.split(self.a, self.bars(self.a, 2), 1)
        money = self.state()[1]
        self.open()
        self.offer(self.a, original)
        self.confirm()
        self.assertEqual(self.store.item(remainder['uniq']), remainder)
        self.assertEqual(self.store.item(original['uniq'])['char_id'], self.b.char_id)
        self.assertEqual(self.store.item(original['uniq'])['count'], 1)
        sent = [p for c, p in self.a.writer.frames if c == 'ss_obj_status']
        received = [p for c, p in self.b.writer.frames if c == 'ss_obj_status']
        self.assertIn(dict(obj=inventory.oid_of(original), status=0), sent)
        self.assertIn(dict(obj=inventory.oid_of(original), status=1), received)
        self.assertFalse(any(p['obj'] == inventory.oid_of(remainder) and p['status'] == 0
                             for p in sent))
        self.assertFalse(any(p['obj'] == inventory.oid_of(remainder) for p in received))
        self.assert_conserved((self.rows(), money), 2)
        first = self.state()
        self.upd(self.a, barter.UPD_APPLY)
        self.upd(self.b, barter.UPD_APPLY)
        self.upd(self.a, barter.UPD_TO_BUFFER, original)
        self.assert_conserved(first, 2)

    async def test_both_sides_same_kind_exchange_only_offered_uids(self):
        original_a, rest_a = self.split(self.a, self.bars(self.a, 2), 1)
        original_b, rest_b = self.split(self.b, self.bars(self.b, 3), 2)
        money = self.state()[1]
        self.open()
        self.offer(self.a, original_a)
        self.offer(self.b, original_b)
        self.send(self.a, 'ss_upd;s_status=7;obj=xa;')
        self.send(self.b, 'ss_upd;s_status=7;obj=x14;')
        self.send(self.a, 'ss_upd;s_status=8;obj=x7d;')
        self.send(self.b, 'ss_upd;s_status=8;obj=x4b;')
        self.confirm()
        self.assertEqual(self.store.item(rest_a['uniq']), rest_a)
        self.assertEqual(self.store.item(rest_b['uniq']), rest_b)
        self.assertEqual(self.store.item(original_a['uniq'])['char_id'], self.b.char_id)
        self.assertEqual(self.store.item(original_b['uniq'])['char_id'], self.a.char_id)
        expected = [(money[0][0] + 10, money[0][1] - 50),
                    (money[1][0] - 10, money[1][1] + 50)]
        self.assert_conserved((self.rows(), expected), 5)

    async def test_take_back_cancel_and_late_offer_preserve_both_split_pieces(self):
        original, _remainder = self.split(self.a, self.bars(self.a, 2), 1)
        before = self.state()
        self.open()
        self.offer(self.a, original)
        self.upd(self.a, barter.UPD_TO_BAG, original)
        self.assertNotIn(original['uniq'], self.a.inv.locked)
        self.offer(self.a, original)
        self.upd(self.a, barter.UPD_CLOSE)
        self.assertFalse(self.a.inv.locked)
        self.assertIsNone(self.a.barter.deal)
        self.assertIsNone(self.b.barter.deal)
        self.upd(self.a, barter.UPD_TO_BUFFER, original)
        self.upd(self.b, barter.UPD_APPLY)
        self.assert_conserved(before, 2)

    async def test_disconnect_before_second_confirmation_preserves_split_pieces(self):
        original, _remainder = self.split(self.a, self.bars(self.a, 2), 1)
        before = self.state()
        self.open()
        self.offer(self.a, original)
        self.now += barter.READY_SETTLE + 1
        self.upd(self.a, barter.UPD_APPLY)
        self.a.close(force=True)
        self.assertIsNone(self.b.barter.deal)
        self.assert_conserved(before, 2)

    async def test_invalid_partial_quantities_never_change_rows_or_publish_new_uid(self):
        row = self.bars(self.a, 2)
        before = self.state()
        for count in ('0', '-1', '2', '3', '1.5', 'NaN'):
            frames = self.send(self.a, 'ss_heap_c;obj=x%s;num=@%s@;' % (inventory.oid_of(row), count))
            self.assertTrue(any(c == 'cmdAck' and p['res'] != 0 for c, p in frames), count)
            self.assertFalse(any(c in ('ss_di_heap', 'ss_obj_status') for c, _p in frames), count)
            self.assert_conserved(before, 2)

    async def test_split_second_write_failure_rolls_back_original_quantity(self):
        row = self.bars(self.a, 2)
        before = self.state()
        with patch.object(self.a.inv, 'create', side_effect=OSError('part insert failed')):
            frames = self.send(self.a, 'ss_heap_c;obj=x%s;num=1;' % inventory.oid_of(row))
        self.assertTrue(any(c == 'cmdAck' and p['res'] != 0 for c, p in frames))
        self.assertFalse(any(c in ('ss_di_heap', 'ss_obj_status') for c, _p in frames))
        self.assert_conserved(before, 2)

    async def test_failure_between_two_moves_rolls_back_both_items_and_purses(self):
        a, b = self.bars(self.a), self.bars(self.b)
        before = self.state()
        self.open()
        self.offer(self.a, a)
        self.offer(self.b, b)
        self.send(self.a, 'ss_upd;s_status=7;obj=xa;')
        original = self.store.db.execute
        calls = []

        def execute(sql, args=()):
            if sql.startswith('UPDATE items SET char_id'):
                calls.append(args)
                if len(calls) == 2:
                    raise OSError('second barter move failed')
            return original(sql, args)

        with patch.object(self.store.db, 'execute', side_effect=execute):
            self.confirm()
        self.assertEqual(len(calls), 2)
        self.assert_conserved(before, 2)
        self.assertEqual(self.a.character().afro, before[1][0][0])
        self.assertEqual(self.b.character().afro, before[1][1][0])

    async def test_external_changed_stack_aborts_whole_exchange(self):
        a, b = self.bars(self.a), self.bars(self.b)
        self.open()
        self.offer(self.a, a)
        self.offer(self.b, b)
        other = accounts.Store(self.path)
        try:
            other.update_item(b['uniq'], count=2)
        finally:
            other.close()
        before = self.state()
        self.confirm()
        self.assert_conserved(before, 3)

    async def test_apply_delivery_failure_does_not_leave_committed_deal_or_locks(self):
        row = self.bars(self.a)
        self.open()
        self.offer(self.a, row)
        self.send(self.a, 'ss_upd;s_status=7;obj=xa;')
        self.send(self.a, 'ss_upd;s_status=8;obj=x7d;')
        before = self.state()
        relay = self.a.barter.relay

        def fail_apply(code, obj=barter.EMPTY):
            if code == barter.UPD_APPLY:
                # The durable exchange and release of locks must precede I/O.
                self.assertIsNone(self.a.barter.deal)
                self.assertIsNone(self.b.barter.deal)
                self.assertFalse(self.a.inv.locked)
                self.assertFalse(self.b.inv.locked)
                raise ConnectionError('ready delivery lost')
            return relay(code, obj)

        with patch.object(self.a.barter, 'relay', side_effect=fail_apply):
            self.confirm()
        expected = ([dict(before[0][0], char_id=self.b.char_id)],
                    [(before[1][0][0] - 10, before[1][0][1] - 125),
                     (before[1][1][0] + 10, before[1][1][1] + 125)])
        self.assert_conserved(expected, 1)
        self.assertEqual(self.a.character().afro, expected[1][0][0])
        self.assertEqual(self.b.character().afro, expected[1][1][0])
        self.assertIsNone(self.a.barter.deal)
        self.assertIsNone(self.b.barter.deal)
        self.assertFalse(self.a.inv.locked)
        self.assertFalse(self.b.inv.locked)

    async def commit_fault(self, committed):
        row = self.bars(self.a)
        self.open()
        self.offer(self.a, row)
        self.send(self.a, 'ss_upd;s_status=7;obj=xa;')
        self.send(self.a, 'ss_upd;s_status=8;obj=x7d;')
        before = self.state()
        db, fired = self.store.db, []
        cls, raw = type(db), db.raw
        original_exit, raw_property = cls.__exit__, cls.raw

        def fail_commit():
            if fired:
                return raw.commit()
            fired.append(True)
            if committed:
                raw.commit()
            raise ConnectionError('COMMIT outcome unavailable')

        def lost_exit(conn, exc_type, exc, tb):
            # Cover the original with-db implementation and the fixed atomic
            # implementation with the same fault, exactly at the outer COMMIT.
            if conn is db and exc_type is None and not getattr(db, '_atomic_depth', 0) and not fired:
                fired.append(True)
                if committed:
                    original_exit(conn, None, None, None)
                else:
                    raw.rollback()
                raise storage.CommitError('COMMIT outcome unavailable')
            return original_exit(conn, exc_type, exc, tb)

        proxy = NS(commit=fail_commit, rollback=raw.rollback)
        with patch.object(cls, 'raw', property(lambda conn: proxy if conn is db else raw_property.fget(conn))), \
                patch.object(cls, '__exit__', lost_exit):
            self.confirm()
        self.assertEqual(fired, [True])
        expected_rows = [dict(before[0][0], char_id=self.b.char_id)] if committed else before[0]
        expected_money = [(before[1][0][0] - 10, before[1][0][1] - 125),
                          (before[1][1][0] + 10, before[1][1][1] + 125)] if committed else before[1]
        self.assertEqual(self.reopened(), (expected_rows, expected_money))
        # A later save must not overwrite the durable outcome with old money.
        for seat in (self.a, self.b):
            if seat.char is not None:
                seat.char.save(self.store)
        self.assertEqual(self.reopened(), (expected_rows, expected_money))
        self.assertTrue(self.a.closed, 'Unknown COMMIT must stop the stale sender session')
        self.assertTrue(self.b.closed, 'Both barter sessions need reload/closure')

    async def test_unknown_commit_before_durable_commit_closes_both_without_losing_money(self):
        await self.commit_fault(False)

    async def test_unknown_commit_after_durable_commit_closes_both_without_duplicate_or_lost_money(self):
        await self.commit_fault(True)


if __name__ == '__main__':
    run_cases(BarterQuantities)
