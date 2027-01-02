"""Voluntary ground transfers preserve items across failed persistence."""
import asyncio
from contextlib import closing
import json
import os
import tempfile
import sqlite3
import unittest
import time
from types import SimpleNamespace as NS
from unittest.mock import patch

import accounts
import combat
import eden_ground
import inventory
import items
import prison_armbands
import progression
import storage
from testkit import run_cases


class GroundTransfers(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        aid, _ = self.store.register('ground-test', 'test-only')
        self.cid, _ = self.store.create_character(aid, 'GroundTester', 0, '1')
        self.frames = []
        loc = NS(id=100, width=20, height=20)
        self.room = NS(loc=loc, combat=None, broadcast=self.frames.append)
        self.sess = NS(char_id=self.cid, nick='GroundTester', loc=loc, room=self.room, pos=0,
                       char=progression.Character.load(self.store, self.cid), closed=False,
                       send=lambda c, **p: self.frames.append((c, p)))
        self.sess.character = lambda: self.sess.char
        self.sess.close = lambda force=False: setattr(self.sess, 'closed', True)
        self.inv = inventory.Inventory(self.sess, self.store)
        self.sess.inv = self.inv
        self.rc = self.room.combat = self.make_room_combat(self.room)
        self.fighter = NS(rc=self.rc, cell=0, loot=0, sess=self.sess, store=self.store,
                          ran_out=[], ack=lambda result: self.sess.send('cmdAck', res=result))
        self.fighter.take = combat.Fighter.take.__get__(self.fighter)
        self.fighter.session_items = lambda: combat.Fighter.session_items(self.fighter)

    def make_room_combat(self, room):
        rc = combat.RoomCombat.__new__(combat.RoomCombat)
        rc.room, rc.store, rc.loot, rc.heir = room, self.store, {}, None
        # A timer does not affect persistence or client publication ordering.
        rc.arm_bag = lambda bag: None
        rc.fighters = lambda: []
        return rc

    def give(self, count=2, source=None):
        return self.inv.create(items.AMMO_9MM[1] if source is None else source, count)

    def drop(self, row):
        return combat.Fighter.ss_upd(self.fighter, dict(s_status=2, obj=inventory.oid_of(row)))

    def ground(self, count=2):
        row = self.give(count)
        self.store.update_item(row['uniq'], char_id=combat.LOOT_OWNER)
        row = self.store.item(row['uniq'])
        until = {row['uniq']: time.time()+combat.LOOT_LIFETIME}
        self.store.lay_down(until, self.rc.place, 0)
        self.rc.add_to_bag(0, [row], until)
        self.frames.clear()
        return row

    def pickup(self, row=None):
        params = dict(s_status=1, obj=inventory.oid_of(row)) if row else dict(s_status=3)
        return combat.Fighter.ss_upd(self.fighter, params)

    def test_drop_part_of_gift_stack(self):
        for tid, qty in ((6944, 5), (6949, 6), (6954, 4), (6155, 75)):
            row, = self.inv.give_stacked(tid, qty + 4)
            self.inv.ss_heap_c(dict(obj=inventory.oid_of(row), num=4))
            self.drop(self.store.item(row['uniq']))
            if tid == 6155:  # Gold ammunition keeps its existing ground restriction.
                self.assertEqual(self.frames[-1][1]['res'], inventory.RES_REFUSED)
                self.assertEqual(self.inv.bag_pieces()[tid], qty + 4)
                continue
            self.assertEqual(self.inv.bag_pieces()[tid], 4)
            ground = self.store.item(row['uniq'])
            self.assertEqual((ground['char_id'], ground['count']), (combat.LOOT_OWNER, qty))

    def test_handover_keeps_expiry_retry(self):
        asyncio.run(self._handover_retry(occupied=False))

    def test_handover_merges_pending_retries(self):
        asyncio.run(self._handover_retry(occupied=True))

    async def _handover_retry(self, occupied):
        self.room.loc.title = 'Test'
        dest = NS(loc=self.room.loc, broadcast=self.frames.append)
        heir = dest.combat = self.make_room_combat(dest)
        del heir.arm_bag
        expired, fresh = self.ground(), self.ground()
        source = self.rc.loot[0]
        source.until[expired['uniq']] = 0
        with patch.object(self.store, 'sweep_ground', side_effect=RuntimeError('busy')) as sweep, \
                patch.object(combat.log, 'exception'):
            if occupied:
                row = self.give()
                self.store.update_item(row['uniq'], char_id=combat.LOOT_OWNER)
                heir.add_to_bag(0, [row])
                heir.loot[0].until[row['uniq']] = 0
                self.assertIs(heir.expire_bag(0), False)
            self.assertIs(self.rc.expire_bag(0), False)
            original = source.expiry
            deadline = original.when()
            if occupied:
                deadline = max(deadline, heir.loot[0].expiry.when())
            self.rc.hand_over(dest)
            bag = heir.loot[0]
            self.addCleanup(lambda: bag.expiry and bag.expiry.cancel())
            self.assertTrue(original.cancelled())
            self.assertTrue(bag.expiry_failed)
            self.assertEqual(bag.expiry.when(), deadline)
            await asyncio.sleep(0)
            self.assertEqual(sweep.call_count, 2 if occupied else 1)
        retry = bag.expiry
        retry._callback(*retry._args)
        self.assertFalse(bag.expiry_failed)
        self.assertEqual(bag.uniqs, [fresh['uniq']])
        self.assertIsNotNone(self.store.item(fresh['uniq']))
        self.assertIsNone(self.store.item(expired['uniq']))
        if occupied:
            self.assertIsNone(self.store.item(row['uniq']))

    def test_expiry_retry_does_not_publish_rolled_back_items(self):
        asyncio.run(self._expiry_retry())

    async def _expiry_retry(self):
        rows = [self.ground() for _ in range(34)]
        bag = self.rc.loot[0]
        self.room.loc.title = 'Test'
        self.rc.fighters = lambda: [self.fighter]
        del self.rc.arm_bag
        for row in rows[:-1]:
            bag.until[row['uniq']] = time.time() - 1
        self.rc.arm_bag(bag)
        self.addCleanup(lambda: bag.expiry and bag.expiry.cancel())
        execute = self.store.db.execute

        def fail(sql, args=()):
            if sql.startswith('DELETE FROM items'):
                raise sqlite3.OperationalError('temporary failure')
            return execute(sql, args)

        with patch.object(self.store.db, 'execute', side_effect=fail), \
                patch.object(combat.log, 'exception'):
            self.assertIs(self.rc.expire_bag(0), False)
        self.assertEqual(self.fighter.ran_out, [])
        self.assertEqual(len(bag.uniqs), 34)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 34)
        retry = bag.expiry
        self.assertIsNotNone(retry)
        self.assertGreater(retry.when(), asyncio.get_running_loop().time())
        fresh = self.ground()
        self.assertIs(bag.expiry, retry)
        self.assertFalse(retry.cancelled())
        self.pickup(rows[0])
        self.assertEqual(self.store.item(rows[0]['uniq'])['char_id'], combat.LOOT_OWNER)
        retry._callback(*retry._args)
        self.assertEqual(bag.uniqs, [rows[-1]['uniq'], fresh['uniq']])
        self.assertEqual([r['uniq'] for r in self.fighter.ran_out],
                         [r['uniq'] for r in rows[:-1]])
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 2)
        self.assertIsNotNone(bag.expiry)
        self.assertIsNot(bag.expiry, retry)
        self.assertFalse(bag.expiry_failed)
        self.assertGreater(bag.expiry.when(), asyncio.get_running_loop().time())
        self.pickup(rows[-1])
        self.assertEqual(self.store.item(rows[-1]['uniq'])['char_id'], self.cid)

    def test_reopening_failed_bag_keeps_retry_and_hides_stale_rows(self):
        asyncio.run(self._reopen_failed_bag())

    async def _reopen_failed_bag(self):
        row = self.ground()
        fresh = self.ground()
        bag = self.rc.loot[0]
        self.room.loc.title = 'Test'
        del self.rc.arm_bag
        self.addCleanup(lambda: bag.expiry and bag.expiry.cancel())
        bag.until[row['uniq']] = time.time() - 1
        self.store.db.execute('UPDATE ground SET expires_at=? WHERE uniq=?',
                              (bag.until[row['uniq']], row['uniq']))
        with patch.object(self.store, 'sweep_ground', side_effect=RuntimeError('busy')) as sweep, \
                patch.object(combat.log, 'exception'), \
                patch.object(self.store, 'extend_ground', wraps=self.store.extend_ground) as extend:
            self.assertIs(self.rc.expire_bag(0), False)
            retry = bag.expiry
            for _ in range(10):
                combat.Fighter.open_loot(self.fighter, {'target': 0})
            self.assertEqual(sweep.call_count, 1)
            extend.assert_not_called()
            self.assertEqual(self.fighter.session_items(), [])
            self.assertEqual([(cmd, p['res']) for cmd, p in self.frames],
                             [('cmdAck', inventory.RES_REFUSED)] * 10)
            self.assertIs(bag.expiry, retry)
            self.assertFalse(retry.cancelled())
        retry._callback(*retry._args)
        self.assertFalse(bag.expiry_failed)
        combat.Fighter.open_loot(self.fighter, {'target': 0})
        self.assertEqual([r['uniq'] for r in self.fighter.session_items()], [fresh['uniq']])
        self.assertIsNone(self.store.item(row['uniq']))

    def test_retry_after_committed_deletion_closes_empty_bag_once(self):
        asyncio.run(self._retry_close())

    async def _retry_close(self):
        row = self.ground()
        self.room.loc.title = 'Test'
        self.rc.fighters = lambda: [self.fighter]
        bag = self.rc.loot[0]
        bag.until[row['uniq']] = 0
        with patch.object(self.store, 'clear_bag_marks', side_effect=RuntimeError('busy')), \
                patch.object(combat.log, 'exception'):
            self.assertIs(self.rc.expire_bag(0), False)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(len(self.fighter.ran_out), 1)
        retry = bag.expiry
        retry._callback(*retry._args)
        self.assertNotIn(0, self.rc.loot)
        self.assertEqual(len(self.fighter.ran_out), 1)
        self.assertEqual(sum(cmd == 'ss_loot' for cmd, _ in self.frames), 1)

    def test_sqlite_restart_after_failed_pickup_then_replay(self):
        # A fresh connection must agree with the receipt even after restart.
        if not isinstance(self.store.db, storage.SqliteDB):
            self.skipTest('SQLite file reopen')
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'loot.sqlite')
            with closing(accounts.Store(path)) as first:
                aid, _ = first.register('pickup-test', 'test-only')
                cid, _ = first.create_character(aid, 'BagTester', 0, '1')
                rows = [dict(first.create_item(combat.LOOT_OWNER, items.AMMO_9MM[1],
                                               items.AMMO, slot=inventory.BAG, count=count))
                        for count in (7, 5, 19)]
                ids = [r['uniq'] for r in rows]
                first.lay_down(dict.fromkeys(ids, time.time() + 600), (128, None, None), 10)
                execute = first.db.execute

                def fail(sql, args=()):
                    if sql.startswith('DELETE FROM ground') and ids[1] in args:
                        raise sqlite3.OperationalError('interrupted pickup')
                    return execute(sql, args)

                with patch.object(first.db, 'execute', side_effect=fail):
                    with self.assertRaises(sqlite3.OperationalError):
                        first.pick_up(ids, cid, inventory.BAG)
            with closing(accounts.Store(path)) as second:
                self.assertEqual([dict(second.item(uid)) for uid in ids], rows)
                self.assertEqual(len(second.on_ground(combat.LOOT_OWNER)), len(ids))
                second.pick_up(ids, cid, inventory.BAG)
            with closing(accounts.Store(path)) as final:
                with self.assertRaises(ValueError):
                    final.pick_up(ids, cid, inventory.BAG)
                self.assertEqual([dict(final.item(uid)) for uid in ids],
                                 [dict(row, char_id=cid) for row in rows])
                self.assertFalse(final.on_ground(combat.LOOT_OWNER))

    def test_bulk_sweep_rolls_back_late_failure_and_keeps_owned_items(self):
        owned = self.give()['uniq']
        ids = [self.give()['uniq'] for _ in range(260)]
        for uid in ids:
            self.store.update_item(uid, char_id=combat.LOOT_OWNER)
        words = dict(killer_id=1, killer_name='a', killer_lvl=3, victim_id=2,
                     victim_name='b', victim_lvl=3, victim_clan='', killed_at=int(time.time()))
        for registered in (False, True):
            uid = self.store.create_trophy(combat.LOOT_OWNER, inventory.BAG, 1495,
                                           items.TROPHY, words)['uniq']
            ids.append(uid)
            if registered:
                self.store.db.execute('UPDATE trophies SET registered_at=1 WHERE uniq=?', (uid,))
        self.store.lay_down(dict.fromkeys(ids + [owned], time.time()+60), self.rc.place, 0)
        execute = self.store.db.execute
        def fail_second(sql, args=()):
            if sql.startswith('DELETE FROM ground') and ids[-1] in args:
                raise RuntimeError('stop after first chunk')
            return execute(sql, args)
        with patch.object(self.store.db, 'execute', side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                self.store.sweep_ground(ids, combat.LOOT_OWNER)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), len(ids))
        self.store.sweep_ground(ids + [owned], combat.LOOT_OWNER)
        self.assertEqual(self.store.item(owned)['char_id'], self.cid)
        self.assertTrue(all(self.store.item(uid) is None for uid in ids))
        self.assertIsNone(self.store.trophy(ids[-2]))
        self.assertIsNotNone(self.store.trophy(ids[-1]))
        self.assertFalse(execute('SELECT 1 FROM ground').fetchone())

    def test_viewed_expiry_batches_reads_and_preserves_removal_order(self):
        self.room.loc.title = 'Test'
        self.rc.fighters = lambda: [self.fighter]
        rows = [self.ground() for _ in range(258)]
        bag = self.rc.loot[0]
        bag.uniqs.reverse()
        for uid in bag.uniqs[:-1]:
            bag.until[uid] = 0
        expected = bag.uniqs[:-1]
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as execute:
            self.rc.expire_bag(0)
        reads = [call for call in execute.call_args_list
                 if call.args[0].startswith('SELECT * FROM items')]
        self.assertEqual(len(reads), 2)
        self.assertEqual([r['uniq'] for r in self.fighter.ran_out], expected)
        self.assertEqual(bag.uniqs, [rows[0]['uniq']])

    def test_partial_expiry_keeps_original_bag_order(self):
        self.room.loc.title = 'Test'
        ids = [self.ground()['uniq'] for _ in range(80)]
        bag = self.rc.loot[0]
        for uid in ids[::2]:
            bag.until[uid] = 0
        self.rc.expire_bag(0)
        self.assertEqual(bag.uniqs, ids[1::2])
        self.assertEqual(set(bag.until), set(ids[1::2]))

    def test_special_ground_handlers_confirm_only_transferred_items(self):
        for pickup in (eden_ground.take, prison_armbands.pickup):
            with self.subTest(pickup=pickup.__module__):
                row = self.ground()
                pickup(self.fighter, self.rc.loot[0], [row], confirmed=True)
                ack, = [p for name, p in self.frames if name == 'cmdAck']
                self.assertEqual(ack, dict(res=inventory.RES_OK, loot_partial=0,
                                           loot_taken=[inventory.oid_of(row)]))
                self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
                self.assertNotIn(0, self.rc.loot)

    def test_special_ground_handlers_preserve_partial_receipt(self):
        for pickup in (eden_ground.take, prison_armbands.pickup):
            with self.subTest(pickup=pickup.__module__):
                row, reserved = self.ground(), self.ground()
                pickup(self.fighter, self.rc.loot[0], [row], partial=True,
                       confirmed=True, remaining=(reserved,))
                ack, = [p for name, p in self.frames if name == 'cmdAck']
                self.assertEqual(ack, dict(res=inventory.RES_OK, loot_partial=1,
                                           loot_taken=[inventory.oid_of(row)],
                                           loot_remaining=[inventory.oid_of(reserved)]))
                self.assertEqual(self.rc.loot[0].uniqs, [reserved['uniq']])
                self.pickup(reserved)

    def test_special_ground_pickup_closes_committed_empty_bag_even_if_ack_fails(self):
        for pickup in (eden_ground.take, prison_armbands.pickup):
            with self.subTest(pickup=pickup.__module__):
                row = self.ground()
                bag = self.rc.loot[0]
                with patch.object(self.fighter, 'ack', side_effect=RuntimeError('socket closed')):
                    with self.assertRaisesRegex(RuntimeError, 'socket closed'):
                        pickup(self.fighter, bag, [row])
                self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
                self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), [])
                self.assertNotIn(0, self.rc.loot)
                self.assertIn(('ss_loot', dict(s_status=0, hex=[0])), self.frames)

    def test_failed_ground_write_keeps_complete_stack_and_sends_only_refusal(self):
        row = self.give()
        with patch.object(self.store, 'lay_down', side_effect=RuntimeError('ground write failed')):
            self.assertTrue(self.drop(row))
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), [])
        self.assertEqual(self.rc.loot, {})
        self.assertEqual(self.frames, [('cmdAck', dict(
            res=inventory.RES_REFUSED, loot_error='Не удалось выбросить предмет. Попробуйте ещё раз.'))])
        self.assertEqual(self.store.clear_ground(combat.LOOT_OWNER), 0)
        self.assertEqual(self.store.item(row['uniq']), row)

    def test_success_commits_owner_and_location_before_ack_and_writes_ground_once(self):
        row = self.give()
        observed = []
        def send(command, **params):
            observed.append((command, self.store.item(row['uniq'])['char_id'],
                len(self.store.on_ground(combat.LOOT_OWNER)), getattr(self.store.db, '_atomic_depth', 0)))
            self.frames.append((command, params))
        self.sess.send = send
        with patch.object(self.store, 'lay_down', wraps=self.store.lay_down) as lay:
            self.assertTrue(self.drop(row))
        self.assertEqual(lay.call_count, 1)
        self.assertEqual(observed, [('cmdAck', combat.LOOT_OWNER, 1, 0)])
        saved = self.store.on_ground(combat.LOOT_OWNER)
        self.assertEqual([(r['uniq'], r['loc'], r['cell']) for r in saved], [(row['uniq'], 100, 0)])
        self.assertEqual(self.rc.loot[0].uniqs, [row['uniq']])
        self.assertEqual(self.frames[0], ('cmdAck', dict(res=inventory.RES_OK)))
        self.assertEqual(self.frames[1][0], 'ss_loot')

    def test_split_then_drop_one_preserves_other_and_replay_cannot_drop_twice(self):
        row = self.give()
        self.inv.ss_heap_c(dict(obj=inventory.oid_of(row), num=1))
        self.frames.clear()
        self.assertTrue(self.drop(row))
        self.assertTrue(self.drop(row))
        owned = self.store.items_of(self.cid)
        ground = self.store.items_of(combat.LOOT_OWNER)
        self.assertEqual([r['count'] for r in owned], [1])
        self.assertEqual([r['count'] for r in ground], [1])
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 1)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'],
                         [inventory.RES_OK, inventory.RES_NOT_FOUND])

    def test_committed_drop_survives_ack_delivery_failure_and_publishes_ground(self):
        row = self.give(source=4796)
        attempted = []
        def fail_ack(command, **params):
            attempted.append((command, params))
            raise OSError('ACK transport failed')
        self.sess.send = fail_ack
        with self.assertRaises(OSError):
            self.drop(row)
        self.assertEqual(attempted, [('cmdAck', dict(res=inventory.RES_OK))])
        self.assertEqual(self.store.item(row['uniq'])['char_id'], combat.LOOT_OWNER)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 1)
        self.assertEqual(self.rc.loot[0].uniqs, [row['uniq']])
        self.assertIn(row['uniq'], self.rc.loot[0].until)
        self.assertEqual(self.frames, [('ss_loot', dict(s_status=1, hex=[0]))])

    def test_new_ground_bag_is_complete_and_armed_before_broadcast_can_fail(self):
        row = self.give(source=4796)
        armed, observed = [], []
        self.rc.arm_bag = lambda bag: armed.append(bag.cell)
        def fail_broadcast(frame):
            bag = self.rc.loot[0]
            observed.append((frame, bag.uniqs[:], dict(bag.until), armed[:]))
            raise OSError('ground broadcast failed')
        self.room.broadcast = fail_broadcast
        with self.assertRaises(OSError):
            self.drop(row)
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_OK))])
        self.assertEqual(len(observed), 1)
        frame, serials, until, timers = observed[0]
        self.assertEqual(frame, ('ss_loot', dict(s_status=1, hex=[0])))
        self.assertEqual(serials, [row['uniq']])
        self.assertGreater(until[row['uniq']], time.time())
        self.assertEqual(timers, [0])
        self.assertEqual(self.store.item(row['uniq'])['char_id'], combat.LOOT_OWNER)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 1)

    def test_uncertain_commit_closes_without_success_and_preserves_committed_ground(self):
        row = self.give()
        raw = self.store.db.raw
        class LostCommitReply:
            def commit(self):
                raw.commit()
                raise RuntimeError('commit completed, response lost')
            def rollback(self):
                raw.rollback()
        with patch.object(type(self.store.db), 'raw', property(lambda _db: LostCommitReply())):
            self.assertTrue(self.drop(row))
        self.assertTrue(self.sess.closed)
        self.assertEqual(self.frames, [])
        self.assertEqual(self.rc.loot, {})
        self.assertEqual(self.store.item(row['uniq'])['char_id'], combat.LOOT_OWNER)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 1)
        self.assertEqual(self.store.clear_ground(combat.LOOT_OWNER), 0)

    def test_heir_room_keeps_existing_ground_destination(self):
        row = self.give()
        heir_room = NS(loc=NS(id=101), broadcast=self.frames.append)
        heir = self.rc.heir = self.make_room_combat(heir_room)
        self.drop(row)
        saved = self.store.on_ground(combat.LOOT_OWNER)
        self.assertEqual(saved[0]['loc'], 101)
        self.assertEqual(self.rc.loot, {})
        self.assertEqual(heir.loot[0].uniqs, [row['uniq']])

    def test_gold_equipment_still_cannot_be_voluntarily_dropped(self):
        row = self.give(count=1, source=26075)
        self.drop(row)
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), [])
        self.assertEqual(self.rc.loot, {})
        self.assertEqual(self.frames, [('cmdAck', dict(
            res=inventory.RES_REFUSED, loot_error='Этот предмет нельзя оставить на земле.'))])

    def test_partial_five_gold_ingot_drop_keeps_existing_policy_and_exact_counts(self):
        row = self.give(source=4796)
        self.inv.ss_heap_c(dict(obj=inventory.oid_of(row), num=1))
        self.frames.clear()
        self.drop(row)
        self.assertEqual([r['count'] for r in self.store.items_of(self.cid)], [1])
        self.assertEqual([r['count'] for r in self.store.items_of(combat.LOOT_OWNER)], [1])
        self.assertEqual(self.frames[0], ('cmdAck', dict(res=inventory.RES_OK)))

    def test_forged_oid_refused_before_ordinary_pickup(self):
        for field in ('type_id', 'root'):
            with self.subTest(field=field):
                row = self.ground()
                before = self.store.on_ground(combat.LOOT_OWNER)
                claimed = dict(row)
                claimed[field] += 1
                combat.Fighter.ss_upd(self.fighter,
                    dict(s_status=1, obj=inventory.oid_of(claimed)))
                self.assertEqual(self.store.item(row['uniq']), row)
                self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), before)
                self.assertIn(row['uniq'], self.rc.loot[0].uniqs)
                self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_NOT_FOUND))])
                self.frames.clear()

    def test_pickup_failure_never_publishes_success_or_removes_ground_cache(self):
        row = self.ground()
        with patch.object(self.store, 'pick_up', side_effect=RuntimeError('pickup failed')):
            self.assertTrue(self.pickup(row))
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(self.rc.loot[0].uniqs, [row['uniq']])
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 1)
        self.assertEqual(self.frames, [('cmdAck', dict(
            res=inventory.RES_REFUSED, loot_error='Не удалось забрать добычу. Попробуйте ещё раз.'))])

    def test_pickup_commits_before_success_and_closes_bag_after_the_ack(self):
        row = self.ground()
        observed = []
        def send(command, **params):
            observed.append((command, self.store.item(row['uniq'])['char_id'],
                len(self.store.on_ground(combat.LOOT_OWNER)), getattr(self.store.db, '_atomic_depth', 0)))
            self.frames.append((command, params))
        self.sess.send = send
        self.pickup(row)
        self.assertEqual(observed, [('cmdAck', self.cid, 0, 0)])
        self.assertEqual([command for command, _params in self.frames], ['cmdAck', 'ss_loot'])
        self.assertEqual(self.frames[-1][1]['s_status'], 0)
        self.assertEqual(self.rc.loot, {})

    def test_committed_pickup_closes_empty_ground_bag_even_when_ack_fails(self):
        row = self.ground()
        attempted = []
        def fail_ack(command, **params):
            attempted.append((command, params))
            raise OSError('ACK transport failed')
        self.sess.send = fail_ack
        with self.assertRaises(OSError):
            self.pickup(row)
        self.assertEqual(attempted, [('cmdAck', dict(res=inventory.RES_OK))])
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
        self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), [])
        self.assertEqual(self.rc.loot, {})
        self.assertEqual(self.frames, [('ss_loot', dict(s_status=0, hex=[0]))])

    def test_batched_ground_reads_keep_bag_order_and_missing_serials(self):
        first, second = self.ground(), self.ground()
        ids = [second['uniq']] + list(range(-255, 0)) + [first['uniq']]
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as read:
            result = combat._ground_items(self.store, ids)
            self.assertEqual(read.call_count, 2)
        self.assertEqual(result, [second] + [None] * 255 + [first])
        with combat.storage.atomic(self.store.db):
            with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as read:
                self.assertEqual(combat._ground_items(self.store, ids, lock=True), result)
                self.assertEqual([uid for call in read.call_args_list for uid in call.args[1]],
                                 sorted(ids))

    def test_bulk_pickup_batches_snapshot_and_recheck_and_keeps_receipt_order(self):
        rows = [self.ground() for _ in range(12)]
        self.rc.loot[0].uniqs.reverse()
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as read:
            combat.Fighter.ss_upd(self.fighter, dict(s_status=3, partial=1, confirm_loot=1))
        queries = [call for call in read.call_args_list
                   if call.args[0].startswith('SELECT * FROM items WHERE uniq IN')]
        self.assertEqual(len(queries), 2)
        self.assertEqual(self.frames[0][1]['loot_taken'],
                         [inventory.oid_of(row) for row in reversed(rows)])
        self.assertFalse(self.rc.loot)
        self.assertTrue(all(self.store.item(row['uniq'])['char_id'] == self.cid for row in rows))

    def test_large_player_drop_rolls_back_and_retries_under_sqlite_variable_limit(self):
        db = self.store.db
        if hasattr(db.raw, 'setlimit'):
            db.raw.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 999)
        self.inv.carry_limit = lambda: 1_000_000
        rows = [self.ground(1) for _ in range(1000)]
        ids = [row['uniq'] for row in rows]
        # Both the ground metadata and the other player's audit snapshots
        # exceed the old SQLite limit. Receipts follow bag order, not lock order.
        db.execute("UPDATE ground SET drop_owner = ?, drop_reason = 'manual'", (7,))
        self.rc.loot[0].uniqs.reverse()
        self.store.update_item(ids[-1], char_id=7)
        with self.assertRaisesRegex(ValueError, 'no longer available'):
            self.store.pick_up(ids, self.cid, inventory.BAG)
        self.assertFalse(self.inv.rows())
        self.assertEqual(db.execute('SELECT COUNT(*) FROM ground').fetchone()[0], len(ids))
        self.assertEqual(db.execute('SELECT COUNT(*) FROM transfer_log').fetchone()[0], 0)
        self.assertEqual(self.store.item(ids[-1])['char_id'], 7)

        self.store.update_item(ids[-1], char_id=combat.LOOT_OWNER)
        combat.Fighter.ss_upd(self.fighter, dict(s_status=3, partial=1, confirm_loot=1))
        self.assertEqual(self.frames[0], ('cmdAck', dict(
            res=inventory.RES_OK, loot_partial=0,
            loot_taken=[inventory.oid_of(row) for row in reversed(rows)])))
        self.assertFalse(self.rc.loot)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM ground').fetchone()[0], 0)
        self.assertCountEqual([row['uniq'] for row in self.inv.rows()], ids)
        audit = db.execute("SELECT items_json FROM transfer_log WHERE channel='ground_pickup'"
                           " AND from_char=? AND to_char=? ORDER BY id", (7, self.cid)).fetchall()
        self.assertEqual([json.loads(row[0])[0]['uniq'] for row in audit], ids)

    def test_confirmed_bulk_disconnect_preserves_exact_stacks_on_reopen(self):
        rows = [self.ground(3), self.ground(17)]
        ids = [inventory.oid_of(row) for row in rows]
        def disconnect(command, **params):
            self.assertEqual(command, 'cmdAck')
            self.assertEqual(params['loot_partial'], 0)
            self.assertCountEqual(params['loot_taken'], ids)
            self.assertFalse(self.store.on_ground(combat.LOOT_OWNER))
            raise BrokenPipeError('lost pickup receipt')
        self.sess.send = disconnect
        request = dict(s_status=3, partial=1, confirm_loot=1)
        with self.assertRaises(BrokenPipeError):
            combat.Fighter.ss_upd(self.fighter, request)
        self.assertNotIn(0, self.rc.loot)
        reopened = inventory.Inventory(self.sess, self.store)
        self.assertEqual([reopened.find(oid)['count'] for oid in ids], [3, 17])
        self.frames.clear()
        self.sess.send = lambda cmd, **p: self.frames.append((cmd, p))
        combat.Fighter.ss_upd(self.fighter, request)
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_NOT_FOUND))])
        self.assertEqual([reopened.find(oid)['count'] for oid in ids], [3, 17])

    def test_shared_bag_stale_bulk_snapshot_is_atomic_for_both_protocols(self):
        aid, _ = self.store.register('second-ground', 'test-only')
        other, _ = self.store.create_character(aid, 'GroundSecond', 0, '1')
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                first, second = self.ground(4), self.ground(9)
                bag = self.rc.loot[0]
                snapshot = self.fighter.session_items()
                self.store.pick_up([second['uniq']], other, inventory.BAG)
                bag.uniqs.remove(second['uniq'])
                self.fighter.take(bag, snapshot, all_items=True, confirmed=confirmed)
                self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_NOT_FOUND))])
                self.assertEqual(self.store.item(first['uniq']), first)
                self.frames.clear()
                request = dict(s_status=3)
                if confirmed:
                    request.update(partial=1, confirm_loot=1)
                combat.Fighter.ss_upd(self.fighter, request)
                ack = dict(res=inventory.RES_OK)
                if confirmed:
                    ack.update(loot_partial=0, loot_taken=[inventory.oid_of(first)])
                self.assertEqual(self.frames[0], ('cmdAck', ack))
                self.assertEqual(self.store.item(first['uniq'])['char_id'], self.cid)
                self.assertEqual(self.store.item(second['uniq'])['char_id'], other)
                self.assertFalse(self.store.on_ground(combat.LOOT_OWNER))

    def test_take_all_second_ground_delete_failure_rolls_back_rows_and_expired_cards(self):
        first, second = self.ground(), self.ground()
        expired = dict(first, uniq=99999)
        self.fighter.ran_out = [expired]
        execute = self.store.db.execute
        def fail_second(sql, args=()):
            if sql.startswith('DELETE FROM ground') and tuple(args) == (second['uniq'],):
                raise RuntimeError('second ground write failed')
            return execute(sql, args)
        with patch.object(self.store.db, 'execute', side_effect=fail_second):
            self.pickup()
        self.assertEqual(self.store.item(first['uniq']), first)
        self.assertEqual(self.store.item(second['uniq']), second)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 2)
        self.assertEqual(self.rc.loot[0].uniqs, [first['uniq'], second['uniq']])
        self.assertEqual(self.fighter.ran_out, [expired])
        self.assertEqual(self.frames, [('cmdAck', dict(
            res=inventory.RES_REFUSED, loot_error='Не удалось забрать добычу. Попробуйте ещё раз.'))])

    def test_take_all_expired_card_removal_follows_committed_success(self):
        first, second = self.ground(), self.ground()
        self.fighter.ran_out = [dict(first, uniq=99999)]
        original = self.inv.push_status
        def push(row, status):
            self.assertEqual(status, 0)
            self.assertEqual(self.store.item(first['uniq'])['char_id'], self.cid)
            self.assertEqual(self.store.item(second['uniq'])['char_id'], self.cid)
            self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), [])
            self.assertEqual(self.frames[0], ('cmdAck', dict(res=inventory.RES_OK)))
            original(row, status)
        with patch.object(self.inv, 'push_status', side_effect=push):
            self.pickup()
        self.assertEqual(self.fighter.ran_out, [])
        self.assertEqual([command for command, _params in self.frames],
                         ['cmdAck', 'ss_obj_status', 'ss_loot'])

    def test_store_stale_last_uid_rolls_back_earlier_pickup(self):
        first, second = self.ground(), self.ground()
        self.store.update_item(second['uniq'], char_id=7)
        with self.assertRaises(ValueError):
            self.store.pick_up([first['uniq'], second['uniq']], self.cid, inventory.BAG)
        self.assertEqual(self.store.item(first['uniq']), first)
        self.assertEqual(self.store.item(second['uniq'])['char_id'], 7)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM ground').fetchone()[0], 2)

    def test_store_duplicate_serial_cannot_claim_twice(self):
        row = self.ground()
        with self.assertRaises(ValueError):
            self.store.pick_up([row['uniq'], row['uniq']], self.cid, inventory.BAG)
        self.assertEqual(self.store.item(row['uniq']), row)
        self.assertEqual(len(self.store.on_ground(combat.LOOT_OWNER)), 1)

    def test_stale_ground_window_cannot_reclaim_another_players_item(self):
        row = self.ground()
        self.store.pick_up([row['uniq']], 7, inventory.BAG)
        self.pickup(row)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], 7)
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_NOT_FOUND))])

    def test_uncertain_pickup_commit_closes_without_success_and_cannot_replay(self):
        row = self.ground()
        raw = self.store.db.raw
        class LostCommitReply:
            def commit(self):
                raw.commit()
                raise RuntimeError('commit completed, response lost')
            def rollback(self):
                raw.rollback()
        with patch.object(type(self.store.db), 'raw', property(lambda _db: LostCommitReply())):
            self.pickup(row)
        self.assertTrue(self.sess.closed)
        self.assertEqual(self.frames, [])
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)
        self.assertEqual(self.store.on_ground(combat.LOOT_OWNER), [])
        with self.assertRaises(ValueError):
            self.store.pick_up([row['uniq']], 7, inventory.BAG)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.cid)


if __name__ == '__main__':
    run_cases(GroundTransfers)
