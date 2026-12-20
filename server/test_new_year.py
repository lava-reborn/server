import unittest
from unittest.mock import patch
import effects
import test_online_effects as online
import items
import new_year as ny


class Calendar(unittest.TestCase):
    def test_calendar(self):
        for channel, end in [('sales', ny.CLOSE), ('quests', ny.CLOSE),
                             ('exchange', ny.EXCHANGE_END), ('patrol', ny.LAST_ENTRY)]:
            key = 'LAVA_NY27_' + channel.upper()
            with patch.dict(ny.os.environ, {key: '1'}):
                for now in (ny.OPEN - 1, end):
                    self.assertFalse(ny.enabled(channel, now))
                for now in (ny.OPEN, end - 1):
                    self.assertTrue(ny.enabled(channel, now))
            with patch.dict(ny.os.environ, {key: '0'}):
                self.assertFalse(ny.enabled(channel, ny.OPEN))
        self.assertEqual(ny.EXPIRY, 1803848400)

    def test_distinct_catalogue(self):
        self.assertEqual(len(ny.DOSES), 21)
        self.assertEqual(sum(bool(d.gold) for d in ny.DOSES.values()), 20)
        self.assertEqual(sum({d.stat: d.quota for d in ny.DOSES.values() if d.gold}.values()), 56)
        for i, d in ny.DOSES.items():
            self.assertEqual(items.catalogue()[i], (items.HEAL, 'NY27_' + str(i)))
            self.assertNotIn(i, items.wiki())
            self.assertIn('01.03.2027', d.description())


class Doses(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = online.OnlineEffects.asyncSetUp
    asyncTearDown = online.OnlineEffects.asyncTearDown
    manager = online.OnlineEffects.manager
    activate = online.OnlineEffects.activate

    async def test_all_seasonal_clocks(self):
        manager = self.manager()
        for source, dose in ny.DOSES.items():
            with self.subTest(source=source):
                online_only = source in (60118, 60119, 60120)
                self.assertIn('только онлайн' if online_only else 'после выхода из игры',
                              dose.description())
                self.activate(source)
                self.now += 20
                manager.close()
                self.now += 300
                manager.load()
                active = manager.active[effects.definition(source)['family']]
                self.assertEqual(active.deadline - self.now,
                                 dose.minutes * 60 - (20 if online_only else 320))
                self.now = active.deadline
                manager.refresh(notify=False)

    async def test_boundary_and_offline(self):
        manager = self.manager()
        self.now = ny.EXPIRY - 1
        self.activate(60119)
        self.activate(60100)
        self.now += 1
        manager.close()
        self.now += 900
        manager.load()
        self.assertEqual(manager.active['mob_drop'].deadline - self.now, 2399)
        self.assertEqual(manager.active['max_health'].deadline - self.now, 299)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 4)
        self.activate(4183)

    async def test_expired_doses_are_not_spent(self):
        manager = self.manager()
        self.now = ny.EXPIRY
        for source in ny.DOSES:
            row = self.s.inv.create(source)
            actor = self.s.combat
            before = actor.ap
            effects.activate(actor, row['uniq'], actor, 0)
            self.assertEqual(self.store.item(row['uniq'])['use_count'], 1)
            self.assertEqual(actor.ap, before)
            self.assertFalse(manager.active)

    async def test_wait_for_lock_crosses_midnight(self):
        manager = self.manager()
        self.now = ny.EXPIRY - 1
        row = self.s.inv.create(60118)
        def lock(cid):
            self.now += 1
            return True
        with patch.object(self.store, 'lock_quest_character', lock):
            effects.activate(self.s.combat, row['uniq'], self.s.combat, 0)
        self.assertTrue(self.store.item(row['uniq']))
        self.assertFalse(manager.active)

    async def test_shorter_stronger_requires_deliberate_confirmation(self):
        manager = self.manager()
        self.activate(4935)
        self.now += 3
        row = self.s.inv.create(60105)
        for t in (100, 100.1, 103):
            with patch.object(effects.time, 'monotonic', return_value=t):
                effects.activate(self.s.combat, row['uniq'], self.s.combat, 0)
            self.assertEqual(manager.active['max_health'].source, 4935 if t < 103 else 60105)
            self.assertEqual(bool(self.store.item(row['uniq'])), t < 103)

    async def test_festive_crit_ratings(self):
        import combat
        import progression
        from protocol import decode
        manager = self.manager()
        ch = self.s.char

        def ratings():
            return (*progression.crit_chance(ch, items.PISTOL),
                    combat.melee_crit(ch, combat.SPEC_FIST), combat.melee_crit_evade(ch))

        before = ratings()
        for source, field in ((60116, 'critical_probability'), (60117, 'critical_evade')):
            self.activate(source)
            self.assertIn('+40 ед.', ny.DOSES[source].description())
            manager.static(effects.FIRST + source)
            self.assertEqual(decode(self.s.writer.frames[-1][:-1])[1][field], 40)
            with self.assertRaises(ValueError):
                manager.check(ny.DOSES[source].base)
        self.assertEqual(ratings(), tuple(n + 40 for n in before))
        self.now += 3600
        manager.refresh(notify=False)
        self.assertEqual(ratings(), before)

    async def test_overlap(self):
        manager = self.manager()
        self.activate(3561)
        self.now += 10
        with self.assertRaises(ValueError):
            manager.check(60118)
        for i, d in ny.DOSES.items():
            self.assertEqual(effects.definition(i)['family'], effects.definition(d.base)['family'])
            self.assertEqual(items.params_of(i)['g_cost'], d.gold)
            self.assertEqual(items.params_of(i)['effects'], [effects.FIRST + i])
            self.assertFalse(items.heapable(i))
            self.assertTrue(items.no_combat(i))


