import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import combat
import new_year as ny
import ny27_arena as arena
import ny27_mansion as mansion
import ny27_runtime as runtime
import ny27_store as ledger
import rooms
import test_new_year as base
import world


class Player:
    closed = False
    on_map = True
    writer = object()

    def __init__(self, cid, x=5973):
        self.pid = self.char_id = cid
        self.account = {'id': cid}
        self.x = x
        self.frames = []
        self.combat = SimpleNamespace(sess=self, dead=False, in_combat=lambda: False)
        self.inv = SimpleNamespace(trade=None)

    def skill_level(self):
        return 12

    def current_pos(self):
        return self.x, 1726

    def send(self, cmd, **p):
        self.frames.append((cmd, p))

    def answer(self, text):
        self.frames.append(('chat', text))

    def party(self):
        return self.group


class RuntimeTests(base.ShopFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_QUESTS': '1',
                                                    'LAVA_NY27_PATROL': '1'}))
        self.map = rooms.GlobalMapRoom(5)
        self.rt = runtime.Runtime(self.map, rooms.Rooms(world.mob_types()), rooms.Directory(), self.store)
        self.player = Player(self.cid)

    def test_field_schedule_persists_each_camp_and_ignores_stale_callbacks(self):
        clock = self.rt.camp_schedule
        states = clock.load(self.now)
        self.assertEqual(len(states), 14)
        self.assertTrue(all(s.deadline == self.now for s in states.values()))
        first = states[80]
        choices = {80: [55], 82: [123], 83: []}
        self.assertIsNone(clock.spawn_due(first, first.deadline-1, choices))
        retry = clock.spawn_due(first, first.deadline, {80: [55], 82: [], 83: [123]})
        self.assertEqual(retry.deadline, first.deadline+60)
        self.assertIsNone(clock.spawn_due(first, retry.deadline, choices))
        self.assertIsNone(clock.spawn_due(retry, retry.deadline-1, choices))
        active = clock.spawn_due(retry, retry.deadline, choices)
        self.assertEqual((active.location, active.home_cell, active.deadline),
                         (82, 123, retry.deadline+1800))
        restarted = runtime.Runtime(self.map, self.rt.rooms, self.rt.online, self.store).camp_schedule
        self.assertEqual(restarted.load(retry.deadline), states | {80: active})
        self.assertIsNone(restarted.spawn_due(active, active.deadline, choices))
        self.assertIsNone(restarted.finish(active, active.deadline-1))
        self.assertIsNone(restarted.finish(active, active.deadline, in_combat=True))
        ended = restarted.finish(active, active.deadline+90)
        self.assertEqual(ended.deadline, active.deadline+90)
        self.assertFalse(ended.active)
        self.assertIsNone(restarted.finish(active, active.deadline+91, killed=True))
        self.assertEqual(clock.current(80), ended)

    def test_field_santa_uses_local_detection_without_reinforcements(self):
        async def exercise():
            fields = self.rt.field_camps
            fields.tick(self.now)
            self.assertEqual(set(fields.live), set(runtime.camps.FIELD_PROFILES))
            fields.tick(self.now + 2100)
            fields.tick(self.now + 2101)
            self.assertEqual(set(fields.live), set(runtime.camps.FIELD_PROFILES))
            for camp, (rc, santa) in fields.live.items():
                with self.subTest(camp=camp):
                    original = santa.replaced_mob
                    self.assertEqual(santa.stats.aggro, original.stats.aggro)
                    self.assertEqual(santa.proximity_aggro, original.proximity_aggro)
                    self.assertEqual(santa.stats.aggro, 6)
                    player = Player(self.cid)
                    fighter = player.combat
                    fighter.present = lambda room: True
                    fighter.preparing = lambda: False
                    fighter.ap_max = 100
                    direction = 1 if santa.cell % rc.room.loc.width < rc.room.loc.width // 2 else -1
                    fighter.cell = santa.cell + 7 * direction
                    rc.room.players[player] = 0
                    rc.acquire_entry_targets(fighter)
                    self.assertIsNone(santa.target)
                    santa.think(rc, 100)
                    self.assertIsNone(santa.target)
                    fighter.cell -= direction
                    santa.think(rc, 101)
                    self.assertIs(santa.target, fighter)
                    self.assertTrue(all(m.target is None for m in rc.mobs.values() if m is not santa))
                    self.assertIn(('lch', {'enemy': santa.eid}), player.frames)
        asyncio.run(exercise())

    def test_field_busy_only_for_attacks_on_this_mob_or_its_cell(self):
        mob = SimpleNamespace(target=None, aim=None, spit_target=None, cell=123)
        player = SimpleNamespace(aim=None, strike=None)
        rc = SimpleNamespace(fighters=lambda: [player])
        for action in ('aim', 'strike'):
            setattr(player, action, object())
            for target, cell, expected in ((object(), 123, False), (None, 124, False),
                                            (mob, 123, True), (None, 123, True)):
                player.pending_attack = (target, cell)
                self.assertEqual(runtime.camps._busy(rc, mob), expected)
            setattr(player, action, None)
            self.assertFalse(runtime.camps._busy(rc, mob))

    def test_one_elf_per_mine_only_replaces_an_idle_miner(self):
        import production
        mines = runtime.camps.MINES
        floors = [loc for mine in mines.values() for loc in mine.floors]
        import mobs
        self.assertEqual(len(floors), 23)
        self.assertEqual(len(set(floors)), 23)
        self.assertTrue(set(floors).isdisjoint({116, 612, 767, 1011, 1217, 1248, *production.ORE_ROCKS}))
        self.assertEqual({m for mine in mines.values() for m in mine.miners},
                         {838, 839, 840, 841, 930, 931})
        for mine in mines.values():
            for kind in mine.miners:
                self.assertIn(2258, mobs.independent_loot(kind))
        self.assertTrue(mines.keys().isdisjoint(mansion.CAMP_SANTA_PROFILES))

        async def exercise():
            fields = self.rt.field_camps
            fields._index()
            for key, mine in mines.items():
                for loc in mine.floors:
                    candidates = fields._candidates(key, loc)
                    expected = sum(t in mine.miners for _, t in world.location(loc).spawns)
                    self.assertGreaterEqual(expected, 2)
                    self.assertEqual(len(candidates), expected, loc)
                    for rc, miner in candidates.values():
                        self.assertIn(miner.type_id, mine.miners)
                        with patch.object(miner, 'target', object()):
                            self.assertNotIn(miner.home, fields._candidates(key, loc))
            fields.tick(self.now + 2100)
            for key, mine in mines.items():
                rc, elf = fields.live[key]
                self.assertIn(rc.room.loc.id, mine.floors)
                self.assertIn(elf.replaced_mob.type_id, mine.miners)
                self.assertEqual(elf.level, {613: 8, 614: 16, 615: 18}[key])
                self.assertEqual(sum(m.type_id in mine.miners for m in rc.mobs.values()),
                                 sum(t in mine.miners for _, t in rc.room.loc.spawns) - 1)
                self.assertEqual(sum(hasattr(m, 'camp_santa') for m in rc.mobs.values()), 1)
        asyncio.run(exercise())

    def test_mine_elf_rewards_and_miner_return(self):
        async def exercise():
            fields = self.rt.field_camps
            fields.tick(self.now)
            for key, mine in runtime.camps.MINES.items():
                rc, elf = fields.live[key]
                miner = elf.replaced_mob
                elf.blueprint_killer_level = elf.loot_level = elf.level
                elf.xp_ledger = {101: [20], self.cid: [100]}
                elf._loot_quest_killer = SimpleNamespace(is_player=True, level=elf.level, sess=self.player)
                elf._loot_factors_ready = False
                elf.alive = False
                with patch.object(rc, 'quest_wants', return_value=frozenset()):
                    rc.materialize_loot(elf)
                    rc.materialize_loot(elf)
                rows = [self.store.item(u) for u in rc.loot[elf.cell].uniqs]
                self.assertCountEqual([row['type_id'] for row in rows], [6944, 6949, 6954])
                self.assertEqual(elf.toy_owner, self.cid)
                self.assertFalse(fields.schedule.current(key).active)
                runtime.camps.restore(rc, elf, killed=True)
                runtime.camps._return(rc, miner)
                self.assertIs(rc.mobs[miner.eid], miner)
                self.assertTrue(miner.alive)
                self.assertNotIn(elf.eid, rc.mobs)
        asyncio.run(exercise())

    def test_default_release_elf_routes(self):
        async def exercise():
            fields = self.rt.field_camps
            fields._index()
            for camp, level in zip((80, 81, 84, 85, 88, 92, 93, 98, 132, 168, 263),
                                   (2, 4, 6, 8, 10, 12, 14, 16, 18, 18, 18), strict=True):
                self.assertEqual(mansion.CAMP_SANTA_PROFILES[camp].level, level)
                self.assertEqual(len(fields.locations[camp]), 8)
                for loc in fields.locations[camp]:
                    self.assertNotEqual(camp, loc)
                    cell = world.cell_of(loc) or world.unpack(loc)
                    self.assertEqual(world.location_at(*cell), loc)
                    self.assertTrue(fields._candidates(camp, loc), (camp, loc))
            fields.tick(ny.OPEN - 1)
            self.assertFalse(fields.live)
            fields.tick(ny.midnight(2027, 1, 26) + 0.5)
            self.assertEqual(set(fields.live), set(runtime.camps.FIELD_PROFILES))
            fields.tick(ny.CLOSE)
            self.assertFalse(fields.live)

        with patch.dict(ny.os.environ):
            for key in list(ny.os.environ):
                if key.startswith('LAVA_NY27_'):
                    del ny.os.environ[key]
            asyncio.run(exercise())

    def test_field_return_in_all_camps(self):
        import battle_balance
        import names
        import server

        async def exercise():
            fields = self.rt.field_camps
            fields.tick(self.now)
            self.now += 2100
            with patch.object(runtime.camps.log, 'exception', side_effect=AssertionError):
                fields.tick(self.now)
                self.now += 1
                fields.tick(self.now)
            self.assertEqual(set(fields.live), set(runtime.camps.FIELD_PROFILES))
            for camp, (rc, santa) in list(fields.live.items()):
                profile = runtime.camps.FIELD_PROFILES[camp]
                self.assertEqual((santa.level, santa.hp, santa.stats.armor, santa.stats.weapon_type_id),
                                 (profile.level, profile.hp, profile.armor, profile.gun))
                self.assertIn(santa.type_id, (2430, 2432, 2434))
                self.assertEqual(world.mob_types()[santa.type_id][2], 'mob-m15')
                fighter = SimpleNamespace(rc=rc, after_npc_info=lambda eid: None)
                fighter.mob_info = lambda eid: combat.Fighter.mob_info(fighter, eid)
                viewer = SimpleNamespace(room=rc.room, loc=rc.room.loc, combat=fighter, send=self.player.send)
                server.Session.send_npc_info(viewer, santa.eid)
                cmd, frame = self.player.frames.pop()
                self.assertEqual((cmd, frame['res'], names.text(frame['name']), frame['lvl']),
                                 ('userInfo', santa.type_id, 'Злобный Эльф', profile.level))
                self.assertEqual(names.text(santa.type_id), 'Злобный Эльф')
                self.assertIsNotNone(battle_balance.mob_mode(santa.stats, 4))
                self.assertTrue(santa.weapon_oid())
                self.assertNotIn(santa, rc.bosses)
                self.assertNotIn(santa.replaced_mob.eid, rc.room.npcs)
                self.assertIn(santa.eid, rc.room.npcs)
                self.assertNotEqual(santa.eid, santa.replaced_mob.eid)
            rc, santa = fields.live[85]
            old = santa.replaced_mob
            santa.target = object()
            self.now += 1800
            others = list(fields.live.values())
            fields.tick(self.now)
            self.assertEqual(set(fields.live), {85})
            for other, expired in others:
                if expired is santa:
                    continue
                original = expired.replaced_mob
                self.assertIs(other.mobs[original.eid], original)
                self.assertEqual(other.room.npcs[original.eid].type_id, original.type_id)
                self.assertTrue(original.alive)
                self.assertNotIn(expired.eid, other.mobs)
            santa.target = None
            fields.tick(self.now)
            self.assertIs(rc.mobs[old.eid], old)
            self.assertTrue(old.alive)
            self.assertNotIn(santa.eid, rc.room.npcs)
            self.assertNotIn(85, fields.live)
            self.assertEqual(set(fields.live), set(runtime.camps.FIELD_PROFILES) - {85})
            self.now += 2100
            fields.tick(self.now)
            self.now += 1
            fields.tick(self.now)
            self.assertEqual(len(fields.live), 14)
            rc, santa = fields.live[85]
            old = santa.replaced_mob
            loop = asyncio.get_running_loop()
            with patch.object(loop, 'call_later', wraps=loop.call_later) as later:
                rc.kill(santa, None)
                rc.corpse_gone(santa, [])
                rc.corpse_gone(santa, [])
            delayed = [c.args for c in later.call_args_list if c.args[1] is runtime.camps._return]
            self.assertEqual(delayed, [(combat.RESPAWN_DELAY, runtime.camps._return, rc, old)])
            self.assertFalse(old.alive)
            self.assertNotIn(old.eid, rc.room.npcs)
            self.assertNotIn(santa.eid, rc.mobs)
            fields.tick(self.now)
            self.assertNotIn(85, fields.live)
            with patch.object(rc, 'respawn', wraps=rc.respawn) as respawn:
                for _ in range(2):
                    runtime.camps._return(rc, old)
                respawn.assert_called_once_with(old)
            self.assertTrue(old.alive)
            self.assertEqual(rc.room.npcs[old.eid].type_id, old.type_id)
        asyncio.run(exercise())

    def test_field_restart_and_viewer_replacement(self):
        async def exercise():
            fields = self.rt.field_camps
            fields.tick(self.now)
            self.now += 2100
            fields.tick(self.now)
            self.now += 1
            fields.tick(self.now)
            restarted = runtime.Runtime(self.map, rooms.Rooms(world.mob_types()), self.rt.online, self.store)
            fresh = restarted.field_camps
            fresh.tick(self.now + 10)
            self.assertEqual(fresh.states, fields.states)
            self.assertEqual(set(fresh.live), set(fields.live))
            for camp, (rc, santa) in fresh.live.items():
                previous = fields.live[camp][1]
                self.assertEqual(santa.replaced_mob.type_id, previous.replaced_mob.type_id)
                self.assertEqual(santa.home, previous.home)
                self.assertEqual(sum(hasattr(m, 'camp_santa') for m in rc.mobs.values()), 1)
            rc, santa = fresh.live[80]
            old = santa.replaced_mob
            viewer = self.player
            viewer.combat.aim = viewer.combat.strike = None
            viewer.pos = old.home
            viewer.send_npc_info = lambda eid: viewer.frames.append(('info', eid))
            rc.room.players[viewer] = 0
            self.now += 1800
            fresh.tick(self.now)
            self.assertNotIn(80, fresh.live)
            self.assertEqual([cmd for cmd, _ in viewer.frames], ['lch', 'lch', 'info'])
            self.assertEqual(viewer.frames[0][1]['lostUser'], santa.eid)
            self.assertEqual(viewer.frames[1][1]['newUser'], old.eid)
            self.assertEqual(viewer.frames[2][1], old.eid)
            self.assertEqual(rc.room.npcs[old.eid].cell, old.cell)
            viewer.frames.clear()
            fresh.locations[80] = {rc.room.loc.id}
            self.now += 2100
            fresh.tick(self.now)
            new = fresh.live[80][1]
            self.assertEqual(viewer.frames[0][1]['lostUser'], new.replaced_mob.eid)
            self.assertEqual(viewer.frames[1][1]['newUser'], new.eid)
            self.assertEqual(viewer.frames[2][1], new.eid)
            fresh.tick(ny.CLOSE)
            self.assertFalse(fresh.live)
        asyncio.run(exercise())

    def test_shared_field_santa_bag(self):
        import copy
        import mobs

        async def exercise():
            schedule = self.rt.camp_schedule
            room = self.rt.rooms.get(87)
            rc = room.combat = combat.RoomCombat(room, self.store)
            state = schedule.load(self.now)[85]
            cell = next(iter(rc.mobs.values())).home
            self.store.take_quest(self.cid, 19548, {'obj_num': [0, 0]}, False)
            for scanner, gap in ((1, 0), (2, 0), (4, 4), (4, 5)):
                if scanner == 2:
                    self.assertEqual(mansion.credit(self.store, self.cid, 0, 0), 1)
                before_mask = mansion.progress(self.store, self.cid, 0)
                self.now = state.deadline
                active = schedule.spawn_due(state, self.now, {87: [cell]})
                mob = mobs.Mob(99999, 2430, cell)
                mob.stats = copy.copy(mob.stats)
                mob.stats.role, mob.stats.level = 'mob', 8
                mob.camp_santa = active
                mob.alive = False
                mob.blueprint_killer_level = 8
                mob.loot_level = 8 + gap
                mob.xp_ledger = {101: [300], self.cid: [340]}
                mob._loot_quest_killer = SimpleNamespace(is_player=True, level=8, sess=self.player)
                mob._loot_factors_ready = False
                duplicate = copy.copy(mob)
                before = set(rc.loot[cell].uniqs) if cell in rc.loot else set()
                with patch.object(combat.effects, 'multiplier', return_value=scanner), \
                        patch.object(rc, 'quest_wants', return_value=frozenset()), \
                        patch.object(mobs, 'loot_for', side_effect=AssertionError('ordinary loot')), \
                        patch.object(mansion, 'camp_santa_loot', wraps=mansion.camp_santa_loot) as roll:
                    if scanner == 1:
                        with patch.object(self.store, 'lay_down', side_effect=RuntimeError('test rollback')):
                            with self.assertRaises(RuntimeError):
                                rc.materialize_loot(mob)
                        self.assertEqual(schedule.current(85), active)
                        self.assertEqual(arena.gifts(self.store, self.cid, 0), 0)
                        self.assertFalse(self.player.frames)
                        roll.reset_mock()
                    rc.materialize_loot(mob)
                    rc.materialize_loot(mob)
                    rc.materialize_loot(duplicate)
                    self.assertEqual(roll.call_count, int(gap < 5))
                self.assertEqual(mansion.progress(self.store, self.cid, 0), before_mask)
                self.assertEqual(arena.gifts(self.store, self.cid, 0), before_mask.bit_count())
                self.assertFalse(self.player.frames)
                state = schedule.current(85)
                self.assertFalse(state.active)
                self.assertEqual(state.revision, active.revision + 1)
                new = set(rc.loot[cell].uniqs) - before
                rows = [self.store.item(uniq) for uniq in new]
                if scanner != 1 and gap < 5:
                    self.assertCountEqual([r['type_id'] for r in rows], [6944, 6949, 6954])
                    continue
                self.assertEqual(len(rows), 5 if gap < 5 else 0)
                if gap < 5:
                    counts = {r['type_id']: r['count'] for r in rows}
                    self.assertEqual(set(counts), {6944, 6949, 6954, 3156, 3157})
                    self.assertEqual((counts[3156], counts[3157]), (1, 1))
                    toys = [r for r in rows if r['type_id'] in ny.CAMP_TOYS]
                    viewer = SimpleNamespace(store=self.store, sess=SimpleNamespace(char_id=101),
                                             rc=rc, cell=cell, loot=cell)
                    viewer.sess.loc = room.loc
                    visible = combat.Fighter.session_items(viewer)
                    self.assertFalse(any(r['type_id'] in ny.CAMP_TOYS for r in visible))
                    self.assertTrue({6944, 6949, 6954} <= {r['type_id'] for r in visible})
                    with self.assertRaises(ValueError):
                        self.store.pick_up([r['uniq'] for r in rows], 101, 2048)
                    viewer.sess.char_id = self.cid
                    visible = combat.Fighter.session_items(viewer)
                    self.assertTrue({r['uniq'] for r in toys} <= {r['uniq'] for r in visible})
                self.assertTrue(all(r['char_id'] == 0 for r in rows))
                if gap < 5:
                    import inventory
                    self.store.pick_up([r['uniq'] for r in toys], self.cid, inventory.BAG)
                    self.assertTrue(all(self.store.item(r['uniq'])['char_id'] == self.cid for r in toys))
                    rc.loot[cell].uniqs[:] = [u for u in rc.loot[cell].uniqs if u not in {r['uniq'] for r in toys}]
        asyncio.run(exercise())

    def test_field_deadline_survives_database_reopen(self):
        import accounts
        import os
        import tempfile
        from contextlib import closing
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'santas.sqlite')
            with closing(accounts.Store(path)) as store:
                clock = runtime.camps.Schedule(store)
                states = clock.load(self.now)
                first = states[80]
                states[80] = clock.spawn_due(first, first.deadline, {82: [123]})
            with closing(accounts.Store(path)) as store:
                self.assertEqual(runtime.camps.Schedule(store).load(first.deadline+20), states)

    def test_field_kill_restart_rollback_and_season_end(self):
        import storage
        clock = self.rt.camp_schedule
        self.assertEqual(clock.load(ny.OPEN-1), {})
        first = clock.load(self.now)[168]
        patrol = next(loc for loc, rows in world.placements().items()
                      if any(row.get('patrol') == 168 for row in rows))
        active = clock.spawn_due(first, first.deadline, {patrol: [77]})
        self.assertEqual(active.location, patrol)
        killed = first.deadline+10
        with self.assertRaises(ValueError), storage.atomic(self.store.db):
            clock.finish(active, killed, killed=True)
            raise ValueError('cancel settlement')
        self.assertEqual(clock.current(168), active)
        with patch.object(clock.rng, 'randint', return_value=1500) as roll:
            next_spawn = clock.finish(active, killed, killed=True, in_combat=True)
            roll.assert_called_once_with(1500, 2100)
        self.assertEqual(next_spawn.deadline, killed+1500)
        self.assertEqual(clock.load(killed+1)[168], next_spawn)
        self.assertIsNone(clock.spawn_due(next_spawn, ny.CLOSE, {patrol: [77]}))
        self.assertEqual(clock.load(ny.CLOSE), {})

    def test_solo_season_blocks_even_previously_enabled_patrol_and_pending_offers(self):
        self.assertIsNone(self.rt.position(self.now))
        blocked = 'Групповые испытания недоступны.'
        for route in ('guard', 'frost'):
            self.player.group = SimpleNamespace(
                leader=self.cid, ny_offer=(route, self.cid, self.now + 30, {self.cid}))
            self.assertEqual(self.rt.invite(self.player, route, self.now), blocked)
            for action in ('да', 'старт'):
                self.assertEqual(self.rt.command(self.player, [action]), blocked)
            self.assertEqual(self.rt.launch(route, [self.player], self.now), blocked)

    def test_map_packets_and_party(self):
        self.enterContext(patch.object(runtime, 'GROUP_ENCOUNTERS', True))
        members = [self.player, Player(self.cid+1), Player(self.cid+2)]
        party = SimpleNamespace(leader=self.cid, members=[s.char_id for s in members])
        far = Player(99, 6000)
        for s in members+[far]:
            s.group = party
            self.rt.online.by_char[s.char_id] = s
            self.map.seen[s] = set()
            self.map.told[s] = set()
        with patch.object(self.store, 'quest_done', return_value=True) as db:
            self.rt.heartbeat()
            self.now += 20
            self.rt.heartbeat()
            self.rt.info(self.player)
            db.assert_not_called()
            self.assertFalse(far.frames)
            self.assertEqual([cmd for cmd, _ in self.player.frames],
                             ['newUser', 'userMove', 'userMove', 'userInfo_Player'])
            self.assertEqual(self.player.frames[2][1]['dx'], 5974)
            self.player.x = 5974
            self.rt.invite(self.player, 'frost', self.now)
            for s in members[1:]:
                self.rt.command(s, ['да'])
            with patch.object(self.rt, 'launch') as launch:
                members[2].account = self.player.account
                self.rt.command(self.player, ['старт'])
                launch.assert_not_called()
                members[2].account = {'id': self.cid+2}
                self.rt.command(self.player, ['старт'])
                launch.assert_called_once()
                self.assertIsNone(self.rt.position(self.now))

    def test_quota_and_exchange(self):
        import ny27_quests
        import storage
        with storage.atomic(self.store.db):
            self.assertIsNone(self.reserve_dose(self.cid, 60100))
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as execute:
            msg = ledger.quota(self.store.db, self.cid)
            execute.assert_called_once()
        self.assertIn('HP 2/24', msg)
        self.now = ny.CLOSE - 1
        with patch.dict(ny.os.environ, {'LAVA_NY27_EXCHANGE': '1'}):
            self.assertIsNotNone(ny27_quests.ExchangeWindow.slot(None))
            self.now = ny.EXCHANGE_END
            self.assertIsNone(ny27_quests.ExchangeWindow.slot(None))

    def test_daily_account_turn_in(self):
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'DailyPeer', 0, '1')
        for cid in (self.cid, peer):
            for i in range(10):
                self.assertEqual(mansion.credit(self.store, cid, (1 << i)-1, i), (2 << i)-1)
        self.assertIn('сданы', arena.turn_in(self.store, self.cid, 12))
        self.assertIn('аккаунте', arena.turn_in(self.store, peer, 12))
        self.assertIsNone(mansion.credit(self.store, peer, 0, 0))
        self.now += 86400
        self.assertEqual(mansion.credit(self.store, peer, 0, 0), 1)

    def test_gifts(self):
        for i in range(10):
            self.assertEqual(mansion.credit(self.store, self.cid, (1 << i)-1, i), (2 << i)-1)
            if i == 8:
                self.assertIn('Нужно', arena.turn_in(self.store, self.cid, 12))
        self.assertIn('сданы', arena.turn_in(self.store, self.cid, 12))
        self.assertIn('Нужно', arena.turn_in(self.store, self.cid, 12))
        self.assertIsNone(mansion.credit(self.store, self.cid, 0, 0))
        self.now += 86400
        self.assertIsNone(mansion.credit(self.store, self.cid, 511, 9))
        self.assertEqual(mansion.credit(self.store, self.cid, 0, 0), 1)

    def test_real_fighter(self):
        async def exercise():
            import server
            s = server.Session(object(), 'local')
            s.char_id, s.char = self.cid, self.s.char
            s.inv.store = self.store
            s.send = self.s.send
            s.skill_level = lambda: 12
            fight = arena.Fight(self.rt, 'guard', [s, Player(75), Player(76)], self.now)
            room = self.rt.rooms.get(fight.key)
            room.ny_fight = fight
            s.room, s.loc, s.pos = room, room.loc, 95*room.loc.width+22
            room.players[s] = True
            rc = combat.room_combat(room, self.store)
            s.combat.regen_at = combat.now()+100
            fight.spawn(rc)
            fight.started = True
            rc._step()
            self.assertIs(fight.mob.target, s.combat)
            self.assertTrue(any(c == 'userInfo_Mob' or p.get('name') == 8200102
                                for c, p in self.frames))
            rc.apply_damage(s.combat, fight.mob, 100000, 100000)
            rc.kill(fight.mob, s.combat)
            self.assertEqual(arena.gifts(self.store, self.cid, 0), 0)
            fight.finish(room)
            boss = arena.Fight(self.rt, 'frost', [self.player, Player(75), Player(76)], self.now)
            room.ny_fight = boss
            boss.started = True
            boss.spawn(rc)
            boss.mob.sp = 0
            boss.step(rc, combat.now())
            self.assertTrue(any(p.get('ny_color') == 0xff0000 for c, p in self.frames))
            s.pos += 6
            boss.step(rc, combat.now()+4)
            self.assertIsNone(boss.frost.cast_at)
            boss.finish(room)
        asyncio.run(exercise())

    def test_room_combat(self):
        async def exercise():
            for route in ['guard', 'frost']:
                players = [self.player, Player(75), Player(76)]
                fight = arena.Fight(self.rt, route, players, self.now)
                room = self.rt.rooms.get(fight.key)
                room.ny_fight = fight
                rc = combat.room_combat(room, self.store)
                fight.spawn(rc)
                mob = fight.mob
                self.assertIn(mob.eid, room.npcs)
                self.assertEqual(mob.level, 12)
                self.assertIsNone(combat.shot_wall(room.loc, mob.cell, 95*room.loc.width+22))
                fighter = SimpleNamespace(sess=self.player, is_player=True)
                self.assertTrue(rc.apply_damage(fighter, mob, mob.hp, mob.sp))
                room.players[self.player] = 0
                rc.kill(mob, fighter)
                rc.kill(mob, fighter)
                self.assertNotIn(mob.eid, rc.mobs)
                self.assertEqual(arena.gifts(self.store, self.cid, 0), 0)
            self.assertEqual(set(ledger.pending(self.store, self.cid)), {'group'})
        asyncio.run(exercise())


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(RuntimeTests)
