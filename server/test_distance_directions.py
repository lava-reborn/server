"""Independent eight-direction regressions for the approved ordinary rays."""
import math
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import battle_balance
import combat
import mobs
from test_distance_shots import DistanceShots
from testkit import run_cases


class DistanceDirections(unittest.TestCase):
    prepared = DistanceShots.prepared
    DIRECTIONS = ((1, 0), (1, 2), (0, 2), (-1, 2),
                  (-1, 0), (-1, -2), (0, -2), (1, -2))

    def room(self, dx, dy, steps, reverse=False):
        width, height = 160, 160
        origin = 80 * width + 80
        end = origin + steps * dx + steps * dy * width
        if reverse:
            origin, end = end, origin
            dx, dy = -dx, -dy
        rc = combat.RoomCombat.__new__(combat.RoomCombat)
        rc.room = NS(loc=NS(width=width, height=height, obstacles=set()))
        shooter = NS(cell=origin, is_player=True)
        body = Mock(cell=end, is_player=False, sp_now=lambda:10000)
        rc.ranged_critical = lambda *_:False
        rc.bullet_damage = lambda _s,_t,_w,h,sp,_c,left:(h,min(sp,left))
        return rc, shooter, body, dx + dy * width

    def check_sample(self, rc, shooter, body, weapon, sample, aim, targeted):
        rc.bodies = lambda *_:({} if targeted else {body.cell:body})
        with patch.object(combat, 'bullet_offset', return_value=sample), \
             patch.object(combat.holdings, 'defender_friendly', return_value=False), \
             patch.object(combat, 'roll', side_effect=AssertionError('second accuracy roll')):
            pairs, struck = rc.resolve(shooter, body if targeted else None, aim, weapon, 1)
        self.assertEqual(len(pairs), 1)
        return body in struck

    def test_eight_directions_reverse_and_free_aim_before_on_beyond(self):
        for dx, dy in self.DIRECTIONS:
            unit = math.hypot(dx, dy * mobs.ROW_H)
            for steps in (2, 6, int(20 / unit)):
                for reverse in (False, True):
                    for spec in (0, 5):
                        weapon = self.prepared(spec=spec)
                        rc, shooter, body, delta = self.room(dx, dy, steps, reverse)
                        distance = mobs.hex_distance(shooter.cell, body.cell, rc.room.loc.width)
                        chance = combat.weapon_hit_probability(weapon, distance)
                        for quantile, expected in ((chance-.0001, True), (chance+.0001, False)):
                            for sign in (-1, 1):
                                with self.subTest(dx=dx,dy=dy,steps=steps,reverse=reverse,
                                                  spec=spec,quantile=quantile,sign=sign):
                                    answers = []
                                    for targeted, aim in ((True,body.cell),
                                            (False,shooter.cell+delta), (False,body.cell),
                                            (False,shooter.cell+(steps+8)*delta)):
                                        answers.append(self.check_sample(rc,shooter,body,weapon,
                                                                        sign*quantile/2,aim,targeted))
                                    self.assertEqual(answers, [expected]*4,
                                        (dx,dy,steps,reverse,spec,sign,distance,chance,quantile))

    def test_zero_distance_target_and_ground_are_finite_and_do_not_hit_other_cells(self):
        weapon = self.prepared()
        rc, shooter, body, delta = self.room(1,0,0)
        chance = combat.weapon_hit_probability(weapon, 0)
        for sample, expected in ((0,True), ((chance-.0001)/2,True), ((chance+.0001)/2,False)):
            self.assertEqual(self.check_sample(rc,shooter,body,weapon,sample,body.cell,True),expected)
            self.assertFalse(self.check_sample(rc,shooter,body,weapon,sample,shooter.cell,False))

    def test_actual_rays_keep_walls_authoritative_in_eight_directions(self):
        weapon = self.prepared()
        for dx,dy in self.DIRECTIONS:
            for reverse in (False,True):
                rc,shooter,body,delta = self.room(dx,dy,6,reverse)
                rc.room.loc.obstacles.add(shooter.cell+delta*3)
                for targeted in (False,True):
                    self.assertFalse(self.check_sample(rc,shooter,body,weapon,0,body.cell,targeted))

    def test_default_native_weapon_does_not_invert_curve_or_reduce_distance_damage(self):
        native = self.prepared()._replace(accuracy_curve=None, hit_cap=1., cone=0.)
        self.assertIsNone(native.accuracy_curve)
        for distance in (2,15,20):
            rc,shooter,body,_ = self.room(1,0,distance)
            rc.bodies = lambda *_:{}
            with patch.object(combat, 'bullet_offset', return_value=0.), \
                 patch.object(combat.weapon_accuracy, 'ray_offset', side_effect=AssertionError('native ray changed')), \
                 patch.object(combat.holdings, 'defender_friendly', return_value=False):
                _,struck = rc.resolve(shooter,body,body.cell,native,1)
            self.assertEqual(struck[body][:2],[100,0])

    def test_optimal_boundary_rounding_preserves_damage_and_critical_opt_flag(self):
        # Exact hex geometry at 10/15m, with three real floating-point tails.
        for origin,end in ((4400,6808),(2800,4405),(6320,7925)):
            rc,shooter,body,_ = self.room(1,0,1)
            shooter.cell,body.cell = origin,end
            weapon = self.prepared()._replace(dmin=50,dmax=100)
            rc.bodies = lambda *_:{}
            critical = Mock(return_value=False)
            rc.ranged_critical = critical
            with patch.object(combat,'bullet_offset',return_value=0.), \
                 patch.object(combat.RNG,'randint',side_effect=lambda low,high:low), \
                 patch.object(combat.holdings,'defender_friendly',return_value=False):
                _,struck = rc.resolve(shooter,body,body.cell,weapon,1)
            self.assertEqual(struck[body][:2],[75,0],(origin,end))
            self.assertTrue(critical.call_args.args[-1],(origin,end))


if __name__ == '__main__':
    run_cases(DistanceDirections)
