"""Finite synthetic rock scenes and one instance of each native patrol shape."""
from types import SimpleNamespace as NS
from pathlib import Path
from unittest.mock import patch
import json
import unittest

import boundary_world
import movement
import patrol_geometry as pg
import progression
import travel
import world


def scene():
    width, height = 17, 15
    # A rock ring encloses a walkable pocket; the east half remains reachable.
    pocket = 7 * width + 7
    ring = set(progression.hex_neighbours(pocket, width, height))
    return NS(width=width, height=height, obstacles=ring, entries=[width+2],
              spawns=[(pocket,98),(8*width+11,98),(5*width+12,6521)]), pocket


class PatrolGeometry(unittest.TestCase):
    def test_isolated_pocket_and_obstacle_are_relocated_without_losing_other_npcs(self):
        loc,pocket=scene()
        loc.spawns.insert(1,(min(loc.obstacles),98))
        original=list(loc.spawns)
        with patch.object(travel,'exit_sides',return_value={7*loc.width:travel.W}):
            pg.place(loc,98)
            geometry=pg.area(loc)
        guards=[c for c,t in loc.spawns if t==98]
        self.assertEqual(len(guards),3)
        self.assertEqual(len(set(guards)),3)
        self.assertNotIn(pocket,guards)
        self.assertTrue(all(c in geometry.open_cells for c in guards))
        self.assertEqual([x for x in loc.spawns if x[1]!=98],[x for x in original if x[1]!=98])
        for c in guards:
            self.assertTrue(all(n not in loc.obstacles for n in progression.hex_neighbours(c,loc.width,loc.height)))

    def test_player_rejects_enclosed_preference_and_keeps_crossed_face(self):
        loc,pocket=scene()
        exits={7*loc.width:travel.W,7*loc.width+16:travel.E}
        with patch.object(travel,'exit_sides',return_value=exits):
            guards=[(8*loc.width+11,98)]
            cell=pg.arrival(loc,travel.W,guards,preferred=pocket)
            self.assertIn(cell,pg.area(loc).open_cells)
            self.assertLessEqual(cell%loc.width,travel.EDGE_BAND)
            self.assertIsNone(pg.arrival(loc,travel.N,guards,preferred=pocket))
            self.assertIsNone(pg.arrival(loc,travel.W,[(pocket,98)]))

    def test_occupied_arrival_and_existing_safe_slots(self):
        loc,_=scene()
        with patch.object(travel,'exit_sides',return_value={7*loc.width:travel.W}):
            pg.place(loc,98)
            before=list(loc.spawns)
            pg.place(loc,98)
            self.assertEqual(loc.spawns,before)
            guards=[x for x in loc.spawns if x[1]==98]
            first=pg.arrival(loc,travel.W,guards)
            second=pg.arrival(loc,travel.W,guards,preferred=first,occupied=[first])
            self.assertIsNotNone(second)
            self.assertNotEqual(first,second)

    def test_loading_occupancy_cannot_push_player_back_into_a_rock_pocket(self):
        loc,pocket=scene()
        motion=movement.Motion(NS(loc=loc))
        with patch.object(travel,'exit_sides',return_value={7*loc.width:travel.W}), \
             patch.object(motion,'occupied',return_value=set()):
            # A fully enclosed component has no route to a legal arrival.
            with self.assertRaises(ValueError):
                motion.free_cell(pocket,allowed=pg.area(loc).open_cells)
            result=motion.free_cell(0,allowed=pg.area(loc).open_cells)
            self.assertIn(result,pg.area(loc).open_cells)

    def test_shapes_are_cached_and_cache_is_bounded(self):
        loc,_=scene()
        with patch.object(travel,'exit_sides',return_value={7*loc.width:travel.W}):
            self.assertIs(pg.area(loc),pg.area(loc))
        self.assertEqual(pg._area.cache_info().maxsize,32)

    def test_representative_native_patrol_resources_have_open_reachable_slots(self):
        records={}
        document=json.loads((Path(__file__).resolve().parents[1]/'data'/'boundary_world.json').read_text(encoding='utf-8'))
        for row in document['cells'].values():
            if any(t==98 for c,t in row['spawns']):
                records.setdefault(world.source_path_for(row['template']),row)
        # At most 24 native resources, never thousands of global instances.
        self.assertLessEqual(len(records),24)
        self.assertGreater(len(records),10)
        for row in records.values():
            native=world.location(row['template'])
            loc=NS(width=native.width,height=native.height,obstacles=native.obstacles,
                   entries=native.entries,spawns=list(row['spawns']))
            with patch.object(travel,'exit_sides',return_value=travel.exit_sides(native)):
                pg.place(loc,98)
                geometry=pg.area(loc)
                self.assertEqual(len(loc.spawns),len(row['spawns']))
                self.assertTrue(all(c in geometry.open_cells for c,t in loc.spawns if t==98))


if __name__=='__main__':unittest.main()
