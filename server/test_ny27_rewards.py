from unittest.mock import patch
import new_year as ny
import ny27_rewards as rewards
import ny27_store as ledger
import test_new_year as base
import storage


class Rewards(base.ShopFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_QUESTS': '1',
                                                  'LAVA_NY27_EXCHANGE': '1'}))
        self.aid = self.store.character(self.cid)['account_id']

    def owned(self):
        return rewards.keys(self.store.db, self.aid)

    def test_unclaimed_solo_vaccine_stays_with_winner_across_modes(self):
        from types import SimpleNamespace
        from ny27_bunker import BunkerRun
        import ny27_bunker_run as bunker
        import ny27_quests as story
        peer, _ = self.store.create_character(self.aid, 'OtherHero', 0, '1')
        other, _ = self.store.register('second-team-vaccine', 'test-only')
        ally, _ = self.store.create_character(other, 'Teammate', 0, '1')

        def win(roster, day):
            missions = {}
            for cid in roster:
                if not self.store.has_quest(cid, story.BUNKER_CLAIM):
                    self.store.take_quest(cid, story.BUNKER_CLAIM, {'kill_num': [0]}, False)
                missions[cid] = next(r['q_id'] for r in self.store.quests(cid) if r['type'] == story.BUNKER_CLAIM)
            return bunker.save_victory(SimpleNamespace(
                missions=missions, run=BunkerRun.from_roster(roster), bunker_recipients=set(roster),
                bunker_won_at=ny.OPEN + day * 86400), self.store)[0]

        self.assertEqual(win({self.cid: 12}, 0), {self.cid})
        self.assertEqual(win({peer: 12, ally: 12}, 0), {ally})
        self.assertIsNone(bunker.pending(self.store, peer))
        self.assertEqual(win({peer: 12, ally: 12}, 1), {peer})  # ally still has an unclaimed victory
        self.assertEqual(win({self.cid: 12}, 1), set())
        for cid, expected in ((peer, False), (self.cid, True), (ally, True)):
            params = {}
            aid = self.store.character(cid)['account_id']
            import quests
            story.reward_preview(SimpleNamespace(char_id=cid, active={'account_id': aid}),
                                 self.store, quests.get(story.BUNKER_CLAIM), params)
            self.assertEqual(ny.BARMALEY_VACCINE in params['rew_obj'], expected)
        self.assertEqual(bunker.pending(self.store, peer)['victory'], 2)
        self.assertEqual(bunker.pending(self.store, self.cid)['victory'], 1)

    def test_bunker_help_is_independent_of_calendar(self):
        from ny27_bunker import BunkerRun
        peer, _ = self.store.create_character(self.aid, 'BunkerPeer', 0, '1')
        other, _ = self.store.register('second-bunker', 'test-only')
        ally, _ = self.store.create_character(other, 'BunkerMate', 0, '1')
        run = BunkerRun.from_roster({self.cid: 12, ally: 12})
        with self.assertRaises(RuntimeError):
            with storage.atomic(self.store.db):
                self.assertTrue(run.reserve_reward_locked(self.store, self.cid, won_at=ny.OPEN))
                raise RuntimeError('payout failed')
        with storage.atomic(self.store.db):
            self.assertTrue(run.reserve_reward_locked(self.store, self.cid, won_at=ny.OPEN))
            self.assertFalse(run.reserve_reward_locked(self.store, self.cid, won_at=ny.OPEN))
            repeat = BunkerRun.from_roster({peer: 12, ally: 12})
            self.assertFalse(repeat.reserve_reward_locked(self.store, peer, won_at=ny.OPEN))
            self.assertIn('без повторной награды', repeat.confirmation(peer, rewarded=True))
            self.assertTrue(repeat.reserve_reward_locked(self.store, ally, won_at=ny.OPEN))
            with self.assertRaises(KeyError):
                repeat.reserve_reward_locked(self.store, self.cid, won_at=ny.OPEN)
        self.assertEqual(self.owned(), {'barmaley_0'})
        self.assertFalse(ledger.calendar_days(self.store.db, self.aid))
        self.assertFalse(ledger.pending(self.store, self.cid))

        midnight = ny.midnight(ny.EVENT.year - 1, 12, 21)
        with storage.atomic(self.store.db):
            for t in (ny.OPEN - 1, midnight - .001, ny.CLOSE):
                self.assertFalse(repeat.reserve_reward_locked(self.store, peer, won_at=t))
            self.assertTrue(repeat.reserve_reward_locked(self.store, peer, won_at=midnight))
            self.assertFalse(run.reserve_reward_locked(self.store, self.cid, won_at=midnight + 1))
            self.assertFalse(run.reserve_reward_locked(self.store, self.cid, won_at=midnight - 1))
        self.assertEqual(self.owned(), {'barmaley_0', 'barmaley_1'})
        self.assertFalse(ledger.calendar_days(self.store.db, self.aid))

    def test_bunker_mixed_party_afro_matches_preview(self):
        from ny27_bunker import BunkerRun
        day = 0
        for level in range(6, 19):
            base = 15000 if level <= 8 else 30000 if level <= 12 else 55000 if level <= 16 else 80000
            for size, percent in ((2, 100), (3, 110), (4, 120), (5, 125)):
                roster = {self.cid + i: min(18, level + i) for i in range(size)}
                run = BunkerRun.from_roster(roster)
                when = ny.OPEN + day * 86400
                day += 1
                with storage.atomic(self.store.db):
                    reward = run.reserve_reward_locked(self.store, self.cid, won_at=when)
                    self.assertFalse(run.reserve_reward_locked(self.store, self.cid, won_at=when + 1))
                self.assertEqual(reward.afro, base * percent // 100)
                self.assertEqual(reward.snowflakes, 2 if day <= 15 else 0)
                label = f'{reward.afro:,} афро'.replace(',', ' ')
                self.assertIn(label, run.confirmation(self.cid))
                self.assertNotIn(label, run.confirmation(self.cid, rewarded=True))

    def test_bunker_standard_merchant_supplies(self):
        import items
        from ny27_bunker import BunkerRun
        self.inv.trade = None
        for day, level in enumerate(range(6, 19)):
            run = BunkerRun.from_roster({i: level for i in range(self.cid, self.cid + 5)})
            with storage.atomic(self.store.db):
                reward = run.reserve_reward_locked(self.store, self.cid, won_at=ny.OPEN + day * 86400)
            med = 6074 if level <= 7 else 6075 if level <= 11 else 6076 if level <= 15 else 6077
            self.assertEqual(reward.supplies[1], (med, 8 if day == 2 else 3))
            self.assertNotIn('Персональные патроны', run.confirmation(self.cid))
            for tid, count in reward.supplies:
                self.assertEqual(items.params_of(tid)['exchang'], 1)
                before = self.inv.bag_pieces().get(tid, 0)
                self.inv.give_pieces(tid, count)
                self.assertEqual(self.inv.bag_pieces()[tid] - before, count)

    def test_bunker_vaccine_uses_personal_reward_rules(self):
        import items
        tid = ny.BARMALEY_VACCINE
        self.assertEqual(items.catalogue()[tid], (items.HEAL, 'Barmaley_Buff_NY'))
        params = items.params_of(tid)
        self.assertEqual(params['exchang'], 0)
        self.assertEqual(params['sell_mod'], 0)
        self.assertTrue(items.npc_buyback_forbidden(tid))

    def test_bunker_after_fifteen_account_victories(self):
        from ny27_bunker import BunkerRun
        peer, _ = self.store.create_character(self.aid, 'BunkerAlt', 0, '1')
        other, _ = self.store.register('second-team', 'test-only')
        ally, _ = self.store.create_character(other, 'BunkerAlly', 0, '1')
        total = 0
        for victory in range(1, ledger.day_of(ny.CLOSE) + 1):
            cid = self.cid if victory % 2 else peer
            run = BunkerRun.from_roster({cid: 12, ally: 12})
            when = ny.OPEN + (victory - 1) * 86400
            with storage.atomic(self.store.db):
                reward = run.reserve_reward_locked(self.store, cid, won_at=when)
                self.assertEqual(reward.victory, victory)
                self.assertEqual((reward.ammo.type_id, reward.ammo.rounds), (6152, 20))
                expected_supplies = ((6152, 70), (6076, 8)) if victory == 3 else ((6152, 20), (6076, 3))
                if victory in (5, 10, 15):
                    expected_supplies += ((2651, 1),)
                self.assertEqual(reward.supplies, expected_supplies)
                if victory in (3, 5, 10, 15):
                    other_cid = peer if cid == self.cid else self.cid
                    alternate = BunkerRun.from_roster({other_cid: 14, ally: 12})
                    self.assertFalse(alternate.reserve_reward_locked(self.store, other_cid, won_at=when + 2))
                self.assertEqual(reward.afro, 30000)
                self.assertEqual(reward.snowflakes, 2 if victory <= 15 else 0)
                total += reward.snowflakes
                expected = victory if victory in (1, 3, 5, 10, 15) else None
                self.assertEqual(reward.milestone, expected)
                self.assertEqual(reward.vaccine_id, 4744 if victory == 1 else None)
                self.assertFalse(run.reserve_reward_locked(self.store, cid, won_at=when + 1))
        self.assertEqual(total, 30)
        self.assertFalse(ledger.calendar_days(self.store.db, self.aid))

    def test_bag_account_limits_and_calendar(self):
        self.check_season_rewards(60119, 'Мешок', 1, 10)

    def test_nut_account_limits_and_calendar(self):
        self.assertEqual(ny.DOSES[60118].value, 30)
        self.assertEqual(ny.DOSES[60118].minutes, 60)
        self.assertEqual(ny.DOSES[60120].description(), ny.DOSES[60118].description())
        for key in ('nut1', 'nut2', 'nut3'):
            self.assertEqual(ledger.choices(key, 0), (60118,))
        self.check_season_rewards(60118, 'ОД', 2, 14)

    def check_season_rewards(self, tid, label, daily, quota):
        import inventory
        import items
        self.inv.trade = inventory.TradeSession(1, 2018, 609)
        self.store.set_money(self.cid, 150000, 10000)
        peer, _ = self.store.create_character(self.aid, 'NutTester', 0, '1')
        self.assertNotIn(tid, items.stock_for(1013, 197))
        index = items.stock_for(2018, 609).index(tid)

        def attempt(code=inventory.UPD_BUY):
            self.frames.clear()
            self.inv.buy(dict(obj=format(index, 'x'), param=1), code)
            ack, = [p for cmd, p in self.frames if cmd == 'cmdAck']
            return ack

        self.assertNotEqual(attempt(inventory.UPD_BUY_GOLD)['res'], 0)
        for day in range(12):
            self.now = ny.OPEN + (day + 1) * 86400 - 1
            for _ in range(min(daily, quota - day * daily)):
                self.assertEqual(attempt()['res'], 0)
            limit = 'Лимит на сегодня' if (day + 1) * daily < quota else 'Лимит на сезон'
            self.assertIn(limit, attempt()['ny_reason'])
            with storage.atomic(self.store.db):
                self.assertIn(limit, self.reserve_dose(peer, tid))
            self.assertTrue(rewards.award(self.store, self.cid, 13, 'santas'))
        self.now += 1
        self.assertIn('Лимит на сезон', attempt()['ny_reason'])
        self.assertEqual(self.store.money(self.cid), (150000 - ny.DOSES[tid].afro * quota, 10000))
        self.assertEqual(sum(r['type_id'] == tid for r in self.inv.rows()), quota)
        self.assertIn(f'{label} 0/0', ledger.quota(self.store.db, peer))

    def test_shop_and_calendar_budgets(self):
        import ny27_gifts
        from collections import Counter
        for rank in range(4):
            counts = Counter(ny.DOSES[t].sale_key for day in range(1, 26)
                             for t in ny27_gifts.contents(rank, day))
            for days, total in ((1, 16), (5, 83), (10, 169), (25, 364)):
                self.assertEqual(sum(len(ny27_gifts.contents(rank, day))
                                     for day in range(1, days + 1)), total)
            self.assertEqual(counts['od'], 7)
            for dose in ny.DOSES.values():
                if dose.afro and dose.sale_key in counts:
                    expected = 14 if dose.stat == 'od' else counts[dose.sale_key]
                    self.assertEqual(dose.quota, expected, dose.title)

    def test_calendar_season_cap_and_gaps(self):
        import ny27_mansion as mansion
        peer, _ = self.store.create_character(self.aid, 'CalendarPeer', 0, '1')
        for day in range(24):
            self.now = ny.OPEN + day * 2 * 86400
            self.assertTrue(rewards.award(self.store, self.cid, 13, 'santas'))
        self.now = ny.CLOSE - 3 * 86400
        self.fill_gifts()
        self.now += 86400
        self.fill_gifts()
        self.now = ny.CLOSE - 1
        self.assertEqual(rewards.recover_gifts(self.store, self.cid, 13), 2)
        self.assertEqual(rewards.recover_gifts(self.store, self.cid, 13), 0)
        self.assertEqual(rewards.balance(self.owned()), 51)
        self.assertTrue(rewards.award(self.store, peer, 13, 'santas'))
        self.assertFalse(rewards.award(self.store, self.cid, 13, 'santas'))
        self.assertIsNone(mansion.credit(self.store, self.cid, 0, 0))
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, self.aid, peer)), 1)
        self.assertFalse(ledger.boxes(self.store, peer))
        self.assertEqual(len(ledger.boxes(self.store, self.cid)), 25)
        self.s.combat.dead = False
        self.s.account = {'id': self.aid}
        self.assertIn('25/25', rewards.command(self.s, self.store, ['календарь']))

    def test_shared_days_personal_rewards(self):
        import ny27_arena as arena
        import ny27_mansion as mansion
        peer, _ = self.store.create_character(self.aid, 'SoloPeer', 0, '1')
        players = ((self.cid, 6), (peer, 17))
        for day in range(25):
            self.now = ny.OPEN + day * 86400
            for cid, _ in players:
                for slot in range(10):
                    self.assertEqual(mansion.credit(self.store, cid, (1 << slot) - 1, slot),
                                     (2 << slot) - 1)
            winner, level = players[day % 2]
            other, other_level = players[1 - day % 2]
            self.assertIn('Подарки сданы', arena.turn_in(self.store, winner, level))
            self.assertNotIn('Подарки сданы', arena.turn_in(self.store, other, other_level))
            self.assertFalse(rewards.award(self.store, other, other_level, 'santas'))
            self.now += 86400
            self.assertFalse(rewards.award(self.store, other, other_level, 'santas', day))
            self.assertEqual(arena.gifts(self.store, other, day), 10)
            self.assertEqual(rewards.recover_gifts(self.store, other, other_level), 0)
        for index, (cid, level) in enumerate(players):
            self.assertEqual(mansion.credit(self.store, cid, 0, 0), 1)
            slots = list(range(index + 1, 26, 2))
            owned = rewards.keys(self.store.db, self.aid, cid)
            self.assertEqual(rewards.balance(owned), 2 * len(slots))
            boxes = ledger.boxes(self.store, cid)
            self.assertEqual([box['calendar_slot'] for box in boxes], slots)
            self.assertEqual({box['rank'] for box in boxes}, {0 if level == 6 else 3})

    def test_two_independent_daily_tracks_and_full_season(self):
        import ny27_quests as story
        self.store.finish_quest(0, self.cid, story.YAGA_OPEN[-1])
        peer, _ = self.store.create_character(self.aid, 'YagaPeer', 0, '1')
        total = 0
        for day in range(ledger.day_of(ny.CLOSE)):
            self.now = ny.OPEN + day * 86400
            self.assertTrue(rewards.award(self.store, self.cid, 13, 'santas'))
            self.assertFalse(rewards.award(self.store, peer, 13, 'santas'))
            with storage.atomic(self.store.db):
                self.store.lock_quest_character(self.cid)
                self.assertEqual(ledger.yaga_turn_in_locked(self.store, self.cid, 13), day + 1)
            with self.assertRaises(ValueError), storage.atomic(self.store.db):
                self.store.lock_quest_character(peer)
                ledger.yaga_turn_in_locked(self.store, peer, 13)
            total += 5 if day < 25 else 2
            q = {15: 19551, 20: 19552, 25: 19553}.get(day + 1)
            if q:
                self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: total})
                with storage.atomic(self.store.db):
                    self.store.lock_quest_character(self.cid)
                    story.finish(self.store, self.cid, q, 13, [])
                total += {15: 10, 20: 15, 25: 20}[day + 1]
            self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: total})
            self.assertEqual(len(ledger.boxes(self.store, self.cid)), min(day + 1, 25))
        self.assertEqual(total, 262)
        with storage.atomic(self.store.db):
            for day in range(15):
                ledger.grant(self.store.db, self.cid, f'bunker_snow_{day}', 13)
            ledger.grant(self.store.db, self.cid, f'banana_snow:{self.cid}', 13)
        total += 33
        self.assertEqual(total, 295)
        self.assertFalse(self.store.items_of(peer, type_id=ny.SNOWFLAKE))
        rewards.restore_snow(self.store, self.cid)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: total})
        self.assertIsNone(ledger.yaga_next(self.store.db, self.aid, ny.CLOSE))

    def test_calendar_deadline(self):
        self.now = ny.CLOSE - 86400
        self.fill_gifts()
        self.now = ny.CLOSE
        self.assertFalse(rewards.award(self.store, self.cid, 13, 'santas'))
        self.assertEqual(rewards.recover_gifts(self.store, self.cid, 13), 0)
        self.assertEqual(rewards.balance(self.owned()), 0)

    def test_calendar_and_collection(self):
        for day in range(20):
            self.now = ny.OPEN + day * 86400
            for path in ('santas', 'frost', 'guard'):
                self.assertTrue(rewards.award(self.store, self.cid, 13, path))
        self.assertEqual(rewards.balance(self.owned()), 40)
        self.assertEqual(set(ledger.pending(self.store, self.cid)),
                         {'group'})
        self.now = ny.SALES_END
        before = self.store.money(self.cid)
        for _ in range(2):
            rewards.collection(self.store, self.cid, 'шар', True)
        self.assertEqual(rewards.balance(self.owned()), 32)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 32})
        self.now = ny.EXCHANGE_END
        self.assertIn('закрыт', rewards.collection(self.store, self.cid, 'шар', True))
        self.assertNotIn('Снежинки', rewards.collection(self.store, self.cid, '', False))
        rewards.collection(self.store, self.cid, 'олень', False)
        self.assertFalse(rewards.style(self.store, self.cid))
        self.assertEqual(self.store.money(self.cid), before)

    def test_extra_treats_on_nonconsecutive_days(self):
        for day in range(1, 13):
            self.now = ny.OPEN + (day - 1) * 2 * 86400
            for _ in range(2):
                rewards.award(self.store, self.cid, 13, 'santas')
        import ny27_gifts
        boxes = ledger.boxes(self.store, self.cid)
        self.assertEqual([x['calendar_slot'] for x in boxes], list(range(1, 13)))
        self.assertEqual([len(ny27_gifts.contents(2, x['calendar_slot'])) for x in boxes],
                         [16, 16, 16, 16, 19, 16, 16, 16, 16, 22, 13, 13])
        self.assertEqual(rewards.balance(self.owned()), 24)

    def fill_gifts(self, count=10):
        import ny27_mansion as mansion
        mask = mansion.progress(self.store, self.cid, ledger.day_of(self.now))
        for n in range(mask.bit_count(), count):
            self.assertEqual(mansion.credit(self.store, self.cid, (1 << n)-1, n), (2 << n)-1)

    def test_past_gifts(self):
        self.fill_gifts()
        self.now += 86400
        self.fill_gifts(9)
        self.now += 86400
        self.fill_gifts()
        self.s.room.ws = False
        self.s.combat.dead = False
        self.inv.trade = None
        self.s.skill_level = lambda: 12
        self.assertIn('Зачтено', rewards.command(self.s, self.store, ['приз']))
        self.assertEqual(self.owned(), {'day_0'})
        self.assertEqual(rewards.recover_gifts(self.store, self.cid, 12), 0)
        self.now = ny.EXPIRY - 86400
        self.s.room.npcs = {}
        rewards.command(self.s, self.store, ['коллекция'])
        self.assertEqual(rewards.balance(self.owned()), 4)
        self.assertIn('day_2', self.owned())
        self.assertNotIn('day_1', self.owned())

    def test_recovery_rollback_and_expiry(self):
        self.fill_gifts()
        self.now += 86400
        with patch.object(ledger, 'grant_locked', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                rewards.recover_gifts(self.store, self.cid, 12)
        self.assertEqual(ledger.overdue_days(self.store, self.cid, self.now), [0])
        self.assertEqual(rewards.recover_gifts(self.store, self.cid, 12), 1)
        self.fill_gifts()
        self.now = ny.EXPIRY
        self.assertEqual(rewards.recover_gifts(self.store, self.cid, 12), 0)
        self.assertNotIn('day_1', self.owned())

    def test_choose_pending_and_retry(self):
        for route in ('guard', 'santas'):
            rewards.award(self.store, self.cid, 12, route)
        with storage.atomic(self.store.db):
            ledger.grant(self.store.db, self.cid, 'santas', 12)  # Legacy claim.
        args = ['santas', 'курочка']
        with patch.object(self.inv, 'create', side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                ledger.claim(self.s, args)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 2})
        self.assertIn('santas', ledger.claim(self.s, []))
        with patch.object(self.inv, 'carry_limit', return_value=-1):
            for _ in range(2):
                ledger.claim(self.s, args)
        self.assertEqual(len(self.inv.rows()), 2)
        self.assertEqual(set(ledger.pending(self.store, self.cid)), {'group'})
        self.assertEqual(rewards.balance(self.owned()), 2)

    def test_pending_rewards_are_personal(self):
        other, _ = self.store.create_character(self.aid, 'AnotherHero', 0, '1')
        with storage.atomic(self.store.db):
            ledger.grant(self.store.db, self.cid, 'nut1', 12)
        rewards.award(self.store, other, 12, 'guard')
        rewards.award(self.store, self.cid, 12, 'santas')
        self.assertIsNone(ledger.deliver(self.inv, 'group', 60101))
        self.assertEqual(rewards.balance(self.owned()), 2)
        self.assertIn('nut1', ledger.pending(self.store, self.cid))
        self.assertNotIn('nut1', ledger.pending(self.store, other))
        self.assertIn('group', ledger.pending(self.store, other))
        self.assertNotIn('group', ledger.pending(self.store, self.cid))

    def test_group_credit_after_disconnect(self):
        from types import SimpleNamespace
        import ny27_arena as arena
        from test_ny27_runtime import Player
        aid, _ = self.store.register('second-player', 'test-only')
        other, _ = self.store.create_character(aid, 'SecondPlayer', 0, '1')
        players = [Player(self.cid), Player(other), Player(999999)]
        fight = arena.Fight(None, 'guard', players, self.now)
        fight.mob = SimpleNamespace(stats=SimpleNamespace(hp_max=60, sp_max=40))
        for player in players[:2]:
            fight.record(SimpleNamespace(sess=player), 1, self.now)
        room = SimpleNamespace(players=[players[0]], combat=None)
        rc = SimpleNamespace(store=self.store, room=room)
        fight.victory(rc, fight.mob)
        fight.victory(rc, fight.mob)
        for cid in (self.cid, other):
            self.assertEqual(set(ledger.pending(self.store, cid)), {'group'})
        self.assertEqual(rewards.balance(rewards.keys(self.store.db, aid)), 2)
        self.assertEqual(rewards.balance(self.owned()), 2)

    def gift(self, *args):
        self.inv.trade = None
        self.s.room.ws = False
        self.s.room.npcs = {}
        self.s.combat.dead = False
        self.s.combat.in_combat = lambda: False
        self.s.skill_level = lambda: 17
        return rewards.command(self.s, self.store, ['подарок', *args])

    def test_story_rewards_are_personal(self):
        import ny27_quests as story
        peer, _ = self.store.create_character(self.aid, 'OtherHero', 0, '1')
        for cid, level in ((self.cid, 6), (peer, 17)):
            with storage.atomic(self.store.db):
                self.store.lock_quest_character(cid)
                story.finish(self.store, cid, 19511, level, [])
                story.finish(self.store, cid, 19506, level, [])
            self.assertFalse(ledger.boxes(self.store, cid))
        self.assertEqual(ledger.pending(self.store, self.cid)['rescue1'], (60100, 60106))
        self.assertEqual(ledger.pending(self.store, peer)['rescue1'], (60100, 60106))
        self.assertFalse(rewards.balance(self.owned()))
        self.assertTrue(rewards.award(self.store, peer, 17, 'santas'))
        self.assertEqual(len(ledger.boxes(self.store, peer)), 1)

    def test_snow_personal_stack_and_expiry(self):
        import bank_storage
        import combat
        import gold_trade
        import inventory
        import items
        from types import SimpleNamespace
        tid = ny.SNOWFLAKE
        self.assertFalse(combat.drops_on_death(tid))
        self.assertFalse(gold_trade.transferable(tid))
        self.assertFalse(gold_trade.auctionable(tid))
        self.assertTrue(items.npc_buyback_forbidden(tid))
        self.assertEqual(self.inv.pieces_weight(tid, 58), 0)
        with rewards.item_updates(self.s, self.store):
            self.assertTrue(rewards.award(self.store, self.cid, 12, 'santas'))
        row, = self.inv.rows()
        self.assertEqual((row['type_id'], row['count']), (tid, 2))
        with storage.atomic(self.store.db):
            for key in ('bunker_snow_0', f'banana_snow:{self.cid}'):
                self.assertTrue(ledger.grant(self.store.db, self.cid, key, 12))
                self.assertFalse(ledger.grant(self.store.db, self.cid, key, 12))
        oid = inventory.oid_of(row)
        self.inv.ss_heap_c(dict(obj=oid, num=2))
        self.inv.use_delete(dict(obj=oid))
        with self.assertRaises(bank_storage.Refused):
            bank_storage.transfer(self.inv, oid, 1, 1, True)  # stale quantity
        bank_storage.transfer(self.inv, oid, 5, 7, True, grouped=True)
        rewards.restore_snow(self.store, self.cid)
        self.assertEqual(self.inv.bag_pieces(), {tid: 2})
        self.assertTrue(rewards.snow_shortage(self.store.db, self.aid, self.cid, 3))
        self.assertIsNone(rewards.snow_shortage(self.store.db, self.aid, self.cid, 2))
        with storage.atomic(self.store.db):
            with self.assertRaises(ValueError):
                rewards.spend_snow(self.store, self.cid, 12, 'frozen_time')
        deposit, = self.inv.rows(slots=(inventory.BANK,))
        self.assertEqual(deposit['count'], 5)
        bank_storage.transfer(self.inv, inventory.oid_of(deposit), 5, 5, False, grouped=True)
        with patch.object(self.inv, 'npc_reachable', return_value=True):
            self.inv.bank_legacy_transfer(dict(obj=oid), True)
            rewards.restore_snow(self.store, self.cid)
            self.assertFalse(self.inv.bag_pieces())
            self.inv.bank_legacy_transfer(dict(obj=oid), False)
        stack, = self.inv.rows()
        self.assertEqual((stack['uniq'], stack['count'], stack['slot']), (row['uniq'], 7, inventory.BAG))
        online = SimpleNamespace(by_char={self.cid: self.s})
        self.now = ny.EXPIRY - 1
        rewards.expire_snow(self.store, online)
        self.assertEqual(self.inv.bag_pieces(), {tid: 7})
        self.now += 1
        with patch.object(self.inv, 'push_status') as notify:
            rewards.expire_snow(self.store, online)
            rewards.expire_snow(self.store, online)
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[1], 0)
        rewards.restore_snow(self.store, self.cid)
        self.assertFalse(self.inv.rows())

    def test_personal_items_no_discard_or_owner_change(self):
        import inventory
        import items
        import json
        peer, _ = self.store.create_character(self.aid, 'WinterOther', 0, '1')
        ordinary = self.inv.create(6075)
        for tid in sorted(ny.NO_DISCARD):
            with self.subTest(tid=tid):
                row = self.inv.create(tid)
                self.inv.ss_use(dict(type=inventory.USE_DELETE, obj=inventory.oid_of(row)))
                self.assertEqual(self.frames[-1][1]['res'], inventory.RES_REFUSED)
                self.assertEqual(self.store.item(row['uniq']), row)
                if tid not in ny.PERSONAL:
                    continue
                self.assertTrue(items.npc_buyback_forbidden(tid))
                cash = self.store.money(self.cid)
                self.inv.sell(dict(obj=inventory.oid_of(row), param=1))
                self.assertNotEqual(self.frames[-1][1]['res'], inventory.RES_OK)
                self.assertEqual(self.store.money(self.cid), cash)
                self.assertEqual(self.store.barter_swap([(ordinary, peer), (row, peer)], []), row['uniq'])
                self.assertEqual(self.store.item(ordinary['uniq']), ordinary)
                self.assertIsNone(self.store.drop_items(self.cid, [(row, None)], 0, inventory.BAG))
                with self.assertRaises(ValueError):
                    self.store.auction_list(row['uniq'], self.cid, dict(
                        seller=self.cid, type_id=tid, root=row['root'], item_json=json.dumps(dict(row))))
                self.assertEqual(self.store.item(row['uniq']), row)
        self.inv.ss_use(dict(type=inventory.USE_DELETE, obj=inventory.oid_of(ordinary)))
        self.assertIsNone(self.store.item(ordinary['uniq']))

    def test_personal_doses_group_in_bank_only(self):
        import bank_storage
        import inventory
        import gold_trade
        tid = ny.FROZEN_TIME
        self.assertFalse(gold_trade.transferable(tid))
        self.assertFalse(inventory._bank_quest_type(tid))
        first = self.inv.create(tid)
        self.inv.create(tid)
        bank_storage.transfer(self.inv, inventory.oid_of(first), 2, 2, True, grouped=True)
        stack, = self.inv.rows(slots=(inventory.BANK,))
        self.assertEqual(stack['count'], 2)
        bank_storage.transfer(self.inv, inventory.oid_of(stack), 2, 2, False, grouped=True)
        self.assertEqual([r['count'] for r in self.inv.rows(slots=(inventory.BAG,))], [1, 1])

    def test_collection_bank_rejected_by_both_clients(self):
        import inventory
        import bank_storage
        with patch.object(self.inv, 'npc_reachable', return_value=True):
            for tid in (*ny.BOOK_PAGES, *ny.CAMP_TOYS):
                row = self.inv.create(tid)
                oid = inventory.oid_of(row)
                with self.assertRaises(bank_storage.Refused):
                    bank_storage.transfer(self.inv, oid, 1, 1, True)
                self.inv.bank_legacy_transfer(dict(obj=oid), True)
                self.assertEqual(self.store.item(row['uniq'])['slot'], inventory.BAG)

    def test_personal_loot_requires_owner_and_source(self):
        import inventory
        peer, _ = self.store.create_character(self.aid, 'OtherHunter', 0, '1')
        task = self.store.take_quest(self.cid, 19545, {'obj_num': [0]*6}, False)
        toys = self.store.take_quest(self.cid, 19548, {'obj_num': [0, 0]}, False)
        for tid in (*ny.BOOK_PAGES, *ny.CAMP_TOYS):
            reason = f'ny_story:{task}' if tid in ny.BOOK_PAGES else f'ny_toys:{toys}'
            row = self.store.create_item(0, tid, **inventory.new_fields(tid))
            u = row['uniq']
            self.store.lay_down({u: self.now + 60}, (41, None, None), 1,
                                drop_owner=self.cid, drop_reason=reason)
            with self.assertRaises(ValueError):
                self.store.pick_up([u], peer, inventory.BAG)
            self.store.pick_up([u], self.cid, inventory.BAG)
            self.assertEqual(self.store.item(u)['char_id'], self.cid)
        for tid in (ny.BARMALEY_VACCINE, ny.SNOWFLAKE, ny.BOOK_PAGES[0]):
            row = self.store.create_item(0, tid, **inventory.new_fields(tid))
            with self.assertRaises(ValueError):
                self.store.pick_up([row['uniq']], self.cid, inventory.BAG)
            self.store.lay_down({row['uniq']: self.now + 60}, (41, None, None), 1,
                                drop_owner=self.cid, drop_reason='manual')
            with self.assertRaises(ValueError):
                self.store.pick_up([row['uniq']], self.cid, inventory.BAG)

    def test_legacy_personal_mail_cannot_be_claimed_by_another_hero(self):
        import json
        import mail
        from types import SimpleNamespace
        peer, _ = self.store.create_character(self.aid, 'WinterSender', 0, '1')
        box = mail.Mail(self.s, self.store, SimpleNamespace(by_pid=lambda pid: None))
        for kind in (mail.LETTER, mail.TRADE):
            row = self.inv.create(ny.BARMALEY_VACCINE, char_id=peer)
            body = json.dumps([mail.snapshot(row)])
            self.store.delete_item(row['uniq'])
            letter = self.store.mail_send(self.cid, peer, kind, 'Gift', '', 100, 0, body)
            cash = self.store.money(self.cid)
            with patch.object(self.s, 'answer') as answer:
                box.uldml(dict(id=str(letter['id'])))
                self.assertIn('вернуть', answer.call_args.args[0])
            self.assertEqual(self.store.money(self.cid), cash)
            self.assertFalse(self.inv.bag_pieces())
            self.assertTrue(mail.attached(self.store.mail_letter(letter['id'])))

    def test_returned_personal_mail_only_restores_to_original_owner(self):
        import json
        import mail
        from types import SimpleNamespace
        peer, _ = self.store.create_character(self.aid, 'WinterReturn', 0, '1')
        box = mail.Mail(self.s, self.store, SimpleNamespace(by_pid=lambda pid: None))
        for tid in (ny.ICE_CREAM, ny.BARMALEY_VACCINE, ny.CERTIFICATE):
            original = self.inv.create(tid)
            body = json.dumps([mail.snapshot(original)])
            self.store.delete_item(original['uniq'])
            letter = self.store.mail_send(peer, self.cid, mail.LETTER, 'Gift', '', 0, 0, body)
            self.store.mail_update(letter['id'], to_char=self.cid, returned=1, from_deleted=1)
            box.uldml(dict(id=str(letter['id'])))
            self.assertEqual(len(self.store.items_of(self.cid, type_id=tid)), 1)
            self.assertFalse(mail.attached(self.store.mail_letter(letter['id'])))

    def test_close_cleans_season_online_and_offline_without_blocking_oasis_exit(self):
        from types import SimpleNamespace
        import inventory
        import items
        import ny27_quests as story
        peer, _ = self.store.create_character(self.aid, 'WinterPeer', 0, '1')
        online = SimpleNamespace(by_char={self.cid: self.s})
        permanent = (6075, ny.CERTIFICATE, ny.BARMALEY_VACCINE, items.FROST_HAT, *ny.TREE_GIFTS)
        for cid in (self.cid, peer):
            for q in (story.YAGA_DAILY, story.BUNKER_CLAIM, story.YAGA_BUNDLE, 19521, 1):
                self.store.take_quest(cid, q, [], False)
            self.store.insert_mark(cid, *story.YAGA_MARK)
            self.store.insert_mark(cid, *story.YAGA_CELL, 'Home', 'Custom')
            for tid in (*ny.SEASONAL_PERSONAL, *items.COSTUME_SLOTS, *permanent):
                slot = inventory.BANK if tid == ny.ICE_CREAM else inventory.BAG
                self.store.create_item(cid, tid, items.root_of(tid), slot=slot)
        self.now = ny.EXPIRY - 1
        rewards.expire_snow(self.store, online)
        self.assertEqual(len(self.store.quests(peer)), 5)
        self.now += 1
        with patch.object(self.s, 'cmd_q_list') as refresh, patch.object(self.s, 'send_marks') as marks:
            rewards.expire_snow(self.store, online)
            rewards.expire_snow(self.store, online)
            refresh.assert_called_once_with({})
            marks.assert_called_once_with()
        for cid in (self.cid, peer):
            self.assertEqual({r['type'] for r in self.store.quests(cid)}, {1, 19521})
            self.assertCountEqual([r['type_id'] for r in self.store.items_of(cid)], permanent)
            mark, = self.store.marks(cid)
            self.assertEqual((mark['idx'], mark['title']), (0, 'Home'))

    def test_prior_snow_net_balance_and_rollback(self):
        db = self.store.db
        with storage.atomic(db):
            for key in [f'day_{day}' for day in range(10)] + ['look_шар']:
                db.execute('INSERT INTO ny27_rewards(account_id,reward,char_id,rank) VALUES(?,?,?,0)',
                           (self.aid, key, self.cid))
        self.assertFalse(self.inv.rows())
        rewards.restore_snow(self.store, self.cid)
        original, = self.inv.rows()
        self.assertEqual(original['count'], 12)
        rewards.restore_snow(self.store, self.cid)
        self.assertEqual(self.inv.rows(), [original])
        with self.assertRaises(RuntimeError), storage.atomic(db):
            ledger.grant(db, self.cid, 'bunker_snow_10', 12)
            self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 14})
            raise RuntimeError('rollback after credit')
        self.assertEqual(self.inv.rows(), [original])
        self.assertNotIn('bunker_snow_10', self.owned())

    def test_snow_exact_spend_and_failed_commit(self):
        for day in range(4):
            self.now = ny.OPEN + day * 86400
            self.assertTrue(rewards.award(self.store, self.cid, 12, 'santas'))
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 8})
        rewards.collection(self.store, self.cid, 'шар', False)
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 8})
        with self.assertRaises(RuntimeError), storage.atomic(self.store.db):
            rewards.collection(self.store, self.cid, 'шар', True)
            self.assertFalse(self.inv.rows())
            raise RuntimeError('failed transaction')
        self.assertNotIn('look_шар', self.owned())
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 8})
        for _ in range(2):
            rewards.collection(self.store, self.cid, 'шар', True)
            rewards.restore_snow(self.store, self.cid)
            self.assertFalse(self.inv.rows())
        self.assertIn('look_шар', self.owned())

    def test_daily_box_stays_in_bag(self):
        import inventory
        import bank_storage
        rewards.award(self.store, self.cid, 12, 'santas')
        self.gift()
        row, = self.store.items_of(self.cid, type_id=ny.DAILY_GIFT)
        oid = inventory.oid_of(row)
        with self.assertRaisesRegex(bank_storage.Refused, 'Новогодний подарок'):
            bank_storage.transfer(self.inv, oid, 1, 1, True)
        with patch.object(self.inv, 'npc_reachable', return_value=True):
            self.inv.bank_legacy_transfer({'obj': oid}, True)
        self.inv.use_delete({'obj': oid})
        self.assertEqual(self.store.item(row['uniq'])['slot'], inventory.BAG)
        self.assertEqual(len(ledger.boxes(self.store, self.cid)), 1)

    def test_camp_santa_armor(self):
        import mobs
        from ny27_mansion import CAMP_SANTA_PROFILES as profiles
        overrides = {81: 35, 84: 58, 85: 80}
        sources = {80: 586, 88: 590, 92: 591, 93: 592, 98: 593,
                   132: 764, 168: 1024, 263: 1736}
        self.assertEqual(set(profiles), set(overrides) | set(sources))
        for camp, armor in overrides.items():
            self.assertIsNone(profiles[camp].defense_source)
            self.assertEqual(profiles[camp].armor, armor)
        for camp, source in sources.items():
            self.assertIsNone(profiles[camp].armor_override)
            self.assertEqual(profiles[camp].armor, mobs.stats(source).armor)

    def test_camp_santas_cannot_use_mansion_abilities(self):
        from types import SimpleNamespace as NS
        import mobs
        import ny27_mansion as mansion
        profiles = mansion.CAMP_SANTA_PROFILES
        self.assertEqual(set(profiles), {80, 81, 84, 85, 88, 92, 93, 98, 132, 168, 263})
        for camp, profile in profiles.items():
            self.assertLessEqual(profile.level, 18)
            if profile.defense_source:
                self.assertEqual(mobs.stats(profile.defense_source).hp_max, profile.hp)
            for hp in (profile.hp // 2, 1):
                mob = NS(hp=hp, hp_max=profile.hp, ap=20, aim=None, busy_until=0,
                         stats=NS(crit=7, weapon_type_id=profile.gun))
                fight = object.__new__(mansion.Mansion)
                fight.upstairs, fight.key, fight.mob = True, (1290, 1), mob
                fight.phase_until, fight.healed = None, False
                rc = NS(room=NS(loc=NS(id=camp)))
                fight.boss_step(rc, 100)
                fight.switch(rc, mansion.CRYO)
                fight.switch(rc, mansion.BLADE)
                self.assertEqual(mob.stats.weapon_type_id, profile.gun)
                self.assertEqual((mob.hp, mob.ap, fight.healed), (hp, 20, False))
                self.assertEqual((mob.stats.crit, fight.phase_until), (7, None))

    def test_camp_santa_toys(self):
        import ny27_mansion as mansion
        from unittest.mock import Mock, patch
        rng = Mock()
        rng.randint.return_value = 2
        gems = ((6944, 2), (6949, 2), (6954, 2))
        with patch.object(mansion.ny, 'enabled', return_value=True):
            for level in range(1, 19):
                self.assertEqual(mansion.camp_santa_loot(level, rng)[3:], ((3156, 1), (3157, 1)))
        with patch.object(mansion.ny, 'enabled', return_value=False):
            self.assertEqual(mansion.camp_santa_loot(1, rng), gems)

    def test_camp_santa_gems_at_ordinary_vendor_prices(self):
        import items
        import gold_trade
        import ny27_mansion as mansion
        from unittest.mock import Mock, call
        prices = {tid: gold_trade.afro_sale_unit(
            tid, items.params_of(tid),
            gold_trade.effective_sale_share(tid, gold_trade.NPC_SALE_SHARE))
            for tid in (6944, 6949, 6954)}
        for levels, low, high, floor, ceiling in (
            (range(1, 6), (2, 2, 2), (5, 3, 4), 7560, 14700),
            (range(6, 11), (4, 4, 4), (8, 9, 7), 15120, 29820),
            (range(11, 15), (8, 8, 8), (14, 15, 13), 30240, 52500),
            (range(15, 19), (12, 12, 12), (19, 20, 20), 45360, 74760),
        ):
            for level in levels:
                for counts, total in ((low, floor), (high, ceiling)):
                    with self.subTest(level=level, counts=counts):
                        rng = Mock()
                        rng.randint.side_effect = counts
                        drops = mansion.camp_santa_loot(level, rng)[:3]
                        self.assertEqual(drops, tuple(zip(prices, counts)))
                        self.assertEqual(rng.randint.call_args_list,
                                         [call(a, b) for a, b in zip(low, high)])
                        self.assertEqual(sum(n * prices[tid] for tid, n in drops), total)
        rng = Mock()
        for level in (None, 0, -1, 19, 20):
            self.assertEqual(mansion.camp_santa_loot(level, rng), ())
        rng.randint.assert_not_called()

    def test_private_gifts_survive_midnight_and_stop_at_ten(self):
        import ny27_arena as arena
        import ny27_mansion as mansion
        mask = mansion.credit(self.store, self.cid, 0, 0)
        mask = mansion.credit(self.store, self.cid, mask, 1)
        self.now += 86400
        self.assertEqual(mansion.progress(self.store, self.cid, 1), mask)
        for slot in range(2, 10):
            mask = mansion.credit(self.store, self.cid, mask, slot)
        self.assertEqual(arena.gifts(self.store, self.cid, 1), 10)
        self.assertIsNone(mansion.credit(self.store, self.cid, mask, 0))
        self.assertEqual(self.inv.bag_pieces(), {ny.STOLEN_GIFT: 10})
        self.assertIn('Подарки сданы', arena.turn_in(self.store, self.cid, 8))
        self.assertEqual(self.inv.bag_pieces(), {ny.SNOWFLAKE: 2})
        self.assertIsNone(mansion.credit(self.store, self.cid, 0, 0))
        self.assertEqual(rewards.balance(self.owned()), 2)
        self.now += 86400
        self.assertEqual(mansion.credit(self.store, self.cid, 0, 0), 1)

    def test_daily_box(self):
        import ny27_gifts
        peer, _ = self.store.create_character(self.aid, 'BoxPeer', 0, '1')
        rewards.award(self.store, self.cid, 12, 'guard')
        rewards.award(self.store, peer, 17, 'santas')
        self.assertFalse(ledger.boxes(self.store, peer))
        for _ in range(2):
            self.assertIn('/нг подарок 1', self.gift())
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [ny.SNOWFLAKE, ny.DAILY_GIFT])
        args = ['1']
        self.assertIn('ёлке', self.gift(*args))
        self.now += 86400
        rewards.award(self.store, self.cid, 17, 'santas')
        with patch.object(rewards, 'near', return_value=True):
            self.assertIn('Получено', self.gift(*args))
            self.assertIn('/нг подарок 2', self.gift())
            self.assertNotIn('Получено', self.gift(*args))
        self.assertCountEqual([r['type_id'] for r in self.inv.rows()],
                              ny27_gifts.contents(1, 1) + [ny.SNOWFLAKE, ny.DAILY_GIFT])
        self.now = ny.EXPIRY - 1
        self.assertIn('Получено', self.gift('2'))
        self.assertCountEqual([r['type_id'] for r in self.inv.rows()],
                              [ny.SNOWFLAKE] + ny27_gifts.contents(1, 1) + ny27_gifts.contents(3, 2))
        self.assertFalse(ledger.boxes(self.store, self.cid))
        self.assertEqual(rewards.balance(self.owned()), 4)
        self.assertFalse(self.store.db.execute('SELECT 1 FROM ny27_sales').fetchone())

    def test_saved_boxes_whole_season(self):
        days = 25
        for day in range(ledger.day_of(ny.CLOSE)):
            self.now = ny.OPEN + day * 86400
            for route in ('santas', 'guard', 'frost'):
                rewards.award(self.store, self.cid, 13, route)
        self.now = ny.EXPIRY - 1
        self.assertEqual(len(ledger.boxes(self.store, self.cid)), days)
        with patch.object(self.inv, 'carry_limit', return_value=100000):
            for token in range(1, days + 1):
                self.assertTrue(self.gift().endswith(f'/нг подарок {token}'))
                self.assertIn('Получено', self.gift(str(token)))
        from collections import Counter
        self.assertEqual(Counter(r['type_id'] for r in self.inv.rows()),
                         {ny.SNOWFLAKE: 1, 60100: 25, 60106: 25, 60112: 25, 60113: 25, 60114: 25, 60131: 25,
                          60132: 25, 60124: 75, 60125: 75, ny.FROZEN_TIME: 22, 60119: 10, 60118: 7})
        self.assertFalse(ledger.boxes(self.store, self.cid))
        self.assertEqual(self.inv.bag_pieces()[ny.SNOWFLAKE], days + ledger.day_of(ny.CLOSE))
        self.assertEqual(rewards.balance(self.owned()), days + ledger.day_of(ny.CLOSE))

    def test_daily_box_rollback(self):
        rewards.award(self.store, self.cid, 12, 'santas')
        self.gift()
        self.now = ny.EXPIRY - 1
        args = ['1']
        create = self.inv.create

        def fail_third(tid):
            if tid == ny.FROZEN_TIME:
                raise RuntimeError('write failure')
            return create(tid)
        with patch.object(self.inv, 'carry_limit', return_value=0), patch.object(self.inv, 'create', side_effect=fail_third):
            with self.assertRaises(RuntimeError):
                self.gift(*args)
        self.assertEqual([r['type_id'] for r in self.inv.rows()], [ny.SNOWFLAKE, ny.DAILY_GIFT])
        self.assertEqual(ledger.boxes(self.store, self.cid)[0]['delivered'], ny.DAILY_GIFT)
        self.now = ny.EXPIRY
        self.assertEqual(self.gift(*args), ny.EXPIRED)

    def test_late_claim(self):
        with storage.atomic(self.store.db):
            for key in ('rescue1', 'rescue2', 'moroz_hat'):
                ledger.grant(self.store.db, self.cid, key, 9)
        self.now = ny.SALES_END
        rewards.collection(self.store, self.cid, 'мороз', False)
        self.assertFalse(rewards.style(self.store, self.cid))
        for _ in range(2):
            ledger.claim(self.s, ['rescue1', 'курочка'])
        self.assertFalse(self.inv.rows())
        self.assertEqual(set(ledger.pending(self.store, self.cid)), {'rescue1', 'rescue2'})
        self.now = ny.EXPIRY
        self.assertEqual(ledger.claim(self.s, ['rescue2', 'курочка']), ny.EXPIRED)

    def test_midnight_and_rollback(self):
        self.now = ny.OPEN + 86400
        self.assertFalse(rewards.award(self.store, self.cid, 9, 'santas', 0))
        with self.assertRaises(RuntimeError), storage.atomic(self.store.db):
            rewards.award(self.store, self.cid, 9, 'santas', 1)
            raise RuntimeError()
        self.assertFalse(self.owned())


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Rewards)
