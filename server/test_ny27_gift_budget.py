import os
import unittest
from unittest.mock import patch

import inventory
import items
import ny27_gift_budget as gifts
import new_year as ny
import combat
import mail
import barter
import gold_trade


class Budget(unittest.TestCase):
    def test_compact_legacy_gifts_and_fill_up_to_stack_limit(self):
        import accounts
        from types import SimpleNamespace
        store = accounts.Store(':memory:')
        self.addCleanup(store.close)
        aid, _ = store.register('stackowner', 'test-only')
        cid, _ = store.create_character(aid, 'Stackowner', 0, '1')
        inv = inventory.Inventory(SimpleNamespace(char_id=cid, send=lambda *a, **k: None), store)
        for tid in gifts.SUPPLY_STACKS:
            limit = items.params_of(tid)['max_count']
            inv.create(tid, limit - 3)
            inv.create(tid, 2)
            locked = inv.create(tid, 4)
            inv.locked.add(locked['uniq'])
            before = inv.total_weight()
            inv.normalize_reward_stacks()
            self.assertEqual(inv.total_weight(), before)
            self.assertEqual(inv.normalize_reward_stacks(), [])
            inv.give_stacked(tid, 8)
            self.assertEqual(sorted(r['count'] for r in inv.rows() if r['type_id'] == tid), [4, 7, limit])
            self.assertEqual(store.item(locked['uniq'])['count'], 4)

    def test_tree_distribution_and_clan_prices(self):
        import shop_bands
        stock = [{t for seller in sellers for t in items.stock_for(seller, loc)}
                 for loc, sellers in [(609, (714, 1013, 2018)), (1443, (1013, 2018, 5240))]]
        for level, q in zip(range(10, 19, 2), gifts.PRICES, strict=True):
            params = items.params_of(q)
            self.assertEqual(params['action_map'], items.ACT_USE_IDLE)
            self.assertEqual(params['g_cost'], gifts.PRICES[q])
            self.assertTrue(mail.postable(q) and barter.tradable(q))
            self.assertFalse(combat.drops_on_death(q) or gold_trade.auctionable(q))
            self.assertTrue(items.npc_buyback_forbidden(q))
            pool = gifts.POOLS[q]
            self.assertEqual(len(set(t for t, _, _ in pool)), len(pool))
            self.assertEqual(sum(w for _, _, w in pool), 120)
            self.assertEqual(gifts.TOTAL_WEIGHT, 4000)
            weapons, plans = pool[:-2], pool[-2:]
            pack = gifts.SUPPLIES[q]
            self.assertEqual(sum(w for _, _, w in weapons), 60)
            self.assertEqual({w for _, _, w in weapons}, {60 // len(weapons)})
            self.assertEqual([(n,w) for _,n,w in plans], [(1,30),(1,30)])
            self.assertEqual(items.params_of(pack.injector)['use_count'], 20)
            self.assertEqual(items.params_of(pack.medical)['use_count'], 1)
            self.assertEqual(pack.rounds, [(25,35),(35,50),(45,65),(60,100),(75,150)][(level-10)//2])
            self.assertLessEqual(5 + 15 / pack.injector_every, 10)
            self.assertLessEqual(gifts.expected(q, clan_sale=True) * 5, gifts.PRICES[q] * 6)
            for t, n, _ in weapons:
                self.assertEqual(n, 1)
                _, required, _, gold = shop_bands.wares()[t]
                self.assertEqual((required, gold), (level, 1))
                self.assertIn(items.root_of(t), (items.FIRE_ARM, items.COLD_ARM))
                self.assertFalse(items.out_of_game(t))
            for t in (pack.ammo, pack.medical, pack.injector):
                self.assertTrue(all(t in catalog for catalog in stock))
                self.assertEqual(inventory.purchase_pmod(t, inventory.BASE_PURCHASE), .9)
            value = gifts.expected(q)
            self.assertLessEqual(value * 5, gifts.PRICES[q] * 6)
            self.assertGreater(value, gifts.PRICES[q])

    def test_exclusive_rare_and_complete_packs(self):
        from collections import Counter
        for tid, pool in gifts.POOLS.items():
            pack = gifts.SUPPLIES[tid]
            with patch.object(gifts.secrets, 'randbelow', side_effect=range(120)):
                actual = Counter(gifts.draw(tid) for _ in range(120))
            self.assertEqual(actual, {((t, n),): w for t, n, w in pool})
            for stone in gifts.STONES:
                for high in (0, 1):
                    bounds = [120 if not high else gifts.TOTAL_WEIGHT - 1, high * (pack.injector_every - 1),
                              high * (pack.rounds[1] - pack.rounds[0]), high * (pack.stones[1] - pack.stones[0])]
                    with (patch.object(gifts.secrets, 'randbelow', side_effect=bounds),
                          patch.object(gifts.secrets, 'choice', return_value=stone)):
                        self.assertEqual(gifts.draw(tid), ((pack.ammo, pack.rounds[high]),
                                         (pack.medical, 5) if high else (pack.injector, 1),
                                         (stone, pack.stones[high])))

    def test_surprise_text(self):
        import quests
        self.assertFalse(set(quests.given_by(ny.TREE)).intersection(range(19533,19538)))
        for tid, pool in gifts.POOLS.items():
            text = ny.TREE_GIFTS[tid] + ny.TREE_GIFT_DESC
            self.assertIn('Использовать', text)
            self.assertIn('набор припасов с камнями или один редкий приз', text)
            self.assertNotIn('%', text)
            for prize, _, _ in pool:
                self.assertNotIn(inventory.item_title(prize).removesuffix(' (G)'), text)

    @patch.dict(os.environ, LAVA_NY27_SALES='1', LAVA_NY27_QUESTS='1')
    def test_default_sales_window_and_shutdown(self):
        os.environ.pop('LAVA_NY27_LOOTBOXES', None)
        for now, expected in ((ny.OPEN - 1, False), (ny.OPEN, True),
                              (ny.SALES_END - 1, True), (ny.SALES_END, False), (ny.CLOSE, False)):
            with patch.object(ny.time, 'time', return_value=now):
                for loc in (41, 255, 445, 446, 185):
                    shop = list(gifts.PRICES) if expected else []
                    if loc != 185 and ny.OPEN <= now < ny.CLOSE:
                        shop.append(ny.CERTIFICATE)
                    for doctor in (1013, 5215):
                        self.assertNotIn(ny.CERTIFICATE, items.stock_for(doctor, loc))
                    self.assertEqual(items.stock_for(ny.TREE, loc), shop)
                self.assertEqual(items.stock_for(ny.TREE, 379), [])
        with patch.object(ny.time, 'time', return_value=ny.OPEN):
            for flag in ('LAVA_NY27_SALES', 'LAVA_NY27_LOOTBOXES', 'LAVA_NY27_QUESTS'):
                with patch.dict(os.environ, {flag: '0'}):
                    self.assertFalse(gifts.stock(41))
            with patch.object(inventory, 'BASE_PURCHASE', dict(pmod=1)):
                self.assertFalse(gifts.stock(41))

if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Budget)
