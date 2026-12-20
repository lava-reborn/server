import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import combat
import new_year as ny
import ny27_arena as arena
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

    def test_map_packets_and_party(self):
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
            self.assertIsNone(ledger.reserve_sale(self.store.db, self.cid, 60105, 1))
        with patch.object(self.store.db, 'execute', wraps=self.store.db.execute) as execute:
            msg = ledger.quota(self.store.db, self.cid)
            execute.assert_called_once()
        self.assertIn('HP 0/5 (+1)', msg)
        self.now = ny.CLOSE
        with patch.dict(ny.os.environ, {'LAVA_NY27_EXCHANGE': '1'}):
            self.assertIsNotNone(ny27_quests.ExchangeWindow.slot(None))
            self.now = ny.EXCHANGE_END
            self.assertIsNone(ny27_quests.ExchangeWindow.slot(None))

    def test_gifts(self):
        for i in range(10):
            self.assertEqual(arena.collect(self.store, self.cid, 0), i+1)
            if i == 8:
                self.assertIn('Нужно', arena.turn_in(self.store, self.cid, 12))
        self.assertIn('сданы', arena.turn_in(self.store, self.cid, 12))
        self.assertIn('Нужно', arena.turn_in(self.store, self.cid, 12))
        self.assertEqual(arena.collect(self.store, self.cid, 0), 0)
        self.now += 86400
        self.assertEqual(arena.collect(self.store, self.cid, 0), 0)
        self.assertEqual(arena.collect(self.store, self.cid, 1), 1)

    def test_real_fighter(self):
        async def exercise():
            import server
            s = server.Session(object(), 'local')
            s.char_id, s.char = self.cid, self.s.char
            s.inv.store = self.store
            s.send = self.s.send
            fight = arena.Fight(self.rt, 'santas', [s], self.now)
            room = self.rt.rooms.get(fight.key)
            room.ny_fight = fight
            s.room, s.loc, s.pos = room, room.loc, 95*room.loc.width+22
            room.players[s] = True
            rc = combat.room_combat(room, self.store)
            s.combat.regen_at = combat.now()+100
            rc._step()
            self.assertIs(fight.mob.target, s.combat)
            self.assertTrue(any(c == 'userInfo_Mob' or p.get('name') == 8200101
                                for c, p in self.frames))
            rc.apply_damage(s.combat, fight.mob, 100000, 100000)
            rc.kill(fight.mob, s.combat)
            self.assertEqual(arena.gifts(self.store, self.cid, 0), 1)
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
            for route in ['santas', 'guard', 'frost']:
                players = [self.player]
                if route != 'santas':
                    players += [Player(75), Player(76)]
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
                self.assertEqual(arena.gifts(self.store, self.cid, 0), 1)
            self.assertEqual(set(ledger.pending(self.store, self.cid)), {'group'})
        asyncio.run(exercise())


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(RuntimeTests)
