"""SB pause: issuance/use blocked, historical ammunition conserved on ejection."""
import copy
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
import accounts
import combat
import inventory
import items
import mobs
import names
import quests
from test_reload_sync import ReloadSync
from test_weapon_availability import WeaponAvailability
from testkit import run_cases

SB = frozenset((*range(6176, 6188), 7118, 35027, 35239, 41241, 42265))


class AmmunitionRules(unittest.TestCase):
    def test_explicit_list_covers_all_native_sb_and_never_confiscates(self):
        self.assertEqual(items.TEMPORARILY_DISABLED_AMMUNITION, SB)
        native = {t for t, (root, name) in items.catalogue().items()
                  if root == items.AMMO and name.endswith('_SB_G')}
        self.assertEqual(native, SB)
        for t in SB:
            self.assertTrue(items.acquisition_blocked(t))
            self.assertFalse(items.out_of_game(t))
            self.assertFalse(mobs.droppable(t))
            self.assertFalse(mobs.quest_droppable(t))
            self.assertIn(items.AMMUNITION_UNAVAILABLE, names.text(items.DESC_ID_OFFSET+t))
        for t in (6140, 6152, 6164, 6189):  # Q OT, G EK, G BB, G SHK.
            self.assertIsNone(items.ammunition_use_error(t))
            self.assertFalse(items.acquisition_blocked(t))
        qualities = set()
        for t, (root, _) in items.catalogue().items():
            if (root == items.AMMO and items.gold_round(items.params_of(t))
                    and not items.out_of_game(t) and not items.acquisition_blocked(t)):
                qualities.add(names.text(items.STRING_ID_OFFSET+t).partition('$')[2])
        self.assertEqual(qualities, {'ББ', 'ЭК', 'ШК', 'ОТ'})

    def test_no_active_quest_advertises_sb_as_an_item_or_ammunition_reward(self):
        for q in quests.QUESTS.values():
            if not (q.give or q.take):
                continue
            rewards = q.rew_obj + [t for t, _n in q.rew_also + q.start_obj]
            rewards += [t for t, _n, _weight in q.rew_random]
            self.assertFalse(SB.intersection(rewards), q.type)

    def test_compatibility_and_shop_sources_exclude_sb_but_keep_other_qualities(self):
        for t, (root, _) in items.catalogue().items():
            if root == items.FIRE_ARM:
                self.assertFalse(SB.intersection(items.params_of(t).get('comp_array', ())), t)
        self.assertFalse(SB.intersection(items.player_ammunition()))
        for source in ('owner', 'fallback'):
            with patch.object(items.npcs, 'stock', return_value=list(SB)+[6152] if source=='owner' else None), \
                    patch.object(items, 'stock_table', return_value={5766:list(SB)+[6152]}):
                stock = items.stock_for(5766)
                self.assertFalse(SB.intersection(stock))
                self.assertIn(6152, stock)

    def test_new_issue_and_loaded_attacks_refuse_without_cost_or_extra_database_lookup(self):
        store = Mock()
        inv = inventory.Inventory(NS(char_id=7), store)
        for t in SB:
            with self.assertRaisesRegex(ValueError, items.AMMUNITION_UNAVAILABLE):
                inv.create(t)
            f, row, events = WeaponAvailability().fighter(25636)
            row['ammo_type'] = t
            before = copy.deepcopy(row)
            combat.Fighter.use_fire(f, dict(obj='a', target='invalid'))
            self.assertEqual(events, [inventory.RES_REFUSED, items.AMMUNITION_UNAVAILABLE])
            f.store.item.assert_not_called()
            events.clear()
            combat.Fighter.fire_now(f, row['uniq'], None, 0, NS(num_shots=3), 8)
            self.assertIn(items.AMMUNITION_UNAVAILABLE, events)
            self.assertEqual((row, f.ap), (before, 60))
            f.store.update_item.assert_not_called()
        store.create_item.assert_not_called()

    def test_historical_stacks_and_loaded_state_survive_database_reopen(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'old-ammo.sqlite'
            store = accounts.Store(str(path))
            aid, _ = store.register('old-sb', 'test-only')
            cid, _ = store.create_character(aid, 'OldSB', 0, '1')
            saved = []
            for t, count in ((6182, 37), (items.PROTOTYPE, 1)):
                fields = inventory.new_fields(t, count)
                root = fields.pop('root')
                if t == items.PROTOTYPE:
                    fields.update(ammo_type=6182, ammo_count=9, brk=17, max_break_cur=24)
                saved.append(store.create_item(cid, t, root, **fields))
            store.close()
            store = accounts.Store(str(path))
            try:
                self.assertEqual([store.item(x['uniq']) for x in saved], saved)
            finally:
                store.close()


class AmmunitionReload(unittest.IsolatedAsyncioTestCase):
    setUp = ReloadSync.setUp
    asyncTearDown = ReloadSync.asyncTearDown
    give, start, invoke, resources = ReloadSync.give, ReloadSync.start, ReloadSync.invoke, ReloadSync.resources

    async def test_sb_cannot_start_or_complete_reload_and_both_stacks_survive(self):
        stack = self.give(6176, count=37)
        before = copy.deepcopy(self.inv_rows())
        self.s.inv.use_load(dict(obj=inventory.oid_of(self.gun), target=inventory.oid_of(stack)))
        self.assertIsNone(self.f.reloading)
        self.assertIn(('message', items.AMMUNITION_UNAVAILABLE), self.frames)
        gun = self.store.item(self.gun['uniq'])
        self.s.inv.finish_reload(dict(uniq=gun['uniq'], stack=stack['uniq']))
        self.assertEqual(self.inv_rows(), before)
        self.assertEqual(self.f.ap, 100)

    def inv_rows(self):
        return self.s.inv.rows()

    async def test_unloading_historical_sb_conserves_rounds_and_rejects_stale_replay(self):
        self.store.update_item(self.gun['uniq'], ammo_type=6176, ammo_count=9)
        stale = self.store.item(self.gun['uniq'])
        self.s.inv.use_unload(dict(obj=inventory.oid_of(self.gun)))
        self.assertEqual(self.store.item(self.gun['uniq'])['ammo_count'], 0)
        self.assertEqual(sum(r['count'] for r in self.inv_rows() if r['type_id']==6176), 9)
        with self.assertRaises(ValueError):
            self.s.inv.eject(stale)
        self.assertEqual(sum(r['count'] for r in self.inv_rows() if r['type_id']==6176), 9)
        self.assertEqual(self.f.ap, 100)

    async def test_replacing_loaded_sb_with_legal_ammunition_keeps_old_rounds_once(self):
        self.store.update_item(self.gun['uniq'], ammo_type=6176, ammo_count=9)
        saved = self.start()
        self.invoke(saved)
        clip = items.params_of(self.gun['type_id'])['clip_size']
        self.assertEqual(self.resources(), (clip, 50-clip, 100-items.params_of(self.gun['type_id'])['reload_cost']))
        self.assertEqual(sum(r['count'] for r in self.inv_rows() if r['type_id']==6176), 9)
        self.invoke(saved)
        self.assertEqual(sum(r['count'] for r in self.inv_rows() if r['type_id']==6176), 9)

    async def test_failed_ejection_rolls_back_without_emptying_the_magazine(self):
        self.store.update_item(self.gun['uniq'], ammo_type=6176, ammo_count=9)
        before = self.inv_rows()
        with patch.object(self.store, 'update_item', side_effect=RuntimeError('injected failure')):
            with self.assertRaises(RuntimeError):
                self.s.inv.eject(self.store.item(self.gun['uniq']))
        self.assertEqual(self.inv_rows(), before)


if __name__ == '__main__':
    run_cases(AmmunitionRules, AmmunitionReload)
