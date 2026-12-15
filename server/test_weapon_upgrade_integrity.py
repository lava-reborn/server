"""Obtainable A/G weapons: recipe coverage, actual effects and safe hand-in.

PROTOCOL.md and craft.py require one upgrade per instance, the matching
blueprint and preserved wear. Read runtime shop bands and configured world
sources, then use real handlers and an in-memory Store. No sockets, bots,
waiting for timers or concurrent players; unsupported series are reported
separately rather than invented as new modifications.
"""
import copy
import json
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
os.environ.pop("LAVA_DB_URL", None)
os.environ["LAVA_DB"] = ":memory:"
sys.path.insert(0, str(ROOT / "tools"))
logging.disable(logging.CRITICAL)

import accounts  # noqa: E402
import audit_weapon_upgrades  # noqa: E402
import craft  # noqa: E402
import residence_gear  # noqa: E402
import barter  # noqa: E402
import eden_shop  # noqa: E402
import gold_trade  # noqa: E402
import mail  # noqa: E402
import inventory  # noqa: E402
import items  # noqa: E402
import progression  # noqa: E402
import quests  # noqa: E402
import server  # noqa: E402
import setcraft  # noqa: E402
import upgrader  # noqa: E402
from test_quest_state import contact, session  # noqa: E402
from testkit import run_cases  # noqa: E402

DOC = json.loads((ROOT / "data/questgen_weaponcraft.json").read_text(encoding="utf-8"))
RECIPES = [r for r in DOC["quests"] if r["craft"]["family"] in ("upgrade", "knife")]


