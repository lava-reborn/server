"""Real player defences are local to one pull; RNG and mutable stamina stay live."""
from unittest.mock import patch
import unittest

import battle_balance
import combat
import inventory
import items
import progression
import sets
from test_release_battle import BattleFixes
from testkit import run_cases


class CombatDefenceCache(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BattleFixes.asyncSetUp
    asyncTearDown = BattleFixes.asyncTearDown

    def gun(self, spec=6):
        return combat.Weapon(7, 50, 100, 1, 20, 20, 0, 0, 25,
                             progression.SHOOTING, spec)

    async def test_defence_is_reused_per_pull_and_refreshed_after_gear_damage(self):
        a, b, _ = self.players
        target = b.combat
        self.rc.room.loc.obstacles.clear()
        a.pos, b.pos = 0, 1
        helm = b.inv.create(sets.SETS[11002]['members']['helm'], slot=inventory.HEAD)
        b.inv.refresh_gear(push=False)
        with patch.object(target,'armor',wraps=target.armor) as armour, \
                patch.object(target,'crit_evade_ranged',wraps=target.crit_evade_ranged) as evade, \
                patch.object(combat,'bullet_offset',return_value=0):
            self.rc.resolve(a.combat,target,1,self.gun(),7)
            self.assertEqual((armour.call_count,evade.call_count),(1,1))
            self.assertIsNone(self.rc._ranged_defences)
            self.store.update_item(helm['uniq'],brk=0)
            self.rc.resolve(a.combat,target,1,self.gun(),7)
            self.assertEqual((armour.call_count,evade.call_count),(2,2))

    async def test_cached_and_uncached_resolutions_preserve_every_pellet_and_rng(self):
        a, b, _ = self.players
        a.pos, b.pos = 0, 1
        b.char.set_skill(progression.SHOOTING,18)
        for slot, kind in zip(inventory.SET_SLOTS,sets.SETS[11002]['members'].values()):
            b.inv.create(kind,slot=slot)
        b.inv.refresh_gear(push=False)
        before = list(self.store.db.raw.iterdump())
        for spec in (2,3,4,5,6,7):
            for stamina in (0,20,1000):
                for seed in range(20):
                    with self.subTest(spec=spec,stamina=stamina,seed=seed):
                        b.char.sp = stamina
                        weapon = self.gun(spec)
                        combat.RNG.seed(seed)
                        expected = self.rc.resolve(a.combat,b.combat,1,weapon,7)
                        expected_rng = combat.RNG.getstate()
                        combat.RNG.seed(seed)
                        with patch.object(self.rc,'ranged_defence',return_value=None):
                            actual = self.rc.resolve(a.combat,b.combat,1,weapon,7)
                        self.assertEqual(actual,expected)
                        self.assertEqual(combat.RNG.getstate(),expected_rng)
                        self.assertIsNone(self.rc._ranged_defences)
        self.assertEqual(list(self.store.db.raw.iterdump()),before)

    async def test_entitlement_edge_starts_a_fresh_defence_without_extending_p_status(self):
        target = self.players[0].combat
        self.rc._ranged_defences = {}
        self.addCleanup(setattr,self.rc,'_ranged_defences',None)
        with patch.object(target.character(),'premium_level',side_effect=(1,1,0)), \
                patch.object(target,'armor',side_effect=(100,10)):
            values = [battle_balance._defence_value(target,'armor',self.rc.ranged_defence(target))
                      for _ in range(3)]
        self.assertEqual(values,[100,100,10])

    async def test_exception_and_reentrant_resolution_release_and_restore_the_scope(self):
        outer = {object():{}}
        self.rc._ranged_defences = outer
        with patch.object(self.rc,'_resolve',side_effect=ValueError('synthetic failure')):
            with self.assertRaises(ValueError):
                self.rc.resolve(None,None,None,None,None)
        self.assertIs(self.rc._ranged_defences,outer)
        self.rc._ranged_defences = None
        with patch.object(self.rc,'_resolve',side_effect=ValueError('synthetic failure')):
            with self.assertRaises(ValueError):
                self.rc.resolve(None,None,None,None,None)
        self.assertIsNone(self.rc._ranged_defences)

    async def test_native_policies_without_room_context_keep_uncached_damage_and_rng(self):
        # Existing callers also use these policies as pure functions with
        # self=None. A room-local optimization must leave that API valid.
        shooter, target = (p.combat for p in self.players[:2])
        for spec in (6, combat.SPEC_OF_WEAPON[items.RIFLE]):
            weapon = self.gun(spec)
            for stamina in (0, 20, 1000):
                for damage in (50, 100):
                    for critical in (False, True):
                        expected = battle_balance.split(
                            shooter, target, damage, weapon.piercing, critical, stamina, 7,
                            rifle=spec == combat.SPEC_OF_WEAPON[items.RIFLE], ordinary=True)
                        self.assertEqual(combat.RoomCombat.bullet_damage(
                            None, shooter, target, weapon, damage, 7, critical, stamina), expected)
            for optimal in (False, True):
                combat.RNG.seed(713)
                expected = battle_balance.ranged_critical(shooter, target, weapon, optimal, ordinary=True)
                state = combat.RNG.getstate()
                combat.RNG.seed(713)
                self.assertEqual(combat.RoomCombat.ranged_critical(
                    None, shooter, target, weapon, optimal), expected)
                self.assertEqual(combat.RNG.getstate(), state)


if __name__ == '__main__':
    run_cases(CombatDefenceCache)
