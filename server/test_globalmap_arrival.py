"""Finite map legs, clicked targets and observer bounds on a controlled clock."""
import asyncio
import math
import os
import unittest
from unittest.mock import Mock, patch

os.environ['LAVA_DB'] = ':memory:'
os.environ.pop('LAVA_DB_URL', None)
import rooms
import server
from protocol import decode
from testkit import run_cases


class Handle:
    def __init__(self, when, callback, args):
        self.at, self.callback, self.args, self.off = when, callback, args, False

    def cancel(self):
        self.off = True


class Clock:
    def __init__(self):
        self.t, self.handles = 100.0, []

    def time(self):
        return self.t

    def call_later(self, delay, callback, *args):
        h = Handle(self.t + delay, callback, args)
        self.handles.append(h)
        return h


class Writer:
    def __init__(self):
        self.frames = []

    def write(self, data):
        self.frames.append(decode(data[:-1]))

    def close(self):
        pass

    def is_closing(self):
        return False


class GlobalMapArrival(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.enterContext(patch.object(asyncio, 'get_running_loop', return_value=self.clock))
        self.map = rooms.GlobalMapRoom(server.VIEW_RADIUS)
        self.enterContext(patch.object(server, 'GMAP', self.map))
        self.encounters = self.enterContext(patch.object(server, 'ENCOUNTERS', Mock()))
        self.caravans = self.enterContext(patch.object(server, 'CARAVANS', Mock()))
        self.walk = self.enterContext(patch.object(server.travel, 'walk', side_effect=lambda x,y,dx,dy:(x+dx,y+dy)))
        self.enterContext(patch.object(server.eden_map, 'inside_cell', return_value=False))
        self.s = self.player(1)

    def player(self, cid, multiplier=4.5):
        s = server.Session(Writer(), 'map-arrival-test')
        s.char_id, s.active = cid, {'name': 'MapArrival%d' % cid}
        s.on_map, s.gx, s.gy = True, 6040.25, 1763.25
        s.travel_speed = lambda: multiplier
        s.update_chasers = Mock()
        return s

    def frame(self, s, command):
        return [p for c,p in s.writer.frames if c == command][-1]

    def test_walk_larva_and_fast_rental_never_pass_a_delayed_endpoint_in_any_direction(self):
        for multiplier in (1, 4.5, 100):
            for dx,dy in ((1,0),(-1,0),(0,1),(.6,.8),(-.6,-.8)):
                with self.subTest(multiplier=multiplier, delta=(dx,dy)):
                    s = self.player(2,multiplier)
                    start = s.gx,s.gy
                    s.step_on_map(dx,dy)
                    handle = s.arrival
                    self.clock.t = handle.at + .3
                    self.assertEqual(s.current_pos(),(start[0]+dx,start[1]+dy))
                    self.assertIs(s.arrival,handle)  # clamp does not run extra callbacks.
                    s.cancel_travel()

    def test_authoritative_ack_contains_origin_endpoint_and_unchanged_larva_pace(self):
        self.s.move_on_map(dict(dx=100,dy=0))
        ack = self.frame(self.s,'moveAck')
        self.assertEqual((ack['dx'],ack['dy'],ack['end_x'],ack['end_y']),
                         (6040.25,1763.25,6041.25,1763.25))
        self.assertAlmostEqual(ack['vx'],server.TRAVEL_SPEED*4.5)
        self.assertAlmostEqual(self.s.arrival.at-self.clock.t,1/(server.TRAVEL_SPEED*4.5))

    def test_absolute_reclick_keeps_clicked_point_despite_server_and_render_clock_difference(self):
        self.s.step_on_map(4,0)
        previous = self.s.arrival
        self.clock.t += .3
        clicked = 6042.0,1763.75
        self.s.move_on_map(dict(dx=175,dy=50,tx=clicked[0],ty=clicked[1]))
        self.assertEqual(self.s._map_leg_end,clicked)
        self.assertTrue(previous.off)
        self.assertNotEqual(self.s.gx+1.75,clicked[0])  # the previous relative interpretation drifted.
        self.assertEqual(self.frame(self.s,'moveAck')['end_x'],clicked[0])

    def test_bad_optional_targets_never_cancel_or_replace_a_current_leg(self):
        self.s.step_on_map(4,0)
        leg, timer = self.s.leg,self.s.arrival
        for p in (dict(tx=1),dict(ty=1),dict(tx='nan',ty=0),dict(tx=0,ty='inf'),
                  dict(tx='bad',ty=0),dict(tx=None,ty=0),dict(dx='nan',dy=0)):
            self.s.move_on_map(p)
            self.assertIs(self.s.leg,leg)
            self.assertIs(self.s.arrival,timer)
            self.assertFalse(timer.off)

    def test_absolute_target_still_uses_native_terrain_clipping_for_timing_and_both_managers(self):
        accepted = 6040.75,1763.25
        self.walk.side_effect = lambda *args: accepted
        self.s.move_on_map(dict(tx=6045,ty=1763.25,dx=475,dy=0))
        self.walk.assert_called_once_with(6040.25,1763.25,4.75,0)
        self.assertEqual(self.s._map_leg_end,accepted)
        self.assertAlmostEqual(self.s.arrival.at-self.clock.t,.5/(server.TRAVEL_SPEED*4.5))
        for manager in (self.encounters,self.caravans):
            self.assertEqual(manager.arm.call_args.args[3:5],accepted)

    def test_arrival_cancel_and_new_speed_do_not_reuse_previous_bounds(self):
        self.s.step_on_map(3,0)
        previous = self.s.arrival
        self.s.cancel_travel()
        self.assertTrue(previous.off)
        self.assertIsNone(self.s._map_leg_end)
        self.s.travel_speed = lambda: 1
        self.s.step_on_map(0,1)
        self.assertAlmostEqual(self.frame(self.s,'moveAck')['vy'],server.TRAVEL_SPEED)
        self.s.arrive(*self.s._map_leg_end)
        self.assertIsNone(self.s.leg)
        self.assertIsNone(self.s._map_leg_end)
        self.assertEqual(self.frame(self.s,'userMove')['vx'],0)

    def test_observer_heartbeat_and_departure_share_the_same_bounded_endpoint(self):
        viewer = self.player(3)
        self.map.seen[viewer],self.map.seen[self.s] = {self.s},set()
        self.s.step_on_map(1,0)
        moving = self.frame(viewer,'userMove')
        self.assertEqual((moving['end_x'],moving['end_y']),self.s._map_leg_end)
        end = self.s._map_leg_end
        self.clock.t = self.s.arrival.at + .5
        self.map._send_move(viewer,self.s)
        frame = self.frame(viewer,'userMove')
        self.assertEqual((frame['dx'],frame['dy'],frame['vx'],frame['vy']),(*end,0,0))
        self.s.cancel_travel()  # native departure clears Session leg before map.leave.
        self.map.leave(self.s)
        stop = self.frame(viewer,'userMove')
        self.assertEqual((stop['dx'],stop['dy']),end)
        self.assertNotIn(self.s,self.map.seen[viewer])

    def test_visibility_gate_still_precedes_optional_endpoint_metadata(self):
        viewer = self.player(3)
        viewer.gx += server.VIEW_RADIUS+10
        self.s.step_on_map(1,0)
        self.assertFalse(self.map._send_move(viewer,self.s))
        self.assertEqual(viewer.writer.frames,[])

    def test_legacy_five_value_and_eden_legs_keep_the_original_safe_fallback(self):
        self.s.leg=(self.clock.t,6040.25,1763.25,.1,0)
        self.clock.t += 1
        self.assertEqual(self.s.current_pos(),(6040.35,1763.25))
        self.s.eden_sentence=True
        with patch.object(server.eden_map,'walk',return_value=(10,20)) as walk:
            self.assertEqual(self.s.current_pos(),(10,20))
            walk.assert_called_once()
        self.s._map_leg_end=(10,20)
        with patch.object(server.eden_map,'clamp',side_effect=lambda x,y,loc:(x,y)):
            self.clock.t += 1_000_000
            self.assertEqual(self.s.current_pos(),(10,20))


if __name__ == '__main__':
    run_cases(GlobalMapArrival)
