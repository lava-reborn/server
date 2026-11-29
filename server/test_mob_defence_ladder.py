"""The approved world-mob defence update does not change XP, weapons or site copies."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS

import battle_balance as balance
import mobs
from testkit import run_cases


class MobDefenceLadder(unittest.TestCase):
    def old_stats(self, type_id):
        with patch.object(balance,'ordinary_mob_defence',return_value={}):
            return mobs.MobStats(type_id)

    def test_hp_targets_preserve_stamina_and_all_attack_budgets(self):
        for type_id,hp in ((399,400),(403,430),(769,460),(773,490)):
            before=self.old_stats(type_id);after=mobs.MobStats(type_id)
            with self.subTest(level=after.level):
                self.assertEqual(before.hp_max,376)
                self.assertEqual(after.hp_max,hp)
                for name in ('sp_max','armor','xp_pool','xp_mult','weapon_type_id','balanced_modes','dmg_min','dmg_max','shots','range','attack_ap','attack_time','crit','crit_evade'):
                    self.assertEqual(getattr(after,name,None),getattr(before,name,None),name)

    def test_armour_changes_only_at_11_and_12_without_changing_hp(self):
        for type_id,expected in ((173,68.2),(179,94.05)):
            before=self.old_stats(type_id);after=mobs.MobStats(type_id)
            self.assertAlmostEqual(after.armor,expected)
            self.assertAlmostEqual(after.armor,before.armor*1.1)
            self.assertEqual((after.hp_max,after.sp_max,getattr(after,'balanced_modes',None)),
                             (before.hp_max,before.sp_max,getattr(before,'balanced_modes',None)))
        for type_id in (191,399,403,769,773,98):
            self.assertEqual(mobs.MobStats(type_id).armor,self.old_stats(type_id).armor)

    def test_armour_buff_cannot_raise_the_room_boss_defence_ceiling(self):
        for type_id,old_armor,new_armor in ((173,62,68.2),(179,85.5,94.05)):
            with self.subTest(type_id=type_id):
                defender=mobs.MobStats(type_id)
                boss=NS(stats=NS(role='boss'),type_id=269)
                room=NS(mobs={1:NS(stats=defender),2:boss})
                with patch.object(balance,'world_boss_damage_references',return_value={269:None}):
                    balance.prepare_world_boss_defence(room)
                self.assertEqual(boss._world_boss_defence_ceiling[1],old_armor)
                self.assertAlmostEqual(defender.armor,new_armor)

    def test_site_defenders_bosses_and_crocodiles_keep_their_previous_stats(self):
        for type_id in (269,1706,98):
            after=mobs.MobStats(type_id);before=self.old_stats(type_id)
            self.assertEqual((after.hp_max,after.sp_max,after.armor),
                             (before.hp_max,before.sp_max,before.armor))
        for type_id in (173,399,769):
            after=mobs.MobStats(type_id,balanced=False)
            before=mobs.MobStats(type_id,balanced=False)
            balance.configure_mob(after,site=True)
            with patch.object(balance,'ordinary_mob_defence',return_value={}):
                balance.configure_mob(before,site=True)
            self.assertEqual((after.hp_max,after.sp_max,after.armor,getattr(after,'balanced_modes',None)),
                             (before.hp_max,before.sp_max,before.armor,getattr(before,'balanced_modes',None)))


if __name__=='__main__':
    run_cases(MobDefenceLadder)
