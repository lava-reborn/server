"""Approved distance curves drive real rays, damage, cover and range checks."""
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import battle_balance
import combat
import inventory
import items
import progression
from testkit import run_cases


class DistanceShots(unittest.TestCase):
    def prepared(self, spec=5, bonus=0):
        tid, mode = 24989, 2
        params=items.params_of(tid)
        ch=progression.Character()
        ch.set_skill(progression.SHOOTING,16)
        index=combat.SPEC_OF_WEAPON[items.MACHINEGUN]
        ch.set_spec(index,spec)
        ch.bonus_specs[index]=bonus
        native=combat.Weapon(1,100,100,params['opt_range'][mode],params['end_opt_range'][mode],
            params['max_range'][mode],1,
            combat.cone_of(combat.spread_factor(16,combat.spec_or_zero(ch,index)),
                           params['target_size'][mode],1,params['max_range'][mode]),
            0,progression.SHOOTING,index)
        return battle_balance.weapon(native,ch,dict(type_id=tid,cur_mode=mode),{})

    def room(self, distance):
        rc=combat.RoomCombat.__new__(combat.RoomCombat)
        rc.room=NS(loc=NS(width=64,height=16,obstacles=set()))
        shooter=NS(cell=4*64+5,is_player=True)
        body=Mock(cell=shooter.cell+distance,is_player=False,sp_now=lambda:10000)
        rc.ranged_critical=lambda *_:False
        rc.bullet_damage=lambda _s,_t,_w,h,sp,_c,left:(h,min(sp,left))
        return rc,shooter,body

    def test_targeted_quantiles_follow_approved_curve_without_second_accuracy_roll(self):
        for bonus in (0,1):
            weapon=self.prepared(bonus=bonus)
            self.assertIsNotNone(weapon.accuracy_curve)
            for distance in (1,2,12,15,20):
                probability=combat.player_hit_probability(weapon,distance)
                self.assertLess(probability, combat.weapon_hit_probability(weapon,distance))
                for q,expected in ((probability-.0001,True),(probability+.0001,False)):
                    rc,shooter,body=self.room(distance)
                    rc.bodies=lambda *_:{}
                    with patch.object(combat,'bullet_offset',return_value=q/2) as scatter, \
                         patch.object(combat.holdings,'defender_friendly',return_value=False), \
                         patch.object(combat,'roll',side_effect=AssertionError('second accuracy roll')):
                        pairs,struck=rc.resolve(shooter,body,body.cell,weapon,1)
                    self.assertEqual(body in struck,expected,(distance,bonus,q))
                    self.assertEqual(len(pairs),1)
                    scatter.assert_called_once_with(1.,1.)

    def test_free_aim_before_on_and_beyond_body_has_same_distance_accuracy(self):
        samples=200
        for distance in (2,15,20):
            weapon=self.prepared()
            rc,shooter,body=self.room(distance)
            counts=[]
            for target,aim in ((body,body.cell),(None,shooter.cell+1),
                               (None,body.cell),(None,shooter.cell+30)):
                rc.bodies=lambda *_:({} if target is body else {body.cell:body})
                draws=iter((i+.5)/samples-.5 for i in range(samples))
                with patch.object(combat,'bullet_offset',side_effect=lambda *_:next(draws)), \
                     patch.object(combat.holdings,'defender_friendly',return_value=False):
                    counts.append(sum(body in rc.resolve(shooter,target,aim,weapon,1)[1]
                                      for _ in range(samples)))
            expected=combat.player_hit_probability(weapon,distance)
            for count in counts:
                self.assertAlmostEqual(count/samples,expected,delta=.011)
            self.assertLessEqual(max(counts)-min(counts),2)

    def test_range_walls_and_empty_chambers_remain_authoritative(self):
        weapon=self.prepared()
        for distance,wall,live in ((21,False,1),(15,True,1),(15,False,0)):
            rc,shooter,body=self.room(distance)
            rc.bodies=lambda *_:{}
            if wall:rc.room.loc.obstacles.add(shooter.cell+3)
            with patch.object(combat,'bullet_offset',return_value=0), \
                 patch.object(combat.holdings,'defender_friendly',return_value=False):
                pairs,struck=rc.resolve(shooter,body,body.cell,weapon,live)
            self.assertFalse(struck)
            self.assertEqual(len(pairs),weapon.num_shots)

    def test_distance_damage_preserves_optimal_bounds_and_applies_once_after_optimal(self):
        weapon=self.prepared()
        self.assertEqual((weapon.dmin,weapon.dmax),(100,100))
        for distance,expected in ((2,100),(15,100),(20,70)):
            rc,shooter,body=self.room(distance)
            rc.bodies=lambda *_:{}
            with patch.object(combat,'bullet_offset',return_value=0), \
                 patch.object(combat.holdings,'defender_friendly',return_value=False):
                _,struck=rc.resolve(shooter,body,body.cell,weapon,1)
            self.assertEqual(struck[body][:2],[expected,0])


if __name__=='__main__':
    run_cases(DistanceShots)
