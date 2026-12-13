"""Dose weight at carrying/bank boundaries; identical visual items remain rows."""
import math
import unittest
from unittest.mock import patch

import inventory
import items
import progression
import residence_gear
import bank_storage
from test_release_battle import BattleFixes
from test_bank_stacks import BankStacks
from testkit import run_cases


class MedicineWeight(unittest.TestCase):
    make = BankStacks.make
    move = BankStacks.move
    setUp = BankStacks.setUp

    def test_every_multi_use_medicine_is_monotone_and_cached_weight_is_fresh(self):
        tested = 0
        for type_id, (root, name) in items.catalogue().items():
            if root != items.HEAL:
                continue
            params = items.params_of(type_id) or {}
            maximum = params.get('use_count', 1)
            if maximum <= 1:
                continue
            tested += 1
            cache, previous = {}, -1
            for remaining in range(maximum + 1):
                for count in (1, 3, 100):
                    row = dict(type_id=type_id, root=root, count=count, use_count=remaining)
                    expected = math.ceil(params.get('weight', 0) * remaining / maximum) * count
                    self.assertEqual(inventory.weight_of(row), expected, (type_id, remaining, count))
                    self.assertEqual(inventory.weight_of(row, unit_weights=cache), expected)
                value = inventory.weight_of(dict(row, count=1))
                self.assertGreaterEqual(value, previous)
                previous = value
            self.assertEqual(previous, params.get('weight', 0))
        self.assertGreater(tested, 10)

    def test_bank_roundtrip_preserves_charges_identity_and_exact_capacity(self):
        row = self.make(1, type_id=6067, use_count=1)
        factory = (items.params_of(6067) or {})
        weight = math.ceil(factory['weight'] / factory['use_count'])
        self.assertEqual(self.inv.total_weight(), weight)
        self.inv.bank_max = lambda: weight - 1
        with self.assertRaises(bank_storage.Refused):
            self.move(row, 1)
        self.assertEqual(self.store.item(row['uniq']), row)
        self.inv.bank_max = lambda: weight
        result = self.move(row, 1)
        self.assertEqual(result.bank_weight, weight)
        bank = self.store.item(row['uniq'])
        self.assertEqual((bank['use_count'], bank['count']), (1, 1))
        self.inv.carry_limit = lambda: weight
        self.move(bank, 1, False)
        self.assertEqual(self.store.item(row['uniq']), row)

    def test_weight_changes_after_consumption_without_changing_card_price_or_factory(self):
        row = self.make(1, type_id=6067)
        static = dict(items.params_of(6067))
        full = self.inv.total_weight()
        self.store.update_item(row['uniq'], use_count=1)
        remaining = self.inv.total_weight()
        self.assertEqual(remaining, math.ceil(full / static['use_count']))
        self.assertLess(remaining, full)
        self.assertEqual(items.params_of(6067), static)
        self.assertEqual(inventory.di_params(self.store.item(row['uniq']))['use_count'], 1)
        self.assertEqual(inventory.di_params(self.store.item(row['uniq']))['weight'], remaining)

    def test_identical_kits_remain_independent_with_no_charge_pooling(self):
        rows = [self.make(1, type_id=6067, use_count=n) for n in (1, 1, 3, 3, 5)]
        before = [dict(row) for row in rows]
        for row in rows:
            self.move(row, 1)
        # Ordinary multi-use kits are not physically consolidated in the bank.
        bank_storage.consolidate(self.store, self.cid, inventory.BANK)
        after = self.store.items_of(self.cid)
        self.assertEqual(len(after), len(rows))
        self.assertEqual({r['uniq'] for r in after}, {r['uniq'] for r in rows})
        self.assertEqual(sorted(r['use_count'] for r in after), [1, 1, 3, 3, 5])
        self.assertEqual(self.inv.bank_weight(), sum(inventory.weight_of(r) for r in before))

    def test_negative_or_overfull_legacy_charges_cannot_make_negative_or_excess_weight(self):
        row = self.make(1, type_id=6067)
        full = inventory.weight_of(row)
        self.assertEqual(inventory.weight_of(dict(row, use_count=-1)), 0)
        self.assertEqual(inventory.weight_of(dict(row, use_count=100000)), full)
        with patch.object(items, 'params_of', return_value=dict(weight=101, use_count=10)):
            self.assertEqual(inventory.weight_of(dict(row, use_count=1, count=3)), 33)


