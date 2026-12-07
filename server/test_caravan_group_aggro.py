"""Caravan retaliation stays within one persisted escort; native patrol entry stays dangerous."""
import copy
import unittest
from unittest.mock import patch

import caravans
import combat
import mobs
import rooms
import world
from test_caravans import Caravans as Fixture, Session, CELL, MARKS
from test_encounter_rules import EncounterRules, RollRandom
from testkit import run_cases


class CaravanGroupAggro(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = Fixture.asyncSetUp
    asyncTearDown = Fixture.asyncTearDown
    start = Fixture.start
    row = Fixture.row
    fighter = EncounterRules.fighter
    entered = EncounterRules.entered

    def setup_group(self, chief=True):
        self.manager.placement_rng = RollRandom(0 if chief else .35, 2)
        sess, room, rc = self.start()
        fighter = self.fighter(room, sess.pos)
        guards = [m for m in rc.mobs.values() if self.manager.is_guard(m)]
        source = guards[0]
        members = self.manager.group_members(rc, source)
        own = {m.eid for m in members if not m.caravan_camel}
        adjacent = {m.eid for m in guards} - own
        self.assertTrue(own and adjacent)
        return room, rc, fighter, source, members, own, adjacent

    async def test_guard_attack_wakes_own_group_including_optional_chief_but_not_next_group(self):
        room, rc, fighter, source, members, own, adjacent = self.setup_group()
        self.assertTrue(any(m.type_id in caravans.placement.BASHI_TYPES for m in members))
        snapshot = self.row()['state_json']
        rc.after_hostile(fighter, source)
        self.assertEqual({m.eid for m in rc.mobs.values() if m.target is fighter}, own)
        self.assertTrue(all(rc.mobs[eid].target is None for eid in adjacent))
        camel = next(m for m in members if m.caravan_camel)
        self.assertIsNone(camel.target)
        self.assertIsNone(camel.spit_target)
        self.assertEqual(self.row()['state_json'], snapshot)

    async def test_camel_attack_calls_only_its_escort_without_a_normal_camel_target(self):
        room, rc, fighter, source, members, own, adjacent = self.setup_group(False)
        self.assertFalse(any(m.type_id in caravans.placement.BASHI_TYPES for m in rc.mobs.values()))
        camel = next(m for m in members if m.caravan_camel)
        rc.after_hostile(fighter, camel)
        self.assertEqual({m.eid for m in rc.mobs.values() if m.target is fighter}, own)
        self.assertTrue(all(rc.mobs[eid].target is None for eid in adjacent))
        self.assertIsNone(camel.target)
        self.assertIsNone(camel.spit_target)  # A missed attack can wake guards, never the camel.

    async def test_fatal_hit_before_native_kill_still_alerts_surviving_escort(self):
        _room, rc, fighter, source, members, own, adjacent = self.setup_group()
        source.hp = 0  # burst applied damage; rc.kill has not committed the death yet
        self.assertTrue(source.alive)
        rc.after_hostile(fighter, source)
        self.assertEqual({m.eid for m in rc.mobs.values() if m.target is fighter}, own - {source.eid})
        self.assertTrue(all(rc.mobs[eid].target is None for eid in adjacent))

    async def test_dead_away_and_old_generation_members_are_not_retargeted(self):
        _room, rc, fighter, source, members, own, _adjacent = self.setup_group()
        peers = [m for m in members if not m.caravan_camel and m is not source]
        self.assertGreaterEqual(len(peers), 2)
        peers[0].alive = False
        peers[1].caravan_generation = 'old-generation'
        self.assertNotIn(peers[0], self.manager.group_members(rc, source))
        self.assertNotIn(peers[1], self.manager.group_members(rc, source))
        camel = next(m for m in members if m.caravan_camel)
        camel.away = True
        rc.after_hostile(fighter, source)
        self.assertIs(source.target, fighter)
        self.assertIsNone(peers[0].target)
        self.assertIsNone(peers[1].target)
        self.assertIsNone(getattr(camel, 'spit_target', None))

    async def test_foreign_current_actor_type_slot_and_generation_checks_fail_closed(self):
        room, rc, fighter, source, _members, _own, _adjacent = self.setup_group()
        foreign = copy.copy(source)
        self.assertEqual(self.manager.group_members(rc, foreign), ())
        for field, value in (('caravan_generation', 'old'), ('caravan_cell', '0,0'),
                             ('type_id', -1), ('caravan_slot', 999)):
            with self.subTest(field=field):
                original = getattr(source, field)
                setattr(source, field, value)
                self.assertEqual(self.manager.group_members(rc, source), ())
                rc.after_hostile(fighter, source)
                self.assertTrue(all(m.target is None for m in rc.mobs.values()))
                setattr(source, field, original)
        other = rooms.Rooms(world.mob_types()).get(world.pack(6002, 1707))
        other_rc = combat.room_combat(other, self.store)
        self.assertEqual(self.manager.group_members(other_rc, source), ())

    async def test_friendly_preparing_dead_or_absent_attacker_cannot_provoke(self):
        room, rc, fighter, source, _members, _own, _adjacent = self.setup_group()
        with patch.object(combat.holdings, 'defender_friendly', return_value=True):
            rc.after_hostile(fighter, source)
        self.assertTrue(all(m.target is None for m in rc.mobs.values()))
        fighter.preparing = lambda: True
        self.assertEqual(self.manager.provoke_group(rc, source, fighter, 1), 0)
        fighter.preparing = lambda: False
        fighter.dead = True
        self.assertEqual(self.manager.provoke_group(rc, source, fighter, 1), 0)
        fighter.dead = False
        fighter.sess.room = None
        self.assertEqual(self.manager.provoke_group(rc, source, fighter, 1), 0)
        fighter.sess.room = room
        room.players.pop(fighter.sess)
        self.assertEqual(self.manager.provoke_group(rc, source, fighter, 1), 0)
        self.assertTrue(all(m.target is None for m in rc.mobs.values()))

    async def test_ordinary_mob_and_object_do_not_call_the_caravan_group(self):
        _room, rc, fighter, _source, _members, _own, _adjacent = self.setup_group()
        ordinary = mobs.Mob(9991, 1930, 1200)
        rc.mobs[ordinary.eid] = ordinary
        rc.after_hostile(fighter, ordinary)
        self.assertIs(ordinary.target, fighter)
        self.assertTrue(all(m.target is None for m in rc.mobs.values() if self.manager.is_actor(m)))

    async def test_initial_quota_stays_two_and_manual_patrol_entry_and_reentry_pick_one(self):
        _room, rc, fighter, _source, _members, _own, _adjacent = self.setup_group()
        self.entered(rc, fighter)
        self.assertEqual(sum(m.target is fighter for m in rc.mobs.values()), 2)
        rc.room.caravans = None
        rc.mobs = {100+i: mobs.Mob(100+i, 98, 1200+i*30) for i in range(4)}
        fighter.cell = 1202
        for _entry in range(2):
            for m in rc.mobs.values():
                m.target = None
            self.entered(rc, fighter)  # no patrol_interceptions entitlement at all
            selected = rc.nearest_guards(fighter, list(rc.mobs.values()), 1)[0]
            self.assertEqual([m.eid for m in rc.mobs.values() if m.target is fighter], [selected.eid])


if __name__ == '__main__':
    run_cases(CaravanGroupAggro)
