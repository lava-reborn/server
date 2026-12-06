"""PvP bag marks are personal to killers and last until the pile disappears."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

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
        self.rc.room = NS(loc=NS(id=0, title='Test'), players=players, broadcast=Mock())
        self.rc.loot, self.rc.heir = {}, None
        self.rc.store = self.store
        self.rc.arm_bag = Mock()
        self.rc.fighters = lambda: []

    def row(self):
        fields = inventory.new_fields(286, 1)
        return self.store.create_item(0, 286, fields.pop('root'), **fields)

    async def test_two_killers_sharing_a_hex_keep_personal_marks_until_bag_disappears(self):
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
        self.assertEqual(len(self.frames[1]), 1)
        self.assertEqual(len(self.frames[2]), 1)
        self.assertEqual(self.store.item(a['uniq'])['char_id'], 2)
        self.assertNotIn(a['uniq'], [r['uniq'] for r in self.store.on_ground(0)])
        self.rc.loot = {}
        self.rc.recover_ground(10)
        self.assertTrue(self.rc.loot[10].owns(1))
        self.assertTrue(self.rc.loot[10].owns(2))
        self.store.pick_up([b['uniq']], 2, inventory.BAG)
        self.rc.close_bag(10)
        self.assertEqual(self.store.bag_killers(self.rc.place, 10), set())
        self.rc.room.broadcast.assert_called_with(('ss_loot', dict(s_status=0, hex=[10])))
        self.rc.add_to_bag(10, [self.row()])
        self.assertFalse(self.rc.loot[10].owns(1))
        self.assertFalse(self.rc.loot[10].owns(2))

    async def test_normal_drop_has_no_death_owner_and_expiry_removes_metadata(self):
        row = self.row()
        self.rc.add_to_bag(11, [row])
        self.assertIsNone(self.store.on_ground(0)[0]['dropped_by'])
        self.assertEqual(self.frames, {1: [], 2: []})
        self.store.sweep_ground([row['uniq']], 0)
        self.assertEqual(self.store.on_ground(0), [])
        self.assertIsNone(self.store.item(row['uniq']))

    async def test_returning_killer_keeps_mark_when_only_unrelated_loot_remains(self):
        killer=self.rc.room.players[0]
        self.rc.room.players.remove(killer)
        marked,ordinary=self.row(),self.row()
        self.rc.add_to_bag(14,[marked],dropped_by=1)
        self.rc.add_to_bag(14,[ordinary])
        bag=self.rc.loot[14]
        self.assertNotIn(1,bag.marked_for)
        self.rc.room.players.append(killer)
        self.rc.fighters=lambda:[]
        fighter=NS(rc=self.rc,sess=killer,dead=False)
        with patch.object(combat.Fighter,'send_medicine_cooldown',return_value=None):
            combat.Fighter.resend_room(fighter)
        self.assertEqual(self.frames[1][-1][1]['own_hex'],[14])
        # Another player takes the last marked row, leaving a neutral item.
        self.store.pick_up([marked['uniq']],2,inventory.BAG)
        bag.uniqs.remove(marked['uniq'])
        bag.dropped_by.pop(marked['uniq'])
        self.rc.mark_bag(bag)
        self.assertEqual(self.frames[1][-1][1]['own_hex'],[14])
        self.assertEqual(bag.uniqs,[ordinary['uniq']])
        self.assertTrue(bag.owns(1))
        self.assertFalse(bag.owns(2))
        self.rc.loot = {}
        self.rc.recover_ground(14)
        self.assertTrue(self.rc.loot[14].owns(1))
        self.assertFalse(self.rc.loot[14].owns(2))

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
        self.store.pick_up([victim_item['uniq']],2,inventory.BAG)
        bag.uniqs.remove(victim_item['uniq'])
        self.rc.close_bag(12)
        self.assertEqual(self.store.bag_killers(self.rc.place,12),set())

    async def test_legacy_migration_removes_victim_mark_without_changing_pickup_rights(self):
        ordinary=self.row()
        # Emulate legacy per-item victim metadata, before the one-time migration.
        self.rc.add_to_bag(12,[ordinary])
        self.store.db.execute('UPDATE ground SET dropped_by=2 WHERE uniq=?',(ordinary['uniq'],))
        killer=NS(level=0,store=self.store,sess=NS(char_id=1,nick='Killer',say=Mock()))
        victim=NS(level=0,rc=self.rc,sess=NS(char_id=2,nick='Victim',pos=12))
        row=trophies.drop(killer,victim,0,inventory.BAG)
        before=self.store.trophy(row['uniq'])
        accounts.preserve_finisher_marks(self.store.db)
        accounts.preserve_bag_marks(self.store.db)
        self.assertEqual(self.store.trophy(row['uniq']),before)
        self.rc.loot={};self.rc.recover_ground(12)
        self.assertTrue(self.rc.loot[12].owns(1))
        self.assertFalse(self.rc.loot[12].owns(2))
        # Repeated migration calls must not erase new ordinary killer marks.
        self.rc.add_to_bag(13,[self.row()],dropped_by=1)
        accounts.migrate(self.store.db)
        self.assertEqual(next(r for r in self.store.on_ground(0) if r['cell']==13)['dropped_by'],1)

    async def test_expiring_marked_row_keeps_mark_until_last_unrelated_row_expires(self):
        marked, ordinary = self.row(), self.row()
        self.rc.add_to_bag(15, [marked], dropped_by=1)
        self.rc.add_to_bag(15, [ordinary])
        bag = self.rc.loot[15]
        bag.until[marked['uniq']] = 100
        bag.until[ordinary['uniq']] = 200
        with patch.object(combat.time, 'time', return_value=150):
            self.rc.expire_bag(15)
        self.assertTrue(bag.owns(1))
        self.assertEqual(bag.uniqs, [ordinary['uniq']])
        self.rc.loot = {}
        self.rc.recover_ground(15)
        self.assertTrue(self.rc.loot[15].owns(1))
        with patch.object(combat.time, 'time', return_value=10**12):
            self.rc.expire_bag(15)
        self.assertNotIn(15, self.rc.loot)
        self.assertEqual(self.store.bag_killers(self.rc.place,15),set())

    async def test_interception_room_handover_keeps_mark_after_marked_item_was_taken(self):
        marked, ordinary = self.row(), self.row()
        self.rc.add_to_bag(16, [marked], dropped_by=1)
        self.rc.add_to_bag(16, [ordinary])
        self.store.pick_up([marked['uniq']],2,inventory.BAG)
        bag=self.rc.loot[16]
        bag.uniqs.remove(marked['uniq'])
        bag.dropped_by.pop(marked['uniq'])
        heir = combat.RoomCombat.__new__(combat.RoomCombat)
        heir.room, heir.store, heir.heir = self.rc.room, self.store, None
        heir.loot, heir.arm_bag = {}, Mock()
        with patch.object(combat,'room_combat',return_value=heir):
            self.rc.hand_over(heir.room)
        self.assertTrue(heir.loot[16].owns(1))
        self.assertFalse(heir.loot[16].owns(2))

    async def test_new_pile_and_other_global_cells_do_not_inherit_marks(self):
        row = self.row()
        self.rc.add_to_bag(17, [row], dropped_by=1)
        self.assertEqual(self.store.bag_killers((0,5,6),17),set())
        # Emulate a crash after the last committed pickup, before close_bag.
        self.store.pick_up([row['uniq']],2,inventory.BAG)
        self.rc.loot = {}
        self.rc.add_to_bag(17, [self.row()])
        self.assertFalse(self.rc.loot[17].owns(1))
        self.assertEqual(self.store.bag_killers(self.rc.place,17),set())

    async def test_startup_cleans_marks_only_for_disappeared_bags(self):
        a,b = self.row(),self.row()
        self.rc.add_to_bag(18,[a],dropped_by=1)
        self.rc.add_to_bag(19,[b],dropped_by=2)
        self.store.pick_up([a['uniq']],2,inventory.BAG)
        self.store.clear_ground(0)
        self.assertEqual(self.store.bag_killers(self.rc.place,18),set())
        self.assertEqual(self.store.bag_killers(self.rc.place,19),{2})

    async def test_failed_mark_write_rolls_back_ground_and_does_not_publish_a_bag(self):
        row = self.row()
        execute = self.store.db.execute
        def fail_mark(sql, *args, **kwargs):
            if sql.startswith('INSERT INTO ground_bag_marks'):
                raise RuntimeError('mark write failed')
            return execute(sql, *args, **kwargs)
        with patch.object(self.store.db, 'execute', side_effect=fail_mark):
            with self.assertRaises(RuntimeError):
                self.rc.add_to_bag(20,[row],dropped_by=1)
        self.assertEqual(self.store.on_ground(0),[])
        self.assertEqual(self.store.bag_killers(self.rc.place,20),set())
        self.assertNotIn(20,self.rc.loot)
        self.assertEqual(self.frames,{1:[],2:[]})


if __name__ == '__main__':
    run_cases(OwnLoot)
