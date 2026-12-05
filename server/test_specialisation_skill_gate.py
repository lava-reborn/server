"""Legacy specialisations keep progress but cannot bank XP below their skill gate."""
import copy
import unittest
import accounts
import combat
import progression as p
from types import SimpleNamespace as NS
from testkit import run_cases


class SpecialisationSkillGate(unittest.TestCase):
    def test_native_combat_credit_keeps_parent_xp_but_not_legacy_machinegun_xp(self):
        ch=p.Character();ch.set_skill(p.SHOOTING,8);ch.set_spec(6,0)
        fighter=combat.Fighter.__new__(combat.Fighter)
        fighter.sess=NS(character=lambda:ch)
        fighter.stats_changed=lambda changed:None
        target=NS(stats=NS(role='mob'))
        fighter.credit_xp(p.SHOOTING,6,1,target,reward=10.5)
        self.assertEqual(ch.skill[p.SHOOTING][1],10)
        self.assertEqual(ch.spec[6][:2],[0,0])
        self.assertNotIn(('spec',6),ch.xp_carry)
        ch.set_skill(p.SHOOTING,13)
        fighter.credit_xp(p.SHOOTING,6,1,target,reward=10.5)
        self.assertEqual(ch.spec[6][:2],[0,10])
        self.assertEqual(ch.xp_carry[('spec',6)],.5)

    def test_all_firearm_thresholds_block_natural_xp_and_fractional_carry(self):
        for index in range(2,8):
            minimum=p.SPEC_MIN_SKILL[index]
            for premium in (0,1,2):
                with self.subTest(spec=index,premium=premium):
                    ch=p.Character();ch.set_skill(p.SHOOTING,minimum-1)
                    ch.set_spec(index,3);ch.spec[index][1]=123
                    ch.premium=premium;ch.xp_carry[('spec',index)]=.75
                    before=copy.deepcopy((ch.spec,ch.attrib,ch.xp_carry))
                    ch.gain_spec_xp(index,100000000)
                    self.assertEqual(ch.carry_spec_xp(index,.9),0)
                    self.assertEqual((ch.spec,ch.attrib,ch.xp_carry),before)
                    # Combat and other split actions keep the full parent award.
                    changed=ch.gain_xp(p.SHOOTING,1,spec_idx=index,premium=False)
                    self.assertEqual(changed['specs'],set())
                    self.assertEqual(ch.spec,before[0])
                    self.assertEqual(ch.skill[p.SHOOTING][1],1)
                    ch.set_skill(p.SHOOTING,minimum)
                    self.assertEqual(ch.carry_spec_xp(index,.5),1)
                    ch.gain_spec_xp(index,100,premium=False)
                    self.assertEqual(ch.spec[index][:2],[3,223])

    def test_threshold_crossing_does_not_split_the_last_prethreshold_award(self):
        ch=p.Character();ch.set_spec(2,0)
        changed=ch.gain_xp(p.SHOOTING,100,spec_idx=2,premium=False)
        self.assertEqual(ch.skill[p.SHOOTING][:2],[1,0])
        self.assertEqual(ch.spec[2][:2],[0,0]);self.assertFalse(changed['specs'])
        ch.gain_xp(p.SHOOTING,100,spec_idx=2,premium=False)
        self.assertEqual(ch.skill[p.SHOOTING][:2],[1,50])
        self.assertEqual(ch.spec[2][:2],[0,50])

    def test_effective_parent_skill_matches_learning_rule_and_admin_adjustment_stays_explicit(self):
        ch=p.Character();ch.set_skill(p.SHOOTING,12);ch.set_spec(6,0)
        ch.bonus_skills[p.SHOOTING]=1
        self.assertTrue(ch.spec_skill_ready(6))
        ch.gain_spec_xp(6,100,premium=False)
        self.assertEqual(ch.spec[6][1],100)
        ch.bonus_skills[p.SHOOTING]=0
        ch.gain_spec_xp(6,100,premium=False)
        self.assertEqual(ch.spec[6][1],100)
        ch.add_spec_xp(6,100)
        self.assertEqual(ch.spec[6][1],200)

    def test_legacy_progress_survives_storage_and_reload_without_new_xp(self):
        store=accounts.Store(':memory:');self.addCleanup(store.close)
        account,_=store.register('legacy-spec-gate','secret')
        cid,_=store.create_character(account,'LegacyGate',0,'1')
        ch=p.Character.load(store,cid);ch.set_spec(6,4);ch.spec[6][1]=321
        ch.save(store);before=store.load_stats(cid)
        for _ in range(2):
            ch=p.Character.load(store,cid)
            ch.gain_spec_xp(6,999999,premium=False);ch.save(store)
            self.assertEqual(store.load_stats(cid),before)


if __name__=='__main__':run_cases(SpecialisationSkillGate)
