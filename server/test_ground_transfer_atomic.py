"""Voluntary ground transfers preserve items across failed persistence."""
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
        def take(bag, rows, all_items=False, partial=False):
            if partial:
                return combat.Fighter.take(self.fighter, bag, rows, all_items=all_items, partial=True)
            if all_items:
                return combat.Fighter.take(self.fighter, bag, rows, all_items=True)
            return combat.Fighter.take(self.fighter, bag, rows)
        self.fighter.take = take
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

    def ground(self, count=2, source=None):
        row = self.give(count, source)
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
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])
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
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])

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
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])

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

    def test_take_all_leaves_claimed_douglas_gold_and_collects_other_items(self):
        self.room.players = []
        ordinary = self.ground()
        gold = self.ground(1, source=7620)
        self.store.db.execute('INSERT INTO account_loot_rewards (uniq,source) VALUES (?,2103)',
                              (gold['uniq'],))
        self.store.db.execute('INSERT INTO account_loot_claims (account_id,source)'
                              ' SELECT account_id,2103 FROM characters WHERE id=?', (self.cid,))
        self.store.db.commit()
        self.frames.clear()
        # A legacy client cannot safely accept a partial success.
        self.pickup()
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])
        self.assertEqual(self.store.item(ordinary['uniq'])['char_id'], 0)
        self.frames.clear()
        combat.Fighter.ss_upd(self.fighter, dict(s_status=3, partial=1))
        self.assertEqual(self.store.item(ordinary['uniq'])['char_id'], self.cid)
        self.assertEqual(self.store.item(gold['uniq'])['char_id'], 0)
        self.assertEqual(self.rc.loot[0].uniqs, [gold['uniq']])
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_OK,
            loot_partial=1, loot_taken=[inventory.oid_of(ordinary)]))])

    def test_take_all_claims_at_most_one_of_two_fresh_douglas_rewards(self):
        self.room.players = []
        first, second = self.ground(1, source=7620), self.ground(1, source=7620)
        for row in (first, second):
            self.store.db.execute('INSERT INTO account_loot_rewards (uniq,source) VALUES (?,2103)',
                                  (row['uniq'],))
        self.store.db.commit()
        self.frames.clear()
        combat.Fighter.ss_upd(self.fighter, dict(s_status=3, partial=1))
        self.assertEqual(self.store.item(first['uniq'])['char_id'], self.cid)
        self.assertEqual(self.store.item(second['uniq'])['char_id'], 0)
        self.assertEqual(self.rc.loot[0].uniqs, [second['uniq']])
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_OK,
            loot_partial=1, loot_taken=[inventory.oid_of(first)]))])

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
        self.assertEqual(self.frames, [('cmdAck', dict(res=inventory.RES_REFUSED))])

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