class Loot(unittest.TestCase):
    def test_bag_only_multiplies_common_quantities(self):
        import mobs
        import random
        rolls = [(41, 3), (333, 2), (2258, 1), (next(iter(items.GOLD_INGOTS)), 1)]
        with patch.object(mobs, 'roll_table', return_value=rolls) as roll, \
                patch.object(mobs, 'carried', return_value=[]):
            drops = dict(mobs.loot_for(mobs.stats(291), random.Random(1),
                                       multiplier=5.2, scanner_multiplier=4, gold_multiplier=1.3))
            self.assertEqual(roll.call_args.args[2], 1.3)
            self.assertEqual(roll.call_args.kwargs['scanner_multiplier'], 1)
            for tid, count in rolls:
                self.assertEqual(drops[tid], count * (4 if tid in (41, 333) else 1))


class ShopFixture(unittest.TestCase):
    def setUp(self):
        import test_mortimer_sales
        import inventory
        test_mortimer_sales.MortimerSales.setUp(self)
        self.store.set_money(self.cid, 100000, 10000)
        self.inv.trade = inventory.TradeSession(1, 1013, 41)
        self.now = ny.OPEN
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_SALES': '1'}))
        self.enterContext(patch.object(ny.time, 'time', lambda: self.now))
        self.enterContext(patch.object(self.inv, 'current_trade_rates', return_value=dict(pmod=1)))

    def buy(self, tid, n=1):
        import inventory
        trade = self.inv.trade
        index = items.stock_for(trade.trader_type, trade.loc_id).index(tid)
        self.frames.clear()
        self.inv.buy(dict(obj=format(index, 'x'), param=n), inventory.UPD_BUY_GOLD)
        acks = [p['res'] for cmd, p in self.frames if cmd == 'cmdAck']
        self.assertEqual(len(acks), 1)
        return acks[0]

    def reserve_dose(self, cid, tid):
        import ny27_store
        with patch.object(self.inv.trade, 'confirm_season_purchase', return_value=True):
            return ny27_store.reserve_sale(self.store.db, cid, tid, 1, trade=self.inv.trade,
                                           price=ny.DOSES[tid].gold, name=self.store.character(cid)['name'])

    def buy_dose(self, tid):
        with patch('inventory.time.monotonic', return_value=10) as clock:
            self.assertNotEqual(self.buy(tid), 0)
            reason = next(p['ny_reason'] for c, p in self.frames if c == 'cmdAck')
            self.assertIn('Передать нельзя', reason)
            self.assertIn('01.03.27', reason)
            clock.return_value = 12
            return self.buy(tid)

    def buy_certificate(self):
        with patch('ny27_certificate.time.monotonic', return_value=10) as clock:
            self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
            self.assertIn('Только для GoldTester', next(p['ny_reason'] for c, p in self.frames if c == 'cmdAck'))
            clock.return_value = 12
            return self.buy(ny.CERTIFICATE)


