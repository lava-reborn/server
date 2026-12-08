"""Random camp ambushes contain at most two newly generated fighters."""
import logging
import unittest
from unittest.mock import patch

logging.disable(logging.CRITICAL)
import boundary_world as bw
import encounters
import rooms
import world
from test_boundary_encounters import Walker
from testkit import run_cases


class RandomAmbushSize(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(bw, 'manifest', return_value={}))
        self.clear_caches()
        self.addCleanup(self.clear_caches)
        self.cell = (6001, 1707)
        self.loc = world.location(world.pack(*self.cell))

    @staticmethod
    def clear_caches():
        for func in (bw.by_id, bw.blocked_cells, bw.regions):
            func.cache_clear()

    def test_every_city_band_caps_templates_with_three_six_or_twelve_nests(self):
        cells = [c for c in range(1000, 7000) if c not in self.loc.obstacles][:12]
        entry = next(c for c in self.loc.entries if c not in self.loc.obstacles)
        for band, _reach in encounters.bands():
            for count in (1, 2, 3, 6, 12):
                with self.subTest(camp=band.camp, nests=count):
                    manager = encounters.Encounters(rooms.Rooms(world.mob_types()))
                    with patch.object(encounters, 'nests', return_value=cells[:count]), \
                         patch.object(encounters, 'arrival_cell', return_value=entry):
                        room = manager.start(Walker(), self.cell, band)
                    self.assertIsNotNone(room)
                    self.assertEqual(len(room.npcs), min(count, 2))
                    self.assertTrue(all(n.type_id in band.types for n in room.npcs.values()))
                    self.assertEqual([n.cell for n in room.npcs.values()], cells[:min(count, 2)])

    def test_native_desert_template_still_creates_a_real_two_mob_ambush(self):
        band = next(b for b, _reach in encounters.bands() if b.camp == 85)
        manager = encounters.Encounters(rooms.Rooms(world.mob_types()))
        sess = Walker()
        room = manager.start(sess, self.cell, band)
        self.assertIsNotNone(room)
        self.assertEqual(len(room.npcs), 2)
        self.assertEqual(room.ambush, band.camp)
        self.assertEqual(len(sess.meetings), 1)


if __name__ == '__main__':
    run_cases(RandomAmbushSize)
