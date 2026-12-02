"""Declared durability repairs and the independent frozen range catalogue."""
import copy
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import craft
import items
import names
from training import balance
from testkit import run_cases


DATA = Path(__file__).resolve().parents[1] / 'data'
CORRECTIONS = json.loads((DATA / 'weaponcraft_corrections.json').read_text(encoding='utf-8'))['items']
DURABILITY_TYPES = tuple(int(type_id) for type_id, record in CORRECTIONS.items()
                         if record.get('durability_migration') == 'weapon-durability-effects-2026-12-02'
                         and 'max_break_abs' in record.get('from_effect', ()))


class WeaponDurabilityEffects(unittest.TestCase):
    def test_corrected_types_fulfil_the_rendered_double_durability_promise(self):
        self.assertEqual(len(DURABILITY_TYPES), 8)
        for type_id in DURABILITY_TYPES:
            with self.subTest(type_id=type_id):
                base, effect = craft.mod_of(type_id)
                self.assertEqual(effect, 'attrition_x2')
                params = items.params_of(type_id)
                self.assertEqual(params['max_break_abs'],
                                 items.params_of(base)['max_break_abs'] * 2)
                self.assertIn('Прочность увеличена в 2 раза', names.text(params['desc']))

    def test_factory_ceiling_is_derived_from_the_current_base_not_a_literal(self):
        for type_id in DURABILITY_TYPES:
            with self.subTest(type_id=type_id):
                base, _ = craft.mod_of(type_id)
                params = copy.deepcopy(items.params_of(base))
                params['max_break_abs'] = 1234
                with patch.object(items, 'params_of', return_value=params):
                    corrected = craft._stat_fields.__wrapped__(type_id)
                self.assertEqual(corrected['max_break_abs'], 2468)
                self.assertNotIn('max_break_abs', CORRECTIONS[str(type_id)].get('values', {}))

    def test_frozen_profile_retains_old_factory_ceiling_without_mutating_current(self):
        for type_id in DURABILITY_TYPES:
            with self.subTest(type_id=type_id):
                current = items.params_of(type_id)
                saved = copy.deepcopy(current)
                frozen = balance.before_release(type_id, copy.deepcopy(current))
                self.assertEqual(frozen['max_break_abs'], items.wiki()[type_id]['max_break_abs'])
                self.assertLess(frozen['max_break_abs'], current['max_break_abs'])
                for field in ('cost', 'g_cost', 'repair_cost', 'repair_mod', 'sell_mod', 'weight'):
                    self.assertEqual(frozen.get(field), current.get(field), field)
                self.assertEqual(items.params_of(type_id), saved)


if __name__ == '__main__':
    run_cases(WeaponDurabilityEffects)
