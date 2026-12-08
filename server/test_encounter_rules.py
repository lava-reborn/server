"""Native encounter selection, passive guards and stationary camels."""
import json
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import caravans
import combat
import mobs
import rooms
import world
from test_caravans import Caravans as Fixture, Session, CountRandom, CELL, MARKS
from testkit import run_cases


class RollRandom(CountRandom):
    def __init__(self, value, count=2):
        super().__init__(count)
        self.value = value
        self.first = True

    def random(self):
        if self.first:
            self.first = False
            return self.value
        return super().random()


class EncounterRules(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = Fixture.asyncSetUp
    asyncTearDown = Fixture.asyncTearDown
    start = Fixture.start
    row = Fixture.row
    kill = Fixture.kill
    fixed_loot = Fixture.fixed_loot

    async def test_joint_chief_site_threshold_all_families_and_camel_counts(self):
        for value in (0, .349999, .35, .999999):
            for count in (1, 2):
                for kind in caravans.KINDS:
                    with self.subTest(value=value, count=count, kind=kind):
                        self.manager.placement_rng = RollRandom(value, count)
                        room = self.rooms.get(world.pack(*CELL))
                        state = self.manager._new_state(room, kind, caravans.travel.W)
                        self.assertIsNotNone(state)
                        chiefs = [s for s in state['slots'] if s['type_id'] in caravans.placement.BASHI_TYPES]
                        self.assertEqual(len(chiefs), int(value < .35))
                        self.assertEqual(state['astroblema'] is not None, value < .35)
                        self.assertEqual(sum(s['camel'] for s in state['slots']), count)

    async def test_absent_chief_site_remain_absent_across_join_restore_restart(self):
        self.manager.placement_rng = RollRandom(.35)
        sess, room, rc = self.start()
        original = dict(self.row())
        self.assertIsNone(room.caravan_state['astroblema'])
        with patch.object(self.manager.placement_rng, 'random', side_effect=AssertionError('reroll')):
            self.assertIs(self.manager.start(Session(self.manager, char_id=2), CELL), room)
            self.manager.restore_room(room)
        self.assertEqual(dict(self.row()), original)
        reopened = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(reopened, self.store, marks=MARKS, clock=lambda: self.now)
        with patch.object(manager.placement_rng, 'random', side_effect=AssertionError('reroll')):
            restored = reopened.get(room.key)
            manager.restore_room(restored)
            self.assertIsNotNone(manager.start(Session(manager), CELL))
        self.assertIsNone(restored.caravan_astroblema)
        new_rc = combat.room_combat(restored, self.store)
        self.assertFalse(any(m.type_id in caravans.placement.BASHI_TYPES for m in new_rc.mobs.values()))
        new_rc.drop_loot = lambda mob: []
        for mob in list(new_rc.mobs.values()):
            self.kill(new_rc, mob)
        self.assertEqual(self.row()['ready_at'], self.now + caravans.COOLDOWN)
        self.assertIsNone(restored.caravan_astroblema)

    def fighter(self, room, pos):
        class Session:
            pass
        sess = Session()
        sess.char_id, sess.pid, sess.room = 997, 997, room
        sess.send = lambda *a, **k: None
        sess.writer = NS()
        room.players[sess] = True
        fighter = NS(cell=pos, eid=997, sess=sess, dead=False, foes=set(),
                     interception=None, is_player=True, preparing=lambda: False,
                     walk_ap=None, ap=100, ap_max=100)
        sess.combat = fighter
        fighter.present = lambda rc: (not fighter.dead and not fighter.preparing()
                                      and sess.room is rc.room and sess in rc.room.players)
        return fighter

    def entered(self, rc, fighter):
        # Keep native player_entered, acquisition and retaliation; only omit
        # the event-loop clock and unrelated clan diplomacy in this unit.
        with patch.object(rc, 'fighters', return_value=[fighter]), \
             patch.object(rc, '_arm'), patch.object(rc, 'set_ws'), \
             patch.object(combat.holdings, 'defender_friendly', return_value=False), \
             patch.object(combat.holdings, 'warehouse_defender_passive', return_value=False):
            rc.player_entered(fighter)

    async def test_caravan_two_nearest_only_no_chain_aggro_even_at_point_blank(self):
        sess, room, rc = self.start()
        fighter = self.fighter(room, sess.pos)
        candidates = [m for m in rc.mobs.values() if self.manager.is_guard(m)]
        expected = rc.nearest_guards(fighter, candidates, 2)
        self.entered(rc, fighter)
        self.assertEqual({m.eid for m in rc.mobs.values() if m.target is fighter},
                         {m.eid for m in expected})
        dormant = [m for m in candidates if m not in expected]
        self.assertTrue(dormant)
        for mob in dormant:
            fighter.cell = mob.cell
            with patch.object(rc, 'nearest_fighter', side_effect=AssertionError('proximity aggro')):
                mob.think(rc, 10**9)
            self.assertIsNone(mob.target)
        with patch.object(rc, 'set_ws'), \
             patch.object(combat.holdings, 'defender_friendly', return_value=False), \
             patch.object(combat.holdings, 'warehouse_defender_passive', return_value=False):
            rc.after_hostile(fighter, dormant[0])
        self.assertIs(dormant[0].target, fighter)
        own_group = set(m.eid for m in self.manager.group_members(rc, dormant[0]) if not m.caravan_camel)
        initial = {m.eid for m in expected}
        self.assertEqual({m.eid for m in candidates if m.target is fighter}, initial | own_group)
        self.assertTrue(all(m.target is None for m in candidates if m.eid not in initial | own_group))

    async def test_join_does_not_skip_engaged_nearest_and_wake_next_ranks(self):
        sess, room, rc = self.start()
        first = self.fighter(room, sess.pos)
        self.entered(rc, first)
        before = {m.eid for m in rc.mobs.values() if m.target is not None}
        second = self.fighter(room, sess.pos)
        self.entered(rc, second)
        self.assertEqual({m.eid for m in rc.mobs.values() if m.target is not None}, before)

    async def test_patrol_one_nearest_and_others_only_retaliate(self):
        sess, room, rc = self.start()
        room.caravans = None
        rc.mobs = {100+i: mobs.Mob(100+i, 98, 1200+i*30) for i in range(4)}
        fighter = self.fighter(room, 1202)
        room.patrol_interceptions = {fighter.sess.char_id}
        expected = rc.nearest_guards(fighter, list(rc.mobs.values()), 1)[0]
        self.entered(rc, fighter)
        self.assertEqual([m.eid for m in rc.mobs.values() if m.target is fighter], [expected.eid])
        dormant = next(m for m in rc.mobs.values() if m is not expected)
        fighter.cell = dormant.cell
        with patch.object(rc, 'nearest_fighter', side_effect=AssertionError('proximity aggro')):
            dormant.think(rc, 10**9)
        self.assertIsNone(dormant.target)
        with patch.object(rc, 'set_ws'), \
             patch.object(combat.holdings, 'defender_friendly', return_value=False), \
             patch.object(combat.holdings, 'warehouse_defender_passive', return_value=False):
            rc.after_hostile(fighter, dormant)
        self.assertIs(dormant.target, fighter)

    async def test_dead_guards_not_selected_and_ordinary_ambush_keeps_rules(self):
        sess, room, rc = self.start()
        room.caravans = None
        room.ambush = 1
        rc.mobs = {100+i: mobs.Mob(100+i, 1930, 1200+i*30) for i in range(4)}
        rc.mobs[100].alive = False
        fighter = self.fighter(room, 1202)
        self.entered(rc, fighter)
        self.assertEqual(sum(m.target is fighter for m in rc.mobs.values()), 3)
        self.assertTrue(all(m.proximity_aggro for m in rc.mobs.values()))

    async def test_camels_cannot_chase_home_walk_or_direct_walk_and_shared_stats_unchanged(self):
        sess, room, rc = self.start()
        camels = [m for m in rc.mobs.values() if m.caravan_camel]
        fighter = self.fighter(room, sess.pos)
        for camel in camels:
            anchor = camel.cell
            original_stats = vars(mobs.stats(camel.type_id)).copy()
            camel.target = fighter
            with patch.object(rc, 'mob_walk', side_effect=AssertionError('camel chase')):
                camel.think(rc, 10**9)
            combat.RoomCombat.mob_walk(rc, camel, lambda c: c != anchor, 10**9)
            self.assertEqual(camel.cell, anchor)
            self.assertIsNone(camel.walk)
            camel.target = None
            camel.home = anchor + 1  # Even a stale home cannot start a walk.
            with patch.object(rc, 'mob_walk', side_effect=AssertionError('camel home walk')):
                camel.think(rc, 10**9)
            self.assertEqual(camel.cell, anchor)
            self.assertEqual(vars(mobs.stats(camel.type_id)), original_stats)

    async def test_camels_stay_fixed_after_damage_save_and_reopen(self):
        sess, room, rc = self.start()
        camels = [m for m in rc.mobs.values() if m.caravan_camel]
        anchors = {m.caravan_slot: m.cell for m in camels}
        camels[0].hp -= 17
        self.assertTrue(self.manager.save_room(rc))
        reopened = rooms.Rooms(world.mob_types())
        manager = caravans.Caravans(reopened, self.store, marks=MARKS, clock=lambda:self.now)
        restored = reopened.get(room.key)
        new_rc = combat.room_combat(restored, self.store)
        self.assertEqual({m.caravan_slot: m.cell for m in new_rc.mobs.values() if m.caravan_camel}, anchors)
        for mob in new_rc.mobs.values():
            if mob.caravan_camel:
                self.assertFalse(mob.proximity_aggro)
                combat.RoomCombat.mob_walk(new_rc, mob, lambda c: True, 10**9)
                self.assertEqual(mob.cell, anchors[mob.caravan_slot])


if __name__ == '__main__':
    run_cases(EncounterRules)