class UpgradeCatalogue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.audit = audit_weapon_upgrades.audit()

    def test_every_documented_obtainable_modification_has_a_recipe(self):
        self.assertGreater(self.audit["base_weapons"], 100)
        self.assertEqual(self.audit["missing_effects"], [])

    def test_stat_corrections_are_cached_without_sharing_mutable_values(self):
        craft._stat_fields.cache_clear()
        with patch.object(craft, '_apply', wraps=craft._apply) as apply:
            first, second = {}, {}
            craft.lay_stat_corrections(25142, first)
            first['target_size'][0] = 99
            craft.lay_stat_corrections(25142, second)
            self.assertEqual(second['target_size'][0], 0.82)
            self.assertEqual(apply.call_count, 1)

    def test_every_recipe_has_reachable_masters_and_blueprint_sources(self):
        self.assertEqual(self.audit["unavailable_pairs"], [])
        self.assertEqual(self.audit["missing_blueprint_sources"], [])
        for bp in self.audit["obtainable_blueprints"]:
            params = items.params_of(bp)
            self.assertGreater(params.get("cost", 0) + params.get("g_cost", 0), 0, bp)

    def test_closed_recipes_are_reported_and_source_check_still_detects_missing_items(self):
        expected = {r['type'] for r in RECIPES
                    if quests.acquisition_blocked(quests.get(r['type']))}
        self.assertTrue(expected)
        self.assertEqual(set(self.audit['closed_recipe_types']), expected)
        # Reopening recipes without restoring their sources must fail the audit.
        with patch.object(quests, 'acquisition_blocked', return_value=False):
            reopened = audit_weapon_upgrades.audit()
        self.assertEqual(reopened['closed_recipe_types'], [])
        self.assertEqual(reopened['missing_blueprint_sources'],
                         [2468, 2469, 6635, 6636, 6637, 37645, 37646, 37679, 37680])
        # Availability does not skip structural or effect checks on closed recipes.
        self.assertEqual(reopened['recipes'], self.audit['recipes'])
        for field in ('recipe_structure_errors', 'effect_errors', 'unavailable_pairs'):
            self.assertEqual(reopened[field], self.audit[field])

    def test_inputs_and_output_match_the_recipe(self):
        self.assertEqual(self.audit["recipe_structure_errors"], [])
        outputs = {r["craft"]["mod"] for r in RECIPES}
        self.assertFalse(outputs & {r["craft"]["gun"] for r in RECIPES})
        families = json.loads((ROOT / "data/firearm_families.json").read_text(encoding="utf-8"))["lines"]
        by_name = {name: t for t, (_root, name) in items.catalogue().items()}
        expected = {(entry["members"].get(line), mod): key.split(":", 1)[1]
                    for entry in families.values() for line in ("A", "G", "Q")
                    for key, mod in entry["members"].items() if key.startswith(line + ":")}
        expected.update({(r['base'], t): r['effect']
                         for t, r in residence_gear.MODIFICATIONS.items()})
        personal = {public: own for own, public in residence_gear.PERSONAL_REWARDS.items()}
        expected.update({(personal[r['base']], personal[t]): r['effect']
                         for t, r in residence_gear.MODIFICATIONS.items()
                         if t in personal and r['base'] in personal})
        for row in RECIPES:
            c = row["craft"]
            self.assertIsNotNone(quests.get(row["type"]))
            self.assertFalse(items.out_of_game(c["gun"]))
            self.assertFalse(items.out_of_game(c["mod"]))
            self.assertFalse(items.out_of_game(c["blueprint"]))
            if c["family"] == "upgrade":
                self.assertEqual(expected[c["gun"], c["mod"]], c["effect"])
                bp = items.catalogue()[c["blueprint"]][1]
                # Services share the original blueprint where no separate
                # gold type exists; require G only when it exists.
                gold = bp if "_gold" in bp else bp.replace("_lvl", "_gold_lvl")
                if c["line"] == "G" and gold in by_name:
                    self.assertIn("_gold", bp, row["type"])
                elif c["line"] == "A":
                    self.assertNotIn("_gold", bp, row["type"])

    def test_declared_effect_improves_every_active_fire_mode(self):
        self.assertEqual(self.audit["effect_errors"], [])
        for row in RECIPES:
            c = row["craft"]
            if c["family"] != "upgrade":
                continue
            a, b = (items.params_of(c[k]) for k in ("gun", "mod"))
            self.assertEqual(a["weapon_type"], b["weapon_type"], row["type"])
            self.assertCountEqual(a["comp_array"], b["comp_array"], row["type"])
            self.assertEqual(a["fire_mods"], b["fire_mods"], row["type"])
            for i, enabled in enumerate(b["fire_mods"]):
                if enabled:
                    for low, high in (("h_damage_min", "h_damage_max"),
                                      ("st_damage_min", "st_damage_max")):
                        self.assertLessEqual(b[low][i], b[high][i], (row["type"], i))
                        self.assertGreaterEqual(b[low][i], a[low][i], (row["type"], i, low))
                        self.assertGreaterEqual(b[high][i], a[high][i], (row["type"], i, high))

    def test_corrected_values_and_documented_aug_weight(self):
        self.assertEqual(items.params_of(25142)["target_size"], [0.82, 0.945, 1.76])
        self.assertEqual(items.params_of(25736)["h_damage_max"], [244, 0, 323])
        self.assertEqual(items.params_of(25052)["h_damage_max"],
                         items.params_of(25040)["h_damage_max"])
        for t in (25015, 25016):
            # Both original wiki columns document a heavier durable AUG.
            # This is a separate balance choice, not a missing effect.
            self.assertEqual(items.params_of(t)["weight"], 5500)
            self.assertEqual(items.params_of(t)["max_break_abs"], 5500)

    def test_corrections_only_change_declared_fields(self):
        doc = json.loads((ROOT / "data/weaponcraft_corrections.json").read_text(encoding="utf-8"))
        for key, correction in doc["items"].items():
            t = int(key)
            with patch.object(craft, "lay_stat_corrections"):
                before = items.params_of(t)
            after = items.params_of(t)
            allowed = (set(correction.get("from_effect", ()))
                       | set(correction.get("from_base", ()))
                       | set(correction.get("values", {})))
            changed = {field for field in before.keys() | after.keys()
                       if before.get(field) != after.get(field)}
            self.assertTrue(changed <= allowed, (t, changed - allowed))

    def test_unmodified_series_are_explicitly_accounted_for(self):
        for row in self.audit["uncovered_base_weapons"]:
            name = row["internal"]
            self.assertTrue(name.startswith(("lamantin_", "gift_"))
                            or row['type'] in residence_gear.COUNTERPARTS
                            or row['type'] in residence_gear.PERSONAL_REWARDS
                            or (name.startswith("knife_lvl") and name.endswith("_A"))
                            or row["type"] in (items.PROTOTYPE, 25423, 2943, 3552, 3941, *range(3728, 3734),
                                               *items.GOLD_VALENTINES, *items.PERSONAL_EMITTERS), row)
            modifications = {t for t, (_root, n) in items.catalogue().items()
                             if n.startswith(name + "_mod_")}
            native_only = {
                25423: {38646}, 1569: {3485},
            }
            if row['type'] in residence_gear.COUNTERPARTS or row['type'] in residence_gear.PERSONAL_REWARDS:
                self.assertTrue(all(items.out_of_game(t) for t in modifications), row)
            else:
                self.assertEqual(modifications, native_only.get(row["type"], set()))
            if row["type"] == 1569:
                # The native emitter range-mod asset is an unused placeholder,
                # not a released blueprint. Its presence grants no source.
                for type_id in modifications:
                    self.assertNotIn(str(type_id), self.audit["sources"])
                    self.assertFalse(any(r['craft']['mod'] == type_id for r in RECIPES))
            else:
                self.assertTrue(all(items.out_of_game(t) for t in modifications))

    def test_all_live_festival_rewards_have_working_masters_and_prints(self):
        rewards = {quests.get(i).rew_obj[0] for i in range(224, 230)}
        self.assertEqual(rewards, {25666, 26087, 25556, 25145, 25851, 25335})
        archive = {25666: {25667, 25668, *range(43546, 43556)}, 26087: {26088, 26089, 26090},
                   25556: {25557, 25558, 25559, 25560}, 25145: {25146, 25147, 25148},
                   25851: {25852, 25853, 25854, 25855},
                   25335: {26173, 26174, 26175, 26176, 41005}}
        shop = set(items.stock_for(5770, 447))
        for master in (5771, 7548):
            rows = craft.recipes_of(master)
            self.assertEqual({gun for _, gun, _, _ in rows}, rewards)
            self.assertEqual({bp for _, _, _, bp in rows}, shop)
            for gun in rewards:
                available = [(mod, bp) for _, g, mod, bp in rows if g == gun]
                effects = {craft.mod_of(mod)[1] for mod, _ in available}
                self.assertEqual({mod for mod, _ in available}, archive[gun])
                self.assertEqual(len(effects), len(available))
                for mod, bp in available:
                    self.assertIn(bp, shop)
                    self.assertGreater(items.params_of(bp)['cost'], 0)
                    self.assertEqual(items.npc_buyback_forbidden(gun), items.npc_buyback_forbidden(mod))
                    if mod in craft.festival_upgrades():
                        base = items.params_of(gun)
                        expected = copy.deepcopy(base)
                        craft._apply(expected, craft.mod_of(mod)[1])
                        if mod in (26174, 25559):
                            expected['clip_size'] = 100
                        if mod == 25148:
                            expected['max_range'][0], expected['target_size'][0] = 35, .77
                        elif mod == 26175:
                            expected.update(max_range=[30, 27, 15], target_size=[.81, .891, 2.235])
                        actual = items.params_of(mod)
                        for field in ('h_damage_min', 'h_damage_max', 'fire_costs', 'fire_times',
                                      'target_size', 'max_range', 'end_opt_range', 'clip_size',
                                      'max_break_abs', 'bonus_attribs', 'reload_cost', 'comp_array'):
                            self.assertEqual(actual.get(field), expected.get(field), (mod, field))

    def test_lewis_keeps_both_documented_native_services(self):
        rows = [r for r in RECIPES if r['craft']['mod'] in (25146, 25147)]
        self.assertEqual([(r['craft']['mod'], r['craft']['blueprint'], r['craft']['effect'])
                          for r in rows], [(25146, 867, 'shotspeed'), (25147, 882, 'weight')])
        for row in rows:
            c = row['craft']
            self.assertEqual((row['give'], row['take'], c['line'], c['level']),
                             ([345, 5771, 7548], [345, 5771, 7548], 'Q', 16))
            self.assertEqual((row['level'], row['max_level']), (13, 20))
            self.assertEqual(c['key'], 'upgrade:dongola:completion-25145-' + c['effect'])
            self.assertIn(c['mod'], items.wiki())
            self.assertIn(c['blueprint'], self.audit['obtainable_blueprints'])
            self.assertFalse(row.get('cost_afro', 0) or row.get('cost_gold', 0))
        a, speed, weight = (items.params_of(t) for t in (25145, 25146, 25147))
        self.assertEqual((a['max_break_abs'], speed['max_break_abs'], weight['max_break_abs']),
                         (3000, 3000, 3000))
        self.assertEqual((a['fire_costs'], speed['fire_costs']), ([40, 0, 0], [32, 0, 0]))
        self.assertEqual((a['weight'], weight['weight']), (11800, 8850))

    def test_lewis_upgrades_keep_joe_no_npc_buyback_and_player_transfer_policy(self):
        for kind in (25145, 25146, 25147):
            with self.subTest(type_id=kind):
                self.assertIn(kind, items.NO_NPC_BUYBACK)
                params = items.params_of(kind)
                self.assertEqual((params['cost'], params['g_cost'], params['max_break_abs'],
                                  params['sell_mod'], params['exchang']), (0, 6500, 3000, 0, 1))
                self.assertEqual(gold_trade.afro_sale_unit(kind, params), 0)
                for share in (gold_trade.NPC_SALE_SHARE, gold_trade.BASE_SALE_SHARE):
                    self.assertEqual(gold_trade.sale_unit(kind, params, share), 0)
                self.assertEqual(eden_shop.unit_price(kind)[0], 0)
                self.assertTrue(barter.tradable(kind))
                self.assertTrue(mail.postable(kind))
                self.assertTrue(gold_trade.auctionable(kind))

    def test_restored_quest_weapons_do_not_open_blueprints_or_specializations(self):
        uncovered = {r['type'] for r in self.audit['uncovered_base_weapons']}
        self.assertIn(items.PROTOTYPE, uncovered)
        self.assertTrue(any(r['craft']['gun'] == 25423 for r in RECIPES))
        for type_id in (items.PROTOTYPE, *items.PERSONAL_EMITTERS):
            self.assertFalse(any(r['craft']['gun'] == type_id for r in RECIPES))
        params = items.params_of(items.PROTOTYPE)
        self.assertEqual((params['need_skills_m'], params['need_skills']), (2, [13]))
        self.assertEqual((params['need_specs_m'], params['need_specs']), (0, []))
        self.assertTrue(items.premium(25423))
        self.assertFalse(items.out_of_game(25423))
        self.assertTrue(items.out_of_game(38646))  # Native P Uzi modification stays closed.

    def test_restored_valentines_are_attribute_items_not_missing_weapon_recipes(self):
        self.assertEqual(items.GOLD_VALENTINES, (1069, 1070, 1071, 1072))
        uncovered = {r['type'] for r in self.audit['uncovered_base_weapons']}
        self.assertTrue(set(items.GOLD_VALENTINES) <= uncovered)
        for t, mask, bonus in ((1069, 1, 3), (1070, 2, 3),
                               (1071, 8, 3), (1072, 16, 4)):
            p = items.params_of(t)
            self.assertEqual(items.root_of(t), items.COLD_ARM, t)
            self.assertEqual([p[k] for k in ('h_damage_min', 'h_damage_max',
                                           'st_damage_min', 'st_damage_max')],
                             [1, 1, 1, 1], t)
            self.assertEqual((p['bonus_attribs_m'], p['bonus_attribs']),
                             (mask, [bonus]), t)


