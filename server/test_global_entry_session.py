"""Real session/map acknowledgements and safe placement across the load gap."""
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import combat
import coasts
import location_entry
import movement
import mobs
import quests
import progression
import rooms
import server
import travel
import world
import test_release_battle as fixtures
from testkit import run_cases


class CampMapEntry(unittest.TestCase):
    def setUp(self):
        import boundary_world
        self.s = s = server.Session.__new__(server.Session)
        s.on_map, s.char_id, s.loc, s.pos = True, 1, NS(id=103), 12
        s.gx, s.gy, s.leg = 10.25, 20.75, None
        s.combat = NS(refuse_leave=lambda: False)
        s.skill_level = Mock(return_value=14)
        s.cancel_travel, s.enter_location = Mock(), Mock()
        s.entry_occupancy = lambda room: set()
        self.frames = []
        s.send = lambda cmd, **p: self.frames.append((cmd, p))
        self.target = self.enterContext(patch.object(world, 'location_at', return_value=81))
        self.enterContext(patch.object(world, 'location', side_effect=lambda i: NS(id=i)))
        self.enterContext(patch.object(boundary_world, 'cell_row', return_value=None))
        self.enterContext(patch.object(boundary_world, 'manifest', return_value={}))
        self.slot = self.enterContext(patch.object(server.bosses, 'slot_of', return_value=1))
        self.enterContext(patch.object(server.bosses, 'keeps_hours', return_value=True))
        self.enterContext(patch.object(server, 'STORE', NS(event_reward_deadline=lambda i: 0)))
        self.map = self.enterContext(patch.object(server, 'GMAP', Mock()))
        self.rooms = self.enterContext(patch.object(server, 'ROOMS', NS(rooms={}, get=Mock())))
        self.enterContext(patch.object(combat, 'room_combat', return_value=Mock()))
        self.enterContext(patch.object(location_entry, 'has_combat_mobs', return_value=True))
        self.enterContext(patch.object(location_entry, 'choose', return_value=55))

    def test_denials_keep_map_and_fractional_position_then_allow_neighbour(self):
        s = self.s
        for i in range(100):
            self.target.return_value = (81, 83)[i % 2]
            s.cmd_chWorld({})
            self.assertEqual(len(self.frames), (i + 1) * 2)
            self.assertEqual(self.frames[-2], ('cmdAck', dict(res=server.RES_NO_WAY)))
            self.assertEqual(self.frames[-1][0], 'userMsg')
            self.assertIn('до 7-го уровня', str(self.frames[-1][1]['entry']))
        self.assertEqual(len(self.frames), 200)
        self.assertTrue(s.on_map)
        self.assertEqual((s.gx, s.gy, s.loc.id, s.pos), (10.25, 20.75, 103, 12))
        self.map.leave.assert_not_called()
        self.rooms.get.assert_not_called()
        s.cancel_travel.assert_not_called()
        s.enter_location.assert_not_called()
        self.target.return_value = 103
        s.gx = 11.25
        s.cmd_chWorld({})
        self.assertEqual(self.frames[200:], [('cmdAck', dict(res=0))])
        self.map.leave.assert_called_once_with(s)
        s.enter_location.assert_called_once_with(global_entry=(103, 11, 20, 11.25, 20.75))

    def test_lusher_overtime_and_reward_lock_end_without_reloading_map(self):
        self.s.skill_level.return_value = 16
        self.slot.return_value = None
        boss = NS(type_id=283, away=False, alive=True, target=1, aim=None)
        self.rooms.rooms[81] = NS(loc=NS(id=81), combat=NS(mobs={1: boss}))
        now = self.enterContext(patch.object(server.bosses, 'clock', return_value=100))
        deadline = server.STORE.event_reward_deadline = Mock(return_value=0)

        def denied():
            self.frames.clear()
            self.s.cmd_chWorld({})
            self.assertEqual([cmd for cmd, _ in self.frames], ['cmdAck', 'userMsg'])
            self.assertEqual(self.frames[0][1]['res'], server.RES_NO_WAY)
            self.assertTrue(self.s.on_map)
            self.assertEqual((self.s.gx, self.s.gy), (10.25, 20.75))
            self.s.cancel_travel.assert_not_called()
            self.map.leave.assert_not_called()
            self.s.enter_location.assert_not_called()

        denied()
        boss.alive, boss._corpse_done = False, False
        denied()
        deadline.assert_not_called()
        boss._corpse_done = True
        deadline.return_value = 101
        denied()
        deadline.assert_called_once_with(81)
        now.return_value = 101
        self.frames.clear()
        self.s.cmd_chWorld({})
        self.assertEqual(self.frames, [('cmdAck', dict(res=0))])
        self.map.leave.assert_called_once_with(self.s)
        self.s.enter_location.assert_called_once_with(global_entry=(81, 10, 20, 10.25, 20.75))

    def test_level_cap_is_inclusive(self):
        self.s.skill_level.return_value = 7
        self.s.cmd_chWorld({})
        self.assertEqual(self.frames, [('cmdAck', dict(res=0))])
        self.s.enter_location.assert_called_once()

    def test_camp_reopens_outside_event(self):
        self.s.cmd_chWorld({})
        self.assertTrue(self.s.on_map)
        self.frames.clear()
        self.slot.return_value = None
        self.s.cmd_chWorld({})
        self.assertEqual(self.frames, [('cmdAck', dict(res=0))])
        self.s.enter_location.assert_called_once()

    def test_abri_camps_check_level_before_leaving_the_map(self):
        for loc in (88, 89, 90, 92):
            with self.subTest(loc=loc):
                self.target.return_value = loc
                self.frames.clear()
                self.s.cmd_chWorld({})
                self.assertEqual(self.frames[0], ('cmdAck', dict(res=server.RES_NO_WAY)))
                self.assertIn('до 13-го уровня', self.frames[1][1]['entry'])
                self.assertTrue(self.s.on_map)
                self.map.leave.assert_not_called()
                self.s.enter_location.assert_not_called()
        self.s.skill_level.return_value = 13
        self.frames.clear()
        self.s.cmd_chWorld({})
        self.assertEqual(self.frames, [('cmdAck', dict(res=0))])
        self.s.enter_location.assert_called_once()

    def test_uncapped_camp_does_not_query_level_or_schedule_before_entry(self):
        self.target.return_value = 91  # DSR remains open at all levels.
        self.s.cmd_chWorld({})
        self.s.skill_level.assert_not_called()
        self.slot.assert_not_called()
        self.assertEqual(self.frames, [('cmdAck', dict(res=0))])
        self.s.enter_location.assert_called_once()


class GlobalEntrySessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = fixtures.BattleFixes()
        await self.case.asyncSetUp()
        self.s, self.other, _ = self.case.players
        self.store = self.case.store
        self.directory = rooms.Directory()
        self.manager = rooms.Rooms(world.mob_types())
        self.map = NS(enter=Mock(), leave=Mock(), moved=Mock())
        for name, value in (
            ('ROOMS', self.manager), ('ONLINE', self.directory), ('GMAP', self.map),
            ('PARTIES', NS(online=Mock(), party_of=lambda s: None, disconnected=Mock())),
            ('CLANS', NS(online=Mock(), entered=Mock(), offline=Mock())),
            ('broadcast_online_count', Mock()),
        ):
            self.enterContext(patch.object(server, name, value))
        self.s.training_resume_char = self.s.char_id
        loc = world.location(103)
        self.accepted = (loc.id, loc.entry_cell(), 5879, 2012, False)
        self.s._accepted_place = self.accepted
        self.store.save_position(self.s.char_id, *self.accepted)
        self.on_map()

    async def asyncTearDown(self):
        for room in self.manager.rooms.values():
            if room.combat and room.combat.timer:
                room.combat.timer.cancel()
            clock = getattr(room, 'motion', None)
            if clock and clock.timer:
                clock.timer.cancel()
        self.s.cancel_travel()
        await self.case.asyncTearDown()

    def on_map(self, fx=.5, fy=.5):
        self.s.combat.left()
        if self.s.room is not None:
            self.s.room.players.pop(self.s, None)
        self.s.loc = world.location(103)
        self.s.room = None
        self.s.pos = self.s.loc.entry_cell()
        self.s.gx, self.s.gy = 5879 + fx, 2012 + fy
        self.s.on_map = True
        self.s.eden_sentence = None
        self.s.writer.frames.clear()
        self.map.leave.reset_mock()

    def acks(self):
        return [p['res'] for cmd, p in self.s.writer.frames if cmd == 'cmdAck']

    def room(self):
        result = self.manager.get(103)
        combat.room_combat(result, self.store).keep_hours()
        return result

    def expected(self, x, y):
        room = self.room()
        return location_entry.choose(room.loc, x, y,
            occupied=movement.get(room).occupied(exclude=self.s),
            near_exits=location_entry.has_combat_mobs(room))

    async def test_installed_regional_coasts_enter_from_the_map_with_local_profiles(self):
        import boundary_world as bw
        import json
        from pathlib import Path
        snapshot=json.loads((Path(__file__).resolve().parents[1]/'data/boundary_world.json').read_bytes())
        # These are installed per-coordinate rooms, not the fourteen withdrawn
        # preliminary bindings. Leave every other session test on its baseline.
        def clear():
            for fn in (bw.by_id,bw.blocked_cells,bw.regions,bw.overlay_path,coasts.profiles):
                fn.cache_clear()
            world._CACHE.clear();travel._SIDES.clear();travel._WAYS.clear()
        self.enterContext(patch.object(bw,'manifest',return_value=snapshot))
        clear();self.addCleanup(clear)
        for key in ('5945,1728','5854,1846','5853,1939','6093,2015'):
            record=snapshot['cells'][key]
            loc_id=record['id'];type_id=record['crocodile']['type_id'];level=record['crocodile']['level']
            for fraction in (.01,.5,.99):
                with self.subTest(location=loc_id,fraction=fraction):
                    self.on_map()
                    self.s.loc = world.location(loc_id)
                    self.s.pos = self.s.loc.entry_cell()
                    gx,gy = world.cell_of(loc_id)
                    self.s.gx,self.s.gy = gx+fraction,gy+fraction
                    self.s.handle('chWorld',{})
                    self.assertEqual(self.acks(),[0])
                    self.assertFalse(self.s.on_map)
                    self.s.handle('lenter',{'accept':1})
                    self.assertFalse(self.s.closed)
                    self.assertEqual(self.s.loc.id,loc_id)
                    self.assertEqual(self.s._accepted_place[0],loc_id)
                    self.assertEqual((self.s.gx,self.s.gy),(gx,gy))
                    rc = self.s.room.combat
                    self.assertTrue(rc.mobs)
                    self.assertEqual({m.type_id for m in rc.mobs.values()},{type_id})
                    for mob in rc.mobs.values():
                        self.assertEqual(mob.level,level)
                        self.assertGreater(mobs.hex_distance(self.s.pos,mob.cell,self.s.loc.width),
                                           mob.stats.aggro)
                    mob = next(iter(rc.mobs.values()))
                    self.s.send_npc_info(mob.eid)
                    info = next(fields for cmd,fields in reversed(self.s.writer.frames)
                                if cmd == world.USERINFO[world.MOB] and fields.get('id')==mob.eid)
                    self.assertEqual(info['lvl'],level)

    async def test_real_global_toggle_uses_fraction_and_publishes_same_safe_cell(self):
        positions = set()
        for fx in (.05, .5, .95):
            for fy in (.05, .5, .95):
                with self.subTest(fx=fx, fy=fy):
                    self.on_map(fx, fy)
                    chosen = self.expected(self.s.gx, self.s.gy)
                    self.s.handle('chWorld', {})
                    self.assertFalse(self.s.closed)
                    self.assertFalse(self.s.on_map)
                    self.assertEqual(self.acks(), [0])
                    self.assertEqual(self.s.pos, chosen)
                    self.assertEqual((self.s.gx, self.s.gy), (5879, 2012))
                    self.s.handle('lenter', {'accept': 1})
                    self.assertFalse(self.s.closed)
                    frame = next(p for cmd, p in self.s.writer.frames if cmd == 'lenter')
                    self.assertEqual(frame['pos'], chosen)
                    self.assertEqual(self.s.pos, chosen)
                    self.assertIsNone(self.s._global_entry)
                    self.assertIn(self.s, self.room().players)
                    positions.add(chosen)
        self.assertGreater(len(positions), 3)

    async def test_local_exit_projects_position_persists_and_returns_to_a_safe_entry(self):
        positions = set()
        for fx in (.05, .5, .95):
            for fy in (.05, .5, .95):
                with self.subTest(fx=fx, fy=fy):
                    self.on_map()
                    self.s.handle('chWorld', {})
                    self.s.handle('lenter', {'accept': 1})
                    loc = self.s.loc
                    blocked = loc.obstacles | movement.get(self.s.room).occupied(exclude=self.s)
                    free = set(range(loc.width * loc.height)) - blocked
                    target = min(free, key=lambda c: (
                        (c % loc.width / (loc.width - 1) - fx) ** 2
                        + (c // loc.width / (loc.height - 1) - fy) ** 2, c))
                    self.s.pos = target
                    self.s.writer.frames.clear()
                    self.s.handle('chWorld', {})
                    self.assertEqual(self.acks(), [0])
                    self.assertTrue(self.s.on_map)
                    point = self.s.gx, self.s.gy
                    self.assertEqual(tuple(map(math.floor, point)), (5879, 2012))
                    self.assertEqual(point, (
                        round(5879 + min(.99, target % loc.width / (loc.width - 1)), 2),
                        round(2012 + min(.99, target // loc.width / (loc.height - 1)), 2)))
                    packet = next(p for cmd, p in self.s.writer.frames if cmd == 'gmap')
                    self.assertEqual((packet['x'], packet['y']), point)
                    saved = self.store.character(self.s.char_id)
                    self.assertEqual((saved['gx'], saved['gy'], saved['on_map']), (*point, 1))
                    expected = self.expected(*point)
                    self.s.writer.frames.clear()
                    self.s.handle('chWorld', {})
                    self.s.handle('lenter', {'accept': 1})
                    self.assertFalse(self.s.closed)
                    self.assertEqual(self.acks(), [0])
                    self.assertEqual(self.s.pos, expected)
                    self.assertNotIn(self.s.pos, loc.obstacles)
                    positions.add(point)
        self.assertEqual(len(positions), 9)

    async def test_local_exit_uses_completed_walking_hex_not_accepted_destination(self):
        self.s.handle('chWorld', {})
        self.s.handle('lenter', {'accept': 1})
        loc = self.s.loc
        blocked = (set(loc.obstacles) | set(travel.exit_sides(loc))
                   | movement.get(self.s.room).occupied(exclude=self.s))
        blocked.update(c for cells, _record in travel.walk_ins(loc) for c in cells)
        route = next([y * loc.width + x + step for step in range(7)]
                     for y in range(loc.height) for x in range(loc.width - 6)
                     if all(y * loc.width + x + step not in blocked for step in range(7)))
        self.s.pos = route[0]
        self.s.handle('moveTo', {'path': route})
        self.assertEqual(self.s.pos, route[-1])
        self.assertEqual(self.s.live_cell(), route[0])
        expected = location_entry.map_position(loc, route[0], 5879, 2012)
        unwalked = location_entry.map_position(loc, route[-1], 5879, 2012)
        self.assertNotEqual(expected, unwalked)
        self.s.writer.frames.clear()
        self.s.handle('chWorld', {})
        self.assertEqual(self.acks(), [0])
        self.assertEqual((self.s.gx, self.s.gy), expected)

    def walk_towards_exit_during_pvp_pause(self):
        self.s.handle('chWorld', {})
        self.s.handle('lenter', {'accept': 1})
        loc = self.s.loc
        self.other.combat.left()
        self.case.room.players.pop(self.other, None)
        self.other.loc, self.other.room = loc, self.s.room
        self.other.pos = next(c for c in loc.entries if c not in loc.obstacles and c != self.s.pos)
        self.s.room.players[self.other] = True
        blocked = loc.obstacles | movement.get(self.s.room).occupied(exclude=self.s)
        for end in travel.exit_sides(loc):
            try:
                travel.plan_exit(loc, end, 5879, 2012)
            except travel.Refused:
                continue
            for middle in progression.hex_neighbours(end, loc.width, loc.height):
                if middle in blocked or travel.side_at(loc, middle) is not None:
                    continue
                for start in progression.hex_neighbours(middle, loc.width, loc.height):
                    if start in blocked or travel.side_at(loc, start) is not None:
                        continue
                    self.s.pos = start
                    self.s.handle('moveTo', {'path': [start, middle, end]})
                    self.s.combat.engage_player(self.other.combat)
                    self.s.combat.last_hit = 100 - combat.LEAVE_COMBAT_TIMEOUT - 1
                    self.assertFalse(self.s.combat.in_combat())
                    self.assertEqual(self.s.pos, end)
                    self.assertEqual(self.s.live_cell(), start)
                    self.s.writer.frames.clear()
                    return start, end
        self.fail('A real market exit with a walkable approach is required')

    async def check_pvp_exit_waits_for_actual_exit_hex(self, params, refused):
        with self.case.at(100):
            start, end = self.walk_towards_exit_during_pvp_pause()
            room, walk = self.s.room, self.s.walk
            self.s.handle('chWorld', params)
            self.assertEqual(self.acks(), [refused])
            self.assertIs(self.s.room, room)
            self.assertFalse(self.s.on_map)
            self.assertEqual(self.s.live_cell(), start)
            self.assertEqual(self.s.pos, end)
            self.assertIs(self.s.walk, walk)
            self.assertFalse(any(cmd in ('gmap', 'lcall') for cmd, _ in self.s.writer.frames))
        with self.case.at(100 + 2 * movement.get(room).step + .01):
            self.assertEqual(self.s.live_cell(), end)
            self.s.writer.frames.clear()
            self.s.handle('chWorld', params)
            self.assertEqual(self.acks(), [0])
            self.assertTrue(any(cmd in ('gmap', 'lcall') for cmd, _ in self.s.writer.frames))

    async def test_plain_pvp_exit_waits_for_the_walk_to_reach_a_real_exit(self):
        await self.check_pvp_exit_waits_for_actual_exit_hex({}, server.RES_NO_WAY)

    async def test_neighbour_pvp_exit_waits_for_the_walk_to_reach_a_real_exit(self):
        await self.check_pvp_exit_waits_for_actual_exit_hex({'to': 1}, server.RES_NOT_AVAILABLE)

    async def test_fractional_map_entry_keeps_the_parent_cell_for_every_side_exit(self):
        for side in travel.SIDES:
            with self.subTest(side=side):
                self.on_map(.99, .99)
                self.s.handle('chWorld', {})
                self.s.handle('lenter', {'accept': 1})
                self.assertEqual((self.s.gx, self.s.gy), (5879, 2012))
                loc = self.s.loc
                blocked = loc.obstacles | movement.get(self.s.room).occupied(exclude=self.s)
                cell = next(c for c, exit_side in travel.exit_sides(loc).items()
                            if exit_side == side and c not in blocked)
                expected = travel.plan_exit(loc, cell, 5879, 2012)
                self.s.pos = cell
                self.s.writer.frames.clear()
                self.s.handle('chWorld', {'to': 1})
                self.assertEqual(self.acks(), [0])
                self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy),
                                 (expected.loc_id, expected.gx, expected.gy))
                self.assertNotIn(self.s.pos, self.s.loc.obstacles)

    async def test_encounter_and_outside_world_keep_their_original_return_position(self):
        self.s.handle('chWorld', {})
        self.s.handle('lenter', {'accept': 1})
        self.s.gx, self.s.gy = 5879.25, 2012.75
        with patch.object(server.ENCOUNTERS, 'room_key', return_value=('test', 'encounter')):
            self.s.writer.frames.clear()
            self.s.handle('chWorld', {})
        self.assertEqual(self.acks(), [0])
        self.assertEqual((self.s.gx, self.s.gy), (5879.25, 2012.75))
        self.on_map()
        self.s.handle('chWorld', {})
        self.s.handle('lenter', {'accept': 1})
        self.s.gx, self.s.gy = travel.MAP_X[1] + 1, 2012
        self.s.writer.frames.clear()
        self.s.handle('chWorld', {})
        self.assertEqual(self.acks(), [0])
        self.assertEqual((self.s.gx, self.s.gy), (travel.MAP_X[1], 2012))

    async def test_loading_rechecks_occupied_entry_and_escape_route(self):
        self.s.handle('chWorld', {})
        first = self.s.pos
        room = self.room()
        # Leave the selected hex empty, but surround it: free_cell alone
        # would keep it and strand the loading player inside this NPC ring.
        import progression
        for i, cell in enumerate(progression.hex_neighbours(first, room.loc.width, room.loc.height)):
            room.npcs[8000 + i] = rooms.NPC(cell, 1, world.TEACHER)
        expected = self.expected(5879.5, 2012.5)
        self.assertNotEqual(first, expected)
        self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertEqual(self.s.pos, expected)
        self.assertEqual(self.acks(), [0])

    async def test_combat_map_arrival_uses_exit_neighbour_and_rechecks_a_moving_mob(self):
        room = self.room()
        centre = location_entry.choose(room.loc, 5879.5, 2012.5)
        eid = self.manager.ids.npc()
        mob = mobs.Mob(eid, 191, centre)
        room.npcs[eid] = rooms.NPC(centre, 191, world.MOB)
        room.combat.mobs[eid] = mob
        self.s.handle('chWorld', {})
        first = self.s.pos
        self.assertNotEqual(first, centre)
        self.assertTrue(set(progression.hex_neighbours(first, room.loc.width, room.loc.height))
                        & set(travel.exit_sides(room.loc)))
        # The NPC reaches the chosen landing while artwork is still loading.
        mob.cell = first
        room.npcs[eid] = room.npcs[eid]._replace(cell=first)
        self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertNotIn(self.s.pos, (centre, mob.cell))
        free_exits = set(travel.exit_sides(room.loc)) - movement.get(room).occupied(exclude=self.s)
        self.assertTrue(set(progression.hex_neighbours(self.s.pos, room.loc.width, room.loc.height))
                        & free_exits)
        frame = next(p for cmd, p in self.s.writer.frames if cmd == 'lenter')
        self.assertEqual(frame['pos'], self.s.pos)

    async def test_peaceful_map_arrival_keeps_the_declared_central_entry(self):
        room = self.room()
        self.assertFalse(location_entry.has_combat_mobs(room))
        chosen = self.expected(5879.5, 2012.5)
        self.assertIn(chosen, room.loc.entries)
        self.s.handle('chWorld', {})
        self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertEqual(self.s.pos, chosen)

    async def test_all_safe_entries_taken_refuses_before_success_and_stays_on_map(self):
        room = self.room()
        before = (self.s.loc, self.s.pos, self.s.gx, self.s.gy)
        with patch.object(movement.get(room), 'occupied', return_value=range(room.loc.width * room.loc.height)):
            self.s.handle('chWorld', {})
        self.assertEqual(self.acks(), [server.RES_NO_WAY])
        self.assertTrue(self.s.on_map)
        self.assertFalse(self.s.closed)
        self.assertEqual((self.s.loc, self.s.pos, self.s.gx, self.s.gy), before)
        self.assertFalse(any(cmd == 'lcall' for cmd, _ in self.s.writer.frames))
        self.map.leave.assert_not_called()

    async def test_all_entries_blocked_during_load_refuses_and_preserves_last_accepted_place(self):
        self.s.handle('chWorld', {})
        room = self.room()
        self.s.writer.frames.clear()
        with patch.object(movement.get(room), 'occupied', return_value=range(room.loc.width * room.loc.height)):
            self.s.handle('lenter', {'accept': 1})
        self.assertEqual(self.acks(), [server.RES_NO_WAY])
        self.assertTrue(self.s.closed)
        self.assertFalse(any(cmd == 'lenter' for cmd, _ in self.s.writer.frames))
        saved = self.store.character(self.s.char_id)
        self.assertEqual(tuple(saved[k] for k in ('loc', 'pos', 'gx', 'gy', 'on_map')), self.accepted)

    async def test_unexpected_preflight_or_lcall_failure_closes_without_duplicate_ack(self):
        # A broken occupancy/load path must never leave the ACK FIFO waiting.
        for after_ack in (False, True):
            with self.subTest(after_ack=after_ack):
                self.s.closed = False
                self.on_map()
                target = (patch.object(self.s, 'enter_location', side_effect=RuntimeError('failed lcall'))
                          if after_ack else patch.object(self.manager, 'get', side_effect=RuntimeError('failed room')))
                with target:
                    self.s.handle('chWorld', {})
                self.assertTrue(self.s.closed)
                self.assertEqual(self.acks(), [0] if after_ack else [])
                saved = self.store.character(self.s.char_id)
                self.assertEqual(tuple(saved[k] for k in ('loc', 'pos', 'gx', 'gy', 'on_map')), self.accepted)

    async def test_non_map_arrival_clears_fractional_entry_and_keeps_its_own_position(self):
        self.s.handle('chWorld', {})
        self.assertIsNotNone(self.s._global_entry)
        self.s.loc = world.location(41)
        self.s.pos = self.s.loc.entry_cell()
        self.s.gx, self.s.gy = 5965, 1728
        original = self.s.pos
        self.s.enter_location()
        self.assertIsNone(self.s._global_entry)
        with patch.object(location_entry, 'choose', side_effect=AssertionError('Not a map arrival')):
            self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertEqual(self.s.pos, original)

    async def test_patrol_load_cannot_publish_an_unsafe_stale_position(self):
        import patrol_geometry
        self.s.loc = world.location(123)
        self.s.on_map = False
        self.s.gx, self.s.gy = world.cell_of(123)
        destination = self.manager.get(123)
        destination.patrol_interceptions = {self.s.char_id}
        geometry = patrol_geometry.area(self.s.loc)
        self.s.pos = min(geometry.connected - geometry.open_cells)
        original = self.s.pos
        self.s.enter_location()
        self.s.writer.frames.clear()
        self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertNotEqual(self.s.pos, original)
        self.assertIn(self.s.pos, geometry.open_cells)
        self.assertEqual([p['pos'] for cmd,p in self.s.writer.frames if cmd=='lenter'], [self.s.pos])
        self.assertTrue(all(npc.cell != self.s.pos for npc in destination.npcs.values()))

    async def test_missing_location_restores_home_entry_and_saves_the_arrival(self):
        home = world.location(36)
        cell = world.cell_of(home.id)
        self.store.set_home(self.s.char_id, home.id, *cell)
        entry = travel.off_walk_in(home, home.entry_cell())
        # Even a hex that happens to be walkable at home must not carry over.
        stale = next(i for i in range(home.width * home.height)
                     if i != entry and i not in home.obstacles and travel.off_walk_in(home, i) == i)
        for missing in (world.NEW_ID_LIMIT - 1, 1 << 26, None):
            with self.subTest(missing=missing):
                self.store.save_position(self.s.char_id, missing, stale, 5879, 2012, False)
                saved = self.store.character(self.s.char_id)
                self.assertEqual(server.saved_place(saved), home.title)
                self.assertIsNone(self.s.restore(saved))
                self.assertEqual((self.s.loc.id, self.s.pos, self.s.gx, self.s.gy, self.s.on_map),
                                 (home.id, entry, *cell, False))
                self.s.writer.frames.clear()
                self.s.enter_location()
                self.assertEqual([(p['id'], p['g_id']) for cmd, p in self.s.writer.frames if cmd == 'lcall'],
                                 [(home.id, world.pack(*cell))])
                self.s.handle('lenter', {'accept': 1})
                self.assertFalse(self.s.closed)
                row = self.store.character(self.s.char_id)
                self.assertEqual(tuple(row[k] for k in ('loc', 'pos', 'gx', 'gy', 'on_map')),
                                 (home.id, self.s.pos, *cell, 0))

    async def test_missing_home_uses_start_but_valid_locations_do_not_move(self):
        missing = world.NEW_ID_LIMIT - 1
        self.store.set_home(self.s.char_id, missing, 5879, 2012)
        for loc_id in (103, world.pack(6000, 1800), missing):
            with self.subTest(loc_id=loc_id):
                self.store.save_position(self.s.char_id, loc_id, None, 6000, 1800, False)
                self.s.restore(self.store.character(self.s.char_id))
                expected = ((server.START_LOC, server.GLOBAL_X, server.GLOBAL_Y)
                            if loc_id == missing else (loc_id, 6000, 1800))
                self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), expected)

    async def test_reconnect_from_map_uses_floor_and_preserves_fraction_through_loading(self):
        self.on_map(.95, .95)
        self.s.save_place()
        saved = self.store.character(self.s.char_id)
        expected = self.expected(5879.95, 2012.95)
        pending = self.s.restore(saved)
        self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), (103, 5879, 2012))
        self.s.enter_location(global_entry=pending)
        self.assertEqual(self.s.pos, expected)
        self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertEqual(self.s.pos, expected)

    async def test_reconnect_in_eden_preserves_confinement_and_fractional_entry(self):
        import eden
        import eden_map
        self.s.eden_sentence = eden.assign(self.store, self.s.char_id, 'test', 'Map entry')
        x, y = eden_map.CENTER_CELL
        point = (x + .95, y + .95)
        self.store.save_position(self.s.char_id, eden.CENTER, None, *point, True)
        saved = self.store.character(self.s.char_id)
        pending = self.s.restore(saved)
        self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), (eden.CENTER, x, y))
        self.assertEqual(pending[3:], point)
        self.s.enter_location(global_entry=pending)
        room = self.manager.get(eden.CENTER)
        combat.room_combat(room, self.store).keep_hours()
        expected = location_entry.choose(room.loc, *point,
            occupied=movement.get(room).occupied(exclude=self.s),
            near_exits=location_entry.has_combat_mobs(room))
        self.s.handle('lenter', {'accept': 1})
        self.assertFalse(self.s.closed)
        self.assertEqual(self.s.pos, expected)
        self.assertTrue(eden.inside(self.s.loc))

    async def test_corrupt_saved_map_coordinates_fall_back_without_login_loop_or_eden_escape(self):
        import eden
        for confined in (False, True):
            if confined:
                eden.assign(self.store, self.s.char_id, 'test', 'Invalid map position')
            for x, y in ((None, None), (float('inf'), 2012), (-1, 2012), (5879, float('nan'))):
                with self.subTest(confined=confined, x=x, y=y):
                    self.store.save_position(self.s.char_id, 103, None, x, y, True)
                    saved = self.store.character(self.s.char_id)
                    pending = self.s.restore(saved)
                    self.assertIsNone(pending)
                    self.assertFalse(self.s.on_map)
                    if confined:
                        self.assertTrue(eden.inside(self.s.loc))
                    else:
                        expected = travel.home(dict(saved), (server.START_LOC, server.GLOBAL_X, server.GLOBAL_Y))
                        self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), expected)
                    self.assertNotIn(self.s.pos, self.s.loc.obstacles)

    async def test_saved_global_position_cannot_enter_new_depth_or_internal_tunnel(self):
        import boundary_world as bw
        import eden
        for confined in (False,True):
            if confined:
                eden.assign(self.store,self.s.char_id,'test','Closed saved cell')
            for blocked,record in ((True,None),(False,{'global_entry':False})):
                with self.subTest(confined=confined,blocked=blocked), \
                        patch.object(bw,'blocked',return_value=blocked),patch.object(bw,'cell_row',return_value=record):
                    self.store.save_position(self.s.char_id,103,None,6000.5,1750.5,True)
                    saved=self.store.character(self.s.char_id)
                    self.assertIsNone(self.s.restore(saved))
                    self.assertFalse(self.s.on_map)
                    if confined:
                        self.assertTrue(eden.inside(self.s.loc))
                    else:
                        self.assertEqual((self.s.loc.id,self.s.gx,self.s.gy),
                            travel.home(dict(saved),(server.START_LOC,server.GLOBAL_X,server.GLOBAL_Y)))
                    self.assertNotIn(self.s.pos,self.s.loc.obstacles)

    def home(self):
        row = self.store.character(self.s.char_id)
        return row['home_loc'], row['home_gx'], row['home_gy']

    def follow(self, origin, qtype):
        self.s.loc = world.location(origin)
        self.s.gx, self.s.gy = world.cell_of(origin)
        self.s.pos = self.s.loc.entry_cell()
        self.s.on_map = False
        self.s.room = self.manager.get(origin)
        self.s.hold_line = lambda _verb: None
        self.s.follow_way(quests.get(qtype), self.s.room)

    async def test_all_city_carriers_persist_destination_and_home_before_loading(self):
        expected = {43, 44, 273, 274, 275, 276, 277, 279, 280, 281, 282, 283, 284,
                    630, 631, 18100}
        routes = [(int(origin), row) for origin, rows in travel._passages()['quest'].items()
                  for row in rows if row.get('set_home')]
        self.assertEqual({row['quest'] for _, row in routes}, expected)
        for origin, row in routes:
            with self.subTest(quest=row['quest']):
                self.s.char.set_skill(progression.SHOOTING, 2 if row['quest'] == 44 else 17)
                self.follow(origin, row['quest'])
                target = (row['target_loc_id'], *world.cell_of(row['target_loc_id']))
                self.assertEqual(self.home(), target)
                saved = self.store.character(self.s.char_id)
                self.assertEqual((saved['loc'], saved['gx'], saved['gy']), target)
                self.s.cmd_lenter({'accept': 1})
                self.assertEqual(travel.home(self.store.character(self.s.char_id), (0, 0, 0)), target)
                self.s.go_home()
                self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), target)
                self.s.cmd_lenter({'accept': 1})

    async def test_ordinary_quest_passages_do_not_bind_home(self):
        before = self.home()
        self.follow(153, 7)
        self.s.cmd_lenter({'accept': 1})
        self.assertEqual(self.home(), before)

    async def test_failed_home_write_rolls_back_both_home_and_arrival_position(self):
        before = dict(self.store.character(self.s.char_id))
        write = self.store.set_home

        def fail_after_write(*args):
            write(*args)
            raise RuntimeError('injected home write failure')

        with patch.object(self.store, 'set_home', side_effect=fail_after_write):
            with self.assertRaisesRegex(RuntimeError, 'home write failure'):
                self.follow(37, 273)
        after = dict(self.store.character(self.s.char_id))
        for key in ('home_loc', 'home_gx', 'home_gy', 'loc', 'pos', 'gx', 'gy', 'on_map'):
            self.assertEqual(after[key], before[key], key)
        self.assertEqual(self.s.loc.id, 37)

    async def test_cancelled_or_unavailable_ride_never_changes_home(self):
        before = self.home()
        self.s.loc = world.location(37)
        self.s.gx, self.s.gy = world.cell_of(37)
        self.s.on_map = False
        self.s.room = self.manager.get(37)
        self.s.hold_line = lambda _verb: None
        for cancelled in (True, False):
            self.s.closed = cancelled
            with patch.object(travel, 'plan_quest_way', side_effect=travel.Refused('no destination')):
                self.s.follow_way(quests.get(273), self.s.room)
            self.assertEqual(self.home(), before)
            self.assertEqual(self.s.loc.id, 37)

    async def test_level_gain_while_waiting_cannot_bypass_nubian_return_cap(self):
        before = self.home()
        self.s.loc = world.location(41)
        self.s.gx, self.s.gy = world.cell_of(41)
        self.s.on_map = False
        self.s.room = self.manager.get(41)
        self.s.char.set_skill(progression.SHOOTING, 2)
        self.s.hold_line = lambda _verb: ('combat', 'Wait for combat')
        quest = quests.get(44)
        self.s.follow_way(quest, self.s.room)
        self.assertIsNotNone(self.s.way)
        self.s.way.cancel()
        self.s.char.set_skill(progression.SHOOTING, 3)
        self.s.hold_line = lambda _verb: None
        self.s.take_way(quest, self.s.room, frozenset())
        self.assertEqual(self.home(), before)
        self.assertEqual(self.s.loc.id, 41)
        self.assertIsNone(self.s.way)

    async def test_reconnect_before_loading_keeps_the_new_city_home(self):
        self.follow(37, 273)
        expected = (187, *world.cell_of(187))
        saved = self.store.character(self.s.char_id)
        self.assertEqual(travel.home(saved, (0, 0, 0)), expected)
        pending = self.s.restore(saved)
        self.s.enter_location(global_entry=pending)
        self.s.cmd_lenter({'accept': 1})
        self.s.go_home()
        self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), expected)

    async def test_legacy_nubian_home_repaired_on_death_for_all_payment_methods(self):
        for res_type in (0, 1, 2):
            with self.subTest(res_type=res_type):
                self.store.set_home(self.s.char_id, 181, *world.cell_of(181))
                self.store.finish_quest(0, self.s.char_id, 43)
                self.s.char.set_skill(progression.SHOOTING, 8)
                self.s.char.gold = 100
                self.s.combat.dead = True
                self.s.combat.resurrect({'res_type': res_type})
                target = (41, *world.cell_of(41))
                self.assertEqual(self.home(), target)
                self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), target)
                self.s.cmd_lenter({'accept': 1})

    async def test_legacy_home_repair_preserves_newbies_returns_and_manual_city_homes(self):
        start = (181, *world.cell_of(181))
        for level, receipts, registered, expected in (
            (8, (), start, start),
            (2, (43,), start, start),
            (8, (43, 44), start, start),
            (8, (43,), (49, *world.cell_of(49)), (49, *world.cell_of(49))),
            (8, (43, 273), start, (187, *world.cell_of(187))),
        ):
            with self.subTest(level=level, receipts=receipts, registered=registered):
                self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (self.s.char_id,))
                self.store.set_home(self.s.char_id, *registered)
                for qtype in receipts:
                    self.store.finish_quest(0, self.s.char_id, qtype)
                self.s.char.set_skill(progression.SHOOTING, level)
                travel.repair_nubian_home(self.store, self.s.char_id, start, level)
                self.assertEqual(self.home(), expected)

    async def test_legacy_home_repair_on_restore_and_home_command(self):
        start = (183, *world.cell_of(183))
        target = (41, *world.cell_of(41))
        self.store.finish_quest(0, self.s.char_id, 43)
        for reconnect in (False, True):
            with self.subTest(reconnect=reconnect):
                self.store.set_home(self.s.char_id, *start)
                if reconnect:
                    self.s.restore(self.store.character(self.s.char_id))
                else:
                    self.s.go_home()
                    self.assertEqual((self.s.loc.id, self.s.gx, self.s.gy), target)
                    self.s.cmd_lenter({'accept': 1})
                self.assertEqual(self.home(), target)

    async def test_legacy_home_repair_failure_preserves_previous_home(self):
        start = (181, *world.cell_of(181))
        self.store.set_home(self.s.char_id, *start)
        self.store.finish_quest(0, self.s.char_id, 43)
        write = self.store.set_home
        def fail(*args):
            write(*args)
            raise RuntimeError('injected legacy home failure')
        with patch.object(self.store, 'set_home', side_effect=fail):
            with self.assertRaisesRegex(RuntimeError, 'legacy home failure'):
                travel.repair_nubian_home(self.store, self.s.char_id, start, 8)
        self.assertEqual(self.home(), start)


if __name__ == '__main__':
    run_cases(CampMapEntry, GlobalEntrySessionTests)
