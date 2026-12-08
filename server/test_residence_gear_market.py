"""Read-only catalogue checks; no game server, sockets or client."""
import copy
import json
import unittest
from unittest.mock import patch

import battle_balance
import combat
import gold_trade
import inventory
import items
import names
import residence_gear as gear
import restore_policy
import sets
import progression
import shop_bands


class ResidenceMarket(unittest.TestCase):
    def test_p_medicines_keep_gold_prices_doses_descriptions_and_death_retention(self):
        character = progression.Character()
        character.set_skill(progression.MEDICINE, 10)
        for type_id in range(6067,6073):
            p=items.params_of(type_id)
            self.assertEqual((p['cost'],p['g_cost'],p['use_count'],p['premium']),
                             (0,type_id-6066,5,1))
            self.assertEqual(p['heal_cost'],(7,10,12,15,17,20)[type_id-6067])
            self.assertEqual(p['heal_time'],1200)
            self.assertEqual(p['desc'],items.DESC_ID_OFFSET+type_id)
            self.assertTrue(names.known(p['desc']))
            self.assertFalse(items.out_of_game(type_id))
            self.assertFalse(combat.drops_on_death(type_id))
            self.assertTrue(gold_trade.transferable(type_id))
            self.assertTrue(gold_trade.auctionable(type_id))
            self.assertEqual(items.residence_gear_use_error(type_id,character),gear.STATUS_REQUIRED)
            for status in (1,2):
                character.premium=status
                self.assertIsNone(items.residence_gear_use_error(type_id,character))
            character.premium=0
        for p_id,h_id,s_id,g_id in ((6071,6059,6065,6077),(6072,6060,6066,6078)):
            p,h,s,g=map(items.params_of,(p_id,h_id,s_id,g_id))
            for key in ('min_h_rest','max_h_rest'):
                self.assertEqual(p[key],(h[key]+g[key])//2)
            for key in ('min_st_rest','max_st_rest'):
                self.assertEqual(p[key],(s[key]+g[key])//2)
        self.assertTrue(items.out_of_game(6511))

    def test_p_medicines_follow_city_tiers_and_gold_counters(self):
        for _name,low,top,_places in shop_bands.CITIES:
            gold=shop_bands.goods(('combat_meds',),low,top,'gold')
            afro=shop_bands.goods(('combat_meds',),low,top,'afro')
            expected={6067+i for i,floor in enumerate((0,4,8,12,16,20))
                      if low-shop_bands.MED_REACH <= floor <= top}
            self.assertEqual(set(gold)&gear.MEDICINES,expected)
            self.assertFalse(set(afro)&gear.MEDICINES)
        stock=items.stock_for(1206,102)
        self.assertEqual([t for t in stock if t in gear.MEDICINES],[6067,6068,6069])

    def test_midpoints_preserve_sources_and_requirements(self):
        with open(sets.PATH, encoding='utf-8') as source:
            original = json.load(source)
        before = copy.deepcopy(original)
        expanded = gear.with_sets(original)['sets']
        self.assertEqual(original, before)
        for p_id, (a_id, g_id) in gear.SET_REFERENCES.items():
            a, g, p = (expanded[str(t)] for t in (a_id, g_id, p_id))
            self.assertEqual(p['level'], g['level'])
            self.assertEqual(p['variant'], 'P')
            for slot, member in p['members'].items():
                ap, gp = a['members'][slot], g['members'][slot]
                self.assertEqual(member.get('need'), gp.get('need'))
                self.assertEqual(member.get('need'), ap.get('need'))
                for key in {'armor_class', 'max_break_abs', 'weight'} | {
                        k for k in ap.keys() | gp.keys() if k.startswith('bonus_')}:
                    self.assertEqual(member[key], (ap.get(key, 0) + gp.get(key, 0)) // 2)
                self.assertEqual(items.params_of(member['type'])['armor_class'], member['armor_class'])
            for count, bonus in p['bonus'].items():
                for key, value in bonus.items():
                    self.assertEqual(value, (a.get('bonus', {}).get(count, {}).get(key, 0)
                                             + g.get('bonus', {}).get(count, {}).get(key, 0)) // 2)
        self.assertEqual(items.params_of(11301)['armor_class'], 495)

    def test_released_homemade_p_rifle_has_real_rifle_stats_and_midpoint_damage(self):
        a, p, g = (items.params_of(t) for t in (25671, 25673, 25672))
        for field in ('weapon_type', 'weight', 'clip_size', 'reload_time', 'reload_cost',
                      'max_break_abs', 'fire_mods', 'st_damage_min', 'st_damage_max',
                      'max_range', 'opt_range', 'end_opt_range', 'target_size', 'piercing',
                      'fire_costs', 'fire_times', 'comp_array', 'need_skills_m', 'need_skills'):
            self.assertEqual(p[field], a[field], field)
            self.assertEqual(p[field], g[field], field)
        self.assertEqual((p['weapon_type'], p['clip_size'], p['max_break_abs']), (items.RIFLE, 3, 800))
        self.assertEqual((p['equip_level'], p['equip_allowance']), (6, 3))
        self.assertEqual(p['h_damage_min'], [33, 0, 60])
        self.assertEqual(p['h_damage_max'], [110, 0, 159])
        for field in ('h_damage_min', 'h_damage_max'):
            self.assertEqual(p[field], [(lo + hi) // 2 for lo, hi in zip(a[field], g[field])])
        self.assertIn(6099, p['comp_array'])
        self.assertNotIn(6092, p['comp_array'])
        self.assertEqual(p['cost'], 32500)
        self.assertEqual((p['repair_cost'], p['repair_mod']), (g['repair_cost'], g['repair_mod']))
        for mode in (0, 1, 2):
            self.assertEqual(battle_balance.weapon_hit_cap(25673, mode),
                             battle_balance.weapon_hit_cap(25672, mode))
        stock = items.stock_for(1202, 36)
        self.assertEqual(stock[stock.index(25671):stock.index(25671) + 3], [25671, 25673, 25672])
        # Public restoration must not rewrite the range's frozen source frame.
        from training.balance import before_release
        archived = before_release(25673, copy.deepcopy(p))
        self.assertEqual((archived['weapon_type'], archived['clip_size'], archived['max_break_abs']),
                         (items.PISTOL, 8, 120))
        self.assertEqual(archived['comp_array'], [6092, 6104, 6116, 6189])
        self.assertNotIn('equip_level', archived)

    def test_public_prices_repair_and_acquisition(self):
        for p, g in gear.COUNTERPARTS.items():
            with self.subTest(p=p, g=g):
                pp, gp = items.params_of(p), items.params_of(g)
                self.assertEqual(pp['cost'], gp['g_cost'] * 500)
                self.assertEqual(pp['g_cost'], 0)
                self.assertTrue(gold_trade.transferable(p))
                self.assertFalse(items.out_of_game(p))
                self.assertFalse(items.acquisition_blocked(p))
                self.assertIn(items.root_of(p), (items.FIRE_ARM, items.WEAR))
                self.assertEqual(pp['repair_cost'], gp['repair_cost'])
                self.assertEqual(pp.get('repair_mod', 1), gp.get('repair_mod', 1))
                # Equal fractional wear: ordinary repair quotes must match,
                # independent of the two models' factory durability.
                for breakage in (0, 25, 99):
                    self.assertEqual(inventory.repair_prices(pp, breakage, 100)[:2],
                                     inventory.repair_prices(gp, breakage, 100)[:2])
        with open(sets.PATH, encoding='utf-8') as source:
            members = gear.with_sets(json.load(source))['sets']['11003']['members']
        total = sum(items.params_of(m['type'])['cost'] for m in members.values())
        self.assertEqual(total, 8750000)

    def test_stock_expands_only_declared_gold_models(self):
        self.assertEqual(gear.market_stock([25421, 25422]), [25421, 25423, 25422])
        self.assertEqual(gear.market_stock([25422, 25421]), [25421, 25423, 25422])
        # A whole A set followed by G pieces becomes per-piece A/P/G groups.
        self.assertEqual(gear.market_stock([11289, 11290, 11309, 11310]),
                         [11289, 11299, 11309, 11290, 11300, 11310])
        self.assertEqual(gear.market_stock([25422, 25422, 6092]), [25423, 25422, 6092])
        self.assertEqual(gear.market_stock([6092]), [6092])
        for npc, location in ((5213, 185), (5161, 102)):
            stock = items._shop_stock(npc, location)
            self.assertEqual(len(stock), len(set(stock)))
            p_items = [t for t in stock if t in gear.COUNTERPARTS]
            self.assertTrue(p_items)
            self.assertTrue(all(gear.counterpart(t) in stock for t in p_items))
            self.assertNotIn(60055, stock)
        with patch.object(items, '_own_list', return_value=[60055]), \
                patch.object(items.shop_bands, 'apply', side_effect=lambda _t, _l, stock: stock):
            self.assertNotIn(60055, items._shop_stock(1, None))
            self.assertNotIn(60055, items.own_stock(1))

    def test_p_equipment_is_kept_on_death_without_gold_currency_classification(self):
        for p in (*gear.COUNTERPARTS, *gear.PERSONAL_REWARDS):
            self.assertFalse(combat.drops_on_death(p), p)
            self.assertFalse(combat.gold_item(p), p)
        self.assertTrue(combat.drops_on_death(25421))
        rows = [dict(uniq=i + 1, type_id=t, slot=inventory.BAG, count=1)
                for i, t in enumerate((*gear.COUNTERPARTS, *gear.PERSONAL_REWARDS))]
        # No successful loss roll can put P gear in a death bag.
        with patch.object(combat, 'roll', return_value=True):
            self.assertEqual(combat.death_losses(rows), [])
            for row in rows:
                row['slot'] = inventory.ARMOR
            self.assertEqual(combat.death_losses(rows), [])

    def test_city_counters_pair_p_with_gold_and_order_full_groups(self):
        afro_of = gear.market_afro_counterparts()
        for trader, place in ((5213, 185), (1224, 195), (1208, 49),
                              (1216, 126), (5161, 467), (1223, 126)):
            stock = items.stock_for(trader, place)
            self.assertNotIn(60055, stock)
            for p in set(stock) & gear.COUNTERPARTS.keys():
                gold = gear.counterpart(p)
                self.assertIn(gold, stock, (trader, place, p))
                self.assertEqual(stock.index(gold), stock.index(p) + 1)
                afro = afro_of[gold]
                if afro in stock:
                    self.assertEqual(stock.index(p), stock.index(afro) + 1)

    def test_restore_currency_rounding_and_client_quote_agree(self):
        for p in (*gear.COUNTERPARTS, *gear.PERSONAL_REWARDS):
            params = items.params_of(p)
            factory = params['max_break_abs']
            client_base = gold_trade.client_fields(p)['a_restore_base']
            self.assertEqual(client_base, gear.shop_price(p))
            for ceiling in (0, 1, factory // 2, factory - 1, factory):
                self.assertEqual(restore_policy.quote(p, params, ceiling),
                                 ('afro', restore_policy.price(dict(params, cost=client_base),
                                                              ceiling, currency='afro')))
            self.assertIsNone(restore_policy.quote(p, params, factory + 1)[1])

    def test_personal_reward_clones_finished_stats_once(self):
        public = items.static_info(25423)
        personal = items.static_info(60055)
        self.assertEqual(public[0], personal[0])
        identity = {'type', 'name', 'cost', 'g_cost', 'quest', 'exchang', 'premium'}
        self.assertEqual({k: v for k, v in public[1].items() if k not in identity},
                         {k: v for k, v in personal[1].items() if k not in identity})
        self.assertFalse(gold_trade.transferable(60055))
        self.assertFalse(gold_trade.auctionable(60055))
        self.assertEqual(personal[1]['quest'], 1)
        for mode in (0, 1, 2):
            self.assertEqual(battle_balance.weapon_hit_cap(60055, mode),
                             battle_balance.weapon_hit_cap(25423, mode))
        self.assertIn('(Личный)$', names.ALL[personal[1]['name']])
        personal[1]['need_skills'].append(999)
        self.assertNotIn(999, items.params_of(25423)['need_skills'])

    def test_registration_gate_and_unreleased_models(self):
        class Character:
            def __init__(self, status):
                self.status = status

            def premium_level(self):
                return self.status

        for p in (11301, 25423, 60055):
            self.assertEqual(gear.status_error(p, Character(0)), gear.STATUS_REQUIRED)
            self.assertIsNone(gear.status_error(p, Character(1)))
            self.assertIsNone(gear.status_error(p, Character(2)))
        self.assertEqual(gear.status_error(6511, Character(2)), gear.MODEL_UNAVAILABLE)
        self.assertTrue(items.out_of_game(6511))

    def test_new_public_aliases_do_not_expand_the_frozen_training_catalogue(self):
        from training import catalog
        from training import items as copies
        catalogue = catalog.item_catalogue()
        self.assertFalse(set(range(60050, 60056)) & catalogue.keys())
        self.assertIn(25423, catalogue)
        # Registry validation must succeed with all old identities retained.
        self.assertTrue(copies.registered_ids(
            set(catalogue) - set(copies.prototype_rows()), items.catalogue()))


if __name__ == '__main__':
    unittest.main()