class Shop(ShopFixture):
    def test_certificate_warning(self):
        import inventory
        with patch('ny27_certificate.time.monotonic', return_value=10) as clock:
            for now in (10, 10.1, 70):
                clock.return_value = now
                self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
            self.inv.trade = inventory.TradeSession(1, 1013, 41)
            clock.return_value = 75
            self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
            self.assertEqual(self.store.money(self.cid)[1], 10000)
            self.assertFalse(self.inv.rows())
            self.assertIsNone(self.store.db.execute('SELECT 1 FROM ny27_rewards').fetchone())
            clock.return_value = 77
            self.assertEqual(self.buy(ny.CERTIFICATE), 0)
            self.assertEqual(self.store.money(self.cid)[1], 7000)

    def fill_slots(self, n):
        ch = self.s.char
        ch.afro, ch.gold = self.store.money(self.cid)
        ch.spec[:n] = [[0, 0, 1250] for _ in range(n)]
        ch.spec_slots = n
        ch._spec_slots_dirty = True
        ch.save(self.store)
        return ch

    def test_certificate(self):
        import ny27_certificate as cert
        import progression
        import quests
        import spec_access_service as teacher
        self.assertTrue(quests.kept_on_death(ny.CERTIFICATE))
        self.assertTrue(quests.not_on_ground(ny.CERTIFICATE))
        self.assertNotEqual(self.buy(ny.CERTIFICATE, 2), 0)
        self.assertEqual(self.buy_certificate(), 0)
        self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertEqual(self.store.money(self.cid)[1], 7000)
        self.fill_slots(3)
        self.assertIn('30 G', cert.use(self.s, []))
        ch = self.fill_slots(4)
        self.assertIn('25 G', cert.use(self.s, ['да']))
        self.now = ny.EXPIRY
        self.assertIn('бесплатно', cert.use(self.s, ['да']))
        self.assertEqual(self.store.spec_slots(self.cid), 5)
        self.assertFalse(self.inv.rows())
        self.assertIn('уже использован', cert.use(self.s, ['да']))
        self.assertEqual(teacher.apply(self.store, ch, progression.UPD_LEARN, 8), (0, (0, 0)))
        self.assertEqual(self.store.money(self.cid)[1], 7000)

    def test_certificate_account_and_rollback(self):
        import ny27_certificate as cert
        import storage
        with patch.object(self.inv, 'create', side_effect=ValueError):
            self.assertNotEqual(self.buy_certificate(), 0)
        self.assertEqual(self.store.money(self.cid)[1], 10000)
        self.assertEqual(self.buy_certificate(), 0)
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        with storage.atomic(self.store.db):
            self.assertIn('уже приобретён', cert.reserve(self.store, self.store.character(peer), ny.CERT_PRICE, self.inv.trade))
        self.fill_slots(4)
        self.store.save_spec_slots(self.cid, 5)
        self.assertIn('свободное', cert.use(self.s, ['да']))
        self.assertTrue(cert.pending(self.store, self.cid))

    def test_certificate_last_slot(self):
        import ny27_certificate as cert
        import progression
        import spec_access_service as teacher
        self.store.set_money(self.cid, 0, 20000)
        ch = self.fill_slots(11)
        self.assertEqual(self.buy_certificate(), 0)
        with self.assertRaises(teacher.ReservedSlot):
            teacher.apply(self.store, ch, progression.UPD_LEARN, 11)
        self.assertIn('45 G', cert.use(self.s, []))
        self.assertIn('бесплатно', cert.use(self.s, ['да']))
        self.assertEqual(self.store.spec_slots(self.cid), 12)
        self.assertEqual(self.store.money(self.cid)[1], 17000)

    def test_certificate_expired_confirmation_and_rollback(self):
        import ny27_certificate as cert
        self.assertEqual(self.buy_certificate(), 0)
        self.fill_slots(5)
        with patch.object(cert.time, 'monotonic', side_effect=[10, 70, 71]):
            self.assertIn('45 G', cert.use(self.s, []))
            self.assertIn('Подтвердите', cert.use(self.s, ['да']))
            with patch.object(self.store, 'delete_item', side_effect=ValueError):
                with self.assertRaises(ValueError):
                    cert.use(self.s, ['да'])
        self.assertTrue(cert.pending(self.store, self.cid))
        self.assertEqual(self.store.spec_slots(self.cid), 5)
        self.assertEqual(self.s.char.spec_slots, 5)
        self.assertEqual(len(self.inv.rows()), 1)

    def test_full_no_purchase(self):
        self.fill_slots(12)
        self.assertNotEqual(self.buy(ny.CERTIFICATE), 0)
        self.assertEqual(self.store.money(self.cid)[1], 10000)


    def test_notice(self):
        import ny27_store
        def remind(days):
            return ny27_store.reminder(self.store, self.cid, ny.EXPIRY - days * 86400)
        self.assertIsNone(remind(7))
        self.inv.create(60100)
        self.assertIsNone(remind(8))
        for days in (7, 1):
            self.assertIn('01.03.2027', remind(days))
            self.assertIsNone(remind(days))
        self.assertIsNone(remind(0))

    def test_personal_items(self):
        import barter
        import gold_trade
        import mail
        import quests
        for tid in ny.PERSONAL:
            with self.subTest(tid=tid):
                self.assertFalse(barter.tradable(tid))
                self.assertFalse(mail.postable(tid))
                self.assertFalse(gold_trade.auctionable(tid))
                self.assertTrue(quests.kept_on_death(tid))
                self.assertTrue(quests.not_on_ground(tid))

    def test_dose_warning_bound_to_item(self):
        with patch('inventory.time.monotonic', return_value=10) as clock:
            for now, tid in [(10, 60119), (12, 60100), (14, 60119), (14.2, 60119), (74, 60119)]:
                clock.return_value = now
                self.assertNotEqual(self.buy(tid), 0)
            self.assertFalse(self.inv.rows())
            self.assertEqual(self.store.money(self.cid)[1], 10000)
            self.assertIsNone(self.store.db.execute('SELECT 1 FROM ny27_sales').fetchone())
            clock.return_value = 76
            self.assertEqual(self.buy(60119), 0)

    def test_crit_limits(self):
        import inventory
        self.inv.trade = inventory.TradeSession(1, 1013, 609)
        for day in range(7):
            self.now = ny.OPEN + day * 86400
            for tid in (60116, 60117):
                self.assertEqual(self.buy_dose(tid), 0)
                self.assertNotEqual(self.buy(tid), 0)
        self.now += 86400
        for tid in (60116, 60117):
            self.assertNotEqual(self.buy(tid), 0)
            self.assertIn('7/7', self.frames[-1][1]['ny_reason'])
        self.assertEqual(self.store.money(self.cid)[1], 8040)

    def test_alarm_limit(self):
        for day in range(10):
            self.now = ny.OPEN + day * 86400
            self.assertEqual(self.buy_dose(60115), 0)
            self.assertNotEqual(self.buy(60115), 0)
        self.now += 86400
        self.assertNotEqual(self.buy(60115), 0)
        self.assertIn('10/10', self.frames[-1][1]['ny_reason'])
        self.assertEqual(self.store.money(self.cid)[1], 9880)

    def test_limit(self):
        self.assertNotEqual(self.buy(60100, 2), 0)
        self.assertEqual(self.buy_dose(60100), 0)
        self.assertNotEqual(self.buy(60101), 0)
        self.assertIn('21.12', self.frames[-1][1]['ny_reason'])
        self.assertEqual(self.buy_dose(60106), 0)
        self.assertEqual(self.buy_dose(60119), 0)
        self.assertNotEqual(self.buy(60115), 0)
        self.assertEqual(self.store.money(self.cid)[1], 9930)
        self.now += 86400
        self.assertEqual(self.buy_dose(60115), 0)
        self.assertEqual(len(self.inv.rows()), 4)
        self.now = ny.CLOSE
        self.assertNotIn(60115, items.stock_for(1013, 41))

    def test_rollback(self):
        before = self.store.money(self.cid)
        with patch.object(self.inv, 'create', side_effect=ValueError):
            self.assertNotEqual(self.buy_dose(60119), 0)
        self.assertEqual(self.store.money(self.cid), before)
        self.assertEqual(self.buy_dose(60119), 0)

    def test_account_and_plus(self):
        import storage
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        self.assertTrue(peer)
        with storage.atomic(self.store.db):
            def reserve(cid, tid):
                return self.reserve_dose(cid, tid)
            self.assertIsNone(reserve(self.cid, 60105))
            self.assertTrue(reserve(peer, 60100))
            self.now += 86400
            self.assertIsNone(reserve(peer, 60105))
            self.now += 86400
            self.assertIn('2/2', reserve(self.cid, 60105))
            for _ in range(4):
                self.assertIsNone(reserve(self.cid, 60100))
                self.now += 86400
            self.assertIn('6/6', reserve(peer, 60100))

    def test_retry_reward(self):
        import storage
        import ny27_store as ledger
        with storage.atomic(self.store.db):
            self.assertTrue(ledger.grant(self.store.db, self.cid, 'rescue1', 9))
            self.assertFalse(ledger.grant(self.store.db, self.cid, 'rescue1', 17))
        with patch.object(self.inv, 'carry_limit', return_value=0):
            self.assertIsNone(ledger.deliver(self.inv, 'rescue1', 60101))
        self.assertIsNone(ledger.deliver(self.inv, 'rescue1', 60103))
        self.assertTrue(ledger.deliver(self.inv, 'rescue1', 60101))
        self.assertIsNone(ledger.deliver(self.inv, 'rescue1', 60101))
        self.assertEqual(self.buy_dose(60101), 0)


