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

    def test_bag_seven_purchases_and_four_activity_rewards(self):
        self.check_season_rewards(60119, 'Мешок', 9650)

    def test_nut_seven_purchases_and_four_activity_rewards(self):
        import inventory
        self.inv.trade = inventory.TradeSession(1, 1013, 197)
        self.assertEqual(ny.DOSES[60118].value, 65)
        self.assertEqual(ny.DOSES[60120].value, 25)
        self.check_season_rewards(60118, 'Опыт', 8320)

    def check_season_rewards(self, tid, label, gold_left):
        peer, _ = self.store.create_character(self.aid, 'OtherTester', 0, '1')
        self.assertTrue(peer)
        for day in range(12):
            self.now = ny.OPEN + day * 86400
            if day < 7:
                self.assertEqual(self.buy_dose(tid), 0)
                with storage.atomic(self.store.db):
                    reason = self.reserve_dose(peer, tid)
                    self.assertIn('00:00 МСК' if day < 6 else '7/7', reason)
            self.assertTrue(rewards.award(self.store, self.cid, 13, 'santas'))
            if (day + 1) % 3 == 0:
                key = 'days' + str(day + 1)
                self.assertIsNotNone(ledger.deliver(self.inv, key, tid))
                self.assertIsNone(ledger.deliver(self.inv, key, 60119 if tid == 60118 else 60118))
        self.assertNotEqual(self.buy(tid), 0)
        self.assertIn(f'{label} 0/0', ledger.quota(self.store.db, peer))
        self.assertEqual(self.store.money(self.cid)[1], gold_left)
        self.assertEqual(sum(r['type_id'] == tid for r in self.inv.rows()), 11)

    def test_calendar_and_collection(self):
        for day in range(20):
            self.now = ny.OPEN + day * 86400
            for path in ('santas', 'frost', 'guard'):
                self.assertTrue(rewards.award(self.store, self.cid, 13, path))
        self.assertEqual(rewards.balance(self.owned()), 20)
        self.assertEqual(set(ledger.pending(self.store, self.cid)),
                         {'santas', 'group', 'days2', 'days3', 'days5', 'days6',
                          'days8', 'days9', 'days11', 'days12'})
        self.now = ny.CLOSE
        rewards.collection(self.store, self.cid, 'заяц', False)
        self.assertEqual(rewards.balance(self.owned()), 20)
        for label in rewards.PRICES:
            for _ in range(2):
                rewards.collection(self.store, self.cid, label, True)
        self.assertEqual(rewards.balance(self.owned()), 0)
        self.assertEqual(rewards.style(self.store, self.cid), rewards.ICONS['маска'])
        self.assertFalse(self.inv.rows())
        self.now = ny.EXCHANGE_END
        rewards.collection(self.store, self.cid, 'олень', False)
        self.assertEqual(rewards.style(self.store, self.cid), 'olen_hat')

    def test_extra_treats_on_nonconsecutive_days(self):
        for day in range(1, 13):
            self.now = ny.OPEN + (day - 1) * 2 * 86400
            for _ in range(2):
                rewards.award(self.store, self.cid, 13, 'santas')
            if day in (2, 5, 8, 11):
                key = f'days{day}'
                self.assertIsNone(ledger.deliver(self.inv, key, 60119))
                self.assertIsNotNone(ledger.deliver(self.inv, key, 60102))
                self.assertIsNone(ledger.deliver(self.inv, key, 60108))
        self.assertEqual(len(self.inv.rows()), 4)
        self.assertEqual(rewards.balance(self.owned()), 12)

    def test_late_claim(self):
        with storage.atomic(self.store.db):
            for key in ('rescue1', 'rescue2', 'moroz_hat'):
                ledger.grant(self.store.db, self.cid, key, 9)
        self.now = ny.CLOSE
        rewards.collection(self.store, self.cid, 'мороз', False)
        self.assertEqual(rewards.style(self.store, self.cid), 'moroz_hat')
        for _ in range(2):
            ledger.claim(self.s, ['rescue1', 'курочка'])
        self.assertEqual(len(self.inv.rows()), 1)
        self.assertEqual(set(ledger.pending(self.store, self.cid)), {'rescue2'})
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
