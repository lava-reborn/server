"""Armour progression across public sets/levels/mods; no sockets or server."""
import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import armor_policy
import combat
import effects
import inventory
import items
import progression
import residence_gear
import setcraft
import sets
from testkit import run_cases


SLOT = dict(helm=inventory.HEAD, shirt=inventory.CAMO, armor=inventory.ARMOR,
            pants=inventory.LEGS, boots=inventory.BOOTS)


def public_sets():
    return [s for s in sets.SETS.values() if not any(
        items.acquisition_blocked(t) for t in s['members'].values())]


def total(set_id, level):
    return sum(armor_policy.effective(items.params_of(t), level)
               for t in sets.SETS[set_id]['members'].values())


class ArmorLevelPenalty(unittest.TestCase):
    def test_owner_approved_totals_and_exact_per_piece_example(self):
        for set_id, level, expected in (
            (10961, 14, 351), (10964, 14, 388), (10965, 14, 426.5),
            (11002, 14, 373.5), (11003, 14, 411.1), (11004, 14, 450.2),
            (11002, 15, 491.4), (11003, 15, 535.2), (11004, 15, 580.8),
            (11264, 15, 496.65), (11265, 15, 548.1),
            (11264, 16, 597.5), (11265, 16, 671.2),
            (11264, 17, 638), (11265, 17, 727.8)):
            with self.subTest(set=set_id, level=level):
                self.assertAlmostEqual(total(set_id, level), expected)
        p = items.params_of(sets.SETS[11002]['members']['armor'])
        self.assertAlmostEqual(armor_policy.effective(p, 14), 280.7)

    def test_three_native_floors_and_every_other_set_field_stay_unchanged(self):
        doc = json.loads((Path(__file__).resolve().parents[1] / 'data/sets.json').read_text('utf-8'))
        old = copy.deepcopy(doc)
        for row in old['sets'].values():
            for piece in row['members'].values():
                if piece['type'] == 11252:
                    piece['armor_class'] = 2
                elif piece['type'] == 10740:
                    piece['armor_class'] = 3
        before, _, old_pieces = sets.parse(residence_gear.with_sets(old))
        changed = {}
        for source, original in old_pieces.items():
            current = sets.item(source)
            differences = {k: (original.get(k), current.get(k)) for k in original.keys() | current.keys()
                           if original.get(k) != current.get(k)}
            if differences:
                changed[source] = differences
        self.assertEqual(changed, {11252: {'armor_class': (2, 3)},
                                   10740: {'armor_class': (3, 6)},
                                   10730: {'armor_class': (3, 4)}})
        self.assertEqual(before, sets.SETS)

    def test_all_public_pieces_and_reworks_have_monotonic_curves_at_every_level(self):
        sources = set()
        for s in public_sets():
            for source in s['members'].values():
                sources.add(source)
                sources.update(setcraft.chain_of(source) or ())
        self.assertGreater(len(sources), 500)
        for source in sorted(sources):
            p = items.params_of(source)
            level, native = p['equip_level'], p['armor_class']
            values = [armor_policy.effective(p, wearer) for wearer in range(21)]
            with self.subTest(type=source):
                self.assertEqual(values, sorted(values))
                self.assertTrue(all(0 <= value <= native for value in values))
                self.assertTrue(all(value == native for value in values[level:]))
                # An already persisted invalid outfit never receives full
                # armour merely by exceeding the normal +3 wearing allowance.
                self.assertEqual(values[0], values[max(0, level - 3)])
                self.assertEqual(len(p['armor_underlevel']), 3)
                first = items.params_of(source)
                p['armor_underlevel'].clear()
                self.assertEqual(len(items.params_of(source)['armor_underlevel']), 3)
                self.assertEqual(first['armor_class'], native)

    def test_all_tiers_and_upgrade_grades_preserve_order_and_own_level_floor(self):
        rows = public_sets()
        for variant in ('A', 'P', 'G'):
            for slot in armor_policy.SLOTS:
                ladder = sorted((s['level'], s['members'][slot]) for s in rows
                                if s['variant'] == variant)
                for grade in (0, 1, 5, 10):
                    frames = []
                    for level, source in ladder:
                        chain = setcraft.chain_of(source)
                        if grade and not chain:
                            continue
                        frames.append((level, items.params_of(chain[grade] if chain else source)))
                    for wearer in range(21):
                        previous, floor = 0, 0
                        for level, p in frames:
                            if level > wearer + 3:
                                continue
                            actual = armor_policy.effective(p, wearer)
                            with self.subTest(variant=variant, slot=slot, grade=grade,
                                              wearer=wearer, item_level=level):
                                self.assertGreaterEqual(actual + 1e-8, previous)
                                if level > wearer:
                                    self.assertGreaterEqual(actual + 1e-8, floor)
                            previous = actual
                            if level <= wearer:
                                floor = max(floor, p['armor_class'])

    def test_a_p_g_order_holds_at_every_wearer_level(self):
        rows = public_sets()
        for a in (s for s in rows if s['variant'] == 'A'):
            variants = {s['variant']: s for s in rows if s['family'] == a['family']
                        and s['level'] == a['level'] and s['variant'] in ('A', 'P', 'G')}
            for slot in a['members']:
                for wearer in range(21):
                    values = [armor_policy.effective(items.params_of(variants[v]['members'][slot]), wearer)
                              for v in ('A', 'P', 'G') if v in variants]
                    self.assertEqual(values, sorted(values), (a['name'], slot, wearer))

    def test_fighter_uses_mixed_parts_trained_level_and_keeps_base_and_effect_armour(self):
        ch = progression.Character()
        ch.set_skill(progression.SHOOTING, 14)
        ch.premium = 2
        rows = []
        for slot, set_id in (('helm', 11004), ('shirt', 10964), ('armor', 11002),
                             ('pants', 10954), ('boots', 11003)):
            rows.append(dict(type_id=sets.SETS[set_id]['members'][slot], root=items.WEAR,
                             slot=SLOT[slot], brk=100))
        rows += [dict(rows[0], slot=inventory.BAG), dict(rows[1], slot=inventory.BANK)]
        ch.set_gear(inventory.gear_bonus(rows, ch))
        ch.bonus_skills[progression.SHOOTING] += 5
        ch.effects = effects.zero()
        ch.effects['skills'][progression.SHOOTING] = 5
        actor = NS(character=lambda: ch, sess=NS(inv=NS(rows=lambda **kwargs: rows), effects=NS(bonus={'armor': 37})))
        before = ch.vitals(), ch.bonus_attribs[:], ch.bonus_cp, ch.bonus_ce
        expected = sum(armor_policy.effective(items.params_of(r['type_id']), 14)
                       for r in rows if r['slot'] in inventory.WEAR_SLOTS)
        self.assertEqual(ch.level, 14)
        self.assertAlmostEqual(combat.Fighter.armor(actor), ch.armor + expected + 37)
        rows[0]['brk'] = 0
        expected -= armor_policy.effective(items.params_of(rows[0]['type_id']), 14)
        self.assertAlmostEqual(combat.Fighter.armor(actor), ch.armor + expected + 37)
        self.assertEqual(before, (ch.vitals(), ch.bonus_attribs[:], ch.bonus_cp, ch.bonus_ce))
        ch.premium = 0
        expected = sum(armor_policy.effective(items.params_of(r['type_id']), 14)
                       for r in rows if r['slot'] in inventory.WEAR_SLOTS and r['brk'] > 0
                       and not items.residence_gear_use_error(r['type_id'], ch))
        self.assertAlmostEqual(combat.Fighter.armor(actor), ch.armor + expected + 37)

    def test_cached_combat_lookup_has_no_database_file_or_ladder_work(self):
        p = items.params_of(11291)
        with patch.object(armor_policy, 'ladders', side_effect=AssertionError('cold ladder')):
            for _ in range(1000):
                self.assertAlmostEqual(armor_policy.effective(p, 14), 280.7)

    def test_generator_refresh_is_idempotent_and_preserves_every_other_field(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'data'))
        import build_sets
        text = Path(build_sets.OUT).read_text('utf-8')
        self.assertEqual(build_sets.refresh_armor_text(text), text)


if __name__ == '__main__':
    run_cases(ArmorLevelPenalty)
