"""Released assembly and the exact city trail scenes, without game processes."""
import hashlib
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tools'), str(ROOT / 'data')]
import boundary_world
import craft
import items
import mobs
import mountain_trail_rosters as trails
import quests
import repair_policy
import residence_gear
import rooms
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
        for t in (10636, 10646, 10647):
            self.assertTrue(quests.acquisition_blocked(quests.get(t)))

    def test_each_new_assembly_uses_existing_class_parts_and_real_master(self):
        for kind in range(10648, 10672):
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
        # Exercise the actual hand-in for all three towns, including the
        # missing Abu-Hamed assault class and Halfa's later shotgun service.
        for kind in (10654, 10663, 10671):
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
            self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=0))
            self.assertEqual(self.s.inv.bag_pieces(), after)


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
    run_cases(MountainAssembly, MountainPopulation)
