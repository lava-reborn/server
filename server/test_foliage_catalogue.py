"""Approved catalogue aliases pass bullets; excluded or unknown scenery does not."""
import unittest

import foliage
import world
from testkit import run_cases


class FoliageCatalogue(unittest.TestCase):
    def scene(self, kind='lib', library='Noob_Zone_Nord', name='plant1.png', extra='', codes='0a0a2'):
        return ('<location width="20" height="20" library="%s">'
                '<sprite type="%s" id="%s" front="8080">0a0a</sprite>%s'
                '<obstacles>%s</obstacles></location>' % (library, kind, name, extra, codes))

    def cells(self, txt, library='Noob_Zone_Nord'):
        return world._bush_cells(txt, {'library': library}, 20, 20)

    def test_new_low_plant_and_its_exact_alias_are_cover(self):
        for name in ('plant1.png', 'plant4.png'):
            self.assertEqual(self.cells(self.scene(name=name)), frozenset({210}))
        self.assertEqual(self.cells(self.scene(library='future_library'), 'future_library'), frozenset())

    def test_unobstructed_plant_decoration_has_cover_without_adding_movement_obstacles(self):
        self.assertEqual(self.cells(self.scene(codes='')),frozenset({210}))
        # A solid wall under the same model cannot become soft decoration.
        self.assertFalse(self.cells(self.scene(codes='0a0af')))

    def test_same_image_external_alias_is_now_recognised(self):
        codes='090920a092090a20a0a30b0a2090b20a0b2'
        for name in ('LN_plant32.png', 'LN_plant32'):
            txt=self.scene('ext', 'Desert', name, codes=codes)
            self.assertEqual(self.cells(txt, 'Desert'), frozenset({189,190,209,210,211,229,230}))

    def test_excluded_composites_and_palms_keep_priority(self):
        for kind,library,name in (('lib','Nubia camp','kamni-kust.png'),
                                  ('lib','Kerma_Coast','plant05c5.png'),
                                  ('ext','','LN_plant29.png'),
                                  ('ext','','LN_CornPlant.png')):
            extra='<sprite type="%s" id="%s" front="8080">0a0a</sprite>' % (kind,name)
            base=self.scene('ext',library,'LN_plant32.png',extra,
                            '090920a092090a20a0a30b0a2090b20a0b2')
            self.assertFalse(self.cells(base,library))

    def test_duplicate_wall_or_nonvegetation_material_stays_hard(self):
        for codes in ('0a0af','0a0a1','0a0a20a0af'):
            self.assertFalse(self.cells(self.scene(codes=codes)))

    def test_only_the_approved_156_keys_are_enabled(self):
        share,models=foliage.catalogue()
        self.assertEqual(share,.7)
        self.assertEqual(len(models),156)
        self.assertNotIn(('lib','Graveyards_Ghost','LN_plant18.png'),models)
        self.assertNotIn(('lib','Coast','plantgroup.png'),models)
        self.assertIn(('lib','TrueSandDesert','.png'),models)
        self.assertIn(('lib','Dongola','8.png'),models)


if __name__=='__main__':
    run_cases(FoliageCatalogue)