class MedicineConsumptionWeight(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = BattleFixes()
        await self.fixture.asyncSetUp()
        self.s = self.fixture.players[0]
        self.s.room.ws = False
        self.s.char.hp = 1

    async def asyncTearDown(self):
        await self.fixture.asyncTearDown()

    async def test_twenty_spetsnaz_kits_use_one_real_oid_and_report_skill_or_status(self):
        s = self.s
        s.room.ws = True
        s.combat.ap = 100  # Below both AP ceilings when toggling residence.
        kits = [s.inv.create(6072) for _ in range(20)]
        params = dict(type=inventory.USE_IDLE, obj=inventory.oid_of(kits[0]))
        def charges():
            return [self.fixture.store.item(row['uniq'])['use_count'] for row in kits]
        before = s.combat.ap
        for status, level, code, reason in (
                (0, 10, inventory.RES_UNWORDED, residence_gear.STATUS_REQUIRED),
                (2, 9, inventory.RES_LEVEL, '«Медицина» 10')):
            s.char.premium = status
            s.char.set_skill(progression.MEDICINE, level)
            s.writer.frames.clear()
            s.handle('ss_use', params)
            self.assertEqual([p['res'] for cmd, p in s.writer.frames if cmd == 'cmdAck'], [code])
            self.assertTrue(any(reason in p['entry'] for cmd, p in s.writer.frames if cmd == 'userMsg'))
            self.assertIsNone(s.combat.healing)
            self.assertEqual((charges(), s.combat.ap), ([5]*20, before))
        s.char.set_skill(progression.MEDICINE, 10)
        s.writer.frames.clear()
        s.handle('ss_use', params)
        self.assertEqual([p['res'] for cmd, p in s.writer.frames if cmd == 'cmdAck'], [0])
        timer = s.combat.healing
        callback, args = timer._callback, timer._args
        timer.cancel()
        callback(*args)
        self.assertEqual(charges(), [4] + [5]*19)
        self.assertEqual(s.combat.ap, before - items.params_of(6072)['heal_cost'])

    async def test_bandage_stack_requires_eight_and_only_spends_for_missing_vitals(self):
        s = self.s
        s.room.ws = True
        s.combat.ap = 100
        stacks = [s.inv.create(6059, n) for n in (10, 3)]
        def counts():
            return [self.fixture.store.item(row['uniq'])['count'] for row in stacks]
        def use():
            s.writer.frames.clear()
            s.handle('ss_use', dict(type=inventory.USE_IDLE, obj=inventory.oid_of(stacks[0])))
            return [p['res'] for cmd, p in s.writer.frames if cmd == 'cmdAck']
        s.char.set_skill(progression.MEDICINE, 7)
        self.assertEqual(use(), [inventory.RES_LEVEL])
        self.assertTrue(any('«Медицина» 8' in p['entry'] for cmd, p in s.writer.frames if cmd == 'userMsg'))
        self.assertEqual((counts(), s.combat.ap, s.combat.healing), ([10, 3], 100, None))
        s.char.set_skill(progression.MEDICINE, 8)
        s.char.hp, s.char.sp = s.char.hp_max, s.char.sp_max
        self.assertEqual(use(), [inventory.RES_UNWORDED])
        self.assertFalse(any(cmd == 'userMsg' for cmd, _ in s.writer.frames))
        self.assertEqual([p['message'] for cmd, p in s.writer.frames if cmd == 'medicineNotice'],
                         ['Здоровье и выносливость уже полностью восстановлены.'])
        self.assertEqual((counts(), s.combat.ap, s.combat.healing), ([10, 3], 100, None))
        s.char.sp = 1
        self.assertEqual(use(), [inventory.RES_OK])
        timer = s.combat.healing
        callback, args = timer._callback, timer._args
        timer.cancel()
        callback(*args)
        self.assertGreater(s.char.sp, 1)
        self.assertEqual((counts(), s.combat.ap), ([9, 3], 100 - items.params_of(6059)['heal_cost']))

    async def test_real_heal_consumes_one_dose_and_updates_weight_and_dynamic_uses(self):
        row = self.s.inv.create(6049)
        before = self.s.inv.total_weight()
        self.s.combat.heal_now(row['uniq'], self.s.combat)
        current = self.fixture.store.item(row['uniq'])
        self.assertEqual(current['use_count'], row['use_count'] - 1)
        self.assertEqual(self.s.inv.total_weight(), before - 75)
        self.assertTrue(any(p.get('use_count') == 9 for cmd, p in self.s.writer.frames
                            if cmd == 'ss_di_heal'))

    async def test_last_dose_deletes_only_its_instance_and_replay_does_not_consume_twin(self):
        a = self.s.inv.create(6049)
        b = self.s.inv.create(6049)
        self.fixture.store.update_item(a['uniq'], use_count=1)
        self.fixture.store.update_item(b['uniq'], use_count=1)
        self.s.combat.heal_now(a['uniq'], self.s.combat)
        self.assertIsNone(self.fixture.store.item(a['uniq']))
        self.assertEqual(self.fixture.store.item(b['uniq'])['use_count'], 1)
        self.assertEqual(self.s.inv.total_weight(), 75)
        self.s.combat.heal_now(a['uniq'], self.s.combat)
        self.assertEqual(self.fixture.store.item(b['uniq'])['use_count'], 1)


if __name__ == '__main__':
    run_cases(MedicineWeight, MedicineConsumptionWeight)
