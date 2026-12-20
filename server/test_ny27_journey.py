"""Drive actual session handlers without a client, system clock changes or a live database."""
import asyncio
from unittest.mock import patch

import new_year as ny
import ny27_arena as arena
import ny27_runtime as runtime
import ny27_store as ledger
import rooms
import test_new_year as base
import world


class Journey(base.ShopFixture):
    def setUp(self):
        super().setUp()
        import server
        self.server = server
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_QUESTS': '1',
                                                    'LAVA_NY27_PATROL': '1'}))
        self.rt = runtime.Runtime(rooms.GlobalMapRoom(5), rooms.Rooms(world.mob_types()),
                                  rooms.Directory(), self.store)
        self.enterContext(patch.multiple(server, ROOMS=self.rt.rooms, NY=self.rt,
                                         ONLINE=self.rt.online, GMAP=self.rt.map,
                                         PARTIES=server.party.Parties(self.rt.online)))

    def player(self, cid, rescued=True):
        import progression
        s = self.server.Session(object(), 'local')
        s.char_id = cid
        s.active = self.store.character(cid)
        s.account = {'id': s.active['account_id']}
        s.char = progression.Character.load(self.store, cid)
        for skill in s.char.skill:
            skill[0] = 10
        s.send = lambda cmd, **p: self.frames.append((cmd, p))
        s.gx, s.gy = world.cell_of(41)
        s.loc = world.location(arena.OASIS)
        s.pos = 90 * s.loc.width + 27
        if rescued:
            if not self.store.quest_done(cid, 19511):
                self.store.finish_quest(-1, cid, 19511)
        else:
            s.loc = world.location(41)
            s.pos = 60 * s.loc.width + 29
        s.enter_location()
        s.cmd_lenter({})
        return s

    def test_certificate_chat_after_relogin(self):
        async def exercise():
            self.assertEqual(self.buy(ny.CERTIFICATE), 0)
            ch = self.s.char
            ch.spec[:4] = [[0, 0, 1250] for _ in range(4)]
            ch.spec_slots, ch._spec_slots_dirty = 4, True
            ch.save(self.store)
            s = self.player(self.cid)
            self.now = ny.EXPIRY
            s.cmd_userMsg({'entry': '/нг купон'})
            self.assertEqual(self.store.spec_slots(self.cid), 4)
            s.cmd_userMsg({'entry': '/нг купон да'})
            self.assertEqual(self.store.spec_slots(self.cid), 5, self.frames[-3:])
            self.assertEqual(s.character().spec_cost(), (0, 0))
            self.assertEqual(self.store.money(self.cid)[1], 7000)
        asyncio.run(exercise())

    def test_solo_round_trip(self):
        async def exercise():
            s = self.player(self.cid)
            s.cmd_userMsg({'entry': '/нг санты'})
            self.assertEqual(s.loc.id, arena.ARENA, self.frames[-1:])
            s.cmd_lenter({})
            fight = s.room.ny_fight
            rc = s.combat.rc
            for i in range(10):
                fight.next_spawn = 0
                rc._step()
                mob = fight.mob
                self.assertIsNotNone(mob)
                self.assertTrue(rc.apply_damage(s.combat, mob, mob.hp, mob.sp))
                rc.kill(mob, s.combat)
                self.assertEqual(arena.gifts(self.store, self.cid, 0), i+1)
            self.assertTrue(fight.done)
            s.cmd_userMsg({'entry': '/нг выход'})
            s.cmd_lenter({})
            self.assertEqual(s.loc.id, arena.OASIS)
            self.assertNotIn(fight.key, self.rt.rooms.rooms)
            s.cmd_userMsg({'entry': '/нг сдать'})
            self.assertIn('santas', ledger.pending(self.store, self.cid))
            for _ in range(2):
                s.cmd_userMsg({'entry': '/нг приз santas курочка'})
            self.assertEqual([r['type_id'] for r in s.inv.rows()], [60101])
        asyncio.run(exercise())

    def group(self):
        team = [self.player(self.cid)]
        party = self.server.party.Party(self.cid)
        for i in (1, 2):
            aid, _ = self.store.register(f'team-{i}', 'test-only')
            cid, _ = self.store.create_character(aid, f'Teammate{i}', 0, '1')
            self.assertTrue(cid)
            party.members.append(cid)
            team.append(self.player(cid))
        for s in team:
            self.server.PARTIES.by_char[s.char_id] = party
        return team

    def start_group(self, team, frost):
        leader = team[0]
        if frost:
            for s in team:
                s.leave_room()
                s.on_map = True
                s.gx, s.gy = 5973, 1726
                self.rt.map.enter(s)
            self.rt.heartbeat()
            leader.cmd_getInfo({'id': runtime.PID})
            leader.intercept(runtime.PID)
        else:
            leader.cmd_userMsg({'entry': '/нг страж'})
        for s in team[1:]:
            s.cmd_userMsg({'entry': '/нг да'})
        leader.cmd_userMsg({'entry': '/нг старт'})
        for s in team:
            self.assertEqual(s.loc.id, arena.ARENA, self.frames[-1:])
            s.cmd_lenter({})
            self.assertIs(s.room, leader.room)
        rc = leader.combat.rc
        rc._step()
        return rc

    def test_interception_and_return(self):
        async def exercise():
            team = self.group()
            rc = self.start_group(team, True)
            fight = rc.room.ny_fight
            self.assertTrue(self.rt.bot.busy)
            mob = fight.mob
            rc.apply_damage(team[2].combat, mob, 1, 1)
            rc.apply_damage(team[0].combat, mob, mob.hp // 10, 0)
            rc.apply_damage(team[1].combat, mob, mob.hp, mob.sp)
            rc.kill(mob, team[1].combat)
            self.assertFalse(self.rt.bot.busy)
            for s in team:
                self.assertEqual('group' in ledger.pending(self.store, s.char_id), s != team[2])
                s.cmd_userMsg({'entry': '/нг выход'})
                s.cmd_lenter({})
                self.assertEqual(s.loc.id, world.location_at(5973, 1726))
            self.assertNotIn(fight.key, self.rt.rooms.rooms)
        asyncio.run(exercise())

    def test_guard_shutdown(self):
        async def exercise():
            team = self.group()
            rc = self.start_group(team, False)
            fight = rc.room.ny_fight
            self.assertEqual(fight.route, 'guard')
            self.now = ny.CLOSE
            rc._step()
            self.assertTrue(fight.done)
            self.assertFalse(rc.mobs)
            for s in team:
                self.assertFalse(ledger.pending(self.store, s.char_id))
                s.cmd_userMsg({'entry': '/нг выход'})
                s.cmd_lenter({})
                self.assertEqual(s.loc.id, arena.OASIS)
        asyncio.run(exercise())

    def test_rescue_reveals_frost_after_commit(self):
        async def exercise():
            import quests
            s = self.player(self.cid, rescued=False)
            ids = {npc.type_id: eid for eid, npc in s.room.npcs.items()}
            frost, tree = ids[2435], ids[6538]
            def appearances():
                return sum(cmd == 'lch' and p.get('newUser') == frost for cmd, p in self.frames)
            self.assertEqual(appearances(), 0)
            s.cmd_q_st(dict(mob=tree, q_idx=quests.given_by(6538).index(19511)))
            qid = self.store.quests(self.cid)[0]['q_id']
            s.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))
            self.assertEqual(appearances(), 0)
            for _ in range(20):
                quests.kill_progress(self.store, self.cid, 291, mandarin=True)
            s.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))
            self.assertTrue(self.store.quest_done(self.cid, 19511))
            self.assertEqual(appearances(), 1)
        asyncio.run(exercise())

    def test_threat_and_load_timeout(self):
        async def exercise():
            import combat
            team = self.group()
            rc = self.start_group(team, False)
            fight, mob = rc.room.ny_fight, rc.room.ny_fight.mob
            first = mob.target
            other = next(s.combat for s in team if s.combat is not first)
            rc.apply_damage(first, mob, 100, 0)
            rc.apply_damage(other, mob, 120, 0)
            rc.after_hostile(other, mob)
            self.assertIs(mob.target, first)
            fight.step(rc, combat.now()+3.1)
            self.assertIs(mob.target, first)
            rc.apply_damage(other, mob, 10, 0)
            fight.step(rc, combat.now()+6.2)
            self.assertIs(mob.target, other)
            fight.finish(rc.room)
            for s in team:
                s.cmd_userMsg({'entry': '/нг выход'})
                s.cmd_lenter({})
            leader = team[0]
            leader.cmd_userMsg({'entry': '/нг санты'})
            room = self.rt.rooms.rooms[leader.ny_key]
            room.ny_fight.check_loaded(room)
            leader.cmd_lenter({})
            leader.cmd_lenter({})
            self.assertEqual(leader.loc.id, arena.OASIS)
            self.assertNotIn(room.key, self.rt.rooms.rooms)
        asyncio.run(exercise())

    def test_disconnect_at_nine_and_resume(self):
        async def exercise():
            s = self.player(self.cid)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            fight = s.room.ny_fight
            rc = s.combat.rc
            for _ in range(9):
                fight.next_spawn = 0
                rc._step()
                mob = fight.mob
                rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                rc.kill(mob, s.combat)
            with patch.object(self.server.outbound, 'close_writer'):
                s.close(force=True)
            saved = self.store.character(self.cid)
            self.assertEqual(saved['loc'], arena.OASIS)
            self.assertNotIn(fight.key, self.rt.rooms.rooms)
            self.assertEqual(arena.gifts(self.store, self.cid, 0), 9)
            self.assertFalse(ledger.pending(self.store, self.cid))
            s = self.player(self.cid)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            rc = s.combat.rc
            rc._step()
            mob = s.room.ny_fight.mob
            rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
            rc.kill(mob, s.combat)
            self.assertEqual(arena.gifts(self.store, self.cid, 0), 10)
            self.assertTrue(s.room.ny_fight.done)
        asyncio.run(exercise())

    def test_no_repeated_locks_or_free_snowflakes(self):
        import ny27_rewards as rewards
        with patch.object(ledger, 'account', wraps=ledger.account) as lock:
            rewards.award(self.store, self.cid, 12, 'guard')
            lock.assert_called_once_with(self.store.db, self.cid)
        rewards.award(self.store, self.cid, 12, 'frost')
        rewards.award(self.store, self.cid, 12, 'santas')
        aid = self.store.character(self.cid)['account_id']
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid)), 1)
        self.assertEqual(set(ledger.pending(self.store, self.cid)), {'group', 'santas'})

    def test_defeat_releases_patrol_without_rewards(self):
        async def exercise():
            team = self.group()
            rc = self.start_group(team, True)
            fight = rc.room.ny_fight
            mob = fight.mob
            rc.apply_damage(team[0].combat, mob, 5, 0)
            for s in team:
                with patch.object(s.combat, 'drop_on_death') as drop:
                    s.combat.apply_damage(100000, 100000)
                    rc.kill(s.combat, mob)
                    drop.assert_not_called()
            rc._step()
            self.assertTrue(fight.done)
            self.assertFalse(self.rt.bot.busy)
            self.assertIsNone(self.rt.position(self.now))
            self.assertEqual(self.rt.position(self.now + 600), (5973, 1726, 0))
            for s in team:
                self.assertFalse(ledger.pending(self.store, s.char_id))
        asyncio.run(exercise())

    def test_entry_cutoff_still_allows_turn_in(self):
        async def exercise():
            s = self.player(self.cid)
            self.now = ny.LAST_ENTRY
            s.cmd_userMsg({'entry': '/нг санты'})
            self.assertEqual(s.loc.id, arena.OASIS)
            day = ledger.day_of(self.now)
            for _ in range(10):
                arena.collect(self.store, self.cid, day)
            s.cmd_userMsg({'entry': '/нг сдать'})
            self.assertIn('santas', ledger.pending(self.store, self.cid))
            self.now = ny.CLOSE
            self.assertEqual(arena.collect(self.store, self.cid, day), 0)
        asyncio.run(exercise())

    def test_expired_item_requires_explicit_deletion(self):
        import inventory
        item = self.inv.create(60119)
        oid = inventory.oid_of(item)
        self.now = ny.EXPIRY
        self.assertIsNotNone(self.store.item(item['uniq']))
        self.inv.use_delete(dict(obj=oid))
        self.assertIsNone(self.store.item(item['uniq']))
        self.assertFalse(self.inv.rows())
        self.inv.use_delete(dict(obj=oid))
        self.assertEqual(self.frames[-1][1]['res'], inventory.RES_NOT_FOUND)


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Journey)
