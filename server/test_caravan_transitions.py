"""Real session exit/death/re-entry does not clone caravans or lose ground."""
import logging
import time
import unittest
from unittest.mock import patch

logging.disable(logging.CRITICAL)
import caravans
import combat
import items
import server
import travel
import world
from test_global_entry_session import GlobalEntrySessionTests as SessionFixture
from test_caravans import CountRandom
from testkit import run_cases


class CaravanTransitions(unittest.IsolatedAsyncioTestCase):
    on_map = SessionFixture.on_map
    asyncTearDown = SessionFixture.asyncTearDown

    async def asyncSetUp(self):
        await SessionFixture.asyncSetUp(self)
        self.wall = time.time()
        self.cell = (6146, 1953)
        marks = {'%d,%d' % (self.cell[0]+x, self.cell[1]+y): 'special_18'
                 for x,y in ((0,0), (1,0), (0,1), (-1,0), (0,-1))}
        self.caravans = caravans.Caravans(self.manager, self.store, marks=marks,
            clock=lambda:self.wall, placement_rng=CountRandom(2))
        self.enterContext(patch.object(server, 'CARAVANS', self.caravans))
        self.addCleanup(lambda: [h.cancel() for _g,h in self.caravans.expiry.values()])

    def intercept(self):
        self.s.gx, self.s.gy = self.cell[0]+.5, self.cell[1]+.5
        self.s.on_map = True
        room = self.caravans.start(self.s, self.cell)
        self.assertIsNotNone(room)
        self.s.cmd_lenter({'accept':1})
        self.assertIs(self.s.room, room)
        return room, room.combat

    def ground(self, rc):
        row = self.store.create_item(0, 6094, items.AMMO, count=10)
        until = {row['uniq']:self.wall+900}
        self.store.lay_down(until, rc.place, self.s.pos)
        rc.add_to_bag(self.s.pos, [row], until)
        return row

    def exit(self, side):
        cell = next(c for c,s in travel.exit_sides(self.s.loc).items()
                    if s == side and c not in self.s.loc.obstacles)
        self.s.pos = cell
        self.s.leave_through_exit(cell)
        self.s.cmd_lenter({'accept':1})

    async def test_clear_intercept_loot_then_side_exit_does_not_create_new_caravan(self):
        origin, rc = self.intercept()
        rc.drop_loot = lambda mob: []
        for mob in list(rc.mobs.values()):
            if self.caravans.is_actor(mob):
                mob.hp = 0
                rc.kill(mob, self.s.combat)
        self.s.combat.last_hit = -1e9
        row = self.ground(rc)
        with patch.object(self.caravans, 'start', side_effect=AssertionError('edge created caravan')):
            self.exit('E')
        self.assertEqual((self.s.gx, self.s.gy), (self.cell[0]+1, self.cell[1]))
        self.assertIsNot(self.s.room, origin)
        self.assertFalse(any(self.caravans.is_actor(m) for m in self.s.room.combat.mobs.values()))
        self.assertIsNone(self.caravans._read('%d,%d' % (self.cell[0]+1, self.cell[1])))
        self.assertEqual(self.store.item(row['uniq'])['char_id'], 0)
        self.exit('W')
        self.assertIs(self.s.room, origin)
        self.assertTrue(all(not m.alive for m in rc.mobs.values() if self.caravans.is_actor(m)))
        self.assertTrue(any(row['uniq'] in bag.uniqs for bag in rc.loot.values()))

    async def test_death_resurrection_and_return_keep_bag_and_original_deadline(self):
        origin, rc = self.intercept()
        row = self.ground(rc)
        expected = [dict(r) for r in self.store.on_ground(0)]
        self.s.combat.die(None)
        self.assertEqual([dict(r) for r in self.store.on_ground(0)], expected)

        self.s.combat.resurrect({'res_type':0})
        self.s.cmd_lenter({'accept':1})
        self.assertIsNot(self.s.room, origin)
        self.assertEqual([dict(r) for r in self.store.on_ground(0)], expected)
        self.s.gx, self.s.gy = self.cell
        self.s.go_to(origin.loc.id)
        self.s.cmd_lenter({'accept':1})
        self.assertIs(self.s.room, origin)
        self.assertTrue(any(row['uniq'] in bag.uniqs for bag in rc.loot.values()))
        markers = [p for c,p in self.s.writer.frames if c == 'ss_loot' and p.get('s_status') == 1]
        self.assertTrue(markers)
        self.assertEqual([dict(r) for r in self.store.on_ground(0)], expected)

    async def test_last_real_session_exit_cleans_overdue_caravan_but_keeps_bag(self):
        origin, rc = self.intercept()
        row = self.ground(rc)
        expected = [dict(r) for r in self.store.on_ground(0)]
        self.wall += 900
        self.caravans.expire_room(origin, origin.caravan_generation)
        self.assertTrue(any(self.caravans.is_actor(m) for m in rc.mobs.values()))
        self.exit('E')
        self.assertFalse(any(self.caravans.is_actor(m) and m.alive for m in rc.mobs.values()))
        self.assertEqual([dict(r) for r in self.store.on_ground(0)], expected)


if __name__ == '__main__':
    run_cases(CaravanTransitions)
