"""Controlled-clock disconnects through real sessions, rooms and combat actors."""
import asyncio
import logging
import os
import unittest
from datetime import datetime
from unittest.mock import patch

os.environ.setdefault('LAVA_DB', ':memory:')
import accounts
import bosses
import clans
import combat
import disconnected
import device_guard
import inventory
import items
import location_entry
import movement
import party
import rooms
import server
import world
from protocol import decode
from testkit import run_cases


class Writer:
    def __init__(self):
        self.frames, self.closed = [], False

    def write(self, data):
        self.frames.append(decode(data[:-1].decode('utf-8')))

    def close(self):
        self.closed = True


class Handle:
    def __init__(self, when, callback, args):
        self.at, self.callback, self.args, self.off = when, callback, args, False

    def cancel(self):
        self.off = True

    def cancelled(self):
        return self.off

    def when(self):
        return self.at


class Clock:
    """Advance presence timers only; combat decisions are invoked explicitly."""
    def __init__(self):
        self.t, self.handles = 1000.0, []

    def time(self):
        return self.t

    def call_later(self, delay, callback, *args):
        handle = Handle(self.t + max(0, delay), callback, args)
        self.handles.append(handle)
        return handle

    def call_soon(self, callback, *args):
        return self.call_later(0, callback, *args)

    def advance(self, seconds):
        end = self.t + seconds
        while True:
            due = [h for h in self.handles if not h.off and h.at <= end
                   and isinstance(getattr(h.callback, '__self__', None), disconnected.Presence)]
            if not due:
                break
            handle = min(due, key=lambda h: h.at)
            self.t = max(self.t, handle.at)
            handle.off = True
            handle.callback(*handle.args)
        self.t = end


