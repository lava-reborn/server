"""Released assembly and the exact city trail scenes, without game processes."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'data')]
import boundary_world
import caravan_loot
import combat
import craft
import items
import mob_equipment_loot
import mobs
import mountain_trail_rosters as trails
import npcs
import quests
import repair_policy
import residence_gear
import rooms
import shop_bands
import weaponcraft_completion
import world
from test_quest_state import contact
import test_quest_transactions as transactions
from testkit import run_cases
_given_by = quests.given_by


class MountainAssembly(unittest.TestCase):
    def setUp(self):
        transactions.QuestTransactions.setUp(self)
        quests.given_by.side_effect = _given_by

    def test_every_released_shop_firearm_has_an_available_native_assembly(self):
        assemblies = {s['gun']: quests.get(t) for t, s in craft.rows().items()
                      if s.get('family') == 'assembly'}
        afro = repair_policy.counterparts()
        for g in residence_gear.COUNTERPARTS.values():
            gun = afro[g]
            if items.root_of(gun) != items.FIRE_ARM:
                continue
            self.assertIn(gun, assemblies, gun)
            q = assemblies[gun]
            self.assertFalse(quests.acquisition_blocked(q), gun)
            self.assertIsNone(q.max_level)
            self.assertTrue(q.service)
            self.assertFalse(q.account_equipment_rewards)
        for t in (10636, 10646):  # Bren L4 and HK PSG-1 join the released level 18.
            self.assertFalse(quests.acquisition_blocked(quests.get(t)))
        for t in (10638, 10639, 10640, 10641, 10647):
            self.assertTrue(quests.acquisition_blocked(quests.get(t)))

    def test_each_new_assembly_uses_existing_class_parts_and_real_master(self):
        for kind in range(10648, 10673):
            q = quests.get(kind)
            weapon, level = craft.salvageable(q.rew_obj[0])
            bench = next(quests.get(t) for t, s in craft.rows().items()
                         if s.get('family') == 'salvage' and s['weapon'] == weapon
                         and s['levels'][0] <= level <= s['levels'][1])
            self.assertEqual({t for t, n, _ in q.objs}, {t for t, n, _ in bench.rew_random})
            self.assertTrue(all(n == 1 for t, n, _ in q.objs))
            self.assertEqual(q.cost_afro, 0)
            self.assertEqual(q.rew_spec_xp, [(11, 450 if kind in (10662, 10670, 10671) else 120)])
            city = craft.rows()[kind]['key'].split(':')[1]
            room_id = {'halfa': 599, 'dongola': 625, 'abu_hamed': 624}[city]
            room = rooms.Room(world.location(room_id), rooms.IdAllocator(), world.mob_types())
            self.assertTrue(set(q.give) <= {n.type_id for n in room.npcs.values()})

    def test_assembly_requires_all_parts_then_pays_once_and_preserves_surplus(self):
        # Every released output, with independent inputs so one recipe's
        # surplus cannot satisfy another recipe's missing-part check.
        kinds = [t for t, rec in craft.rows().items() if rec['family'] == 'assembly'
                 and not quests.acquisition_blocked(quests.get(t))]
        for kind in kinds:
            self.store.db.execute('DELETE FROM items WHERE char_id=?', (self.cid,))
            self.store.db.commit()
            q = quests.get(kind)
            contact(self.s, q.give[0])
            self.frames.clear()
            self.s.cmd_q_st(dict(mob=1, q_idx=quests.given_by(q.give[0]).index(kind)))
            self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
            qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == kind)
            for t, n, _ in q.objs[:-1]:
                self.s.inv.give_pieces(t, n + 1)
            before = self.s.inv.bag_pieces()
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertEqual(self.s.inv.bag_pieces(), before)
            self.assertIsNotNone(self.store.quest(qid))
            t, n, _ = q.objs[-1]
            self.s.inv.give_pieces(t, n + 1)
            old_count = self.s.inv.bag_pieces().get(q.rew_obj[0], 0)
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            after = self.s.inv.bag_pieces()
            self.assertIsNone(self.store.quest(qid))
            self.assertEqual(after.get(q.rew_obj[0]), old_count + 1)
            self.assertTrue(all(after.get(t, 0) >= 1 for t, _, _ in q.objs))
            reward = next(r for r in self.s.inv.rows() if r['type_id'] == q.rew_obj[0])
            top = items.params_of(reward['type_id'])['max_break_abs']
            self.assertEqual((reward['brk'], reward['max_break_cur'], reward['ammo_count']),
                             (top, top, 0))
            self.frames.clear()
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertNotEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
            self.assertEqual(self.s.inv.bag_pieces(), after)


class MountainCraftCoverage(unittest.TestCase):
    def test_smith_services_have_unique_outputs_and_archive_salvage_bands(self):
        bands = defaultdict(list)
        outputs = defaultdict(list)
        locations = {'halfa': 599, 'dongola': 625, 'abu_hamed': 624}
        present = {city: {t for _cell, t in world.location(loc).spawns}
                   for city, loc in locations.items()}
        for tid, rec in craft.rows().items():
            if rec['family'] not in ('assembly', 'salvage'):
                continue
            q = quests.get(tid)
            city = rec['key'].split(':')[1]
            self.assertTrue(set(q.give) <= present[city], tid)
            self.assertTrue(set(q.take) <= present[city], tid)
            self.assertEqual(q.level, {'halfa': 0, 'dongola': 9, 'abu_hamed': 16}[city])
            self.assertIsNone(q.max_level)
            if rec['family'] == 'assembly':
                outputs[rec['gun']].append(tid)
                self.assertFalse(q.name.startswith('Сборка:'), tid)
            else:
                bands[rec['weapon']].append((rec['class'], *rec['levels']))
        self.assertTrue(outputs)
        for gun, tids in outputs.items():
            self.assertEqual(len(tids), 1, (gun, tids))
        self.assertEqual(set(bands), {'pistol', 'shotgun', 'rifle', 'smg', 'assault', 'mg'})
        for weapon, rows in bands.items():
            rows.sort()
            classes = [2, 3, 4, 5] if weapon in ('pistol', 'shotgun') else [1, 2, 3, 4, 5]
            self.assertEqual([r[0] for r in rows], classes)
            self.assertEqual((rows[0][1], rows[-1][2]), (0, 20))
            for left, right in zip(rows, rows[1:]):
                self.assertEqual(left[2]+1, right[1], weapon)

    def test_every_afro_firearm_on_npc_stalls_has_one_available_assembly(self):
        outputs = defaultdict(list)
        for tid, rec in craft.rows().items():
            if rec['family'] == 'assembly' and not quests.acquisition_blocked(quests.get(tid)):
                outputs[rec['gun']].append(tid)
        traders = set(items.stock_table()) | set(npcs.STOCK) | set(shop_bands.SELLERS)
        contexts = {(trader, None) for trader in traders}
        for loc in shop_bands.CITY_OF:
            present = {t for _cell, t in world.location(loc).spawns}
            present.update(int(r['type']) for r in world.placed_in(loc))
            contexts.update((t, loc) for t in present if t in shop_bands.SELLERS)
        sold = set()
        for trader, loc in contexts:
            for gun in items.stock_for(trader, loc):
                if items.root_of(gun) != items.FIRE_ARM:
                    continue
                params = items.params_of(gun)
                if (params.get('cost', 0) > 0 and not params.get('quest')
                        and not items.premium(gun) and not combat.gold_item(gun)):
                    sold.add(gun)
        self.assertIn(25562, sold)  # Самострел: absent from the P counterpart table.
        for gun in sold:
            self.assertEqual(len(outputs[gun]), 1, (gun, outputs[gun]))

    def test_every_caravan_broken_firearm_has_exactly_one_reachable_salvage(self):
        benches = [(quests.get(tid), rec) for tid, rec in craft.rows().items()
                   if rec['family'] == 'salvage']
        for carrier in sorted(caravan_loot.BROKEN_WEAPON_CARRIERS):
            stats = mobs.stats(carrier)
            guns = mob_equipment_loot.categories(stats, 100)[1][1]
            self.assertTrue(guns, carrier)
            for gun in guns:
                with self.subTest(carrier=carrier, gun=gun):
                    weapon, level = craft.salvageable(gun)
                    matching = [q for q, rec in benches if rec['weapon'] == weapon
                                and rec['levels'][0] <= level <= rec['levels'][1]]
                    self.assertEqual(len(matching), 1)
                    self.assertFalse(quests.acquisition_blocked(matching[0]))
                    self.assertEqual(caravan_loot.broken_fields(carrier, gun), {'brk': 0})


class MountainPopulation(unittest.TestCase):
    def test_exact_rosters_use_city_levels_without_moving_any_standing_cell(self):
        doc = json.loads((ROOT / 'data/boundary_world.json').read_bytes())
        total = 0
        for key, city, template, ident, roster in trails.scenes():
            r = doc['cells'][key]
            self.assertEqual(r['spawns'], [list(s) for s in roster])
            self.assertTrue(trails.approved_scene(key, r, ((p, t, 0) for p, t in roster)))
            self.assertFalse(trails.approved_scene(key, r, ((p, 98, 0) for p, t in roster)))
            raw = Path(world.source_path_for(template)).read_bytes()
            xml = boundary_world.xml_bytes(r, raw)
            self.assertEqual(hashlib.md5(xml).hexdigest(), r['md5'])
            self.assertEqual(len(xml), r['size'])
            for p, t in roster:
                stats = mobs.stats(t)
                self.assertEqual(stats.role, 'mob')
                self.assertTrue(trails.LEVELS[city][0] <= stats.level <= trails.LEVELS[city][1])
            total += len(roster)
        self.assertEqual(total, 126)


if __name__ == '__main__':
    run_cases(MountainAssembly, MountainCraftCoverage, MountainPopulation)
