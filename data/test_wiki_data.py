"""Sanity of the wiki-derived item data (run from WSL: python3 data/test_wiki_data.py).

Checks that every type_id the wiki data names exists in the client's
objects.xml, that the fields the client divides by are never zero, that
every firearm has at least one fire mode, and pins the coverage reached so
a regression in the linker or the parser shows up as a failing number.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from wiki_common import HERE, FIRE_ARM, WEAR, HEAL, AMMO, COLD_ARM, load_objects, load_json

# Reached on the 2026-09-16 mirror; lower only with a reason.
MIN_LINKED_PAGES = 900
MIN_LINKED_TYPES = 1100
MIN_SI_ITEMS = 1100
MIN_GROUP = {"Огнестрел": 30, "Холодное": 80, "Броня/одежда": 90, "Боеприпасы": 25,
             "Лечилки/бафы": 80, "Чертежи": 180, "Лут": 400}
MIN_FIREARM_RESOLVED = 10
MIN_BLUEPRINTS = 198


class Data(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.objects = load_objects()
        cls.links = load_json(os.path.join(HERE, "wiki_links.json"))
        cls.si = load_json(os.path.join(HERE, "items_wiki.json"))["items"]
        cls.fam = load_json(os.path.join(HERE, "firearm_families.json"))
        cls.mods = load_json(os.path.join(HERE, "mods_wiki.json"))

    def test_type_ids_exist(self):
        unknown = [k for k in self.si if int(k) not in self.objects]
        self.assertEqual(unknown, [])
        for title, rec in self.links["pages"].items():
            for l in rec["links"]:
                self.assertTrue(0 < l["confidence"] <= 1, title)
                for t in l["type_ids"]:
                    self.assertIn(t, self.objects, "%s -> %s" % (title, t))
        for name, fam in self.fam["lines"].items():
            for t in fam["members"].values():
                self.assertIn(t, self.objects, name)

    def test_divisors_and_modes(self):
        for k, si in self.si.items():
            root = self.objects[int(k)][0]
            if root == FIRE_ARM:
                self.assertTrue(any(si["fire_mods"]), k)
                for i in range(3):
                    if si["fire_mods"][i]:
                        self.assertGreater(si["max_range"][i], 0, k)
                        self.assertGreater(si["target_size"][i], 0, k)
                    for key in ("h_damage_min", "h_damage_max", "st_damage_min",
                                "st_damage_max", "fire_costs", "fire_times",
                                "opt_range", "end_opt_range", "piercing"):
                        self.assertEqual(len(si[key]), 3, k)
                self.assertGreater(si.get("clip_size", 1), 0, k)
            elif root == COLD_ARM:
                self.assertGreater(si["max_range"], 0, k)
            elif root == AMMO and "acc_mod" in si:
                # acc_mod 0 is legal: the wiki's "Точность +100%" (ПАБ-9 СБ).
                for key in ("range_mod", "acc_mod", "dam_mod", "st_mod", "piercing"):
                    self.assertGreaterEqual(si[key], 0, k)
                self.assertGreater(si["range_mod"], 0, k)
            elif root == WEAR:
                self.assertIn("armor_class", si, k)
            self.assertGreaterEqual(si.get("weight", 1), 0, k)
            self.assertNotEqual(si.get("sell_num", 1), 0, k)
            self.assertNotEqual(si.get("max_count", 1), 0, k)

    def test_variant_matches_name(self):
        """A _pm/_gold copy must have been read off the (P)/(G) column."""
        for k, si in self.si.items():
            name = self.objects[int(k)][1]
            provenance = si["_wiki"]
            if int(k) in (1547, 1572):
                # Native emitter identities were restored from single-item
                # articles, not an A/P/G table column. No other omission is legal.
                self.assertEqual(provenance["method"], "native_identity_manual")
                self.assertEqual(provenance["variant"], "A")
                self.assertEqual(provenance["page"], {
                    1547: "Излучатель (нож)", 1572: "Излучатель (Лекалка)"}[int(k)])
                self.assertNotIn("column", provenance)
                continue
            col = provenance["column"]
            if name.endswith(("_pm", "_P")) and "(P)" in col.replace("Р", "P"):
                self.assertEqual(si.get("premium"), 1, name)
            if name.endswith(("_gold", "_G", "_Gold")) and "(A)" in col.replace("А", "A"):
                self.fail("%s read off %s" % (name, col))

    def test_coverage(self):
        cov = self.links["_meta"]["coverage"]
        linked = sum(1 for r in self.links["pages"].values() if r["confidence"] >= 0.5)
        self.assertGreaterEqual(linked, MIN_LINKED_PAGES)
        self.assertGreaterEqual(len(self.links["by_type"]), MIN_LINKED_TYPES)
        self.assertGreaterEqual(len(self.si), MIN_SI_ITEMS)
        for group, n in MIN_GROUP.items():
            self.assertGreaterEqual(cov[group]["linked"], n, group)

    def test_firearm_families(self):
        meta = self.fam["_meta"]
        self.assertGreaterEqual(meta["resolved"], MIN_FIREARM_RESOLVED)
        self.assertEqual(meta["mod_suffix"]["IX"], "clipsize")
        for key, a in self.fam["articles"].items():
            self.assertLessEqual(len(a["candidates"]), 4, key)
            if a["resolved"]:
                self.assertIn(a["resolved"], a["candidates"], key)
                self.assertIn(a["resolved"], self.fam["lines"], key)
                self.assertGreaterEqual(a["confidence"], 0.6, key)
            else:
                self.assertLess(a["confidence"], 0.6, key)

    def test_heal_relinks(self):
        """Food and kits link by MANUAL, never by the icons uploaded under
        another type's name (wiki_links.WRONG_ICONS)."""
        by_name = {n: t for t, (r, n) in self.objects.items()}
        pages = self.links["pages"]
        want = {"Корень Маниока": "Med_Pacific_Heal_0_3_A",
                "Корни Маниока": "Med_Pacific_Heal_0_3_Ax10",
                "Вяленое Мясо": "Med_Pacific_Heal_12_15_A",
                "Аптечка «Мини»": "Med_Battle_HR_0_3_P",
                "Аптечка «Стандарт»": "Med_Battle_HR_12_15_P",
                "Аптечка «Эгоист»": "Med_Pacific_HR_0_3_G",
                "Аптечка «Спасатель»": "Med_Pacific_HR_20_G"}
        for title, name in want.items():
            ids = [t for l in pages[title]["links"] for t in l["type_ids"]]
            self.assertEqual(ids, [by_name[name]], title)
        self.assertEqual(self.links["by_type"][str(by_name["Med_Pacific_Heal_0_3_A"])],
                         ["Корень Маниока"])
        self.assertNotIn(str(by_name["Med_Battle_HR_4_7_P"]), self.links["by_type"])
        mini = self.si[str(by_name["Med_Battle_HR_0_3_P"])]
        self.assertEqual((mini["heal_cost"], mini["use_count"], mini["premium"], mini["g_cost"]),
                         (7, 5, 1, 1))
        egoist = self.si[str(by_name["Med_Pacific_HR_0_3_G"])]
        self.assertEqual((egoist["heal_cost"], egoist["use_count"], egoist["premium"],
                          egoist["g_cost"]), (0, 20, 0, 1))
        # "Медецина 6" on the Стандарт page is read as Медицина (bit 2).
        std = self.si[str(by_name["Med_Battle_HR_12_15_P"])]
        self.assertEqual((std["need_skills_m"], std["need_skills"]), (4, [6]))

    def test_mods(self):
        bp = self.mods["blueprints"]
        self.assertGreaterEqual(len(bp), MIN_BLUEPRINTS)
        self.assertEqual(bp["Урон (10у)"]["effects"].get("damage_pct"), 10)
        self.assertEqual(bp["Вес (10у)"]["effects"].get("weight_pct"), -25)
        self.assertEqual(bp["Зашифрованный чертеж (10у)"]["type_ids"],
                         [t for t, (r, n) in self.objects.items() if n == "codified_bp_10"])
        self.assertEqual(self.mods["mod_table"]["IX"]["suffix"], "clipsize")
        self.assertEqual(self.mods["mod_table"]["XII"]["suffix"], "damage")
        for title, rec in self.mods["mod_pages"].items():
            for t in rec["type_ids"]:
                self.assertIn(t, self.objects, title)

    def test_emitter_grouped_numbers_survive_extraction(self):
        """The emitter's published price/durability must not become defaults."""
        import copy
        import wiki_extract as extract

        title = "Излучатель (Дробовик)"
        raw = load_json(os.path.join(HERE, "wiki/pages.json"))[title]
        tables = [extract.typed_table(t) for t in extract.parse_tables(raw["wikitext"])]
        extract.repair_cells(title, tables)
        profile, _ = extract.build_si(FIRE_ARM, tables, {}, {},
                                      extract.pick_column(tables, "A"), "A", "shotgun")
        self.assertEqual((profile["cost"], profile["max_break_abs"]), (12000, 10000))
        self.assertEqual(self.objects[1570], (FIRE_ARM, "ufo_gun_1"))
        stored = copy.deepcopy(self.si["1570"])
        self.assertEqual((stored.pop("cost"), stored.pop("max_break_abs")), (12000, 10000))
        for field in ("h_damage_min", "h_damage_max", "fire_mods", "fire_costs",
                      "clip_size", "weight", "exchang"):
            self.assertEqual(stored[field], profile[field], field)
        # The agreed live range is 9 m; retain the archive's spread per metre
        # instead of requiring its larger range-dependent target_size values.
        self.assertEqual(profile["target_size"], [0.7, 1.0, 1.1])
        self.assertEqual(stored["max_range"], [9, 9, 9])
        for original_size, original_range, size, distance in zip(
                profile["target_size"], profile["max_range"],
                stored["target_size"], stored["max_range"]):
            self.assertAlmostEqual(size / distance, original_size / original_range)

    def test_original_emitter_pistol_has_its_own_profile(self):
        """The old wiki image must not resolve to an unrelated level-7 gun."""
        import wiki_extract as extract
        import wiki_links as linker

        title = "Излучатель пистолет"
        cat = linker.Catalogue(self.objects)
        found = linker.link_manual(cat, title)
        self.assertEqual([i for link in found for i in link["type_ids"]], [1569])
        self.assertEqual(self.links["by_type"]["1569"], [title])
        self.assertEqual(self.objects[1569], (FIRE_ARM, "ufo_gun_0"))
        self.assertNotIn(title, self.links["by_type"].get("6023", []))
        self.assertNotIn(title, self.links["by_type"].get("6214", []))
        profile = self.si["1569"]
        self.assertEqual((profile["h_damage_min"], profile["h_damage_max"]),
                         ([200, 0, 0], [600, 0, 0]))
        self.assertEqual((profile["fire_mods"], profile["fire_costs"], profile["clip_size"]),
                         ([1, 0, 0], [11, 0, 0], 10))
        self.assertEqual((profile["cost"], profile["max_break_abs"], profile["weight"]),
                         (12000, 10000, 1531))
        self.assertEqual(profile["ammo_calibre"], "Блок питания ЭК")
        self.assertEqual((profile["need_skills_m"], profile["need_skills"], profile["exchang"]),
                         (2, [7], 0))
        page = load_json(os.path.join(HERE, "wiki/pages.json"))[title]
        tables = [extract.typed_table(t) for t in extract.parse_tables(page["wikitext"])]
        actual, _ = extract.build_si(FIRE_ARM, tables, {}, {},
                                     extract.pick_column(tables, "A"), "A", "pistols")
        self.assertEqual({k: profile[k] for k in actual}, actual)


if __name__ == "__main__":
    unittest.main()