class UpgradeOperations(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(":memory:")
        previous = server.STORE
        server.STORE = self.store
        self.addCleanup(setattr, server, "STORE", previous)
        self.addCleanup(self.store.close)
        account, _ = self.store.register("upgrade-unit", "local-password")
        self.cid, _ = self.store.create_character(account, "upgrade-unit", 0, "1")
        self.s = session(self.store, char_id=self.cid)
        self.s.char = progression.Character.load(self.store, self.cid)
        for skill in self.s.char.skill:
            skill[0] = 20
        self.s.char.recalc()
        self.s.char.save(self.store)
        self.s.active = self.store.character(self.cid)
        self.s.transport = None
        self.s.closed = False
        self.s.room = None
        self.s.loc = NS(id=49, spawns=[])
        self.s.fee_shown, self.s.skill_shown = {}, {}
        self.frames = []
        self.s.send = lambda command, **params: self.frames.append((command, params))

    def give(self, t, **changes):
        fields = inventory.new_fields(t)
        root = fields.pop("root")
        fields.update(slot=inventory.BAG, **changes)
        return self.store.create_item(self.cid, t, root, **fields)

    def acks(self):
        return [p["res"] for n, p in self.frames if n == "cmdAck"]

    def take(self, row):
        contact(self.s, row["give"][0])
        self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(row["give"][0]).index(row["type"])))
        self.assertEqual(self.acks(), [0], row["type"])
        qid = self.store.quests(self.cid)[0]["q_id"]
        self.frames.clear()
        contact(self.s, row["take"][0])
        return qid

    def test_all_recipes_use_real_hand_in_and_preserve_wear(self):
        self.assertEqual(len(RECIPES), 922)
        for recipe in RECIPES:
            with self.subTest(quest=recipe["type"]):
                c = recipe["craft"]
                for table in ("items", "char_quests", "char_quests_done"):
                    self.store.db.execute("DELETE FROM " + table + " WHERE char_id=?", (self.cid,))
                self.store.db.commit()
                self.s.fee_shown.clear()
                self.s.skill_shown.clear()
                self.frames.clear()
                level = min(20, recipe.get("max_level", 20))
                for skill in self.s.char.skill:
                    skill[0] = level
                self.s.char.recalc()
                self.s.char.save(self.store)
                if quests.acquisition_blocked(quests.get(recipe["type"])):
                    # The recipe stays in the historical/generated catalogue,
                    # but a real player cannot take it while 18-20 are closed.
                    contact(self.s, recipe["give"][0])
                    self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(recipe["give"][0]).index(recipe["type"])))
                    self.assertEqual(self.acks(), [server.RES_NOT_AVAILABLE])
                    self.assertEqual(self.store.items_of(self.cid), [])
                    self.assertEqual(self.store.quests(self.cid), [])
                    continue
                top = items.params_of(c["gun"])["max_break_abs"]
                gun = self.give(c["gun"], brk=top // 3, max_break_cur=top * 3 // 4)
                old = craft.wear_of(gun)
                qid = self.take(recipe)
                self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                self.assertNotEqual(self.acks(), [0], "no blueprint must be refused")
                self.assertIsNotNone(self.store.item(gun["uniq"]))
                self.give(c["blueprint"])
                self.frames.clear()
                self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                self.assertEqual(self.acks(), [0])
                got = self.store.items_of(self.cid)
                self.assertEqual([r["type_id"] for r in got], [c["mod"]])
                self.assertIsNone(self.store.quest(qid))
                expected = setcraft.worn_as(old, items.params_of(c["mod"])["max_break_abs"])
                self.assertEqual((got[0]["brk"], got[0]["max_break_cur"]), expected)
                self.frames.clear()
                self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                self.assertEqual(self.acks(), [server.RES_NO_SUCH])
                self.assertEqual(len(self.store.items_of(self.cid)), 1)

    def test_lewis_upgrades_preserve_wear_and_return_loaded_rounds_once(self):
        rows = [r for r in RECIPES if r['craft']['gun'] == 25145]
        self.assertEqual(len(rows), 3)
        ammo = items.params_of(25145)['comp_array'][0]
        for recipe in rows:
            for count in (0, 7):
                with self.subTest(mod=recipe['craft']['mod'], rounds=count):
                    for table in ('items', 'char_quests', 'char_quests_done'):
                        self.store.db.execute('DELETE FROM ' + table + ' WHERE char_id=?', (self.cid,))
                    self.store.db.commit()
                    self.frames.clear()
                    gun = self.give(25145, brk=917, max_break_cur=2400,
                                    ammo_type=ammo, ammo_count=count)
                    blueprint = self.give(recipe['craft']['blueprint'])
                    qid = self.take(recipe)
                    self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                    self.assertEqual(self.acks(), [0])
                    expected = {recipe['craft']['mod']: 1}
                    if count:
                        expected[ammo] = count
                    self.assertEqual(self.s.inv.bag_pieces(), expected)
                    self.assertIsNone(self.store.item(gun['uniq']))
                    self.assertIsNone(self.store.item(blueprint['uniq']))
                    result = next(r for r in self.store.items_of(self.cid)
                                  if r['type_id'] == recipe['craft']['mod'])
                    saved = self.store.item(result['uniq'])
                    self.assertEqual((saved['brk'], saved['max_break_cur'], saved['ammo_count']),
                                     (1834, 4800, 0) if recipe['craft']['effect'] == 'attrition_x2' else (917, 2400, 0))
                    self.frames.clear()
                    self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
                    self.assertEqual(self.acks(), [server.RES_NO_SUCH])
                    self.assertEqual(self.s.inv.bag_pieces(), expected)

    def test_both_festival_windows_consume_one_print_and_return_ammo_once(self):
        for master, location in ((5771, 447), (7548, 62)):
            self.s.loc.id = location
            for recipe in craft.recipes_of(master):
                _, gun, mod, bp = recipe
                with self.subTest(master=master, gun=gun, mod=mod):
                    self.store.db.execute("DELETE FROM items WHERE char_id=?", (self.cid,))
                    self.store.db.commit()
                    self.frames.clear()
                    window = self.window(master, recipe)
                    ammo = items.params_of(gun)['comp_array'][0]
                    self.store.update_item(self.gun['uniq'], ammo_type=ammo, ammo_count=1)
                    window.ss_upd(self.params)
                    self.assertEqual(self.acks(), [0])
                    self.assertEqual(self.s.inv.bag_pieces(), {mod: 1, ammo: 1})
                    self.frames.clear()
                    window.ss_upd(self.params)
                    self.assertNotEqual(self.acks(), [0])
                    self.assertEqual(self.s.inv.bag_pieces(), {mod: 1, ammo: 1})

    def window(self, master=5771, recipe=None):
        q, gun, mod, bp = recipe or craft.recipes_of(master)[0]
        self.gun = self.give(gun)
        self.bp = self.give(bp)
        self.room = NS(npcs={1: NS(type_id=master)})
        self.s.room = self.room
        self.s.npc_session = upgrader.SESSION_UPGRADE
        window = upgrader.Window(self.s)
        window.open_, window.npc_type, window.room = True, master, self.room
        self.params = dict(s_status=1, obj=inventory.oid_of(self.gun), param=mod)
        self.mod = mod
        return window

    def test_gold_recipe_refuses_afro_weapon_and_wrong_blueprint(self):
        gold = next(r for r in RECIPES if r["craft"]["gun"] == 25984
                    and r["craft"].get("effect") == "damage_clipsize")
        afro = next(r for r in RECIPES if r["craft"]["gun"] == 25983
                    and r["craft"].get("effect") == "damage_clipsize")
        g, a = gold["craft"], afro["craft"]
        self.assertNotEqual(g["blueprint"], a["blueprint"])
        # A/G double blueprints keep their weapon line; a different weapon
        # or a blueprint of another tier is refused as well.
        wrong_tier = next(t for t, (_root, name) in items.catalogue().items()
                          if name == "bpg_damage_25_afro_lvl17")
        for gun, bp in ((a["gun"], g["blueprint"]), (g["gun"], wrong_tier)):
            for table in ("items", "char_quests"):
                self.store.db.execute("DELETE FROM " + table + " WHERE char_id=?", (self.cid,))
            self.store.db.commit()
            self.frames.clear()
            original = [self.give(gun)["uniq"], self.give(bp)["uniq"]]
            qid = self.take(gold)
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertEqual(len(self.acks()), 1)
            self.assertNotEqual(self.acks(), [0])
            self.assertEqual(sorted(r["uniq"] for r in self.store.items_of(self.cid)),
                             sorted(original))
            self.assertIsNotNone(self.store.quest(qid))

    def test_window_rolls_back_a_failed_reward_and_discards_success(self):
        window = self.window()
        ammo = items.params_of(self.gun["type_id"])["comp_array"][0]
        self.store.update_item(self.gun["uniq"], ammo_type=ammo, ammo_count=3)
        with patch.object(self.s.inv, "give_pieces", side_effect=RuntimeError("reward failed")):
            window.ss_upd(self.params)
        self.assertIsNotNone(self.store.item(self.gun["uniq"]))
        self.assertIsNotNone(self.store.item(self.bp["uniq"]))
        self.assertEqual(self.store.item(self.gun["uniq"])["ammo_count"], 3)
        self.assertNotIn(ammo, self.s.inv.bag_pieces())
        self.assertEqual(self.acks(), [1])
        self.assertFalse(any(n.startswith("ss_") for n, _p in self.frames))

    def test_window_rollback_keeps_reload_and_success_leaves_no_stale_notification(self):
        window = self.window()
        uniq = self.gun["uniq"]
        timer = Mock()
        self.s.combat = NS(ap=100, reloading=timer)
        ammo = self.give(items.params_of(self.gun["type_id"])["comp_array"][0], count=3)
        plan = dict(uniq=uniq, type_id=self.gun["type_id"], slot=self.gun["slot"],
                    ammo_count=self.gun["ammo_count"], ammo_type=self.gun["ammo_type"],
                    stack=ammo["uniq"], stack_type=ammo["type_id"], stack_slot=ammo["slot"], cost=0)
        self.s.combat.reload_plan = plan
        with patch.object(self.s.inv, "give_pieces", side_effect=RuntimeError("reward failed")):
            window.ss_upd(self.params)
        timer.cancel.assert_not_called()
        self.assertIs(self.s.combat.reloading, timer)
        self.frames.clear()
        self.s.inv.reloaded(uniq)
        self.assertIsNone(self.s.combat.reload_plan)
        self.assertTrue(any(n == "ss_di_firearm" for n, _p in self.frames))
        self.frames.clear()
        self.s.combat.reload_plan = dict(plan, loaded=False)
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [0])
        self.assertIsNone(self.store.item(uniq))
        self.frames.clear()
        self.s.inv.reloaded(uniq)
        self.assertIsNone(self.s.combat.reload_plan)
        self.assertEqual(self.frames, [])

    def test_window_rejects_wrong_output_and_replay_without_consumption(self):
        window = self.window()
        window.ss_upd(dict(self.params, param=25562))
        self.assertEqual(self.acks(), [inventory.RES_NOT_FOUND])
        self.assertIsNotNone(self.store.item(self.gun["uniq"]))
        self.assertIsNotNone(self.store.item(self.bp["uniq"]))
        self.frames.clear()
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [0])
        self.assertEqual(self.s.inv.bag_pieces(), {self.mod: 1})
        self.frames.clear()
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [inventory.RES_NOT_FOUND])
        self.assertEqual(self.s.inv.bag_pieces(), {self.mod: 1})

    def test_window_returns_loaded_rounds_once(self):
        window = self.window()
        ammo = items.params_of(self.gun["type_id"])["comp_array"][0]
        self.store.update_item(self.gun["uniq"], ammo_type=ammo, ammo_count=3)
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [0])
        self.assertEqual(self.s.inv.bag_pieces(), {self.mod: 1, ammo: 3})
        self.frames.clear()
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [inventory.RES_NOT_FOUND])
        self.assertEqual(self.s.inv.bag_pieces(), {self.mod: 1, ammo: 3})

    def test_window_cannot_upgrade_locked_or_banked_items(self):
        window = self.window()
        self.s.inv.locked.add(self.gun["uniq"])
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [inventory.RES_NOT_FOUND])
        self.s.inv.locked.clear()
        self.store.update_item(self.gun["uniq"], slot=inventory.BANK)
        self.frames.clear()
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [inventory.RES_NOT_FOUND])
        self.assertIsNotNone(self.store.item(self.bp["uniq"]))

    def test_window_refuses_after_leaving_master_and_above_level_cap(self):
        window = self.window()
        window.left()
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [inventory.RES_NOT_FOUND])
        window.npc_type, window.room = 5771, self.room
        for skill in self.s.char.skill:
            skill[0] = 21
        self.frames.clear()
        window.ss_upd(self.params)
        self.assertEqual(self.acks(), [inventory.RES_REFUSED])
        self.assertIsNotNone(self.store.item(self.gun["uniq"]))
        self.assertIsNotNone(self.store.item(self.bp["uniq"]))


if __name__ == "__main__":
    try:
        run_cases(UpgradeCatalogue, UpgradeOperations)
    finally:
        server.STORE.close()