class Story(ShopFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_QUESTS': '1'}))
        import progression
        self.s.char.set_skill(progression.SHOOTING, 10)
        self.s.active = self.store.character(self.cid)

    def visit(self, loc, kind):
        import test_quest_state
        import world
        self.s.loc = world.location(loc)
        test_quest_state.contact(self.s, kind)
        self.frames.clear()

    def start(self, loc, npc, q):
        import quests
        self.visit(loc, npc)
        self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(npc).index(q)))
        self.assertTrue(self.store.has_quest(self.cid, q), self.frames)

    def finish(self, loc, npc, q, choice=0):
        self.visit(loc, npc)
        row = next(r for r in self.store.quests(self.cid) if r['type'] == q)
        self.s.cmd_q_co(dict(mob=1, q_id=row['q_id'], obj_idx=choice))
        self.assertFalse(self.store.has_quest(self.cid, q), self.frames)

    def test_rescue(self):
        import quests
        self.start(41, 6538, 19511)
        self.assertFalse(quests.kill_progress(self.store, self.cid, 6546))
        for _ in range(20):
            self.assertTrue(quests.kill_progress(self.store, self.cid, 291, mandarin=True))
        self.finish(185, 6538, 19511)
        import ny27_quests
        aid = self.store.character(self.cid)['account_id']
        peer, _ = self.store.create_character(aid, 'OtherTester', 0, '1')
        self.assertTrue(ny27_quests.rescued(self.store, peer))
        for q in (19520, 19523):
            self.assertTrue(quests.QUESTS[q].account_prerequisites_met(self.store, peer))
        for q in (19513, 19517):
            self.start(185, 2435, q)
            self.finish(185, 2435, q)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [60115, 60116, 60117, 60101, 60101])
        self.start(1448, 6539, 19523)
        self.finish(1448, 6539, 19523)
        self.assertEqual(sum(r['type_id'] == 60120 for r in self.inv.rows()), 3)

    def test_oasis(self):
        import travel
        import world
        import ny27_quests
        oasis = world.location(1448)
        self.assertFalse(oasis.war)
        self.assertTrue(travel.no_map(1448))
        self.assertTrue(world.location(195).war)
        for loc, home in [(41, 19521), (185, 19522)]:
            gx, gy = world.cell_of(loc)
            dest = travel.plan_quest_way(world.location(loc), 19520, gx, gy)
            self.assertEqual(dest.loc_id, 1448)
            self.s.loc, self.s.gx, self.s.gy = oasis, dest.gx, dest.gy
            self.now = ny.CLOSE
            self.assertTrue(ny27_quests.available(self.s, self.store, home))
            self.assertFalse(ny27_quests.available(self.s, self.store, 39043 - home))
            back = travel.plan_quest_way(oasis, home, dest.gx, dest.gy)
            self.assertEqual((back.loc_id, back.gx, back.gy), (loc, gx, gy))

    def test_children(self):
        for q, a, b in [(19500, 6538, 6540), (19501, 6540, 1977), (19503, 1977, 423),
                        (19504, 423, 6547), (19505, 6547, 425), (19506, 425, 1977)]:
            self.start(41 if a in (6538, 6540, 425) else 36, a, q)
            self.finish(41 if b in (6540, 425) else 36, b, q)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [60115, 60116, 60117])
        self.assertEqual(self.store.db.execute('SELECT reward FROM ny27_rewards').fetchone()['reward'],
                         'moroz_hat')


    def test_alternative_children(self):
        for q, a, b in [(19500, 6538, 6540), (19502, 6540, 426), (19507, 426, 423),
                        (19508, 423, 6547), (19509, 6547, 425), (19510, 425, 426)]:
            self.start(41 if a in (6538, 6540, 425) else 36, a, q)
            self.finish(41 if b in (6540, 425) else 36, b, q)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [60115, 60116, 60117])
        self.assertTrue(self.store.account_quest_claimed(self.cid, (19506, 19510)))

    def test_routes_from_entry(self):
        import ny27_quests as story
        import progression
        import rooms
        import world
        locations = rooms.Rooms(world.mob_types())
        for loc_id, expected in ((36, {1977, 423, 426, 6547}), (41, {425, 6538, 6540, 2435}),
                                 (185, {6538, 6540, 2435}), (1448, {6539})):
            room = locations.get(loc_id)
            loc = room.loc
            positions = [(npc.type_id, npc.cell) for npc in room.npcs.values()]
            positions.extend((t, y * loc.width + x) for x, y, t in story.SPAWNS.get(loc_id, ()))
            blocked = set(loc.obstacles) | {cell for _, cell in positions}
            seen = {loc.entry_cell()}
            stack = list(seen)
            while stack:
                for cell in progression.hex_neighbours(stack.pop(), loc.width, loc.height):
                    if cell not in seen and cell not in blocked:
                        seen.add(cell)
                        stack.append(cell)
            reached = {t for t, pos in positions if t in expected and any(
                n in seen for n in progression.hex_neighbours(pos, loc.width, loc.height))}
            self.assertEqual(reached, expected, loc_id)

    def test_npc_lifecycle(self):
        import events
        import rooms
        import world
        import ny27_quests
        import names
        for tid, title in ny27_quests.NAMES.items():
            self.assertEqual(names.text(tid), title)
        mob_types = world.mob_types()
        for loc, placements in ny27_quests.SPAWNS.items():
            room = rooms.Rooms(mob_types).get(loc)
            entries = [e for e in events._entries(room) if e.window in (ny27_quests.Window, ny27_quests.ExchangeWindow)]
            self.assertEqual(len(entries), len(placements))
            before = dict(room.npcs)
            for e in entries:
                self.assertNotIn(e.cell, room.loc.obstacles)
                self.assertNotIn(e.cell, [npc.cell for npc in before.values()])
                events._keep_npc(room, e, ny.OPEN)
                events._keep_npc(room, e, ny.OPEN)
            self.assertEqual(len(room.npcs), len(before) + len(entries))
            for e in entries:
                events._keep_npc(room, e, None)
            self.assertEqual(room.npcs, before)


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Calendar, Doses, Loot, Shop, Story)
