"""Drive actual session handlers without a client, system clock changes or a live database."""
import asyncio
from unittest.mock import patch

import new_year as ny
import ny27_arena as arena
import ny27_mansion as mansion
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
        self.enterContext(patch.multiple(server, NY_TEST_COMMANDS=True, ROOMS=self.rt.rooms, NY=self.rt,
                                         ONLINE=self.rt.online, GMAP=self.rt.map,
                                         PARTIES=server.party.Parties(self.rt.online)))

    def player(self, cid, rescued=True, at_tree=None):
        import progression
        s = self.server.Session(object(), '127.0.0.1')
        s.char_id = cid
        s.active = self.store.character(cid)
        s.account = {'id': s.active['account_id']}
        s.char = progression.Character.load(self.store, cid)
        for skill in s.char.skill:
            skill[0] = 10
        s.send = lambda cmd, **p: self.frames.append((cmd, p))
        s.gx, s.gy = world.cell_of(41)
        s.loc = world.location(arena.OASIS)
        s.pos = 64 * s.loc.width + 26
        if rescued:
            if not self.store.quest_done(cid, 19511):
                self.store.finish_quest(-1, cid, 19511)
        if (not rescued if at_tree is None else at_tree):
            s.loc = world.location(41)
            s.pos = 60 * s.loc.width + 29
        s.enter_location()
        s.cmd_lenter({})
        return s

    def test_shop_limits_are_private_in_the_same_room(self):
        async def exercise():
            s = self.player(self.cid, at_tree=True)
            peer, _ = self.store.create_character(s.account['id'], 'OtherBuyer', 0, '1')
            other = self.player(peer, at_tree=True)
            self.assertIs(s.room, other.room)
            seen = []
            other.send = lambda cmd, **p: seen.append((cmd, p))
            self.frames.clear()
            import inventory
            import items
            npc = next(i for i, row in s.room.npcs.items() if row.type_id == ny.SNOWMAN)
            s.pos = s.room.npcs[npc].cell - 1
            s.cmd_ss_create(dict(s_type=1, target=npc))
            idx = items.stock_for(ny.SNOWMAN, s.loc.id).index(60100)
            packet = dict(obj=format(idx, 'x'), param=1, s_status=inventory.UPD_BUY)
            for _ in range(3):
                s.inv.ss_upd(packet)
            for left, wait in [(3660, '1 ч 1 мин'), (59, 'меньше минуты')]:
                self.now = ny.OPEN + 86400 - left
                begin = len(self.frames)
                s.inv.ss_upd(packet)
                self.assertEqual([cmd for cmd, p in self.frames[begin:]], ['cmdAck'])
                self.assertIn(wait, self.frames[-1][1]['ny_reason'])
            self.now = ny.OPEN + 86400
            s.inv.ss_upd(packet)
            self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'][-1], 0)
            self.assertNotIn('userMsg', [cmd for cmd, p in self.frames])
            self.assertFalse(seen)
        asyncio.run(exercise())

    def test_no_season_reminder_on_entry(self):
        async def exercise():
            self.inv.create(60100)
            self.now = ny.EXPIRY - 7 * 86400
            s = self.player(self.cid)
            self.now = ny.EXPIRY - 86400
            s.cmd_lenter({})
            self.assertFalse(self.store.db.execute(
                "SELECT 1 FROM ny27_rewards WHERE char_id=? AND reward LIKE ?",
                (self.cid, 'notice%')).fetchone())
            self.assertNotIn('Новогодние баффы действуют до', str(self.frames))
        asyncio.run(exercise())

    def test_chat_actions_only_in_local_tests(self):
        async def exercise():
            s = self.player(self.cid)
            with patch.object(self.rt, 'command') as dispatch, patch.object(self.server, 'CHEATS', False):
                for flag, peer, effective, gateway in (
                        (False, '127.0.0.1', '127.0.0.1', False),
                        (True, '192.0.2.1', '127.0.0.1', False),
                        (True, '127.0.0.1', '192.0.2.1', False),
                        (True, '127.0.0.1', '127.0.0.1', True),
                        (True, '', '', False)):
                    s.peer_ip, s.effective_ip, s.via_gateway = peer, effective, gateway
                    with patch.object(self.server, 'NY_TEST_COMMANDS', flag):
                        s.cmd_userMsg({'entry': '  /НГ санты'})
                    dispatch.assert_not_called()
                s.peer_ip = s.effective_ip = '::1'
                s.via_gateway = False
                dispatch.return_value = 'ok'
                self.accept_gifts(s)
                s.cmd_userMsg({'entry': '/нг санты'})
                dispatch.assert_called_once_with(s, ['санты'])
        asyncio.run(exercise())

    def test_souvenir_sellers_use_original_spawns(self):
        import events
        import combat
        import ny27_quests
        for loc, tid in ny27_quests.OUTFIT_SELLERS.items():
            room = rooms.Room(world.location(loc), rooms.IdAllocator(), world.mob_types(), loc)
            rc = combat.RoomCombat(room, self.store)
            self.now = ny.midnight(2026, 12, 23)
            events.keep(rc)
            actual = [npc.cell for npc in room.npcs.values() if npc.type_id == tid]
            self.assertEqual(len(actual), 1, loc)
            self.assertIn((actual[0], tid), room.loc.spawns)
            self.now = ny.CLOSE
            events.keep(rc)
            self.assertEqual([npc.cell for npc in room.npcs.values() if npc.type_id == tid], actual)

    def test_souvenir_catalogue(self):
        import barter
        import items
        import inventory
        import ny27_quests
        self.assertEqual(len(items.SOUVENIR_HATS), 16)
        for loc, npc in ny27_quests.OUTFIT_SELLERS.items():
            stock = items.stock_for(npc, loc)
            for tid in items.SOUVENIR_HATS:
                self.assertEqual(stock.count(tid), 1)
        for tid in items.SOUVENIR_HATS:
            p = items.params_of(tid)
            self.assertEqual((p['cost'], p['weight'], p['armor_class'], p['max_break_abs'],
                              p['set_type'], p['exchang'], p['need_attribs_m'], p['need_attribs']),
                             (1500, 10, 0, 500, 0, 1, 4, [5]))
            row = dict(type_id=tid, root=items.root_of(tid))
            self.assertEqual([x for x in inventory.BODY_SLOTS if inventory.fits(row, x)], [inventory.HEAD])
            self.assertFalse(items.acquisition_blocked(tid))
            self.assertTrue(barter.tradable(tid))

    def test_souvenir_transfer_keeps_one_worn_item(self):
        import items
        other, _ = self.store.create_character(self.store.register('hat_owner', 'secret')[0],
                                               'HatOwner', 0, '1')
        hat = self.store.create_item(self.cid, 1010, items.WEAR, brk=413, max_break_cur=500)
        self.assertIsNone(self.store.barter_swap([(hat, other)], []))
        self.assertEqual(self.store.barter_swap([(hat, other)], []), hat['uniq'])
        self.assertFalse(self.store.items_of(self.cid, type_id=1010))
        received, = self.store.items_of(other, type_id=1010)
        self.assertEqual((received['uniq'], received['brk']), (hat['uniq'], 413))

    def test_souvenir_trade_and_room(self):
        import inventory
        import items
        import ny27_rewards as rewards

        async def exercise():
            self.now = ny.CLOSE + 86400
            s = self.player(self.cid)
            cell = next(cell for cell, tid in world.location(35).spawns if tid == 431)
            s.go_to(35, pos=cell + 1)
            s.cmd_lenter({})
            seller = next(k for k, npc in s.room.npcs.items() if npc.type_id == 431)
            s.inv.open_trade({'target': seller})
            before, gold = self.store.money(self.cid)
            index = items.stock_for(431, 35).index(1010)
            s.inv.buy(dict(obj=format(index, 'x'), param=1), inventory.UPD_BUY)
            self.assertEqual(self.store.money(self.cid), (before - 1500, gold), self.frames[-3:])
            s.inv.trade = None
            hat, = [r for r in s.inv.rows() if r['type_id'] == 1010]
            self.assertEqual((hat['slot'], hat['brk']), (inventory.BAG, 500))
            self.assertFalse(s.ny_icon)

            def move(row, src, dst):
                s.handle('ss_move', {'obj': inventory.oid_of(row), 'from': src, 'to': dst})

            move(hat, inventory.BAG, inventory.CAMO)
            self.assertEqual(self.store.item(hat['uniq'])['slot'], inventory.BAG)
            import sets
            import progression
            with patch.object(s.char, 'attr', return_value=4):
                self.assertFalse(inventory.wearable(hat, 10, s.char))
            self.assertGreaterEqual(s.char.attr(progression.CONSTITUTION), 5)
            slots = dict(helm=inventory.HEAD, shirt=inventory.CAMO, armor=inventory.ARMOR,
                         pants=inventory.LEGS, boots=inventory.BOOTS)
            pieces = {name: s.inv.create(tid, slot=slots[name])
                      for name, tid in sets.SETS[11185]['members'].items()}
            helmet = pieces['helm']
            s.inv.refresh_gear()
            full = s.combat.armor(), inventory.gear_bonus(s.inv.rows()), s.inv.look
            self.assertTrue(full[2])
            move(hat, inventory.BAG, inventory.HEAD)
            self.assertLess(s.combat.armor(), full[0])
            self.assertEqual(inventory.gear_bonus(s.inv.rows()),
                             inventory.gear_bonus([r for k, r in pieces.items() if k != 'helm']))
            self.assertFalse(s.inv.look)
            self.assertEqual(self.store.item(helmet['uniq'])['slot'], inventory.BAG)
            self.assertEqual(s.ny_icon, 'nimb_hat')
            self.assertEqual(rewards.style(self.store, self.cid), 'nimb_hat')
            cid, _ = self.store.create_character(s.account['id'], 'StyleTester', 0, '1')
            peer = self.player(cid)
            peer.go_to(35, pos=cell + 2)
            self.frames.clear()
            peer.cmd_lenter({})
            self.assertIn(('lch', dict(ny_actor=s.pid, ny_style='nimb_hat')), self.frames)
            self.assertFalse(peer.ny_icon)
            self.frames.clear()
            move(helmet, inventory.BAG, inventory.HEAD)
            self.assertEqual((s.combat.armor(), inventory.gear_bonus(s.inv.rows()), s.inv.look), full)
            self.assertIn(('lch', dict(ny_actor=s.pid, ny_style='-')), self.frames)
            self.assertFalse(s.ny_icon)
            self.assertEqual(self.store.item(hat['uniq'])['slot'], inventory.BAG)
            s.inv.open_trade({'target': seller})
            s.inv.sell(dict(obj=inventory.oid_of(hat), param=1))
            self.assertIsNone(self.store.item(hat['uniq']))
            self.assertGreater(self.store.money(self.cid)[0], before - 1500)
        asyncio.run(exercise())

    def test_certificate_bag_after_relogin(self):
        import inventory
        import items

        async def exercise():
            ch = self.s.char
            ch.spec[:4] = [[0, 0, 1250] for _ in range(4)]
            ch.spec_slots, ch._spec_slots_dirty = 4, True
            ch.save(self.store)
            self.store.set_money(self.cid, 100000, 10000)
            self.assertEqual(self.buy_certificate(), 0)
            s = self.player(self.cid)
            self.now = ny.EXPIRY
            cert, = self.store.items_of(self.cid, type_id=ny.CERTIFICATE)
            self.assertEqual(items.params_of(ny.CERTIFICATE)['action_map'], inventory.USE_IDLE)
            packet = dict(obj=inventory.oid_of(cert), type=inventory.USE_IDLE)
            s.ny_trade_alerts = True
            start = len(self.frames)
            s.cmd_ss_use(packet)
            self.assertEqual([p['res'] for cmd, p in self.frames[start:] if cmd == 'cmdAck'], [0])
            self.assertEqual(self.store.spec_slots(self.cid), 5)
            s.cmd_ss_use(packet)
            self.assertEqual(self.store.spec_slots(self.cid), 5, self.frames[-3:])
            self.assertIsNone(self.store.item(cert['uniq']))
            self.assertEqual(s.character().spec_cost(), (0, 0))
            self.assertEqual(self.store.money(self.cid)[1], 7000)

            import progression
            self.store.finish_quest(0, self.cid, 367)
            for exam in (387, 398):
                s.cmd_q_status(dict(q_type=exam))
                self.assertNotIn('q_refresh', self.frames[-1][1])
                self.assertEqual(self.frames[-1][1]['status'], 0)
            for action, expected in ((progression.UPD_LEARN, 1), (progression.UPD_FORGET, 0)):
                start = len(self.frames)
                s.training_upd(dict(s_status=action, obj='8'))
                statuses = {p['type']: p['status'] for cmd, p in self.frames[start:]
                            if cmd == 'q_status' and p.get('q_refresh')}
                self.assertEqual(statuses, {387: expected, 398: expected})
                self.assertEqual(self.store.money(self.cid)[1], 7000)

            # Use the unlocked slot at Shooting 10, below the old exam level 12.
            s.training_upd(dict(s_status=progression.UPD_LEARN, obj='4'))
            self.assertEqual(s.character().spec[4][0], 0)
            s.character().gain_spec_xp(4, 11500, premium=False)
            s.character().save(self.store)
            with patch.object(self.server.outbound, 'close_writer'):
                s.close(force=True)
            restored = self.player(self.cid)
            self.assertEqual(restored.character().spec[4][:2], [2, 250])
            for exam in (382, 393):
                restored.cmd_q_status(dict(q_type=exam))
                self.assertEqual(self.frames[-1][1]['status'], 1)
            self.assertEqual(self.store.money(self.cid)[1], 7000)
            self.assertEqual(self.store.spec_slots(self.cid), 5)
        asyncio.run(exercise())

    def test_mansion_loadouts_are_private(self):
        import copy
        import mobs
        import battle_balance
        self.assertEqual(set(mansion.FLOOR_BALANCE), set(range(6, 19)))
        for level in range(6, 19):
            _, _, _, _, boss, gun, kind = mansion.tier(level)
            fight = mansion.Mansion.__new__(mansion.Mansion)
            fight.level, fight.boss, fight.gun, fight.weapon_class = level, boss, gun, kind
            reference = mobs.stats(boss + 1)
            original = copy.deepcopy(reference.balanced_modes)
            pool = reference.hp_max, reference.sp_max
            for upstairs, is_boss in ((False, False), (True, False), (True, True)):
                fight.upstairs = upstairs
                mob = mobs.Mob(1, boss if is_boss else boss+1, 100)
                native = mob.stats
                fight.equip(mob)
                self.assertIsNot(mob.stats, native)
                self.assertEqual((mob.hp, mob.sp), (mob.hp_max, mob.sp_max))
                self.assertGreater(min(mob.hp, mob.sp), 0)
                if is_boss:
                    self.assertEqual(mob.stats.weapon_type_id, gun)
                    if level >= 15:
                        self.assertEqual(mob.hp, {15: 1447, 16: 1663, 17: 1901, 18: 2160}[level])
                        self.assertEqual(mob.sp, round(native.sp_max * mansion.FLOOR_BALANCE[level][-1] / 100))
                else:
                    self.assertEqual(mob.stats.weapon_type_id, reference.weapon_type_id)
                    self.assertEqual(mob.stats.plain_weapon, upstairs)
                    self.assertIsNotNone(battle_balance.mob_mode(mob.stats, 7))
                    for src, dst in zip(original, mob.stats.balanced_modes, strict=True):
                        self.assertLessEqual(1, dst['dmin'])
                        self.assertLessEqual(dst['dmin'], dst['dmax'])
                        for field in ('shots', 'ap', 'time', 'reach', 'crit'):
                            self.assertEqual(src[field], dst[field])
            self.assertEqual(reference.balanced_modes, original)
            self.assertEqual((reference.hp_max, reference.sp_max), pool)

    def test_mansion_approaches_before_firing(self):
        import battle_balance
        import mobs
        from types import SimpleNamespace
        from unittest.mock import Mock

        for level, _, lower, upper, boss, gun, kind in arena.TIERS:
            fight = mansion.Mansion.__new__(mansion.Mansion)
            fight.level, fight.boss, fight.gun, fight.weapon_class = level, boss, gun, kind
            for floor, tid in ((lower, boss + 1), (upper, boss + 1), (upper, boss)):
                fight.upstairs = floor == upper
                mob = mobs.Mob(1, tid, 5)
                fight.equip(mob)
                rc = Mock()
                rc.room.loc = world.location(floor)
                mob.target = SimpleNamespace(cell=5 + mob.stats.range + 1, present=lambda rc: True)
                with patch('combat.shot_wall', return_value=None):
                    mob.think(rc, 10)
                    rc.mob_walk.assert_called_once()
                    rc.mob_attack.assert_not_called()
                    goal = rc.mob_walk.call_args.args[1]
                    self.assertFalse(goal(5))
                    self.assertTrue(goal(6))
                    mob.cell = 6
                    mob.think(rc, 11)
                    rc.mob_attack.assert_called_once_with(mob, mob.target, 11)
                if tid != boss:
                    weapon = battle_balance.mob_mode(mob.stats, mob.stats.range)[0]
                    self.assertEqual(weapon.opt_hi, mob.stats.range)

    def test_mansion_titles_match_on_both_floors(self):
        for _, _, first, second, *_ in arena.TIERS:
            self.assertEqual(world.location(first).title, world.location(second).title)
            self.assertEqual(world.overlay_index()[second]['title'], world.location(second).title)

    def accept_gifts(self, s):
        import ny27_quests as story
        import quests
        if mansion.mission(self.store, s.char_id):
            return
        if s.loc.id != 41:
            s.go_to(41)
            s.cmd_lenter({})
        self.assertNotIn(story.DAILY_TURN, quests.given_by(story.SNEGUROCHKA))
        eid = next(i for i, n in s.room.npcs.items() if n.type_id == story.FROST)
        s.pos = s.room.npcs[eid].cell - 1
        s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(story.FROST).index(story.DAILY_TURN)))
        self.assertTrue(mansion.mission(self.store, s.char_id), self.frames[-2:])
        # The tester-only /нг shortcut still departs from the clearing.
        s.go_to(arena.OASIS, pos=64 * 64 + 26)
        s.cmd_lenter({})

    def mansion_hatch(self, s):
        import ny27_quests as story
        import quests
        self.assertNotIn(story.MANSION_ENTRY, quests.given_by(story.SNEGUROCHKA))
        if s.loc.id != story.MANSION_TOWN:
            s.gx, s.gy = world.cell_of(story.MANSION_TOWN)
            s.go_to(story.MANSION_TOWN, pos=39 * world.location(story.MANSION_TOWN).width + 51)
            s.cmd_lenter({})
        return next(i for i, n in s.room.npcs.items() if n.type_id == story.MANSION_HATCH)

    def test_mansion_hatch_visited_before_accepting_gifts(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid, rescued=False, at_tree=False)
            for skill in s.char.skill:
                skill[0] = 8

            def offers():
                npc = self.mansion_hatch(s)
                s.send_npc_info(npc)
                return next(p for c, p in reversed(self.frames)
                            if c == 'userInfo_Commoner' and p['id'] == npc)

            before = offers()
            self.assertEqual(before['give_quests'], [])
            self.assertEqual(before['take_quests'], [])
            self.accept_gifts(s)
            after = offers()
            self.assertEqual(after['id'], before['id'])
            self.assertEqual(list(after['give_quests']), [story.MANSION_ENTRY])
            self.assertEqual(list(after['take_quests']), [story.MANSION_ENTRY])
            s.cmd_q_status(dict(q_type=story.MANSION_ENTRY))
            self.assertEqual(self.frames[-1][1]['status'], 1)

        asyncio.run(exercise())

    def test_mansion_disengages_between_groups(self):
        async def exercise():
            s = self.player(self.cid)
            self.accept_gifts(s)
            for command in ('/нг санты', '/нг дальше'):
                s.cmd_userMsg({'entry': command})
                s.cmd_lenter({})
                rc = s.combat.rc
                guards = [m for m in rc.mobs.values() if m is not s.room.ny_fight.mob]
                for group in (guards[:1], guards[1:3]):
                    for mob in group:
                        rc.after_hostile(s.combat, mob)
                    self.assertTrue(s.room.ws)
                    start = len(self.frames)
                    for mob in group:
                        rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                        rc.kill(mob, s.combat)
                        self.assertEqual(s.room.ws, mob is not group[-1])
                        self.take_gift(s, mob)
                    self.assertEqual([p['ws'] for c, p in self.frames[start:]
                                      if c == 'lch' and 'ws' in p], [0])
                    self.assertFalse(s.combat.in_combat())
                    self.assertFalse(s.room.ny_fight.done)
                if not s.room.ny_fight.upstairs:
                    last, = rc.mobs.values()
                    rc.apply_damage(s.combat, last, last.hp, last.sp)
                    rc.kill(last, s.combat)
                    self.take_gift(s, last)
        asyncio.run(exercise())

    def test_mansion_walkable_stairs(self):
        import progression
        import quests
        import travel

        def routes(player):
            loc = player.loc
            start = player.live_cell()
            if player.room.ny_fight.upstairs:
                self.assertIn(start, loc.entries)
            else:
                hatch = next(c for c, kind in loc.spawns if kind == 2445)
                self.assertIn(start, progression.hex_neighbours(hatch, loc.width, loc.height))
                positions = {m.cell for m in player.combat.rc.mobs.values()}
                self.assertEqual(len(positions), 4)
                self.assertTrue(positions.isdisjoint(mansion.STAIRS | {start, hatch}))
            self.assertNotIn(start, loc.obstacles)
            paths = {start: [start]}
            todo = [start]
            for cell in todo:
                for n in progression.hex_neighbours(cell, loc.width, loc.height):
                    if n not in paths and n not in loc.obstacles:
                        paths[n] = paths[cell] + [n]
                        todo.append(n)
            self.assertTrue(all(n.cell in paths for n in player.room.npcs.values()))
            return paths

        async def exercise():
            s = self.player(self.cid, rescued=False, at_tree=False)
            for level in range(6, 19):
                lower, upper = (1294, 1290) if level <= 10 else (1287, 1286) if level <= 14 else (1284, 1283)
                for stair in (5993, 6558):
                    with patch.object(s, 'skill_level', return_value=level):
                        self.accept_gifts(s)
                        npc = self.mansion_hatch(s)
                        s.cmd_q_st(dict(mob=npc, q_idx=quests.given_by(2427).index(19531)))
                        qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == 19531)
                        s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
                        s.cmd_lenter({})
                        self.assertEqual(s.loc.id, lower)
                        paths = routes(s)
                        self.assertEqual(set(travel.exit_sides(s.loc)).intersection(paths), mansion.STAIRS)
                        self.assertTrue(all(travel.side_at(s.loc, c) == 'a' for c in mansion.STAIRS))
                        old = s.ny_key
                        s.combat.rc.set_ws(True)
                        self.clear_floor(s, 3)
                        self.assertEqual(len(s.combat.rc.mobs), 1)
                        self.assertFalse(s.room.ws)
                        last, = s.combat.rc.mobs.values()
                        self.assertEqual(last.cell, 105 * 64 + 54)
                        with patch.object(s, 'live_cell', return_value=stair):
                            begin = len(self.frames)
                            s.cmd_chWorld({'to': 1})
                            replies = self.frames[begin:]
                            self.assertEqual([p['res'] for c, p in replies if c == 'cmdAck'], [7])
                            self.assertIn('54, 105', str(replies))
                        s.combat.rc.apply_damage(s.combat, last, last.hp, last.sp)
                        s.combat.rc.kill(last, s.combat)
                        self.take_gift(s, last)
                        self.assertFalse(s.room.ws)
                        s.cmd_moveTo({'path': paths[stair]})
                        s.cmd_chWorld({'to': 1})
                        self.assertEqual(s.loc.id, lower)
                        s.room.motion.advance(asyncio.get_running_loop().time() + 120)
                        self.assertEqual(s.live_cell(), stair, self.frames[-2:])
                        with patch.object(s.room.ny_fight, 'done', False):
                            s.cmd_chWorld({'to': 1})
                            self.assertEqual(s.loc.id, lower)
                        s.cmd_chWorld({'to': 1})
                        self.assertEqual(s.loc.id, upper, self.frames[-3:])
                        self.assertNotIn(old, self.rt.rooms.rooms)
                        s.cmd_chWorld({'to': 1})
                        s.cmd_lenter({})
                        self.assertEqual(s.loc.id, upper)
                        s.cmd_chWorld({'to': 1})
                        self.assertEqual(s.loc.id, upper)
                        upper_paths = routes(s)
                        self.assertTrue(set(travel.exit_sides(s.loc)).issubset(upper_paths))
                        self.clear_floor(s, 6)
                        self.assertFalse(s.room.ws)
                        if stair == 5993:
                            s.cmd_moveTo({'path': upper_paths[3808]})
                            s.room.motion.advance(asyncio.get_running_loop().time() + 120)
                            self.assertEqual(s.live_cell(), 3808)
                            s.cmd_chWorld({'to': 1})
                        else:
                            s.cmd_chWorld({})
                        s.cmd_lenter({})
                        self.assertEqual(s.loc.id, 188)
                        self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 10)
                        turn = (level - 6) * 2 + (1 if stair == 5993 else 2)
                        self.collect_mansion_day(s, turn)
                        self.now += 86400
        with patch.object(self.server, 'NY_TEST_COMMANDS', False):
            asyncio.run(exercise())

    def collect_mansion_day(self, s, turn):
        from collections import Counter
        import ny27_gifts
        import ny27_quests as story
        import quests

        def collect(kind, npc):
            eid = next(i for i, n in s.room.npcs.items() if n.type_id == npc)
            s.pos = s.room.npcs[eid].cell - 1
            s.cmd_q_si(dict(q_type=kind))
            preview = self.frames[-1][1]
            s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(npc).index(kind)))
            qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)
            request = dict(mob=eid, q_id=qid, obj_idx=0)
            s.cmd_q_co(request)
            self.assertIsNone(self.store.quest(qid), self.frames[-3:])
            s.cmd_q_co(request)
            return dict(zip(preview['rew_obj'], preview['num_rew_obj']))

        s.go_to(41)
        s.cmd_lenter({})
        self.assertEqual(collect(story.DAILY_TURN, story.FROST),
                         {ny.SNOWFLAKE: 2 if turn <= 25 else 1})
        self.assertNotIn(ny.STOLEN_GIFT, s.inv.bag_pieces())
        self.assertEqual(s.inv.bag_pieces()[ny.SNOWFLAKE], turn + min(turn, 25))
        boxes = ledger.boxes(self.store, self.cid)
        if turn > 25:
            self.assertFalse(boxes)
            return
        box, = boxes
        self.assertEqual(box['calendar_slot'], turn)
        expected = Counter(ny27_gifts.contents(box['rank'], turn))
        s.go_to(41, pos=60 * world.location(41).width + 29)
        s.cmd_lenter({})
        before = Counter(s.inv.bag_pieces())
        self.assertEqual(collect(story.DAILY_CLAIM, story.TREE), expected)
        self.assertEqual(Counter(s.inv.bag_pieces()) - before, expected)
        self.assertFalse(ledger.boxes(self.store, self.cid))

    def test_mansion_cancel_after_death(self):
        async def exercise():
            s = self.player(self.cid)
            self.accept_gifts(s)
            qid = mansion.mission(self.store, self.cid)['q_id']
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            self.clear_floor(s, 4)
            s.cmd_userMsg({'entry': '/нг дальше'})
            s.cmd_lenter({})
            self.clear_floor(s, 2)
            s.combat.rc.kill(s.combat, None)
            s.cmd_resurrect({'res_type': 0})
            s.cmd_lenter({})
            self.assertEqual(mansion.mission(self.store, self.cid)['q_id'], qid)
            self.assertNotIn(ny.STOLEN_GIFT, s.inv.bag_pieces())
            self.assertEqual(mansion.progress(self.store, self.cid, ledger.day_of(self.now)), 0)
            for _ in range(2):
                self.frames.clear()
                s.cmd_q_ca(dict(q_id=qid))
                self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
                self.assertIsNone(mansion.mission(self.store, self.cid))
            self.accept_gifts(s)
            self.assertNotEqual(mansion.mission(self.store, self.cid)['q_id'], qid)
        asyncio.run(exercise())

    def test_mansion_party_enters_separately(self):
        async def exercise():
            import quests
            team = self.group()
            self.assertEqual(self.rt.launch('santas', team, self.now), 'В особняк можно войти только одному.')
            for s in team[:2]:
                self.accept_gifts(s)
                eid = self.mansion_hatch(s)
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(2427).index(19531)))
                qid = next(r['q_id'] for r in self.store.quests(s.char_id) if r['type'] == 19531)
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
                s.cmd_lenter({})
                self.assertEqual(s.room.ny_fight.route, 'santas')
                self.assertEqual(list(s.room.players), [s])
            self.assertIsNot(team[0].room, team[1].room)
        asyncio.run(exercise())

    def test_mansion_entry_native(self):
        async def exercise():
            import quests
            s = self.player(self.cid, rescued=False, at_tree=False)

            def take(kind=19531, expected=True):
                if kind == 19531:
                    eid = self.mansion_hatch(s)
                else:
                    s.go_to(41, pos=61 * world.location(41).width + 32)
                    s.cmd_lenter({})
                    eid = next(i for i, n in s.room.npcs.items() if n.type_id == 2435)
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(s.room.npcs[eid].type_id).index(kind)))
                qid = next((r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind), None)
                self.assertEqual(bool(qid), expected, self.frames[-3:])
                return dict(mob=eid, q_id=qid, obj_idx=0)

            def enter(count):
                req = take()
                s.cmd_q_co(req)
                self.assertIsNone(self.store.quest(req['q_id']), self.frames[-3:])
                s.cmd_lenter({})
                self.assertEqual(s.room.ny_fight.cid, self.cid)
                self.assertEqual(len(s.combat.rc.mobs), count)
                s.combat.rc._step()

            def kill(count, *, skip_first=False):
                rc = s.combat.rc
                for i, mob in enumerate(list(rc.mobs.values())[:count]):
                    rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, s.combat)
                    if i or not skip_first:
                        self.take_gift(s, mob)

            def leave():
                s.cmd_chWorld({})
                s.cmd_lenter({})
                self.assertEqual(s.loc.id, 188, self.frames[-2:])

            for level in (5, 19):
                with patch.object(s, 'skill_level', return_value=level):
                    take(expected=False)
            take(expected=False)
            self.accept_gifts(s)
            req = take()
            s.cmd_q_ca(dict(q_id=req['q_id']))
            s.cmd_q_co(req)
            self.assertEqual(s.loc.id, 188)
            enter(4)
            kill(1)
            self.assertEqual(s.inv.bag_pieces()[ny.STOLEN_GIFT], 1)
            s.combat.rc.kill(s.combat, None)
            s.cmd_resurrect({'res_type': 0})
            s.cmd_lenter({})
            self.assertEqual(s.loc.id, 188)
            self.assertIsNotNone(mansion.mission(self.store, self.cid))
            self.assertNotIn(ny.STOLEN_GIFT, s.inv.bag_pieces())
            self.assertEqual(next(p['status'] for c, p in reversed(self.frames)
                                  if c == 'q_status' and p['type'] == 19531), 1)
            enter(4)
            kill(4)
            leave()
            enter(6)
            kill(2)
            leave()
            enter(4)
            kill(4)
            leave()
            take(expected=False)
            self.assertEqual(s.inv.bag_pieces()[ny.STOLEN_GIFT], 10)
            s.cmd_q_co(take(19529))
            self.assertNotIn(ny.STOLEN_GIFT, s.inv.bag_pieces())
            take(expected=False)
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)
            self.now += 86400
            self.accept_gifts(s)
            enter(4)
            kill(4, skip_first=True)
            import travel
            s.pos = next(c for c in mansion.STAIRS if travel.side_at(s.loc, c) == 'a')
            s.cmd_chWorld({'to': 1})
            s.cmd_lenter({})
            s.combat.rc._step()
            kill(6)
            self.assertIn(('medicineNotice', dict(message='Вернись через люк за подарками первого этажа.')),
                          self.frames)
            leave()
            self.assertEqual(s.inv.bag_pieces()[ny.STOLEN_GIFT], 9)
            enter(1)
            kill(1, skip_first=True)
            s.pos = next(c for c in mansion.STAIRS if travel.side_at(s.loc, c) == 'a')
            s.cmd_chWorld({'to': 1})
            self.assertFalse(s.room.ny_fight.upstairs)
            leave()
            enter(1)
            kill(1)
            leave()
            self.assertEqual(s.inv.bag_pieces()[ny.STOLEN_GIFT], 10)
            take(expected=False)
            self.assertFalse(self.store.quest_done(self.cid, 19511))
        with patch.object(self.server, 'NY_TEST_COMMANDS', False):
            asyncio.run(exercise())

    def test_holiday_traders_buy_goods_and_confirm_gold_sales(self):
        import inventory
        async def exercise():
            s = self.player(self.cid, rescued=False)
            def request(row, n, code=inventory.UPD_SELL, **params):
                self.frames.clear()
                s.inv.ss_upd(dict(s_status=code, obj=inventory.oid_of(row), param=n, **params))
                ack, = [p for cmd, p in self.frames if cmd == 'cmdAck']
                return ack

            for who in (ny.TREE, ny.SNOWMAN):
                eid = next(i for i, npc in s.room.npcs.items() if npc.type_id == who)
                s.pos = s.room.npcs[eid].cell - 1
                s.cmd_ss_create(dict(s_type=1, target=eid))
                self.assertEqual(s.inv.trade.trader_type, who)
                before = self.store.money(self.cid)[0]
                stone = s.inv.create(6949, 30)
                self.assertEqual(request(stone, 15)['res'], 0)
                self.assertEqual(self.store.item(stone['uniq'])['count'], 15)
                after = self.store.money(self.cid)[0]
                self.assertGreater(after, before)
                for tid, count in ((6906, 1), (7104, 1), (6155, 1489), (26075, 1),
                                   (6074, 10), (6075, 10), (6076, 10), (6077, 10), (6152, 75)):
                    if tid in (6074, 6075, 6076, 6077, 6152):
                        # Top up quest supplies from a gift, then sell the entire stack.
                        s.inv.give_pieces(tid, 3)
                        s.inv.give_stacked(tid, count - 3)
                        row, = self.store.items_of(self.cid, type_id=tid)
                        self.assertEqual(row['count'], count)
                    else:
                        row = s.inv.create(tid, count)
                    quote = request(row, count, sale_stage='quote')
                    self.assertIn('token', quote, (who, tid, quote))
                    self.assertEqual(self.store.money(self.cid)[0], after)
                    confirm = dict(sale_token=quote['token'], confirmation='ПРОДАТЬ')
                    self.assertEqual(request(row, count, **confirm)['res'], 0)
                    self.assertNotEqual(request(row, count, **confirm)['res'], 0)
                    self.assertIsNone(self.store.item(row['uniq']))
                    after += quote['price']
                    self.assertEqual(self.store.money(self.cid)[0], after)
                self.assertNotEqual(request(stone, 1, inventory.UPD_REPAIR)['res'], 0)
                self.assertNotEqual(request(s.inv.create(60100), 1)['res'], 0)
                s.inv.ss_upd(dict(s_status=inventory.UPD_CLOSE))
        asyncio.run(exercise())

    def test_pier_shops_then_mansion_without_shop_close(self):
        import items
        import quests
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid, rescued=False)
            import inventory
            for tid in (ny.STORYBOOK, ny.SNOWFLAKE, ny.FESTIVE_BUNDLE, 60118):
                s.cmd_ss_get_si(dict(type=tid))
                self.assertEqual(self.frames[-1][1]['quest'], 0)
                self.assertEqual(items.params_of(tid)['quest'], 1)
            for who in (story.SNOWMAN, story.TREE):
                eid = next(i for i, n in s.room.npcs.items() if n.type_id == who)
                s.pos = s.room.npcs[eid].cell - 1
                s.cmd_ss_create(dict(s_type=1, target=eid))
                self.assertEqual(s.inv.trade.trader_type, who)
                stock = items.stock_for(who, s.loc.id)
                self.assertTrue(stock)
                self.assertTrue(set(stock) <= (ny.DOSES.keys() if who == story.SNOWMAN else ny.TREE_GIFTS.keys() | {ny.CERTIFICATE}))

                if who == story.SNOWMAN:
                    packet = dict(obj='0', param=1, s_status=inventory.UPD_BUY)
                    before = self.store.money(self.cid)[0]
                    self.assertCountEqual(stock, [i for i,d in ny.DOSES.items()
                                                  if d.afro and ny.enabled(ny.sale_channel(d))])
                    s.inv.ss_upd(packet)
                    self.assertEqual(s.inv.bag_pieces().get(stock[0]), 1, self.frames[-3:])
                    self.assertLess(self.store.money(self.cid)[0], before)

            def travel(eid, who, kind):
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(who).index(kind)))
                qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))

            eid = next(i for i, n in s.room.npcs.items() if n.type_id == story.FROST)
            s.pos = s.room.npcs[eid].cell - 1
            travel(eid, story.FROST, 19520)
            self.assertEqual(s.loc.id, arena.OASIS)
            self.assertIsNone(s.inv.trade)
            s.cmd_lenter({})
            npc = next(i for i, n in s.room.npcs.items() if n.type_id == story.SNEGUROCHKA)
            s.pos = s.room.npcs[npc].cell - 1
            self.accept_gifts(s)
            travel(self.mansion_hatch(s), story.MANSION_HATCH, story.MANSION_ENTRY)
            self.assertEqual(s.loc.id, arena.TIERS[0][2])
            self.assertFalse(ledger.calendar_days(self.store.db, s.account['id']))
        asyncio.run(exercise())

    def test_mansion_account_recheck(self):
        async def exercise():
            import quests
            import ny27_rewards
            s = self.player(self.cid)
            other, _ = self.store.create_character(s.account['id'], 'OtherHero', 0, '1')
            self.assertTrue(other)
            self.accept_gifts(s)
            npc = self.mansion_hatch(s)
            idx = quests.given_by(2427).index(19531)
            s.cmd_q_st(dict(mob=npc, q_idx=idx))
            qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == 19531)
            for _ in range(25):
                self.assertTrue(ny27_rewards.award(self.store, other, 10, 'santas'))
                s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
                self.assertEqual(s.loc.id, 188)
                self.assertIsNotNone(self.store.quest(qid))
                self.now += 86400
            s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
            self.assertEqual(s.loc.id, arena.TIERS[0][2])
            self.assertIsNone(self.store.quest(qid))
            self.assertEqual(len(ledger.calendar_days(self.store.db, s.account['id'])), 25)
        asyncio.run(exercise())

    def test_tree_certificate_with_four_empty_slots(self):
        import items
        import inventory
        import ny27_certificate as cert

        async def exercise():
            self.store.set_money(self.cid, 100000, 10000)
            self.store.save_spec_slots(self.cid, 4)
            s = self.player(self.cid, rescued=False)
            eid = next(i for i, n in s.room.npcs.items() if n.type_id == ny.TREE)
            s.pos = s.room.npcs[eid].cell - 1
            s.inv.open_trade(dict(target=eid))
            index = items.stock_for(ny.TREE, s.loc.id).index(ny.CERTIFICATE)
            packet = dict(obj=format(index, 'x'), param=1, s_status=inventory.UPD_BUY_GOLD)
            s.inv.ss_upd(packet)
            self.assertEqual(self.store.money(self.cid)[1], 7000, self.frames[-3:])
            self.assertEqual(cert.pending(self.store, self.cid), 1)
            updates = [p for cmd, p in self.frames if cmd == world.USERINFO[world.TRADER]]
            self.assertEqual(updates[-1]['type_list'], list(ny.TREE_GIFTS))
            peer, _ = self.store.create_character(s.account['id'], 'OtherBuyer', 0, '1')
            for cid in (self.cid, peer):
                for loc in (41, 255, 445, 446):
                    self.assertEqual(inventory.visible_stock(self.store, ny.TREE, loc, cid),
                                     items.stock_for(ny.TREE, loc)[:-1])
            s.inv.trade = None
            self.assertIn('Подтвердите', cert.use(s, []))
            self.assertIn('Получен 1 заряд', cert.use(s, ['да']))
            self.assertEqual(self.store.spec_slots(self.cid), 5)
            self.assertEqual(cert.pending(self.store, self.cid), 0)
            with patch.object(ny.time, 'time', return_value=ny.SALES_END):
                self.frames.clear()
                s.send_npc_info(eid)
                info = next(p for cmd, p in self.frames if cmd == world.USERINFO[world.TRADER])
                self.assertEqual((info['type_list'], info['can_trade']), ([], 0))
                s.inv.open_trade(dict(target=eid))
                self.assertIsNone(s.inv.trade)
        asyncio.run(exercise())

    def test_tree_stock_change_requires_reopen(self):
        import inventory

        async def exercise():
            self.store.save_spec_slots(self.cid, 4)
            self.now = ny.SALES_END - 30
            s = self.player(self.cid, rescued=False)
            s.via_gateway = True
            eid = next(i for i, n in s.room.npcs.items() if n.type_id == ny.TREE)
            s.pos = s.room.npcs[eid].cell - 1
            s.send_npc_info(eid)
            # Even a cached contact opened *after* the cutoff must be refreshed first.
            with patch.object(ny.time, 'time', return_value=ny.SALES_END):
                s.inv.open_trade(dict(target=eid))
                self.assertIsNone(s.inv.trade)
            s.send_npc_info(eid)
            s.inv.open_trade(dict(target=eid))
            packet = dict(obj='0', param=1, s_status=inventory.UPD_BUY_GOLD)
            before = self.store.money(self.cid)
            self.now = ny.SALES_END
            self.frames.clear()
            s.inv.ss_upd(packet)
            self.assertEqual(self.store.money(self.cid), before)
            self.assertFalse(self.store.items_of(self.cid, type_id=ny.CERTIFICATE))
            notice, = [p['message'] for cmd, p in self.frames if cmd == 'medicineNotice']
            self.assertIn('заново', notice)
            self.assertIsNone(s.inv.trade.season_quote)
            s.inv.ss_upd(dict(s_status=inventory.UPD_CLOSE))
            s.inv.open_trade(dict(target=eid))
            s.inv.ss_upd(packet)
            self.assertEqual(self.store.money(self.cid)[1], before[1] - ny.CERT_PRICE)
            self.assertEqual(len(self.store.items_of(self.cid, type_id=ny.CERTIFICATE)), 1)
            self.now = ny.SALES_END - 1
            s.send_npc_info(eid)
            self.now = ny.CLOSE
            s.inv.open_trade(dict(target=eid))
            self.assertIsNone(s.inv.trade)
        asyncio.run(exercise())

    def test_native_web_gift_purchase_and_use(self):
        import inventory
        import items
        import ny27_gift_budget as gifts

        async def exercise():
            self.store.set_money(self.cid, 100000, 10000)
            s = self.player(self.cid, rescued=False)
            s.via_gateway = True
            eid = next(i for i, n in s.room.npcs.items() if n.type_id == ny.TREE)
            from training import catalog
            self.assertTrue(ny.BAG_USE_ITEMS.isdisjoint(catalog.item_catalogue()))
            for tid in ny.BAG_USE_ITEMS:
                self.assertEqual(items.root_of(tid), items.HEAL)
                self.assertEqual(items.static_info(tid)[0], 'ss_si_heal')
                self.assertFalse(items.heapable(tid))
                for slot in inventory.HAND_SLOTS:
                    self.assertFalse(inventory.fits(dict(type_id=tid, root=items.HEAL), slot))
            for index, (tid, price) in enumerate(gifts.PRICES.items()):
                before = self.store.money(self.cid)[1]
                s.inv.open_trade(dict(target=eid))
                packet = dict(obj=format(index, 'x'), param=1, s_status=inventory.UPD_BUY_GOLD)
                def buy(**overrides):
                    s.inv.ss_upd({**packet, **overrides})
                with patch.object(inventory.time, 'monotonic') as clock:
                    clock.return_value = 100
                    buy(param=2)
                    buy(confirmation='КУПИТЬ')
                    buy(gift_type=tid)
                    clock.return_value = 102
                    buy()
                    answer = next(p for cmd, p in reversed(self.frames) if cmd == 'cmdAck')
                    self.assertEqual(answer['res'], inventory.RES_NOT_READY)
                    self.assertIn('повторите покупку', str(answer['ny_reason']))
                    self.assertTrue(any(cmd == 'medicineNotice' and f'{price / 100:.2f} G' in p['message']
                                        for cmd, p in self.frames))
                    clock.return_value = 102.2
                    buy()
                    clock.return_value = 163
                    buy()
                    self.assertEqual(self.store.money(self.cid)[1], before)
                    self.assertFalse(self.store.items_of(self.cid, type_id=tid))
                    clock.return_value = 165
                    buy(obj=format((index + 1) % len(gifts.PRICES), 'x'))
                    clock.return_value = 167
                    buy()
                    self.assertEqual(self.store.money(self.cid)[1], before)
                    s.inv.ss_upd(dict(s_status=inventory.UPD_CLOSE))
                    s.inv.open_trade(dict(target=eid))
                    clock.return_value = 169
                    buy()
                    self.assertEqual(self.store.money(self.cid)[1], before)
                    clock.return_value = 171
                    buy()
                    buy()
                    self.assertEqual(self.store.money(self.cid)[1], before - price)
                row, = self.store.items_of(self.cid, type_id=tid)
                s.inv.ss_upd(dict(s_status=inventory.UPD_CLOSE))
                use = dict(type=inventory.USE_IDLE, obj=inventory.oid_of(row))
                s.cmd_ss_use({**use, 'type': inventory.USE_TARGET})
                self.assertIsNotNone(self.store.item(row['uniq']))
                with patch.object(gifts.secrets, 'randbelow', return_value=0) as draw, \
                        patch.object(s.inv, 'carry_limit', return_value=-1):
                    s.cmd_ss_use(use)
                    s.cmd_ss_use(use)
                    self.assertEqual(draw.call_count, 1)
                self.assertIsNone(self.store.item(row['uniq']))
                self.assertEqual(len(self.store.items_of(self.cid, type_id=gifts.POOLS[tid][0][0])), 1)

        asyncio.run(exercise())

    def test_tree_shop_and_backpack(self):
        import inventory
        import ny27_gift_budget as gifts

        async def exercise():
            self.store.set_money(self.cid, 100000, 10000)
            s = self.player(self.cid, rescued=False)
            eid = next(i for i, n in s.room.npcs.items() if n.type_id == ny.TREE)
            self.assertEqual(s.room.npc(eid)[2], world.TRADER)
            def info():
                self.frames.clear()
                s.send_npc_info(eid)
                return next(p for cmd, p in self.frames if cmd == world.USERINFO[world.TRADER])
            offer = info()
            self.assertEqual(offer['type_list'], [*gifts.PRICES, ny.CERTIFICATE])
            self.assertEqual((offer['can_trade'], offer['can_repair']), (1, 0))
            self.assertIn(19500, offer['give_quests'])
            with patch.object(ny.time, 'time', return_value=ny.SALES_END):
                self.assertTrue(info()['can_trade'])
                self.assertEqual(info()['type_list'], [ny.CERTIFICATE])
            with patch.dict(ny.os.environ, LAVA_NY27_SALES='0'):
                self.assertFalse(info()['can_trade'])
                self.assertIn(19500, info()['give_quests'])
                s.inv.open_trade(dict(target=eid))
                self.assertIsNone(s.inv.trade)
            for idx, (tid, price) in enumerate(gifts.PRICES.items()):
                before = self.store.money(self.cid)[1]
                s.inv.open_trade(dict(target=eid))
                self.assertIsNotNone(s.inv.trade, self.frames[-4:])
                n = (10, 2, 3, 5, 1)[idx]
                buy = dict(obj=format(idx, 'x'), param=n, s_status=inventory.UPD_BUY_GOLD,
                           confirmation='КУПИТЬ', gift_type=tid, gift_total=price*n)
                for bad in (dict(param=0), dict(param=11, gift_total=price*11), dict(param=-1),
                            dict(confirmation=''), dict(confirmation='купить'), dict(gift_type=0),
                            dict(gift_total=1), dict(s_status=inventory.UPD_BUY)):
                    s.inv.ss_upd({**buy, **bad})
                self.assertEqual(self.store.money(self.cid)[1], before)
                self.assertFalse(self.store.items_of(self.cid, type_id=tid))
                if idx == 0:
                    create = s.inv.create
                    def fail_second(t):
                        if self.store.items_of(self.cid, type_id=t):
                            raise RuntimeError('interrupted gift purchase')
                        return create(t)
                    with patch.object(s.inv, 'create', side_effect=fail_second):
                        s.inv.ss_upd(buy)
                    self.assertFalse(self.store.items_of(self.cid, type_id=tid))
                    self.assertEqual(self.store.money(self.cid)[1], before)
                s.inv.ss_upd(buy)
                self.assertEqual(self.store.money(self.cid)[1], before-price*n, self.frames[-4:])
                rows = self.store.items_of(self.cid, type_id=tid)
                self.assertEqual(len(rows), n)
                self.assertTrue(all(r['count'] == 1 for r in rows))
                use = dict(type=inventory.USE_IDLE, obj=inventory.oid_of(rows[0]))
                s.inv.ss_upd(dict(s_status=inventory.UPD_CLOSE))
                weapon = gifts.POOLS[tid][0][0]
                with (patch.object(gifts.secrets, 'randbelow', return_value=0) as draw,
                      patch.object(s.inv, 'carry_limit', return_value=-1),
                      patch.object(ny.time, 'time', return_value=ny.CLOSE + 1)):
                    with patch.object(s.inv, 'give_pieces', side_effect=ValueError('delivery failed')):
                        s.inv.ss_use(use)
                    self.assertTrue(s.inv.find(use['obj']))
                    self.assertFalse(self.store.items_of(self.cid, type_id=weapon))
                    draw.reset_mock()
                    with patch.object(s.inv, 'give_pieces', wraps=s.inv.give_pieces) as give:
                        s.inv.ss_use(use)
                        s.inv.ss_use(use)
                        give.assert_called_once_with(weapon, 1)
                    draw.assert_called_once_with(gifts.TOTAL_WEIGHT)
                self.assertEqual(len(self.store.items_of(self.cid, type_id=tid)), n-1)
                self.assertEqual(len(self.store.items_of(self.cid, type_id=weapon)), 1)
                self.assertEqual(self.store.money(self.cid)[1], before-price*n)

                if idx == 0:
                    use['obj'] = inventory.oid_of(rows[1])
                    pack = gifts.SUPPLIES[tid]
                    expected = ((pack.ammo, 25), (pack.injector, 1), (6944, 2))
                    before_bag = s.inv.bag_pieces()
                    original = s.inv.give_stacked
                    def fail_stones(t, count):
                        return False if t == 6944 else original(t, count)
                    with (patch.object(gifts, 'draw', return_value=expected),
                          patch.object(s.inv, 'carry_limit', return_value=-1)):
                        with patch.object(s.inv, 'give_stacked', side_effect=fail_stones):
                            s.inv.ss_use(use)
                        self.assertEqual(s.inv.bag_pieces(), before_bag)
                        self.assertTrue(s.inv.find(use['obj']))
                        s.inv.ss_use(use)
                        s.inv.ss_use(use)
                    bag = s.inv.bag_pieces()
                    for t, count in expected:
                        self.assertEqual(bag[t] - before_bag.get(t, 0), count)
                    self.assertEqual(bag[tid], n - 2)
                    doses = self.store.items_of(self.cid, type_id=pack.injector)
                    self.assertEqual([r['use_count'] for r in doses], [20])

        with patch.dict(ny.os.environ):
            ny.os.environ.pop('LAVA_NY27_LOOTBOXES', None)
            asyncio.run(exercise())

    def test_cancel_mansion_after_midnight(self):
        async def exercise():
            s = self.player(self.cid)
            self.accept_gifts(s)
            for i in range(10):
                mansion.credit(self.store, self.cid, (1 << i) - 1, i)
            self.assertEqual(s.inv.bag_pieces()[ny.STOLEN_GIFT], 10)
            self.now += 86400
            s.cmd_q_ca(dict(q_id=mansion.mission(self.store, self.cid)['q_id']))
            self.assertNotIn(ny.STOLEN_GIFT, s.inv.bag_pieces())
            self.accept_gifts(s)
            self.assertFalse(ledger.overdue_days(self.store, self.cid, self.now))
        asyncio.run(exercise())

    def test_calendar_native_npc(self):
        async def exercise():
            import quests
            s = self.player(self.cid)
            def request(kind, npc):
                eid = next(i for i, n in s.room.npcs.items() if n.type_id == npc)
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(npc).index(kind)))
                qid = next((r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind), None)
                self.assertTrue(qid, self.frames[-3:])
                return dict(mob=eid, q_id=qid, obj_idx=0)
            for index in range(2):
                for n in range(10):
                    mansion.credit(self.store, self.cid, (1 << n)-1, n)
                s.go_to(41, pos=61 * world.location(41).width + 32)
                s.cmd_lenter({})
                req = request(19529, 2435)
                self.now += 86400
                s.cmd_q_co(req)
                s.cmd_q_co(req)
                self.assertEqual(len(ledger.boxes(self.store, self.cid)), index + 1)
                stack, = self.store.items_of(self.cid, type_id=ny.SNOWFLAKE)
                self.assertEqual(stack['count'], 2 * (index + 1))
                import inventory
                self.assertIn(('ss_di_heap', inventory.di_params(stack, self.store)), self.frames)
            s.go_to(41, pos=60 * world.location(41).width + 29)
            s.cmd_lenter({})
            import ny27_gifts
            from collections import Counter
            req = request(19530, 6538)
            s.cmd_q_ca(dict(q_id=req['q_id']))
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 2)
            req = request(19530, 6538)
            before = Counter(s.inv.bag_pieces())
            with patch.object(s, 'over_weight', return_value=True):
                s.cmd_q_co(req)
            self.assertFalse(ledger.boxes(self.store, self.cid))
            expected = Counter(ny27_gifts.contents(1, 1) + ny27_gifts.contents(1, 2))
            self.assertEqual(Counter(s.inv.bag_pieces()), before + expected)
            s.cmd_q_co(req)
            s.cmd_q_st(dict(mob=req['mob'], q_idx=quests.given_by(6538).index(19530)))
            self.assertFalse(self.store.has_quest(self.cid, 19530))
            self.assertEqual(Counter(s.inv.bag_pieces()), before + expected)
            self.assertEqual(len(ledger.calendar_days(self.store.db, s.account['id'])), 2)
            self.assertTrue(set(ny.BOOK_PAGES).isdisjoint(s.inv.bag_pieces()))
        asyncio.run(exercise())

    def test_issued_daily_gift_opens_once_from_backpack(self):
        import inventory
        import ny27_rewards
        import ny27_gifts

        async def exercise():
            s = self.player(self.cid, rescued=False)
            ny27_rewards.award(self.store, self.cid, 12, 'guard')
            s.cmd_userMsg({'entry': '/нг подарок'})
            row, = self.store.items_of(self.cid, type_id=ny.DAILY_GIFT)
            use = dict(type=inventory.USE_IDLE, obj=inventory.oid_of(row))
            s.inv.locked.add(row['uniq'])
            s.inv.ss_use(use)
            self.assertTrue(self.store.item(row['uniq']))
            s.inv.locked.remove(row['uniq'])
            with patch.object(s.inv, 'carry_limit', return_value=-1):
                s.inv.ss_use(use)
                s.inv.ss_use(use)
            s.cmd_userMsg({'entry': '/нг подарок 1'})
            self.assertCountEqual([r['type_id'] for r in s.inv.rows()],
                                  [ny.SNOWFLAKE] + ny27_gifts.contents(1, 1))
            self.assertFalse(ledger.boxes(self.store, self.cid))
        asyncio.run(exercise())

    def test_tree_backlog_claim_is_atomic(self):
        from collections import Counter
        import ny27_gifts
        import ny27_rewards
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            for _ in range(25):
                self.assertTrue(ny27_rewards.award(self.store, self.cid, 10, 'santas'))
                self.now += 86400
            s.cmd_userMsg({'entry': '/нг подарок'})
            box, = self.store.items_of(self.cid, type_id=ny.DAILY_GIFT)
            eid = next(i for i, npc in s.room.npcs.items() if npc.type_id == story.TREE)
            s.pos = s.room.npcs[eid].cell - 1
            q = quests.get(story.DAILY_CLAIM)
            expected = Counter(t for slot in range(1, 26) for t in ny27_gifts.contents(1, slot))
            self.assertEqual(sum(expected.values()), 364)
            params = q.si_frame()[1]
            story.reward_preview(s, self.store, q, params)
            self.assertEqual(params['start_desc'], params['finish_desc'])
            self.assertIn('Подарков под ёлкой — 25', quests.strings()[params['start_desc']])
            self.assertEqual(dict(zip(params['rew_obj'], params['num_rew_obj'])), expected)
            s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(story.TREE).index(q.type)))
            row = next(r for r in self.store.quests(self.cid) if r['type'] == q.type)
            req = dict(mob=eid, q_id=row['q_id'], obj_idx=0)
            before = Counter(s.inv.bag_pieces())
            create = s.inv.create
            def interrupted(tid):
                create(tid)
                raise RuntimeError('interrupted gift delivery')
            with patch.object(s.inv, 'create', side_effect=interrupted):
                s.cmd_q_co(req)
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 25)
            self.assertTrue(self.store.item(box['uniq']))
            self.assertEqual(Counter(s.inv.bag_pieces()), before)
            s.cmd_q_co(req)
            s.cmd_q_co(req)
            self.assertFalse(ledger.boxes(self.store, self.cid))
            self.assertFalse(self.store.item(box['uniq']))
            self.assertEqual(Counter(s.inv.bag_pieces()), before + expected - Counter({ny.DAILY_GIFT: 1}))
            s.cmd_q_status(dict(q_type=q.type))
            self.assertEqual(self.frames[-1][1]['status'], 0)
        asyncio.run(exercise())

    def test_tree_trade_tab_claim_once(self):
        import ny27_quests as story
        import ny27_rewards
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            previous = None
            texts = quests.strings()
            for slot, town in enumerate(sorted(story.TREE_LOCATIONS), 1):
                self.now += 86400
                self.assertTrue(ny27_rewards.award(self.store, self.cid, 10, 'santas'))
                s.go_to(town)
                s.cmd_lenter({})
                eid = next(k for k, npc in s.room.npcs.items() if npc.type_id == story.TREE)
                s.pos = s.room.npcs[eid].cell - 1
                s.cmd_ss_create(dict(s_type=1, target=eid))
                self.assertTrue(s.inv.trade_present(s.room))
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(story.TREE).index(story.DAILY_CLAIM)))
                row = next(r for r in self.store.quests(self.cid) if r['type'] == story.DAILY_CLAIM)
                request = dict(mob=eid, q_id=row['q_id'], obj_idx=0)
                s.cmd_q_si(dict(q_type=story.DAILY_CLAIM))
                preview = self.frames[-1][1]
                self.assertEqual(preview['start_desc'], preview['finish_desc'])
                self.assertIn(f'Подарок №{slot} из 25', texts[preview['start_desc']])
                if previous is not None:
                    s.cmd_q_co(dict(request, q_id=previous))
                    self.assertIsNotNone(self.store.quest(row['q_id']))
                    self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)
                previous = row['q_id']
                s.cmd_q_co(request)
                self.assertIsNone(self.store.quest(row['q_id']), self.frames[-3:])
                self.assertFalse(ledger.boxes(self.store, self.cid))
                bag = s.inv.bag_pieces()
                s.cmd_q_co(request)
                self.assertEqual(s.inv.bag_pieces(), bag)
                s.cmd_ss_upd(dict(s_status=0, obj='0'))
        asyncio.run(exercise())

    def test_daily_gift_at_tree(self):
        import ny27_rewards
        async def exercise():
            s = self.player(self.cid, rescued=False)
            ny27_rewards.award(self.store, self.cid, 12, 'guard')
            s.cmd_userMsg({'entry': '/нг подарок'})
            self.assertIn(ny.DAILY_GIFT, [r['type_id'] for r in s.inv.rows()])
            with patch('secrets.randbelow', return_value=2):
                for _ in range(2):
                    s.cmd_userMsg({'entry': '/нг подарок 1'})
            self.assertCountEqual([r['type_id'] for r in s.inv.rows() if r['type_id'] in ny.PERSONAL],
                                  [ny.SNOWFLAKE, 60100, 60106, *ny.STAT_ITEMS, ny.FROZEN_TIME, ny.FROZEN_TIME, 60119] + [60124, 60125] * 3, self.frames[-3:])
        asyncio.run(exercise())

    def take_gift(self, s, mob):
        bag = s.combat.rc.loot[mob.cell]
        loot = [self.store.item(u) for u in bag.uniqs]
        rows = [r for r in loot if r['type_id'] in (ny.STOLEN_GIFT, ny.YAGA_KEY)]
        self.assertEqual(sum(r['type_id'] == ny.STOLEN_GIFT for r in rows), 1)
        s.combat.take(bag, rows)
        s.count_bag()

    def clear_floor(self, s, count):
        rc = s.combat.rc
        rc._step()
        day = ledger.day_of(self.now)
        start = arena.gifts(self.store, self.cid, day)
        mobs = list(rc.mobs.values())
        self.assertEqual(len(mobs), 4 if not s.room.ny_fight.upstairs else 6)
        for i, mob in enumerate(mobs[:count], 1):
            self.assertTrue(rc.apply_damage(s.combat, mob, mob.hp, mob.sp))
            rc.kill(mob, s.combat)
            rc.kill(mob, s.combat)
            self.take_gift(s, mob)
            self.assertEqual(arena.gifts(self.store, self.cid, day), start+i)

    def test_mansion_tiers_and_santa(self):
        import combat
        import mobs
        import effects

        async def exercise():
            s = self.player(self.cid)
            s.effects = effects.Effects(s)
            for level in (5, 19, 20):
                with patch.object(s, 'skill_level', return_value=level):
                    s.cmd_userMsg({'entry': '/нг санты'})
                    self.assertEqual(s.loc.id, arena.OASIS)
            for level, lower, upper, gun in ((6, 1294, 1290, 31532),
                                             (14, 1287, 1286, 31465),
                                             (18, 1284, 1283, 31279)):
                with patch.object(s, 'skill_level', return_value=level):
                    self.accept_gifts(s)
                    s.cmd_userMsg({'entry': '/нг санты'})
                    self.assertEqual(s.loc.id, lower)
                    s.cmd_lenter({})
                    self.assertEqual(len(s.room.npcs), 6)
                    self.clear_floor(s, 4)
                    s.cmd_userMsg({'entry': '/нг дальше'})
                    s.cmd_lenter({})
                    self.assertEqual(s.loc.id, upper)
                    fight, rc = s.room.ny_fight, s.combat.rc
                    boss = fight.mob
                    self.assertIsNot(boss.stats, mobs.stats(boss.type_id))
                    self.assertEqual(boss.stats.weapon_type_id, gun)
                    t = combat.now()
                    boss.hp = boss.hp_max // 2
                    ap = boss.ap
                    fight.boss_step(rc, t)
                    self.assertEqual(boss.hp, boss.hp_max // 2 + boss.hp_max * 15 // 100)
                    self.assertEqual(boss.ap, ap - 10)
                    self.assertEqual(boss.stats.crit, 50)
                    fight.switch(rc, mansion.CRYO)
                    fight.after_burst(rc, s.combat, False, t)
                    self.assertFalse(s.combat.immobilized())
                    fight.switch(rc, mansion.CRYO)
                    fight.after_burst(rc, s.combat, True, t)
                    self.assertEqual(boss.stats.weapon_type_id, mansion.BLADE)
                    self.assertEqual(s.combat.cryo_until, t + 3)
                    self.assertTrue(s.combat.immobilized())
                    fight.boss_step(rc, t + 3)
                    self.assertEqual(boss.stats.weapon_type_id, gun)
                    boss.hp = 1
                    fight.boss_step(rc, t + 299)
                    self.assertEqual(boss.stats.crit, 50)
                    self.assertEqual(fight.phase_until, t + 300)
                    fight.boss_step(rc, t + 300)
                    self.assertEqual(boss.stats.crit, fight.base_crit)
                    fight.boss_step(rc, t + 301)
                    self.assertEqual(boss.hp, 1)
                    self.assertEqual(boss.stats.crit, fight.base_crit)
                    self.clear_floor(s, 6)
                    s.cmd_userMsg({'entry': '/нг выход'})
                    s.cmd_lenter({})
                    self.collect_mansion_day(s, (6,14,18).index(level)+1)
                    s.go_to(arena.OASIS)
                    s.cmd_lenter({})
                    self.now += 86400
        asyncio.run(exercise())

    def test_nine_private_soldiers_then_boss(self):
        async def exercise():
            s = self.player(self.cid)
            for level, boss in ((8, 2429), (13, 2431), (17, 2433)):
                with patch.object(s, 'skill_level', return_value=level):
                    self.accept_gifts(s)
                    s.cmd_userMsg({'entry': '/нг санты'})
                    s.cmd_lenter({})
                    self.clear_floor(s, 4)
                    s.cmd_userMsg({'entry': '/нг дальше'})
                    s.cmd_lenter({})
                    rc = s.combat.rc
                    for soldier in list(rc.mobs.values()):
                        if soldier.type_id != boss:
                            rc.apply_damage(s.combat, soldier, soldier.hp, soldier.sp)
                            rc.kill(soldier, s.combat)
                            self.take_gift(s, soldier)
                    self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 9)
                    mob, = rc.mobs.values()
                    self.assertEqual(mob.type_id, boss)
                    rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, s.combat)
                    rc.kill(mob, s.combat)
                    self.take_gift(s, mob)
                    self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 10)
                    s.cmd_userMsg({'entry': '/нг выход'})
                    s.cmd_lenter({})
                    self.collect_mansion_day(s, (8,13,17).index(level)+1)
                    s.go_to(arena.OASIS)
                    s.cmd_lenter({})
                    self.now += 86400
        asyncio.run(exercise())

    def test_mansion_death_and_midnight(self):
        async def exercise():
            s = self.player(self.cid)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            self.clear_floor(s, 1)
            rc = s.combat.rc
            soldier = next(iter(rc.mobs.values()))
            rc.after_hostile(s.combat, soldier)
            self.assertIs(soldier.target, s.combat)
            with patch.object(s.combat, 'drop_on_death') as drop:
                rc.kill(s.combat, soldier)
                drop.assert_not_called()
            task = mansion.mission(self.store, self.cid)
            self.assertFalse(task['complete'])
            self.assertTrue(any(c == 'q_di_bring_l_obj' and p['q_id'] == task['q_id']
                                and p['obj_num'] == [0] for c, p in self.frames[-10:]))
            self.assertNotIn(ny.STOLEN_GIFT, s.inv.bag_pieces())
            self.now += 86400
            self.assertEqual(mansion.progress(self.store, self.cid, 1), 0)
        asyncio.run(exercise())

    def test_solo_round_trip(self):
        self.now = ny.midnight(2026, 12, 23) + 3600
        self.enterContext(patch.dict(ny.os.environ, {}, clear=True))

        async def exercise():
            s = self.player(self.cid, rescued=False, at_tree=False)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            self.assertEqual(s.loc.id, 1294)
            s.cmd_lenter({})
            s.cmd_userMsg({'entry': '/нг дальше'})
            self.assertEqual(s.loc.id, 1294)
            self.clear_floor(s, 4)
            lower = s.room.ny_fight
            s.cmd_userMsg({'entry': '/нг дальше'})
            self.assertEqual(s.loc.id, 1290, self.frames[-1:])
            s.cmd_lenter({})
            self.assertNotIn(lower.key, self.rt.rooms.rooms)
            fight = s.room.ny_fight
            self.assertEqual(fight.mob.stats.weapon_type_id, 31532)
            self.clear_floor(s, 6)
            self.assertTrue(fight.done)
            s.cmd_userMsg({'entry': '/нг выход'})
            s.cmd_lenter({})
            self.assertEqual(s.loc.id, arena.OASIS)
            self.assertNotIn(fight.key, self.rt.rooms.rooms)
            s.cmd_userMsg({'entry': '/нг сдать'})
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)
            self.assertFalse(ledger.pending(self.store, self.cid))
        asyncio.run(exercise())

    def group(self, *, rescued=True):
        team = [self.player(self.cid, rescued=rescued)]
        party = self.server.party.Party(self.cid)
        for i in (1, 2):
            aid, _ = self.store.register(f'team-{i}', 'test-only')
            cid, _ = self.store.create_character(aid, f'Teammate{i}', 0, '1')
            self.assertTrue(cid)
            party.members.append(cid)
            team.append(self.player(cid, rescued=rescued))
        for s in team:
            self.server.PARTIES.by_char[s.char_id] = party
        return team

    def test_closed_snowfield_paths(self):
        import ny27_quests as story
        import progression
        loc = world.location(arena.OASIS)
        x, y, gate = story.SPAWNS[loc.id][0]
        self.assertEqual(gate, story.BUNKER_GATE)
        self.assertEqual((loc.width, loc.height), (64, 128))
        self.assertEqual(world.mob_types()[story.BUNKER_DOOR_RES][2], '1f_DVER')
        maiden, = [cell for cell, tid in loc.spawns if tid == story.SNEGUROCHKA]
        door = y * loc.width + x
        import travel
        self.assertIsNone(world.cell_of(loc.id))
        self.assertNotIn(loc.id, world.settlements().values())
        self.assertFalse(travel.exit_sides(loc))
        self.assertFalse(loc.pvp or loc.war)
        self.assertTrue(loc.entries)
        for start in loc.entries:
            for dest in (maiden, door):
                self.assertLessEqual(abs(start % loc.width - dest % loc.width), 9)
                self.assertLessEqual(abs(start // loc.width - dest // loc.width), 12)
        todo = [maiden - 1]
        visited = set(todo)
        for cell in todo:
            for n in progression.hex_neighbours(cell, loc.width, loc.height):
                if n not in visited and n not in loc.obstacles and n not in (door, maiden):
                    visited.add(n)
                    todo.append(n)
        self.assertTrue(set(loc.entries).issubset(visited))
        self.assertTrue(set(progression.hex_neighbours(door, loc.width, loc.height)).issubset(visited))

    def check_bunker_disengage(self, rc, team):
        fight = rc.room.ny_fight
        import mobs
        start = len(self.frames)
        first = next(iter(rc.mobs.values()))
        self.assertEqual(len(rc.mobs), 19 + 6 * len(team))
        # A miss still alarms this post, but its neighbours do not relay it.
        rc.after_hostile(team[0].combat, first)
        pulled = [m for m in rc.mobs.values() if mobs.hex_distance(m.cell, first.cell, 64) <= 12]
        self.assertGreater(len(pulled), 1)
        self.assertEqual([m for m in rc.mobs.values() if m.target], pulled)
        for mob in pulled:
            rc.apply_damage(team[0].combat, mob, mob.hp, mob.sp)
            rc.kill(mob, team[0].combat)
            self.assertEqual(rc.room.ws, mob is not pulled[-1])
        self.assertTrue(any(c == 'lch' and p.get('ws') == 0 for c, p in self.frames[start:]))
        self.assertTrue(all(not s.combat.in_combat() for s in team))
        self.assertFalse(fight.done)
        self.assertEqual(fight.waves_sent, 0)

    def test_bunker_solo_and_clearing_bands(self):
        import combat
        import quests
        import ny27_bunker_run as service
        import ny27_quests as story

        async def exercise():
            rooms_by_tier = {}
            for level in range(6, 19):
                aid, _ = self.store.register(f'solo-{level}', 'test-only')
                cid, _ = self.store.create_character(aid, f'Solo{level}', 0, '1')
                s = self.player(cid)
                self.rt.online.by_char[cid] = s
                for skill in s.char.skill:
                    skill[0] = level
                s.go_to(41)
                s.cmd_lenter({})

                def talk(tid, kind, expected=True):
                    eid = next(i for i, n in s.room.npcs.items() if n.type_id == tid)
                    s.pos = s.room.npcs[eid].cell - 1
                    s.cmd_q_status(dict(q_type=kind))
                    self.assertEqual(self.frames[-1][1]['status'], int(expected))
                    if not expected:
                        return
                    s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(tid).index(kind)))
                    row = next(r for r in self.store.quests(cid) if r['type'] == kind)
                    return dict(mob=eid, q_id=row['q_id'], obj_idx=0)

                s.cmd_q_co(talk(story.FROST, story.TO_OASIS))
                s.cmd_lenter({})
                expected = 970 if level <= 8 else 971 if level <= 12 else 969 if level <= 16 else 968
                clearing = rooms_by_tier.setdefault(expected, s.room)
                self.assertIs(s.room, clearing)
                self.assertEqual(s.room.key, (arena.OASIS, expected))
                talk(story.BUNKER_GATE, story.BUNKER_SOLO, False)
                s.cmd_q_si(dict(q_type=story.BUNKER_CLAIM))
                self.assertIn(ny.BARMALEY_VACCINE, self.frames[-1][1]['rew_obj'])
                self.assertIn('дважды позовёт подмогу', quests.strings()[self.frames[-1][1]['start_desc']])
                self.assertIn('создай отряд', quests.strings()[self.frames[-1][1]['start_desc']])
                mission = talk(story.SNEGUROCHKA, story.BUNKER_CLAIM)
                talk(story.BUNKER_GATE, story.BUNKER_LEAD, False)
                solo = talk(story.BUNKER_GATE, story.BUNKER_SOLO)
                self.assertTrue(any(c == 'medicineNotice' and 'Войти одному' in p['message'] for c, p in self.frames))
                s.cmd_q_co(solo)
                self.assertEqual(s.loc.id, expected, self.frames[-4:])
                s.cmd_lenter({})
                fight = s.room.ny_fight
                rc = s.combat.rc
                self.assertEqual((fight.run.hp_percent, fight.run.damage_percent, fight.run.reward_percent),
                                 (60, 65, 70))
                fight.step(rc, combat.now())
                self.check_bunker_disengage(rc, [s])
                boss = fight.mob
                rc.after_hostile(s.combat, boss)
                self.assertTrue(all(m.target is s.combat for m in rc.mobs.values()))
                before = len(rc.mobs)
                for percent, count in ((70, 1), (80, 1), (65, 1), (35, 2), (20, 2)):
                    boss.hp = boss.hp_max * percent // 100
                    rc.after_hostile(s.combat, boss)
                    self.assertEqual(len(rc.mobs), before + count * 2)
                    self.assertTrue(all(m.target is s.combat for m in rc.mobs.values()))
                for mob in list(rc.mobs.values()):
                    rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, s.combat)
                self.assertTrue(fight.done)
                self.assertTrue(self.store.quest(mission['q_id'])['complete'])
                self.assertEqual(service.pending(self.store, cid)['reward_percent'], 70)
                s.cmd_q_si(dict(q_type=story.BUNKER_CLAIM))
                preview = self.frames[-1][1]
                self.assertIn(ny.BARMALEY_VACCINE, preview['rew_obj'])
                self.assertIn(ny.SNOWFLAKE, preview['rew_obj'])
                if level in (8, 12, 16):
                    for skill in s.char.skill:
                        skill[0] = level + 1
                s.cmd_chWorld({})
                s.cmd_lenter({})
                self.assertIs(s.room, clearing)
                s.pos = s.room.npcs[mission['mob']].cell - 1
                before = self.store.money(cid)[0]
                s.cmd_q_co(mission)
                s.cmd_q_co(mission)
                self.assertEqual(self.store.money(cid)[0] - before,
                                 {970: 10500, 971: 21000, 969: 38500, 968: 56000}[expected])
                self.assertEqual(s.inv.bag_pieces()[ny.BARMALEY_VACCINE], 1)
                self.assertEqual(self.store.money(cid)[0] - before, preview['rew_afro'])
                for tid, amount in zip(preview['rew_obj'], preview['num_rew_obj']):
                    self.assertEqual(s.inv.bag_pieces()[tid], amount)
                self.assertIsNone(service.pending(self.store, cid))
                s.cmd_q_si(dict(q_type=story.BUNKER_CLAIM))
                self.assertNotIn(ny.BARMALEY_VACCINE, self.frames[-1][1]['rew_obj'])
                talk(story.SNEGUROCHKA, story.BUNKER_CLAIM, False)
                if level in (8, 12, 16):
                    self.assertIs(s.room, clearing)
                    s.cmd_q_co(talk(story.SNEGUROCHKA, 19521))
                    s.cmd_lenter({})
                    self.assertEqual(s.loc.id, 41)
                    s.cmd_q_co(talk(story.FROST, story.TO_OASIS))
                    s.cmd_lenter({})
                    self.assertEqual(s.room.key, service.rules.clearing_key(level + 1))
                    self.assertIsNot(s.room, clearing)
                if level in (6, 18):
                    for bonus in story.BUNKER_BONUSES:
                        talk(story.SNEGUROCHKA, bonus, False)
                    for win in range(2, 27):
                        self.now += 86400
                        claim = talk(story.SNEGUROCHKA, story.BUNKER_CLAIM)
                        fight.missions = {cid: claim['q_id']}
                        fight.bunker_won_at += 86400
                        service.save_victory(fight, self.store)
                        service.save_victory(fight, self.store)
                        self.assertEqual(service.pending(self.store, cid)['victory'], win)
                        for bonus, threshold in story.BUNKER_BONUSES.items():
                            if win == threshold:
                                talk(story.SNEGUROCHKA, bonus, False)
                        before = s.inv.bag_pieces()
                        money = self.store.money(cid)[0]
                        s.cmd_q_co(claim)
                        self.assertIsNone(service.pending(self.store, cid))
                        reward = service.rules.BunkerReward(win, level, 70)
                        self.assertEqual(self.store.money(cid)[0] - money, reward.afro)
                        bag = s.inv.bag_pieces()
                        for tid, count in reward.base_supplies:
                            self.assertEqual(bag[tid] - before.get(tid, 0), count)
                        self.assertEqual(bag[ny.SNOWFLAKE], 2 * min(win, 15))
                        self.assertEqual(bag[ny.BARMALEY_VACCINE], 1)
                    # Collect later, in reverse order, after leaving the clearing.
                    s.cmd_q_co(talk(story.SNEGUROCHKA, 19521))
                    s.cmd_lenter({})
                    s.cmd_q_co(talk(story.FROST, story.TO_OASIS))
                    s.cmd_lenter({})
                    for bonus, threshold in reversed(story.BUNKER_BONUSES.items()):
                        request = talk(story.SNEGUROCHKA, bonus)
                        s.cmd_q_si(dict(q_type=bonus))
                        card = self.frames[-1][1]
                        pieces = service.rules.BunkerReward(threshold, level, 70).bonus
                        self.assertEqual(tuple(zip(card['rew_obj'], card['num_rew_obj'])), pieces)
                        before = s.inv.bag_pieces()
                        s.cmd_q_co(request)
                        s.cmd_q_co(request)
                        for tid, count in pieces:
                            self.assertEqual(s.inv.bag_pieces()[tid] - before.get(tid, 0), count)
                        talk(story.SNEGUROCHKA, bonus, False)
                    self.assertEqual(s.inv.bag_pieces()[ny.BARMALEY_VACCINE], 1)
            self.assertEqual(len(set(rooms_by_tier.values())), 4)
        asyncio.run(exercise())

    def test_bunker_service(self):
        self.bunker_service(3, 10)

    def test_bunker_duo(self):
        self.bunker_service(2, 6)

    def test_bunker_four(self):
        self.bunker_service(4, 14)

    def test_bunker_five(self):
        self.bunker_service(5, 18)

    def test_bunker_timeout(self):
        self.bunker_service(3, 9, timeout=True)

    def test_bunker_mixed_levels(self):
        self.bunker_service(5, 17, levels=(17, 18, 17, 18, 17))

    def test_bunker_helper_without_mission(self):
        self.bunker_service(3, 7, helper=True)

    def test_bunker_low_contribution_keeps_mission_and_daily(self):
        self.bunker_service(3, 9, low_contribution=True)

    def test_bunker_cancel_before_victory_skips_contribution_notice(self):
        self.bunker_service(3, 9, low_contribution=True, cancel=True)

    def bunker_service(self, size, level, timeout=False, levels=None, helper=False, low_contribution=False,
                       cancel=False):
        async def exercise():
            import combat
            import quests
            import ny27_bunker_run as service
            team = self.group()
            lead = team[0]
            party = lead.party()
            while len(team) < size:
                i = len(team)
                aid, _ = self.store.register(f'extra-{i}', 'test-only')
                cid, _ = self.store.create_character(aid, f'Extra{i}', 0, '1')
                party.members.append(cid)
                team.append(self.player(cid))
                self.server.PARTIES.by_char[cid] = party
            del party.members[size:]
            del team[size:]
            import progression
            import ny27_quests as story
            homes = (41, 185, 255, 445, 446)
            for member, rank in zip(team, levels or (level,) * size, strict=True):
                for skill in member.char.skill:
                    skill[0] = rank
                self.rt.online.by_char[member.char_id] = member

            def talk(member, tid, kind):
                eid = next(i for i, n in member.room.npcs.items() if n.type_id == tid)
                member.pos = member.room.npcs[eid].cell - 1
                member.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(tid).index(kind)))
                row = next(r for r in self.store.quests(member.char_id) if r['type'] == kind)
                member.cmd_q_co(dict(mob=eid, q_id=row['q_id'], obj_idx=0))
                member.cmd_lenter({})

            if not levels:
                for member in team:
                    member.go_to(arena.OASIS)
                    member.cmd_lenter({})
            if levels:
                for member, city in zip(team, homes):
                    member.gx, member.gy = world.cell_of(city)
                    member.go_to(city)
                    member.cmd_lenter({})
                    talk(member, story.FROST, story.TO_OASIS)
                    self.assertEqual(member.loc.id, arena.OASIS)
                    self.assertIs(member.room, lead.room)

            def take(s, kind, expect=True, *, assemble=True):
                import ny27_quests
                target = 6539 if kind == 19528 else ny27_quests.BUNKER_GATE
                npc = next(eid for eid, row in s.room.npcs.items() if row.type_id == target)
                cell = s.room.npcs[npc].cell
                adjacent = [c for c in progression.hex_neighbours(cell, s.loc.width, s.loc.height)
                            if c not in s.loc.obstacles and c not in dict(s.loc.spawns)]
                if kind == 19526:
                    self.frames.clear()
                    s.send_npc_info(npc)
                    info = next(p for _, p in self.frames if p.get('name') == target)
                    self.assertEqual(info['res'], ny27_quests.BUNKER_DOOR_RES)
                    self.assertEqual(info['give_quests'], [19526, 19527, 19559, 19525])
                    if assemble:
                        for index, m in enumerate(team):
                            m.pos = adjacent[index]
                s.pos = adjacent[team.index(s)]
                if kind != 19528 or not self.store.has_quest(s.char_id, kind):
                    s.cmd_q_st(dict(mob=npc, q_idx=quests.given_by(target).index(kind)))
                qid = next((r['q_id'] for r in self.store.quests(s.char_id) if r['type'] == kind), None)
                self.assertEqual(bool(qid), expect, self.frames[-4:])
                return dict(mob=npc, q_id=qid, obj_idx=0)

            lead.cmd_q_ca(dict(q_id=take(lead, 19526)['q_id']))
            for member in team:
                mission = take(member, 19528)
                self.assertFalse(self.store.quest(mission['q_id'])['complete'])
                self.assertFalse(quests.kill_progress(self.store, member.char_id, 6546, mandarin=True))
                member.cmd_q_co(mission)
                self.assertIsNotNone(self.store.quest(mission['q_id']))
                if member is lead:
                    lead.cmd_q_ca(dict(q_id=take(lead, 19526)['q_id']))
            cancelled = take(team[-1], 19528)
            team[-1].cmd_q_ca(dict(q_id=cancelled['q_id']))
            lead.cmd_q_ca(dict(q_id=take(lead, 19526)['q_id']))
            take(team[-1], 19528)
            original = list(party.members)
            for ids in ([lead.char_id], original + [900 + i for i in range(6 - size)]):
                party.members[:] = ids
                take(lead, 19526, False)
            party.members[:] = original
            from types import SimpleNamespace
            other_room = SimpleNamespace(loc=lead.loc, players={team[-1]}, npcs=lead.room.npcs)
            with patch.object(team[-1], 'room', other_room):
                take(lead, 19526, False)
            with patch.object(lead, 'answer', wraps=lead.answer) as call:
                signup = take(team[-1], 19526)
                self.assertTrue(any('Начни сбор' in c.args[0] for c in call.call_args_list))
            team[-1].pos = next(n.cell for n in lead.room.npcs.values() if n.type_id == story.SNEGUROCHKA)
            with patch.object(team[-1], 'answer', wraps=team[-1].answer) as notice:
                expired = take(lead, 19526, assemble=False)
                self.assertTrue(any('подтверди готовность' in c.args[0] for c in notice.call_args_list))
            party.members[:] = original + [900 + i for i in range(6 - size)]
            for gateway in (False, True):
                start = len(self.frames)
                with patch.object(lead, 'via_gateway', gateway):
                    lead.cmd_q_co(expired)
                self.assertTrue(self.store.quest(expired['q_id']))
                replies = [(cmd, p) for cmd, p in self.frames[start:]
                           if cmd in ('cmdAck', 'userMsg', 'medicineNotice')]
                expected = [('cmdAck', dict(res=4 if gateway else 3, loot_error=service.GROUP_LIMIT))]
                if gateway:
                    expected.append(('medicineNotice', dict(message=service.GROUP_LIMIT)))
                self.assertEqual(replies, expected)
            party.members[:] = original
            offer = lead.bunker_offer
            for member in team[1:-1]:
                member.cmd_q_co(take(member, 19527))
            last = take(team[-1], 19527)
            self.frames.clear()
            with patch.object(service.time, 'monotonic', return_value=offer.deadline - 30):
                service.remind(self.rt, offer)
            self.assertTrue(any(c == 'medicineNotice' and '30 сек.' in p['message'] for c, p in self.frames))
            with patch.object(service, 'time', SimpleNamespace(time=lambda: self.now,
                                                               monotonic=lambda: offer.deadline - .1)):
                lead.cmd_q_co(expired)
                self.assertTrue(all(m.room is lead.room and m.loc.id == arena.OASIS for m in team))
                self.assertEqual(service.waiting(offer, team), [team[-1].nick])
                self.assertIsNotNone(self.store.quest(expired['q_id']))
            with patch.object(service, 'time', SimpleNamespace(time=lambda: self.now,
                                                               monotonic=lambda: offer.deadline)):
                team[-1].cmd_q_co(last)
                self.assertEqual(service.waiting(offer, team), [team[-1].nick])
                team[-1].bunker_request = None
                self.rt.online.by_char.pop(team[-1].char_id)
                service.expire_offer(self.rt, offer)
                self.rt.online.by_char[team[-1].char_id] = team[-1]
                self.assertIsNone(self.store.quest(expired['q_id']))
                self.assertIsNone(self.store.quest(last['q_id']))
                self.assertTrue(all(getattr(m, 'bunker_ready', None) is None for m in team))
            old = take(lead, 19526)
            with patch.object(service, 'time', SimpleNamespace(monotonic=lambda: offer.deadline + 1)):
                service.expire_offer(self.rt, offer)
                self.assertIsNotNone(self.store.quest(old['q_id']))
            early = take(team[1], 19527)
            lead.cmd_q_ca(dict(q_id=old['q_id']))
            old = take(lead, 19526)
            team[1].cmd_q_co(early)
            self.assertIsNone(self.store.quest(early['q_id']))
            self.assertTrue(self.store.quest(old['q_id']))
            for s in team[1:]:
                s.cmd_q_co(take(s, 19527))
            self.assertIsNone(self.store.quest(signup['q_id']))
            self.server.PARTIES.make_leader(lead, rooms.PLAYER_ID_BASE + team[1].char_id)
            lead.cmd_q_co(old)
            self.server.PARTIES.make_leader(team[1], rooms.PLAYER_ID_BASE + lead.char_id)
            lead.cmd_q_co(old)
            self.assertIsNotNone(self.store.quest(old['q_id']))
            lead.cmd_q_ca(dict(q_id=old['q_id']))
            member_request = take(team[1], 19526)
            team[1].cmd_q_co(member_request)
            self.assertTrue(self.store.quest(member_request['q_id']))
            team[1].cmd_q_ca(dict(q_id=member_request['q_id']))
            if helper:
                team[-1].cmd_q_ca(dict(q_id=take(team[-1], 19528)['q_id']))
            for attempt in range(3):
                if attempt == 2:
                    self.now += 86400
                    for member in team:
                        if service.pending(self.store, member.char_id):
                            first = take(member, 19528)
                            member.cmd_q_co(first)
                            member.cmd_q_co(first)
                            self.assertIsNone(service.pending(self.store, member.char_id))
                        take(member, 19528)
                req = take(lead, 19526)
                lead.cmd_q_co(req)
                self.assertIsNotNone(self.store.quest(req['q_id']))
                for s in team[1:]:
                    s.cmd_q_co(take(s, 19527))
                with patch.object(team[-1], 'room', other_room):
                    lead.cmd_q_co(req)
                    self.assertIsNotNone(self.store.quest(req['q_id']))
                    self.assertTrue(all(m.loc.id == arena.OASIS for m in team))
                self.assertTrue(any(c == 'medicineNotice' and 'Сдай задание «На штурм' in p['message']
                                    for c, p in self.frames))
                ready_offer = lead.bunker_offer
                member = team[-1]
                self.frames.clear()
                member.cmd_q_status(dict(q_type=19527))
                self.assertEqual(self.frames[-1][1]['status'], 0)
                take(member, 19527, False)
                self.assertIs(member.bunker_ready, ready_offer)
                self.assertFalse(service.waiting(ready_offer, team))
                with patch.object(service, 'time', SimpleNamespace(time=lambda: self.now,
                                                                  monotonic=lambda: ready_offer.deadline)):
                    service.expire_offer(self.rt, ready_offer)
                    self.assertIsNotNone(self.store.quest(req['q_id']))
                    with patch.object(party, 'roster_revision', party.roster_revision + 1), \
                            patch.object(member, 'bunker_ready', None):
                        with self.assertRaisesRegex(ValueError, 'отменить «На штурм бункера»'):
                            service.assembly(self.rt, lead)
                lead.cmd_q_co(req)
                expected = 970 if level <= 8 else 971 if level <= 12 else 969 if level <= 16 else 968
                self.assertEqual(lead.loc.id, expected, self.frames[-6:])
                if timeout:
                    lead.cmd_lenter({})
                    room = lead.room
                    room.ny_fight.check_loaded(room)
                    for s in team:
                        s.cmd_lenter({})
                        self.assertEqual(s.loc.id, arena.OASIS)
                        self.assertIsNone(service.pending(self.store, s.char_id))
                    return
                for s in team:
                    s.cmd_lenter({})
                    self.assertIs(s.room, lead.room)
                fight = lead.room.ny_fight
                rc = lead.room.combat
                fight.step(rc, combat.now())
                if size == 2 and attempt == 0:
                    lead.pos = 645
                    lead.cmd_chWorld({'to': 1})
                    lead.cmd_lenter({})
                    self.assertEqual(lead.loc.id, arena.OASIS)
                    self.assertNotIn(lead.char_id, fight.fallen_members)
                    self.assertFalse(service.available(lead, self.store, 19526))
                    lead.cmd_q_co(take(lead, 19525))
                    lead.cmd_lenter({})
                    self.assertIs(lead.room, rc.room)
                    self.assertIs(lead.combat.rc, rc)
                    self.assertIn(lead.char_id, rc.room.bunker_returned)
                self.check_bunker_disengage(rc, team)
                order = list(rc.mobs.values())
                if attempt == 0:
                    order.reverse()
                for mob in order:
                    boss = mob is fight.mob
                    if boss:
                        if cancel:
                            team[-1].cmd_q_ca(dict(q_id=fight.missions[team[-1].char_id]))
                        for s in team:
                            damage = 1 if low_contribution and s is team[-1] else mob.hp_max // 10
                            rc.apply_damage(s.combat, mob, damage, 0)
                    rc.apply_damage(lead.combat, mob, mob.hp, mob.sp)
                    if boss:
                        rc.after_hostile(lead.combat, mob)
                    rc.kill(mob, lead.combat)
                    if boss and attempt == 0:
                        self.assertFalse(fight.done)
                        self.assertEqual(len(rc.mobs), len(order) - 1 + 2 * (len(team) + 1))
                        self.assertIsNone(service.pending(self.store, lead.char_id))
                self.assertFalse(fight.done)
                self.assertEqual(len(rc.mobs), 2 * (len(team) + 1))
                for mob in list(rc.mobs.values()):
                    rc.apply_damage(lead.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, lead.combat)
                self.assertTrue(fight.done)
                if low_contribution:
                    last = team[-1]
                    self.assertEqual(bool(self.store.has_quest(last.char_id, story.BUNKER_CLAIM)), not cancel)
                    self.assertFalse(service.rewarded_today(self.store, last))
                    self.assertIsNone(service.pending(self.store, last.char_id))
                    self.assertIsNotNone(service.pending(self.store, lead.char_id))
                    messages = [p for cmd, p in self.frames if cmd == 'userMsg' and 'Победа не засчитана' in str(p)]
                    self.assertEqual(len(messages), 0 if cancel else 1)
                    return
                if helper:
                    self.assertIsNotNone(service.pending(self.store, lead.char_id))
                    self.assertIsNone(service.pending(self.store, team[-1].char_id))
                    self.assertFalse(service.rewarded_today(self.store, team[-1]))
                    return
                for s in team:
                    deferred = size == 2 and s is team[-1]
                    self.assertEqual(bool(service.pending(self.store, s.char_id)), deferred or attempt != 1)
                    s.cmd_chWorld({})
                    s.cmd_lenter({})
                    self.assertEqual(s.loc.id, arena.OASIS)
                    if deferred:
                        if attempt < 2:
                            continue
                        self.assertEqual(service.pending(self.store, s.char_id)['victory'], 2)
                    if attempt != 1:
                        afro_before = self.store.money(s.char_id)[0]
                        rank = s.skill_level()
                        base = 15000 if rank <= 8 else 30000 if rank <= 12 else 55000 if rank <= 16 else 80000
                        payout = base * {2: 100, 3: 110, 4: 120, 5: 125}[size] // 100
                        prize = take(s, 19528)
                        self.assertTrue(self.store.quest(prize['q_id'])['complete'])
                        s.cmd_q_ca(dict(q_id=prize['q_id']))
                        prize = take(s, 19528)
                        if s is lead:
                            original_give = s.inv.give_pieces
                            before = [dict(r) for r in s.inv.rows()]
                            def fail_after_grant(*args):
                                original_give(*args)
                                raise RuntimeError('simulated inventory interruption')
                            with patch.object(s.inv, 'give_pieces', side_effect=fail_after_grant):
                                s.cmd_q_co(prize)
                            self.assertIsNotNone(service.pending(self.store, s.char_id))
                            self.assertEqual(before, [dict(r) for r in s.inv.rows()])
                            self.assertIsNotNone(self.store.quest(prize['q_id']))
                        with patch.object(s.inv, 'carry_limit', return_value=-1):
                            s.cmd_q_co(prize)
                        self.assertIsNone(service.pending(self.store, s.char_id), self.frames[-4:])
                        self.assertEqual(self.store.money(s.char_id)[0], afro_before + payout)
                        received = [dict(r) for r in s.inv.rows()]
                        s.cmd_q_co(prize)
                        self.assertEqual(received, [dict(r) for r in s.inv.rows()])
                        self.assertEqual(self.store.money(s.char_id)[0], afro_before + payout)
                    take(s, 19528, False)
                    import ny27_rewards
                    owned = ny27_rewards.keys(self.store.db, s.account['id'], s.char_id)
                    self.assertEqual(ny27_rewards.balance(owned), 4 if attempt == 2 else 2)
                    self.assertEqual(s.inv.bag_pieces()[ny.SNOWFLAKE], ny27_rewards.balance(owned))
                    self.assertFalse(ledger.calendar_days(self.store.db, s.account['id']))
                    self.assertEqual(sum(r['type_id'] == ny.BARMALEY_VACCINE for r in s.inv.rows()), 1)
            if not levels:
                for member in team:
                    member.go_to(arena.OASIS)
                    member.cmd_lenter({})
            if levels:
                for member, city in zip(team, homes):
                    talk(member, story.SNEGUROCHKA, 19522 if city == story.NUBIA_MARKET else 19521)
                    self.assertEqual(member.loc.id, city)
                    self.assertEqual((member.gx, member.gy), world.cell_of(city))
        asyncio.run(exercise())

    def start_group(self, team, frost):
        self.enterContext(patch.object(runtime, 'GROUP_ENCOUNTERS', True))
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

    def test_mandarin_personal_last_hit_and_loot(self):
        import copy
        import effects
        import json
        import mobs
        import quests

        async def exercise():
            team = self.group(rescued=False)
            lead, last, observer = team
            tree = next(i for i, n in lead.room.npcs.items() if n.type_id == 6538)
            for player in team:
                player.cmd_q_st(dict(mob=tree, q_idx=quests.given_by(6538).index(19511)))
            rc = lead.room.combat
            def counts():
                return [json.loads(self.store.quests(p.char_id)[0]['progress_json']).get(
                    'obj_num', [0])[0] for p in team]

            def defeat(level, role='mob', killer=last, **kwargs):
                mob = mobs.Mob(self.rt.rooms.ids.npc(), 291, lead.live_cell()+1)
                mob.stats = copy.copy(mob.stats)
                mob.stats.level, mob.stats.role = level, role
                rc.mobs[mob.eid] = mob
                rc.apply_damage(lead.combat, mob, mob.hp - 1, mob.sp)
                rc.apply_damage(killer.combat, mob, 1, 0)
                rc.kill(mob, killer.combat, **kwargs)
                before = counts()
                rc.kill(mob, lead.combat)
                self.assertEqual(counts(), before)
                bag = rc.loot.get(mob.cell)
                if bag:
                    rows = [self.store.item(u) for u in bag.uniqs]
                    fruit = [r for r in rows if r['type_id'] == ny.MANDARIN]
                    if fruit:
                        self.assertEqual(len(fruit), 1)
                        with self.assertRaises(ValueError):
                            self.store.pick_up([fruit[0]['uniq']], lead.char_id, 0)
                        killer.combat.take(bag, fruit)
                        killer.count_bag()
                return mob

            level = last.skill_level()
            defeat(level - 3)
            for role in ('boss', 'object', 'animal'):
                defeat(level, role)
            with patch.object(last, 'training_ground', object()):
                defeat(level)
            with patch.object(last, 'training_effects', {}, create=True):
                defeat(level)
            self.assertEqual(counts(), [0, 0, 0])
            defeat(level - 2)
            self.assertEqual(counts(), [0, 1, 0])
            defeat(level - 3, blueprint_killer_level=level - 1)
            self.assertEqual(counts(), [0, 2, 0])
            last.effects = effects.Effects(last)
            for i, source in enumerate((3789, 60119), 3):
                last.effects.active['mob_drop'] = effects.Active(source, self.now, self.now + 600)
                mob = defeat(level + 1)
                self.assertGreater(mob.scanner_multiplier, 1)
                rc.materialize_loot(mob)
                self.assertEqual(counts(), [0, i, 0])
            for _ in range(17):
                defeat(level)
            self.assertEqual(counts(), [0, 20, 0])
            defeat(level, killer=observer)
            self.assertEqual(counts(), [0, 20, 1])
            self.assertEqual([p.inv.bag_pieces().get(ny.MANDARIN, 0) for p in team], counts())
        asyncio.run(exercise())

    def test_mandarin_deadline_and_retry(self):
        import json
        import quests
        import ny27_quests as event

        async def exercise():
            s = self.player(self.cid, rescued=False)
            tree = next(i for i, npc in s.room.npcs.items() if npc.type_id == event.TREE)
            def take():
                s.cmd_q_st(dict(mob=tree, q_idx=quests.given_by(event.TREE).index(event.RESCUE)))
                return next((r['q_id'] for r in self.store.quests(self.cid) if r['type'] == event.RESCUE), None)

            def collect(n):
                for _ in range(n):
                    base.collect_drop(s.combat)

            def hand_in(qid):
                s.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))

            first = take()
            self.assertTrue(first, self.frames[-4:])
            collect(19)
            self.now += 86400
            collect(1)
            self.assertFalse(self.store.quest(first)['complete'])
            hand_in(first)
            self.assertIsNone(self.store.quest(first))
            self.assertFalse(event.rescued(self.store, self.cid))
            self.assertFalse(getattr(s, 'ny_rescued', False))
            second = take()
            self.assertNotEqual(first, second)
            collect(1)
            self.assertEqual(json.loads(self.store.quest(second)['progress_json'])['obj_num'], [1])
            event.check_mandarins(s, self.store, self.cid, first)
            hand_in(first)
            self.assertIsNotNone(self.store.quest(second))
            self.now += 86400
            event.check_mandarins(s, self.store, self.cid, second)
            self.assertIsNone(self.store.quest(second))
            third = take()
            collect(19)
            self.now += 86399
            s.cmd_q_list({})
            collect(1)
            self.assertTrue(self.store.quest(third)['complete'])
            self.now += 2
            event.check_mandarins(s, self.store, self.cid, third)
            with patch.object(s, 'over_weight', return_value=True):
                hand_in(third)
            self.assertTrue(event.rescued(self.store, self.cid))
            after = [dict(r) for r in s.inv.rows()]
            hand_in(third)
            self.assertIsNone(take())
            self.assertEqual(after, [dict(r) for r in s.inv.rows()])
        asyncio.run(exercise())

    def test_mandarin_offline_and_season_cutoff(self):
        import quests
        import ny27_quests as event

        async def exercise():
            s = self.player(self.cid, rescued=False)
            tree = next(i for i, npc in s.room.npcs.items() if npc.type_id == event.TREE)
            req = dict(mob=tree, q_idx=quests.given_by(event.TREE).index(event.RESCUE))
            s.cmd_q_st(req)
            base.collect_drop(s.combat)
            with patch.object(self.server.outbound, 'close_writer'):
                s.close(force=True)
            self.now += 86399
            s = self.player(self.cid, rescued=False)
            s.cmd_q_list({})
            row = self.store.quests(self.cid)[0]
            self.assertEqual(event.mandarin_deadline(row), self.now + 1)
            with patch.object(self.server.outbound, 'close_writer'):
                s.close(force=True)
            self.now = ny.CLOSE - 30
            s = self.player(self.cid, rescued=False)
            s.cmd_q_list({})
            self.assertFalse(self.store.has_quest(self.cid, event.RESCUE))
            s.cmd_q_st(req)
            qid = self.store.quests(self.cid)[0]['q_id']
            self.assertEqual(event.mandarin_deadline(self.store.quest(qid)), ny.CLOSE)
            for _ in range(20):
                base.collect_drop(s.combat)
            self.now = ny.CLOSE
            s.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))
            self.assertFalse(event.rescued(self.store, self.cid))
            s.cmd_q_st(req)
            self.assertFalse(self.store.has_quest(self.cid, event.RESCUE))
        asyncio.run(exercise())

    def test_pier_frost_visible_but_rescue_progress_is_personal(self):
        import quests
        import ny27_quests as story

        async def exercise():
            hero, neighbour, _ = self.group(rescued=False)
            self.assertIs(hero.room, neighbour.room)
            ids = {npc.type_id: eid for eid, npc in hero.room.npcs.items()}
            frost, tree = ids[story.FROST], ids[story.TREE]
            messages = []
            neighbour.send = lambda cmd, **p: messages.append((cmd, p))
            neighbour.pos = hero.room.npcs[frost].cell - 1
            self.assertTrue(neighbour.quest_npc_reachable(frost))
            hero.cmd_q_st(dict(mob=tree, q_idx=quests.given_by(story.TREE).index(story.RESCUE)))
            qid = self.store.quests(hero.char_id)[0]['q_id']
            for _ in range(20):
                base.collect_drop(hero.combat)
            hero.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))
            self.assertTrue(story.visible(hero, story.FROST))
            self.assertTrue(story.visible(neighbour, story.FROST))
            self.assertFalse(any(c == 'lch' and p.get('newUser') == frost for c, p in messages))
            neighbour.cmd_q_st(dict(mob=frost, q_idx=quests.given_by(story.FROST).index(19520)))
            self.assertNotIn(19520, quests.given_by(story.TREE))
            self.assertTrue(self.store.has_quest(neighbour.char_id, 19520))
            trip = self.store.quests(neighbour.char_id)[0]['q_id']
            neighbour.pos = hero.room.npcs[tree].cell - 1
            neighbour.cmd_q_co(dict(mob=tree, q_id=trip, obj_idx=0))
            self.assertIsNotNone(self.store.quest(trip))
            self.assertIs(hero.room, neighbour.room)
        asyncio.run(exercise())

    def test_rescue_does_not_duplicate_pier_frost(self):
        async def exercise():
            import quests
            s = self.player(self.cid, rescued=False)
            ids = {npc.type_id: eid for eid, npc in s.room.npcs.items()}
            frost, tree = ids[2435], ids[6538]
            def appearances():
                return sum(cmd == 'lch' and p.get('newUser') == frost for cmd, p in self.frames)
            self.assertEqual(appearances(), 1)
            s.cmd_q_st(dict(mob=tree, q_idx=quests.given_by(6538).index(19511)))
            qid = self.store.quests(self.cid)[0]['q_id']
            s.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))
            self.assertEqual(appearances(), 1)
            for _ in range(20):
                base.collect_drop(s.combat)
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
            self.accept_gifts(leader)
            leader.cmd_userMsg({'entry': '/нг санты'})
            room = self.rt.rooms.rooms[leader.ny_key]
            room.ny_fight.check_loaded(room)
            leader.cmd_lenter({})
            leader.cmd_lenter({})
            self.assertEqual(leader.loc.id, arena.OASIS)
            self.assertNotIn(room.key, self.rt.rooms.rooms)
        asyncio.run(exercise())

    def test_missing_bunker_room_returns_each_player_to_safety(self):
        async def exercise():
            s = self.player(self.cid)
            origin = (s.loc.id, s.pos, s.gx, s.gy)
            for loc_id in (970, 971, 969, 968):
                s.ny_key = (loc_id, 'closed')
                s.ny_origin = origin
                s.loc = world.location(loc_id)
                s.save_place()
                saved = self.store.character(self.cid)
                self.assertEqual(tuple(saved[k] for k in ('loc', 'pos', 'gx', 'gy')), origin)
                s.cmd_lenter({})
                self.assertEqual((s.loc.id, s.pos, s.gx, s.gy), origin)
                self.assertIsNone(s.ny_key)
                self.assertIsNone(s.ny_origin)
                s.cmd_lenter({})
            s.loc = world.location(970)
            s.ny_key = (970, 'closed')
            s.save_place()
            self.assertEqual(self.store.character(self.cid)['loc'], arena.OASIS)
            s.cmd_lenter({})
            self.assertNotIn(s.loc.id, arena.PRIVATE_LOCATIONS)
            s.cmd_lenter({})
            self.assertIsNone(s.ny_key)
        asyncio.run(exercise())

    def test_bunker_cutoff_warning_and_exit_without_snegurochka(self):
        async def exercise():
            import ny27_bunker as bunker
            s = self.player(self.cid)
            oasis = s.room
            self.now = ny.midnight(2027, 2, 28) + 23 * 3600 + 29 * 60 + 59
            self.assertTrue(bunker.entry_open(self.now))
            origin = (s.loc.id, s.pos, *world.cell_of(128))
            key = (970, 100)
            self.rt.rooms.get(key)
            s.ny_key, s.ny_origin = key, origin
            s.go_to(970)
            s.cmd_lenter({})
            self.frames.clear()
            self.now += 1
            self.assertFalse(bunker.entry_open(self.now))
            s.expire_bunker(key)
            s.expire_bunker(key)
            self.assertEqual(s.loc.id, 970)
            self.assertEqual(len([c for c, _ in self.frames if c == 'userMsg']), 1)
            for eid, npc in list(oasis.npcs.items()):
                if npc.type_id == 6539:
                    del oasis.npcs[eid]
            self.now = ny.CLOSE
            s.expire_bunker(key)
            s.cmd_lenter({})
            self.assertEqual(s.loc.id, 128)
            self.assertEqual(self.store.character(self.cid)['loc'], 128)
            self.assertIsNone(s.ny_key)
        asyncio.run(exercise())

    def test_bunker_load_crosses_cutoff_but_not_midnight(self):
        async def exercise():
            s = self.player(self.cid)
            origin = (s.loc.id, s.pos, s.gx, s.gy)
            for i, now in enumerate((ny.CLOSE - 1800, ny.CLOSE)):
                self.now = ny.CLOSE - 1801
                key = (970, 300 + i)
                s.ny_key, s.ny_origin = key, origin
                room = self.rt.rooms.get(key)
                s.go_to(970)
                self.now = now
                s.cmd_lenter({})
                if now < ny.CLOSE:
                    self.assertIs(s.room, room)
                    s.return_from_bunker()
                self.assertEqual(s.loc.id, arena.OASIS)
                s.cmd_lenter({})
                self.assertIsNone(s.ny_key)
                self.assertNotIn(s, room.players)
        asyncio.run(exercise())

    def test_bunker_new_transfer_cutoff_all_tiers(self):
        async def exercise():
            s = self.player(self.cid)
            origin = (s.loc.id, s.pos, s.gx, s.gy)
            self.now = ny.CLOSE - 1800
            for loc in arena.BUNKER_IDS:
                s.ny_key, s.ny_origin = (loc, 200), origin
                self.rt.rooms.get(s.ny_key)
                s.go_to(loc)
                self.assertIsNone(s.ny_key)
                self.assertIsNone(s.ny_origin)
                self.assertEqual(s.room.loc.id, arena.OASIS)
        asyncio.run(exercise())

    def test_bunker_native_exit_death_and_expiry(self):
        async def exercise():
            s = self.player(self.cid)
            origin = (s.loc.id, s.pos, s.gx, s.gy)
            import travel
            from itertools import product
            cases = product(sorted(arena.BUNKER_IDS), ('button', 'a', 'stale', 'death', 'timeout'))
            for index, (bunker, action) in enumerate(cases):
                self.now = ny.OPEN
                key = (bunker, index)
                self.rt.rooms.get(key)
                s.ny_key, s.ny_origin = key, origin
                s.go_to(bunker)
                s.cmd_lenter({})
                self.assertEqual(s.room.key, key)
                timer = s._bunker_timer
                self.frames.clear()
                if action == 'death':
                    s.combat.dead = True
                    s.cmd_resurrect({'res_type': 0})
                elif action == 'timeout':
                    self.now = ny.CLOSE
                    s.expire_bunker(key)
                else:
                    with patch.object(s.combat, 'in_combat', return_value=True):
                        s.cmd_chWorld({})
                    self.assertEqual(s.loc.id, bunker)
                    self.frames.clear()
                    if action == 'stale':
                        s.pos = 937
                        s.cmd_chWorld({'to': 1})
                        self.assertEqual(s.loc.id, bunker)
                        self.frames.clear()
                        action = 'a'
                    if action != 'button':
                        s.pos = next(cell for cell, side in travel.exit_sides(s.loc).items() if side == action)
                    s.cmd_chWorld({'to': int(action != 'button')})
                    commands = [cmd for cmd, params in self.frames]
                    self.assertLess(commands.index('cmdAck'), commands.index('lcall'))
                self.assertTrue(timer.cancelled())
                self.assertEqual((s.loc.id, s.pos, s.gx, s.gy), origin)
                self.assertIsNone(s.ny_key)
                self.assertIsNone(s.ny_origin)
                s.cmd_lenter({})
                self.assertEqual(s.room.loc.id, arena.OASIS)
                self.assertEqual(self.store.character(self.cid)['loc'], arena.OASIS)
        asyncio.run(exercise())

    def test_halfa_refugee_route(self):
        self.walk_halfa_letters(19501)

    def test_halfa_baker_route(self):
        self.walk_halfa_letters(19502)

    def walk_halfa_letters(self, letter):
        from ny27_quests import CHILDREN_ROUTE
        import mobs
        import progression
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)

            def approach(tid):
                loc = 41 if tid in (6538, 6540, 425) else 36
                if s.loc.id != loc:
                    s.gx, s.gy = world.cell_of(loc)
                    s.go_to(loc, pos=world.location(loc).entries[0])
                    s.cmd_lenter({})
                    if loc == 36:
                        # Salim stands by the door left of Said. Keep both original residents in place.
                        for npc, x, y in ((48, 34, 72), (44, 24, 52), (426, 20, 53),
                                          (6547, 30, 48), (423, 53, 84)):
                            self.assertNotIn(y * s.loc.width + x, s.loc.obstacles)
                            self.assertNotIn(y * s.loc.width + x, s.loc.entries)
                            self.assertEqual([n.cell for n in s.room.npcs.values() if n.type_id == npc],
                                             [y * s.loc.width + x])
                (eid, cell), = [(i, n.cell) for i, n in s.room.npcs.items() if n.type_id == tid]
                occupied = {n.cell for n in s.room.npcs.values()}
                around = set(progression.hex_neighbours(cell, s.loc.width, s.loc.height)) - occupied
                path = mobs.find_path(s.loc, s.live_cell(), around.__contains__, occupied,
                                      limit=s.loc.width * s.loc.height)
                self.assertTrue(path, (loc, tid, cell))
                s.pos = path[-1]
                return eid

            for q, giver, receiver in ((19500, 6538, 6540), (19501, 6540, 1977),
                                       (19503, 1977, 423), (19504, 423, 6547),
                                       (19505, 6547, 425), (19506, 425, 1977),
                                       (19502, 6540, 426), (19507, 426, 423),
                                       (19508, 423, 6547), (19509, 6547, 425), (19510, 425, 426)):
                if q != 19500 and CHILDREN_ROUTE[q] != CHILDREN_ROUTE[letter]:
                    continue
                s.cmd_q_st(dict(mob=approach(giver), q_idx=quests.given_by(giver).index(q)))
                task, = [r for r in self.store.quests(self.cid) if r['type'] == q]
                s.cmd_q_co(dict(mob=approach(receiver), q_id=task['q_id'], obj_idx=0))
                self.assertTrue(self.store.quest_done(self.cid, q), (q, self.frames[-2:]))

        asyncio.run(exercise())

    def test_nubia_market_intro_and_no_farm_duplicates(self):
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            def visit(loc, x, y):
                self.frames.clear()
                s.gx, s.gy = world.cell_of(loc)
                s.go_to(loc, pos=y * world.location(loc).width + x)
                s.cmd_lenter({})
                return {n.type_id: eid for eid, n in s.room.npcs.items()}

            farm = visit(379, 39, 64)
            self.assertFalse({story.TREE, story.SNOWMAN, story.FROST}.intersection(farm))
            market = visit(story.NUBIA_MARKET, 37, 90)
            self.assertTrue({story.TREE, story.SNOWMAN, story.FROST}.issubset(market))
            self.assertNotIn('6266, 1822', str(self.frames))
            s.cmd_q_status(dict(q_type=story.INTRO))
            self.assertEqual(self.frames[-1][1]['status'], 1)
            s.cmd_q_st(dict(mob=market[story.TREE], q_idx=quests.given_by(story.TREE).index(story.INTRO)))
            row, = self.store.quests(self.cid)
            market = visit(story.NUBIA_MARKET, 34, 91)
            import inventory
            turn = dict(mob=market[story.SNOWMAN], q_id=row['q_id'], obj_idx=0)
            with patch.object(s.inv, 'carry_limit', return_value=-1):
                s.cmd_q_co(turn)
                s.cmd_q_co(turn)
                self.assertTrue(self.store.quest_done(self.cid, story.INTRO))
                self.assertEqual(s.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1})
                bundle, = self.store.items_of(self.cid, type_id=ny.FESTIVE_BUNDLE)
                use = dict(type=inventory.USE_IDLE, obj=inventory.oid_of(bundle))
                s.inv.ss_use(use)
                s.inv.ss_use(use)
                expected = dict(story.masquerade_reward(s.skill_level()))
                self.assertEqual(len(expected), 14)
                self.assertEqual(s.inv.bag_pieces(), expected)
            visit(story.NUBIA_MARKET, 37, 90)
            s.cmd_q_status(dict(q_type=story.INTRO))
            self.assertEqual(self.frames[-1][1]['status'], 0)
        asyncio.run(exercise())

    def test_season_level_boundaries_and_nubia_intro(self):
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            def status(kind):
                s.cmd_q_status(dict(q_type=kind))
                return self.frames[-1][1]['status']

            for town in sorted(story.TREE_LOCATIONS):
                s.gx, s.gy = world.cell_of(town)
                x, y, _ = next(p for p in story.SPAWNS[town] if p[2] == story.FROST)
                s.go_to(town, pos=y * world.location(town).width + x - 1)
                s.cmd_lenter({})
                frost = next(i for i, npc in s.room.npcs.items() if npc.type_id == story.FROST)
                for level in (1, 5, 6, 18, 19, 20):
                    for skill in s.char.skill:
                        skill[0] = level
                    self.assertEqual(status(story.INTRO), level >= 6 or town == story.NUBIA_MARKET)
                    self.assertEqual(status(story.RESCUE), level >= 6)
                    self.assertEqual(status(story.TO_OASIS), 6 <= level <= 18)
                    self.assertEqual(status(story.BOOK_BIND), level >= 6)
                    self.assertEqual(status(story.BOOK_AFRO), level >= 6)
                    self.assertTrue(story.contact(s, frost, story.BOOK_AFRO))
                    self.assertFalse(status(story.BOOK_GOLD))
                    if level == 5:
                        for kind in (story.TO_OASIS, story.BOOK_BIND):
                            s.cmd_q_st(dict(mob=frost, q_idx=quests.given_by(story.FROST).index(kind)))
                            self.assertFalse(self.store.has_quest(self.cid, kind))

        asyncio.run(exercise())

    def test_mansion_level_locked_and_missed_bag(self):
        import travel
        async def exercise():
            s = self.player(self.cid)
            with patch.object(s, 'skill_level', return_value=10):
                self.accept_gifts(s)
                s.cmd_userMsg({'entry': '/нг санты'})
                s.cmd_lenter({})
                rc = s.combat.rc
                rc._step()
                for i, mob in enumerate(list(rc.mobs.values())):
                    rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, s.combat)
                    if i:
                        self.take_gift(s, mob)
            with patch.object(s, 'skill_level', return_value=11):
                s.pos = next(c for c in mansion.STAIRS if travel.side_at(s.loc, c) == 'a')
                s.cmd_chWorld({'to': 1})
                s.cmd_lenter({})
                self.assertTrue(s.room.ny_fight.upstairs)
                self.assertEqual(s.room.ny_fight.level, 10)
                self.assertEqual(s.inv.bag_pieces()[ny.STOLEN_GIFT], 3)
        asyncio.run(exercise())

    def test_field_pages_require_active_book_and_stop_at_six(self):
        from types import SimpleNamespace
        import storage
        async def exercise():
            s = self.player(self.cid)
            rc = s.combat.rc
            def drop():
                with storage.atomic(self.store.db):
                    return mansion.page_drop(rc, SimpleNamespace(cell=s.pos), self.cid)
            self.assertIsNone(drop())
            self.store.take_quest(self.cid, 19545, {'obj_num': [0]*6}, False)
            for _ in ny.BOOK_PAGES:
                row, until = drop()
                rc.add_to_bag(s.pos, [row], until)
                s.combat.open_loot({'target': s.pos})
                s.combat.ss_upd({'s_status': 3})
            self.assertEqual(s.inv.bag_pieces(), dict.fromkeys(ny.BOOK_PAGES, 1))
            self.assertIsNone(drop())
            task = next(r for r in self.store.quests(self.cid) if r['type'] == 19545)
            s.cmd_q_ca(dict(q_id=task['q_id']))
            self.assertFalse(s.inv.bag_pieces())
            self.assertIsNone(drop())
        asyncio.run(exercise())

    def test_mansion_page_bags(self):
        import inventory

        async def exercise():
            self.store.take_quest(self.cid, 19545, {'obj_num': [0]*6}, False)
            s = self.player(self.cid)
            def enter():
                self.accept_gifts(s)
                s.cmd_userMsg({'entry': '/нг санты'})
                s.cmd_lenter({})

            def pickup():
                rc = s.combat.rc
                for cell, bag in list(rc.loot.items()):
                    s.pos = cell
                    s.combat.open_loot({'target': cell})
                    self.assertTrue(s.combat.session_items())
                    s.combat.ss_upd({'s_status': 3})
                self.assertFalse(rc.loot)

            enter()
            with patch.object(mansion.secrets, 'randbelow', side_effect=[0, 1, 0, 0]) as chance:
                self.clear_floor(s, 4)
                self.assertEqual(chance.call_count, 4)
            self.assertEqual(s.inv.bag_pieces(), {ny.STOLEN_GIFT: 4})
            pages = s.room.ny_fight.page_drops
            self.assertEqual(len(set(pages.values())), 3)
            with self.assertRaises(ValueError):
                self.store.pick_up([next(iter(pages))], self.cid + 1, inventory.BAG)
            pickup()
            self.assertEqual(s.inv.bag_pieces(), dict.fromkeys(pages.values(), 1) | {ny.STOLEN_GIFT: 4})
            s.cmd_chWorld({})
            s.cmd_lenter({})
            enter()
            with patch.object(mansion.secrets, 'randbelow', return_value=0) as chance:
                self.clear_floor(s, 6)
                self.assertEqual(chance.call_count, 3)
            pickup()
            self.assertEqual(s.inv.bag_pieces(), dict.fromkeys(ny.BOOK_PAGES, 1) | {ny.STOLEN_GIFT: 10})

        asyncio.run(exercise())

    def test_mansion_abandoned_quest_loot(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid)
            self.store.take_quest(self.cid, story.YAGA_KEYS, {'obj_num': [0]}, False)
            for attempt in range(2):
                self.accept_gifts(s)
                s.cmd_userMsg({'entry': '/нг санты'})
                s.cmd_lenter({})
                rc = s.combat.rc
                rc._step()
                self.assertEqual(len(rc.mobs), 4)
                mob = next(iter(rc.mobs.values()))
                rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                rc.kill(mob, s.combat)
                ids = list(rc.loot[mob.cell].uniqs)
                self.assertEqual({self.store.item(u)['type_id'] for u in ids}, {ny.YAGA_KEY, ny.STOLEN_GIFT})
                self.assertNotIn(ny.YAGA_KEY, s.inv.bag_pieces())
                self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 0)
                if attempt:
                    self.take_gift(s, mob)
                    self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 1)
                    self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 1)
                s.cmd_chWorld({})
                s.cmd_lenter({})
                if not attempt:
                    self.assertTrue(all(self.store.item(u) is None for u in ids))

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'), patch.object(story, 'randbelow', return_value=0), \
                patch.object(mansion.secrets, 'randbelow', return_value=1):
            asyncio.run(exercise())

    def test_mansion_unclaimed_pages(self):
        import combat
        import inventory
        async def exercise():
            self.store.take_quest(self.cid, 19545, {'obj_num': [0]*6}, False)
            s = self.player(self.cid)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            with patch.object(mansion.secrets, 'randbelow', return_value=0):
                self.clear_floor(s, 4)
            rc = s.combat.rc
            pages = dict(s.room.ny_fight.page_drops)
            self.assertEqual(len(pages), 4)
            s.cmd_chWorld({})
            s.cmd_lenter({})
            self.assertTrue(all(self.store.item(u) is None for u in pages))
            self.assertFalse(rc.loot)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            with patch.object(mansion.secrets, 'randbelow', return_value=1) as chance:
                self.clear_floor(s, 6)
                self.assertEqual(chance.call_count, 5)
            self.assertFalse(s.combat.rc.loot)
            row = self.store.create_item(combat.LOOT_OWNER, ny.BOOK_PAGES[0],
                                         **inventory.new_fields(ny.BOOK_PAGES[0]))
            self.store.lay_down({row['uniq']: self.now + 60}, rc.place, 1,
                                drop_owner=self.cid, drop_reason='ny_story')
            self.assertEqual(combat.restore_ground(self.rt.rooms, self.store, self.now), (1, 0))

        asyncio.run(exercise())

    def test_season_journal_full(self):
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False, at_tree=True)
            ordinary = [q for q in quests.QUESTS.values()
                        if q.type not in story.TYPES and not s.log_exempt(q)]
            ids = [self.store.take_quest(self.cid, q.type, q.fresh_progress(), False)
                   for q in ordinary[:self.server.QUEST_LOG_CAPACITY]]
            eid = next(i for i, n in s.room.npcs.items() if n.type_id == story.TREE)
            s.pos = s.room.npcs[eid].cell - 1
            request = dict(mob=eid, q_idx=quests.given_by(story.TREE).index(story.INTRO))
            for gateway in (False, True):
                self.frames.clear()
                with patch.object(s, 'via_gateway', gateway):
                    s.cmd_q_st(request)
                self.assertEqual([cmd for cmd, _ in self.frames], ['cmdAck'])
                ack = self.frames[0][1]
                self.assertEqual(ack['res'], 5 if gateway else 3)
                if not gateway:
                    self.assertIn('Журнал заданий полон', ack['loot_error'])
                self.assertFalse(self.store.has_quest(self.cid, story.INTRO))
            self.store.drop_quest(ids[0], self.cid)
            s.cmd_q_st(request)
            self.assertTrue(self.store.has_quest(self.cid, story.INTRO))
        asyncio.run(exercise())

    def test_storybook(self):
        import ny27_quests as story
        import quests

        def start(s, q):
            npc = story.BOOK_NPCS[q]
            mob = next(i for i, n in s.room.npcs.items() if n.type_id == npc)
            s.pos = s.room.npcs[mob].cell - 1
            s.cmd_q_st(dict(mob=mob, q_idx=quests.given_by(npc).index(q)))
            row = next(r for r in self.store.quests(s.char_id) if r['type'] == q)
            return dict(mob=mob, q_id=row['q_id'], obj_idx=0)

        async def exercise():
            s = self.player(self.cid, at_tree=True)
            peer, _ = self.store.create_character(s.account['id'], 'OtherReader', 0, '1')
            other = self.player(peer, at_tree=True)
            other.inv.create(ny.STORYBOOK)
            pending = start(other, story.BOOK_GOLD)
            second = start(other, story.BOOK_BIND)
            for tid in ny.BOOK_PAGES:
                other.inv.create(tid)
            for day in range(2):
                self.now = ny.OPEN + day * 86400
                for tid in ny.BOOK_PAGES:
                    s.inv.create(tid)
                turn = start(s, story.BOOK_BIND)
                s.cmd_q_co(turn)
                s.cmd_q_co(turn)
                for hero in (s, other):
                    self.assertFalse(story.available(hero, self.store, story.BOOK_BIND))
                if day == 0:
                    idx = quests.given_by(story.FROST).index(story.BOOK_BIND)
                    for gateway in (False, True):
                        with patch.object(other, 'via_gateway', gateway):
                            for handler, request in ((other.cmd_q_co, second),
                                                     (other.cmd_q_st, dict(mob=second['mob'], q_idx=idx))):
                                self.frames.clear()
                                handler(request)
                                ack, = [p for c, p in self.frames if c == 'cmdAck']
                                self.assertEqual(ack['res'], 4 if gateway else 3)
                                self.assertIn('уже собрали книгу', ack['loot_error'])
                                self.assertEqual('страницы пропадут' in ack['loot_error'], handler == other.cmd_q_co)
                                notices = [p['message'] for c, p in self.frames if c == 'medicineNotice']
                                self.assertEqual(notices, [ack['loot_error']] if gateway else [])
                                self.assertFalse(any(c == 'userMsg' for c, _ in self.frames))
                                self.assertIsNotNone(self.store.quest(second['q_id']))
                                self.assertTrue(set(ny.BOOK_PAGES).issubset(other.inv.bag_pieces()))
                    other.cmd_q_ca(dict(q_id=second['q_id']))
                    self.assertTrue(set(ny.BOOK_PAGES).isdisjoint(other.inv.bag_pieces()))
                    self.assertEqual(other.inv.bag_pieces()[ny.STORYBOOK], 1)
                    self.frames.clear()
                    other.cmd_q_st(dict(mob=second['mob'], q_idx=idx))
                    ack, = [p for c, p in self.frames if c == 'cmdAck']
                    self.assertIn('уже собрали книгу', ack['loot_error'])
                    self.assertNotIn('отмене', ack['loot_error'])
                    self.assertFalse(self.store.has_quest(peer, story.BOOK_BIND))
            self.assertEqual(s.inv.bag_pieces()[ny.STORYBOOK], 2)
            self.assertTrue(set(ny.BOOK_PAGES).isdisjoint(s.inv.bag_pieces()))
            self.assertEqual(story.book_gold(s.skill_level()), 200)
            cancel = start(s, story.BOOK_GOLD)
            s.cmd_q_ca(dict(q_id=cancel['q_id']))
            self.assertEqual(s.inv.bag_pieces()[ny.STORYBOOK], 2)
            turn = start(s, story.BOOK_GOLD)
            gold = s.character().gold
            with patch.object(s.character(), 'add_money', side_effect=ValueError('failed payout')):
                s.cmd_q_co(turn)
            self.assertEqual(s.inv.bag_pieces()[ny.STORYBOOK], 2)
            self.assertEqual(self.store.character(self.cid)['gold'], gold)
            self.assertTrue(story.available(s, self.store, story.BOOK_GOLD))
            with patch.object(s, 'skill_level', return_value=17):
                s.cmd_q_co(turn)
                s.cmd_q_co(turn)
            self.assertEqual(self.store.character(self.cid)['gold'], gold + 500)
            self.assertEqual(s.inv.bag_pieces()[ny.STORYBOOK], 1)
            other_gold = other.character().gold
            self.frames.clear()
            other.cmd_q_co(pending)
            ack, = [p for c, p in self.frames if c == 'cmdAck']
            self.assertIn('книга останется', ack['loot_error'])
            other.cmd_q_ca(dict(q_id=pending['q_id']))
            self.assertEqual(other.inv.bag_pieces()[ny.STORYBOOK], 1)
            self.assertEqual(other.character().gold, other_gold)
            self.assertFalse(story.available(other, self.store, story.BOOK_GOLD))
            for player in (s, other):
                self.assertFalse(story.available(player, self.store, story.BOOK_AFRO))
                self.now += 86400
                self.assertFalse(story.available(player, self.store, story.BOOK_GOLD))
                afro = player.character().afro
                turn = start(player, story.BOOK_AFRO)
                player.cmd_q_co(turn)
                player.cmd_q_co(turn)
                self.assertEqual(self.store.character(player.char_id)['afro'], afro + 50000)
                self.assertNotIn(ny.STORYBOOK, player.inv.bag_pieces())

        asyncio.run(exercise())

    def test_pier_tree_layout_and_access(self):
        import mobs
        import progression
        import ny27_quests as story

        pier = story.BOOK_PIER
        loc = world.location(pier)
        self.assertNotIn(pier, story.YAGA_SPAWNS)
        spots = story.SPAWNS[pier]
        positions = {t: (x, y) for x, y, t in spots}
        x, y = positions[story.TREE]
        self.assertEqual(positions[story.SNOWMAN], (x - 3, y))
        self.assertEqual(positions[story.FROST], (x + 3, y + 1))
        self.assertEqual(positions[story.MASK_BOY], (38, 60))
        cells = {b * loc.width + a for a, b, _ in spots}
        self.assertEqual(len(cells), len(spots))
        fixed = {cell for cell, _ in loc.spawns}
        self.assertTrue(cells.isdisjoint(fixed | set(loc.obstacles)))
        for cell in cells:
            def in_reach(c):
                return progression.within_reach(c, cell, loc.width, loc.height)
            self.assertTrue(mobs.find_path(loc, loc.entry_cell(), in_reach, fixed | cells,
                                           limit=loc.width * loc.height), cell)

    def test_masquerade_at_tree(self):
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            boy = next(i for i, n in s.room.npcs.items() if n.type_id == story.MASK_BOY)
            s.pos = s.room.npcs[boy].cell - 1
            q = story.MASQUERADE
            take = dict(mob=boy, q_idx=quests.given_by(story.MASK_BOY).index(q))
            for tid in range(3085, 3091):
                s.inv.create(tid, 1)
            s.cmd_q_st(take)
            row, = self.store.quests(self.cid)
            self.assertTrue(row['complete'])
            s.cmd_q_ca(dict(q_id=row['q_id']))
            self.assertEqual(s.inv.bag_pieces(), dict.fromkeys(range(3085, 3091), 1))
            s.cmd_q_st(take)
            row, = self.store.quests(self.cid)
            s.cmd_q_co(dict(mob=boy, q_id=row['q_id'], obj_idx=0))
            self.assertTrue(self.store.quest_done(self.cid, q))
            import inventory
            self.assertEqual(s.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1})
            bundle, = self.store.items_of(self.cid, type_id=ny.FESTIVE_BUNDLE)
            use = dict(type=inventory.USE_IDLE, obj=inventory.oid_of(bundle))
            give = s.inv.give_pieces

            def fail_last(tid, count):
                if tid == ny.FROZEN_TIME:
                    raise RuntimeError('test interrupted parcel')
                return give(tid, count)

            with patch.object(s.inv, 'give_pieces', side_effect=fail_last) as attempts:
                s.inv.ss_use(use)
                self.assertEqual(attempts.call_count, 14)
            self.assertEqual(s.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1})
            with patch.object(s.inv, 'carry_limit', return_value=-1):
                s.inv.ss_use(use)
                s.inv.ss_use(use)
            self.assertEqual(s.inv.bag_pieces(), dict(story.masquerade_reward(s.skill_level())))
            s.cmd_q_st(take)
            self.assertFalse(self.store.has_quest(self.cid, q))

        with patch.dict(ny.os.environ, LAVA_NY27_COSTUMES='1'):
            asyncio.run(exercise())

    def test_yaga_full_bag_and_retaken_quest(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid)
            s.go_to(story.YAGA_HUT)
            s.cmd_lenter({})
            for q in (story.YAGA_STORY, story.YAGA_TRACK):
                self.store.finish_quest(-1, self.cid, q)
            for attempt in range(2):
                self.store.take_quest(self.cid, story.YAGA_KEYS, {'obj_num': [0]}, False)
                task = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_KEYS)
                for _ in range(2):
                    s.cmd_userMsg({'entry': '/нг ключи'})
                s.combat.open_loot({'target': s.live_cell()})
                self.assertEqual(len(s.combat.session_items()), 6)
                if not attempt:
                    s.cmd_q_ca(dict(q_id=task['q_id']))
                    self.assertFalse(s.combat.session_items())
                else:
                    s.combat.ss_upd({'s_status': 3})
                    s.count_bag()
                    self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 6)
                    self.assertTrue(self.store.quest(task['q_id'])['complete'])
                    self.assertFalse(s.combat.session_items())

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise())

    def test_yaga_chests_on_cancel(self):
        self.check_yaga_chests(cancel=True)

    def test_yaga_chests_on_completion(self):
        self.check_yaga_chests(cancel=False)

    def test_yaga_key_chance_and_mansion(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid)
            self.store.take_quest(self.cid, story.YAGA_KEYS, {'obj_num': [0]}, False)
            low, high = story.YAGA_KEY_PERCENT, story.YAGA_EVENT_KEY_PERCENT
            self.assertEqual((low, high), (5, 25))
            with patch.object(story, 'randbelow', side_effect=[low, low - 1]) as draw:
                for expected in (0, 1):
                    base.collect_drop(s.combat)
                    self.assertEqual(s.inv.bag_pieces().get(ny.YAGA_KEY, 0), expected)
                self.assertEqual(draw.call_count, 2)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            with patch.object(story, 'randbelow', side_effect=[high, high - 1, low, 0]) as draw:
                self.clear_floor(s, 4)
                self.assertEqual(draw.call_count, 4)
            self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 4)

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise())

    def test_yaga_web_journal(self):
        self.check_yaga_chests(cancel=False, web=True)

    def check_yaga_chests(self, cancel, web=False):
        self.enterContext(patch('ny27_quests.randbelow', return_value=0))
        import mobs
        import ny27_quests as story
        import quests

        async def exercise(cancel):
            s = self.player(self.cid, rescued=False)
            def approach(tid):
                eid = next(i for i, n in s.room.npcs.items() if n.type_id == tid)
                cell = s.room.npcs[eid].cell
                occupied = {n.cell for n in s.room.npcs.values()}
                import progression
                around = set(progression.hex_neighbours(cell, s.loc.width, s.loc.height)) - occupied
                if s.live_cell() not in around:
                    path = mobs.find_path(s.loc, s.live_cell(), around.__contains__, occupied,
                                          limit=s.loc.width * s.loc.height)
                    self.assertTrue(path, (tid, cell, around))
                    s.pos = path[-1]
                return eid

            self.assertFalse({story.YAGA, story.ANTELOPE} & {n.type_id for n in s.room.npcs.values()})
            s.cmd_q_st(dict(mob=approach(story.TREE), q_idx=quests.given_by(story.TREE).index(story.YAGA_STORY)))
            self.assertIn(story.YAGA_CELL, [(m['x'], m['y']) for m in self.store.marks(self.cid)])
            s.cmd_chWorld({})
            x, y = story.YAGA_CELL
            s.cmd_moveTo(dict(tx=x + .5, ty=y + .5))
            self.assertEqual(s._map_leg_end, (x + .5, y + .5))
            s.arrival.cancel()
            s.arrive(*s._map_leg_end)
            self.frames.clear()
            s.cmd_chWorld({})
            s.cmd_lenter({})
            self.assertEqual(s.loc.id, story.YAGA_HUT)
            self.assertFalse(any(c == 'lch' and p.get('newUser') in s.room.npcs
                                 and s.room.npcs[p['newUser']].type_id == story.YAGA_CHEST
                                 for c, p in self.frames))
            self.frames.clear()
            for kind, receiver in ((story.YAGA_STORY, story.YAGA), (story.YAGA_TRACK, story.ANTELOPE)):
                if kind == story.YAGA_TRACK:
                    s.cmd_q_st(dict(mob=approach(story.YAGA), q_idx=quests.given_by(story.YAGA).index(kind)))
                row = next(r for r in self.store.quests(self.cid) if r['type'] == kind)
                s.cmd_q_co(dict(mob=approach(receiver), q_id=row['q_id'], obj_idx=0))
                self.assertTrue(self.store.quest_done(self.cid, kind))
            yaga_id, = [i for i, n in s.room.npcs.items() if n.type_id == story.YAGA]
            self.assertFalse(any(c == 'lch' and p.get('lostUser') == yaga_id for c, p in self.frames))
            antelope = approach(story.ANTELOPE)
            s.cmd_q_st(dict(mob=antelope, q_idx=quests.given_by(story.ANTELOPE).index(story.YAGA_KEYS)))
            row = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_KEYS)
            boxes = {i: n.cell for i, n in s.room.npcs.items() if n.type_id == story.YAGA_CHEST}
            self.assertEqual(len(set(boxes.values())), 6)
            self.assertEqual({p['newUser'] for cmd, p in self.frames if cmd == 'lch'
                              and p.get('newUser') in boxes}, set(boxes))
            for cell in boxes.values():
                self.assertTrue(mobs.find_path(s.loc, s.pos, lambda c: c == cell - 1,
                                               set(boxes.values()), limit=s.loc.width * s.loc.height))
            self.frames.clear()
            yaga = approach(story.YAGA)
            request = dict(mob=yaga, q_id=row['q_id'], obj_idx=0)
            s.combat.count_kill(291, mandarin=False)
            self.assertNotIn(ny.YAGA_KEY, s.inv.bag_pieces())
            with patch.object(s.inv, 'carry_limit', return_value=-1):
                for _ in range(5):
                    base.collect_drop(s.combat)
            s.cmd_q_co(request)
            self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 5)
            self.assertTrue(story.visible(s, story.YAGA_CHEST))
            if cancel:
                s.cmd_q_ca(dict(q_id=row['q_id']))
            else:
                s.cmd_userMsg({'entry': '/нг ключи'})
                self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 5)
                self.assertIn(s.live_cell(), s.combat.rc.loot, self.frames[-2:])
                s.combat.open_loot({'target': s.live_cell()})
                s.combat.ss_upd({'s_status': 3})
                s.count_bag()
                self.assertTrue(self.store.quest(row['q_id'])['complete'], self.frames[-2:])
                # Unrelated kill and delivery tasks must not be replayed as progress.
                other_ids = {self.store.take_quest(self.cid, t, quests.get(t).fresh_progress(), False)
                             for t in (667, 19501)}
                original = {qid: dict(self.store.quest(qid)) for qid in other_ids}
                s.via_gateway = web
                start = len(self.frames)
                s.cmd_q_co(request)
                s.cmd_q_co(request)
            base.collect_drop(s.combat)
            self.assertNotIn(ny.YAGA_KEY, s.inv.bag_pieces())
            if not cancel:
                for kind in story.YAGA_OPEN:
                    eid = next(i for i, cell in boxes.items() if story.chest_quests(s.loc, cell) == [kind])
                    task = next(r for r in self.store.quests(self.cid) if r['type'] == kind)
                    self.assertTrue(task['complete'])
                    lists = [p for c, p in self.frames[start:] if c == 'q_list']
                    if web:
                        rows = self.store.quests(self.cid)
                        self.assertEqual(lists, [dict(q_id=[r['q_id'] for r in rows],
                                                      q_types=[r['type'] for r in rows])])
                    else:
                        self.assertEqual(lists, [dict(q_id=[task['q_id']], q_types=[kind], q_append=1)])
                    self.assertFalse(any(c.startswith('q_di_') and p['q_id'] in other_ids
                                         for c, p in self.frames))
                    if kind == story.YAGA_OPEN[0]:
                        other = next(i for i in boxes if i != eid)
                        s.pos = boxes[other] - 1
                        s.cmd_q_co(dict(mob=other, q_id=task['q_id'], obj_idx=0))
                        self.assertFalse(self.store.quest_done(self.cid, kind))
                        s.cmd_q_ca(dict(q_id=task['q_id']))
                        s.pos = boxes[eid] - 1
                        s.cmd_q_st(dict(mob=eid, q_idx=0))
                        task = next(r for r in self.store.quests(self.cid) if r['type'] == kind)
                    s.pos = boxes[eid] - 1
                    s.send_npc_info(eid)
                    self.assertNotIn(story.chest_prize(self.store, self.cid, kind), s.inv.bag_pieces())
                    req = dict(mob=eid, q_id=task['q_id'], obj_idx=0)
                    start = len(self.frames)
                    s.cmd_q_co(req)
                    self.assertTrue(self.store.quest_done(self.cid, kind), self.frames[-2:])
                    before = s.inv.bag_pieces()
                    self.assertEqual(before[story.chest_prize(self.store, self.cid, kind)], 1)
                    s.cmd_q_co(req)
                    self.assertEqual(before, s.inv.bag_pieces())
                self.assertFalse(any(c == 'q_list' for c, _ in self.frames[start:]))
                self.assertEqual({qid: dict(self.store.quest(qid)) for qid in other_ids}, original)
                self.assertEqual(s.inv.bag_pieces()[ny.SNOWFLAKE], 6)
            self.assertFalse(story.visible(s, story.YAGA_CHEST))
            self.assertEqual({p['lostUser'] for cmd, p in self.frames if cmd == 'lch'
                              and p.get('lostUser') in boxes}, set(boxes))
            self.assertEqual(self.store.quest_done(self.cid, story.YAGA_KEYS), not cancel)
            self.assertFalse(self.store.marks(self.cid))
            for q, expected in ((story.YAGA_DAILY, not cancel), (story.YAGA_KEYS, cancel)):
                s.cmd_q_status(dict(q_type=q))
                self.assertEqual(self.frames[-1][1]['status'], int(expected))

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise(cancel))

    def test_yaga_story_level_at_pier(self):
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            tree = next(i for i, npc in s.room.npcs.items() if npc.type_id == story.TREE)
            request = dict(mob=tree, q_idx=quests.given_by(story.TREE).index(story.YAGA_STORY))
            for level in (1, 5, 6):
                with patch.object(s, 'skill_level', return_value=level):
                    s.cmd_q_st(request)
                    self.assertEqual(self.store.has_quest(self.cid, story.YAGA_STORY), level >= 6)

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise())

    def test_yaga_east_exit_and_level(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid, rescued=False)
            x, y = story.YAGA_CELL
            for level in (1, 5, 6):
                s.cmd_chWorld({})
                self.assertTrue(s.on_map)
                s.gx, s.gy = x, y
                with patch.object(s, 'skill_level', return_value=level):
                    s.cmd_chWorld({})
                self.assertEqual(s.loc.id, story.YAGA_HUT)
                s.cmd_lenter({})
            s.pos = 64 * s.loc.width + s.loc.width - 1
            s.cmd_chWorld({'to': 1})
            self.assertEqual(s.loc.id, world.pack(x + 1, y))

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise())

    def test_yaga_map_square_and_label_follow_season(self):
        import bootstrap_http as http
        import ny27_quests as story
        from pathlib import Path
        tile = http._HUT_TILE
        path = Path(world.RES) / tile
        if path.is_file():
            original = path.read_bytes()
        else:
            # Minimal clients omit the world imagery. Exercise the same JPEG
            # painter on a neutral tile, including the end-of-season restore.
            import jpeg_blocks
            from map_cells import TILE
            original = jpeg_blocks.make(TILE, TILE, [[[128] * TILE for _ in range(TILE)] for _ in range(3)])
        labels = 'database/locations.xml'
        xml = b'<data></data>'
        self.assertNotEqual(http.seasonal_map_resource(tile, original), original)
        result = http.seasonal_map_resource(labels, xml)
        self.assertIn('Избушка Бабы Яги'.encode(), result)
        self.assertEqual(http.seasonal_map_resource(labels, result), result)
        self.now = ny.CLOSE
        self.assertEqual(http.seasonal_map_resource(labels, xml), xml)
        self.assertEqual(http.seasonal_map_resource(tile, original), original)

    def test_yaga_map_walk_and_goto_before_story(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid, rescued=False)
            x, y = story.YAGA_CELL
            s.cmd_chWorld({})
            self.assertTrue(s.on_map)
            self.assertEqual((int(s.gx), int(s.gy)), world.cell_of(41))
            s.cmd_moveTo(dict(tx=x + .5, ty=y + .5))
            self.assertEqual(s._map_leg_end, (x + .5, y + .5))
            s.arrival.cancel()
            s.arrive(*s._map_leg_end)
            s.cmd_chWorld({})
            for action in (None, (None, x, y), (story.YAGA_HUT,)):
                if action:
                    s.admin_goto(*action)
                self.assertEqual(s.loc.id, story.YAGA_HUT)
                self.frames.clear()
                s.cmd_lenter({})
                npc = next(i for i, n in s.room.npcs.items() if n.type_id == story.YAGA)
                self.assertTrue(any(c == 'lch' and p.get('newUser') == npc for c, p in self.frames))
                self.assertFalse(story.available(s, self.store, story.YAGA_DAILY))
                s.cmd_chWorld({})
                self.assertTrue(s.on_map)
                self.assertEqual((int(s.gx), int(s.gy)), (x, y))
            self.now = ny.CLOSE
            s.admin_goto(None, x, y)
            self.assertEqual(s.loc.id, world.pack(x, y))

        asyncio.run(exercise())

    def test_yaga_global_entry_and_shutdown(self):
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid, rescued=False)
            x, y = story.YAGA_CELL
            self.assertTrue(world.passable(x, y))
            self.assertEqual(world.location_at(x, y), world.pack(x, y))
            s.cmd_chWorld({})
            self.assertTrue(s.on_map)
            s.gx, s.gy = x + 0.25, y + 0.5
            s.cmd_chWorld({})
            self.assertEqual(s.loc.id, story.YAGA_HUT, str(self.frames[-3:])[-300:])
            s.cmd_lenter({})
            self.assertIn(story.YAGA, [npc.type_id for npc in s.room.npcs.values()])
            self.now = ny.CLOSE
            s.cmd_chWorld({})
            self.assertTrue(s.on_map)
            self.assertEqual((int(s.gx), int(s.gy)), (x, y))
            s.cmd_chWorld({})
            self.assertEqual(s.loc.id, world.pack(x, y))

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise())

    def test_frost_position_and_oasis_departure_match_every_tree(self):
        import ny27_quests as story
        import travel
        import quests
        self.assertEqual(story.TREE_LOCATIONS, {41, 185, 255, 445, 446})
        for lookup in (quests.given_by, quests.taken_by):
            for kind in (story.BOOK_BIND, story.TO_OASIS):
                self.assertIn(kind, lookup(story.FROST))
                self.assertNotIn(kind, lookup(story.TREE))
        for town in story.TREE_LOCATIONS:
            points = {t: (x, y) for x, y, t in story.SPAWNS[town]}
            x, y = points[story.TREE]
            fx, fy = points[story.FROST]
            # Odd rows shift half a hex right.
            self.assertEqual((2 * (fx - x) + fy % 2 - y % 2, fy - y), (7, 1))
            self.assertLess(points[story.SNOWMAN][0], x)
            loc = world.location(town)
            self.assertTrue(set(loc.entries).isdisjoint(b * loc.width + a for a, b in points.values()))
            self.assertEqual(travel.quest_way(loc, story.TO_OASIS)['cells'], [[fx, fy]])
            self.assertEqual(story.BOOK_NPCS[story.BOOK_BIND], story.FROST)

    def test_town_trees_and_exit_after_shutdown(self):
        import mobs
        import ny27_quests as story
        import quests

        async def exercise():
            s = self.player(self.cid, rescued=False)
            def travel(npc, kind):
                eid = next(i for i, n in s.room.npcs.items() if n.type_id == npc)
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(npc).index(kind)))
                self.assertTrue(self.store.has_quest(self.cid, kind), (s.gx, s.gy, s.pos, str(self.frames[-2:])[-320:]))
                qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
                s.cmd_lenter({})

            for town in (255, 445, 446, 185):
                self.now = ny.midnight(2026, 12, 23)
                loc = world.location(town)
                s.gx, s.gy = world.cell_of(town)
                group = story.SPAWNS[town]
                occupied = {cell for cell, _ in loc.spawns}
                cells = [y * loc.width + x for x, y, _ in group]
                self.assertFalse(occupied.intersection(cells))
                for cell in cells:
                    self.assertTrue(mobs.find_path(loc, loc.entry_cell(), lambda c: c == cell - 1,
                                                   occupied.union(cells), limit=loc.width * loc.height))
                s.go_to(town, pos=cells[0] - 1)
                s.cmd_lenter({})
                self.assertTrue(story.visible(s, story.FROST))
                s.pos = cells[2] - 1
                travel(story.FROST, 19520)
                self.assertEqual(s.loc.id, arena.OASIS, self.frames[-2:])
                self.now = ny.CLOSE + 10
                path = mobs.find_path(s.loc, s.pos, lambda c: c == 64 * s.loc.width + 26,
                                      dict(s.loc.spawns), limit=s.loc.width * s.loc.height)
                self.assertTrue(path)
                s.pos = path[-1]
                travel(story.SNEGUROCHKA, 19522 if town == story.NUBIA_MARKET else 19521)
                self.assertEqual(s.loc.id, town, self.frames[-2:])
                self.assertNotIn(s.pos, occupied.union(cells))
        asyncio.run(exercise())

    def test_oasis_returns_to_individual_city_after_close(self):
        import travel
        self.now = ny.CLOSE
        oasis = world.location(arena.OASIS)
        for loc in (41, 188, 49, 128, 185, 41):
            point = world.cell_of(loc)
            quest = 19522 if loc == 185 else 19521
            back = travel.plan_quest_way(oasis, quest, *point)
            self.assertEqual((back.loc_id, back.gx, back.gy), (loc, *point))
            self.assertNotIn(back.pos, world.location(loc).obstacles)

    def test_oasis_native_quest_after_shutdown(self):
        async def exercise():
            import quests
            s = self.player(self.cid)
            self.now = ny.CLOSE + 10
            s.gx, s.gy = world.cell_of(128)
            npc = next(eid for eid, row in s.room.npcs.items() if row.type_id == 6539)
            s.cmd_q_st(dict(mob=npc, q_idx=quests.given_by(6539).index(19521)))
            qid = self.store.quests(self.cid)[0]['q_id']
            s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
            self.assertEqual(s.loc.id, 128, self.frames[-2:])
            s.cmd_lenter({})
            self.assertEqual(self.store.character(self.cid)['loc'], 128)
        asyncio.run(exercise())

    def test_bunker_defeat_does_not_depend_on_leader(self):
        from types import SimpleNamespace
        from ny27_bunker import finish_if_defeated
        ended = []
        fight = SimpleNamespace(done=False)
        def finish(room):
            fight.done = True
            ended.append(room.loc.id)
        fight.finish = finish
        team = [SimpleNamespace(dead=True), SimpleNamespace(dead=False)]
        room = SimpleNamespace(ny_fight=fight, loc=world.location(970))
        rc = SimpleNamespace(room=room, fighters=lambda: team)
        finish_if_defeated(rc)
        self.assertFalse(ended)
        team[1].dead = True
        finish_if_defeated(rc)
        finish_if_defeated(rc)
        self.assertEqual(ended, [970])

    def test_bunker_damage_and_effective_support(self):
        async def exercise():
            import mobs
            import ny27_bunker as bunker
            team = self.group()
            a, b, c = team
            fight = arena.Fight(self.rt, 'guard', team, self.now)
            fight.key = (970, id(fight))
            room = self.rt.rooms.get(fight.key)
            room.ny_fight = fight
            fight.started = True
            fight.step = lambda rc, t: None
            for player in team:
                player.ny_origin = (player.loc.id, player.pos, player.gx, player.gy)
                player.ny_key = fight.key
                player.go_to(970)
                player.cmd_lenter({})
            rc = room.combat
            boss = mobs.Mob(8100001, 4945, a.pos)
            rc.mobs[boss.eid] = fight.mob = boss
            rc.apply_damage(a.combat, boss, 5, 0)
            self.assertFalse(fight.contributors)  # not yet marked as the boss
            bunker.prepare_guard(bunker.BunkerRun.from_roster(fight.levels), boss, 'barmaley')
            boss.stats.hp_max = boss.hp = 1500
            boss.stats.sp_max = boss.sp = 501
            b.pos = c.pos = a.pos
            def heal(source, target, hp, sp):
                target.char.hp = target.char.hp_max - hp
                target.char.sp = target.char.sp_max - sp
                dose = source.inv.create(6074)
                source.combat.heal_now(dose['uniq'], target.combat)
                self.assertIsNone(self.store.item(dose['uniq']))
            original = c.ny_key
            c.ny_key = None
            bunker.record_contribution(fight, a.combat, 50, 0, patient=c.combat)
            bunker.record_contribution(fight, c.combat, 50, 0)
            c.ny_key = original
            self.assertFalse(fight.contributors)
            heal(c, c, 30, 30)
            self.assertFalse(fight.contributors)
            rc.apply_damage(a.combat, boss, 8, 3)
            heal(a, c, 5, 4)
            self.assertEqual(fight.contributors[a.char_id], 20)
            self.assertFalse(bunker.qualified_contributors(fight, boss))
            boss.stats.sp_max = 500
            self.assertEqual(bunker.qualified_contributors(fight, boss), {a.char_id})
            boss.stats.sp_max = 501
            rc.apply_damage(a.combat, boss, 1, 0)
            heal(b, c, 9, 12)
            self.assertEqual(bunker.qualified_contributors(fight, boss), {a.char_id, b.char_id})
            rc.apply_damage(c.combat, boss, 0, 20)
            self.assertTrue(rc.apply_damage(a.combat, boss, 9999, 9999))
            self.assertEqual(fight.contributors[a.char_id], 2001 - 20 + 9)
            with patch.object(arena.rewards, 'award', side_effect=AssertionError('legacy reward')):
                rc.kill(boss, a.combat)
                self.assertTrue(fight.done)
                self.assertEqual(fight.bunker_qualified, {a.char_id, b.char_id})
                fight.victory(rc, boss)
                self.assertEqual(fight.bunker_qualified, {a.char_id, b.char_id})
        asyncio.run(exercise())

    def test_bunker_individual_death_return(self):
        self.bunker_return_scenario(False)

    def test_bunker_last_survivor_dies_during_return(self):
        self.bunker_return_scenario(True)

    def test_bunker_first_death_winner(self):
        self.bunker_return_scenario(False, first_only=True)

    def test_bunker_voluntary_exit_after_return_is_not_second_death(self):
        self.bunker_return_scenario(False, leave=True)

    def bunker_return_scenario(self, wipe, first_only=False, leave=False):
        async def exercise():
            import quests
            import ny27_bunker as bunker
            team = self.group()
            fight = arena.Fight(self.rt, 'guard', team, self.now)
            fight.key = (970, id(fight))
            room = self.rt.rooms.get(fight.key)
            room.ny_fight = fight
            fight.started = True
            fight.step = lambda rc, t: None
            for player in team:
                player.ny_origin = (player.loc.id, player.pos, player.gx, player.gy)
                player.ny_key = fight.key
                player.go_to(970)
                player.cmd_lenter({})
            rc = room.combat
            def die_and_return(s):
                fight.contributors[s.char_id] = 123 if s is team[0] else 1
                rc.kill(s.combat, None)
                s.cmd_resurrect({'res_type': 0})
                s.cmd_lenter({})
                self.assertEqual(s.loc.id, arena.OASIS)
                self.assertEqual(fight.contributors[s.char_id], 123 if s is team[0] else 1)
                self.assertIn(s.char_id, fight.fallen_members)
            def confirm(s):
                npc = next(eid for eid, row in s.room.npcs.items() if row.type_id == 6539)
                s.cmd_q_st(dict(mob=npc, q_idx=quests.given_by(6539).index(19525)))
                qid = next(row['q_id'] for row in self.store.quests(s.char_id) if row['type'] == 19525)
                s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
                self.assertEqual(s.loc.id, 970, self.frames[-2:])
                self.assertIsNone(self.store.quest(qid))
                self.assertFalse(self.store.quest_done(s.char_id, 19525))
                s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
                self.assertEqual(s.ny_key, fight.key)
            if wipe:
                s = team[0]
                die_and_return(s)
                confirm(s)
                rc.kill(team[1].combat, None)
                self.assertFalse(fight.done)
                rc.kill(team[2].combat, None)
                self.assertTrue(fight.done)
                self.assertFalse(fight.bunker_recipients)
                self.assertFalse(fight.reserve_bunker_reward_locked(self.store, s.char_id))
                s.cmd_lenter({})
                self.assertEqual(s.loc.id, arena.OASIS)
                s.cmd_lenter({})
                self.assertNotIn(s.char_id, getattr(room, 'bunker_returned', ()))
                self.assertIsNone(bunker.return_room(s))
                return
            for s in team[:2]:
                die_and_return(s)
                if first_only:
                    continue
                confirm(s)
                self.assertNotIn(s.char_id, getattr(room, 'bunker_returned', ()))
                s.cmd_lenter({})
                self.assertIs(s.room, room)
                self.assertIs(s.combat.rc, rc)
                self.assertIn(s.char_id, room.bunker_returned)
                self.assertNotIn(s.char_id, fight.fallen_members)
                if leave and s is team[0]:
                    s.return_from_bunker()
                    s.cmd_lenter({})
                    self.assertEqual(s.loc.id, arena.OASIS)
                    continue
                die_and_return(s)
                self.assertIsNone(bunker.return_room(s))
            if not first_only:
                self.assertEqual(room.bunker_returned, {s.char_id for s in team[:2]})
            import mobs
            import storage
            boss = mobs.Mob(8100002, 4945, team[2].pos)
            rc.mobs[boss.eid] = fight.mob = boss
            bunker.prepare_guard(bunker.BunkerRun.from_roster(fight.levels), boss, 'barmaley')
            boss.stats.hp_max = boss.hp = 1500
            boss.stats.sp_max = boss.sp = 500
            self.assertFalse(fight.reserve_bunker_reward_locked(self.store, team[0].char_id))
            self.assertTrue(rc.apply_damage(team[2].combat, boss, 1500, 500))
            rc.kill(boss, team[2].combat)
            self.assertEqual(fight.bunker_qualified, {team[0].char_id, team[2].char_id})
            expected = {team[2].char_id} if leave else {team[0].char_id, team[2].char_id}
            self.assertEqual(fight.bunker_recipients, expected)
            with storage.atomic(self.store.db):
                reserve = fight.reserve_bunker_reward_locked
                self.assertEqual(bool(reserve(self.store, team[0].char_id)), not leave)
                self.assertFalse(reserve(self.store, team[0].char_id))
                self.assertFalse(reserve(self.store, team[1].char_id))
                self.assertTrue(reserve(self.store, team[2].char_id))
        asyncio.run(exercise())

    def test_disconnect_at_nine_and_resume(self):
        async def exercise():
            s = self.player(self.cid)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            self.clear_floor(s, 4)
            s.cmd_userMsg({'entry': '/нг дальше'})
            s.cmd_lenter({})
            fight = s.room.ny_fight
            self.clear_floor(s, 5)
            self.assertIsNone(fight.mob)
            with patch.object(self.server.outbound, 'close_writer'):
                s.close(force=True)
            saved = self.store.character(self.cid)
            self.assertEqual(saved['loc'], arena.OASIS)
            self.assertNotIn(fight.key, self.rt.rooms.rooms)
            self.assertEqual(arena.gifts(self.store, self.cid, 0), 9)
            self.assertFalse(ledger.pending(self.store, self.cid))
            s = self.player(self.cid)
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            rc = s.combat.rc
            rc._step()
            self.assertEqual(len(rc.mobs), 1)
            mob, = rc.mobs.values()
            self.assertEqual(mob.type_id, 2430)
            rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
            rc.kill(mob, s.combat)
            self.take_gift(s, mob)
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
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid)), 2)
        self.assertEqual(set(ledger.pending(self.store, self.cid)), {'group'})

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

    def test_mansion_backlog_in_backpack(self):
        import ny27_rewards as rewards
        for day in (1, 2):
            for i in range(10):
                self.assertIsNotNone(mansion.credit(self.store, self.cid, (1 << i) - 1, i))
            rewards.restore_snow(self.store, self.cid)
            self.assertEqual(self.inv.bag_pieces()[ny.STOLEN_GIFT], 10 * day)
            self.now += 86400
        for left in (10, 0):
            import storage
            with storage.atomic(self.store.db):
                self.assertIsNone(arena.turn_in_locked(self.store, self.cid, 10, include_past=True))
            self.assertEqual(self.inv.bag_pieces().get(ny.STOLEN_GIFT, 0), left)
        self.assertEqual(len(ledger.boxes(self.store, self.cid)), 2)

    def test_entry_cutoff_still_allows_turn_in(self):
        async def exercise():
            s = self.player(self.cid)
            self.now = ny.LAST_ENTRY
            self.accept_gifts(s)
            s.cmd_userMsg({'entry': '/нг санты'})
            self.assertEqual(s.loc.id, arena.OASIS)
            for i in range(10):
                mansion.credit(self.store, self.cid, (1 << i)-1, i)
            s.cmd_userMsg({'entry': '/нг сдать'})
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)
            self.now = ny.CLOSE
            self.assertIsNone(mansion.credit(self.store, self.cid, 0, 0))
        asyncio.run(exercise())

    def test_expired_item_waits_for_server_cleanup(self):
        import inventory
        item = self.inv.create(60119)
        oid = inventory.oid_of(item)
        self.now = ny.EXPIRY
        self.assertIsNotNone(self.store.item(item['uniq']))
        self.inv.use_delete(dict(obj=oid))
        self.assertEqual(self.frames[-1][1]['res'], inventory.RES_REFUSED)
        self.assertIsNotNone(self.store.item(item['uniq']))
        import ny27_rewards
        ny27_rewards.expire_snow(self.store, self.rt.online)
        self.assertFalse(self.inv.rows())
        self.inv.use_delete(dict(obj=oid))
        self.assertEqual(self.frames[-1][1]['res'], inventory.RES_NOT_FOUND)


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Journey)
