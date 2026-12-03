"""Native marked desert geometry and bounded failure cases for caravans."""
from copy import deepcopy
import random
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import caravan_placement as placement
import mobs
import progression
import travel
import world


# Actual saved markers: one of each approved kind, covering desert1..4.
MARKED_SCENES = (
    ((6001,1707), 1949, (1930,1931)),
    ((5903,1830), 1950, (1935,1936,1938)),
    ((5887,1975), 1951, (1940,1941,1943)),
    ((6146,1953), 1952, (1945,1946,1947,1948)),
)


def scene(width=64, height=128, obstacles=()):
    exits = {}
    for y in range(height):
        exits[y*width] = travel.W
        exits[y*width+width-1] = travel.E
    for x in range(width):
        exits[x] = travel.N
        exits[(height-1)*width+x] = travel.S
    entries = [height//2*width+1, height//2*width+width-2,
               width+width//2, (height-2)*width+width//2]
    return NS(width=width,height=height,obstacles=set(obstacles),entries=entries), exits


class CaravanPlacement(unittest.TestCase):
    def assert_valid(self, loc, result, requested, side, exits, occupied=(), ranges=None):
        self.assertIsNotNone(result)
        self.assertEqual(result.side, side)
        self.assertNotIn(result.entry, loc.obstacles)
        self.assertNotIn(result.entry, occupied)
        self.assertEqual(len(result.groups), len(requested))
        spawns = result.spawns
        cells = [cell for cell, kind in spawns]
        self.assertEqual(len(cells), len(set(cells)))
        self.assertNotIn(result.entry, cells)
        self.assertEqual([group.camel[1] for group in result.groups], [camel for camel, guards in requested])
        for group, (camel, guards) in zip(result.groups, requested):
            self.assertEqual([kind for cell, kind in group.guards], list(guards))
            for cell, kind in group.guards:
                self.assertLessEqual(mobs.hex_distance(cell, group.camel[0], loc.width), placement.GUARD_RADIUS)
        for cell, kind in spawns:
            self.assertTrue(0 <= cell < loc.width*loc.height)
            self.assertNotIn(cell, loc.obstacles)
            self.assertNotIn(cell, occupied)
            self.assertNotIn(cell, exits)
            self.assertGreater(mobs.hex_distance(cell, result.entry, loc.width),
                max(placement.ENTRY_CLEARANCE, (ranges or {}).get(kind, 0) + 1))
        for index, cell in enumerate(cells):
            for other in cells[index+1:]:
                self.assertGreaterEqual(mobs.hex_distance(cell, other, loc.width), placement.ACTOR_SPACING)
        if len(result.groups) == 2:
            self.assertGreaterEqual(mobs.hex_distance(result.groups[0].camel[0],
                result.groups[1].camel[0],loc.width), placement.GROUP_SPACING)
        # Independent native pathfinder: no island hidden behind a blocked wall.
        target = result.groups[-1].camel[0]
        self.assertIsNotNone(mobs.find_path(loc, result.entry, lambda cell: cell == target,
                                          blocked=occupied, limit=loc.width*loc.height))

    def test_one_and_two_camel_groups_on_all_four_marked_native_scenes(self):
        for coordinate, camel, guards in MARKED_SCENES:
            loc = world.location(world.pack(*coordinate))
            before = (set(loc.obstacles), list(loc.entries), list(loc.spawns))
            exits = travel.exit_sides(loc)
            self.assertEqual((loc.width,loc.height), (64,128))
            ranges = {kind:mobs.stats(kind).range for kind in (camel,*guards)}
            for side in travel.SIDES:
                for count in (1,2):
                    with self.subTest(cell=coordinate,side=side,camels=count):
                        requested = [(camel,guards)]*count
                        result = placement.plan(loc, requested, side, ranges=ranges, rng=random.Random(310+count))
                        self.assert_valid(loc,result,requested,side,exits,ranges=ranges)
            self.assertEqual((set(loc.obstacles),list(loc.entries),list(loc.spawns)), before)

    def test_second_player_uses_same_spawns_and_another_free_entry(self):
        coordinate, camel, guards = MARKED_SCENES[3]
        loc = world.location(world.pack(*coordinate))
        ranges = {kind:mobs.stats(kind).range for kind in (camel,*guards)}
        result = placement.plan(loc, [(camel,guards)]*2, travel.W,
                                ranges=ranges,rng=random.Random(42))
        self.assertIsNotNone(result)
        before = result.spawns
        occupied = {result.entry,*[cell for cell,kind in result.spawns]}
        second = placement.free_entry(loc,travel.W,result.spawns,occupied=occupied,ranges=ranges)
        self.assertIsNotNone(second)
        self.assertNotIn(second, occupied)
        self.assertEqual(result.spawns,before)
        self.assertTrue(all(mobs.hex_distance(second,cell,loc.width) > max(25,ranges[kind]+1)
                            for cell,kind in result.spawns))

    def test_occupied_hexes_and_supplied_weapon_ranges_are_respected(self):
        loc, exits = scene()
        occupied = {y*loc.width+x for y in range(55,70) for x in range(25,40)}
        groups = [(1949,(1930,1931))]*2
        ranges = {1930:40,1931:35}
        result = placement.plan(loc,groups,travel.W,occupied=occupied,ranges=ranges,
                                rng=random.Random(2),exits=exits)
        self.assert_valid(loc,result,groups,travel.W,exits,occupied,ranges)

    def test_disconnected_far_component_is_never_used_for_western_entry(self):
        loc, exits = scene(obstacles={y*64+32 for y in range(128)})
        groups = [(1949,(1930,1931))]*2
        result = placement.plan(loc,groups,travel.W,rng=random.Random(1),exits=exits)
        self.assert_valid(loc,result,groups,travel.W,exits)
        self.assertTrue(all(cell%64 < 32 for cell,kind in result.spawns))

    def test_small_blocked_and_one_hex_corridor_refuse_whole_caravan(self):
        small, small_exits = scene(8,8)
        blocked, blocked_exits = scene(32,64,range(32*64))
        corridor, corridor_exits = scene(10,80,{y*10+x for y in range(80) for x in range(10) if x != 4})
        corridor.entries = [4,794]
        corridor_exits = {4:travel.N,794:travel.S}
        for loc, exits, side in ((small,small_exits,travel.W),(blocked,blocked_exits,travel.W),
                                 (corridor,corridor_exits,travel.N)):
            for count in (1,2):
                with self.subTest(size=(loc.width,loc.height),side=side,groups=count):
                    self.assertIsNone(placement.plan(loc,[(1949,(1930,1931))]*count,side,
                        rng=random.Random(3),exits=exits))

    def test_closed_crossed_side_has_no_unrelated_entry_fallback(self):
        loc, exits = scene()
        east = {cell:side for cell,side in exits.items() if side == travel.E}
        self.assertIsNone(placement.plan(loc,[(1949,(1930,1931))],travel.W,
                                        rng=random.Random(4),exits=east))

    def test_all_occupied_entries_refuse_join_without_spawning(self):
        loc, exits = scene()
        result = placement.plan(loc,[(1949,(1930,1931))],travel.W,
                                rng=random.Random(5),exits=exits)
        occupied = {y*64+x for y in range(128) for x in range(5)}
        self.assertIsNone(placement.free_entry(loc,travel.W,result.spawns,
                                             occupied=occupied,exits=exits))

    def test_preselected_roster_is_immutable_and_seed_reproducible(self):
        loc, exits = scene()
        groups = [(1949,[1930,1931]),(1949,[1930,1931])]
        before = deepcopy(groups)
        first = placement.plan(loc,groups,travel.S,rng=random.Random(64),exits=exits)
        second = placement.plan(loc,groups,travel.S,rng=random.Random(64),exits=exits)
        self.assertEqual(first,second)
        self.assertEqual(groups,before)

    def test_more_than_two_camels_and_more_than_one_chief_are_rejected(self):
        loc, exits = scene()
        for groups in ([],[(1949,(1930,))]*3,[(0,(1930,))],[(1949,())],
                       [(1949,(1950,))],[(1949,(True,))],
                       [(1949,(1930,1929)),(1949,(1931,1929))],
                       [(1949,(1929,1934))]):
            with self.subTest(groups=groups):
                with self.assertRaises(ValueError):
                    placement.plan(loc,groups,travel.W,exits=exits)

    def test_one_chief_for_one_or_two_groups_is_preserved(self):
        for coordinate, camel, guards in MARKED_SCENES:
            loc = world.location(world.pack(*coordinate))
            chief = {1949:1929,1950:1934,1951:1939,1952:1944}[camel]
            for count in (1,2):
                groups = [(camel,(*guards,chief))] + [(camel,guards)]*(count-1)
                ranges = {kind:mobs.stats(kind).range for c, kinds in groups for kind in (c,*kinds)}
                result = placement.plan(loc,groups,travel.W,rng=random.Random(310),ranges=ranges)
                self.assert_valid(loc,result,groups,travel.W,travel.exit_sides(loc),ranges=ranges)
                self.assertEqual(sum(kind in placement.BASHI_TYPES for cell,kind in result.spawns),1)

    def test_invalid_firing_ranges_and_occupied_cells_fail_before_placement(self):
        loc, exits = scene()
        for ranges in ({1930:float('inf')},{1930:float('nan')},{1930:-1},{1930:True}):
            with self.assertRaises(ValueError):
                placement.plan(loc,[(1949,(1930,))],travel.W,ranges=ranges,exits=exits)
        with self.assertRaises(ValueError):
            placement.plan(loc,[(1949,(1930,))],travel.W,occupied=(-1,),exits=exits)


    def test_one_immutable_layout_serves_plan_landmark_and_live_entry(self):
        loc, exits = scene()
        groups = [(1949, (1930, 1931))] * 2
        occupied = {64 * 64 + 20}
        with patch.object(travel, 'exit_sides', return_value=exits), \
                patch.object(placement, '_terrain', wraps=placement._terrain) as builds:
            layout = placement.prepare(loc, occupied=occupied)
            result = placement.plan(loc, groups, travel.W, occupied=occupied,
                                    rng=random.Random(23), layout=layout)
            self.assertIsNotNone(result)
            site = placement.landmark_cell(loc, result.spawns, occupied=occupied,
                                          rng=random.Random(23), layout=layout)
            self.assertIsNotNone(site)
            entry = placement.free_entry(loc, travel.W, result.spawns,
                occupied=occupied | {cell for cell, _ in result.spawns}, layout=layout)
            self.assertIsNotNone(entry)
            self.assertEqual(builds.call_count, 1)
        with self.assertRaises(TypeError):
            layout.labels[result.entry] = -1
        self.assertIsInstance(layout.free, frozenset)
        self.assertTrue(all(isinstance(component, frozenset) for component in layout.components))
        self.assertNotIn(site, {cell for cell, _ in result.spawns})

    def test_prepared_layout_rebuilds_for_live_occupancy_obstacles_entries_and_passages(self):
        for change in ('occupied', 'obstacles', 'entries', 'passages'):
            with self.subTest(change=change):
                loc, exits = scene()
                layout = placement.prepare(loc, exits=exits)
                occupied = set()
                if change == 'occupied':
                    occupied = {y * loc.width + x for y in range(loc.height) for x in range(5)}
                elif change == 'obstacles':
                    loc.obstacles.update(y * loc.width + 32 for y in range(loc.height))
                elif change == 'entries':
                    loc.entries = list(reversed(loc.entries))
                else:
                    exits = {cell: side for cell, side in exits.items() if side == travel.E}
                groups = [(1949, (1930, 1931))] * 2
                fresh = placement.plan(loc, groups, travel.W, occupied=occupied,
                                       exits=exits, rng=random.Random(23))
                with patch.object(placement, '_terrain', wraps=placement._terrain) as builds:
                    actual = placement.plan(loc, groups, travel.W, occupied=occupied,
                        exits=exits, rng=random.Random(23), layout=layout)
                self.assertEqual(actual, fresh)
                self.assertEqual(builds.call_count, 1)

if __name__ == '__main__':
    from testkit import run_cases
    run_cases(CaravanPlacement)
