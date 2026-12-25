"""Caravan salvage, native names and one camel pack/hide through real handlers."""
import copy
import os
import random
import unittest
from unittest.mock import patch

os.environ.setdefault('LAVA_DB', ':memory:')
from testkit import run_cases
import caravan_loot
import camp_loot
import combat
import coasts
import craft
import equipment_release
import inventory
import item_templates
import items
import mob_equipment_loot as equipment
import mob_weapon_loot
import mobs
import names
import progression
import quests
import rooms
import server
import world
from test_release_battle import BattleFixes


class FixedRandom(random.Random):
    def __init__(self, value=.02, weapon=25566):
        super().__init__(7)
        self.value, self.weapon = value, weapon

    def random(self):
        return self.value

    def choice(self, values):
        return self.weapon if self.weapon in values else values[0]

    def randint(self, low, high):
        return low


class CaravanLoot(unittest.TestCase):
    def test_all_carriers_get_only_released_salvageable_a_firearms_within_level(self):
        carriers = {1929, 1934, 1939, 1944, *range(1930, 1934), *range(1935, 1939),
                    *range(1940, 1944), *range(1945, 1949), *range(1979, 1987)}
        self.assertEqual(caravan_loot.BROKEN_WEAPON_CARRIERS, carriers)
        self.assertEqual(len(carriers), 28)
        for type_id in sorted(carriers):
            stats = mobs.stats(type_id)
            types = equipment.categories(stats, 100)[1][1]
            self.assertTrue(types, type_id)
            self.assertEqual(equipment.categories(stats, 100)[1][2], .05)
            for gun in types:
                with self.subTest(mob=type_id, gun=gun):
                    self.assertEqual(items.root_of(gun), items.FIRE_ARM)
                    self.assertEqual(item_templates.source_type(gun), gun)
                    self.assertFalse(items.premium(gun))
                    self.assertEqual(items.params_of(gun).get('g_cost', 0), 0)
                    self.assertLessEqual(inventory.item_level(gun), stats.level)
                    self.assertTrue(equipment_release.available(gun))
                    self.assertFalse(items.acquisition_blocked(gun))
                    self.assertIsNotNone(craft.salvageable(gun))
                    self.assertEqual(caravan_loot.broken_fields(type_id, gun), {'brk': 0})
        # A melee guard's native weapon is a knife; its salvage slot must not be.
        melee = copy.copy(mobs.stats(1930))
        melee.ranged, melee.weapon_class = False, 'knife'
        self.assertTrue(caravan_loot.weapon_types(melee, 100))
        self.assertTrue(all(items.root_of(t) == items.FIRE_ARM
                            for t in caravan_loot.weapon_types(melee, 100)))
        ranged = copy.copy(melee)
        ranged.ranged, ranged.weapon_class = True, 'smg'
        self.assertTrue(caravan_loot.weapon_types(ranged, 100))
        self.assertEqual({craft.weapon_of(t) for t in caravan_loot.weapon_types(ranged, 100)},
                         {'smg'})
        self.assertEqual(caravan_loot.weapon_types(melee, 109), ())

    def test_absolute_five_percent_boundaries_share_one_equipment_slot(self):
        stats = mobs.stats(1930)
        weapon_start = camp_loot.BASE_CHANCE
        weapon_end = weapon_start + .05
        for factor in (1, 2, 2.6):
            for point, expected_kind in ((weapon_start, 'weapon'),
                                         (weapon_end - 1e-8, 'weapon'),
                                         (weapon_end, 'pouch'), (.75, None)):
                with self.subTest(factor=factor, point=point):
                    draw = .75 if expected_kind is None else point * factor
                    loot = equipment.roll(stats, FixedRandom(draw),
                                          loc_id=100, multiplier=factor)
                    self.assertLessEqual(len(loot), 1)
                    if expected_kind is None:
                        self.assertEqual(loot, [])
                    else:
                        self.assertEqual(len(loot), 1)
                        self.assertEqual(equipment.kind_of(loot[0][0]), expected_kind)
                        self.assertEqual(loot[0][1], 1)
        personal = caravan_loot.weapon_types(stats, 100)[0]
        self.assertEqual(equipment.roll(stats, FixedRandom(), loc_id=100,
                                        protected=[(personal, 1)]), [])

    def test_scanner_uses_existing_rare_cap_and_grey_coast_gates(self):
        stats = mobs.stats(1930)
        native_roll = equipment.roll
        # Midpoints of 100 equal intervals measure the actual native drop
        # window deterministically: 5% base, 10% with either scanner tier.
        for scanner, expected_weapons in ((1, 5), (2, 10), (3, 10)):
            weapons = 0
            for point in range(100):
                loot = mobs.loot_for(stats, FixedRandom((point + .5) / 100),
                                     loc_id=100, killer_level=stats.level,
                                     multiplier=scanner, scanner_multiplier=scanner)
                weapons += sum(equipment.kind_of(t) == 'weapon' for t, _n in loot)
            self.assertEqual(weapons, expected_weapons, scanner)
        for scanner, combined, expected in ((1, 1, 1), (2, 2, 2),
                                             (3, 3, 2), (3, 3.9, 2.6)):
            with patch.object(equipment, 'roll', wraps=native_roll) as rolled:
                mobs.loot_for(stats, FixedRandom(.75), loc_id=100,
                              killer_level=stats.level, multiplier=combined,
                              scanner_multiplier=scanner)
            self.assertAlmostEqual(rolled.call_args.kwargs['multiplier'], expected)
        for mob_type in (1930, 1929, 1949, 1952):
            stats = mobs.stats(mob_type)
            with patch.object(equipment, 'roll', wraps=native_roll) as rolled:
                loot = mobs.loot_for(stats, FixedRandom(), loc_id=100,
                                     killer_level=stats.level + 5)
            pack = caravan_loot.CAMEL_CARGO.get(mob_type)
            self.assertEqual(loot, [(pack, 1)] if pack else [])
            rolled.assert_not_called()
        # Exercise the actual existing coast rule, not a mock of the new helper.
        (place, mob_type), _level = next(iter(coasts.profiles().items()))
        self.assertEqual(mobs.loot_for(mobs.stats(mob_type), FixedRandom(),
                                      loc_id=place, scanner_multiplier=3, multiplier=3), [])

    def test_pack_boundary_uses_strongest_contributor_and_excludes_grey_hide(self):
        for kind, pack in caravan_loot.CAMEL_CARGO.items():
            st = mobs.stats(kind)
            for gap in (-4, 0, 3, 4, 5, 10):
                for draw in (.499999, .5):
                    loot = mobs.loot_for(st, FixedRandom(draw), killer_level=st.level - 4,
                                         contributor_level=st.level + gap, scanner_multiplier=3,
                                         multiplier=0 if gap >= 5 else 3)
                    cargo = [(t, n) for t, n in loot if t in caravan_loot.PACKS]
                    self.assertEqual(cargo, [(pack, 1)] if gap <= 3 or draw < .5 else [])
                    self.assertEqual(loot.count((caravan_loot.CAMEL_HIDE, 1)), int(gap < 5))
                    if gap >= 5:
                        self.assertEqual(loot, cargo)
            self.assertEqual(mobs.loot_for(st, FixedRandom(0), multiplier=0), [])

    def test_camel_deduplication_after_scanner_and_ordinary_mobs_unchanged(self):
        for mob_type, pack in ((1949, 4881), (1950, 4882), (1951, 4883), (1952, 4884)):
            dirty = [(41, 3), (4881, 9), (4884, 2), (4964, 5), (4964, 1)]
            self.assertEqual(caravan_loot.with_cargo(dirty, mob_type),
                             [(41, 3), (pack, 1), (4964, 1)])
            loot = mobs.loot_for(mobs.stats(mob_type), FixedRandom(.75), loc_id=100,
                                 multiplier=3, scanner_multiplier=3)
            self.assertEqual([(t, n) for t, n in loot if t in caravan_loot.PACKS], [(pack, 1)])
            self.assertEqual([(t, n) for t, n in loot if t == 4964], [(4964, 1)])
            self.assertEqual(caravan_loot.broken_fields(mob_type, 25566), {})
        dirty = [(41, 3), (4964, 5), (4881, 2)]
        self.assertIs(caravan_loot.with_cargo(dirty, 365), dirty)
        stats = mobs.stats(365)
        original_weapon = mob_weapon_loot.weapon_type(stats, 93)
        categories = equipment.categories(stats, 93)
        self.assertEqual(categories[0], ('armour', camp_loot.piece_types(stats, 93), .01))
        self.assertEqual(categories[1], ('weapon', (original_weapon,), .005))
        self.assertEqual(categories[2][2], .005)
        fields = equipment.worn_fields(original_weapon, FixedRandom())
        self.assertGreater(fields['brk'], 0)
        self.assertEqual(caravan_loot.broken_fields(365, original_weapon), {})
        for ineligible in (25343, 25587, 25589, 2176):
            self.assertEqual(caravan_loot.broken_fields(1930, ineligible), {})

    def test_all_native_names_published_and_hide_uses_recovered_trade_profile(self):
        native = set(range(1929, 1953)) | set(range(1979, 1987))
        self.assertEqual(set(caravan_loot.NPC_NAMES), native)
        for type_id in sorted(native):
            caption = names.text(type_id)
            self.assertTrue(names.known(type_id))
            self.assertEqual(caption, caravan_loot.NPC_NAMES[type_id])
            self.assertRegex(caption, '[А-Яа-яЁё]')
            self.assertNotRegex(caption, r'kv_|lvl|\[\d+\]|Магрибаа')
        self.assertTrue(names.text(1929).startswith('Халил Дропье'))
        self.assertTrue(names.text(1934).startswith('Роберт Амундсен'))
        self.assertTrue(names.text(1939).startswith('Хилл Йенс'))
        self.assertTrue(names.text(1944).startswith('Тэмуджин'))
        si = items.params_of(4964)
        self.assertEqual((si['weight'], si['cost'], si['g_cost'], si['max_count'],
                          si['exchang'], si['quest']), (500, 700, 0, 100, 1, 0))
        self.assertTrue(combat.drops_on_death(4964))
        self.assertIn('Верблюжья шкура', names.text(items.STRING_ID_OFFSET + 4964))

    def test_salvage_and_released_assembly_services_reopen(self):
        opened, assemblies = [], []
        for type_id, spec in craft.rows().items():
            quest = quests.get(type_id)
            mountain = quests.DISABLED_MOUNTAIN_TRAIL_NPCS.intersection(quest.give + quest.take)
            if not mountain:
                continue
            if spec.get('family') == 'salvage':
                self.assertFalse(quests.acquisition_blocked(quest), type_id)
                opened.append(type_id)
            elif spec.get('family') == 'assembly':
                self.assertEqual(quests.acquisition_blocked(quest),
                                 items.acquisition_blocked(spec['gun']), type_id)
                assemblies.append(type_id)
            else:
                self.assertTrue(quests.acquisition_blocked(quest), type_id)
        self.assertEqual(sorted(opened), list(range(10500, 10528)))
        self.assertEqual(set(assemblies), quests.MOUNTAIN_ASSEMBLY_QUESTS)


