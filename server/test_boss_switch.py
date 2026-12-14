"""Account boss-damage locks: SQLite persistence, session gates and neutral HUD.

No sockets or server process: real Store/Session/Fighter methods run in process.
Only transport, scene loading and unrelated warehouse bookkeeping are stubbed.
"""
import asyncio
import copy
import logging
import os
import random
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

from testkit import run_cases
import accounts
import boss_switch
import combat
import device_guard
import effects
import event_access
import holdings
import mobs
import names
from protocol import decode
import progression
import rooms
import server
import storage


class Writer:
    def __init__(self):
        self.frames = []
        self.closed = False

    def write(self, data):
        self.frames.append(decode(data[:-1]))

    def close(self):
        self.closed = True


class Audience:
    def __init__(self, sessions):
        self.sessions = sessions
        self.scans = 0

    def __iter__(self):
        self.scans += 1
        return iter(self.sessions)


class BossSwitch(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch.object(logging.getLogger('lava'), 'disabled', True))
        self.store = accounts.Store.temporary()
        self.addCleanup(self.store.close)
        self.enterContext(patch.object(server, 'STORE', self.store))
        self.online = rooms.Directory()
        self.sessions = set()
        self.enterContext(patch.object(server, 'ONLINE', self.online))
        self.enterContext(patch.object(server, 'SESSIONS', self.sessions))
        self.enterContext(patch.dict(boss_switch.PENDING, clear=True))
        self.epoch = 1700000000.
        self.enterContext(patch.object(boss_switch.time, 'time', side_effect=lambda: self.epoch))
        self.owner, _ = self.store.register('boss-owner', 'local-test')
        self.other_owner, _ = self.store.register('boss-peer', 'local-test')
        self.first, _ = self.store.create_character(self.owner, 'BossFirst', 0, '1')
        self.alt, _ = self.store.create_character(self.owner, 'BossAlt', 0, '1')
        self.peer, _ = self.store.create_character(self.other_owner, 'BossPeer', 0, '1')
        for cid in (self.first, self.alt, self.peer):
            self.store.save_character_state(cid, kit=1)
        self.created = []
        self.s = self.session(self.owner, self.first)

    async def asyncTearDown(self):
        for session in self.created:
            manager = getattr(session, 'effects', None)
            if manager is not None:
                manager.close()
            session.combat.cancel_timers()

    def session(self, owner, char_id=None):
        session = server.Session(Writer(), 'local-test')
        session.account = dict(self.store.account_by_id(owner))
        session.hash = session.account['hash']
        session.characters = [dict(row) for row in self.store.characters(owner)]
        boss_switch.bind(self.store, session)
        if char_id is not None:
            session.char_id = char_id
            session.active = dict(self.store.character(char_id))
            session.char = progression.Character.load(self.store, char_id)
            session.combat.amax_sent = session.character().ap_ceiling
            session.combat.ap = 20
            session.effects = effects.Effects(session)
        # Refusal ordering is tested without starting presence/room teardown.
        def closed(*args, **kwargs):
            session.closed = True
            session.writer.close()
        session.close = Mock(side_effect=closed)
        self.created.append(session)
        return session

    def room(self, session=None, loc_id=34, key=None):
        session = session or self.s
        room = NS(loc=NS(id=loc_id), key=loc_id if key is None else key)
        room.combat = NS(room=room)
        session.loc, session.room = room.loc, room
        return room

    def target(self, type_id=2103):
        return mobs.Mob(500, type_id, 0)

    def hit(self, session=None, target=None, hp=1, sp=0):
        session = session or self.s
        self.room(session)
        target = target or self.target()
        combat.RoomCombat.apply_damage(session.combat.rc, session.combat, target, hp, sp)
        return target

    def shown(self, session=None):
        session = session or self.s
        return [p['effects'] for name, p in session.writer.frames if name == 'e_list'][-1]

    def lock(self, owner=None):
        return self.store.boss_switch_lock(self.owner if owner is None else owner)

    def identity(self, session, device='a'*32, ip='192.0.2.1', *, policy=None):
        session.device_id, session.effective_ip = device, ip
        session.via_gateway = bool(device)
        boss_switch.bind(self.store, session, policy or server.DEVICE_GUARD, history=True)
        return session

    async def test_successful_login_records_trusted_identity_and_failed_login_does_not(self):
        sess = self.session(self.owner)
        sess.account = None
        sess.peer_ip = '172.17.0.2'
        sess.cmd_hello(dict(client_ip='203.0.113.1', device='b'*32))
        self.assertTrue(sess.via_gateway)
        sess.cmd_login(dict(hash='incorrect'))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM login_history').fetchone()['n'], 0)
        sess.cmd_login(dict(hash=accounts.credential('boss-owner', 'local-test')))
        row = dict(self.store.db.execute('SELECT * FROM login_history').fetchone())
        self.assertEqual((row['account_id'], row['ip'], row['device_id'], row['via_gateway']),
                         (self.owner, '203.0.113.1', 'b'*32, 1))
        self.assertTrue(sess.logged_in)
        sess.cmd_hello(dict(client_ip='203.0.113.2', device='c'*32))
        self.assertEqual((sess.effective_ip, sess.device_id), ('203.0.113.1', 'b'*32))
        sess.cmd_login(dict(hash=accounts.credential('boss-owner', 'local-test')))
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM login_history').fetchone()['n'], 1)

    async def test_direct_flash_cannot_spoof_gateway_device_or_ip(self):
        sess = self.session(self.owner)
        sess.account = None
        sess.peer_ip = '203.0.113.5'
        sess.cmd_hello(dict(client_ip='203.0.113.6', device='b'*32))
        self.assertFalse(sess.via_gateway)
        self.assertEqual((sess.effective_ip, sess.device_id), ('203.0.113.5', ''))

    async def test_failed_second_authentication_cannot_rebind_previous_character_list(self):
        sess = self.session(self.owner)
        sess.cmd_login(dict(hash=accounts.credential('boss-owner', 'local-test')))
        self.assertTrue(sess.characters)
        with patch.object(self.store, 'boss_switch_lock', side_effect=RuntimeError('backend unavailable')):
            with self.assertRaises(RuntimeError):
                sess.cmd_login(dict(hash=accounts.credential('boss-peer', 'local-test')))
        self.assertIsNone(sess.account)
        self.assertFalse(sess.characters)
        self.assertFalse(sess.logged_in)
        sess.load_character = Mock()
        sess.cmd_selPers(dict(num=0))
        sess.load_character.assert_not_called()
        self.assertIsNone(sess.char_id)

    async def test_failed_scope_preparation_cannot_leave_an_authorized_cache_marker(self):
        self.identity(self.s)
        self.s.device_id = 'b'*32
        with patch.object(self.store, 'boss_scope_locks', side_effect=RuntimeError('backend unavailable')):
            with self.assertRaises(RuntimeError):
                boss_switch.bind(self.store, self.s, server.DEVICE_GUARD, history=True)
            self.assertFalse(hasattr(self.s, '_boss_keys'))
            with self.assertRaises(RuntimeError):
                boss_switch.restriction(self.store, self.s)
        # Recovery must load history again; a combat fallback cannot silently
        # replace failed historical keys with only the current device/IP.
        with self.assertRaises(RuntimeError):
            boss_switch.restriction(self.store, self.s)
        self.identity(self.s, 'b'*32)
        self.assertIsNone(boss_switch.restriction(self.store, self.s))

    async def test_retained_body_adopts_prepared_identity_without_repeating_sql(self):
        self.identity(self.s)
        fresh = self.identity(self.session(self.owner), 'b'*32, '203.0.113.8')
        self.s.device_id, self.s.effective_ip = fresh.device_id, fresh.effective_ip
        with patch.object(self.store, 'login_devices', side_effect=AssertionError('duplicate history read')), \
                patch.object(self.store, 'boss_scope_locks', side_effect=AssertionError('duplicate scope read')):
            boss_switch.adopt(self.store, self.s, fresh)
        self.assertEqual(self.s._boss_keys, fresh._boss_keys)
        self.assertIn(self.s, self.store._boss_sessions['device', 'b'*32])
        self.assertNotIn(fresh, self.store._boss_sessions['device', 'b'*32])

    async def test_retained_body_rejects_unverified_identity_before_changing_subscriptions(self):
        self.identity(self.s)
        fresh = self.identity(self.session(self.owner), 'b'*32, '203.0.113.8')
        original = (self.s._boss_identity, self.s._boss_primary, self.s._boss_keys)
        invalid = ((self.s, 'account', None), (fresh, 'account', None),
                   (fresh, 'account', dict(id=self.other_owner)),
                   (fresh, '_boss_preparation_failed', True))
        for actor, field, value in invalid:
            with self.subTest(field=field, value=value), patch.object(actor, field, value):
                with self.assertRaises(RuntimeError):
                    boss_switch.adopt(self.store, self.s, fresh)
            self.assertEqual((self.s._boss_identity, self.s._boss_primary, self.s._boss_keys), original)
            self.assertIn(self.s, self.store._boss_sessions['device', 'a'*32])
            self.assertIn(fresh, self.store._boss_sessions['device', 'b'*32])
        del fresh._boss_keys
        with self.assertRaises(RuntimeError):
            boss_switch.adopt(self.store, self.s, fresh)
        self.assertIn(self.s, self.store._boss_sessions['device', 'a'*32])

    async def test_real_damage_extends_three_scopes_in_one_write_without_history_queries(self):
        self.identity(self.s)
        sql = []
        self.store.db._db.set_trace_callback(sql.append)
        try:
            with patch.object(self.store, 'login_devices', side_effect=AssertionError('history in combat')):
                for i in range(10):
                    self.epoch += 1
                    self.hit(hp=i % 2, sp=1-i % 2)
        finally:
            self.store.db._db.set_trace_callback(None)
        self.assertEqual(sum(s.lstrip().upper().startswith('INSERT INTO BOSS_SWITCH_LOCKS') for s in sql), 10)
        self.assertEqual(sum(s.strip().upper() == 'COMMIT' for s in sql), 10)
        self.assertFalse([s for s in sql if s.lstrip().upper().startswith('SELECT')])
        self.assertEqual(len(self.store.boss_scope_locks(self.s._boss_primary, self.epoch)), 3)
        self.assertEqual(self.lock()['deadline'], self.epoch+180)
        self.assertEqual(sum(name == 'e_list' for name, _ in self.s.writer.frames), 1)

    async def test_renewals_refresh_native_timer_without_per_hit_lists_or_unsolicited_di(self):
        self.hit()
        manager = self.s.effects
        first = manager.status_timer
        self.epoch += 60
        self.hit()
        refresh = manager.status_timer
        self.assertTrue(first.cancelled())
        self.assertLessEqual(refresh.when(), asyncio.get_running_loop().time() + 1)
        for _ in range(10):
            self.epoch += .01
            self.hit()
            self.assertIs(manager.status_timer, refresh)
        self.assertEqual(sum(n == 'e_list' for n, _ in self.s.writer.frames), 1)
        self.assertFalse(any(n == 'e_di' for n, _ in self.s.writer.frames))
        callback, args = refresh._callback, refresh._args
        refresh.cancel()
        callback(*args)
        self.assertEqual(sum(n == 'e_list' for n, _ in self.s.writer.frames), 2)
        # Native EffectsFactory requests DI after the refreshed list. No
        # unsolicited DI can corrupt its request counter or clone timing.
        manager.dynamic(effects.BOSS_SWITCH_EFFECT)
        dynamic = [p for n, p in self.s.writer.frames if n == 'e_di'][-1]
        self.assertEqual(dynamic['time'], 0)
        self.assertIn(effects.BOSS_SWITCH_EFFECT, self.shown())
        expiry = manager.status_timer
        self.epoch += 180
        callback, args = expiry._callback, expiry._args
        expiry.cancel()
        callback(*args)
        self.assertNotIn(effects.BOSS_SWITCH_EFFECT, self.shown())
        self.assertIsNone(manager.status_timer)

    async def test_boss_timer_refresh_does_not_postpone_an_earlier_status_expiry(self):
        self.hit()
        self.s.combat.immobile_until = asyncio.get_running_loop().time() + .1
        self.s.effects.send_list()
        earlier = self.s.effects.status_timer
        self.epoch += 1
        self.hit()
        self.assertIs(self.s.effects.status_timer, earlier)
        self.assertFalse(earlier.cancelled())
        self.s.effects.pause()
        self.assertTrue(earlier.cancelled())

    async def test_shared_current_device_blocks_another_account_before_loading(self):
        self.identity(self.s)
        self.hit()
        other = self.identity(self.session(self.other_owner), ip='203.0.113.2')
        other.load_character = Mock()
        other.evict_other_account_sessions = Mock()
        other.cmd_selPers(dict(num=0))
        self.assertTrue(other.closed)
        other.load_character.assert_not_called()
        other.evict_other_account_sessions.assert_not_called()
        self.assertFalse(self.s.closed)

    async def test_historical_shared_device_blocks_phone_and_already_open_account(self):
        self.store.record_login(self.other_owner, self.epoch-86400, '203.0.113.7', 'a'*32, True)
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '203.0.113.8')
        self.hit()
        self.assertTrue(other.closed)
        fresh = self.identity(self.session(self.other_owner), 'c'*32, '203.0.113.9')
        self.assertTrue(fresh.refuse_boss_switch(self.peer))
        self.epoch += 180
        self.assertIsNone(boss_switch.restriction(self.store, fresh, self.peer))

    async def test_expired_history_does_not_close_open_window_or_extend_status(self):
        key = ('device', 'a'*32)
        self.store.record_login(self.other_owner, self.epoch-30*86400+10, '', key[1], True)
        self.identity(self.s)
        old = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '203.0.113.8')
        self.epoch += 10
        self.assertIn(key, boss_switch._live_keys(self.store, old, self.epoch))
        self.epoch += .01
        with patch.object(self.store, 'login_devices', side_effect=AssertionError('history in combat')):
            self.hit()
            self.assertFalse(old.closed)
            self.assertIsNone(boss_switch.restriction(self.store, old))
            self.assertEqual(boss_switch.deadline(self.store, old), 0)
            self.assertNotIn(old, self.store._boss_sessions[key])
        self.assertIn(key, self.s._boss_keys)

    async def test_repeat_history_refresh_extends_peer_and_survives_takeover(self):
        key = ('device', 'a'*32)
        self.store.record_login(self.other_owner, self.epoch-30*86400+1, '', key[1], True)
        old = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '203.0.113.8')
        self.store.record_login(self.other_owner, self.epoch, '', key[1], True)
        fresh = self.identity(self.session(self.other_owner), 'b'*32, '203.0.113.8')
        self.epoch += 2
        self.assertIn(key, boss_switch._live_keys(self.store, old, self.epoch))
        boss_switch.adopt(self.store, old, fresh)
        self.assertEqual(old._boss_history_until[key], self.epoch-2+30*86400)
        self.identity(self.s)
        self.hit()
        self.assertTrue(old.closed)

    async def test_history_outside_retention_does_not_link_another_account(self):
        self.store.record_login(self.other_owner, self.epoch-31*86400, '', 'a'*32, True)
        self.identity(self.s)
        self.hit()
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '203.0.113.8')
        self.assertIsNone(boss_switch.restriction(self.store, other))

    async def test_new_history_device_updates_an_older_open_window_before_next_boss_hit(self):
        self.identity(self.s)
        old = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '203.0.113.8')
        self.assertNotIn(('device', 'a'*32), old._boss_keys)
        self.store.record_login(self.other_owner, self.epoch, '192.0.2.1', 'a'*32, True)
        self.identity(self.session(self.other_owner), 'c'*32, '203.0.113.9')
        self.assertIn(('device', 'a'*32), old._boss_keys)
        self.hit()
        self.assertTrue(old.closed)

    async def test_new_history_link_to_an_already_locked_device_closes_old_window(self):
        self.identity(self.s)
        old = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '203.0.113.8')
        self.hit()
        self.assertFalse(old.closed)
        self.store.record_login(self.other_owner, self.epoch, '', 'a'*32, True)
        self.identity(self.session(self.other_owner), 'c'*32, '203.0.113.9')
        self.assertTrue(old.closed)

    async def test_ip_only_match_keeps_session_online_but_rejects_boss_damage(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.hit()
        self.assertFalse(other.closed)
        lock = boss_switch.restriction(self.store, other)
        self.assertEqual(lock['kind'], 'ip')
        self.assertFalse(other.refuse_boss_switch(self.peer))
        target = self.target()
        self.room(other)
        before = target.hp, target.sp_now()
        self.assertFalse(combat.RoomCombat.apply_damage(other.combat.rc, other.combat, target, 9999, 9999))
        self.assertEqual((target.hp, target.sp_now()), before)
        self.assertIsNone(self.lock(self.other_owner))
        self.assertEqual(sum(name == 'userMsg' for name, _ in other.writer.frames), 1)
        for i in range(20):
            combat.RoomCombat.apply_damage(other.combat.rc, other.combat, target, 10, 10)
        self.assertEqual(sum(name == 'userMsg' for name, _ in other.writer.frames), 1)
        ordinary = self.target(1)
        before = ordinary.hp
        combat.RoomCombat.apply_damage(other.combat.rc, other.combat, ordinary, 1, 0)
        self.assertEqual(ordinary.hp, before-1)

    async def test_boss_hit_never_allows_a_second_active_window_on_shared_ip(self):
        self.identity(self.s)
        self.hit()
        self.online.add(self.s)
        for command in ('selPers', 'actPlayer'):
            for device in ('', 'b'*32):
                with self.subTest(command=command, device=device):
                    other = self.identity(self.session(self.other_owner,
                        self.peer if command == 'actPlayer' else None), device)
                    other.load_character, other.enter_location = Mock(), Mock()
                    other.evict_other_account_sessions = Mock()
                    other.handle(command, dict(num=0))
                    self.assertTrue(other.closed)
                    self.assertIn(('sessionBlocked', dict(reason='device_in_use')), other.writer.frames)
                    other.load_character.assert_not_called()
                    other.enter_location.assert_not_called()
                    other.evict_other_account_sessions.assert_not_called()
                    self.assertFalse(self.s.closed)

    async def test_ip_only_login_after_disconnect_keeps_boss_lock_even_with_retained_body(self):
        self.identity(self.s)
        self.hit()
        self.online.add(self.s)
        self.s.closed = True
        for retained in (False, True):
            self.s.linger = object() if retained else None
            for command in ('selPers', 'actPlayer'):
                with self.subTest(retained=retained, command=command):
                    other = self.identity(self.session(self.other_owner,
                        self.peer if command == 'actPlayer' else None), 'b'*32)
                    other.load_character, other.restore = Mock(), Mock(return_value=None)
                    other.enter_location, other.evict_other_account_sessions = Mock(), Mock()
                    other.handle(command, dict(num=0))
                    self.assertFalse(other.closed)
                    other.enter_location.assert_called_once()
                    self.assertEqual(other.char_id, self.peer)
                    self.assertEqual(boss_switch.restriction(self.store, other)['kind'], 'ip')
                    target = self.target()
                    self.room(other)
                    before = target.hp, target.sp_now()
                    self.assertFalse(combat.RoomCombat.apply_damage(
                        other.combat.rc, other.combat, target, 9999, 9999))
                    self.assertEqual((target.hp, target.sp_now()), before)
                    self.assertEqual(self.lock()['deadline'], self.epoch+180)
                    other.closed = True
        self.s.linger = None

    async def test_four_account_windows_cannot_bypass_ip_guard_by_hitting_boss(self):
        self.identity(self.s, '')
        self.hit()
        self.online.add(self.s)
        for i in range(3):
            owner, _ = self.store.register('boss-window-%d' % i, 'local-test')
            self.store.create_character(owner, 'BossWindow%d' % i, 0, '1')
            other = self.identity(self.session(owner), '')
            other.load_character, other.enter_location = Mock(), Mock()
            other.cmd_selPers(dict(num=0))
            self.assertTrue(other.closed)
            self.assertIn(('sessionBlocked', dict(reason='device_in_use')), other.writer.frames)
            other.load_character.assert_not_called()
            other.enter_location.assert_not_called()
        self.assertFalse(self.s.closed)

    async def test_disconnected_boss_owner_still_blocks_same_device_before_loading(self):
        self.identity(self.s)
        self.hit()
        self.online.add(self.s)
        self.s.closed, self.s.linger = True, object()
        for command in ('selPers', 'actPlayer'):
            other = self.identity(self.session(self.other_owner,
                self.peer if command == 'actPlayer' else None), ip='203.0.113.7')
            other.load_character, other.enter_location = Mock(), Mock()
            other.handle(command, dict(num=0))
            self.assertTrue(other.closed)
            self.assertIn(('sessionBlocked', dict(reason='boss_switch_lock')), other.writer.frames)
            other.load_character.assert_not_called()
            other.enter_location.assert_not_called()
        self.s.linger = None

    async def test_whitelisted_shared_ip_allows_windows_but_not_shared_device_boss_switch(self):
        self.store.whitelist_add('ip', '192.0.2.0/24')
        self.identity(self.s)
        self.hit()
        self.online.add(self.s)
        other = self.identity(self.session(self.other_owner), 'b'*32)
        other.load_character, other.restore = Mock(), Mock(return_value=None)
        other.enter_location, other.evict_other_account_sessions = Mock(), Mock()
        other.cmd_selPers(dict(num=0))
        self.assertFalse(other.closed)
        other.enter_location.assert_called_once()
        self.assertIsNone(boss_switch.restriction(self.store, other))
        self.identity(other, 'a'*32)
        self.assertTrue(other.refuse_boss_switch(self.peer))

    async def test_boss_status_names_distinguish_owner_and_ip_only_without_sql_or_stat_changes(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.hit()
        for session, kind, text in (
                (self.s, effects.BOSS_SWITCH_EFFECT, 'Смена персонажа заблокирована'),
                (other, effects.BOSS_PARTICIPATION_EFFECT, 'Участие в бою с боссом ограничено')):
            with self.subTest(kind=kind):
                before = copy.deepcopy(session.effects.bonus)
                with patch.object(self.store.db, 'execute', side_effect=AssertionError('Status must not query SQL')):
                    session.effects.send_list()
                    self.assertEqual(self.shown(session), [kind])
                    session.combat.e_get_si(dict(type=kind))
                    static = [p for n, p in session.writer.frames if n == 'e_si'][-1]
                    self.assertTrue(names.known(static['name']))
                    self.assertEqual(effects.strings()[static['name']], text)
                    self.assertTrue(all(static[k] == 0 for k in (
                        'immob','stun','max_hp','max_sp','max_od','critical_probability','critical_evade','armor')))
                    self.epoch += 30
                    session.combat.e_get_di(dict(type=kind, mobi_id=0))
                    dynamic = [p for n, p in session.writer.frames if n == 'e_di'][-1]
                    self.assertEqual(dynamic['time'], (self.epoch-1700000000.)*1000)
                self.assertEqual(session.effects.bonus, before)
        self.epoch = 1700000180.
        for session in (self.s, other):
            session.effects.send_list()
            self.assertEqual(self.shown(session), [])
            self.assertIsNone(session.effects.status_timer)

    async def test_whitelist_exempts_only_ip_not_account_or_shared_device(self):
        self.store.whitelist_add('ip', '192.0.2.0/24')
        self.identity(self.s)
        self.hit()
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.assertIsNone(boss_switch.restriction(self.store, other))
        self.identity(other, 'a'*32)
        self.assertEqual(boss_switch.restriction(self.store, other)['kind'], 'strict')
        alternate = self.identity(self.session(self.owner, self.alt), 'c'*32)
        self.assertEqual(boss_switch.restriction(self.store, alternate)['kind'], 'strict')

    def assert_whitelisted_housemates_can_fight_independent_bosses(self, policy=None):
        policy = policy or server.DEVICE_GUARD
        first = self.identity(self.s, policy=policy)
        second = self.identity(self.session(self.other_owner, self.peer), 'b'*32, policy=policy)
        self.online.add(first)
        self.online.add(second)
        self.assertIsNone(policy.conflict(first, self.online, self.store))
        self.assertIsNone(policy.conflict(second, self.online, self.store))
        for session, loc, kind in ((first, 34, 2103), (second, 80, 269)):
            self.room(session, loc_id=loc)
            target = self.target(kind)
            before = target.hp
            combat.RoomCombat.apply_damage(session.combat.rc, session.combat, target, 1, 0)
            self.assertEqual(target.hp, before-1)
            self.assertFalse(session.closed)
            self.assertEqual(self.lock(session.account['id']),
                             dict(char_id=session.char_id, deadline=self.epoch+180))
        for session in (first, second):
            self.assertNotIn(('ip', '192.0.2.1'), session._boss_primary)
            self.assertIsNone(boss_switch.restriction(self.store, session))
            self.assertFalse(session.closed)
        self.assertEqual(self.store.boss_scope_locks([('ip', '192.0.2.1')], self.epoch), [])
        # A family exemption must not authorize the same device under a
        # different account, including when it is found only in history.
        self.store.record_login(self.other_owner, self.epoch-1000, '', 'a'*32, True)
        self.identity(second, 'b'*32, policy=policy)
        self.assertEqual(boss_switch.restriction(self.store, second)['kind'], 'strict')
        alternate = self.identity(self.session(self.owner, self.alt), 'c'*32, policy=policy)
        self.assertEqual(boss_switch.restriction(self.store, alternate)['kind'], 'strict')

    async def test_db_ip_whitelist_lets_housemates_fight_separate_bosses(self):
        self.store.whitelist_add('ip', '192.0.2.1')
        self.assert_whitelisted_housemates_can_fight_independent_bosses()

    async def test_db_login_whitelist_lets_housemates_fight_separate_bosses(self):
        for login in ('boss-owner', 'boss-peer'):
            self.store.whitelist_add('login', login)
        self.assert_whitelisted_housemates_can_fight_independent_bosses()

    async def test_env_ip_whitelist_lets_housemates_fight_separate_bosses(self):
        policy = device_guard.Policy(whitelist_ips=device_guard.parse_networks('192.0.2.1'))
        self.assert_whitelisted_housemates_can_fight_independent_bosses(policy)

    async def test_env_login_whitelist_lets_housemates_fight_separate_bosses(self):
        policy = device_guard.Policy(whitelist_logins=('boss-owner', 'boss-peer'))
        self.assert_whitelisted_housemates_can_fight_independent_bosses(policy)

    async def test_ipv6_prefix_and_mapped_ipv4_use_canonical_ip_keys(self):
        self.identity(self.s, ip='2001:db8:1:2::1')
        self.hit()
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32, '2001:db8:1:2::abcd')
        self.assertEqual(boss_switch.restriction(self.store, other)['kind'], 'ip')
        self.identity(other, 'b'*32, '2001:db8:1:3::abcd')
        self.assertIsNone(boss_switch.restriction(self.store, other))
        self.identity(self.s, ip='::ffff:192.0.2.5')
        self.hit()
        self.identity(other, 'b'*32, '192.0.2.5')
        self.assertEqual(boss_switch.restriction(self.store, other)['kind'], 'ip')

    async def test_live_battle_detection_excludes_schedule_and_reward_windows(self):
        boss = self.target()
        rc = self.damage_room(boss)
        self.assertFalse(boss_switch.live_battle(rc.room))
        boss.target = self.s.combat
        self.assertTrue(boss_switch.live_battle(rc.room))
        boss.target = None
        boss.capture_harm[self.first] = 1
        self.assertTrue(boss_switch.live_battle(rc.room))
        boss.capture_harm.clear()
        self.assertFalse(boss_switch.live_battle(rc.room))
        # A landed hit remains a battle even if a later XP/notification
        # callback failed before contribution credit or AI targeting.
        boss.hp -= 1
        self.assertTrue(boss_switch.live_battle(rc.room))
        boss.hp = boss.hp_max
        boss.sp -= 1
        self.assertTrue(boss_switch.live_battle(rc.room))

    async def test_offline_character_is_moved_before_scene_entry_and_chat_follows_gmap(self):
        boss = self.target()
        rc = self.damage_room(boss)
        boss.target = self.s.combat
        other = self.session(self.other_owner, self.peer)
        other.loc, other._boss_offline_anchor = rc.room.loc, 34
        other.leave_room = Mock()
        other.save_place, other.send_marks = Mock(), Mock()
        directory = NS(rooms={34: rc.room})
        with patch.object(server, 'GMAP', NS(enter=Mock())), \
                patch.object(server.world, 'cell_of', return_value=(10, 20)):
            self.assertTrue(boss_switch.entering(other, self.store, directory))
        frames = [name for name, _ in other.writer.frames]
        self.assertLess(frames.index('gmap'), frames.index('userMsg'))
        self.assertEqual((other.gx, other.gy, other.on_map), (10, 20, True))
        self.assertIsNone(self.lock(self.other_owner))
        # A normal map arrival is immediately eligible from the edge.
        other.on_map = False
        self.assertFalse(boss_switch.entering(other, self.store, directory))

    async def test_retained_body_is_not_an_offline_spawn_after_grace_or_reset(self):
        boss = self.target()
        rc = self.damage_room(boss)
        rc.room.players = {self.s: True}
        self.online.add(self.s)
        self.s.leave_restricted_location = Mock()
        for reset in (False, True):
            boss_switch.remember_disconnect(self.s)
            if reset:
                boss.reset()
            else:
                self.epoch += 301
            boss.target = self.s.combat
            self.s.closed, self.s.linger = True, Mock()
            incoming = self.session(self.owner)
            with patch.dict(server.ROOMS.rooms, {34: rc.room}), \
                    patch.object(event_access, 'denied', return_value=None), \
                    patch.object(server.travel, 'geo_id', return_value=0):
                incoming.cmd_selPers(dict(num=0))
            self.assertIs(incoming.resumed, self.s)
            self.assertTrue(self.s.presence_in_combat())
            self.s.leave_restricted_location.assert_not_called()
            self.assertIsNone(self.s._boss_offline_anchor)
            self.assertIn('lcall', [name for name, _ in self.s.writer.frames])

    async def test_disconnect_before_battle_does_not_grant_or_reuse_grace(self):
        boss = self.target()
        rc = self.damage_room(boss)
        directory = NS(rooms={34: rc.room})
        for previous in (False, True):
            with self.subTest(previous=previous):
                if previous:
                    boss.target = self.s.combat
                    boss_switch.remember_disconnect(self.s)
                    self.assertTrue(boss_switch.reconnect_allowed(self.s, rc.room))
                boss.target = None
                self.assertFalse(boss_switch.live_battle(rc.room))
                boss_switch.remember_disconnect(self.s)
                self.epoch += 180
                boss.target = self.s.combat
                fresh = self.session(self.owner, self.first)
                fresh.loc, fresh._boss_offline_anchor = rc.room.loc, 34
                fresh.leave_restricted_location = Mock()
                self.assertTrue(boss_switch.entering(fresh, self.store, directory))
                fresh.leave_restricted_location.assert_called_once()

    async def test_same_character_reconnect_grace_is_exact_and_bound_to_boss_cycle(self):
        boss = self.target()
        rc = self.damage_room(boss)
        boss.target = self.s.combat
        boss_switch.remember_disconnect(self.s)
        fresh = self.session(self.owner, self.first)
        fresh.loc, fresh._boss_offline_anchor = rc.room.loc, 34
        fresh.leave_restricted_location = Mock()
        directory = NS(rooms={34: rc.room})
        self.epoch += 299.999
        self.assertFalse(boss_switch.entering(fresh, self.store, directory))
        fresh.leave_restricted_location.assert_not_called()
        self.epoch += .001
        self.assertTrue(boss_switch.entering(fresh, self.store, directory))
        fresh.leave_restricted_location.assert_called_once()
        self.epoch -= 1
        fresh._boss_offline_anchor = 34
        boss.reset()
        boss.target = self.s.combat
        self.assertFalse(boss_switch.reconnect_allowed(fresh, rc.room))

    async def test_login_before_battle_and_unrelated_room_are_not_evicted(self):
        boss = self.target()
        rc = self.damage_room(boss)
        self.s._boss_offline_anchor = 34
        directory = NS(rooms={34: rc.room})
        self.s.leave_restricted_location = Mock()
        self.assertFalse(boss_switch.entering(self.s, self.store, directory))
        self.s.leave_restricted_location.assert_not_called()
        self.s.loc = NS(id=1)
        boss.target = self.s.combat
        self.assertFalse(boss_switch.entering(self.s, self.store, directory))

    async def test_soft_ip_lock_prevents_entry_to_live_boss_but_not_idle_room(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.hit()
        boss = self.target()
        rc = self.damage_room(boss)
        other.loc, other._boss_offline_anchor = rc.room.loc, None
        other.leave_restricted_location = Mock()
        directory = NS(rooms={34: rc.room})
        self.assertFalse(boss_switch.entering(other, self.store, directory))
        boss.target = self.s.combat
        self.assertTrue(boss_switch.entering(other, self.store, directory))
        self.assertIn('3 мин 00 сек', other.leave_restricted_location.call_args.args[1])
        self.epoch += 180
        self.assertFalse(boss_switch.entering(other, self.store, directory))

    async def test_scope_write_failure_blocks_related_accounts_and_retries_original_deadline(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), ip='203.0.113.7')
        with patch.object(self.store, 'extend_boss_scope_locks', side_effect=storage.CommitError('down')):
            self.hit()
        self.assertEqual(boss_switch.restriction(self.store, other)['kind'], 'strict')
        self.epoch += 60
        self.identity(self.s)
        rows = self.store.boss_scope_locks(self.s._boss_primary, self.epoch)
        self.assertEqual(len(rows), 3)
        self.assertEqual({row['deadline'] for row in rows}, {1700000180.})
        self.assertFalse(boss_switch.PENDING)

    async def test_scoped_unknown_commit_cannot_authorize_another_character_or_restart_deadline(self):
        self.identity(self.s)
        with patch.object(self.store, 'extend_boss_scope_locks', side_effect=storage.CommitError('down')), \
                patch.object(self.store, 'boss_scope_locks', side_effect=RuntimeError('unreadable')):
            self.hit()
        self.assertEqual(len(boss_switch.PENDING), 3)
        self.assertTrue(all(row['char_id'] is None for row in boss_switch.PENDING.values()))
        self.assertEqual({row['retry_char_id'] for row in boss_switch.PENDING.values()}, {self.first})
        self.epoch += 60
        self.identity(self.s)
        self.assertIsNone(boss_switch.restriction(self.store, self.s))
        self.assertEqual({r['deadline'] for r in self.store.boss_scope_locks(self.s._boss_primary, self.epoch)},
                         {1700000180.})
        self.assertFalse(boss_switch.PENDING)

    async def test_scoped_commit_acknowledgement_loss_retries_idempotently(self):
        self.identity(self.s)
        write = self.store.extend_boss_scope_locks
        def uncertain(*args):
            write(*args)
            raise storage.CommitError('acknowledgement lost')
        with patch.object(self.store, 'extend_boss_scope_locks', side_effect=uncertain):
            self.hit()
        self.epoch += 60
        self.identity(self.s)
        self.assertEqual({r['deadline'] for r in self.store.boss_scope_locks(self.s._boss_primary, self.epoch)},
                         {1700000180.})
        self.assertFalse(boss_switch.PENDING)

    async def test_failed_refusal_notification_does_not_allow_damage(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.hit()
        boss = self.target()
        before = boss.hp, boss.sp_now()
        with patch.object(other, 'answer', side_effect=OSError('writer failed')):
            self.hit(other, boss, hp=99999, sp=99999)
        self.assertEqual((boss.hp, boss.sp_now()), before)

    async def test_blocked_melee_does_not_send_hit_award_xp_or_spend_wear(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.hit()
        target = self.target()
        rc = self.damage_room(target)
        other.room, other.loc, other.pos = rc.room, rc.room.loc, 0
        other.combat.c_ap = Mock()
        with patch.object(combat.Fighter, 'reject_event_action', return_value=False), \
                patch.object(other.combat, 'award_xp') as xp:
            other.combat.strike_now(target, target.cell, (5, 5), None, 5)
        xp.assert_not_called()
        self.assertFalse(any(call.args[0][0] == 'caHit' for call in rc.room.broadcast.call_args_list))

    async def test_free_aim_and_penetrating_bullets_cannot_damage_or_credit_locked_boss(self):
        self.identity(self.s)
        other = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        self.hit()
        target = self.target()
        rc = self.damage_room(target)
        other.room, other.loc, other.pos = rc.room, rc.room.loc, 0
        gun = combat.Weapon(num_shots=3, dmin=10, dmax=10, opt_lo=0, opt_hi=10,
                            max_range=10, piercing=1, cone=0, crit=0, skill=None, spec=None, through=True)
        with patch.object(rc, 'bodies', return_value={target.eid: target}), \
                patch.object(combat, 'flight', return_value=([target], None)), \
                patch.object(holdings, 'defender_friendly', return_value=False):
            pairs, struck = rc.resolve(other.combat, None, target.cell, gun, 3)
        self.assertEqual(len(pairs), 3)
        self.assertEqual(struck, {})
        self.assertFalse(any(fates for _, fates in pairs))

    async def test_seeded_mixed_accounts_match_independent_lock_and_damage_model(self):
        self.identity(self.s)
        alternate = self.identity(self.session(self.owner, self.alt), 'c'*32, '192.0.2.2')
        peer = self.identity(self.session(self.other_owner, self.peer), 'b'*32)
        actors = [self.s, alternate, peer]
        keys = {
            self.first: [('account', str(self.owner)), ('device', 'a'*32), ('ip', '192.0.2.1')],
            self.alt: [('account', str(self.owner)), ('device', 'c'*32), ('ip', '192.0.2.2')],
            self.peer: [('account', str(self.other_owner)), ('device', 'b'*32), ('ip', '192.0.2.1')],
        }
        all_keys = sorted({key for row in keys.values() for key in row})
        for seed in (3, 17, 91, 405):
            rng = random.Random(seed)
            self.epoch += 10000
            model = {}
            for step in range(200):
                self.epoch += rng.choice([0, .001, 1, 17, 59, 180])
                actor = rng.choice(actors)
                cid = actor.char_id
                foreign = [(key, model[key]) for key in keys[cid] if key in model
                           and model[key][1] > self.epoch and model[key][0] != cid]
                strict = [entry for entry in foreign if entry[0][0] != 'ip']
                expected_kind = 'strict' if strict else 'ip' if foreign else None
                actual = boss_switch.restriction(self.store, actor)
                self.assertEqual(actual['kind'] if actual else None, expected_kind, (seed, step))
                hp, sp = rng.choice([(0, 0), (1, 0), (0, 2), (3, 4)])
                boss = self.target()
                before = boss.hp, boss.sp_now()
                self.hit(actor, boss, hp=hp, sp=sp)
                applied = expected_kind is None and hp+sp > 0
                self.assertEqual((before[0]-boss.hp, before[1]-boss.sp_now()),
                                 (hp, sp) if applied else (0, 0), (seed, step))
                if applied:
                    for key in keys[cid]:
                        old = model.get(key)
                        model[key] = (old[0] if old and old[1] > self.epoch else cid,
                                      max(self.epoch+180, old[1] if old else 0))
                actual_rows = {(row['scope_kind'], row['scope_key']):
                               (row['char_id'], row['deadline'])
                               for row in self.store.boss_scope_locks(all_keys, self.epoch)}
                expected_rows = {key: value for key, value in model.items() if value[1] > self.epoch}
                self.assertEqual(actual_rows, expected_rows, (seed, step))

    async def test_real_configured_camp_warehouse_and_base_bosses_only(self):
        camp = event_access.configured(34)
        warehouse = next(site for site in holdings.sites().values() if site.kind == 'warehouse')
        base = next(site for site in holdings.sites().values() if site.kind == 'base')
        for loc, kind in ((camp.anchor, next(iter(camp.bosses))),
                          (warehouse.loc, warehouse.boss), (base.loc, base.boss)):
            with self.subTest(loc=loc):
                room = self.room(loc_id=loc)
                self.assertTrue(boss_switch.event_boss(room, self.target(kind)))
                boss_switch.damaged(self.s.combat, self.target(kind), 1)
                self.assertEqual(self.lock()['deadline'], self.epoch + 180)
                self.epoch += 10
        for room, target in ((self.room(loc_id=34), self.target(1)),
                             (self.room(loc_id=1), self.target(2103)),
                             (self.room(loc_id=34, key='private-camp'), self.target()),
                             (self.room(loc_id=warehouse.loc), self.target(1040)),
                             (self.room(loc_id=base.loc), self.target(918))):
            with self.subTest(room=room.loc.id, target=target.type_id):
                before = self.lock()
                self.assertFalse(boss_switch.event_boss(room, target))
                boss_switch.damaged(self.s.combat, target, 10)
                self.assertEqual(self.lock(), before)

    async def test_damage_tracking_matrix_preserves_generic_actor_room_and_target_contracts(self):
        class UntrackedTarget:
            def __init__(self, kind, forbid_metadata):
                self.is_player = kind == 'player'
                self.kind = 1 if kind == 'ordinary' else 2103
                self.forbid_metadata = forbid_metadata
                self.pools = [5, 3]
                self.apply_damage = Mock(wraps=self.take_damage)

            @property
            def hp(self):
                raise AssertionError('untracked HP snapshot')

            @property
            def type_id(self):
                if self.forbid_metadata:
                    raise AssertionError('untracked target metadata')
                return self.kind

            def sp_now(self):
                raise AssertionError('untracked SP snapshot')

            def take_damage(self, hp, sp):
                self.pools = [max(0, self.pools[0]-hp), max(0, self.pools[1]-sp)]
                return self.pools[0] == 0

        actor_kinds = ('npc', 'detached_player', 'unauthenticated', 'training', 'authenticated')
        room_kinds = ('none', 'no_loc', 'geometry_only', 'native_loc_no_key', 'private', 'public')
        cases = 0
        for actor_kind in actor_kinds:
            for room_kind in room_kinds:
                for target_kind in ('ordinary', 'boss', 'player'):
                    with self.subTest(actor=actor_kind, room=room_kind, target=target_kind):
                        room = {
                            'none': None,
                            'no_loc': NS(),
                            'geometry_only': NS(loc=NS(width=20, height=20)),
                            'native_loc_no_key': NS(loc=NS(id=34)),
                            'private': NS(loc=NS(id=34), key='private-camp'),
                            'public': NS(loc=NS(id=34), key=34),
                        }[room_kind]
                        rc = combat.RoomCombat.__new__(combat.RoomCombat)
                        rc.room = room
                        if room is not None:
                            room.combat = rc
                        self.s.room = room
                        if actor_kind == 'authenticated':
                            actor = self.s.combat
                        else:
                            actor = NS(is_player=actor_kind != 'npc', rc=rc, store=self.store)
                            if actor_kind in ('unauthenticated', 'training'):
                                actor.sess = NS(char_id=self.first,
                                                account=None if actor_kind == 'unauthenticated' else dict(id=self.owner),
                                                training_ground=object() if actor_kind == 'training' else None)
                        eligible = (actor_kind == 'authenticated' and room_kind == 'public'
                                    and target_kind == 'boss')
                        policy_needed = (actor_kind == 'authenticated' and room_kind == 'public'
                                         and target_kind != 'player')
                        if eligible:
                            target = self.target()
                            target.hp, target.sp = 5, 3
                            with patch.object(target, 'apply_damage', wraps=target.apply_damage) as native_damage:
                                self.assertTrue(rc.apply_damage(actor, target, 5, 3))
                            native_damage.assert_called_once_with(5, 3)
                            self.assertEqual((target.hp, target.sp), (0, 0))
                            self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))
                        else:
                            target = UntrackedTarget(target_kind, forbid_metadata=not policy_needed)
                            sql = []
                            self.store.db._db.set_trace_callback(sql.append)
                            try:
                                with patch.object(event_access, 'configured', wraps=event_access.configured) as policy:
                                    self.assertTrue(rc.apply_damage(actor, target, 5, 3))
                                    boss_switch.damaged(actor, target, 8)
                                    if not policy_needed:
                                        policy.assert_not_called()
                            finally:
                                self.store.db._db.set_trace_callback(None)
                            target.apply_damage.assert_called_once_with(5, 3)
                            self.assertEqual(target.pools, [0, 0])
                            self.assertEqual(sql, [])
                        cases += 1
        self.assertEqual(cases, 90)

    async def test_hp_sp_and_combined_damage_extend_from_last_actual_loss(self):
        for elapsed, hp, sp in ((0, 7, 0), (40, 0, 9), (100, 4, 6)):
            self.epoch = 1700000000. + elapsed
            self.hit(hp=hp, sp=sp)
            self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch + 180))
            self.assertEqual(self.s.boss_switch_until, self.epoch + 180)
        self.assertTrue(boss_switch.blocked(self.store, self.owner, self.alt, at=self.epoch+179.999))
        self.assertIsNone(boss_switch.blocked(self.store, self.owner, self.alt, at=self.epoch+180))

    async def test_zero_negative_depleted_target_and_training_clone_do_not_extend(self):
        self.hit()
        before = self.lock()
        self.epoch += 50
        self.hit(hp=0)
        self.hit(hp=-1)
        target = self.target()
        target.hp = target.sp = 0
        self.hit(target=target)
        self.s.training_ground = object()
        self.hit(hp=100)
        self.s.training_ground = None
        self.assertEqual(self.lock(), before)

    async def test_xp_accounting_alone_does_not_create_or_refresh_a_lock(self):
        self.room()
        target = self.target()
        self.s.combat.award_xp(progression.SHOOTING, None, 10, target)
        self.assertIsNone(self.lock())
        self.hit()
        before = self.lock()
        self.epoch += 30
        self.s.combat.award_xp(progression.SHOOTING, None, 10, target)
        self.assertEqual(self.lock(), before)

    async def test_selected_session_relogin_cannot_rebind_identity_or_future_boss_damage(self):
        self.s.hash = accounts.credential('boss-owner', 'local-test')
        identity = (self.s.account, self.s.hash, self.s.char_id, self.s.char,
                    self.s.active, self.s.characters, self.s.combat)
        for supplied_hash in (accounts.credential('boss-peer', 'local-test'),
                              'invalid-relogin-credential'):
            with self.subTest(supplied_hash=supplied_hash), \
                    patch.object(self.store, 'by_credential',
                                 side_effect=AssertionError('selected session must not authenticate again')) as lookup:
                self.s.cmd_login(dict(hash=supplied_hash))
                lookup.assert_not_called()
                self.assertEqual(self.s.writer.frames[-1], ('cmdAck', dict(res=1)))
                self.assertIs(self.s.account, identity[0])
                self.assertEqual(self.s.hash, identity[1])
                self.assertEqual(self.s.char_id, identity[2])
                self.assertIs(self.s.char, identity[3])
                self.assertIs(self.s.active, identity[4])
                self.assertIs(self.s.characters, identity[5])
                self.assertIs(self.s.combat, identity[6])
        self.hit()
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))
        self.assertIsNone(self.lock(self.other_owner))

    async def test_only_actual_pool_loss_is_reported_and_lethal_return_survives_db_failure(self):
        self.room()
        target = self.target()
        target.hp, target.sp = 5, 2
        with patch.object(boss_switch, 'damaged', wraps=boss_switch.damaged) as damaged, \
                patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('down')):
            killed = combat.RoomCombat.apply_damage(self.s.combat.rc, self.s.combat, target, 999, 999)
        self.assertTrue(killed)
        self.assertEqual((target.hp,target.sp), (0,0))
        damaged.assert_called_once_with(self.s.combat, target, 7)
        self.assertEqual(boss_switch.PENDING[self.owner]['deadline'], self.epoch+180)

    async def test_landed_damage_and_lethal_return_survive_status_notification_failure(self):
        self.room()
        target = self.target()
        target.hp = 5
        with patch.object(self.s, 'boss_switch_updated', side_effect=OSError('writer failed')):
            killed = combat.RoomCombat.apply_damage(self.s.combat.rc, self.s.combat, target, 5, 0)
        self.assertTrue(killed)
        self.assertEqual(target.hp, 0)
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))

    def damage_room(self, target):
        room = self.room()
        room.loc.width, room.loc.height, room.loc.title = 20, 20, 'Damage fixture'
        room.loc.war, room.loc.obstacles = True, set()
        room.ws = False
        room.broadcast = Mock()
        rc = combat.RoomCombat.__new__(combat.RoomCombat)
        rc.room, rc.store, rc.mobs = room, self.store, {target.eid:target}
        room.combat = rc
        self.s.pos, target.cell = 0, 1
        rc.hit_landed = Mock()
        rc.push_vitals = Mock()
        rc.after_hostile = Mock()
        rc.kill = Mock()
        return rc

    async def test_native_ranged_burst_locks_before_vital_notification_failure(self):
        target = self.target()
        target.hp, target.sp = 10, 10
        rc = self.damage_room(target)
        rc.resolve = Mock(return_value=([(None, [(target,2,3,False)])], {target:[2,3,1,10]}))
        rc.push_vitals.side_effect = OSError('notification failed')
        result = rc.burst(self.s.combat, target, target.cell, NS(num_shots=1), 1)
        self.assertEqual(result, (2,3,1,False))
        self.assertEqual((target.hp,target.sp), (8,7))
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))

    async def test_ordinary_native_burst_accepts_detached_shooter_without_extra_sp_snapshots(self):
        target = self.target(1)
        target.hp, target.sp = 10, 10
        rc = self.damage_room(target)
        rc.resolve = Mock(return_value=([(None, [(target,2,3,False)])], {target:[2,3,1,10]}))
        detached = NS(is_player=True, eid=12345, cell=0)  # Deliberately no sess.
        with patch.object(target, 'sp_now', side_effect=AssertionError('ordinary SP snapshot')) as snapshot, \
                patch.object(self.store, 'character', side_effect=AssertionError('owner lookup')) as lookup, \
                patch.object(self.store, 'extend_boss_switch_lock', side_effect=AssertionError('ordinary lock')) as extend:
            result = rc.burst(detached, target, target.cell, NS(num_shots=1), 1)
        self.assertEqual(result, (2,3,1,False))
        self.assertEqual((target.hp,target.sp), (8,7))
        snapshot.assert_not_called()
        lookup.assert_not_called()
        extend.assert_not_called()
        self.assertIsNone(self.lock())

    async def test_native_melee_locks_before_xp_failure_and_still_finalizes_lethal_hit(self):
        target = self.target()
        target.hp = 5
        rc = self.damage_room(target)
        rc.melee_critical = Mock(return_value=False)
        rc.melee_damage = Mock(return_value=(5,0))
        self.s.combat.c_ap = Mock()
        with patch.object(combat.Fighter, 'reject_event_action', return_value=False), \
                patch.object(combat.Fighter, 'commit_animation', return_value=0), \
                patch.object(combat, 'roll', return_value=True), \
                patch.object(holdings, 'contribution_member', return_value=holdings.CONTRIBUTION_UNSET), \
                patch.object(self.s.combat, 'award_xp', side_effect=RuntimeError('XP failed')):
            with self.assertRaisesRegex(RuntimeError, 'XP failed'):
                self.s.combat.strike_now(target, target.cell, (5,5), None, 5)
        self.assertEqual(target.hp, 0)
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))
        rc.kill.assert_called_once()
        self.assertIs(rc.kill.call_args.args[0], target)
        self.assertIsNone(self.s.combat.held_stats)

    async def test_each_damaging_account_gets_its_own_deadline(self):
        self.hit()
        peer = self.session(self.other_owner, self.peer)
        self.epoch += 17
        self.hit(peer, sp=5, hp=0)
        self.assertEqual(self.lock()['deadline'], 1700000180.)
        self.assertEqual(self.lock(self.other_owner), dict(char_id=self.peer, deadline=1700000197.))
        self.assertFalse(peer.closed)

    async def test_unauthenticated_actor_damages_eligible_boss_without_owner_lookup_or_lock(self):
        self.s.account = None
        target = self.target()
        before = target.hp
        with patch.object(self.store, 'character', side_effect=AssertionError('unauthenticated owner lookup')) as lookup, \
                patch.object(self.store, 'extend_boss_switch_lock', side_effect=AssertionError('unauthenticated lock')) as extend:
            self.hit(target=target)
            # Existing warehouse fixtures carry a lightweight sess with no combat.
            detached = NS(is_player=True, sess=NS(char_id=self.first), store=self.store,
                          rc=NS(room=self.s.room))
            boss_switch.damaged(detached, target, 1)
        lookup.assert_not_called()
        extend.assert_not_called()
        self.assertEqual(target.hp, before-1)
        self.assertIsNone(self.lock())
        self.assertIsNone(self.lock(self.other_owner))

    async def test_zero_loss_on_eligible_boss_does_not_create_lock(self):
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=AssertionError('zero-loss lock')) as extend:
            self.hit(hp=0,sp=0)
        extend.assert_not_called()
        self.assertIsNone(self.lock())
        self.assertEqual(self.s.boss_switch_until, 0)

    async def test_active_extensions_skip_foreign_audience_scans_and_extra_sql_queries(self):
        self.hit()
        peer = self.session(self.other_owner, self.peer)
        audience = Audience((self.s,peer))
        sql = []
        self.store.db._db.set_trace_callback(sql.append)
        try:
            with patch.object(server,'SESSIONS',audience), patch.object(server,'ONLINE',audience), \
                    patch.object(self.store,'character',side_effect=AssertionError('extra owner query')) as lookup, \
                    patch.object(self.store,'boss_switch_lock',side_effect=AssertionError('extra lock query')) as read:
                for _ in range(10):
                    self.epoch += 1
                    self.hit()
        finally:
            self.store.db._db.set_trace_callback(None)
        self.assertEqual(audience.scans, 0)
        lookup.assert_not_called()
        read.assert_not_called()
        self.assertEqual(sum(s.lstrip().upper().startswith('INSERT INTO BOSS_SWITCH_LOCKS') for s in sql),10)
        self.assertEqual(sum(s.strip().upper()=='COMMIT' for s in sql),10)
        self.assertFalse([s for s in sql if s.lstrip().upper().startswith('SELECT')])
        self.assertEqual(self.lock()['deadline'],self.epoch+180)
        self.assertFalse(peer.closed)

    async def test_expired_boundary_zero_hit_does_not_relock_but_real_hit_rescans_loaded_alt(self):
        self.hit()
        self.epoch = self.s.boss_switch_until
        alternate = self.session(self.owner,self.alt)
        audience = Audience((self.s,alternate))
        with patch.object(server,'SESSIONS',audience), patch.object(server,'ONLINE',audience):
            self.hit(hp=0,sp=0)
            self.assertEqual(audience.scans,0)
            self.assertFalse(alternate.closed)
            self.assertIsNone(boss_switch.blocked(self.store,self.owner,self.alt))
            self.hit()
        self.assertEqual(audience.scans,0)
        self.assertTrue(alternate.closed)
        self.assertFalse(self.s.closed)
        self.assertEqual(self.lock()['deadline'],self.epoch+180)

    async def test_alternate_preloaded_during_active_fastpath_still_cannot_enter(self):
        self.hit()
        alternate = self.session(self.owner,self.alt)
        self.sessions.add(alternate)
        self.epoch += 1
        self.hit()
        alternate.evict_other_account_sessions = Mock()
        alternate.enter_location = Mock()
        alternate.cmd_actPlayer({})
        alternate.evict_other_account_sessions.assert_not_called()
        alternate.enter_location.assert_not_called()
        self.assertTrue(alternate.closed)
        self.assertFalse(self.s.closed)

    async def test_alternate_selection_is_refused_before_owner_eviction_or_loading(self):
        self.hit()
        newcomer = self.session(self.owner)
        self.online.by_char[self.first] = self.s
        self.s.evict_replaced = Mock()
        newcomer.evict_other_account_sessions = Mock()
        newcomer.load_character = Mock()
        newcomer.enter_location = Mock()
        slot = next(row['slot'] for row in newcomer.characters if row['id'] == self.alt)
        newcomer.cmd_selPers(dict(num=slot))
        self.assertTrue(newcomer.closed)
        newcomer.evict_other_account_sessions.assert_not_called()
        newcomer.load_character.assert_not_called()
        newcomer.enter_location.assert_not_called()
        self.s.evict_replaced.assert_not_called()
        self.assertFalse(self.s.closed)
        frames = dict(newcomer.writer.frames)
        self.assertEqual(frames['sessionBlocked']['reason'], 'boss_switch_lock')
        self.assertIn('3:00', frames['kickban']['reason'])

    async def test_same_character_selection_retains_the_normal_login_path(self):
        self.hit()
        newcomer = self.session(self.owner)
        newcomer.evict_other_account_sessions = Mock()
        newcomer.load_character = Mock()
        newcomer.restore = Mock(return_value=None)
        newcomer.enter_location = Mock()
        slot = next(row['slot'] for row in newcomer.characters if row['id'] == self.first)
        with patch.object(server.DEVICE_GUARD, 'conflict', return_value=None):
            newcomer.cmd_selPers(dict(num=slot))
        self.assertFalse(newcomer.closed)
        self.assertEqual(newcomer.char_id, self.first)
        newcomer.load_character.assert_called_once_with(self.first)
        newcomer.evict_other_account_sessions.assert_called_once_with(keep_char_id=self.first)
        newcomer.enter_location.assert_called_once()

    async def test_new_character_creation_cannot_bypass_an_active_account_lock(self):
        self.hit()
        newcomer = self.session(self.owner)
        before = [dict(row) for row in self.store.characters(self.owner)]
        with patch.object(self.store, 'create_character', wraps=self.store.create_character) as create:
            newcomer.cmd_newPers(dict(name='BypassAttempt', res='1', sex=0))
        create.assert_not_called()
        self.assertEqual([dict(row) for row in self.store.characters(self.owner)], before)
        self.assertTrue(newcomer.closed)
        self.assertIn(('cmdAck', dict(res=4)), newcomer.writer.frames)

    async def test_preloaded_alternate_cannot_enter_and_same_holder_can(self):
        self.hit()
        alt = self.session(self.owner, self.alt)
        alt.evict_other_account_sessions = Mock()
        alt.enter_location = Mock()
        alt.cmd_actPlayer({})
        alt.evict_other_account_sessions.assert_not_called()
        alt.enter_location.assert_not_called()
        self.assertTrue(alt.closed)
        self.s.evict_other_account_sessions = Mock()
        self.s.enter_location = Mock()
        with patch.object(server.DEVICE_GUARD, 'conflict', return_value=None):
            self.s.cmd_actPlayer({})
        self.s.enter_location.assert_called_once()
        self.assertFalse(self.s.closed)

    async def test_hit_ejects_already_loaded_alternate_without_evicting_holder_or_peer(self):
        alt = self.session(self.owner, self.alt)
        peer = self.session(self.other_owner, self.peer)
        self.sessions.update((self.s, alt, peer))
        self.hit()
        self.assertTrue(alt.closed)
        self.assertFalse(self.s.closed)
        self.assertFalse(peer.closed)
        self.assertEqual(self.s.boss_switch_until, self.epoch+180)

    async def test_store_preserves_live_holder_and_never_shortens_deadline(self):
        self.store.extend_boss_switch_lock(self.owner, self.first, self.epoch+180, self.epoch)
        self.store.extend_boss_switch_lock(self.owner, self.alt, self.epoch+100, self.epoch+10)
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))
        self.store.extend_boss_switch_lock(self.owner, self.alt, self.epoch+200, self.epoch+20)
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+200))
        self.assertIsNone(boss_switch.blocked(self.store, self.owner, self.first))
        self.assertIsNotNone(boss_switch.blocked(self.store, self.owner, self.alt))
        self.store.extend_boss_switch_lock(self.owner, self.alt, self.epoch+380, self.epoch+200)
        self.assertEqual(self.lock(), dict(char_id=self.alt, deadline=self.epoch+380))

    async def test_file_backed_sqlite_reopen_preserves_absolute_deadline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'boss-switch.db')
            store = accounts.Store(path)
            try:
                aid, _ = store.register('persist-boss', 'local-test')
                cid, _ = store.create_character(aid, 'PersistBoss', 0, '1')
                other, _ = store.create_character(aid, 'PersistAlt', 0, '1')
                store.extend_boss_switch_lock(aid, cid, self.epoch+180, self.epoch)
            finally:
                store.close()
            reopened = accounts.Store(path)
            try:
                self.assertEqual(reopened.boss_switch_lock(aid), dict(char_id=cid, deadline=self.epoch+180))
                self.assertIsNotNone(boss_switch.blocked(reopened, aid, other, at=self.epoch+179.999))
                self.assertIsNone(boss_switch.blocked(reopened, aid, other, at=self.epoch+180))
            finally:
                reopened.close()

    async def test_failed_write_stays_closed_and_retry_keeps_original_deadline(self):
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('uncertain')):
            self.hit()
            self.assertEqual(boss_switch.PENDING[self.owner], dict(char_id=self.first, deadline=self.epoch+180))
            self.epoch += 60
            self.assertIsNotNone(boss_switch.blocked(self.store, self.owner, self.alt))
            self.assertIsNone(boss_switch.blocked(self.store, self.owner, self.first))
        lock = boss_switch.state(self.store, self.owner)
        self.assertEqual(lock, dict(char_id=self.first, deadline=1700000180.))
        self.assertNotIn(self.owner, boss_switch.PENDING)
        self.assertEqual(self.lock(), lock)

    async def test_new_damage_while_backend_is_down_extends_pending_to_that_hit(self):
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('down')) as write:
            self.hit()
            self.assertEqual(write.call_count, 1)
            self.epoch += 50
            self.hit(sp=1, hp=0)
            self.assertEqual(write.call_count, 2)
            self.assertEqual(boss_switch.PENDING[self.owner]['deadline'], self.epoch+180)
        self.assertEqual(boss_switch.state(self.store, self.owner)['deadline'], 1700000230.)

    async def test_pending_holder_without_db_row_survives_alternate_hit_with_one_write_per_hit(self):
        alternate = self.session(self.owner, self.alt)
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('down')) as write:
            self.hit()
            write.assert_called_once_with(self.owner, self.first, self.epoch+180, self.epoch)
            self.assertIsNone(self.lock())
            self.epoch += 10
            # Exercise the persistence hook independently of the earlier
            # participation gate: even a stale callback cannot steal ownership.
            self.room(alternate)
            boss_switch.damaged(alternate.combat, self.target(), 1)
            self.assertEqual(write.call_count, 2)
            write.assert_called_with(self.owner, self.first, self.epoch+180, self.epoch)
            self.assertEqual(boss_switch.PENDING[self.owner],
                             dict(char_id=self.first, deadline=self.epoch+180))
            self.assertIsNone(self.lock())
        self.epoch += 10
        with patch.object(self.store, 'extend_boss_switch_lock',
                          wraps=self.store.extend_boss_switch_lock) as recovered:
            self.hit()
        recovered.assert_called_once_with(self.owner, self.first, self.epoch+180, self.epoch)
        self.assertNotIn(self.owner, boss_switch.PENDING)
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))

    async def test_uncertain_commit_that_reached_sqlite_is_idempotent_on_retry(self):
        write = self.store.extend_boss_switch_lock
        def uncertain(*args):
            write(*args)
            raise storage.CommitError('acknowledgement lost')
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=uncertain):
            self.hit()
        before = self.lock()
        self.epoch += 20
        self.assertEqual(boss_switch.state(self.store, self.owner), before)
        self.assertNotIn(self.owner, boss_switch.PENDING)

    async def test_pending_failure_cannot_replace_the_existing_live_holder(self):
        self.store.extend_boss_switch_lock(self.owner, self.first, self.epoch+180, self.epoch)
        alternate = self.session(self.owner, self.alt)
        self.epoch += 10
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('down')):
            self.room(alternate)
            boss_switch.damaged(alternate.combat, self.target(), 1)
            self.assertIsNotNone(boss_switch.blocked(self.store, self.owner, self.alt))
            self.assertIsNone(boss_switch.blocked(self.store, self.owner, self.first))
            self.assertEqual(boss_switch.PENDING[self.owner]['char_id'], self.first)

    async def test_total_backend_outage_refuses_every_character_and_creation_until_exact_retry(self):
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('down')), \
                patch.object(self.store, 'boss_switch_lock', side_effect=RuntimeError('unreadable')):
            self.hit()
            pending = boss_switch.PENDING[self.owner]
            self.assertIsNone(pending['char_id'])
            self.assertEqual(pending['retry_char_id'], self.first)
            self.epoch += 60
            for candidate in (self.first, self.alt, None):
                with self.subTest(candidate=candidate):
                    self.assertIsNotNone(boss_switch.blocked(self.store, self.owner, candidate))
            newcomer = self.session(self.owner)
            with patch.object(self.store, 'create_character', side_effect=AssertionError('creation bypass')) as create:
                newcomer.cmd_newPers(dict(name='OutageBypass', res='1', sex=0))
            create.assert_not_called()
            self.assertTrue(newcomer.closed)
        lock = boss_switch.state(self.store, self.owner)
        self.assertEqual(lock, dict(char_id=self.first, deadline=1700000180.))
        self.assertNotIn(self.owner, boss_switch.PENDING)
        self.assertIsNone(boss_switch.blocked(self.store, self.owner, self.first))

    async def test_total_outage_alternate_hit_preserves_original_uncertain_retry_holder(self):
        alternate = self.session(self.owner, self.alt)
        with patch.object(self.store, 'extend_boss_switch_lock', side_effect=storage.CommitError('down')) as write, \
                patch.object(self.store, 'boss_switch_lock', side_effect=RuntimeError('unreadable')):
            self.hit()
            self.epoch += 10
            self.room(alternate)
            boss_switch.damaged(alternate.combat, self.target(), 1)
            self.assertEqual(write.call_count, 2)
            write.assert_called_with(self.owner, self.first, self.epoch+180, self.epoch)
            self.assertEqual(boss_switch.PENDING[self.owner],
                             dict(char_id=None, retry_char_id=self.first, deadline=self.epoch+180))
        with patch.object(self.store, 'extend_boss_switch_lock',
                          wraps=self.store.extend_boss_switch_lock) as recovered:
            boss_switch.damaged(self.s.combat, self.target(), 1)
        recovered.assert_called_once_with(self.owner, self.first, self.epoch+180, self.epoch)
        self.assertEqual(self.lock(), dict(char_id=self.first, deadline=self.epoch+180))

    async def test_broken_status_writer_or_alternate_writer_does_not_abort_account_fanout(self):
        other_window = self.session(self.owner, self.first)
        alternate = self.session(self.owner, self.alt)
        peer = self.session(self.other_owner, self.peer)
        self.sessions.update((self.s, other_window, alternate, peer))
        with patch.object(self.s.effects, 'send_list', side_effect=OSError('holder writer failed')), \
                patch.object(alternate, 'send', side_effect=OSError('alternate writer failed')):
            self.hit()
        self.assertEqual(other_window.boss_switch_until, self.epoch+180)
        self.assertIn(effects.BOSS_SWITCH_EFFECT, self.shown(other_window))
        self.assertTrue(alternate.closed)
        alternate.close.assert_called_once()
        self.assertFalse(other_window.closed)
        self.assertFalse(peer.closed)
        self.assertEqual(peer.boss_switch_until, 0)

    async def test_backend_read_failure_never_reaches_eviction_or_character_load(self):
        newcomer = self.session(self.owner)
        newcomer.evict_other_account_sessions = Mock()
        newcomer.load_character = Mock()
        with patch.object(self.store, 'boss_switch_lock', side_effect=RuntimeError('backend unavailable')):
            with self.assertRaises(RuntimeError):
                newcomer.cmd_selPers(dict(num=0))
        newcomer.evict_other_account_sessions.assert_not_called()
        newcomer.load_character.assert_not_called()

    async def test_status_is_neutral_coexists_with_buff_and_camel_and_survives_death(self):
        manager = self.s.effects
        definition = effects.definitions()[3115]
        manager.active[definition['family']] = effects.Active(3115, self.epoch, self.epoch+600)
        manager.refresh(notify=False)
        baseline = (self.s.character().hp_max, self.s.character().sp_max,
                    self.s.character().ap_ceiling, copy.deepcopy(manager.bonus), self.s.combat.ap)
        camel_until = asyncio.get_running_loop().time()+5
        self.s.combat.immobile_until = camel_until
        self.hit()
        self.assertEqual(self.shown(), [effects.FIRST+3115, effects.CAMEL_SPIT_EFFECT, effects.BOSS_SWITCH_EFFECT])
        self.s.combat.e_get_si(dict(type=effects.BOSS_SWITCH_EFFECT))
        static = [p for n,p in self.s.writer.frames if n == 'e_si'][-1]
        self.assertEqual((static['work_time'], static['immob'], static['stun'], static['res_icon']), (180000,0,0,1))
        self.assertTrue(names.known(static['name']))
        self.assertTrue(all(static[k] == 0 for k in ('max_hp','max_sp','max_od','critical_probability','critical_evade','armor')))
        self.assertTrue(all(static[k] == 1 for k in ('mob_exp','pl_exp','mob_drop','pl_drop')))
        self.assertEqual([(static[k+'_mask'], static[k]) for k in ('attribs','skills','specs')], [(0,[])]*3)
        self.epoch += 61.25
        self.s.combat.e_get_di(dict(type=effects.BOSS_SWITCH_EFFECT, mobi_id=0))
        dynamic = [p for n,p in self.s.writer.frames if n == 'e_di'][-1]
        self.assertEqual((dynamic['time'],dynamic['immob'],dynamic['stun']), (61250,0,0))
        self.assertEqual(self.s.combat.immobile_until, camel_until)
        self.s.combat.dead = True
        manager.send_list()
        self.assertEqual(self.shown(), [effects.FIRST+3115, effects.BOSS_SWITCH_EFFECT])
        self.assertEqual((self.s.character().hp_max,self.s.character().sp_max,
                          self.s.character().ap_ceiling,manager.bonus,self.s.combat.ap), baseline)
        self.assertEqual(self.store.effects_for(self.first), [])

    async def test_pause_resume_reconnect_and_exact_expiry_do_not_restart_status(self):
        self.hit()
        manager = self.s.effects
        timer = manager.status_timer
        manager.pause()
        self.assertTrue(timer.cancelled())
        self.epoch += 70
        manager.resume()
        manager.send_list()
        manager.dynamic(effects.BOSS_SWITCH_EFFECT)
        dynamic = [p for n,p in self.s.writer.frames if n == 'e_di'][-1]
        self.assertEqual(dynamic['time'], 70000)
        fresh = self.session(self.owner, self.first)
        fresh.load_character(self.first)
        fresh.effects.send_list()
        self.assertEqual(fresh.boss_switch_until, 1700000180.)
        self.assertIn(effects.BOSS_SWITCH_EFFECT, self.shown(fresh))
        self.epoch = 1700000180.
        expiry = fresh.effects.status_timer
        expiry._callback(*expiry._args)
        self.assertNotIn(effects.BOSS_SWITCH_EFFECT, self.shown(fresh))
        self.assertIsNone(fresh.effects.status_timer)
        fresh.effects.dynamic(effects.BOSS_SWITCH_EFFECT)
        dynamic = [p for n,p in fresh.writer.frames if n == 'e_di'][-1]
        self.assertEqual((dynamic['time'],dynamic['immob'],dynamic['stun']), (180000,0,0))


if __name__ == '__main__':
    run_cases(BossSwitch)
