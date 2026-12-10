"""Foliage crossings are continuous and do not depend on the shooting side."""
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import combat
import foliage
import mobs
from testkit import run_cases
import world
from test_bush_ballistics import Body


class BushDirectionality(unittest.TestCase):
    WIDTH = 40
    CENTER = 820

    def scene(self, bushes=(), hard=()):
        return NS(width=self.WIDTH, height=40, obstacles=set(bushes)|set(hard),
                  bushes=frozenset(bushes), shoot_over=frozenset())

    def shoot(self, a, b, bushes, hard=(), *, target=True, shots=1, aim=None, offset=0):
        loc=self.scene(bushes, hard)
        body=Body(b)
        shooter=NS(cell=a, is_player=True, character=lambda:NS(level=10))
        rc=object.__new__(combat.RoomCombat)
        rc.room=NS(loc=loc)
        rc.bodies=lambda *_:{b:body}
        rc.ranged_critical=lambda *_:False
        weapon=combat.Weapon(1,100,100,0,40,40,1,0,0,None,None,
                             sdmin=40,sdmax=40)._replace(num_shots=shots)
        with patch.object(combat,'bullet_offset',return_value=offset):
            pairs,struck=rc.resolve(shooter,body if target else None,b if aim is None else aim,weapon,shots)
        return pairs,struck.get(body)

    def test_edge_crossing_has_same_reduction_in_both_directions(self):
        # A half-metre sample hit this one-cell plant from (12,12) but
        # skipped it from (23,25); both rays cross the same cell interior.
        for a,b in ((492,1023),(1023,492)):
            for aimed in (True,False):
                with self.subTest(a=a,b=b,aimed=aimed):
                    _,damage=self.shoot(a,b,{self.CENTER},target=aimed,shots=4)
                    self.assertEqual(damage[:3],[280,112,4])

    def test_center_crossings_at_24_angles_and_both_row_parities(self):
        for center in (820,860):
            cx,cy=mobs.real(center,self.WIDTH)
            for k in range(24):
                angle=math.pi*k/12
                a=mobs.cell_at(cx+7*math.cos(angle),cy+7*math.sin(angle),40,40)
                b=mobs.cell_at(cx-7*math.cos(angle),cy-7*math.sin(angle),40,40)
                with self.subTest(center=center,angle=k*15):
                    _,damage=self.shoot(a,b,{center})
                    self.assertEqual(damage[:3],[70,28,1])

    def test_bush_after_target_stays_harmless_in_both_directions(self):
        for a,b in ((814,818),(826,822)):
            _,damage=self.shoot(a,b,{820})
            self.assertEqual(damage[:3],[100,40,1])

    def test_shooting_out_of_foliage_matches_shooting_into_it_at_every_angle(self):
        for center in (820, 860):
            cx, cy = mobs.real(center, self.WIDTH)
            for k in range(24):
                angle = math.pi * k / 12
                outside = mobs.cell_at(cx + 7 * math.cos(angle), cy + 7 * math.sin(angle), 40, 40)
                for a, b in ((center, outside), (outside, center)):
                    for aimed in (True, False):
                        with self.subTest(center=center, angle=k * 15, origin=a, aimed=aimed):
                            _, damage = self.shoot(a, b, {center}, target=aimed)
                            self.assertEqual(damage[:3], [70, 28, 1])

    def test_vertical_shared_cell_edge_does_not_make_a_hole(self):
        # Odd-row centers x20.5 run along even-row cell20/cell21's shared
        # edge. A continuous length along foliage still counts as cover.
        for a,b in ((540,1100),(1100,540)):
            for bushes in ({820},{821},{820,821}):
                with self.subTest(a=a,b=b,bushes=bushes):
                    _,damage=self.shoot(a,b,bushes)
                    self.assertEqual(damage[:3],[70,28,1])

    def test_bush_behind_off_axis_body_never_protects_it(self):
        # A radial distance to an off-axis center is longer than its
        # position along the bullet ray. The plant is between those two
        # distances, already behind the struck body.
        for aim,offset,body,bush in ((1210,0,767,768),(1030,-.4,578,617)):
            with self.subTest(aim=aim,offset=offset,body=body,bush=bush):
                _,damage=self.shoot(205,body,{bush},target=False,aim=aim,offset=offset)
                self.assertEqual(damage[:3],[100,40,1])

    def test_diagonal_bush_after_target_and_wall_immediately_after_target(self):
        for a,b,behind in ((328,820,861),(861,369,328)):
            with self.subTest(a=a,b=b,behind=behind):
                _,damage=self.shoot(a,b,{behind})
                self.assertEqual(damage[:3],[100,40,1])
        for a,b,bush,wall in ((328,820,656,861),(861,369,533,328)):
            with self.subTest(a=a,b=b,bush=bush,wall=wall):
                _,damage=self.shoot(a,b,{bush},{wall})
                self.assertEqual(damage[:3],[70,28,1])

    def test_multiple_plants_never_stack_reduction(self):
        for a,b in ((810,830),(830,810)):
            _,damage=self.shoot(a,b,{815,820,825},shots=9)
            self.assertEqual(damage[:3],[630,252,9])

    def test_hard_cover_before_and_after_foliage_blocks_both_sides(self):
        for a,b in ((810,830),(830,810)):
            for wall in (815,825):
                pairs,damage=self.shoot(a,b,{820},{wall})
                self.assertIsNone(damage)
                self.assertEqual(pairs,[(('faWall',{'hex':wall}),[])])

    def test_all_approved_model_patterns_and_materials_keep_full_footprints(self):
        for (kind,library,name),profile in foliage.catalogue()[1].items():
            for pattern in profile.footprints:
                for row in (20,21):
                    for material in '234':
                        if any(material not in allowed for _,_,allowed in pattern):
                            continue
                        points={(20+dx+(1 if row%2 and dy%2 else 0),row+dy)
                                for dx,dy,_ in pattern}
                        packed=''.join('%02x%02x%s'%(x,y,material) for x,y in sorted(points))
                        xml=('<location><sprite type="%s" id="%s" front="8080">%02x%02x</sprite>'
                             '<obstacles>%s</obstacles></location>')%(kind,name,20,row,packed)
                        with self.subTest(model=(kind,library,name),row=row,material=material,pattern=pattern):
                            soft=world._bush_cells(xml,{'library':library},40,40)
                            self.assertEqual(soft,frozenset(y*40+x for x,y in points))


if __name__=='__main__':
    run_cases(BushDirectionality)
