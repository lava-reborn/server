import math
import unittest
from unittest.mock import patch

import new_year as ny
from ny27_patrol import CORNERS, Frost, Hero, Patrol, boss_pool, position, target


class PatrolTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(ny.os.environ, {'LAVA_NY27_PATROL': '1'}))
        self.p = Patrol()
        self.party = [Hero(i, i, 10, 10 + i % 3, *CORNERS[0], True) for i in range(1, 6)]

    def test_route(self):
        self.assertEqual([position(t)[:2] for t in (0, 85, 150, 235)], list(CORNERS))
        points = [position(t)[:2] for t in range(300)] + [CORNERS[0]]
        steps = [math.dist(a, b) for a, b in zip(points, points[1:])]
        self.assertAlmostEqual(sum(steps), 48)
        self.assertEqual(steps.count(0), 60)
        self.assertIsNone(self.p.tick(ny.OPEN + 300))
        self.assertEqual(self.p.tick(ny.OPEN + 600)[:2], CORNERS[0])

    def test_reservation_and_lock(self):
        t = ny.OPEN
        leader = self.party[0]
        self.assertTrue(self.p.contact(t, leader))
        self.assertFalse(self.p.contact(t, self.party[1]))
        self.assertFalse(self.p.start_fight(t, self.party[:2]))
        self.assertFalse(self.p.start_fight(t, [leader] * 3))
        self.assertFalse(self.p.start_fight(t, self.party[:2] + [Hero(9, 9, 10, 18, *CORNERS[0], True)]))
        self.assertTrue(self.p.start_fight(t + 29, self.party))
        self.assertIsNone(self.p.tick(t + 601))
        self.p.finish(t + 700)
        self.assertIsNone(self.p.tick(t + 701))
        self.assertTrue(self.p.tick(t + 1200))

    def test_timeout_and_closing(self):
        leader = self.party[0]
        self.assertTrue(self.p.contact(ny.OPEN, leader))
        self.assertFalse(self.p.start_fight(ny.OPEN + 30, self.party))
        self.assertFalse(self.p.contact(ny.OPEN + 31, leader))
        self.assertIsNone(self.p.tick(ny.LAST_ENTRY))

    def test_boss(self):
        self.assertEqual([boss_pool(100, n) for n in (3, 4, 5)], [7200, 9000, 10800])
        self.assertEqual(target(1, {1: 100, 2: 118}), 1)
        self.assertEqual(target(1, {1: 100, 2: 130}), 2)
        self.assertEqual(target(1, {2: 1}), 2)
        self.assertIsNone(target(1, {}))
        f = Frost()
        self.assertTrue(f.speak(0, 'Поймали!'))
        self.assertIsNone(f.speak(10, 'Поймали!'))
        self.assertEqual(f.action(11, 70)[1][0], 'red')
        self.assertEqual(f.action(13, 69)[0], 'wait')
        self.assertEqual(f.action(14, 65), ('wave', .35))
        self.assertEqual(f.action(15, 55), ('attack', .25))
        self.assertEqual(f.action(16, 34)[0], 'warn')
        self.assertEqual(f.action(17, 0)[0], 'yield')


if __name__ == '__main__':
    from testkit import run_cases
    run_cases(PatrolTest)
