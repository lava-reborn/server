"""Server-authorized map visibility and interception, without network or DB writes."""
import asyncio
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('LAVA_DB', ':memory:')
os.environ.pop('LAVA_DB_URL', None)
import rooms
import server
from protocol import decode
from testkit import run_cases


class Writer:
    def __init__(self):
        self.frames = []

    def write(self, data):
        self.frames.append(decode(data[:-1]))

    def close(self):
        pass


class MapVisibilityTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.map = rooms.GlobalMapRoom(server.VIEW_RADIUS)
        self.directory = rooms.Directory()
        self.enterContext(patch.object(server, 'GMAP', self.map))
        self.enterContext(patch.object(server, 'ONLINE', self.directory))
        self.enterContext(patch.object(server, 'ENCOUNTERS', Mock()))
        self.players = [self.player(i + 1, 5970 + i) for i in range(3)]
        self.a, self.b, self.c = self.players

    def player(self, ident, x):
        s = server.Session(Writer(), 'map-visibility-test')
        s.char_id, s.active = ident, {'name': 'MapTester%d' % ident}
        s.on_map, s.gx, s.gy = True, float(x), 1730.5
        # Real pursuit timers and stop handlers; no world/DB work is needed
        # to record the initial direction of a permitted pursuit.
        s.step_on_map = Mock()
        self.directory.add(s)
        self.map.seen[s], self.map.told[s] = set(), set()
        return s

    async def asyncTearDown(self):
        for s in self.players:
            s.cancel_travel()
        if self.map._timer is not None:
            self.map._timer.cancel()

    def clear_frames(self):
        for s in self.players:
            s.writer.frames.clear()

    def departing_leg(self, s):
        now = asyncio.get_running_loop().time()
        s.leg = (now, s.gx, s.gy, 0.1, 0.0)
        s.arrival = asyncio.get_running_loop().call_later(60, lambda: None)
        return s.arrival

    async def test_guessed_far_target_never_starts_pursuit(self):
        self.b.gx += 100
        self.a.intercept(self.b.pid)
        self.assertIsNone(self.a.chase)
        self.a.step_on_map.assert_not_called()
        self.assertEqual(self.a.writer.frames, [])

    async def test_visible_target_uses_ordinary_pursuit(self):
        self.a.intercept(self.b.pid)
        self.assertEqual(self.a.chase, self.b.pid)
        self.a.step_on_map.assert_called_once_with(1.0, 0.0)
        self.assertIsNotNone(self.a.chase_timer)

    async def test_presence_and_boundary_are_server_authorized(self):
        self.b.gx = self.a.gx + server.VIEW_RADIUS
        self.assertTrue(self.map.can_see(self.a, self.b))
        self.b.gx += 0.0001
        self.assertFalse(self.map.can_see(self.a, self.b))
        self.b.gx = self.a.gx
        self.map.seen.pop(self.b)
        self.assertFalse(self.map.can_see(self.a, self.b))

    async def test_invalid_or_extreme_positions_fail_closed_without_breaking_fanout(self):
        for value in (float('nan'), float('inf'), -float('inf'), 1e308):
            with self.subTest(value=value):
                self.b.gx = value
                self.assertFalse(self.map.can_see(self.a, self.b))
                self.assertFalse(self.map._send_move(self.a, self.b))
                self.assertTrue(self.map._send_move(self.a, self.c))
        self.assertTrue(all(p['id'] == self.c.pid for _, p in self.a.writer.frames))

    async def test_cached_seen_and_told_do_not_authorize_hidden_target(self):
        self.map._refresh()
        self.b.gx += 100
        self.assertIn(self.b, self.map.seen[self.a])
        self.assertIn(self.b.pid, self.map.told[self.a])
        self.a.intercept(self.b.pid)
        self.a.step_on_map.assert_not_called()
        self.assertIsNone(self.a.chase)

    async def test_local_closed_self_and_unknown_targets_are_refused(self):
        for mode in ('local', 'closed', 'self', 'unknown'):
            with self.subTest(mode=mode):
                self.b.on_map, self.b.closed = True, False
                pid = self.b.pid
                if mode == 'local':
                    self.b.on_map = False
                elif mode == 'closed':
                    self.b.closed = True
                elif mode == 'self':
                    pid = self.a.pid
                else:
                    pid = 999999999
                self.a.intercept(pid)
                self.assertIsNone(self.a.chase)
        self.a.step_on_map.assert_not_called()

    async def test_requester_must_also_be_on_map(self):
        self.a.on_map = False
        self.a.intercept(self.b.pid)
        self.assertIsNone(self.a.chase)
        self.a.step_on_map.assert_not_called()

    async def test_loss_of_sight_cancels_both_timers_and_stops_at_live_position(self):
        self.a.intercept(self.b.pid)
        chase_timer = self.a.chase_timer
        handle = self.departing_leg(self.a)
        self.b.gx += 100
        self.a.pursue()
        self.assertIsNone(self.a.chase)
        self.assertIsNone(self.a.chase_timer)
        self.assertIsNone(self.a.leg)
        self.assertTrue(handle.cancelled())
        self.assertTrue(chase_timer.cancelled())
        stopped = [p for n, p in self.a.writer.frames if n == 'userMove']
        self.assertEqual(len(stopped), 1)
        self.assertEqual((stopped[0]['vx'], stopped[0]['vy']), (0, 0))
        self.assertLess(stopped[0]['dx'], 5971)

    async def test_pursuit_steers_only_to_the_position_that_passed_authorization(self):
        self.a.chase = self.b.pid
        self.a.chase_until = asyncio.get_running_loop().time() + 10
        self.b.current_pos = Mock(side_effect=[(5971.0, 1730.5), (6071.0, 1730.5)])
        self.a.pursue()
        self.a.step_on_map.assert_called_once_with(1.0, 0.0)
        self.assertIsNone(self.a.chase)

    async def test_contact_prediction_reads_one_authorized_position(self):
        self.a.chase = self.b.pid
        self.a.chase_until = asyncio.get_running_loop().time() + 10
        self.b.current_pos = Mock(side_effect=[(5971.0, 1730.5), (6071.0, 1730.5)])
        self.a.schedule_chase()
        self.b.current_pos.assert_called_once()
        self.assertIsNotNone(self.a.chase_timer)

    async def test_invalid_target_does_not_cancel_unrelated_manual_movement(self):
        handle = self.departing_leg(self.a)
        original = self.a.leg
        self.b.gx += 100
        self.a.intercept(self.b.pid)
        self.assertIs(self.a.leg, original)
        self.assertFalse(handle.cancelled())

    async def test_hidden_new_target_stops_previous_pursuit(self):
        self.a.intercept(self.b.pid)
        handle = self.departing_leg(self.a)
        self.c.gx += 100
        self.a.intercept(self.c.pid)
        self.assertIsNone(self.a.chase)
        self.assertIsNone(self.a.leg)
        self.assertTrue(handle.cancelled())
        self.a.step_on_map.assert_called_once()

    async def test_hidden_eden_offline_and_unknown_targets_have_the_same_refusal(self):
        replies = []
        for mode in ('hidden', 'eden', 'offline', 'unknown'):
            with self.subTest(mode=mode):
                self.directory.add(self.b)
                self.b.gx = 6071.0
                self.b.loc = server.world.location(server.eden.CENTER) if mode == 'eden' else None
                pid = self.b.pid
                if mode == 'offline':
                    self.directory.remove(self.b)
                elif mode == 'unknown':
                    pid = 999999999
                self.a.intercept(self.c.pid)
                chase_timer = self.a.chase_timer
                arrival = self.departing_leg(self.a)
                self.clear_frames()
                with patch.object(self.a, 'current_pos', return_value=(5970.0, 1730.5)), \
                        patch.object(self.a, 'audit_hidden_intercept') as audit:
                    self.a.cmd_moveTo({'trg': str(pid)})
                audit.assert_called_once_with(pid)
                self.assertIsNone(self.a.chase)
                self.assertIsNone(self.a.leg)
                self.assertTrue(chase_timer.cancelled())
                self.assertTrue(arrival.cancelled())
                self.assertEqual(self.a.writer.frames, [
                    ('userMove', dict(id=0, dx=5970.0, dy=1730.5, vx=0, vy=0, t=0))])
                replies.append(list(self.a.writer.frames))
        self.assertTrue(all(reply == replies[0] for reply in replies))

    async def test_hidden_eden_target_preserves_manual_movement(self):
        arrival = self.departing_leg(self.a)
        original = self.a.leg
        self.b.gx += 100
        self.b.loc = server.world.location(server.eden.CENTER)
        with patch.object(self.a, 'audit_hidden_intercept') as audit:
            self.a.intercept(self.b.pid)
        audit.assert_called_once_with(self.b.pid)
        self.assertIs(self.a.leg, original)
        self.assertFalse(arrival.cancelled())
        self.assertEqual(self.a.writer.frames, [])

    async def test_visible_eden_target_stops_previous_pursuit(self):
        self.a.intercept(self.c.pid)
        arrival = self.departing_leg(self.a)
        self.b.loc = server.world.location(server.eden.CENTER)
        with patch.object(self.a, 'audit_hidden_intercept') as audit:
            self.a.intercept(self.b.pid)
        audit.assert_not_called()
        self.assertIsNone(self.a.chase)
        self.assertIsNone(self.a.leg)
        self.assertTrue(arrival.cancelled())
        self.a.step_on_map.assert_called_once()

    async def test_confined_requester_stops_pursuit_without_looking_up_target(self):
        self.a.intercept(self.b.pid)
        arrival = self.departing_leg(self.a)
        self.a.loc = server.world.location(server.eden.CENTER)
        with patch.object(self.directory, 'by_pid') as lookup:
            self.a.intercept(self.c.pid)
        lookup.assert_not_called()
        self.assertIsNone(self.a.chase)
        self.assertIsNone(self.a.leg)
        self.assertTrue(arrival.cancelled())

    async def test_closed_pursuer_does_not_send_an_arrival(self):
        self.a.intercept(self.b.pid)
        chase_timer = self.a.chase_timer
        self.departing_leg(self.a)
        self.a.closed = True
        with patch.object(self.a, 'arrive') as arrive:
            self.a.lose_chase()
        arrive.assert_not_called()
        self.assertIsNone(self.a.chase)
        self.assertIsNone(self.a.chase_timer)
        self.assertTrue(chase_timer.cancelled())
        self.assertEqual(self.a.writer.frames, [])

    async def test_target_movement_rechecks_visibility_before_rescheduling(self):
        self.a.intercept(self.b.pid)
        handle = self.a.chase_timer
        self.b.gx += 100
        self.b.update_chasers()
        self.assertIsNone(self.a.chase)
        self.assertTrue(handle.cancelled())
        self.a.step_on_map.assert_called_once()

    async def test_contact_callback_cannot_catch_hidden_or_expired_target(self):
        for mode in ('hidden', 'expired', 'replaced'):
            with self.subTest(mode=mode):
                self.b.gx, self.a.chase = 5971.0, self.b.pid
                self.directory.add(self.b)
                self.a.chase_until = asyncio.get_running_loop().time() + 10
                state = (self.a.leg, self.a.gx, self.a.gy,
                         self.b.leg, self.b.gx, self.b.gy)
                if mode == 'hidden':
                    self.b.gx += 100
                elif mode == 'expired':
                    self.a.chase_until = 0
                else:
                    self.directory.remove(self.b)
                with patch.object(self.a, 'caught') as caught:
                    self.a.chase_contact(self.b, state, self.b.gx, self.b.gy)
                    caught.assert_not_called()
                self.assertIsNone(self.a.chase)

    async def test_stale_contact_does_not_cancel_new_manual_route(self):
        state = (None, self.a.gx, self.a.gy, None, self.b.gx, self.b.gy)
        leg = self.departing_leg(self.a)
        self.a.chase = None
        self.a.chase_contact(self.b, state, self.b.gx, self.b.gy)
        self.assertFalse(leg.cancelled())
        self.assertIsNotNone(self.a.leg)

    async def test_old_contact_keeps_new_chase_timer(self):
        self.a.intercept(self.c.pid)
        timer = self.a.chase_timer
        self.a.chase_contact(self.b, (), self.b.gx, self.b.gy)
        self.assertIs(self.a.chase_timer, timer)
        self.assertEqual(self.a.chase, self.c.pid)
        self.assertFalse(timer.cancelled())

    async def test_wire_command_for_hidden_target_has_no_movement_or_lookup_reply(self):
        self.b.gx += 100
        self.a.cmd_moveTo({'trg': str(self.b.pid)})
        self.assertEqual(self.a.writer.frames, [])
        self.a.step_on_map.assert_not_called()

    async def test_stale_seen_cannot_leak_movement_or_departure_coordinates(self):
        self.map._refresh()
        self.clear_frames()
        self.b.gx += 100
        self.map.legs[self.b] = (asyncio.get_running_loop().time(), self.b.gx, self.b.gy, 1, 0)
        self.map._send_move(self.a, self.b)
        self.map._introduce(self.a, self.b)
        self.map.leave(self.b)
        self.assertEqual(self.a.writer.frames, [])

    async def test_departure_checks_transmitted_point_not_rounded_cell(self):
        self.map.seen[self.a].add(self.b)
        self.b.gx = self.a.gx + server.VIEW_RADIUS
        self.map.legs[self.b] = (asyncio.get_running_loop().time(),
                                self.b.gx + 0.1, self.b.gy, 0, 0)
        self.map.leave(self.b)
        self.assertEqual(self.a.writer.frames, [])

    async def test_moved_prunes_hidden_subject_before_heartbeat(self):
        self.map._refresh()
        self.clear_frames()
        self.b.gx += 100
        self.map.moved(self.b)
        self.assertNotIn(self.b, self.map.seen[self.a])
        self.assertEqual(self.a.writer.frames, [])

    async def test_sent_coordinates_are_exactly_the_sample_that_passed_visibility(self):
        self.b.current_pos = Mock(side_effect=[(5971.0, 1730.5), (6071.0, 1730.5)])
        self.assertTrue(self.map._send_move(self.a, self.b))
        self.b.current_pos.assert_called_once()
        self.assertEqual(self.a.writer.frames[-1][1]['dx'], 5971.0)

    async def test_introduction_keeps_position_and_liveness_frames_in_one_sample(self):
        for already_told in (False, True):
            with self.subTest(already_told=already_told):
                self.map.told[self.a] = {self.b.pid} if already_told else set()
                self.clear_frames()
                x, y = self.a.gx + server.VIEW_RADIUS, self.a.gy
                with patch.object(self.a, 'current_pos', return_value=(self.a.gx, y)) as viewer, \
                        patch.object(self.b, 'current_pos', side_effect=[(x, y), (x + .1, y)]) as target:
                    self.map._introduce(self.a, self.b)
                expected = ['userMove'] if already_told else ['newUser', 'userMove']
                self.assertEqual([cmd for cmd, _ in self.a.writer.frames], expected)
                move = self.a.writer.frames[-1][1]
                self.assertEqual((move['dx'], move['dy']), (x, y))
                self.assertIn(self.b.pid, self.map.told[self.a])
                viewer.assert_called_once()
                target.assert_called_once()

    async def test_interpolated_positions_not_old_cells_decide_visibility(self):
        self.b.gx = self.a.gx + 1
        self.b.leg = (0, self.b.gx, self.b.gy, 2, 0)
        with patch.object(asyncio.get_running_loop(), 'time', return_value=10):
            self.assertFalse(self.map.can_see(self.a, self.b))

    async def test_visible_movement_chat_and_reintroduction_keep_native_frames(self):
        self.map._refresh()
        self.clear_frames()
        self.map.moved(self.b)
        self.assertEqual([n for n, _ in self.a.writer.frames], ['userMove'])
        self.clear_frames()
        self.map.chat(self.b, 'hello')
        self.assertEqual([n for n, _ in self.a.writer.frames], ['userMsg'])
        self.assertEqual(self.b.writer.frames, [])
        self.b.gx += 100
        self.map._refresh()
        self.clear_frames()
        self.b.gx -= 100
        self.map._refresh()
        self.assertEqual([n for n, _ in self.a.writer.frames], ['userMove'])

    async def test_closed_map_session_is_hidden_even_with_a_stale_timer(self):
        # The main branch has immediate map logout. A future release's
        # offline presence policy must be integrated and tested separately.
        self.b.closed, self.b.linger = True, object()
        self.assertFalse(self.map.can_see(self.a, self.b))

    async def test_audit_window_reopens_without_losing_total_count(self):
        clock = Mock()
        clock.time.side_effect = [0, 4.99, 5]
        with patch.object(server.asyncio, 'get_running_loop', return_value=clock), \
                patch.object(server.log, 'warning') as log:
            for _ in range(3):
                self.a.audit_hidden_intercept(self.b.pid)
        self.assertEqual(log.call_count, 2)
        self.assertEqual(self.a._hidden_intercepts, 3)

    async def test_denial_logging_is_bounded_and_counts_attempts(self):
        self.b.gx += 100
        with patch.object(server.log, 'warning') as log:
            for _ in range(100):
                self.a.intercept(self.b.pid)
        self.assertEqual(log.call_count, 1)
        self.assertEqual(self.a._hidden_intercepts, 100)
        self.a.step_on_map.assert_not_called()


if __name__ == '__main__':
    run_cases(MapVisibilityTests)
