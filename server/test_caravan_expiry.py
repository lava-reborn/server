"""Caravan-wide inactivity deadlines, restart and durable loot safety."""
import copy
import json
import logging
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

logging.disable(logging.CRITICAL)
import caravans
import accounts
import combat
import mobs
import rooms
import world
from test_caravans import Caravans as Fixture, Session, ClockLoop, CountRandom, CELL, MARKS
from test_encounter_rules import EncounterRules


class CaravanExpiry(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = Fixture.asyncSetUp
    asyncTearDown = Fixture.asyncTearDown
    start = Fixture.start
    row = Fixture.row
    kill = Fixture.kill
    fixed_loot = Fixture.fixed_loot

    async def test_unattacked_one_or_two_groups_expire_at_exact_fifteen_minutes(self):
        for count, cell in ((1, CELL), (2, (5903, 1830))):
            with self.subTest(groups=count):
                self.manager.placement_rng = CountRandom(count)
                _sess, room, rc = self.start(cell)
                self.assertEqual(sum(m.caravan_camel for m in rc.mobs.values()), count)
                generation = self.row(cell)['generation']
                deadline = self.now + 900
                self.assertEqual(self.row(cell)['idle_until'], deadline)
                self.now = deadline - .001
                self.manager.expire_room(room, generation)
                self.assertTrue(rc.mobs)
                self.assertFalse(json.loads(self.row(cell)['state_json']).get('expired'))
                self.now = deadline
                self.manager.expire_room(room, generation)
                self.assertFalse(rc.mobs)
                self.assertFalse(room.npcs)
                self.assertTrue(json.loads(self.row(cell)['state_json'])['expired'])
                self.assertEqual(self.row(cell)['ready_at'], self.now + caravans.COOLDOWN)

    async def test_real_damage_to_either_group_extends_one_shared_deadline(self):
        _sess, room, rc = self.start()
        initial_timer = self.manager.expiry[room][1]
        actors = list(rc.mobs.values())
        for group, camel in ((0, False), (1, True)):
            target = next(m for m in actors
                          if room.caravan_state['slots'][m.caravan_slot]['group'] == group
                          and m.caravan_camel == camel)
            self.now += 400
            rc.hit_landed(None, target, 1 if not camel else 0, 1 if camel else 0)
            self.assertEqual(self.row()['idle_until'], self.now + 900)
            self.assertIs(self.manager.expiry[room][1], initial_timer)
        last = self.row()['idle_until']
        self.now = last - .001
        self.manager.expire_room(room, self.row()['generation'])
        self.assertTrue(rc.mobs)
        self.now = last
        self.manager.expire_room(room, self.row()['generation'])
        self.assertFalse(rc.mobs)

    async def test_no_damage_or_other_targets_and_new_visitors_do_not_extend(self):
        _sess, room, rc = self.start()
        deadline = self.row()['idle_until']
        target = next(iter(rc.mobs.values()))
        self.now += 899
        for hp, sp in ((0, 0), (-1, 0), (0, -1)):
            rc.hit_landed(None, target, hp, sp)
        rc.hit_landed(None, mobs.Mob(99999, 150, 100), 5, 0)
        stale = copy.copy(target)
        self.assertFalse(self.manager.damage_landed(rc, stale))
        self.assertIs(self.manager.start(Session(self.manager), CELL), room)
        self.assertEqual(self.row()['idle_until'], deadline)

    async def test_restart_preserves_deadline_and_never_republishes_expired_actors(self):
        _sess, room, rc = self.start()
        target = next(iter(rc.mobs.values()))
        self.now += 300
        rc.hit_landed(None, target, 2, 0)
        deadline = self.row()['idle_until']
        for after in (False, True):
            self.now = deadline + .001 if after else deadline - .001
            reopened = rooms.Rooms(world.mob_types())
            manager = caravans.Caravans(reopened, self.store, marks=MARKS, clock=lambda:self.now)
            restored = reopened.get(room.key)
            self.assertEqual(self.row()['idle_until'], deadline)
            self.assertEqual(bool(restored.npcs), not after)
            for _generation, handle in manager.expiry.values():
                handle.cancel()
        self.manager.restore_room(room)
        self.assertFalse(rc.mobs)

    async def test_legacy_deadline_initialized_once_not_on_each_restore(self):
        _sess, room, _rc = self.start()
        self.store.db.execute('UPDATE caravan_encounters SET idle_until=0 WHERE cell=?', ('6001,1707',))
        self.store.db.commit()
        self.manager.restore_room(room)
        deadline = self.row()['idle_until']
        self.now += 100
        self.manager.restore_room(room)
        self.assertEqual(self.row()['idle_until'], deadline)

    async def test_old_schema_migrates_without_changing_encounter_or_cooldown(self):
        _sess, room, _rc = self.start()
        before = dict(self.row())
        self.store.db.execute('ALTER TABLE caravan_encounters DROP COLUMN idle_until')
        accounts.migrate(self.store.db)
        after = dict(self.row())
        self.assertEqual(after.pop('idle_until'), 0)
        before.pop('idle_until')
        self.assertEqual(after, before)
        self.manager.restore_room(room)
        self.assertEqual(self.row()['idle_until'], self.now + 900)

    async def test_cleanup_preserves_players_other_npcs_and_ground_and_releases_combat(self):
        sess, room, rc = self.start()
        original = EncounterRules.fighter(self, room, sess.pos)
        class Fighter(NS):
            __hash__ = object.__hash__
        fighter = Fighter(**vars(original))
        viewer = fighter.sess
        viewer.combat = fighter
        fighter.aim, fighter.strike, fighter.duels = None, None, {}
        guard = next(m for m in rc.mobs.values() if not m.caravan_camel)
        guard.target = fighter
        room.ws = True
        self.assertTrue(room.ws)
        ordinary = rooms.NPC(room.loc.entry_cell(), 100, world.COMMONER)
        room.npcs[999999] = ordinary
        loot = self.store.create_item(0, 4881, 3, count=1)
        self.store.lay_down({loot['uniq']: self.now + 3600}, (room.key, None, None), sess.pos)
        ground_before = [dict(r) for r in self.store.on_ground(0)]
        self.now += 900
        self.manager.expire_room(room, self.row()['generation'])
        self.assertIn(viewer, room.players)
        self.assertIn(guard.eid, room.npcs)
        self.assertFalse(json.loads(self.row()['state_json']).get('expired'))
        room.players.clear()
        self.manager.room_left(room)
        self.assertEqual(room.npcs, {999999: ordinary})
        self.assertEqual([dict(r) for r in self.store.on_ground(0)], ground_before)
        self.assertFalse(room.ws)
        self.assertIsNone(guard.target)

    async def test_any_player_blocks_overdue_cleanup_without_busy_timer_or_deadline_reset(self):
        _sess, room, rc = self.start()
        first, second = object(), object()
        room.players[first] = room.players[second] = None
        deadline = self.row()['idle_until']
        self.now += 900
        generation = self.row()['generation']
        for _ in range(3):
            self.manager.expire_room(room, generation)
            self.manager.restore_room(room)
            self.assertTrue(rc.mobs)
            self.assertNotIn(room, self.manager.expiry)
            self.assertEqual(self.row()['idle_until'], deadline)
            self.assertFalse(json.loads(self.row()['state_json']).get('expired'))
        room.players.pop(first)
        self.manager.room_left(room)
        self.assertTrue(rc.mobs)
        room.players.pop(second)
        self.manager.room_left(room)
        self.assertFalse(rc.mobs)

    async def test_damage_while_player_blocks_expiry_preserves_remaining_time_after_departure(self):
        _sess, room, rc = self.start()
        visitor = object()
        room.players[visitor] = None
        self.now += 1000
        self.manager.expire_room(room, self.row()['generation'])
        rc.hit_landed(None, next(iter(rc.mobs.values())), 1, 0)
        deadline = self.now + 900
        room.players.clear()
        self.manager.room_left(room)
        self.assertTrue(rc.mobs)
        self.assertIn(room, self.manager.expiry)
        self.now = deadline - .001
        self.manager.expire_room(room, self.row()['generation'])
        self.assertTrue(rc.mobs)
        self.now = deadline
        self.manager.expire_room(room, self.row()['generation'])
        self.assertFalse(rc.mobs)

    async def test_chief_site_removed_without_loot_or_kill_for_remaining_actors(self):
        _sess, room, rc = self.start()
        self.fixed_loot(rc)
        chief = next(m for m in rc.mobs.values() if m.type_id in caravans.placement.BASHI_TYPES)
        self.kill(rc, chief)
        site = room.caravan_astroblema
        self.assertIsNotNone(site)
        loot_count = len(self.store.items_of(0))
        self.now += 900
        self.manager.expire_room(room, self.row()['generation'])
        self.assertNotIn(site, room.npcs)
        self.assertFalse(self.manager.astroblema_available(room))
        self.assertEqual(len(self.store.items_of(0)), loot_count)
        self.assertTrue(all(not m.alive for m in rc.mobs.values()))

    async def test_failed_expiry_rolls_back_retries_and_stale_timer_cannot_clear_new_generation(self):
        _sess, room, rc = self.start()
        generation = self.row()['generation']
        self.now += 900
        with patch.object(self.store.db, 'execute', side_effect=RuntimeError('database unavailable')):
            self.manager.expire_room(room, generation)
        self.assertTrue(rc.mobs)
        self.assertFalse(json.loads(self.row()['state_json']).get('expired'))
        self.assertIn(room, self.manager.expiry)
        self.manager.expire_room(room, generation)
        self.assertFalse(rc.mobs)
        self.now += caravans.COOLDOWN
        self.assertIs(self.manager.start(Session(self.manager), CELL), room)
        self.assertNotEqual(self.row()['generation'], generation)
        current_ids = set(rc.mobs)
        self.manager.expire_room(room, generation)
        self.assertEqual(set(rc.mobs), current_ids)

    async def test_pending_real_death_settles_before_expiry_and_cannot_drop_twice(self):
        _sess, room, rc = self.start()
        self.fixed_loot(rc)
        victim = next(iter(rc.mobs.values()))
        victim.hp, victim.alive = 0, False
        self.now += 900
        generation = self.row()['generation']
        self.manager.expire_room(room, generation)
        self.assertFalse(json.loads(self.row()['state_json']).get('expired'))
        self.kill(rc, victim)
        self.manager.expire_room(room, generation)
        before = len(self.store.items_of(0))
        self.kill(rc, victim)
        self.assertEqual(len(self.store.items_of(0)), before)
        self.assertTrue(json.loads(self.row()['state_json'])['expired'])

    async def test_expiry_write_rolls_back_before_figures_are_removed(self):
        _sess, room, rc = self.start()
        self.now += 900
        generation = self.row()['generation']
        execute = self.store.db.execute
        def fail_after_update(sql, *args):
            result = execute(sql, *args)
            if sql.startswith('UPDATE caravan_encounters SET state_json=?,ready_at=?'):
                raise RuntimeError('expiry write fault')
            return result
        with patch.object(self.store.db, 'execute', side_effect=fail_after_update):
            self.manager.expire_room(room, generation)
        self.assertTrue(rc.mobs)
        self.assertFalse(json.loads(self.row()['state_json']).get('expired'))
        self.manager.expire_room(room, generation)
        self.assertFalse(rc.mobs)

    async def test_committed_expiry_reconciles_after_failed_publication(self):
        _sess, room, rc = self.start()
        self.now += 900
        generation = self.row()['generation']
        with patch.object(self.manager, '_clear_expired', side_effect=RuntimeError('publication fault')):
            self.manager.expire_room(room, generation)
        self.assertTrue(rc.mobs)
        self.assertTrue(json.loads(self.row()['state_json'])['expired'])
        self.manager.restore_room(room)
        self.assertFalse(rc.mobs)
        self.assertNotIn(room, self.manager.expiry)

    async def test_failed_damage_checkpoint_does_not_interrupt_hit_or_expire_recent_fight(self):
        _sess, room, rc = self.start()
        original_deadline = self.row()['idle_until']
        self.now += 899
        with patch.object(self.store.db, 'execute', side_effect=RuntimeError('damage checkpoint fault')):
            rc.hit_landed(None, next(iter(rc.mobs.values())), 1, 0)
        deadline = self.now + 900
        self.assertEqual(self.row()['idle_until'], original_deadline)
        self.now += 1
        self.manager.expire_room(room, self.row()['generation'])
        self.assertTrue(rc.mobs)
        self.assertEqual(self.row()['idle_until'], deadline)
        self.now = deadline
        self.manager.expire_room(room, self.row()['generation'])
        self.assertFalse(rc.mobs)

    async def test_one_timer_per_encounter_fires_without_room_visitors(self):
        loop = ClockLoop()
        self.manager.loop = loop
        _sess, room, rc = self.start()
        handle = self.manager.expiry[room][1]
        self.assertEqual(handle.when_value, 900)
        self.now += 899
        rc.hit_landed(None, next(iter(rc.mobs.values())), 1, 0)
        self.now += 1
        loop.fire(handle)
        self.assertTrue(rc.mobs)
        second = self.manager.expiry[room][1]
        self.assertEqual(second.when_value, 1799)
        self.now += 899
        loop.fire(second)
        self.assertFalse(rc.mobs)
        self.assertNotIn(room, self.manager.expiry)


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(CaravanExpiry)