class DisconnectedPresence(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = accounts.Store(':memory:')
        self.directory = rooms.Directory()
        self.gmap = rooms.GlobalMapRoom(server.VIEW_RADIUS)
        self.manager = rooms.Rooms(server.MOB_TYPES)
        self.sessions = []
        self.clock = Clock()
        # These exercise ordinary PvP, outside scheduled camp events. Event
        # interception refusals are covered separately in test_event_access.
        outside_events = datetime(2026, 12, 5, 21, 5, tzinfo=bosses.ZONE).timestamp()
        self.enterContext(patch.object(bosses, 'clock', return_value=outside_events))
        for name, value in (
            ('STORE', self.store), ('ONLINE', self.directory), ('GMAP', self.gmap),
            ('ROOMS', self.manager), ('PARTIES', party.Parties(self.directory)),
            ('CLANS', clans.Clans(self.store, self.directory, self.gmap)),
            ('COMBAT_LINGER', disconnected.NORMAL_DURATION),
        ):
            self.enterContext(patch.object(server, name, value))
        self.enterContext(patch.object(asyncio, 'get_running_loop', return_value=self.clock))
        self.enterContext(patch.object(logging.getLogger('lava'), 'disabled', True))

    async def asyncTearDown(self):
        for sess in self.sessions:
            sess.close(force=True)
        self.store.close()

    def player(self, name, loc_id=84, *, loading=False):
        self.store.register(name, 'test-only')
        sess = server.Session(Writer(), name)
        self.sessions.append(sess)
        sess.handle('login', dict(hash=accounts.credential(name, 'test-only')))
        sess.handle('newPers', dict(res=1, sex=0, name=name))
        sess.training_resume_char = sess.char_id
        sess.loc = world.location(loc_id)
        sess.pos = sess.loc.entry_cell()
        sess.gx, sess.gy = world.cell_of(loc_id) or (5974, 1739)
        sess.enter_location()
        if not loading:
            sess.handle('lenter', dict(accept=1))
        self.assertFalse(sess.closed)
        return sess

    def on_map(self, sess, loc_id=84):
        sess.leave_room()
        sess.loc = world.location(loc_id)
        x, y = world.cell_of(loc_id)
        sess.gx, sess.gy = x + .35, y + .45
        sess.on_map = True
        self.gmap.enter(sess)
        sess.save_place()

    def reconnect(self, body):
        fresh = server.Session(Writer(), 'return-' + body.nick)
        self.sessions.append(fresh)
        fresh.handle('login', dict(hash=accounts.credential(body.nick, 'test-only')))
        fresh.handle('selPers', dict(num=0))
        self.assertIs(fresh.resumed, body)
        return fresh

    def bunker_pair(self):
        import new_year as ny
        import ny27_arena as arena
        from types import SimpleNamespace
        self.enterContext(patch.object(ny.time, 'time', return_value=ny.OPEN + 3600))
        self.enterContext(patch.dict(os.environ, {'LAVA_NY27_QUESTS': '1'}))
        team = [self.player(name, arena.OASIS) for name in ('BunkerHero', 'BunkerAlly')]
        fight = arena.Fight(SimpleNamespace(rooms=self.manager), 'guard', team, ny.OPEN)
        fight.key = (970, id(fight))
        fight.levels = {s.char_id: 8 for s in team}
        fight.contributors[team[0].char_id] = 100000
        room = self.manager.get(fight.key)
        room.ny_fight = fight
        fight.started = True
        fight.step = lambda rc, t: None
        for actor in team:
            actor.ny_origin = (arena.OASIS, actor.pos, *world.cell_of(41))
            actor.ny_key = fight.key
            actor.go_to(970)
            actor.handle('lenter', dict(accept=1))
        return team

    async def test_bunker_resume_before_limit_preserves_actor(self):
        body, ally = self.bunker_pair()
        room, fighter = body.room, body.combat
        room.ny_fight.contributors[body.char_id] = 125
        body.close()
        state = body.linger
        self.assertEqual(state.until - state.started, 300)
        self.clock.advance(299.9)
        body.char.hp, body.char.sp, fighter.ap = 37, 11, 4
        self.reconnect(body)
        body.handle('lenter', dict(accept=1))
        self.assertIs(body.room, room)
        self.assertIs(body.combat, fighter)
        self.assertEqual((body.char.hp, body.char.sp, fighter.ap), (37, 11, 4))
        self.assertEqual(room.ny_fight.contributors[body.char_id], 125)
        self.assertEqual(len(room.players), 2)
        self.assertNotIn(body.char_id, getattr(room, 'bunker_returned', ()))
        state.finish()
        self.assertFalse(body.closed)
        self.assertIsNone(body._bunker_deadline)

    async def test_bunker_redrop_during_load_has_same_deadline(self):
        body, ally = self.bunker_pair()
        body.close()
        deadline = body.linger.until
        self.clock.advance(290)
        self.reconnect(body)
        body.close()
        self.assertEqual(body.linger.until, deadline)
        with patch.object(body, 'presence_in_combat', return_value=True):
            self.clock.advance(10)
        self.assertIsNone(body.linger)
        self.assertNotIn(body, ally.room.players)
        self.assertEqual(self.store.character(body.char_id)['loc'], 1448)

    async def test_bunker_stalled_load_cannot_hold_room(self):
        body, ally = self.bunker_pair()
        body.close()
        self.clock.advance(299)
        self.reconnect(body)
        timer = body._bunker_load_timer
        self.clock.advance(1)
        timer.callback(*timer.args)
        self.assertTrue(body.closed)
        self.assertNotIn(body, ally.room.players)
        self.assertEqual(self.store.character(body.char_id)['loc'], 1448)

    def fresh_bunker_session(self, body):
        fresh = server.Session(Writer(), 'fresh-' + body.nick)
        self.sessions.append(fresh)
        fresh.handle('login', dict(hash=accounts.credential(body.nick, 'test-only')))
        fresh.handle('selPers', dict(num=0))
        self.assertIsNot(fresh.resumed, body)
        self.assertEqual(fresh.loc.id, 1448)
        fresh.handle('lenter', dict(accept=1))
        return fresh

    async def test_bunker_timeout_before_delayed_timer(self):
        body, ally = self.bunker_pair()
        body.close()
        self.clock.t = body.linger.until
        self.fresh_bunker_session(body)
        self.assertNotIn(body, ally.room.players)

    async def test_bunker_reconnect_after_last_entry(self):
        import new_year as ny
        body, ally = self.bunker_pair()
        ny.time.time.return_value = ny.CLOSE - 1801
        body.close()
        self.clock.advance(2)
        ny.time.time.return_value = ny.CLOSE - 1799
        with patch.object(body, 'answer') as answer:
            body.expire_bunker(body.ny_key)
            answer.assert_not_called()
            self.reconnect(body)
            body.handle('lenter', dict(accept=1))
            self.assertIs(body.room, ally.room)
            answer.assert_called_once_with(server.ny27_bunker.CLOSING_NOTICE)
        ny.time.time.return_value = ny.CLOSE
        body.expire_bunker(body.ny_key)
        self.assertEqual(body.loc.id, 1448)

    async def test_bunker_rejoin_after_death_in_final_half_hour(self):
        import new_year as ny
        body, ally = self.bunker_pair()
        ny.time.time.return_value = ny.CLOSE - 60
        ally.room.combat.kill(body.combat, None)
        body.cmd_resurrect({'res_type': 0})
        body.handle('lenter', dict(accept=1))
        body.pos = next(n.cell for n in body.room.npcs.values() if n.type_id == 6539)
        body.rejoin_bunker()
        body.handle('lenter', dict(accept=1))
        self.assertIs(body.room, ally.room)
        self.assertIn(body.char_id, ally.room.bunker_returned)

    async def test_bunker_end_of_season_removes_offline_body(self):
        import new_year as ny
        body, ally = self.bunker_pair()
        body.close()
        ny.time.time.return_value = ny.CLOSE
        body.expire_bunker(body.ny_key)
        self.assertNotIn(body, ally.room.players)
        self.assertIsNone(body.linger)
        self.fresh_bunker_session(body)

    def finish_bunker_with_ally(self, body, ally, *, earned):
        import mobs
        import ny27_bunker as bunker
        import storage
        room = ally.room
        fight = room.ny_fight
        boss = mobs.Mob(8100003, 4945, ally.pos)
        room.combat.mobs[boss.eid] = fight.mob = boss
        bunker.prepare_guard(bunker.BunkerRun.from_roster(fight.levels), boss, 'barmaley')
        self.assertEqual(fight.contributors[body.char_id], 100000)
        self.assertTrue(room.combat.apply_damage(ally.combat, boss, boss.hp, boss.sp))
        room.combat.kill(boss, ally.combat)
        self.assertTrue(fight.done)
        self.assertIn(body.char_id, fight.bunker_qualified)
        self.assertIn(ally.char_id, fight.bunker_recipients)
        self.assertEqual(body.char_id in fight.bunker_recipients, earned)
        with storage.atomic(self.store.db):
            self.assertEqual(bool(fight.reserve_bunker_reward_locked(self.store, body.char_id)), earned)
            self.assertTrue(fight.reserve_bunker_reward_locked(self.store, ally.char_id))
        return fight

    async def test_bunker_offline_at_victory_cannot_claim_later(self):
        body, ally = self.bunker_pair()
        body.close()
        fight = self.finish_bunker_with_ally(body, ally, earned=False)
        fresh = self.fresh_bunker_session(body)
        self.assertNotIn(body.char_id, fight.bunker_recipients)
        import ny27_bunker
        import storage
        repeat = ny27_bunker.BunkerRun.from_roster(fight.levels)
        with storage.atomic(self.store.db):
            reward = repeat.reserve_reward_locked(self.store, fresh.char_id, won_at=fight.bunker_won_at + 600)
            self.assertEqual(reward.victory, 1)
            self.assertFalse(repeat.reserve_reward_locked(self.store, ally.char_id, won_at=fight.bunker_won_at + 600))

    async def test_bunker_loading_at_victory_is_still_absent(self):
        body, ally = self.bunker_pair()
        body.close()
        self.reconnect(body)
        fight = self.finish_bunker_with_ally(body, ally, earned=False)
        body.handle('lenter', dict(accept=1))
        self.assertEqual(body.loc.id, 1448)
        self.assertNotIn(body.char_id, fight.bunker_recipients)

    async def test_bunker_reconnected_before_victory_can_claim(self):
        body, ally = self.bunker_pair()
        body.close()
        self.clock.advance(299.9)
        self.reconnect(body)
        body.handle('lenter', dict(accept=1))
        fight = self.finish_bunker_with_ally(body, ally, earned=True)
        body.close()
        self.assertIn(body.char_id, fight.bunker_recipients)

    async def test_bunker_disconnected_dead_body_no_reward(self):
        body, ally = self.bunker_pair()
        body.close()
        ally.room.combat.kill(body.combat, None)
        self.finish_bunker_with_ally(body, ally, earned=False)

    async def test_bunker_disconnected_after_death_no_reward(self):
        body, ally = self.bunker_pair()
        ally.room.combat.kill(body.combat, None)
        body.close()
        self.finish_bunker_with_ally(body, ally, earned=False)

    async def test_bunker_offline_death_does_not_restart_clock(self):
        import ny27_bunker
        body, ally = self.bunker_pair()
        body.close()
        self.clock.advance(299)
        ally.room.combat.kill(body.combat, None)
        self.clock.advance(1)
        fresh = self.fresh_bunker_session(body)
        self.assertIsNone(ny27_bunker.return_room(fresh))
        self.finish_bunker_with_ally(body, ally, earned=False)

    async def test_bunker_finished_while_disconnected(self):
        body, ally = self.bunker_pair()
        body.close()
        ally.room.ny_fight.done = True
        self.fresh_bunker_session(body)
        self.assertNotIn(body, ally.room.players)

    async def test_bunker_death_while_disconnected(self):
        import ny27_bunker
        body, ally = self.bunker_pair()
        body.close()
        ally.room.combat.kill(body.combat, None)
        fresh = self.fresh_bunker_session(body)
        if fresh.combat.dead:
            fresh.cmd_resurrect({'res_type': 0})
            fresh.handle('lenter', dict(accept=1))
        self.assertIs(ny27_bunker.return_room(fresh), ally.room)
        fresh.pos = next(n.cell for n in fresh.room.npcs.values() if n.type_id == 6539)
        fresh.rejoin_bunker()
        fresh.handle('lenter', dict(accept=1))
        self.assertIs(fresh.room, ally.room)
        self.assertIn(fresh.char_id, ally.room.bunker_returned)

    async def test_bunker_late_load_reverts_to_oasis(self):
        body, ally = self.bunker_pair()
        body.close()
        self.clock.advance(299)
        self.reconnect(body)
        self.clock.advance(1)
        body.handle('lenter', dict(accept=1))
        self.assertEqual(body.loc.id, 1448)
        body.handle('lenter', dict(accept=1))
        self.assertNotIn(body, ally.room.players)
        self.assertEqual(body.room.loc.id, 1448)

    async def test_retained_map_target_obeys_live_visibility_and_cannot_view_others(self):
        body = self.player('VisibleBody')
        hunter = self.player('VisibleHunter')
        self.on_map(body)
        self.on_map(hunter)
        body.close()
        state = body.linger
        self.gmap._refresh()
        self.assertTrue(self.gmap.can_see(hunter, body))
        self.assertFalse(self.gmap.can_see(body, hunter))
        hunter.gx += self.gmap.radius + 1
        self.assertFalse(self.gmap.can_see(hunter, body))
        hunter.intercept(body.pid)
        self.assertIsNone(hunter.chase)
        self.assertTrue(body.on_map)
        hunter.gx, hunter.gy = body.current_pos()
        hunter.intercept(body.pid)
        self.assertFalse(body.on_map)
        hunter.handle('lenter', dict(accept=1))
        self.assertIs(body.room, hunter.room)
        self.assertIs(body.linger, state)

    async def test_early_asyncio_timer_rearms_without_extending_absolute_deadline(self):
        body = self.player('EarlyTimer', world.pack(6040, 1763))
        body.close()
        state = body.linger
        deadline = state.normal_until
        self.clock.t = deadline - .01
        early = state.expiry
        early.off = True
        early.callback(*early.args)
        self.assertIs(body.linger, state)
        self.assertIsNot(state.expiry, early)
        self.assertEqual(state.expiry.when(), deadline)
        self.assertEqual(state.normal_until, deadline)
        self.clock.advance(.01)
        self.assert_gone(body)

    async def test_lingering_body_keeps_device_guard_until_ordinary_expiry(self):
        body = self.player('DeviceBody')
        other = self.player('DeviceOther')
        body.effective_ip = other.effective_ip = '203.0.113.12'
        body.device_id = other.device_id = 'a' * 32
        self.on_map(body)
        body.close()
        policy = device_guard.Policy(enabled=True)
        self.assertIs(policy.conflict(other, self.directory, self.store), body)
        self.clock.advance(disconnected.NORMAL_DURATION)
        self.assert_gone(body)
        self.assertIsNone(policy.conflict(other, self.directory, self.store))

    async def test_late_presence_callback_does_not_extend_map_visibility(self):
        body = self.player('DelayedMapBody')
        hunter = self.player('DelayedMapHunter')
        self.on_map(body)
        self.on_map(hunter)
        body.close()
        self.assertTrue(self.gmap.can_see(hunter, body))
        # A busy event loop: time moves, the entry callback has not run yet.
        self.clock.t += disconnected.GLOBAL_DELAY
        self.assertTrue(body.on_map)
        self.assertTrue(body.linger.current())
        self.assertFalse(self.gmap.can_see(hunter, body))

    async def test_reconnect_hands_device_identity_to_the_same_retained_body(self):
        body = self.player('IdentityBody')
        self.on_map(body)
        body.device_id = 'a' * 32
        body.effective_ip = '203.0.113.11'
        body.close()
        fresh = server.Session(Writer(), ('198.51.100.27', 50001))
        self.sessions.append(fresh)
        fresh.handle('hello', dict(minor=2, major=0))
        fresh.handle('login', dict(hash=accounts.credential(body.nick, 'test-only')))
        fresh.handle('selPers', dict(num=0))
        self.assertIs(fresh.resumed, body)
        self.assertEqual((body.peer_ip, body.effective_ip, body.device_id),
                         ('198.51.100.27', '198.51.100.27', ''))
        self.assertIs(self.directory.by_char.get(body.char_id), body)

    async def test_retained_body_drops_the_old_clients_appearance_caches(self):
        body = self.player('ViewCacheBody')
        body.inv.shown[1000091] = 11002
        body.inv.acked[1000091] = 11002
        body.close()
        self.assertEqual(body.inv.shown, {})
        self.assertEqual(body.inv.acked, {})
        body.inv.show_look(1000092, [])
        self.assertEqual(body.inv.shown, {}, 'an offline viewer must not cache undelivered figures')
        # A fresh transport must not inherit any memo from the old client.
        body.inv.shown[1000093] = 11002
        body.inv.acked[1000093] = 11002
        self.reconnect(body)
        self.assertEqual(body.inv.shown, {})
        self.assertEqual(body.inv.acked, {})

    def assert_gone(self, body, old_room=None):
        self.assertTrue(body.closed)
        self.assertIsNone(body.linger)
        self.assertIsNone(body.room)
        self.assertNotIn(body, self.gmap.seen)
        self.assertIsNone(self.directory.by_char.get(body.char_id))
        if old_room is not None:
            self.assertNotIn(body, old_room.players)
            self.assertFalse(any(m.target is body.combat for m in old_room.combat.mobs.values()))

    async def test_global_freezes_actual_fraction_enters_once_at_30_and_expires_at_180(self):
        body = self.player('MapBody')
        self.on_map(body)
        x, y = body.current_pos()
        body.leg = (self.clock.time(), x, y, .1, .05)
        body.arrival = self.clock.call_later(20, body.arrive, x + 2, y + 1)
        self.clock.advance(2)
        current = body.current_pos()
        body.close()
        state = body.linger
        self.assertEqual(body.current_pos(), current)
        self.assertIsNone(body.leg)
        self.gmap._refresh()
        self.assertIn(body, self.gmap.seen)
        self.clock.advance(29.999)
        self.assertTrue(body.on_map)
        self.clock.advance(.001)
        room = body.room
        self.assertFalse(body.on_map)
        self.assertIn(body, room.players)
        self.assertEqual(sum(s.char_id == body.char_id for s in room.players), 1)
        self.assertNotIn(body.pos, movement.get(room).occupied(exclude=body))
        self.assertNotIn(body.pos, body.loc.obstacles)
        self.assertEqual(state.normal_until - self.clock.time(), 150)
        state.enter_local()  # stale callback cannot materialize a second body
        self.assertIs(body.room, room)
        self.clock.advance(149.999)
        self.assertIn(body, room.players)
        self.clock.advance(.001)
        self.assert_gone(body, room)
        row = self.store.character(body.char_id)
        self.assertEqual((row['loc'], row['pos']), (body.loc.id, body.pos))

    async def test_local_presence_stays_exactly_180_seconds_and_stops_pending_actions(self):
        body = self.player('LocalBody')
        room, fighter = body.room, body.combat
        start = body.pos
        body._pos = start + 1
        body.walk = ([start, start + 1], self.clock.time())
        completion = self.clock.call_later(2, lambda: self.fail('cancelled action completed'))
        fighter.healing = completion
        revision = fighter.action_revision
        hp, ap, rows = body.char.hp, fighter.ap, body.inv.rows()
        body.close()
        self.assertEqual((body.pos, body.walk), (start, None))
        self.assertTrue(completion.cancelled())
        fighter.finish_action(revision, 'healing', lambda: self.fail('stale heal'), ())
        body.handle('moveTo', dict(path=[start, start + 1]))
        self.assertEqual((body.char.hp, fighter.ap, body.inv.rows()), (hp, ap, rows))
        self.clock.advance(179.999)
        self.assertIn(body, room.players)
        self.clock.advance(.001)
        self.assert_gone(body, room)

    async def test_persistence_time_does_not_extend_deadlines_or_advance_a_stopped_route(self):
        body = self.player('SlowPersistence')
        self.on_map(body)
        point = body.current_pos()
        body.leg = (self.clock.time(), *point, .1, 0)
        started = self.clock.time()
        with patch.object(body.effects, 'pause', side_effect=lambda: setattr(self.clock, 't', started + 12)):
            body.close()
        self.assertEqual(body.current_pos(), point)
        self.assertEqual((body.linger.started, body.linger.normal_until, body.linger.until),
                         (started, started + 180, started + 600))
        self.clock.advance(18)
        self.assertFalse(body.on_map)

    async def test_combat_before_disconnect_can_last_until_hard_600_seconds_only(self):
        body = self.player('LongCombat')
        enemy = self.player('LongEnemy')
        body.combat.engage_player(enemy.combat)
        body.room.combat.set_ws(True)
        room = body.room
        body.close()
        state = body.linger
        self.clock.advance(180)
        self.assertIs(body.linger, state)
        for _ in range(4):
            body.combat.hit_exchanged()
            self.clock.advance(100)
            self.assertEqual(state.until, state.started + 600)
        self.clock.advance(19.999)
        self.assertIn(body, room.players)
        self.clock.advance(.001)
        self.assert_gone(body, room)

    async def test_combat_after_disconnect_ends_after_normal_deadline_then_removes_body(self):
        body = self.player('LateCombat')
        enemy = self.player('LateEnemy')
        body.close()
        self.clock.advance(100)
        body.combat.engage_player(enemy.combat)
        room = body.room
        room.combat.set_ws(True)
        self.clock.advance(100)
        self.assertIn(body, room.players)
        enemy.close(force=True)
        room.combat.calm()
        self.assert_gone(body, room)

    async def test_combat_ending_early_waits_only_for_remainder_of_180(self):
        body = self.player('EarlyEnd')
        enemy = self.player('EarlyEnemy')
        body.combat.engage_player(enemy.combat)
        body.close()
        self.clock.advance(60)
        room = body.room
        enemy.close(force=True)
        room.combat.calm()
        self.assertIn(body, room.players)
        self.clock.advance(120)
        self.assert_gone(body, room)

    async def test_an_unrelated_fight_in_the_room_does_not_retain_a_body(self):
        body = self.player('Innocent')
        first = self.player('UnrelatedOne')
        second = self.player('UnrelatedTwo')
        first.combat.engage_player(second.combat)
        room = body.room
        room.combat.set_ws(True)
        body.close()
        self.clock.advance(180)
        self.assert_gone(body, room)
        self.assertTrue(room.ws)
        self.assertIn(second.combat, first.combat.duels)

    async def test_ai_target_remains_valid_and_releases_when_the_body_expires(self):
        body = self.player('AiTarget')
        rc = body.room.combat
        mob = next(m for m in rc.mobs.values() if m.alive and m.stats.can_attack)
        rc.aggro(mob, body.combat)
        room = body.room
        body.close()
        self.assertIs(rc.actor(body.pid), body.combat)
        self.assertTrue(body.combat.present(rc))
        self.clock.advance(180)
        self.assertIs(mob.target, body.combat)
        self.clock.advance(420)
        self.assert_gone(body, room)

    async def test_reconnect_before_30_keeps_one_map_body_and_all_old_callbacks_are_inert(self):
        body = self.player('MapReturn')
        witness = self.player('MapViewer')
        self.on_map(body)
        self.on_map(witness)
        body.close()
        old = body.linger
        self.clock.advance(20)
        self.reconnect(body)
        self.assertTrue(body.on_map)
        self.assertIsNone(body.linger)
        self.assertTrue(old.cancelled())
        self.assertIn('gmap', [cmd for cmd, _ in body.writer.frames])
        self.assertIn('newUser', [cmd for cmd, _ in body.writer.frames])
        old.enter_local()
        old.finish()
        self.clock.advance(600)
        self.assertFalse(body.closed)
        self.assertIs(self.directory.by_char[body.char_id], body)
        self.assertIn(body, self.gmap.seen)

    async def test_reconnect_after_auto_entry_preserves_latest_vitals_ap_items_and_fighter(self):
        body = self.player('LocalReturn')
        self.on_map(body)
        body.close()
        self.clock.advance(30)
        room, fighter = body.room, body.combat
        body.char.hp, body.char.sp, fighter.ap = 37, 11, 4
        fighter.last_hit = self.clock.time()
        before = body.inv.rows()
        state = body.linger
        self.reconnect(body)
        body.handle('lenter', dict(accept=1))
        self.assertIs(body.combat, fighter)
        self.assertIs(body.room, room)
        self.assertEqual((body.char.hp, body.char.sp, fighter.ap, body.inv.rows()), (37, 11, 4, before))
        self.assertEqual(fighter.last_hit, state.started + 30)
        state.finish()
        self.assertFalse(body.closed)

    async def test_repeat_close_and_new_disconnect_use_distinct_generations(self):
        body = self.player('RepeatClose')
        body.close()
        old = body.linger
        self.clock.advance(20)
        body.close()
        self.assertIs(body.linger, old)
        self.reconnect(body)
        body.close()
        new = body.linger
        self.assertEqual(new.started, old.started + 20)
        old.check()
        old.finish()
        self.assertIs(body.linger, new)
        self.clock.advance(180)
        self.assert_gone(body)

    async def test_interception_before_30_cancels_transfer_and_keeps_original_deadlines(self):
        body = self.player('InterceptBody')
        hunter = self.player('Hunter')
        self.on_map(body)
        self.on_map(hunter)
        body.close()
        state, transfer = body.linger, body.linger.map_entry
        self.clock.advance(29)
        hunter.caught(body, *body.current_pos())
        hunter.handle('lenter', dict(accept=1))
        self.assertFalse(body.on_map)
        self.assertIn(body, hunter.room.players)
        self.assertTrue(transfer.cancelled())
        self.assertEqual((state.normal_until, state.until), (state.started + 180, state.started + 600))
        pos = body.pos
        state.enter_local()
        self.clock.advance(1)
        self.assertEqual(body.pos, pos)
        self.assertEqual(sum(s.char_id == body.char_id for s in hunter.room.players), 1)

    async def test_offline_interception_keeps_visible_identifiable_attackable_body(self):
        # Named combat location, peaceful city and shared wilderness template.
        for index, (loc_id, point) in enumerate(((84, world.cell_of(84)), (41, world.cell_of(41)),
                                               (world.location_at(5992, 1760), (5992, 1760)))):
            for delay in (1, 29):
                with self.subTest(loc=loc_id, delay=delay):
                    body = self.player('CaughtBody' + str(index) + str(delay))
                    hunter = self.player('CaughtHunter' + str(index) + str(delay))
                    for sess in (body, hunter):
                        sess.leave_room()
                        sess.loc = world.location(loc_id)
                        sess.gx, sess.gy = point
                        sess.on_map = True
                        self.gmap.enter(sess)
                    body.handle('logout', {})
                    state = body.linger
                    self.clock.advance(delay)
                    hunter.caught(body, *body.current_pos())
                    hunter.handle('lenter', dict(accept=1))
                    room, rc = hunter.room, hunter.room.combat
                    self.assertIs(body.linger, state)
                    self.assertIs(self.directory.by_pid(body.pid), body)
                    self.assertIn(body, room.players)
                    self.assertTrue(any(cmd == 'lch' and fields.get('newUser') == body.pid
                                        for cmd, fields in hunter.writer.frames))
                    hunter.handle('getInfo', dict(id=body.pid, type=0))
                    self.assertTrue(any(cmd == 'userInfo_Player' and fields['id'] == body.pid
                                        for cmd, fields in hunter.writer.frames))
                    self.assertEqual(state.normal_until, state.started + 180)
                    self.clock.advance(15)
                    grace = body.combat.interception
                    if grace is not None:
                        grace.finish()
                    self.assertIs(rc.actor(body.pid), body.combat)
                    if room.loc.war and room.loc.pvp:
                        self.assertTrue(body.combat.present(rc))
                        self.assertIn(hunter.combat, body.combat.duels)
                        # Resolve an actual aimed bullet, including geometry and
                        # native damage application, rather than calling kill.
                        base = next(c for c in range(room.loc.width * room.loc.height - 1)
                                    if c % room.loc.width < room.loc.width - 1
                                    and not {c, c + 1} & room.loc.obstacles)
                        hunter.pos, body.pos = base, base + 1
                        gun = combat.Weapon(1, 10, 10, 0, 10, 10, 1, 0, 0, None, None)
                        before = body.character().vitals()
                        with patch.object(combat, 'bullet_offset', return_value=0):
                            rc.burst(hunter.combat, body.combat, body.pos, gun, 1)
                        after = body.character().vitals()
                        self.assertLess(after['hcur'] + after['scur'], before['hcur'] + before['scur'])
                        self.clock.advance(state.normal_until - self.clock.time())
                        self.assertIs(body.linger, state)  # Actual duel extends the ordinary expiry.
                        self.clock.advance(state.until - self.clock.time())
                        self.assert_gone(body, room)
                    else:
                        self.assertFalse(hunter.combat.pvp_allowed())
                        self.assertNotIn(hunter.combat, body.combat.duels)
                        self.clock.advance(state.normal_until - self.clock.time())
                        self.assert_gone(body, room)
                    body.close(force=True)
                    hunter.close(force=True)

    async def test_transfer_and_intercept_at_the_same_deadline_have_one_winner(self):
        for catch_first in (True, False):
            with self.subTest(catch_first=catch_first):
                body = self.player('RaceBody' + str(catch_first))
                hunter = self.player('RaceHunter' + str(catch_first))
                self.on_map(body)
                self.on_map(hunter)
                point = body.current_pos()
                body.close()
                self.clock.t += 30
                if catch_first:
                    hunter.caught(body, *point)
                    body.linger.enter_local()
                else:
                    body.linger.enter_local()
                    hunter.caught(body, *point)
                self.assertFalse(body.on_map)
                self.assertEqual(sum(body in room.players for room in self.manager.rooms.values()), 1)
                body.close(force=True)
                hunter.close(force=True)

    async def test_loading_disconnect_enters_without_client_acknowledgement(self):
        body = self.player('LoadingBody', loading=True)
        self.assertIsNone(body.room)
        body.close()
        self.assertIsNotNone(body.room)
        self.assertIn(body, body.room.players)
        self.assertNotIn(body.pos, body.loc.obstacles)

    async def test_scheduled_chase_contact_can_intercept_a_disconnected_map_target(self):
        body = self.player('ContactBody')
        hunter = self.player('ContactHunter')
        self.on_map(body)
        self.on_map(hunter)
        body.close()
        hunter.chase = body.pid
        hunter.chase_until = self.clock.time() + hunter.CHASE_LIMIT
        snapshot = (hunter.leg, hunter.gx, hunter.gy, body.leg, body.gx, body.gy)
        hunter.chase_contact(body, snapshot, *body.current_pos())
        self.assertFalse(body.on_map)
        self.assertIsNotNone(body.room)
        self.assertIsNone(body.linger.map_entry)

    async def test_return_during_preparation_does_not_reset_its_deadline_or_duel(self):
        body = self.player('GraceReturn')
        hunter = self.player('GraceHunter')
        self.on_map(body)
        self.on_map(hunter)
        hunter.caught(body, *body.current_pos())
        body.handle('lenter', dict(accept=1))
        hunter.handle('lenter', dict(accept=1))
        grace = body.combat.interception
        self.assertIsNotNone(grace)
        body.close()
        self.clock.advance(7)
        self.reconnect(body)
        body.handle('lenter', dict(accept=1))
        self.assertIs(body.combat.interception, grace)
        self.assertEqual(grace.until - self.clock.time(), 8)
        self.clock.advance(8)
        grace.finish()
        self.assertIn(hunter.combat, body.combat.duels)
        self.assertIsNone(body.combat.interception)

    async def test_automatic_transfer_and_late_combat_share_the_original_hard_deadline(self):
        body = self.player('MapCombat')
        enemy = self.player('MapCombatEnemy')
        self.on_map(body)
        body.close()
        state = body.linger
        self.clock.advance(30)
        body.combat.engage_player(enemy.combat)
        room = body.room
        self.clock.advance(570)
        self.assert_gone(body, room)
        self.assertEqual(self.clock.time(), state.started + 600)

    async def test_occupied_spawn_uses_another_free_native_entry(self):
        body = self.player('OccupiedBody')
        self.on_map(body)
        room = self.manager.get(84)
        chosen = location_entry.choose(room.loc, *body.current_pos(),
            occupied=movement.get(room).occupied(), near_exits=location_entry.has_combat_mobs(room))
        blocker = self.player('EntryBlocker')
        blocker.pos = chosen
        body.close()
        self.clock.advance(30)
        self.assertIs(body.room, room)
        self.assertNotEqual(body.pos, blocker.pos)
        self.assertNotIn(body.pos, movement.get(room).occupied(exclude=body))

    async def test_failed_placement_finalizes_once_and_retains_the_map_checkpoint(self):
        body = self.player('FailedEntry')
        self.on_map(body)
        checkpoint = self.store.character(body.char_id)
        body.close()
        state = body.linger
        with patch.object(location_entry, 'choose', side_effect=location_entry.NoSafeEntry('full')):
            self.clock.advance(30)
        self.assert_gone(body)
        state.enter_local()
        state.finish()
        saved = self.store.character(body.char_id)
        for key in ('loc', 'pos', 'gx', 'gy', 'on_map'):
            self.assertEqual(saved[key], checkpoint[key])

    async def test_world_resolution_exception_has_no_infinite_body_or_new_timer(self):
        body = self.player('InvalidWorld')
        self.on_map(body)
        body.close()
        with patch.object(world, 'location_at', side_effect=KeyError('bad map')):
            self.clock.advance(30)
        self.assert_gone(body)
        self.clock.advance(600)
        self.assertIsNone(body.linger)

    async def test_failed_interception_arrival_does_not_leave_an_unattackable_offline_body(self):
        body = self.player('FailedCatchBody')
        hunter = self.player('FailedCatchHunter')
        self.on_map(body)
        self.on_map(hunter)
        body.close()
        with patch.object(body, 'go_to', side_effect=location_entry.NoSafeEntry('blocked')):
            with self.assertRaises(location_entry.NoSafeEntry):
                hunter.caught(body, *body.current_pos())
        self.assert_gone(body)

    async def test_safe_global_destination_disappears_at_30_instead_of_spawning_a_body(self):
        body = self.player('SafeMap')
        self.on_map(body, 41)
        body.close()
        self.clock.advance(29.999)
        self.assertIn(body, self.gmap.seen)
        self.clock.advance(.001)
        self.assert_gone(body)
        self.assertEqual(body.loc.id, 41)

    async def test_safe_mines_quarry_and_ranges_leave_after_30_seconds(self):
        for loc in (41, 626, 628, 629, 630, 1025, 1028, 1048):
            body = self.player('Exempt' + str(loc), loc)
            body.close()
            state = body.linger
            self.assertIsNotNone(state)
            self.clock.advance(29.999)
            self.assertIn(body, body.room.players)
            body.close()  # A repeated transport teardown must not reset 30s.
            self.assertIs(body.linger, state)
            self.clock.advance(.001)
            self.assert_gone(body)

    async def test_safe_reconnect_cancels_the_old_30_second_presence(self):
        body = self.player('SafeReturn', 41)
        body.close()
        state = body.linger
        self.clock.advance(29)
        self.reconnect(body)
        body.handle('lenter', dict(accept=1))
        self.clock.advance(1)
        state.finish()
        self.assertFalse(body.closed)
        self.assertIn(body, body.room.players)
        self.assertIsNone(body.linger)

    async def test_private_training_disconnect_does_not_retain_a_public_body(self):
        body = self.player('TrainingBody')
        with patch.object(server.training_ground, 'suspend',
                          side_effect=lambda sess: setattr(sess, 'training_ground', None)):
            body.training_ground = object()
            body.close()
        self.assert_gone(body)

    async def test_forced_kick_and_shutdown_never_wait_for_presence_timers(self):
        for action in ('kick', 'shutdown'):
            body = self.player('Forced' + action)
            self.on_map(body)
            body.close()
            state = body.linger
            getattr(body, action)()
            self.assert_gone(body)
            self.assertTrue(state.cancelled())

    async def test_death_applies_native_losses_once_before_body_removal(self):
        for after_transfer in (False, True):
            body = self.player('DeathBody' + str(after_transfer))
            if after_transfer:
                self.on_map(body)
            killer = self.player('Killer' + str(after_transfer))
            body.close()
            if after_transfer:
                self.clock.advance(30)
            room, rc = body.room, body.room.combat
            die = body.combat.die
            with patch.object(body.combat, 'die', wraps=die) as loss:
                rc.kill(body.combat, killer.combat)
                rows = self.store.items_of(combat.LOOT_OWNER)
                rc.kill(body.combat, killer.combat)
                self.assertEqual(loss.call_count, 1)
                self.assertEqual(self.store.items_of(combat.LOOT_OWNER), rows)
            self.assertTrue(body.combat.dead)
            self.assert_gone(body, room)
            saved = self.store.character(body.char_id)
            self.assertEqual((saved['death'], saved['hp']), (1, 0))


if __name__ == '__main__':
    run_cases(DisconnectedPresence)