class CaravanValuableScanner(unittest.TestCase):
    def test_lower_caravan_ordinary_valuables_cap_probability_not_quantity(self):
        for mob_type in (1930, 1935):
            rows = mobs.loot_table(mob_type)
            self.assertGreater(len(rows), 1)
            for valuable, chance, flag in rows:
                self.assertTrue(flag)
                for gap_factor in (.25, .90, 1, 1.10, 1.30):
                    for scanner in (1, 2, 3):
                        threshold = chance * gap_factor * min(scanner, 2)
                        for draw, wanted in ((threshold - 1e-8, [(valuable, 1)]), (threshold, [])):
                            # Isolate each real ordinary-pool entry to test its
                            # exact boundary without another entry taking MAX_DROPS.
                            with self.subTest(mob=mob_type, valuable=valuable, gap=gap_factor,
                                              scanner=scanner, draw=draw), patch.object(
                                    mobs, 'loot_table', return_value=[(valuable, chance, flag)]):
                                self.assertEqual(mobs.roll_table(mob_type, FixedRandom(draw),
                                    multiplier=gap_factor * scanner, gold_multiplier=gap_factor,
                                    scanner_multiplier=scanner), wanted)

    def test_live_loot_path_keeps_gap_cutoff_and_triples_only_trash_count(self):
        for mob_type in (1930, 1935):
            stats = mobs.stats(mob_type)
            valuable, chance, flag = mobs.loot_table(mob_type)[0]
            threshold = chance * .9 * 2
            for draw, expected in ((threshold - 1e-8, [(valuable, 1)]), (threshold, [])):
                with patch.object(mobs, 'loot_table', return_value=[(valuable, chance, flag)]):
                    loot = mobs.loot_for(stats, FixedRandom(draw), loc_id=100,
                        killer_level=stats.level, multiplier=.9 * 3, gold_multiplier=.9,
                        scanner_multiplier=3)
                self.assertEqual([(t, n) for t, n in loot if t == valuable], expected)
                self.assertTrue(any(items.scanner_quantity_item(t) and n == 3
                                    for t, n in loot if items.root_of(t) == items.TRASH))
            self.assertEqual(mobs.loot_for(stats, FixedRandom(0), loc_id=100,
                killer_level=stats.level + 5, multiplier=0, gold_multiplier=0,
                scanner_multiplier=3), [])

    def test_other_mobs_and_nonvaluable_caravan_rows_retain_their_original_factor(self):
        for mob_type, valuable_flag in ((365, True), (1930, False)):
            with patch.object(mobs, 'loot_table', return_value=[(6943, .06, valuable_flag)]):
                self.assertEqual(mobs.roll_table(mob_type, FixedRandom(.12), multiplier=.9 * 3,
                    gold_multiplier=.9, scanner_multiplier=3), [(6943, 1)])
                self.assertEqual(mobs.roll_table(mob_type, FixedRandom(.162), multiplier=.9 * 3,
                    gold_multiplier=.9, scanner_multiplier=3), [])


