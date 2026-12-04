"""Applied blueprints survive death; ordinary loot and unused sheets retain rules."""
import copy
import unittest
from unittest.mock import patch

import combat
import craft
import inventory
import items
from testkit import run_cases


class BlueprintDeathProtection(unittest.TestCase):
    def row(self, type_id, slot, serial, broken=False):
        row = dict(inventory.new_fields(type_id), type_id=type_id,
                   slot=slot, uniq=serial, char_id=1)
        if broken:
            row['brk'] = 0
        return row

    def test_every_catalogue_modification_and_recipe_result_survives_forced_death(self):
        expected = {t for t, (root, _name) in items.catalogue().items()
                    if root == items.FIRE_ARM and craft.mod_of(t)}
        expected.update(craft.blueprint_result_types())
        self.assertGreater(len(expected), 600)
        self.assertTrue(any(items.root_of(t) == items.COLD_ARM for t in expected))
        for type_id in expected:
            if items.root_of(type_id) not in (items.FIRE_ARM, items.COLD_ARM):
                continue
            for broken in (False, True):
                with self.subTest(type_id=type_id, broken=broken):
                    rows = [self.row(type_id, slot, serial, broken) for serial, slot in enumerate(
                        (inventory.PRIMARY, inventory.SECONDARY, inventory.BAG, inventory.BANK), 1)]
                    before = copy.deepcopy(rows)
                    self.assertTrue(craft.modified_weapon(type_id))
                    self.assertFalse(combat.drops_on_death(type_id))
                    with patch.object(combat, 'roll', return_value=True):
                        self.assertEqual(combat.death_losses(rows), [])
                    self.assertEqual(rows, before)

    def test_ordinary_weapon_loot_and_unused_blueprint_still_follow_their_rules(self):
        plain, modified, sheet, sand = 25566, 25572, 2420, 2258
        rows = [self.row(t, inventory.BAG, i) for i,t in enumerate(
            (plain, modified, sheet, sand), 1)]
        self.assertFalse(craft.modified_weapon(plain))
        self.assertFalse(craft.modified_weapon(sheet))
        self.assertTrue(combat.drops_on_death(plain))
        self.assertTrue(combat.drops_on_death(sheet))
        with patch.object(combat, 'roll', return_value=True):
            self.assertEqual([(r['uniq'],n) for r,n in combat.death_losses(rows)], [(1,1),(3,1),(4,1)])
        self.assertTrue(items.params_of(modified).get('cost', 0) > 0)
        self.assertFalse(items.params_of(modified).get('quest'))


if __name__ == '__main__':
    run_cases(BlueprintDeathProtection)
