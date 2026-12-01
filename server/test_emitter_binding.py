"""Classic emitter permissions through native inventory and ground handlers."""
import unittest
from types import SimpleNamespace

import barter
import combat
import gold_trade
import inventory
import items
import mail
import names
from test_release_battle import BattleFixes
from testkit import run_cases


class EmitterBinding(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store = self.case.store
        self.frames = self.s.writer.frames

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def ack(self):
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    async def test_initial_knife_remains_tradable_and_auctionable_but_is_kept_on_death(self):
        knife = items.EMITTER_KNIFE
        self.assertTrue(barter.tradable(knife))
        self.assertTrue(mail.postable(knife))
        self.assertTrue(gold_trade.auctionable(knife))
        self.assertFalse(combat.drops_on_death(knife))
        self.assertFalse(items.params_of(knife)['quest'])
        self.assertIn('Можно передавать', names.text(items.DESC_ID_OFFSET + knife))

    async def test_all_converted_forms_refuse_npc_sale_and_preserve_instance(self):
        self.s.inv.trade = inventory.TradeSession(500, 81, self.s.loc.id)
        for kind in sorted(items.PERSONAL_EMITTERS):
            row = self.s.inv.give_pieces(kind, 1)[0]
            before = self.store.item(row['uniq'])
            money = self.store.money(self.s.char_id)
            self.frames.clear()
            self.s.inv.sell(dict(obj=inventory.oid_of(row), param=1))
            self.assertNotEqual(self.ack(), [0])
            self.assertEqual(self.store.item(row['uniq']), before)
            self.assertEqual(self.store.money(self.s.char_id), money)
            self.assertFalse(barter.tradable(kind))
            self.assertFalse(mail.postable(kind))
            self.assertFalse(gold_trade.auctionable(kind))
            self.assertFalse(combat.drops_on_death(kind))
            params = items.params_of(kind)
            self.assertEqual(params['exchang'], 0)
            self.assertEqual(gold_trade.afro_sale_unit(kind, params), 0)
            # Binding must not erase the existing factory/repair price.
            self.assertGreater(params['cost'], 0)
            self.assertIn('Можно удалить', names.text(params['desc']))

    async def test_personal_item_cannot_be_put_into_ground_bag_but_can_be_deleted(self):
        fighter = self.s.combat
        fighter.loot = fighter.cell
        for kind in sorted(items.PERSONAL_EMITTERS):
            row = self.s.inv.give_pieces(kind, 1)[0]
            before = self.store.item(row['uniq'])
            self.frames.clear()
            self.assertTrue(fighter.ss_upd(dict(s_status=2, obj=inventory.oid_of(row))))
            self.assertNotEqual(self.ack(), [0])
            self.assertEqual(self.store.item(row['uniq']), before)
            self.assertNotIn(fighter.cell, self.case.rc.loot)
            self.frames.clear()
            self.s.inv.use_delete(dict(obj=inventory.oid_of(row)))
            self.assertEqual(self.ack(), [0])
            self.assertIsNone(self.store.item(row['uniq']))

    async def test_legacy_ground_item_cannot_be_claimed_singly_or_with_take_all(self):
        fighter = self.s.combat
        kind = min(items.PERSONAL_EMITTERS)
        fields = inventory.new_fields(kind)
        root = fields.pop('root')
        row = self.store.create_item(combat.LOOT_OWNER, kind, root, **fields)
        fighter.loot = fighter.cell
        self.case.rc.add_to_bag(fighter.cell, [row])
        try:
            for code in (1, 3):
                self.frames.clear()
                fighter.ss_upd(dict(s_status=code, obj=inventory.oid_of(row)))
                self.assertNotEqual(self.ack(), [0])
                self.assertEqual(self.store.item(row['uniq'])['char_id'], combat.LOOT_OWNER)
        finally:
            self.case.rc.close_bag(fighter.cell)

    async def test_death_plan_preserves_forms_in_both_hands_and_bag_without_preserving_other_loot(self):
        rows = []
        for kind in (items.EMITTER_KNIFE, *sorted(items.PERSONAL_EMITTERS)):
            for slot in (inventory.PRIMARY, inventory.SECONDARY, inventory.BAG):
                row = self.s.inv.give_pieces(kind, 1)[0]
                self.store.update_item(row['uniq'], slot=slot)
                rows.append(self.store.item(row['uniq']))
        other = self.s.inv.give_pieces(2258, 30)[0]
        losses = combat.death_losses(rows + [other], set(), SimpleNamespace(random=lambda: 0))
        self.assertEqual([(r['type_id'], count) for r, count in losses], [(2258, 10)])
        self.assertTrue(all(self.store.item(row['uniq']) == row for row in rows))


if __name__ == '__main__':
    run_cases(EmitterBinding)