class CaravanSalvageHandlers(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store, self.rc = self.case.store, self.case.rc
        self.s.over_weight = lambda *_: False
        self.s.hand_in_way = lambda *_: None
        self.s.char.set_skill(progression.SHOOTING, 8)
        self.s.char.set_skill(progression.INDUSTRY, 8)
        self.s.char.set_spec(11, 0)
        self.s.char.save(self.store)

    async def asyncTearDown(self):
        for bag in self.rc.loot.values():
            if bag.expiry:
                bag.expiry.cancel()
        await self.case.asyncTearDown()

    def acks(self):
        return [p['res'] for c, p in self.s.writer.frames if c == 'cmdAck']

    async def test_real_broken_loot_pickup_to_native_bench_part_xp_and_replay(self):
        target = mobs.Mob(999, 1930, self.s.pos)
        target.quest_wants = ()
        target.blueprint_killer_level = 8
        target.loot_multiplier = target.scanner_multiplier = 1
        with patch.object(combat, 'RNG', FixedRandom(.02, weapon=25566)):
            rows = self.rc.drop_loot(target)
        guns = [r for r in rows if r['root'] == items.FIRE_ARM]
        self.assertEqual(len(guns), 1)
        gun = guns[0]
        self.assertEqual((gun['type_id'], gun['brk']), (25566, 0))
        self.assertGreater(gun['max_break_cur'], 0)
        self.assertLess(gun['max_break_cur'], items.params_of(25566)['max_break_abs'])
        self.rc.add_to_bag(self.s.pos, rows)
        self.s.combat.open_loot(dict(target=self.s.pos))
        self.s.writer.frames.clear()
        self.s.cmd_ss_upd(dict(s_status=3))
        self.assertEqual(self.acks(), [0])
        self.assertEqual(self.store.item(gun['uniq'])['char_id'], self.s.char_id)
        self.assertEqual(self.store.item(gun['uniq'])['brk'], 0)
        self.assertEqual(self.s.inv.bag_pieces().get(25566), 1)
        self.s.cmd_ss_upd(dict(s_status=0))

        # Use the actual native Горные тропы scene and its actual pistol smith.
        native = rooms.Room(world.location(599), rooms.IdAllocator(), server.MOB_TYPES)
        npc = next(n for n in native.npcs.values() if n.type_id == 242)
        self.s.loc = self.case.room.loc = native.loc
        self.s.pos = npc.cell
        self.case.room.npcs = {500: npc}
        self.s.writer.frames.clear()
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(242).index(10500)))
        self.assertEqual(self.acks(), [0])
        row = next(r for r in self.store.quests(self.s.char_id) if r['type'] == 10500)
        self.assertTrue(row['complete'])
        money = tuple(self.store.money(self.s.char_id))
        before = self.s.inv.bag_pieces()
        skill = copy.deepcopy(self.s.char.skill[progression.INDUSTRY])
        spec = copy.deepcopy(self.s.char.spec[11])
        self.assertEqual(spec[:2], [0, 0])
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=row['q_id'], obj_idx=0))
        self.assertEqual(self.acks(), [0])
        self.assertIsNone(self.store.item(gun['uniq']))
        self.assertIsNone(self.store.quest(row['q_id']))
        after = self.s.inv.bag_pieces()
        self.assertEqual(sum(after.get(t, 0) - before.get(t, 0) for t in (2577, 2580, 2583)), 1)
        self.assertEqual(tuple(self.store.money(self.s.char_id)), (money[0] - 1433, money[1]))
        saved = progression.Character.load(self.store, self.s.char_id)
        self.assertEqual(saved.spec[11][:2], [0, 143])
        self.assertEqual(saved.skill[progression.INDUSTRY], skill)
        self.assertTrue(any(c == 'rp_info' for c, _p in self.s.writer.frames))
        self.s.writer.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=row['q_id'], obj_idx=0))
        self.assertNotIn(0, self.acks())
        self.assertEqual(self.s.inv.bag_pieces(), after)
        self.assertEqual(tuple(self.store.money(self.s.char_id)), (money[0] - 1433, money[1]))
        self.assertEqual(progression.Character.load(self.store, self.s.char_id).spec[11][:2], [0, 143])


if __name__ == '__main__':
    run_cases(CaravanLoot, CaravanValuableScanner, CaravanSalvageHandlers)
