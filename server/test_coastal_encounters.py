"""Coastal map cells never add an interception over their native inhabitants."""
import json
import logging
from collections import Counter
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

logging.disable(logging.CRITICAL)
import accounts
import boundary_world as bw
import caravans
import coasts
import encounters
import rooms
import world
from test_boundary_encounters import Walker
from test_caravans import Session
from testkit import run_cases

COAST = (6139, 1982)  # Before the fix: six native crocodiles plus six pirates.


class CoastalEncounters(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Audit the installed production map even when other suites disable it.
        self.doc = json.loads((Path(__file__).resolve().parents[1] /
                               'data/boundary_world.json').read_text(encoding='utf-8'))
        self.enterContext(patch.object(bw, 'manifest', return_value=self.doc))
        self.clear_caches()
        self.addCleanup(self.clear_caches)

    @staticmethod
    def clear_caches():
        for func in (bw.by_id, bw.blocked_cells, bw.regions):
            func.cache_clear()

    def test_all_installed_coasts_reject_random_and_mandatory_interception(self):
        count = 0
        for key, record in self.doc['cells'].items():
            if not (record.get('crocodile') or record['template'] in coasts.coastal_templates()):
                continue
            cell = tuple(map(int, key.split(',')))
            with self.subTest(cell=cell):
                self.assertTrue(coasts.is_coastal_cell(*cell))
                self.assertIsNone(encounters.patrol_at(*cell))
                self.assertIsNone(encounters.band_at(*cell))
            count += 1
        self.assertGreater(count, 0)

    def test_native_templates_and_projected_template_without_profile_are_coasts(self):
        with patch.object(bw, 'cell_row', return_value=None):
            for template in coasts.coastal_templates():
                with patch.object(world, 'location_at', return_value=template):
                    self.assertTrue(coasts.is_coastal_cell(*COAST))
        with patch.object(bw, 'cell_row', return_value={'id':world.pack(*COAST), 'template':18}):
            self.assertTrue(coasts.is_coastal_cell(*COAST))

    def test_all_populated_installed_scenes_reject_additional_random_packs(self):
        for key, record in self.doc['cells'].items():
            if not (record.get('spawns') or record.get('scheduled_spawns')):
                continue
            cell = tuple(map(int, key.split(',')))
            with self.subTest(cell=cell):
                self.assertFalse(encounters.random_cell_open(*cell))
                band = encounters.band_at(*cell)
                if band is not None:
                    # Existing mandatory Magrib patrols reuse the same room.
                    self.assertEqual(band.types, (98,))
                    self.assertIsNotNone(encounters.patrol_at(*cell))

    def test_populated_dongola_scene_cannot_receive_another_camp_pack(self):
        cell = (5912, 1993)
        self.assertTrue(bw.cell_row(*cell)['spawns'])
        self.assertFalse(coasts.is_coastal_cell(*cell))
        self.assertIsNone(encounters.band_at(*cell))
        target = NS(get=Mock(side_effect=AssertionError('must not clone populated scene')))
        manager = encounters.Encounters(target)
        self.assertIsNone(manager.start(Walker(), cell,
                         encounters.Band(98, cell, 14, 16, (402,))))
        target.get.assert_not_called()

    def test_direct_and_stale_queued_starts_cannot_create_rooms_or_spawns(self):
        target = NS(get=Mock(side_effect=AssertionError('must not create a room')))
        manager = encounters.Encounters(target)
        sess = Walker()
        stale = encounters.Band(132, COAST, 16, 18, (765, 766))
        self.assertIsNone(manager.start(sess, COAST, stale))
        # Even a stale mandatory-patrol decision cannot bypass the coast rule.
        self.assertIsNone(manager.start_patrol(sess, COAST, {'id':world.pack(*COAST)}))
        target.get.assert_not_called()
        self.assertFalse(sess.meetings)
        self.assertFalse(manager.met)
        self.assertFalse(manager.today)

    def test_normal_coastal_room_keeps_only_its_six_native_crocodiles(self):
        loc = world.location(world.pack(*COAST))
        room = rooms.Room(loc, rooms.IdAllocator(), world.mob_types())
        self.assertEqual(Counter(n.type_id for n in room.npcs.values()), {2420: 6})
        self.assertFalse(hasattr(room, 'ambush'))

    async def test_crossed_coast_is_skipped_while_nearby_desert_still_rolls(self):
        dry = next((COAST[0]+dx, COAST[1]+dy)
                   for dx in range(-4, 5) for dy in range(-4, 5)
                   if not coasts.is_coastal_cell(COAST[0]+dx, COAST[1]+dy)
                   and encounters.band_at(COAST[0]+dx, COAST[1]+dy) is not None
                   and encounters.patrol_at(COAST[0]+dx, COAST[1]+dy) is None)
        manager = encounters.Encounters(NS())
        sess = Walker()
        self.addCleanup(manager.disarm, sess)
        with patch.object(encounters, 'GRACE', 0), \
             patch.object(encounters, 'CHANCE', 1), \
             patch.object(encounters, 'crossings', return_value=[(.1, COAST), (.2, dry)]), \
             patch.object(encounters.RNG, 'random', return_value=0) as roll:
            manager.arm(sess, 6138.5, 1982.5, 6142.5, 1982.5, 1)
        self.assertEqual(roll.call_count, 1)
        self.assertNotIn(COAST, manager.rolled[sess])
        self.assertIn(dry, manager.rolled[sess])
        self.assertIn(sess, manager.armed)

    async def test_coastal_caravan_mark_cannot_roll_or_create_encounter(self):
        store = accounts.Store(':memory:')
        self.addCleanup(store.close)
        target = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(target, store, marks={'6139,1982':'special_18'})
        sess = Session(manager, COAST)
        sess.leg = (0, 6138.5, 1982.5, 1, 0)
        with patch.object(caravans.encounters, 'crossings', return_value=[(.1, COAST)]), \
             patch.object(manager.rng, 'random') as roll:
            manager.arm(sess, 6138.5, 1982.5, 6140.5, 1982.5, 1)
            self.assertIsNone(manager.start(sess, COAST))
        roll.assert_not_called()
        self.assertFalse(manager.armed)
        self.assertFalse(target.rooms)
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM caravan_encounters').fetchone()[0], 0)


if __name__ == '__main__':
    run_cases(CoastalEncounters)
