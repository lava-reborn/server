"""Corpse loot uses native cigarette packs, not the legacy placeholder."""
import logging
import random
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

logging.disable(logging.CRITICAL)
import combat
import items
import mobs
import names
from test_ground_transfer_atomic import GroundTransfers as Fixture
from testkit import run_cases


class CigarettePackLoot(unittest.TestCase):
    setUp = Fixture.setUp
    make_room_combat = Fixture.make_room_combat

    def test_native_pack_identity_and_real_fallback_corpse(self):
        self.assertEqual(mobs.FALLBACK_LOOT, 6930)
        self.assertEqual(names.text(items.STRING_ID_OFFSET + 6930), 'Пачка сигарет')
        self.assertEqual((items.params_of(6930)['weight'], items.params_of(6930)['cost']), (40, 420))
        st = next(mobs.stats(t) for t in items.world.mob_types()
                  if mobs.stats(t).role == 'animal' and not mobs.animal_parts(mobs.stats(t)))
        self.assertEqual(mobs.carried(st, random.Random(1)), [(6930, 1)])
        mob = NS(type_id=st.type_id, stats=st, quest_wants=())
        with patch.object(combat.transmutation, 'guard_loot', return_value=[]):
            rows = self.rc.drop_loot(mob)
        self.assertNotIn(41, [r['type_id'] for r in rows])
        self.assertTrue(any(r['type_id'] == 6930 for r in rows))

    def test_two_pack_sources_form_one_stack_without_losing_quantity(self):
        with patch.object(mobs, 'carried', return_value=[(6930, 2)]), \
             patch.object(mobs, 'roll_table', return_value=[(6930, 3)]):
            drops = mobs.loot_for(mobs.stats(411), random.Random(2))
        self.assertEqual([(t, n) for t, n in drops if t == 6930], [(6930, 5)])
        self.assertNotIn(41, [t for t, n in drops])

    def test_objects_have_no_fallback_but_keep_native_ammunition(self):
        empty = NS(role='object', name='empty_box', weapon_type_id=None, ranged=False)
        self.assertEqual(mobs.carried(empty, random.Random(3)), [])
        ammo = NS(role='object', name='ammo_box', weapon_type_id=None, ranged=False)
        self.assertEqual(mobs.carried(ammo, random.Random(3)),
                         [(6104, 20)])  # Native 9 mm ST ammunition, not fallback junk.

    def test_explicit_object_pack_is_not_filtered_as_placeholder(self):
        mob = NS(type_id=41, stats=mobs.stats(41), quest_wants=())
        self.assertEqual(mob.stats.role, 'object')
        with patch.object(mobs, 'loot_for', return_value=[(6930, 2)]), \
             patch.object(combat.transmutation, 'guard_loot', return_value=[]):
            rows = self.rc.drop_loot(mob)
        self.assertEqual([(r['type_id'], r['count']) for r in rows], [(6930, 2)])


if __name__ == '__main__':
    run_cases(CigarettePackLoot)
