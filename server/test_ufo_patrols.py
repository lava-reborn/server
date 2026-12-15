"""Guaranteed shared Magrib patrols and the native UFO's reachable quarters."""
import json
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import boundary_world as bw
import encounters as e
import rooms
import travel
import ufo_patrols as ufo
import world
from testkit import run_cases


class Loop:
    def __init__(self): self.now=0.; self.handles=[]
    def time(self): return self.now
    def call_later(self, delay, callback, *args):
        h=NS(when=self.now+delay, callback=callback, args=args, cancelled=False)
        h.cancel=lambda:setattr(h,'cancelled',True)
        self.handles.append(h)
        return h
    def fire(self, h):
        self.now=max(self.now,h.when)
        h.callback(*h.args)


class Walker:
    def __init__(self, x=5990.5,y=1749.5):
        self.char_id=77; self.closed=False; self.on_map=True; self.loc=None
        self.gx=x; self.gy=y; self.position=(x,y)
        self.leg=(0.,x,y,0.,1.); self.arrival=object()
        self.nick='magrib-patrol'; self.meetings=[]
    def skill_level(self): return 100
    def transport_now(self): return 7
    def current_pos(self): return self.position
    def meet(self, loc, pos, gx, gy):
        self.loc=NS(id=loc); self.on_map=False; self.gx=gx; self.gy=gy
        self.meetings.append((loc,pos,gx,gy))


class GuaranteedPatrols(unittest.TestCase):
    def setUp(self):
        geometry = patch.object(e.patrol_geometry, 'arrival',
            side_effect=lambda loc, side, guards, preferred=None, **kw: preferred)
        geometry.start(); self.addCleanup(geometry.stop)
        self.loop=Loop(); self.manager=e.Encounters(NS())
        self.s=Walker(); self.cell=(5990,1750)
        self.record={'id':world.pack(*self.cell),'spawns':[(1300,98)]}
        self.band=e.Band(self.record['id'],self.cell,19,19,(98,))
        self.patches=[patch.object(e.asyncio,'get_running_loop',return_value=self.loop),
            patch.object(e,'patrol_at',side_effect=lambda x,y:self.record if y>=1750 else None),
            patch.object(e,'band_at',return_value=self.band),
            patch.object(e.transport,'get',return_value={'aggro_mod':0})]
        for p in self.patches:p.start()
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
    def arm(self, endpoint=(5990.5,1751.5)):
        self.manager.arm(self.s,*self.s.position,*endpoint,1)
        return self.loop.handles[-1]
    def test_vehicle_grace_cooldown_quota_and_chance_zero_do_not_skip_live_patrol(self):
        self.manager.rest_until[self.s.char_id]=float('inf')
        self.manager.today[self.s.char_id]=(e.day(),e.PER_DAY)
        with patch.object(e,'CHANCE',0),patch.object(e.RNG,'random') as roll:
            h=self.arm();self.s.position=(5990.5,1750.2)
            with patch.object(self.manager,'start',return_value=object()) as start:
                self.loop.fire(h)
            self.assertEqual(start.call_count,1)
            roll.assert_not_called()
            self.assertNotIn(self.s,self.manager.armed)
    def test_cleared_patrol_does_not_mask_next_crossed_cell(self):
        h=self.arm((5990.5,1752.5))
        self.s.position=(5990.5,1750.2)
        calls=[]
        with patch.object(self.manager,'start',side_effect=lambda s,c,b,l:calls.append(c)):
            self.loop.fire(h)
            self.s.position=(5990.5,1751.2)
            self.loop.fire(self.loop.handles[-1])
        self.assertEqual(calls,[(5990,1750),(5990,1751)])
    def test_endpoint_after_arrival_callback_still_intercepts_exact_cell(self):
        end=(5990.5,1750.)
        h=self.arm(end)
        self.s.position=end;self.s.leg=None;self.s.arrival=None
        with patch.object(self.manager,'start',return_value=object()) as start:
            self.loop.fire(h)
        self.assertEqual(start.call_args.args[1],(5990,1750))
    def test_reroute_stale_callback_cannot_erase_or_trigger_new_queue(self):
        old=self.arm()
        self.s.leg=(0.,5990.5,1749.5,0.,2.)
        self.arm()
        pending=self.manager.pending[self.s]
        with patch.object(self.manager,'start') as start:self.loop.fire(old)
        start.assert_not_called()
        self.assertIs(self.manager.pending[self.s],pending)
        self.assertIn(self.s,self.manager.armed)
    def test_delayed_callback_cannot_pull_player_back_from_another_cell(self):
        old=self.arm((5990.5,1750.5))
        self.s.position=(5990.5,1751.01)
        with patch.object(self.manager,'start') as start:self.loop.fire(old)
        start.assert_not_called()
    def test_forced_patrol_reuses_shared_room_and_keeps_native_quota(self):
        loc=NS(id=self.record['id'],obstacles=set())
        room=NS(loc=loc,npcs={100:rooms.NPC(1300,98,world.MOB)},combat=None,players={})
        self.manager.rooms=NS(get=lambda k:room,rooms={loc.id:room})
        with patch.object(world,'location',return_value=loc),patch.object(e,'arrival_cell',return_value=None), \
             patch.object(travel,'arrival_cell',return_value=20):
            self.assertIs(self.manager.start_patrol(self.s,self.cell,self.record),room)
        self.assertEqual(len(room.npcs),1)
        self.assertFalse(self.manager.today)
        self.s.on_map=True;self.manager.left(self.s)
        self.assertEqual(len(room.npcs),1)
    def test_dead_patrol_does_not_create_new_pack_or_receive_a_new_respawn(self):
        loc=NS(id=self.record['id'],obstacles=set())
        mob=NS(type_id=98,alive=False,cell=1300,respawn=object())
        room=NS(npcs={100:rooms.NPC(1300,98,world.MOB)},combat=NS(mobs={100:mob}))
        self.manager.rooms=NS(get=lambda k:room)
        timer=mob.respawn
        with patch.object(world,'location',return_value=loc):
            self.assertIsNone(self.manager.start_patrol(self.s,self.cell,self.record))
        self.assertIs(mob.respawn,timer)
        self.assertFalse(self.s.meetings)
    def test_short_reroute_inside_patrol_cell_still_intercepts(self):
        self.s.position=(5990.2,1750.2)
        h=self.arm((5990.3,1750.3))
        with patch.object(self.manager,'start',return_value=object()) as start:
            self.loop.fire(h)
        self.assertEqual(start.call_args.args[1],(5990,1750))

    def test_closed_and_eden_sessions_are_never_pulled_into_patrols(self):
        for change in ({'closed':True},{'eden_sentence':object()}):
            for k,v in change.items():setattr(self.s,k,v)
            self.manager.arm(self.s,*self.s.position,5990.5,1751.5,1)
            self.assertNotIn(self.s,self.manager.armed)
            for k in change:setattr(self.s,k,False)


