"""Only the two approved quest scenes may add their exact native actors."""
import copy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
import audit_boundary_population as audit
from testkit import run_cases


class QuestScenePopulationPolicy(unittest.TestCase):
    def fixtures(self):
        return (
            ('5873,2010', dict(id=48113626, template=136, source_location=136,
                               allowed_exits=['E', 'S']), [(4192, 800, 0)]),
            ('5912,1993', dict(id=48433097, template=134, source_location=134,
                               allowed_exits=['N', 'E', 'S', 'W']),
             [(1882, 802, 0), (2921, 802, 0), (3024, 802, 0), (3225, 802, 0),
              (3635, 802, 0), (3744, 801, 0), (3814, 802, 0), (3913, 802, 0),
              (4561, 802, 0), (4766, 802, 0), (5230, 802, 0), (6036, 802, 0),
              (6755, 802, 0)]),
        )

    def test_native_rosters_are_approved_at_the_two_exact_coordinates(self):
        for key, record, actors in self.fixtures():
            with self.subTest(cell=key):
                self.assertTrue(audit.restored_quest_scene(key, record, reversed(actors)))

    def test_same_actors_at_another_coordinate_or_scene_are_refused(self):
        for key, record, actors in self.fixtures():
            self.assertFalse(audit.restored_quest_scene('5874,2010', record, actors))
            for field in ('id', 'template', 'source_location'):
                changed = dict(record)
                changed[field] += 1
                self.assertFalse(audit.restored_quest_scene(key, changed, actors), field)
            changed = dict(record, allowed_exits=['N'])
            self.assertFalse(audit.restored_quest_scene(key, changed, actors))

    def test_missing_extra_shifted_or_reclassified_actor_is_refused(self):
        for key, record, actors in self.fixtures():
            changed = copy.copy(actors)
            hex_cell, kind, root = changed[0]
            for wrong in (actors[:-1], actors + [actors[0]], actors + [(2000, 2100, 4)],
                          [(hex_cell + 1, kind, root)] + actors[1:],
                          [(hex_cell, kind, root + 1)] + actors[1:]):
                self.assertFalse(audit.restored_quest_scene(key, record, wrong))


if __name__ == '__main__':
    run_cases(QuestScenePopulationPolicy)
