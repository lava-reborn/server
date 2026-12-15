"""Released level-18 equipment, prices and progression; no sockets."""
import copy
import json
import os
import logging
from pathlib import Path
import unittest

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
logging.disable(logging.CRITICAL)

import combat
import craft
import gold_trade
import inventory
import items
import mobs
import names
import progression
import quests
import repair_policy
import residence_gear
import restore_policy
import sets


class Level18Release(unittest.TestCase):
    def test_insar_uses_his_native_camp_in_the_installed_world(self):
        import subprocess
        import sys
        root = Path(__file__).resolve().parents[1]
        code = '''
import hashlib
from pathlib import Path
import boundary_world, world, travel
record = boundary_world.cell_row(6140, 1869)
assert (record['id'], record['template'], record['source_location']) == (63, 63, 63)
assert not record['boundary'] and not record['no_map']
assert world.location_at(6140.5, 1869.5) == 63
loc = world.location(63)
assert loc.spawns == [(2352, 104), (2858, 86)]
assert set(travel.exit_sides(loc).values()) == set('WENS')
assert hashlib.md5(Path(world.path_for(63)).read_bytes()).hexdigest() == record['md5']
for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
    neighbour = boundary_world.cell_row(6140 + dx, 1869 + dy)
    expected = neighbour['id'] if neighbour else world.pack(6140 + dx, 1869 + dy)
    assert world.location_at(6140 + dx, 1869 + dy) == expected
'''
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=root / 'server',
                                env=dict(os.environ, LAVA_BOUNDARY_WORLD=str(root / 'data/boundary_world.json')),
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_vityaz_chambers_all_active_9mm_nato_rounds_without_other_changes(self):
        from unittest.mock import patch
        import battle_balance
        changes = dict(battle_balance.equipment_changes())
        self.assertEqual(changes.pop(7071),
                         {'comp_array': [6092, 6104, 6116, 6128, 6140, 6152, 6164]})
        with patch.object(battle_balance, 'equipment_changes', return_value=changes):
            before = items.params_of(7071)
        after = items.params_of(7071)
        self.assertEqual(after['comp_array'], items.params_of(26177)['comp_array'])
        self.assertEqual(after['comp_array'], [6092, 6104, 6116, 6128, 6140, 6152, 6164, 6189])
        self.assertEqual({k: v for k, v in after.items() if k != 'comp_array'},
                         {k: v for k, v in before.items() if k != 'comp_array'})
        self.assertEqual((after['h_damage_min'], after['h_damage_max']),
                         ([63, 37, 0], [143, 73, 0]))
        self.assertTrue(all(not items.ammunition_use_error(t) for t in after['comp_array']))
        # Returned compatibility lists must not mutate the cached overlay.
        after['comp_array'].clear()
        self.assertEqual(len(items.params_of(7071)['comp_array']), 8)

    def test_insar_sleeping_bag_recovers_archive_stats_without_changing_other_bags(self):
        p = items.params_of(1289)
        self.assertEqual((p['min_h_rest'], p['max_h_rest'], p['min_st_rest'], p['max_st_rest'],
                          p['use_count'], p['weight'], p['cost'], p['g_cost'], p['exchang']),
                         (200, 200, 1100, 1140, 10, 1750, 3000, 0, 1))
        self.assertEqual(names.text(items.STRING_ID_OFFSET + 1289), 'Спальник')
        self.assertFalse(items.no_combat(1289))
        self.assertTrue(gold_trade.transferable(1289))
        self.assertTrue(gold_trade.auctionable(1289))
        self.assertFalse(combat.drops_on_death(1289))
        self.assertNotIn('drop_on_death', p)
        for other in (1535, 5341):
            self.assertNotIn(other, items.heal_manual())

    def test_rubezh_has_only_two_complete_variants_and_exact_totals(self):
        expected = {'A': (645, 255, 880, 66, 34, 34, 900000),
                    'P': (745, 280, 1000, 78, 40, 40, 12000000)}
        found = [s for s in sets.SETS.values() if s['name'].startswith('Рубеж')]
        self.assertEqual({s['variant'] for s in found}, {'A', 'P'})
        for s in found:
            self.assertEqual(s['level'], 18)
            self.assertEqual(s['res'], 70)
            types = list(s['members'].values())
            self.assertEqual(len(types), 5)
            self.assertEqual(sets.frame(sets.set_of(types[0]))['res'], 70)
            self.assertEqual(sets.look(types), 70)
            self.assertEqual(sets.look(types[:-1] + [None]), 0)
            other = next(r for r in found if r['variant'] != s['variant'])
            mixed = types[:]
            mixed[0] = next(iter(other['members'].values()))
            self.assertEqual(sets.look(mixed), 0)
            frames = [items.params_of(t) for t in types]
            bonus = sets.bonuses(types)
            total = [sum(p['armor_class'] for p in frames)]
            total += [sum(p['bonus_' + k] for p in frames) + bonus[k]
                      for k in ('hp', 'st', 'od', 'cp', 'ce')]
            total.append(sum(p['cost'] for p in frames))
            self.assertEqual(tuple(total), expected[s['variant']])
            for t, p in zip(types, frames):
                self.assertFalse(items.acquisition_blocked(t))
                self.assertEqual(p['g_cost'], 0)
                self.assertEqual(p['premium'], int(s['variant'] == 'P'))
                self.assertEqual(max(p['need_skills']), 18)
                self.assertFalse(combat.gold_item(t))

    def test_abu_shop_has_complete_rubezh_and_no_deferred_or_placeholder_sets(self):
        a = set(range(11409, 11414)); p = set(range(11419, 11424))
        forbidden = set(range(11429, 11434)) | set(range(11469, 11494))
        forbidden |= set(range(36056, 36061)) | set(range(60005, 60010))
        for npc, loc in ((5161, 467), (1223, 126)):
            stock = items.stock_for(npc, loc)
            self.assertTrue((a | p).issubset(stock))
            self.assertFalse(forbidden.intersection(stock))
            self.assertLessEqual(len(stock), 64)
        self.assertFalse((a | p).intersection(items.stock_for(5161, 105)))

    def test_rubezh_archived_names_price_ladder_and_ap_stock_order(self):
        titles = ['Титановый бронешлем', 'Всесезонная куртка', 'Бронежилет «Мини»',
                  'Старые брюки сапёра', 'Берцы с шипами']
        a, p = list(range(11409, 11414)), list(range(11419, 11424))
        for types, suffix in ((a, ''), (p, ' (P)')):
            self.assertEqual([names.text(items.STRING_ID_OFFSET + t) for t in types],
                             [name + suffix for name in titles])
        self.assertEqual([sum(items.params_of(t)['cost'] for t in sets.SETS[s]['members'].values())
                          for s in (10961, 11002, 11264)], [500000, 700000, 900000])
        self.assertEqual([items.params_of(t)['cost'] for t in a],
                         [225000, 135000, 270000, 180000, 90000])
        self.assertEqual(residence_gear.market_stock(a + p), [t for pair in zip(a, p) for t in pair])
        self.assertEqual(residence_gear.market_stock(a), a)
        self.assertEqual(residence_gear.market_stock(p), p)
        for npc, loc in ((5161, 467), (1223, 126)):
            self.assertEqual([t for t in items.stock_for(npc, loc) if t in a + p],
                             [t for pair in zip(a, p) for t in pair])

    def test_training_range_does_not_invent_gold_rubezh(self):
        from training import catalog, sets as training_sets
        records = [r for r in training_sets.records().values()
                   if r['family'] == 'Bs_M' and r['level'] == 18]
        self.assertEqual({r['variant'] for r in records}, {'A', 'P'})
        self.assertFalse(set(range(11429, 11434)).intersection(catalog.item_catalogue()))
        members = [t for r in training_sets.records().values() if not r.get('simulator')
                   for t in r['members'].values()]
        self.assertEqual(len(members), len(set(members)))
        # This source already had a private set id; release must not move it
        # or leave it simultaneously linked to a guessed Dark Echo P set.
        self.assertEqual(training_sets.for_source(11419)[0], 80022)
        self.assertEqual(training_sets.for_source(11419)[1]['family'], 'Bs_M')

    def test_rubezh_p_requires_residence_and_has_normal_trade_and_service_policies(self):
        ch = progression.Character()
        for p, a in residence_gear.STANDALONE_AFRO.items():
            params = items.params_of(p)
            self.assertIsNotNone(residence_gear.status_error(p, ch))
            self.assertEqual(residence_gear.shop_price(p), params['cost'])
            self.assertTrue(gold_trade.transferable(p))
            self.assertEqual(restore_policy.afro_multiplier(p), .5)
            self.assertEqual(restore_policy.quote(p, params, params['max_break_abs']), ('afro', 0))
            expected = items.params_of(a)['cost'] * repair_policy.multiplier(18) * .65
            self.assertEqual(repair_policy.valuation(p, params), expected)
            self.assertEqual(repair_policy.ordinary_multiplier(p, params), 1.25)

    def test_native_stalls_charge_approved_a_p_g_prices_and_refuse_wrong_currency(self):
        from types import SimpleNamespace as NS
        from test_mortimer_sales import MortimerSales
        import world
        fixture = MortimerSales()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        sess, inv, store = fixture.s, fixture.inv, fixture.store
        sess.loc = world.location(126)
        sess.pos = 0
        sess.live_cell = lambda: 0
        cases = [(t, 1223, price, False) for t, price in zip(range(11409, 11414),
                  (225000, 135000, 270000, 180000, 90000))]
        cases += [(t, 1223, price, False) for t, price in zip(range(11419, 11424),
                   (3000000, 1800000, 3600000, 2400000, 1200000))]
        cases += [(25055, 1216, 91600, False), (25056, 1216, 5249, True),
                  (25057, 1216, 2624500, False)]
        for type_id, trader, price, gold in cases:
            with self.subTest(type_id=type_id):
                sess.room = NS(loc=sess.loc, npc=lambda _id, trader=trader: (0, trader, world.TRADER))
                inv.trade = inventory.TradeSession(1, trader, 126)
                self.assertIsNotNone(inv.current_trade_rates())
                stock = items.stock_for(trader, 126)
                request = dict(obj=format(stock.index(type_id), 'x'), param=1)
                store.set_money(fixture.cid, 100000000, 100000)
                fixture.frames.clear()
                wrong = inventory.UPD_BUY if gold else inventory.UPD_BUY_GOLD
                inv.buy(request, wrong)
                self.assertNotEqual([p['res'] for c, p in fixture.frames if c == 'cmdAck'], [0])
                self.assertEqual(store.money(fixture.cid), (100000000, 100000))
                self.assertEqual(inv.rows(), [])
                fixture.frames.clear()
                inv.buy(request, inventory.UPD_BUY_GOLD if gold else inventory.UPD_BUY)
                self.assertEqual([p['res'] for c, p in fixture.frames if c == 'cmdAck'], [0])
                self.assertEqual(store.money(fixture.cid),
                                 (100000000 - (0 if gold else price), 100000 - (price if gold else 0)))
                self.assertEqual([(r['type_id'], r['count']) for r in inv.rows()], [(type_id, 1)])
                store.delete_item(inv.rows()[0]['uniq'])

    def test_confirmed_weapons_open_but_native_placeholders_and_level19_stay_closed(self):
        for t in (25039, 25040, 25041, 25055, 25056, 25057, 25819, 25820, 25821,
                  6270, 6271, 6272, 6273, 6274, 7071):
            with self.subTest(type=t):
                self.assertFalse(items.acquisition_blocked(t))
        for t in (44061, 44062, 44101, 44102, 39252, 39253, 11429,
                  7068, 7082):
            with self.subTest(type=t):
                self.assertTrue(items.acquisition_blocked(t))
        for t, (_root, name) in items.catalogue().items():
            if name in ('machine_gun_1_lvl_19', 'rifle_1_lvl_19'):
                self.assertTrue(items.acquisition_blocked(t))

    def test_abu_shops_offer_only_the_released_level18_weapon_families(self):
        released = {25039, 25040, 25041, 25055, 25056, 25057, 25819, 25820, 25821,
                    6270, 6271, 7071}
        self.assertTrue({25039, 25040, 25041, 25055, 25056, 25057}.issubset(items.stock_for(1208, 126)))
        import shop_bands
        for npc in set(shop_bands.SELLERS) | set(items.stock_table()):
            for loc in (None, 62, 76, 195, 196, 126, 467):
                for t in items.stock_for(npc, loc):
                    if items.root_of(t) in (items.FIRE_ARM, items.COLD_ARM):
                        if max(items.params_of(t).get('need_skills') or [0]) == 18:
                            self.assertIn(t, released, (npc, loc, t))

    def test_added_level18_recipes_match_playable_bases_and_have_live_blueprints(self):
        import quests
        targets = set(range(40150, 40201)) | set(range(42004, 42028))
        rows = [(qid, rec) for qid, rec in craft.rows().items() if rec.get('mod') in targets]
        self.assertEqual({rec['mod'] for _, rec in rows}, targets)
        stock = set(items.stock_for(751, 127)) | set(items.stock_for(752, 127))
        for qid, rec in rows:
            with self.subTest(qid=qid):
                self.assertFalse(quests.acquisition_blocked(quests.get(qid)))
                self.assertFalse(items.out_of_game(rec['mod']))
                self.assertEqual(craft.mod_of(rec['mod']), (rec['gun'], rec['effect']))
                self.assertIn(rec['blueprint'], stock)
                base = copy.deepcopy(items.params_of(rec['gun']))
                craft._apply(base, rec['effect'])
                actual = items.params_of(rec['mod'])
                for field in ('h_damage_min', 'h_damage_max', 'fire_costs', 'fire_times',
                              'max_range', 'target_size', 'clip_size', 'bonus_attribs',
                              'reload_cost', 'repair_cost', 'comp_array'):
                    self.assertEqual(actual.get(field), base.get(field), field)

    def test_p18_upgrade_coverage_has_one_exact_blueprint_per_effect(self):
        for p in (25041, 25057, 25821):
            recipes = [r for r in craft.rows().values() if r.get('gun') == p]
            self.assertEqual(len({r['effect'] for r in recipes}), 13 if p == 25057 else 12)
            for effect in {r['effect'] for r in recipes}:
                self.assertEqual(len({r['blueprint'] for r in recipes if r['effect'] == effect}), 1)
            for r in recipes:
                self.assertEqual(residence_gear.MODIFICATIONS[r['mod']]['base'], p)
                self.assertFalse(items.acquisition_blocked(r['mod']))
                self.assertFalse(items.upgrade_blueprint_blocked(r['blueprint']))
                self.assertNotEqual(craft.blueprint_line(r['blueprint']), 'G')

    def test_p18_combat_stats_are_midpoints_and_upgrades_apply_to_that_base(self):
        for a_type, p_type, g_type in ((25039, 25041, 25040), (25055, 25057, 25056),
                                      (25819, 25821, 25820)):
            a, p, g = (items.params_of(t) for t in (a_type, p_type, g_type))
            for field in ('h_damage_min', 'h_damage_max', 'st_damage_min', 'st_damage_max',
                          'max_range', 'opt_range', 'end_opt_range', 'target_size'):
                expected = [(lo + hi) // 2 if type(lo) is int and type(hi) is int
                            else (lo + hi) / 2 for lo, hi in zip(a[field], g[field])]
                self.assertEqual(p[field], expected, (p_type, field))
            for mod, record in residence_gear.MODIFICATIONS.items():
                if record['base'] != p_type:
                    continue
                expected = copy.deepcopy(p)
                craft._apply(expected, record['effect'])
                actual = items.params_of(mod)
                for field in ('h_damage_min', 'h_damage_max', 'max_range', 'target_size',
                              'clip_size', 'max_break_abs', 'weight'):
                    self.assertEqual(actual[field], expected[field], (mod, field))
            p['h_damage_min'][0] = -1
            self.assertGreater(items.params_of(p_type)['h_damage_min'][0], 0)

    def test_deferred_weapon_families_cannot_leak_through_mods_loot_or_quests(self):
        released = {25039, 25040, 25041, 25042, 25043, 25044, 25048, 25049,
                    25050, 25051, 25052, 25053, 26149, 26150, 26151,
                    25055, 25056, 25057, 25058, 25059, 25060, 25064, 25065,
                    25066, 25067, 25068, 25069, 25070, 25071, 25072,
                    25819, 25820, 25821, 25822, 25823, 25824, 25825, 25826,
                    25827, 25828, 25829, 25830, 25831, 25832, 25833}
        released.update(range(40150, 40201))
        released.update(range(42004, 42028))
        checked = 0
        for t, (root, name) in items.catalogue().items():
            if root not in (items.FIRE_ARM, items.COLD_ARM) or '_lvl_18' not in name:
                continue
            blocked = t not in released
            self.assertEqual(items.acquisition_blocked(t), blocked, t)
            if blocked:
                self.assertFalse(mobs.droppable(t), t)
                self.assertFalse(mobs.one_of_droppable(t), t)
                self.assertFalse(mobs.quest_droppable(t), t)
            checked += 1
        self.assertGreater(checked, 50)
        for r in quests.table_rows():
            c = r.get('craft', {})
            if not isinstance(c, dict):
                continue
            if c.get('family') in ('upgrade', 'knife', 'assembly') and c.get('level') == 18:
                q = quests.get(r['type'])
                self.assertEqual(quests.acquisition_blocked(q),
                                 any(items.acquisition_blocked(t) for t in q.rew_obj), r['type'])

    def test_released_gold_firearms_repair_uses_the_ordinary_level18_tariff(self):
        checked = set()
        for base in (25040, 25056, 25820):
            variants = {base} | {t for t in items.catalogue()
                                if (craft.mod_of(t) or (None,))[0] == base
                                and not items.acquisition_blocked(t)}
            self.assertEqual(len(variants), 14 if base == 25056 else 13)
            for t in variants:
                with self.subTest(type_id=t):
                    p = items.params_of(t)
                    a = repair_policy.counterparts()[t]
                    # Ordinary A18 nominal 91,600; level factor 1.6,
                    # the same G premium 1.25 as other public levels.
                    self.assertEqual(items.params_of(a)['cost'], 91600)
                    self.assertEqual(p['repair_cost'], 146560)
                    self.assertEqual(p['repair_mod'], 1.25)
                    top = p['max_break_abs']
                    self.assertEqual(inventory.repair_prices(p, top//2, top, .3)[0], 27480)
                    self.assertEqual(inventory.repair_prices(p, 0, top, .3)[0], 54960)
                    self.assertEqual(inventory.repair_prices(p, top//2, top, .15)[0], 13740)
                    self.assertEqual(inventory.repair_prices(p, top//4, top//2, .3)[0], 27480)
                    checked.add(t)
        self.assertEqual(len(checked), 40)

    def test_canonical_residence_refresh_is_idempotent_and_preserves_a_g_recipes(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'data'))
        import build_weaponcraft
        path = Path(build_weaponcraft.OUT)
        doc = json.loads(path.read_text('utf-8'))
        before = copy.deepcopy(doc)
        self.assertEqual(build_weaponcraft.refresh_residence(doc), before)
        self.assertEqual(doc, before)

    def test_kukri_upgrades_and_collectible_vityaz_keep_the_level18_gold_repair_tariff(self):
        for t in (6271, 6272, 6273, 6274, 7071):
            with self.subTest(type_id=t):
                p = items.params_of(t)
                valuation, half = (146560, 27480) if t == 7071 else (78240, 14670)
                self.assertEqual(p['repair_cost'], valuation)
                self.assertEqual(p['repair_mod'], 1.25)
                top = p['max_break_abs']
                self.assertEqual(inventory.repair_prices(p, top//2, top, .3)[0], half)

    def test_17_progresses_to_18_but_natural_xp_cannot_reach_19(self):
        ch = progression.Character()
        for skill in range(progression.SKILLS):
            ch.set_skill(skill, 17)
            ch.gain_xp(skill, 10**9, premium=False)
            self.assertEqual(ch.skill[skill], [18, 0, progression.skill_xp_max(18)])
            ch.gain_xp(skill, 10**9, premium=False)
            self.assertEqual(ch.skill[skill], [18, 0, progression.skill_xp_max(18)])


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(Level18Release)