class NativeUfoPatrols(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        manifest=Path(world.__file__).resolve().parents[1]/'data'/'boundary_world.json'
        cls.doc=json.loads(manifest.read_text(encoding='utf-8'))
        # The route search reads this repeatedly. Do not retain a mock call per edge.
        cls.patcher=patch.object(bw,'manifest',new=lambda: cls.doc)
        cls.patcher.start();cls.clear()
    @staticmethod
    def clear():
        world._CACHE.clear()
        for f in (bw.by_id,bw.blocked_cells,bw.regions):f.cache_clear()
    @classmethod
    def tearDownClass(cls):
        cls.patcher.stop();cls.clear()
    def test_radius_ten_is_centered_on_actual_ufo_not_an_old_coordinate(self):
        self.assertEqual(world.cell_of(ufo.SITE),(6102,1848))
        with patch.object(world,'passable',return_value=True), \
             patch.object(world,'location_at',side_effect=lambda x,y:world.pack(x,y)):
            self.assertTrue(ufo.covers(6112,1848))
            self.assertTrue(ufo.covers(6108,1856))
            self.assertFalse(ufo.covers(6112,1849))
            self.assertFalse(ufo.covers(6113,1848))
    def test_ufo_has_four_spaced_reachable_guards_and_preserves_quest_crate(self):
        loc=world.location(ufo.SITE)
        guards=[c for c,t in loc.spawns if t==98]
        self.assertEqual(len(guards),4)
        self.assertEqual(len(set(guards)),4)
        self.assertTrue(all(c not in loc.obstacles and c not in loc.entries for c in guards))
        quarters={(c%loc.width >= loc.width/2,c//loc.width >= loc.height/2) for c in guards}
        self.assertEqual(len(quarters),4)
        self.assertIn((4377,6521),loc.spawns)
        room=rooms.Room(loc,rooms.IdAllocator(),world.mob_types())
        self.assertEqual(sum(n.type_id==98 for n in room.npcs.values()),4)
    def test_all_passable_radius_cells_and_existing_marks_have_shared_patrols(self):
        center=world.cell_of(ufo.SITE);count=0
        for x in range(center[0]-10,center[0]+11):
            for y in range(center[1]-10,center[1]+11):
                if not ufo.covers(x,y):continue
                loc=world.location(world.location_at(x,y))
                self.assertTrue(any(t==98 for c,t in loc.spawns),(x,y))
                self.assertEqual(e.band_at(x,y).types,(98,))
                count+=1
        self.assertGreater(count,200)
        marks=0
        for key,row in self.doc['cells'].items():
            if not any(t==98 for c,t in row['spawns']):continue
            cell=tuple(map(int,key.split(',')))
            if world.passable(*cell):
                self.assertIsNotNone(e.patrol_at(*cell),key);marks+=1
        self.assertGreater(marks,3000)
    def test_no_unguarded_walk_to_abu_hamed_from_halfa_or_dongola(self):
        # Search backwards from Abu-Hamed. Crossing a face requires reciprocal
        # exits. A diagonal must have both face paths, as in bw.clip_walk.
        target = world.cell_of(126)
        sources = {world.cell_of(41), world.cell_of(49)}
        self.assertEqual(len(sources | {target}), 3)

        @lru_cache(maxsize=None)
        def open_cell(cell):
            return world.passable(*cell)

        @lru_cache(maxsize=None)
        def guarded(cell):
            return e.patrol_at(*cell) is not None

        for cell in sources | {target}:
            self.assertTrue(open_cell(cell) and not guarded(cell), cell)
        reached = {target}
        pending = [target]
        while pending:
            here = x, y = pending.pop()
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    dest = x + dx, y + dy
                    if dest in reached or not open_cell(dest) or guarded(dest):
                        continue
                    if dx and dy:
                        if not all(open_cell(mid) and bw.crossing(here, mid) and bw.crossing(mid, dest)
                                   for mid in ((x + dx, y), (x, y + dy))):
                            continue
                    elif not bw.crossing(here, dest):
                        continue
                    self.assertNotIn(dest, sources, 'Unguarded route to Abu-Hamed')
                    reached.add(dest)
                    pending.append(dest)
        self.assertGreater(len(reached), 1)

    def test_nearby_protected_scene_is_not_populated_by_radius_rule(self):
        with patch.object(world,'location_at',return_value=999):
            self.assertFalse(ufo.covers(6103,1848))


if __name__=='__main__':run_cases(GuaranteedPatrols,NativeUfoPatrols)
