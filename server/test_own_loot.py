"""Death-bag marks follow the killer's remaining loot, not the victim."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock

import accounts
import combat
import inventory
import items
import trophies
from testkit import run_cases


class OwnLoot(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        self.frames = {1: [], 2: []}
        players = [NS(char_id=cid, writer=NS(is_closing=lambda: False),
                      send=lambda cmd, _frames=frames, **p: _frames.append((cmd, p)))
                   for cid, frames in self.frames.items()]
        self.rc = combat.RoomCombat.__new__(combat.RoomCombat)
        self.rc.room = NS(loc=NS(id=0), players=players, broadcast=Mock())
        self.rc.loot, self.rc.heir = {}, None
        self.rc.store = self.store
        self.rc.arm_bag = Mock()

    def row(self):
        fields = inventory.new_fields(286, 1)
        return self.store.create_item(0, 286, fields.pop('root'), **fields)

    async def test_two_killers_sharing_a_hex_keep_independent_remaining_loot_marks(self):
        a, b = self.row(), self.row()
        self.rc.add_to_bag(10, [a], dropped_by=1)
        self.rc.add_to_bag(10, [b], dropped_by=2)
        bag = self.rc.loot[10]
        saved = self.store.on_ground(0)
        self.assertEqual({r['uniq']: r['dropped_by'] for r in saved}, {a['uniq']: 1, b['uniq']: 2})
        self.assertEqual(len(self.frames[1]), 1)
        self.assertEqual(len(self.frames[2]), 1)
        self.assertEqual(self.frames[1][-1][1]['own_hex'], [10])
        self.rc.mark_bag(bag)
        self.assertEqual(len(self.frames[1]), 1)
        # A foreign player remains able to take these ordinary items.
        self.store.pick_up([a['uniq']], 2, inventory.BAG)
        bag.uniqs.remove(a['uniq'])
        self.rc.mark_bag(bag)
        self.assertEqual(self.frames[1][-1][1]['unown_hex'], [10])
        self.assertEqual(len(self.frames[2]), 1)
        self.assertEqual(self.store.item(a['uniq'])['char_id'], 2)
        self.assertNotIn(a['uniq'], [r['uniq'] for r in self.store.on_ground(0)])
        self.rc.loot = {}
        self.rc.recover_ground(10)
        self.assertFalse(self.rc.loot[10].owns(1))
        self.assertTrue(self.rc.loot[10].owns(2))

    async def test_normal_drop_has_no_death_owner_and_expiry_removes_metadata(self):
        row = self.row()
        self.rc.add_to_bag(11, [row])
        self.assertIsNone(self.store.on_ground(0)[0]['dropped_by'])
        self.assertEqual(self.frames, {1: [], 2: []})
        self.store.sweep_ground([row['uniq']], 0)
        self.assertEqual(self.store.on_ground(0), [])
        self.assertIsNone(self.store.item(row['uniq']))

    async def test_earned_trophy_marks_finisher_and_restores_without_marking_other_players(self):
        victim_item=self.row()
        self.rc.add_to_bag(12,[victim_item],dropped_by=1)
        killer=NS(level=0,store=self.store,sess=NS(char_id=1,nick='Killer',say=Mock()))
        victim=NS(level=0,rc=self.rc,sess=NS(char_id=2,nick='Victim',pos=12))
        row=trophies.drop(killer,victim,0,inventory.BAG)
        self.assertIsNotNone(row)
        self.assertEqual(row['root'],items.TROPHY)
        self.assertEqual(self.frames[1][-1][1]['own_hex'],[12])
        self.rc.loot={};self.rc.recover_ground(12)
        bag=self.rc.loot[12]
        self.assertTrue(bag.owns(1));self.assertFalse(bag.owns(2))
        # The victim's other death loot keeps the killer's mark after the trophy.
        self.store.pick_up([row['uniq']],1,inventory.BAG)
        bag.uniqs.remove(row['uniq']);self.rc.mark_bag(bag)
        self.assertTrue(bag.owns(1));self.assertFalse(bag.owns(2))
        self.assertEqual(self.frames[2], [])
        bag.uniqs.remove(victim_item['uniq']);self.rc.mark_bag(bag)
        self.assertEqual(self.frames[1][-1][1]['unown_hex'],[12])

    async def test_legacy_migration_removes_victim_mark_without_changing_pickup_rights(self):
        ordinary=self.row()
        self.rc.add_to_bag(12,[ordinary],dropped_by=2)
        killer=NS(level=0,store=self.store,sess=NS(char_id=1,nick='Killer',say=Mock()))
        victim=NS(level=0,rc=self.rc,sess=NS(char_id=2,nick='Victim',pos=12))
        row=trophies.drop(killer,victim,0,inventory.BAG)
        before=self.store.trophy(row['uniq'])
        accounts.preserve_finisher_marks(self.store.db)
        self.assertEqual(self.store.trophy(row['uniq']),before)
        self.rc.loot={};self.rc.recover_ground(12)
        self.assertTrue(self.rc.loot[12].owns(1))
        self.assertFalse(self.rc.loot[12].owns(2))
        # Repeated migration calls must not erase new ordinary killer marks.
        self.rc.add_to_bag(13,[self.row()],dropped_by=1)
        accounts.migrate(self.store.db)
        self.assertEqual(next(r for r in self.store.on_ground(0) if r['cell']==13)['dropped_by'],1)


if __name__ == '__main__':
    run_cases(OwnLoot)
