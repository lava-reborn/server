"""Bounded ownership/respawn checks for the local-only PvP load command."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

from training import skirmish
from testkit import run_cases


class SkirmishLifecycle(unittest.TestCase):
    def setUp(self):
        self.time = 10.
        self.handles = []
        def later(delay, callback):
            handle = NS(cancel=Mock(), callback=callback)
            self.handles.append(handle)
            return handle
        self.enterContext(patch.object(skirmish.asyncio, 'get_running_loop',
                                      return_value=NS(call_later=later)))
        self.enterContext(patch.object(skirmish.combat, 'now', side_effect=lambda:self.time))
        self.turn = self.enterContext(patch.object(skirmish, 'turn'))
        owner = self.owner = NS(closed=False, char_id=10, combat=NS(dead=False),loc=NS(width=40))
        owner.room = NS(players={})
        def actor(owner, index, controller):
            enemy = NS(combat=NS(dead=False,cell=index,eid=index), pos=index)
            bot = NS(index=index, controller=controller, enemy=enemy, closed=False)
            def close(): bot.closed=True
            bot.exit=Mock(side_effect=close)
            return bot
        self.factory = self.enterContext(patch.object(skirmish, 'LocalOpponent',side_effect=actor))

    def test_one_timer_and_bounded_slots_across_deaths_and_respawns(self):
        match = skirmish.Skirmish(self.owner, 2, 10)
        self.addCleanup(match.exit)
        self.assertEqual(len(match.actors),4)
        self.assertEqual(len(self.handles),1)
        first = match.actors[0]
        first.enemy.combat.dead=True
        match.died(first)
        match.died(first)
        self.assertEqual(len(match.pending),1)
        self.time=13.
        match.step()
        first.exit.assert_called_once()
        self.assertIs(match.actors[0],first)
        self.time=15.
        match.step()
        self.assertIsNot(match.actors[0],first)
        self.assertEqual(len(match.actors),4)
        self.assertEqual(match.pending,{})
        self.assertEqual(self.factory.call_count,5)
        match.exit();match.exit()
        self.assertTrue(match.closed)
        self.assertIsNone(self.owner.local_test_skirmish)
        self.assertIsNone(match.timer)

    def test_expensive_load_turns_yield_and_resume_once_in_order(self):
        match = skirmish.Skirmish(self.owner, 25, 1)
        self.addCleanup(match.exit)
        match.endurance = True
        match.room._load_matches = {match}
        match.loot_tag = 'test'
        match.room.combat = None
        self.enterContext(patch('training.load_profile.clear_packs'))
        clock = self.enterContext(patch.object(skirmish.time, 'perf_counter', return_value=0.))
        def expensive(actor):
            clock.return_value += .010
        self.turn.side_effect = expensive
        for count in range(1, 51):
            match.timer.cancel()
            match.step()
            self.assertEqual(self.turn.call_count, count)
        self.assertEqual([call.args[0].index for call in self.turn.call_args_list], list(range(50)))
        self.assertEqual(match._next_turn, 0)
        match.timer.cancel()
        match.step()
        self.owner.closed = True
        match.timer.cancel()
        match.step()
        self.assertEqual(self.turn.call_count, 51)
        self.assertTrue(match.closed)

    def test_load_respawns_yield_without_extra_turns_or_reusing_dead_slots_twice(self):
        match = skirmish.Skirmish(self.owner, 2, 1)
        self.addCleanup(match.exit)
        match.endurance = True
        match.room._load_matches = {match}
        match.loot_tag = 'test'
        self.enterContext(patch('training.load_profile.clear_packs'))
        match.room.combat = None
        match.pending = {0:10., 1:10., 2:10.}
        self.time = 15.1
        for left in (2,1,0):
            match.timer.cancel()
            match.step()
            self.assertEqual(len(match.pending), left)
            self.assertEqual(self.turn.call_count, 1)
        self.assertEqual(self.factory.call_count, 7)
        self.time += skirmish.combat.AI_TICK + .1
        match.timer.cancel()
        match.step()
        self.assertEqual(self.turn.call_count, 5)
        match.exit()
        self.assertIsNone(match.timer)

    def test_room_change_and_deadline_clean_up_all_actors(self):
        for reason in ('room','deadline'):
            match=skirmish.Skirmish(self.owner,1,1)
            actors=tuple(match.actors.values())
            if reason=='room': self.owner.room=NS(players={})
            else: self.time=match.deadline
            match.step()
            self.assertTrue(match.closed)
            self.assertFalse(match.actors)
            for actor in actors: actor.exit.assert_called_once()

    def test_one_failed_cleanup_does_not_strand_the_other_actors(self):
        match = skirmish.Skirmish(self.owner, 2, 1)
        actors = tuple(match.actors.values())
        actors[0].exit.side_effect = RuntimeError('synthetic cleanup failure')
        with patch.object(skirmish.logging, 'exception') as report:
            match.exit()
        report.assert_called_once()
        for actor in actors: actor.exit.assert_called_once()
        self.assertIsNone(self.owner.local_test_skirmish)
        self.assertFalse(match.actors)


class NativeSkirmish(unittest.IsolatedAsyncioTestCase):
    # Reuse the isolated native Session/private-store fixture, not a live server.
    from test_release_combat import TimedItems as _fixture
    async def asyncSetUp(self):
        from datetime import datetime
        import bosses
        await self._fixture.asyncSetUp(self)
        outside = datetime(2026, 12, 5, 21, 5, tzinfo=bosses.ZONE).timestamp()
        self.enterContext(patch.object(bosses, 'clock', return_value=outside))

    async def asyncTearDown(self):
        # stop_walk needs the running loop, before synchronous cleanups.
        try:
            match = getattr(self.s, 'local_test_skirmish', None)
            if match is not None:
                match.exit()
        finally:
            await self._fixture.asyncTearDown(self)

    location = _fixture.location

    async def test_failed_walk_cleanup_still_releases_room_and_database(self):
        import sqlite3
        import server
        self.location(128)
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(1, 1)
        match = self.s.local_test_skirmish
        actor = match.actors[0]
        with patch.object(actor.enemy, 'stop_walk', side_effect=RuntimeError('walk failed')):
            with self.assertRaisesRegex(RuntimeError, 'walk failed'):
                actor.exit()
        self.assertNotIn(actor.enemy, self.s.room.players)
        self.assertIsNone(actor.enemy.room)
        with self.assertRaises(sqlite3.ProgrammingError):
            actor.store.db.execute('SELECT 1')
        match.exit()
        self.assertEqual(list(self.s.room.players), [self.s])

    async def test_level_range_spreads_native_abu_teams_and_preserves_owner(self):
        import inventory
        import progression
        import server
        from training import bot
        self.location(128)
        self.s.char.set_skill(progression.SHOOTING, 18)
        gun = self.s.inv.create(25026, slot=inventory.PRIMARY)
        ammo = 6097
        self.store.update_item(gun['uniq'], ammo_type=ammo, ammo_count=100)
        self.s.inv.create(ammo, 1000)
        self.s.inv.create(ammo, 2000, slot=inventory.BANK)
        before = list(self.store.db._db.iterdump())
        before_skills = [row[:] for row in self.s.char.skill]
        with patch.object(server, 'CHEATS', True):
            self.s.cmd_userMsg(dict(group=0, entry='/test-skirmish 3 10 16 18'))
        match = self.s.local_test_skirmish
        self.addCleanup(match.exit)
        self.assertEqual([a.enemy.char.level for a in match.actors.values()], [16, 16, 17, 17, 18, 18])
        self.assertEqual(len({a.enemy.pos for a in match.actors.values()}), 6)
        self.assertTrue(all(sum(row['count'] for row in a.enemy.inv.rows() if row['type_id'] == ammo) == 1000
                            for a in match.actors.values()))
        moving = []
        for actor in match.actors.values():
            actor.enemy.combat.ap = actor.enemy.combat.ap_max
            bot.turn(actor)
            moving.append(actor.enemy.walk is not None)
        self.assertTrue(any(moving), 'native Abu layout must exercise movement before shooting')
        # A low-health actor uses real timed medicine rather than a free heal.
        first = match.actors[0]
        first.enemy.stop_walk()
        first.enemy.combat.cancel_timers()
        first.enemy.char.hp = 1
        first.enemy.combat.ap = first.enemy.combat.ap_max
        bot.turn(first)
        self.assertIsNotNone(first.enemy.combat.healing)
        self.assertEqual(self.s.char.skill, before_skills)
        match.exit()
        self.assertEqual(list(self.s.room.players), [self.s])
        self.assertEqual(list(self.store.db._db.iterdump()), before)

    async def test_invalid_level_range_never_replaces_a_live_match(self):
        import event_access
        import server
        self.location(128)
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(1, 1)
            match = self.s.local_test_skirmish
            self.addCleanup(match.exit)
            for low, high in ((0, 18), (18, 16), (16, 19), (None, 18)):
                self.assertIn('Уровни ботов', self.s.admin_test_skirmish(1, 1, min_level=low, max_level=high))
                self.assertIs(self.s.local_test_skirmish, match)
                self.assertFalse(match.closed)
            with patch.object(event_access, 'active', return_value=NS()):
                self.assertIn('завершения захвата', self.s.admin_test_skirmish(1, 1))
                self.assertIs(self.s.local_test_skirmish, match)

    async def test_respawn_slots_reserve_capacity_and_refusal_keeps_previous_match(self):
        import server
        import world
        self.location(world.pack(6040, 1763))
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(2, 1)
            match = self.s.local_test_skirmish
            self.addCleanup(match.exit)
            # The other owner has 46 slots, even if none are alive right now.
            class Visitor: pass
            visitor = Visitor()
            visitor.local_test_skirmish = NS(actors=dict.fromkeys(range(46)), closed=False)
            self.s.room.players[visitor] = True
            try:
                self.assertIn('50', self.s.admin_test_skirmish(3, 1))
                self.assertIs(self.s.local_test_skirmish, match)
                self.assertFalse(match.closed)
            finally:
                self.s.room.players.pop(visitor)

    async def test_local_abu_fifty_slots_reject_overflow_and_stop_cleanly(self):
        import server
        self.location(128)
        before = list(self.store.db._db.iterdump())
        with patch.object(server, 'CHEATS', False):
            self.assertIn('локальном', self.s.admin_test_skirmish(25, 1))
        with patch.object(server, 'CHEATS', True):
            self.s.cmd_userMsg(dict(group=0, entry='/test-skirmish 25 1 16 18'))
            match = self.s.local_test_skirmish
            self.addCleanup(match.exit)
            self.assertEqual(len(match.actors), 50)
            self.assertEqual(len({a.enemy.pid for a in match.actors.values()}), 50)
            self.assertEqual(len({a.enemy.pos for a in match.actors.values()}), 50)
            self.s.cmd_userMsg(dict(group=0, entry='/test-load 26 1'))
            self.assertIs(self.s.local_test_skirmish, match)
            self.assertFalse(match.closed)
            self.s.cmd_userMsg(dict(group=0, entry='/test-skirmish-stop'))
            self.assertTrue(match.closed)
            self.assertFalse(match.actors)
            self.assertEqual(list(self.store.db._db.iterdump()), before)

    async def test_load_retaliation_death_travel_and_private_data(self):
        import combat
        import inventory
        import progression
        import server
        rc = self.location(128)
        self.s.char.set_skill(progression.SHOOTING, 18)
        gun = self.s.inv.create(25026, slot=inventory.PRIMARY)
        self.store.update_item(gun['uniq'], ammo_type=6097, ammo_count=100)
        self.s.inv.create(6097, 1000)
        # Native ground items advance the monotonic serial even after expiry.
        def contents():
            return [line for line in self.store.db._db.iterdump()
                    if not line.startswith("""INSERT INTO "sqlite_sequence" VALUES('items',""")]
        before = contents()
        self.enterContext(patch.object(server, 'CHEATS', True))
        self.s.cmd_userMsg(dict(group=0, entry='/test-load 2 5'))
        match = self.s.local_test_skirmish
        self.addCleanup(match.exit)
        self.assertEqual(len(match.actors), 2)
        match.timer.cancel()
        match.step()
        self.assertEqual(len(match.actors), 4)
        room = self.s.room
        first = match.actors[0]
        for actor in match.actors.values():
            self.assertEqual(len(actor.enemy.inv.rows(slots=(inventory.BANK,))), 600)
            self.assertGreaterEqual(len(actor.enemy.inv.rows(slots=(inventory.BAG,))), 120)
            self.assertEqual(actor.store.db.execute('SELECT count(*) FROM trophies').fetchone()[0], 300)
        first.store.db.execute('UPDATE accounts SET banned=1')
        first.store.db.commit()
        def banned(actor):
            return actor.store.db.execute('SELECT banned FROM accounts').fetchone()[0]
        self.assertEqual(banned(first), 1)
        self.assertEqual(banned(match.actors[1]), 0)
        self.assertIsNot(match.target(first), self.s.combat)
        rc.after_hostile(self.s.combat, first.enemy.combat)
        self.assertIs(match.target(first), self.s.combat)
        self.assertIsNot(match.target(match.actors[1]), self.s.combat)
        self.s.combat.dead = True
        self.assertIsNot(match.target(first), self.s.combat)
        first.enemy.combat.die(match.actors[1].enemy.combat)
        self.s.leave_room()
        match.timer.cancel()
        with patch.object(combat, 'now', return_value=match.pending[0] + 5.1):
            match.step()
        self.assertFalse(match.closed)
        self.assertEqual(len(room.players), 4)
        self.assertEqual(match.actors[0].enemy.pid, first.enemy.pid)
        self.assertEqual(banned(match.actors[0]), 0)
        self.s.cmd_userMsg(dict(group=0, entry='/test-load-stop'))
        self.assertFalse(room._load_matches)
        self.assertFalse(room.players)
        self.assertFalse(rc.loot)
        self.assertEqual(contents(), before)

    async def test_load_pack_is_exact_once_and_preserves_pickup_and_shared_loot(self):
        import combat, inventory, server
        from collections import Counter
        rc = self.location(128)
        self.s.inv.create(6097, 41)
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(1, 1, endurance=True)
        match = self.s.local_test_skirmish
        actor = match.actors[0]
        cell = actor.enemy.live_cell()
        pack = actor.enemy.inv.rows(slots=(inventory.BAG,))
        self.assertGreaterEqual(len(pack), 120)
        other = self.s.inv.create(7100)
        self.store.update_item(other['uniq'], char_id=combat.LOOT_OWNER)
        rc.add_to_bag(cell, [self.store.item(other['uniq'])])
        actor.enemy.combat.die(None)
        match.died(actor)
        bag = rc.loot[cell]
        self.s.pos = cell
        self.s.combat.open_loot({'target':cell})
        rows = [r for r in self.s.combat.session_items() if r['uniq'] != other['uniq']]
        def snapshot(data):
            return Counter((r['type_id'], r['count'], r['brk'], r['use_count']) for r in data)
        self.assertEqual(snapshot(rows), snapshot(pack))
        self.assertTrue({r['uniq'] for r in rows}.isdisjoint(r['uniq'] for r in pack))
        picked = next(r for r in rows if r['type_id']==6097)
        self.s.combat.take(bag, [picked])
        match.exit()
        self.assertEqual(self.store.item(picked['uniq'])['char_id'], self.s.char_id)
        self.assertEqual(rc.loot[cell].uniqs, [other['uniq']])
        self.assertEqual(len(list(self.store.on_ground(combat.LOOT_OWNER))), 1)
        rc.loot[cell].expiry.cancel()

    async def test_load_drop_transaction_rolls_back_and_respawn_remains_scheduled(self):
        import server
        rc = self.location(128)
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(1, 1, endurance=True)
        match = self.s.local_test_skirmish
        with patch.object(self.store, 'lay_down', side_effect=ValueError), \
                patch.object(skirmish.logging, 'exception') as logged:
            match.actors[0].enemy.combat.die(None)
            logged.assert_called_once()
        self.assertIn(0, match.pending)
        self.assertFalse(rc.loot)
        self.assertIsNone(self.store.db.execute('SELECT 1 FROM items WHERE char_id=0').fetchone())

    async def test_failed_load_publication_preserves_previous_pack_and_cleans_orphans(self):
        import combat, server
        rc = self.location(128)
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(1, 1, endurance=True)
        match = self.s.local_test_skirmish
        first, second = match.actors[0].enemy, match.actors[1].enemy
        first.combat.die(None)
        previous = set(rc.loot[first.pos].uniqs)
        self.assertTrue(previous)
        second.pos = first.pos
        with patch.object(rc, 'add_to_bag', side_effect=RuntimeError('publish')), \
                patch.object(skirmish.logging, 'exception') as logged:
            second.combat.die(None)
            logged.assert_called_once()
        self.assertEqual(set(rc.loot[first.pos].uniqs), previous)
        self.assertEqual({r['uniq'] for r in self.store.on_ground(combat.LOOT_OWNER)}, previous)
        match.exit()
        self.assertFalse(rc.loot)
        self.assertFalse(self.store.on_ground(combat.LOOT_OWNER))
        self.assertIsNone(self.store.db.execute('SELECT 1 FROM items WHERE char_id=0').fetchone())

    async def test_shared_ground_bulk_merge_is_ordered_and_deduplicated(self):
        import combat, inventory
        rc = self.location(128)
        cell = self.s.pos
        rows = [self.s.inv.create(7100, slot=inventory.BAG) for _ in range(34)]
        for r in rows:
            self.store.update_item(r['uniq'], char_id=combat.LOOT_OWNER)
        rc.add_to_bag(cell, rows[:2])
        rc.add_to_bag(cell, rows + rows[::-1])
        self.assertEqual(rc.loot[cell].uniqs, [r['uniq'] for r in rows])
        rc.loot[cell].expiry.cancel()

    async def test_disconnect_while_away_releases_pending_load_respawns(self):
        import server
        self.location(128)
        room = self.s.room
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(1, 1, endurance=True)
        match = self.s.local_test_skirmish
        match.died(match.actors[0])
        self.s.leave_room()
        self.assertIn(match, room._load_matches)
        self.s.close(force=True)
        self.s.close(force=True)
        match.step()
        self.assertFalse(room._load_matches)
        self.assertFalse(room.players)
        self.assertFalse(match.pending)
        self.assertIsNone(match.timer)
        self.assertIsNone(self.s.local_test_skirmish)

    async def test_stop_during_load_start_cancels_pending_pairs(self):
        import server
        self.location(128)
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(25, 1, endurance=True)
            match = self.s.local_test_skirmish
            timer = match.timer
            self.assertEqual(len(match.actors), 2)
            self.s.cmd_userMsg(dict(group=0, entry='/test-load-stop'))
            self.assertTrue(timer.cancelled())
            self.assertIsNone(match._empty_store)
            self.assertFalse(match.actors)
            self.assertFalse(self.s.room._load_matches)
            self.assertEqual(list(self.s.room.players), [self.s])

    async def test_load_chat_retries_blocked_edge_and_reports_setup_failure(self):
        import movement
        import server
        from training import load_profile
        self.location(128)
        self.enterContext(patch.object(server, 'CHEATS', True))
        motion = movement.get(self.s.room)
        native = motion.free_cell
        calls = []
        def blocked(origin):
            calls.append(origin)
            if len(calls) == 1:
                raise ValueError('blocked')
            return native(origin)
        with patch.object(motion, 'free_cell', side_effect=blocked):
            self.s.cmd_userMsg(dict(group=0, entry='/test-load 25 5'))
            match = self.s.local_test_skirmish
            for count in range(2, 50, 2):
                self.assertEqual(len(match.actors), count)
                self.assertEqual(match.reserved_slots, 50)
                match.timer.cancel()
                match.step()
        match = self.s.local_test_skirmish
        self.addCleanup(match.exit)
        self.assertEqual(len(match.actors), 50)
        self.assertEqual(calls[1], self.s.live_cell())
        self.assertEqual(len({a.enemy.pos for a in match.actors.values()}), 50)
        self.s.cmd_userMsg(dict(group=0, entry='/test-load-stop'))
        self.assertFalse(self.s.room._load_matches)
        with patch.object(load_profile, 'contents', side_effect=ValueError('bad catalogue')), \
                patch.object(self.s, 'answer') as reply, patch.object(server.log, 'exception') as logged:
            self.s.cmd_userMsg(dict(group=0, entry='/test-load 25 5'))
            self.assertIn('bad catalogue', reply.call_args.args[0])
            logged.assert_called_once()
        self.assertFalse(self.s.room._load_matches)
        self.assertIsNone(self.s.local_test_skirmish)
        self.assertEqual(list(self.s.room.players), [self.s])

    async def test_small_catalogue_reuses_only_eligible_types(self):
        from training import load_profile as profile
        import items
        import inventory
        import new_year
        catalogue = {1: (items.TRASH,), 2: (items.TRASH,), new_year.FROST_HAT: (items.WEAR,)}
        with patch.object(items, 'catalogue', return_value=catalogue), \
                patch.object(items, 'out_of_game', return_value=False), \
                patch.object(items, 'acquisition_blocked', return_value=False), \
                patch.object(items, 'params_of', side_effect=lambda i: dict(weight=1, quest=i==2)), \
                patch.object(inventory, 'new_fields', return_value=dict(root=items.TRASH)):
            rows, _ = profile.contents.__wrapped__()
            self.assertEqual(len(rows), 720)
            self.assertEqual({row[0] for row in rows}, {1})
            self.assertEqual(sum(row[2] == inventory.BANK for row in rows), 600)

    async def test_native_teams_reuse_identities_and_never_change_owner_items(self):
        import combat
        import server
        import world
        self.location(world.pack(6040, 1763))
        before = list(self.store.db._db.iterdump())
        with patch.object(server, 'CHEATS', False):
            self.assertIn('локальном', self.s.admin_test_skirmish())
        with patch.object(server, 'CHEATS', True):
            self.s.admin_test_skirmish(2, 1)
        match = self.s.local_test_skirmish
        self.addCleanup(match.exit)
        first = match.actors[0]
        self.assertIsNotNone(match.target(first))
        self.assertIn(match.target(first), [match.actors[i].enemy.combat for i in (1, 3)])
        self.assertIsNone(first.timer)
        pid = first.enemy.pid
        first.enemy.combat.die(match.actors[1].enemy.combat)
        died = match.pending[0]
        match.timer.cancel()
        with patch.object(combat, 'now', return_value=died + 5.1):
            match.step()
        self.assertTrue(first.closed)
        self.assertEqual(match.actors[0].enemy.pid, pid)
        self.assertEqual(len(self.s.room.players), 5)
        match.exit()
        self.assertEqual(list(self.s.room.players), [self.s])
        self.assertEqual(list(self.store.db._db.iterdump()), before)


if __name__=='__main__':
    run_cases(SkirmishLifecycle, NativeSkirmish)
