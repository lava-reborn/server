"""Shared warehouse boxes follow durable availability, not personal quest marks."""
import logging
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
logging.disable(logging.CRITICAL)

import accounts
import bosses
import combat
import events
import holdings
import progression
import quests
import rooms
import server
import storage
import world
from testkit import run_cases


class WarehouseBoxReads(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        aid, _ = self.store.register('box-reader', 'password')
        self.cid, _ = self.store.create_character(aid, 'BoxReader', 0, '1')
        self.clan = self.store.clan_create(self.cid, 'Read clan', 'read-clan', '', None)
        self.site = holdings.site('wh_sever')
        self.now = datetime(2026, 12, 3, 19, 5, tzinfo=bosses.ZONE).timestamp()
        self.day = events.day_start(self.now)

    def available(self):
        statements = []
        self.store.db.raw.set_trace_callback(statements.append)
        try:
            result = holdings.box_available(self.store, self.site, self.day, self.now)
        finally:
            self.store.db.raw.set_trace_callback(None)
        self.assertEqual(len(statements), 1, statements)
        self.assertTrue(statements[0].startswith('SELECT '), statements)
        return result

    def own(self, since):
        self.store.holding_set(self.site.key, self.clan, 'admin', when=since)

    def claim(self, day):
        self.store.db.execute(
            'INSERT INTO clan_holding_claims (site, day, clan_id, char_id, at)'
            ' VALUES (?, ?, ?, ?, ?)',
            (self.site.key, day, self.clan, self.cid, self.now))

    def test_one_read_covers_missing_expired_current_and_deleted_owners(self):
        boundary = holdings.warehouse_reset_at(self.now)
        self.assertFalse(self.available())
        self.own(boundary - 1)
        self.assertFalse(self.available())
        self.store.db.execute('UPDATE clan_holdings SET since = ? WHERE site = ?',
                              (boundary, self.site.key))
        self.assertTrue(self.available())
        self.store.db.execute('DELETE FROM clans WHERE id = ?', (self.clan,))
        self.assertFalse(self.available())

    def test_claim_changes_are_visible_and_reads_do_not_commit_a_rollback(self):
        self.own(holdings.warehouse_reset_at(self.now))
        self.assertTrue(self.available())
        with self.assertRaisesRegex(RuntimeError, 'rollback claim'):
            with storage.atomic(self.store.db):
                self.claim(self.day)
                self.assertFalse(self.available())
                raise RuntimeError('rollback claim')
        self.assertTrue(self.available())
        self.claim(self.day - 86400)
        self.assertTrue(self.available())
        self.claim(self.day)
        self.assertFalse(self.available())


class WarehouseBoxVisibility(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='warehouse-box-')
        self.addCleanup(self.tmp.cleanup)
        self.path = str(Path(self.tmp.name) / 'state.sqlite')
        self.store = accounts.Store(self.path)
        self.addCleanup(lambda: self.store.close())
        self.enterContext(patch.object(server, 'STORE', self.store))
        self.wall = datetime(2026, 12, 3, 19, 5, tzinfo=bosses.ZONE).timestamp()
        self.clock = self.wall
        self.enterContext(patch.object(events.time, 'time', lambda: self.wall))
        self.enterContext(patch.object(bosses, 'clock', lambda: self.clock))
        self.enterContext(patch.dict(events._LOCAL_QUEST_WINDOWS, {}, clear=True))
        self.aid, _ = self.store.register('box-head', 'password')
        self.cid, _ = self.store.create_character(self.aid, 'BoxHead', 0, '1')
        self.clan = self.store.clan_create(self.cid, 'Box clan', 'box-clan', '', None,
                                         when=self.wall - 3 * 86400)
        self.site = holdings.site('wh_sever')
        self.sessions = []

    def own(self, site=None):
        site = site or self.site
        return self.store.holding_set(site.key, self.clan, 'admin',
                                      when=holdings.warehouse_reset_at(self.clock) + 1)

    def room(self, site=None):
        site = site or self.site
        room = rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types())
        self.assertEqual(self.boxes(room, site), [], 'No static duplicate before event reconciliation')
        return room, combat.room_combat(room, self.store)

    def boxes(self, room, site=None):
        return [(eid, npc) for eid, npc in room.npcs.items()
                if npc.type_id == (site or self.site).box]

    def player(self, room):
        writer = NS(write=lambda _: None, get_extra_info=lambda *_: None,
                    is_closing=lambda: False, close=lambda: None)
        sess = server.Session(writer, 'warehouse-box')
        sess.char_id, sess.char = self.cid, progression.Character.load(self.store, self.cid)
        for skill in sess.char.skill:
            skill[0] = self.site.min_level
        sess.char.recalc()
        sess.char.save(self.store)
        sess.active, sess.account = self.store.character(self.cid), {'id': self.aid}
        sess.loc, sess.room = room.loc, room
        sess.pos = next(cell for cell, ty in room.loc.spawns if ty == self.site.box)
        sess.live_cell = lambda: sess.pos
        frames = []
        sess.send = lambda cmd, **p: frames.append((cmd, p))
        sess.answer = lambda text: sess.send('answer', text=text)
        room.players[sess] = True
        self.sessions.append(sess)
        self.addCleanup(sess.combat.cancel_timers)
        return sess, frames

    def observer(self, room):
        frames = []
        class Viewer:
            pid = 1234567
            writer = NS(is_closing=lambda: False)
            def send(self, command, **params):
                frames.append((command, params))
            def send_npc_info(self, eid):
                frames.append(('npc_info', {'id': eid}))
        viewer = Viewer()
        room.players[viewer] = True
        return frames

    def ready(self):
        self.own()
        room, rc = self.room()
        sess, frames = self.player(room)
        events.keep(rc)
        [(eid, _)] = self.boxes(room)
        frames.clear()
        index = quests.given_by(self.site.box).index(self.site.gold_quest)
        sess.cmd_q_st(dict(mob=eid, q_idx=index))
        self.assertEqual([p['res'] for n, p in frames if n == 'cmdAck'], [0])
        qid = next(row['q_id'] for row in self.store.quests(self.cid)
                   if row['type'] == self.site.gold_quest)
        frames.clear()
        return sess, frames, room, rc, eid, qid

    def test_all_seven_native_boxes_use_the_city_edges_without_static_duplicates(self):
        for site in holdings.sites().values():
            if site.kind != 'warehouse':
                continue
            with self.subTest(site=site.key):
                self.own(site)
                room, rc = self.room(site)
                for h, m, sec, expected in (
                        (18, 59, 59, 0), (19, 0, 0, 1), (19, 14, 59, 1),
                        (19, 15, 0, 0),
                        (19, 59, 59, 0), (20, 0, 0, 0)):
                    self.clock = datetime(2026, 12, 3, h, m, sec, tzinfo=bosses.ZONE).timestamp()
                    events.keep(rc)
                    self.assertEqual(len(self.boxes(room, site)), expected, (site.key, h, m, sec))
                self.clock = self.wall

    def test_shared_visibility_needs_a_current_owner_but_not_viewers_personal_rights(self):
        room, rc = self.room()
        frames = self.observer(room)  # Not a member and not even a character record.
        events.keep(rc)
        self.assertEqual(self.boxes(room), [])
        self.own()
        events.keep(rc)
        [(first, _)] = self.boxes(room)
        self.assertIn(('lch', {'newUser': first, 'pos': room.npcs[first].cell,
                               'rtype': room.npcs[first].root}), frames)
        self.store.holding_clear(self.site.key, 'admin')
        events.keep(rc)
        self.assertEqual(self.boxes(room), [])
        self.assertIn(('lch', {'lostUser': first}), frames)
        self.own()
        events.keep(rc)
        self.assertNotEqual(self.boxes(room)[0][0], first)

    def test_successful_native_hand_in_removes_box_after_commit_for_everyone_and_never_replays(self):
        s, frames, room, rc, eid, qid = self.ready()
        other = self.observer(room)
        original = self.store.finish_quest
        def finish(*args, **kwargs):
            self.assertGreater(self.store.db._atomic_depth, 0)
            self.assertIn(eid, room.npcs)
            self.assertNotIn(('lch', {'lostUser': eid}), other)
            return original(*args, **kwargs)
        with patch.object(self.store, 'finish_quest', finish):
            s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertIsNone(self.store.quest(qid))
        self.assertTrue(self.store.holding_gold_claimed(self.site.key, s.day_start()))
        self.assertEqual(self.boxes(room), [])
        self.assertIn(('lch', {'lostUser': eid}), frames)
        self.assertIn(('lch', {'lostUser': eid}), other)
        s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        events.keep(rc)
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertEqual([p['res'] for n, p in frames if n == 'cmdAck'], [0, server.RES_NO_SUCH])
        self.assertEqual(self.boxes(room), [])

    def test_owner_reward_has_no_level_gate_but_still_checks_authority(self):
        s, frames, room, rc, eid, qid = self.ready()
        for level in (0, 1, 7, 13, 17):
            for skill in s.char.skill:
                skill[0] = level
            s.char.recalc()
            self.assertTrue(s.quest_available(quests.get(self.site.gold_quest)))
        s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertTrue(self.store.holding_gold_claimed(self.site.key, s.day_start()))

    def test_reward_rollback_keeps_the_same_box_and_allows_exactly_one_retry(self):
        s, frames, room, rc, eid, qid = self.ready()
        other = self.observer(room)
        original = s.inv.give_pieces
        def fail(*args):
            original(*args)
            raise RuntimeError('grant failed after reservation')
        with patch.object(s.inv, 'give_pieces', fail):
            s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(self.boxes(room)[0][0], eid)
        self.assertNotIn(('lch', {'lostUser': eid}), other)
        self.assertFalse(self.store.holding_gold_claimed(self.site.key, s.day_start()))
        self.assertEqual(s.inv.bag_pieces(), {})
        self.assertIsNotNone(self.store.quest(qid))
        s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertEqual(self.boxes(room), [])

    def test_postcommit_ack_failure_still_hides_box_from_other_players(self):
        s, frames, room, rc, eid, qid = self.ready()
        other = self.observer(room)
        with patch.object(s, 'send', side_effect=OSError('ACK transport lost')):
            with self.assertRaises(OSError):
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.boxes(room), [])
        self.assertIn(('lch', {'lostUser': eid}), other)

    def test_refresh_failure_during_ack_error_logs_and_preserves_the_original_error(self):
        s, frames, room, rc, eid, qid = self.ready()
        other = self.observer(room)
        with patch.object(s, 'send', side_effect=OSError('original ACK transport error')), \
                patch.object(events, 'keep', side_effect=RuntimeError('secondary DB refresh error')), \
                patch.object(server.log, 'exception') as logged:
            with self.assertRaisesRegex(OSError, 'original ACK transport error'):
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        logged.assert_called_once()
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertIsNone(self.store.quest(qid))
        events.keep(rc)  # The next successful tick reconciles the committed claim.
        self.assertEqual(self.boxes(room), [])
        self.assertIn(('lch', {'lostUser': eid}), other)

    def test_a_refresh_error_without_an_original_error_is_not_hidden(self):
        s, frames, room, rc, eid, qid = self.ready()
        with patch.object(events, 'keep', side_effect=RuntimeError('refresh DB error')):
            with self.assertRaisesRegex(RuntimeError, 'refresh DB error'):
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertIsNone(self.store.quest(qid))
        events.keep(rc)
        self.assertEqual(self.boxes(room), [])

    def test_lost_commit_reply_reconciles_durable_claim_before_reconnect(self):
        s, frames, room, rc, eid, qid = self.ready()
        other = self.observer(room)
        raw = self.store.db.raw
        def lost_reply():
            raw.commit()
            raise ConnectionError('COMMIT reply lost')
        proxy = NS(commit=lost_reply, rollback=raw.rollback)
        with patch.object(type(self.store.db), 'raw', property(lambda _db: proxy)), \
                patch.object(s, 'close'):
            s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(self.boxes(room), [])
        self.assertIn(('lch', {'lostUser': eid}), other)
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertIsNone(self.store.quest(qid))

    def test_restart_and_empty_room_preserve_claim_then_next_window_requires_new_owner(self):
        s, frames, room, rc, eid, qid = self.ready()
        s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.store.close()
        self.store = accounts.Store(self.path)
        server.STORE = self.store
        loaded, loaded_rc = self.room()
        events.keep(loaded_rc)
        self.assertEqual(self.boxes(loaded), [])
        self.wall += 86400
        self.clock += 86400
        events.keep(loaded_rc)
        self.assertEqual(self.boxes(loaded), [], 'An expired holder cannot make tomorrow\'s box appear')
        holdings.reset_warehouse(loaded_rc)
        self.own()
        events.keep(loaded_rc)
        self.assertEqual(len(self.boxes(loaded)), 1)
        self.assertFalse(self.store.holding_gold_claimed(self.site.key, events.day_start(self.wall)))

    def test_box_now_opens_only_local_fifteen_minutes_and_cannot_reopen_a_claimed_box(self):
        self.clock = datetime(2026, 12, 3, 12, tzinfo=bosses.ZONE).timestamp()
        self.own()
        room, rc = self.room()
        s, frames = self.player(room)
        events.keep(rc)
        self.assertEqual(self.boxes(room), [])
        with patch.object(server, 'CHEATS', True):
            self.assertIn('15 минут', s.admin_warehouse_reward())
            [(first, _)] = self.boxes(room)
            self.wall += 900
            events.keep(rc)
            self.assertEqual(self.boxes(room), [])
            self.assertIn('15 минут', s.admin_warehouse_reward())
        [(eid, _)] = self.boxes(room)
        self.assertNotEqual(eid, first)
        qid = self.store.take_quest(self.cid, self.site.gold_quest, {}, True)
        s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertEqual(s.inv.bag_pieces(), {7620: 3})
        self.assertEqual(self.boxes(room), [])
        with patch.object(server, 'CHEATS', True):
            self.assertIn('уже забрали', s.admin_warehouse_reward())
        self.assertEqual(self.boxes(room), [])


if __name__ == '__main__':
    run_cases(WarehouseBoxReads, WarehouseBoxVisibility)
