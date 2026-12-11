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


def assert_discounted_repair(case, residence, gold):
    case.assertEqual(residence['repair_cost'], gold['repair_cost'] * 0.65)
    case.assertEqual(residence.get('repair_mod', 1), gold.get('repair_mod', 1))
    expected = dict(gold, repair_cost=gold['repair_cost'] * 0.65)
    for brk in (0, 1, 50, 99, 100):
        for rate in (inventory.RMOD, inventory.RMOD * 0.5, inventory.RMOD * 0.7):
            case.assertEqual(inventory.repair_prices(residence, brk, 100, rate)[:2],
                             inventory.repair_prices(expected, brk, 100, rate)[:2],
                             (brk, rate))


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
        assert_discounted_repair(self, p, g)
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
                assert_discounted_repair(self, pp, gp)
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
        for p in (*gear.COUNTERPARTS, *gear.MODIFICATIONS, *gear.PERSONAL_REWARDS):
            params = items.params_of(p)
            factory = params['max_break_abs']
            client_base = gold_trade.client_fields(p)['a_restore_base']
            self.assertEqual(client_base, gear.shop_price(p) / 2)
            for ceiling in (0, 1, factory // 2, factory - 1, factory):
                self.assertEqual(restore_policy.quote(p, params, ceiling),
                                 ('afro', restore_policy.price(dict(params, cost=client_base),
                                                              ceiling, currency='afro')))
            self.assertIsNone(restore_policy.quote(p, params, factory + 1)[1])

    def test_personal_rewards_inherit_the_discounted_repair(self):
        for personal, public in gear.PERSONAL_REWARDS.items():
            with self.subTest(personal=personal):
                params, source = items.params_of(personal), items.params_of(public)
                gold = items.params_of(gear.counterpart(personal))
                self.assertEqual((params['repair_cost'], params.get('repair_mod', 1)),
                                 (source['repair_cost'], source.get('repair_mod', 1)))
                assert_discounted_repair(self, params, gold)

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
        for bound, source in gear.PERSONAL_REWARDS.items():
            self.assertEqual(names.ALL[items.STRING_ID_OFFSET + bound],
                             names.ALL[items.STRING_ID_OFFSET + source])
        personal[1]['need_skills'].append(999)
        self.assertNotIn(999, items.params_of(25423)['need_skills'])

    def test_all_reward_uzi_variants_differ_only_in_identity_and_commerce(self):
        import barter, mail
        character = progression.Character()
        character.premium = 1
        for bound in (60055, 60058, 60059, 60060, 60061):
            public = gear.PERSONAL_REWARDS[bound]
            original, personal = items.params_of(public), items.params_of(bound)
            allowed = {'type', 'name', 'cost', 'quest', 'exchang'}
            self.assertEqual({k:v for k,v in original.items() if k not in allowed},
                             {k:v for k,v in personal.items() if k not in allowed}, bound)
            self.assertEqual(names.text(original['name']), names.text(personal['name']))
            self.assertEqual((personal['cost'], personal['quest'], personal['exchang']), (0, 1, 0))
            self.assertTrue(barter.tradable(public))
            self.assertTrue(mail.postable(public))
            self.assertTrue(gold_trade.auctionable(public))
            self.assertFalse(barter.tradable(bound))
            self.assertFalse(mail.postable(bound))
            self.assertFalse(gold_trade.auctionable(bound))
            self.assertEqual(gold_trade.afro_sale_unit(bound, personal), 0)
            self.assertEqual(items.residence_gear_use_error(bound, character),
                             items.residence_gear_use_error(public, character))
            factory = original['max_break_abs']
            for ceiling in (factory, factory*9//10, factory//2):
                for brk in (0, ceiling//2, ceiling):
                    self.assertEqual(inventory.repair_prices(original, brk, ceiling),
                                     inventory.repair_prices(personal, brk, ceiling))
                self.assertEqual(restore_policy.quote(public, original, ceiling),
                                 restore_policy.quote(bound, personal, ceiling))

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


class PWeaponCraft(unittest.TestCase):
    def setUp(self):
        from test_weapon_upgrade_integrity import UpgradeOperations
        self.f = UpgradeOperations()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.s, self.store = self.f.s, self.f.store
        self.s.char.premium = 1
        self.s.char.save(self.store)

    def recipes(self, gun=None):
        import quests
        return [r for r in quests.table_rows()
                if isinstance(r.get('craft'), dict) and r['craft'].get('line') == 'P'
                and (gun is None or r['craft']['gun'] == gun)]

    def clear(self):
        for table in ('items', 'char_quests', 'char_quests_done'):
            self.store.db.execute('DELETE FROM ' + table + ' WHERE char_id=?', (self.f.cid,))
        self.store.db.commit()
        self.f.frames.clear()

    def test_no_p_firearm_is_salvageable(self):
        import craft
        checked = 0
        for type_id, (root, _name) in items.catalogue().items():
            if root == items.FIRE_ARM and items.premium(type_id):
                self.assertIsNone(craft.salvageable(type_id), type_id)
                checked += 1
        self.assertGreaterEqual(checked, 64)
        self.assertEqual(craft.salvageable(25421), ('smg', 10))
        self.assertEqual(craft.salvageable(25514), ('smg', 13))

    def test_salvage_refuses_p_without_loss_and_consumes_only_broken_a(self):
        import craft, quests
        self.s.char.set_spec(11, 1)
        rows = quests.table_rows()
        for p_type, a_type, level in ((25423, 25421, 10), (25516, 25514, 13),
                                     (60055, 25421, 10)):
            with self.subTest(type_id=p_type):
                self.clear()
                self.s.char.afro, self.s.char.gold = 10**8, 10**7
                self.s.char.save(self.store)
                recipe = next(r for r in rows if isinstance(r.get('craft'), dict)
                              and r['craft'].get('family') == 'salvage'
                              and r['craft']['weapon'] == 'smg'
                              and r['craft']['levels'][0] <= level <= r['craft']['levels'][1])
                ammo = items.params_of(p_type)['comp_array'][0]
                p = self.f.give(p_type, brk=0, ammo_count=3, ammo_type=ammo)
                qid = self.f.take(recipe)
                before = self.store.money(self.f.cid), list(self.s.inv.rows())
                finish = lambda: self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                finish()
                self.assertNotEqual(self.f.acks(), [0])
                self.assertEqual((self.store.money(self.f.cid), self.s.inv.rows()), before)
                self.assertIsNotNone(self.store.quest(qid))
                self.assertFalse(self.store.quest_done(self.f.cid, recipe['type']))
                a = self.f.give(a_type, brk=0)
                self.f.frames.clear()
                finish()
                self.assertEqual(self.f.acks(), [0])
                self.assertIsNone(self.store.item(a['uniq']))
                self.assertEqual(self.store.item(p['uniq']), before[1][0])
                self.assertTrue(self.store.quest_done(self.f.cid, recipe['type']))

    def test_p_recipes_use_afro_pairs_and_keep_single_blueprints_without_new_drop_slots(self):
        import craft, quests
        self.assertEqual(len(self.recipes()), 383)
        afro = gear.market_afro_counterparts()
        all_rows = craft.rows()
        by_key = {r['craft']['key']: r for r in quests.table_rows()
                  if isinstance(r.get('craft'), dict)}
        for p, g in gear.COUNTERPARTS.items():
            if items.root_of(p) != items.FIRE_ARM:
                continue
            expected = {(r['effect'], r['blueprint']) for r in all_rows.values()
                        if r.get('family') == 'upgrade' and r['gun'] in (afro[g], g)
                        and craft.blueprint_line(r['blueprint']) != 'G'}
            actual = {(r['craft']['effect'], r['craft']['blueprint']) for r in self.recipes(p)}
            self.assertEqual(actual, expected, p)
        for r in self.recipes():
            parent = by_key[r['craft']['key'].rsplit(':residence-', 1)[0]]
            for field in ('give', 'take', 'level', 'max_level'):
                self.assertEqual(r.get(field), parent.get(field), (r['type'], field))
            self.assertFalse(any('mobs' in slot or 'drop' in slot for slot in r['objs']))
            self.assertEqual(r.get('cost_afro', 0) + r.get('cost_gold', 0), 0)
            self.assertEqual(r['rew_obj'], [r['craft']['mod']])

    def test_upgrader_accepts_afro_pair_and_preserves_wrong_gold_blueprint(self):
        import craft
        candidates = [r for r in self.recipes(60055) if r['craft']['effect'] == 'damage_clipsize']
        self.assertEqual(len({r['craft']['blueprint'] for r in candidates}), 1)
        for recipe in candidates:
            self.clear()
            c = recipe['craft']
            gun = self.f.give(c['gun'])
            gold_bp = next(t for t, (_, name) in items.catalogue().items()
                           if name == items.catalogue()[c['blueprint']][1].replace('_afro_', '_gold_'))
            self.f.give(gold_bp)
            before = list(self.s.inv.rows())
            craft.upgrade(self.s, recipe['give'][0], gun, c['mod'])
            self.assertNotEqual(self.f.acks(), [0])
            self.assertEqual(self.s.inv.rows(), before)
            self.f.frames.clear()
            self.f.give(c['blueprint'])
            craft.upgrade(self.s, recipe['give'][0], gun, c['mod'])
            self.assertEqual(self.f.acks(), [0])
            self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, gold_bp: 1})

    def test_modifications_apply_to_p_stats_and_keep_status_death_and_discounted_repair(self):
        import craft
        for t, r in gear.MODIFICATIONS.items():
            base, modified, gold = (items.params_of(k) for k in (r['base'], t, r['gold']))
            self.assertEqual(modified['premium'], 1, t)
            self.assertEqual((modified['cost'], modified['g_cost']), (base['cost'], 0))
            self.assertFalse(combat.drops_on_death(t))
            self.assertIsNone(items.residence_gear_use_error(t, self.s.char))
            self.s.char.premium = 0
            self.assertEqual(items.residence_gear_use_error(t, self.s.char), gear.STATUS_REQUIRED)
            self.s.char.premium = 1
            self.assertEqual(modified['comp_array'], base['comp_array'])
            assert_discounted_repair(self, modified, gold)
            if r['effect'] in ('damage', 'damage_clipsize'):
                self.assertEqual(modified['h_damage_max'],
                                 [int(v * 1.1 + .5) if v else 0 for v in base['h_damage_max']])
            if r['effect'] in ('clipsize', 'damage_clipsize'):
                self.assertEqual(modified['clip_size'], base['clip_size'] * 2)
            if r['effect'] == 'attrition_x2':
                self.assertEqual(modified['max_break_abs'], base['max_break_abs'] * 2)

    def test_ump_at_347_accepts_afro_for_a_and_p_but_never_gold_for_p(self):
        from types import SimpleNamespace
        import craft, quests, setcraft, upgrader
        for gun_type in (25514, 25516):
            for path in ('window', 'quest'):
                with self.subTest(gun=gun_type, path=path):
                    self.clear()
                    recipe = next(r for r in quests.table_rows()
                                  if isinstance(r.get('craft'), dict)
                                  and r['craft'].get('gun') == gun_type
                                  and r['craft'].get('blueprint') == 37639
                                  and 347 in r['give'])
                    c = recipe['craft']
                    if gun_type == 25516:
                        self.assertEqual(c['mod'], 25525)
                    params = items.params_of(gun_type)
                    ammo = params['comp_array'][0]
                    top = params['max_break_abs']
                    gun = self.f.give(gun_type, brk=top//3, max_break_cur=top*3//4,
                                      ammo_type=ammo, ammo_count=7)
                    old = craft.wear_of(gun)
                    self.f.give(37673)
                    qid = self.f.take(recipe)
                    if path == 'window':
                        self.s.room = SimpleNamespace(npcs={1: SimpleNamespace(type_id=347)})
                        self.s.npc_session = upgrader.SESSION_UPGRADE
                        window = upgrader.Window(self.s)
                        window.open_, window.npc_type, window.room = True, 347, self.s.room
                        request = dict(s_status=1, obj=inventory.oid_of(gun), param=c['mod'])
                        finish = lambda: window.ss_upd(request)
                    else:
                        finish = lambda: self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                    before = list(self.s.inv.rows())
                    finish()
                    self.assertNotEqual(self.f.acks(), [0])
                    self.assertEqual(self.s.inv.rows(), before)
                    self.f.give(37639)
                    self.f.frames.clear()
                    finish()
                    self.assertEqual(self.f.acks(), [0])
                    result = next(r for r in self.s.inv.rows() if r['type_id'] == c['mod'])
                    self.assertEqual((result['brk'], result['max_break_cur']),
                                     setcraft.worn_as(old, items.params_of(c['mod'])['max_break_abs']))
                    self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, 37673: 1, ammo: 7})
                    self.assertEqual(items.premium(c['mod']), gun_type == 25516)
                    if gun_type == 25516:
                        self.assertFalse(combat.drops_on_death(c['mod']))
                    if path == 'window':
                        request['obj'] = inventory.oid_of(result)
                    self.f.frames.clear()
                    before = list(self.s.inv.rows())
                    finish()
                    self.assertNotEqual(self.f.acks(), [0])
                    self.assertEqual(self.s.inv.rows(), before)

    def test_afro_blueprint_produces_p_and_keeps_wear_and_loaded_ammo(self):
        import craft, setcraft
        candidates = [r for r in self.recipes(26076) if r['craft']['effect'] == 'damage_clipsize']
        self.assertEqual(len({r['craft']['blueprint'] for r in candidates}), 1)
        for recipe in candidates:
            self.clear()
            c = recipe['craft']
            top = items.params_of(c['gun'])['max_break_abs']
            ammo = items.params_of(c['gun'])['comp_array'][0]
            gun = self.f.give(c['gun'], brk=top//3, max_break_cur=top*3//4,
                              ammo_count=2, ammo_type=ammo)
            old = craft.wear_of(gun)
            qid = self.f.take(recipe)
            self.f.give(c['blueprint'])
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertEqual(self.f.acks(), [0])
            result = next(r for r in self.s.inv.rows() if r['type_id'] == c['mod'])
            self.assertEqual((result['brk'], result['max_break_cur']),
                             setcraft.worn_as(old, items.params_of(c['mod'])['max_break_abs']))
            self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, ammo: 2})
            self.f.frames.clear()
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertNotEqual(self.f.acks(), [0])
            self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, ammo: 2})

    def test_failed_upgrade_keeps_weapon_blueprint_and_wear(self):
        recipe = self.recipes(25673)[0]
        c = recipe['craft']
        gun = self.f.give(c['gun'], brk=300, max_break_cur=700)
        qid = self.f.take(recipe)
        self.f.give(c['blueprint'])
        before = list(self.s.inv.rows())
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('test rollback')):
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertNotEqual(self.f.acks(), [0])
        self.assertEqual(self.s.inv.rows(), before)
        self.assertIsNotNone(self.store.quest(qid))

    def test_m60_p_range_upgrade_preserves_wear_and_returns_seven_loaded_rounds(self):
        import craft, setcraft
        for skill in range(progression.SKILLS):
            self.s.char.set_skill(skill, 18)
        self.s.char.save(self.store)
        candidates = [r for r in self.recipes(25057)
                      if r['craft']['effect'] == 'shotrange' and 758 in r['give']]
        self.assertEqual(len(candidates), 1)
        recipe = candidates[0]
        c = recipe['craft']
        ammo = items.params_of(c['gun'])['comp_array'][0]
        gun = self.f.give(c['gun'], brk=725, max_break_cur=1450, ammo_count=7, ammo_type=ammo)
        old = craft.wear_of(gun)
        qid = self.f.take(recipe)
        self.f.give(c['blueprint'])
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertEqual(self.f.acks(), [0])
        result = next(r for r in self.s.inv.rows() if r['type_id'] == c['mod'])
        self.assertEqual((result['brk'], result['max_break_cur']),
                         setcraft.worn_as(old, items.params_of(c['mod'])['max_break_abs']))
        self.assertTrue(items.premium(result['type_id']))
        self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, ammo: 7})
        self.f.frames.clear()
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
        self.assertNotEqual(self.f.acks(), [0])
        self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, ammo: 7})

    def test_personal_reward_keeps_binding_for_every_available_effect(self):
        import craft, setcraft
        for recipe in self.recipes(60055):
            self.clear()
            c = recipe['craft']
            params = items.params_of(c['gun'])
            top, ammo = params['max_break_abs'], params['comp_array'][0]
            gun = self.f.give(c['gun'], brk=top//3, max_break_cur=top*3//4,
                              ammo_type=ammo, ammo_count=3)
            wear = craft.wear_of(gun)
            qid = self.f.take(recipe)
            self.f.give(c['blueprint'])
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertEqual(self.f.acks(), [0])
            p = items.params_of(c['mod'])
            self.assertEqual((p['quest'], p['exchang'], p['premium']), (1, 0, 1))
            self.assertFalse(gold_trade.transferable(c['mod']))
            self.assertFalse(gold_trade.auctionable(c['mod']))
            self.assertFalse(combat.drops_on_death(c['mod']))
            result = next(r for r in self.s.inv.rows() if r['type_id'] == c['mod'])
            self.assertEqual((result['brk'], result['max_break_cur']),
                             setcraft.worn_as(wear, p['max_break_abs']))
            self.assertEqual(self.s.inv.bag_pieces(), {c['mod']: 1, ammo: 3})

    def test_public_and_reward_uzi_repair_restore_and_delete_identically(self):
        self.s.inv.trade = inventory.TradeSession(1, 1200)
        for bound in (60055, 60058, 60059, 60060, 60061):
            results = []
            for t in (gear.PERSONAL_REWARDS[bound], bound):
                self.clear()
                self.store.set_money(self.f.cid, 10**8, 10**7)
                self.s.char.afro, self.s.char.gold = 10**8, 10**7
                params = items.params_of(t)
                top, ammo = params['max_break_abs'], params['comp_array'][0]
                row = self.f.give(t, brk=top//2, max_break_cur=top,
                                  ammo_count=3, ammo_type=ammo)
                self.assertTrue(inventory.wearable(row, 20, self.s.char))
                if t == bound:
                    before = list(self.s.inv.rows())
                    self.s.inv.sell(dict(obj=inventory.oid_of(row), param=1))
                    self.assertNotEqual(self.f.acks(), [0])
                    self.assertEqual(self.s.inv.rows(), before)
                    self.f.frames.clear()
                self.s.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_REPAIR)
                self.assertEqual(self.f.acks(), [0])
                repaired = self.store.item(row['uniq'])
                self.assertEqual((repaired['brk'], repaired['max_break_cur']),
                                 (int(top*.9), int(top*.9)))
                self.f.frames.clear()
                self.s.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_RESTORE)
                self.assertEqual(self.f.acks(), [0])
                restored = self.store.item(row['uniq'])
                self.assertEqual((restored['brk'], restored['max_break_cur'],
                                  restored['ammo_type'], restored['ammo_count']),
                                 (repaired['brk'], top, ammo, 3))
                results.append(self.store.money(self.f.cid))
                self.f.frames.clear()
                self.s.inv.use_delete(dict(obj=inventory.oid_of(restored)))
                self.assertEqual(self.f.acks(), [0])
                self.assertIsNone(self.store.item(row['uniq']))
                self.f.frames.clear()
                self.s.inv.use_delete(dict(obj=inventory.oid_of(restored)))
                self.assertNotEqual(self.f.acks(), [0])
            self.assertEqual(results[0], results[1], bound)

    def test_p_wears_and_loses_repair_ceiling_like_other_equipment(self):
        import craft
        self.s.inv.trade = inventory.TradeSession(1, 1200)
        for t in (25673, 25676, 10069, 60055, 60058, *range(11419, 11424)):
            self.clear()
            self.s.char.afro, self.s.char.gold = 10**12, 10**9
            self.s.char.save(self.store)
            factory = items.params_of(t)['max_break_abs']
            row = self.f.give(t, brk=factory//2, max_break_cur=factory)
            worn = self.s.inv.wear(row, 1)
            self.assertEqual(worn['brk'], row['brk']-1)
            self.s.inv.repair(dict(obj=inventory.oid_of(worn)), inventory.UPD_REPAIR)
            repaired = self.store.item(row['uniq'])
            self.assertEqual((repaired['brk'], repaired['max_break_cur']),
                             (int(factory*.9), int(factory*.9)))
            self.assertFalse(combat.drops_on_death(t))

    def test_rubezh_services_charge_once_and_restoration_does_not_fill_damage(self):
        self.s.inv.trade = inventory.TradeSession(1, 1200)
        for t in sorted(gear.STANDALONE_TYPES):
            with self.subTest(type_id=t):
                self.clear()
                self.s.char.afro, self.s.char.gold = 10**8, 10**7
                self.s.char.save(self.store)
                params = items.params_of(t)
                top = params['max_break_abs']
                row = self.f.give(t, brk=top//2, max_break_cur=top)
                rate = self.s.inv.current_trade_rates()['rmod']
                price = inventory.repair_prices(params, row['brk'], top, rate)[0]
                self.s.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_REPAIR)
                self.assertEqual(self.f.acks(), [0])
                self.assertEqual(self.store.money(self.f.cid), (10**8-price, 10**7))
                repaired = self.store.item(row['uniq'])
                self.assertEqual((repaired['brk'], repaired['max_break_cur']), (int(top*.9),)*2)
                self.store.update_item(row['uniq'], brk=0)
                currency, restore = restore_policy.quote(t, params, repaired['max_break_cur'])
                self.assertEqual(currency, 'afro')
                self.f.frames.clear()
                self.s.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_RESTORE)
                self.assertEqual(self.f.acks(), [0])
                restored = self.store.item(row['uniq'])
                self.assertEqual((restored['brk'], restored['max_break_cur']), (0, top))
                self.assertEqual(self.store.money(self.f.cid), (10**8-price-restore, 10**7))
                self.f.frames.clear()
                self.s.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_RESTORE)
                self.assertNotEqual(self.f.acks(), [0])
                self.assertEqual(self.store.money(self.f.cid), (10**8-price-restore, 10**7))

    def test_level18_gold_weapons_repair_charge_exact_tariff_and_keep_ammunition(self):
        import craft
        self.s.inv.trade = inventory.TradeSession(1, 1200)
        variants = {25040, 25056, 25820, 7071} | {
            t for t in items.catalogue() if (craft.mod_of(t) or (None,))[0] in (25040, 25056, 25820)
            and not items.acquisition_blocked(t)}
        self.assertEqual(len(variants), 16)
        for t in sorted(variants):
            for cash, success in ((27479, False), (27480, True)):
                with self.subTest(type_id=t, cash=cash):
                    self.clear()
                    self.s.char.afro, self.s.char.gold = cash, 0
                    self.s.char.save(self.store)
                    params = items.params_of(t)
                    top = params['max_break_abs']
                    ammo = params['comp_array'][0]
                    row = self.f.give(t, brk=top//2, max_break_cur=top,
                                      ammo_type=ammo, ammo_count=7)
                    self.s.inv.repair(dict(obj=inventory.oid_of(row)), inventory.UPD_REPAIR)
                    if success:
                        self.assertEqual(self.f.acks(), [0])
                        repaired = self.store.item(row['uniq'])
                        self.assertEqual((repaired['brk'], repaired['max_break_cur']),
                                         (int(top*.9),)*2)
                        self.assertEqual((repaired['ammo_type'], repaired['ammo_count']), (ammo, 7))
                        self.assertEqual(self.store.money(self.f.cid), (0, 0))
                    else:
                        self.assertNotEqual(self.f.acks(), [0])
                        self.assertEqual(self.store.item(row['uniq']), row)
                        self.assertEqual(self.store.money(self.f.cid), (cash, 0))


if __name__ == '__main__':
    unittest.main()
