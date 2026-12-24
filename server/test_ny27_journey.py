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
        s.pos = 90 * s.loc.width + 27
        if rescued:
            if not self.store.quest_done(cid, 19511):
                self.store.finish_quest(-1, cid, 19511)
        if (not rescued if at_tree is None else at_tree):
            s.loc = world.location(41)
            s.pos = 60 * s.loc.width + 29
        s.enter_location()
        s.cmd_lenter({})
        return s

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
            with patch('ny27_certificate.time.monotonic', return_value=100) as clock:
                for now in (100, 100.1, 161):
                    clock.return_value = now
                    s.cmd_ss_use(packet)
                    self.assertEqual(self.store.spec_slots(self.cid), 4)
                clock.return_value = 163
                s.cmd_ss_use(packet)
                s.cmd_ss_use(packet)
            self.assertEqual(self.store.spec_slots(self.cid), 5, self.frames[-3:])
            self.assertIsNone(self.store.item(cert['uniq']))
            self.assertEqual(s.character().spec_cost(), (0, 0))
            self.assertEqual(self.store.money(self.cid)[1], 7000)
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

    def test_mansion_titles_match_on_both_floors(self):
        for _, _, first, second, *_ in arena.TIERS:
            self.assertEqual(world.location(first).title, world.location(second).title)
            self.assertEqual(world.overlay_index()[second]['title'], world.location(second).title)

    def test_mansion_walkable_stairs(self):
        import progression
        import quests
        import travel

        def routes(player):
            loc = player.loc
            start = player.live_cell()
            self.assertIn(start, loc.entries)
            self.assertNotIn(start, loc.obstacles)
            paths = {start: [start]}
            todo = [start]
            for cell in todo:
                for n in progression.hex_neighbours(cell, loc.width, loc.height):
                    if n not in paths and n not in loc.obstacles:
                        paths[n] = paths[cell] + [n]
                        todo.append(n)
            self.assertTrue(all(c in paths for c, _ in loc.spawns))
            return paths

        async def exercise():
            s = self.player(self.cid, rescued=False, at_tree=False)
            for level, lower, upper in ((6, 1294, 1290), (12, 1287, 1286), (18, 1284, 1283)):
                for stair in (5993, 6558):
                    with patch.object(s, 'skill_level', return_value=level):
                        npc = next(i for i, n in s.room.npcs.items() if n.type_id == 6539)
                        s.cmd_q_st(dict(mob=npc, q_idx=quests.given_by(6539).index(19531)))
                        qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == 19531)
                        s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
                        s.cmd_lenter({})
                        self.assertEqual(s.loc.id, lower)
                        paths = routes(s)
                        self.assertEqual(set(travel.exit_sides(s.loc)).intersection(paths), mansion.STAIRS)
                        self.assertTrue(all(travel.side_at(s.loc, c) == 'a' for c in mansion.STAIRS))
                        old = s.ny_key
                        self.clear_floor(s, 4)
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
                        if stair == 5993:
                            s.cmd_moveTo({'path': upper_paths[3808]})
                            s.room.motion.advance(asyncio.get_running_loop().time() + 120)
                            self.assertEqual(s.live_cell(), 3808)
                            s.cmd_chWorld({'to': 1})
                        else:
                            s.cmd_chWorld({})
                        s.cmd_lenter({})
                        self.assertEqual(s.loc.id, arena.OASIS)
                        self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 10)
                        self.now += 86400
        with patch.object(self.server, 'NY_TEST_COMMANDS', False):
            asyncio.run(exercise())

    def test_mansion_entry_native(self):
        async def exercise():
            import quests
            s = self.player(self.cid, rescued=False, at_tree=False)

            def take(kind=19531, expected=True):
                eid = next(i for i, n in s.room.npcs.items() if n.type_id == 6539)
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(6539).index(kind)))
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

            def kill(count):
                rc = s.combat.rc
                for mob in list(rc.mobs.values())[:count]:
                    rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, s.combat)

            def leave():
                s.cmd_chWorld({})
                s.cmd_lenter({})
                self.assertEqual(s.loc.id, arena.OASIS, self.frames[-2:])

            for level in (5, 19):
                with patch.object(s, 'skill_level', return_value=level):
                    take(expected=False)
            req = take()
            s.cmd_q_ca(dict(q_id=req['q_id']))
            s.cmd_q_co(req)
            self.assertEqual(s.loc.id, arena.OASIS)
            enter(4)
            kill(1)
            s.combat.rc.kill(s.combat, None)
            s.cmd_resurrect({'res_type': 0})
            s.cmd_lenter({})
            self.assertEqual(s.loc.id, arena.OASIS)
            self.now += 86400
            enter(3)
            kill(3)
            leave()
            enter(6)
            kill(2)
            leave()
            enter(4)
            kill(4)
            leave()
            take(expected=False)
            s.cmd_q_co(take(19529))
            take(expected=False)
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)
            self.now += 86400
            enter(4)
            leave()
            self.assertFalse(self.store.quest_done(self.cid, 19511))
        with patch.object(self.server, 'NY_TEST_COMMANDS', False):
            asyncio.run(exercise())

    def test_pier_shops_then_mansion_without_shop_close(self):
        import items
        import quests
        import ny27_quests as story

        async def exercise():
            s = self.player(self.cid, rescued=False)
            import inventory
            for tid in (ny.STORYBOOK, ny.SNOWFLAKE, ny.FESTIVE_BUNDLE, 60115):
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
                self.assertTrue(set(stock) <= (ny.DOSES.keys() if who == story.SNOWMAN else ny.TREE_GIFTS.keys()))

                if who == story.SNOWMAN:
                    packet = dict(obj='0', param=1, s_status=inventory.UPD_BUY)
                    before = self.store.money(self.cid)[0]
                    with patch.object(inventory.time, 'monotonic') as clock:
                        clock.return_value = 100
                        s.inv.ss_upd(packet)
                        self.assertEqual(self.store.money(self.cid)[0], before)
                        clock.return_value += 2
                        s.inv.ss_upd(packet)
                    self.assertEqual(s.inv.bag_pieces().get(stock[0]), 1, self.frames[-3:])
                    self.assertLess(self.store.money(self.cid)[0], before)

            def travel(eid, who, kind):
                s.cmd_q_st(dict(mob=eid, q_idx=quests.given_by(who).index(kind)))
                qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)
                s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))

            travel(eid, story.TREE, 19520)
            self.assertEqual(s.loc.id, arena.OASIS)
            self.assertIsNone(s.inv.trade)
            s.cmd_lenter({})
            npc = next(i for i, n in s.room.npcs.items() if n.type_id == story.SNEGUROCHKA)
            s.pos = s.room.npcs[npc].cell - 1
            travel(npc, story.SNEGUROCHKA, story.MANSION_ENTRY)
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
            npc = next(i for i, n in s.room.npcs.items() if n.type_id == 6539)
            idx = quests.given_by(6539).index(19531)
            s.cmd_q_st(dict(mob=npc, q_idx=idx))
            qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == 19531)
            for _ in range(25):
                self.assertTrue(ny27_rewards.award(self.store, other, 10, 'santas'))
                s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
                self.assertEqual(s.loc.id, arena.OASIS)
                self.assertIsNotNone(self.store.quest(qid))
                self.now += 86400
            s.cmd_q_co(dict(mob=npc, q_id=qid, obj_idx=0))
            self.assertEqual(s.loc.id, arena.TIERS[0][2])
            self.assertIsNone(self.store.quest(qid))
            self.assertEqual(len(ledger.calendar_days(self.store.db, s.account['id'])), 25)
        asyncio.run(exercise())

    def test_native_web_gift_purchase_and_use(self):
        import inventory
        import items
        import ny27_gift_budget as gifts

        async def exercise():
            self.store.set_money(self.cid, 100000, 10000)
            s = self.player(self.cid, rescued=False)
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
                    self.assertTrue(any(cmd == 'userMsg' and f'{price / 100:.2f} G' in str(p['entry'])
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
            self.assertEqual(offer['type_list'], list(gifts.PRICES))
            self.assertEqual((offer['can_trade'], offer['can_repair']), (1, 0))
            self.assertIn(19500, offer['give_quests'])
            with patch.object(ny.time, 'time', return_value=ny.SALES_END):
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
                    original = s.inv.give_pieces
                    def fail_stones(t, count):
                        return False if t == 6944 else original(t, count)
                    with (patch.object(gifts, 'draw', return_value=expected),
                          patch.object(s.inv, 'carry_limit', return_value=-1)):
                        with patch.object(s.inv, 'give_pieces', side_effect=fail_stones):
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
                req = request(19529, 6539)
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
            for remaining in (1, 0):
                req = request(19530, 6538)
                s.cmd_q_ca(dict(q_id=req['q_id']))
                req = request(19530, 6538)
                with patch.object(s, 'over_weight', return_value=True):
                    s.cmd_q_co(req)
                s.cmd_q_co(req)
                self.assertEqual(len(ledger.boxes(self.store, self.cid)), remaining, self.frames[-3:])
            self.assertEqual(len(ledger.calendar_days(self.store.db, s.account['id'])), 2)
            self.assertTrue(set(ny.BOOK_PAGES).isdisjoint(s.inv.bag_pieces()))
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
                                  [ny.SNOWFLAKE, 60101, 60107, *ny.STAT_ITEMS, 60118, 60118, 60119] + [60124, 60125] * 3, self.frames[-3:])
        asyncio.run(exercise())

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
                    self.now += 86400
        asyncio.run(exercise())

    def test_nine_private_soldiers_then_boss(self):
        async def exercise():
            s = self.player(self.cid)
            for level, boss in ((8, 2429), (13, 2431), (17, 2433)):
                with patch.object(s, 'skill_level', return_value=level):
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
                    self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 9)
                    mob, = rc.mobs.values()
                    self.assertEqual(mob.type_id, boss)
                    rc.apply_damage(s.combat, mob, mob.hp, mob.sp)
                    rc.kill(mob, s.combat)
                    rc.kill(mob, s.combat)
                    self.assertEqual(arena.gifts(self.store, self.cid, ledger.day_of(self.now)), 10)
                    s.cmd_userMsg({'entry': '/нг выход'})
                    s.cmd_lenter({})
                    self.assertIn('Подарки сданы', arena.turn_in(self.store, self.cid, level))
                    self.now += 86400
        asyncio.run(exercise())

    def test_mansion_death_and_midnight(self):
        async def exercise():
            s = self.player(self.cid)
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
            self.now += 86400
            self.assertEqual(mansion.progress(self.store, self.cid, 1), 1)
            self.assertIsNone(mansion.credit(self.store, self.cid, 0, 0))
            self.assertIsNone(mansion.credit(self.store, self.cid, 1, 0))
            self.assertEqual(mansion.credit(self.store, self.cid, 1, 1), 3)
            self.assertEqual(arena.gifts(self.store, self.cid, 1), 2)
        asyncio.run(exercise())

    def test_solo_round_trip(self):
        self.now = ny.midnight(2026, 12, 23) + 3600
        self.enterContext(patch.dict(ny.os.environ, {}, clear=True))

        async def exercise():
            s = self.player(self.cid, rescued=False, at_tree=False)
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

    def bunker_service(self, size, level, timeout=False):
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
            for member in team:
                for skill in member.char.skill:
                    skill[0] = level
                self.rt.online.by_char[member.char_id] = member

            def take(s, kind, expect=True):
                npc = next(eid for eid, row in s.room.npcs.items() if row.type_id == 6539)
                s.cmd_q_st(dict(mob=npc, q_idx=quests.given_by(6539).index(kind)))
                qid = next((r['q_id'] for r in self.store.quests(s.char_id) if r['type'] == kind), None)
                self.assertEqual(bool(qid), expect, self.frames[-4:])
                return dict(mob=npc, q_id=qid, obj_idx=0)

            original = list(party.members)
            for ids in ([lead.char_id], original + [900 + i for i in range(6 - size)]):
                party.members[:] = ids
                take(lead, 19526, False)
            party.members[:] = original
            from types import SimpleNamespace
            other_room = SimpleNamespace(loc=lead.loc, players={team[-1]}, npcs=lead.room.npcs)
            with patch.object(team[-1], 'room', other_room):
                take(lead, 19526, False)
            expired = take(lead, 19526)
            offer = lead.bunker_offer
            for member in team[1:-1]:
                member.cmd_q_co(take(member, 19527))
            last = take(team[-1], 19527)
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
            self.assertIsNotNone(self.store.quest(early['q_id']))
            team[1].cmd_q_ca(dict(q_id=early['q_id']))
            for s in team[1:]:
                s.cmd_q_co(take(s, 19527))
            self.server.PARTIES.make_leader(lead, rooms.PLAYER_ID_BASE + team[1].char_id)
            lead.cmd_q_co(old)
            self.server.PARTIES.make_leader(team[1], rooms.PLAYER_ID_BASE + lead.char_id)
            lead.cmd_q_co(old)
            self.assertIsNotNone(self.store.quest(old['q_id']))
            lead.cmd_q_ca(dict(q_id=old['q_id']))
            take(team[1], 19526, False)
            take(lead, 19528, False)
            for attempt in range(3):
                if attempt == 2:
                    self.now += 86400
                req = take(lead, 19526)
                lead.cmd_q_co(req)
                self.assertIsNotNone(self.store.quest(req['q_id']))
                for s in team[1:]:
                    s.cmd_q_co(take(s, 19527))
                with patch.object(team[-1], 'room', other_room):
                    lead.cmd_q_co(req)
                    self.assertIsNotNone(self.store.quest(req['q_id']))
                    self.assertTrue(all(m.loc.id == arena.OASIS for m in team))
                ready_offer = lead.bunker_offer
                with patch.object(service, 'time', SimpleNamespace(monotonic=lambda: ready_offer.deadline)):
                    service.expire_offer(self.rt, ready_offer)
                    self.assertIsNotNone(self.store.quest(req['q_id']))
                lead.cmd_q_co(req)
                self.assertIn(lead.loc.id, arena.BUNKER_IDS, self.frames[-6:])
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
                for wave in range(3):
                    self.assertEqual(len(rc.mobs), 6)
                    for mob in list(rc.mobs.values()):
                        if mob is fight.mob:
                            for s in team:
                                rc.apply_damage(s.combat, mob, mob.hp_max // 10, 0)
                        rc.apply_damage(lead.combat, mob, mob.hp, mob.sp)
                        rc.kill(mob, lead.combat)
                    if wave < 2:
                        fight.step(rc, fight.waves.next_at - .1)
                        self.assertFalse(rc.mobs)
                        fight.step(rc, fight.waves.next_at)
                self.assertTrue(fight.done)
                for s in team:
                    deferred = size == 2 and s is team[-1]
                    self.assertEqual(bool(service.pending(self.store, s.char_id)), deferred or attempt != 1)
                    s.cmd_chWorld({})
                    s.cmd_lenter({})
                    self.assertEqual(s.loc.id, arena.OASIS)
                    if deferred:
                        if attempt < 2:
                            continue
                        first = take(s, 19528)
                        s.cmd_q_co(first)
                        s.cmd_q_co(first)
                        self.assertEqual(service.pending(self.store, s.char_id)['victory'], 2)
                    if attempt != 1:
                        afro_before = self.store.money(s.char_id)[0]
                        base = {6: 15000, 10: 30000, 14: 55000, 18: 80000}[level]
                        payout = base * {2: 100, 3: 110, 4: 120, 5: 125}[size] // 100
                        prize = take(s, 19528)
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
                        s.cmd_q_co(prize)
                        self.assertEqual(self.store.money(s.char_id)[0], afro_before + payout)
                    take(s, 19528, False)
                    import ny27_rewards
                    owned = ny27_rewards.keys(self.store.db, s.account['id'], s.char_id)
                    self.assertEqual(ny27_rewards.balance(owned), 4 if attempt == 2 else 2)
                    self.assertEqual(s.inv.bag_pieces()[ny.SNOWFLAKE], ny27_rewards.balance(owned))
                    self.assertFalse(ledger.calendar_days(self.store.db, s.account['id']))
                    self.assertEqual(sum(r['type_id'] == ny.BARMALEY_VACCINE for r in s.inv.rows()), 1)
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
                    'kill_num', [0])[0] for p in team]

            def defeat(level, role='mob', killer=last, **kwargs):
                mob = mobs.Mob(self.rt.rooms.ids.npc(), 291, lead.live_cell()+1)
                mob.stats = copy.copy(mob.stats)
                mob.stats.level, mob.stats.role = level, role
                rc.mobs[mob.eid] = mob
                rc.apply_damage(lead.combat, mob, mob.hp - 1, mob.sp)
                rc.apply_damage(killer.combat, mob, 1, 0)
                rc.kill(mob, killer.combat, **kwargs)
                rc.kill(mob, lead.combat)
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
                    quests.kill_progress(self.store, self.cid, 291, mandarin=True)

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
            self.assertEqual(json.loads(self.store.quest(second)['progress_json'])['kill_num'], [1])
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
            quests.kill_progress(self.store, self.cid, 291, mandarin=True)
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
                quests.kill_progress(self.store, self.cid, 291, mandarin=True)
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
                quests.kill_progress(self.store, hero.char_id, 291, mandarin=True)
            hero.cmd_q_co(dict(mob=tree, q_id=qid, obj_idx=0))
            self.assertTrue(story.visible(hero, story.FROST))
            self.assertTrue(story.visible(neighbour, story.FROST))
            self.assertFalse(any(c == 'lch' and p.get('newUser') == frost for c, p in messages))
            neighbour.cmd_q_st(dict(mob=frost, q_idx=quests.given_by(story.FROST).index(19520)))
            self.assertFalse(self.store.has_quest(neighbour.char_id, 19520))
            neighbour.pos = hero.room.npcs[tree].cell - 1
            neighbour.cmd_q_st(dict(mob=tree, q_idx=quests.given_by(story.TREE).index(19520)))
            self.assertTrue(self.store.has_quest(neighbour.char_id, 19520))
            trip = self.store.quests(neighbour.char_id)[0]['q_id']
            neighbour.pos = hero.room.npcs[frost].cell - 1
            neighbour.cmd_q_co(dict(mob=frost, q_id=trip, obj_idx=0))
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
            for index, action in enumerate(('button', 'door', 'death', 'timeout')):
                key = (970, index)
                self.rt.rooms.get(key)
                s.ny_key, s.ny_origin = key, origin
                s.go_to(970)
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
                    self.assertEqual(s.loc.id, 970)
                    self.frames.clear()
                    s.cmd_chWorld({'to': int(action == 'door')})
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

    def test_nubia_market_hint_and_farm(self):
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

            market = visit(story.NUBIA_MARKET, 41, 90)
            self.assertNotIn(story.TREE, market)
            self.assertIn('6266, 1822', str(self.frames))
            farm = visit(story.HUXLEY_FARM, 39, 64)
            s.cmd_q_status(dict(q_type=story.INTRO))
            self.assertEqual(self.frames[-1][1]['status'], 1)
            s.cmd_q_st(dict(mob=farm[story.TREE], q_idx=quests.given_by(story.TREE).index(story.INTRO)))
            row, = self.store.quests(self.cid)
            market = visit(story.NUBIA_MARKET, 41, 90)
            self.assertIn('Именную коробку', str(self.frames))
            s.cmd_q_co(dict(mob=market[story.SNOWMAN], q_id=row['q_id'], obj_idx=0))
            self.assertTrue(self.store.quest_done(self.cid, story.INTRO))
            visit(story.HUXLEY_FARM, 39, 64)
            s.cmd_q_status(dict(q_type=story.INTRO))
            self.assertEqual(self.frames[-1][1]['status'], 0)
        asyncio.run(exercise())

    def test_mansion_page_bags(self):
        import inventory

        async def exercise():
            s = self.player(self.cid)
            def enter():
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
            self.assertFalse(s.inv.bag_pieces())
            pages = s.room.ny_fight.page_drops
            self.assertEqual(len(set(pages.values())), 3)
            with self.assertRaises(ValueError):
                self.store.pick_up([next(iter(pages))], self.cid + 1, inventory.BAG)
            pickup()
            self.assertEqual(s.inv.bag_pieces(), dict.fromkeys(pages.values(), 1))
            s.cmd_chWorld({})
            s.cmd_lenter({})
            enter()
            with patch.object(mansion.secrets, 'randbelow', return_value=0) as chance:
                self.clear_floor(s, 6)
                self.assertEqual(chance.call_count, 3)
            pickup()
            self.assertEqual(s.inv.bag_pieces(), dict.fromkeys(ny.BOOK_PAGES, 1))

        asyncio.run(exercise())

    def test_mansion_unclaimed_pages(self):
        import combat
        import inventory
        async def exercise():
            s = self.player(self.cid)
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
            for day in range(2):
                self.now = ny.OPEN + day * 86400
                for tid in ny.BOOK_PAGES:
                    s.inv.create(tid)
                turn = start(s, story.BOOK_BIND)
                s.cmd_q_co(turn)
                s.cmd_q_co(turn)
                for hero in (s, other):
                    self.assertFalse(story.available(hero, self.store, story.BOOK_BIND))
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
            other.cmd_q_co(pending)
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
                self.assertEqual(attempts.call_count, 15)
            self.assertEqual(s.inv.bag_pieces(), {ny.FESTIVE_BUNDLE: 1})
            with patch.object(s.inv, 'carry_limit', return_value=-1):
                s.inv.ss_use(use)
                s.inv.ss_use(use)
            self.assertEqual(s.inv.bag_pieces(), dict(story.masquerade_reward(s.skill_level())))
            s.cmd_q_st(take)
            self.assertFalse(self.store.has_quest(self.cid, q))

        with patch.dict(ny.os.environ, LAVA_NY27_COSTUMES='1'):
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
                    s.combat.count_kill(291, mandarin=True)
                    self.assertEqual(s.inv.bag_pieces().get(ny.YAGA_KEY, 0), expected)
                self.assertEqual(draw.call_count, 2)
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            with patch.object(story, 'randbelow', side_effect=[high, high - 1, low, 0]) as draw:
                self.clear_floor(s, 4)
                self.assertEqual(draw.call_count, 4)
            self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 4)

        with patch.dict(ny.os.environ, LAVA_NY27_YAGA='1'):
            asyncio.run(exercise())

    def check_yaga_chests(self, cancel):
        self.enterContext(patch('ny27_quests.randbelow', return_value=0))
        import mobs
        import ny27_quests as story
        import quests

        async def exercise(cancel):
            s = self.player(self.cid, rescued=False)
            self.store.finish_quest(-1, self.cid, story.YAGA_STORY)
            self.store.finish_quest(-1, self.cid, story.YAGA_TRACK)
            s.pos = 60 * s.loc.width + 21
            antelope = next(i for i, n in s.room.npcs.items() if n.type_id == story.ANTELOPE)
            s.cmd_q_st(dict(mob=antelope, q_idx=quests.given_by(story.ANTELOPE).index(story.YAGA_KEYS)))
            row = next(r for r in self.store.quests(self.cid) if r['type'] == story.YAGA_KEYS)
            s.cmd_chWorld({})
            s.gx, s.gy = story.YAGA_CELL
            self.frames.clear()
            s.cmd_chWorld({})
            s.cmd_lenter({})
            boxes = {i: n.cell for i, n in s.room.npcs.items() if n.type_id == story.YAGA_CHEST}
            self.assertEqual(len(set(boxes.values())), 6)
            self.assertEqual({p['newUser'] for cmd, p in self.frames if cmd == 'lch'
                              and p.get('newUser') in boxes}, set(boxes))
            for cell in boxes.values():
                self.assertTrue(mobs.find_path(s.loc, s.pos, lambda c: c == cell - 1,
                                               set(boxes.values()), limit=s.loc.width * s.loc.height))
            self.frames.clear()
            yaga = next(i for i, n in s.room.npcs.items() if n.type_id == story.YAGA)
            s.pos = 46 * s.loc.width + 31
            request = dict(mob=yaga, q_id=row['q_id'], obj_idx=0)
            s.combat.count_kill(291, mandarin=False)
            self.assertNotIn(ny.YAGA_KEY, s.inv.bag_pieces())
            with patch.object(s.inv, 'carry_limit', return_value=-1):
                for _ in range(5):
                    s.combat.count_kill(291, mandarin=True)
            s.cmd_q_co(request)
            self.assertEqual(s.inv.bag_pieces()[ny.YAGA_KEY], 5)
            self.assertTrue(story.visible(s, story.YAGA_CHEST))
            if cancel:
                s.cmd_q_ca(dict(q_id=row['q_id']))
            else:
                s.combat.count_kill(291, mandarin=True)
                self.assertTrue(self.store.quest(row['q_id'])['complete'])
                s.cmd_q_co(request)
                s.cmd_q_co(request)
            s.combat.count_kill(291, mandarin=True)
            self.assertNotIn(ny.YAGA_KEY, s.inv.bag_pieces())
            self.assertFalse(story.visible(s, story.YAGA_CHEST))
            self.assertEqual({p['lostUser'] for cmd, p in self.frames if cmd == 'lch'
                              and p.get('lostUser') in boxes}, set(boxes))
            self.assertEqual(self.store.quest_done(self.cid, story.YAGA_KEYS), not cancel)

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

            for town in (255, 445, 446, 379):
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
                self.assertFalse(story.visible(s, story.FROST))
                travel(story.TREE, 19520)
                self.assertEqual(s.loc.id, arena.OASIS, self.frames[-2:])
                self.now = ny.CLOSE + 10
                path = mobs.find_path(s.loc, s.pos, lambda c: c == 90 * s.loc.width + 27,
                                      dict(s.loc.spawns), limit=s.loc.width * s.loc.height)
                self.assertTrue(path)
                s.pos = path[-1]
                travel(story.SNEGUROCHKA, 19522 if town == story.HUXLEY_FARM else 19521)
                self.assertEqual(s.loc.id, town, self.frames[-2:])
                self.assertNotIn(s.pos, occupied.union(cells))
        asyncio.run(exercise())

    def test_oasis_returns_to_individual_city_after_close(self):
        import travel
        self.now = ny.CLOSE
        oasis = world.location(arena.OASIS)
        for loc in (41, 188, 49, 128, 379, 41):
            point = world.cell_of(loc)
            quest = 19522 if loc == 379 else 19521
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
            s.cmd_userMsg({'entry': '/нг санты'})
            s.cmd_lenter({})
            rc = s.combat.rc
            rc._step()
            self.assertEqual(len(rc.mobs), 1)
            mob, = rc.mobs.values()
            self.assertEqual(mob.type_id, 2430)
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

    def test_entry_cutoff_still_allows_turn_in(self):
        async def exercise():
            s = self.player(self.cid)
            self.now = ny.LAST_ENTRY
            s.cmd_userMsg({'entry': '/нг санты'})
            self.assertEqual(s.loc.id, arena.OASIS)
            for i in range(10):
                mansion.credit(self.store, self.cid, (1 << i)-1, i)
            s.cmd_userMsg({'entry': '/нг сдать'})
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)
            self.now = ny.CLOSE
            self.assertIsNone(mansion.credit(self.store, self.cid, 0, 0))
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
