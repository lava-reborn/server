"""Statue probability through the actual corpse-loot integration."""
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import bosses
import barter
import combat
import gold_trade
import items
import mail
import quests
import cthulhu
import mob_equipment_loot
import mobs
import transmutation as tm
from testkit import run_cases


class TransmutationLoot(unittest.TestCase):
    def test_all_five_figures_are_personal_quest_items_from_chiefs(self):
        expected = (4167, 4302, 4790, 4791, 4792)
        self.assertEqual(tm.FIGURES, expected)
        self.assertEqual(items.TRANSMUTATION_FIGURES, frozenset(expected))
        self.assertEqual([(t, n) for t, n, _sources in quests.QUESTS[tm.TRANSMUTATION].objs],
                         [(t, 1) for t in expected] + [(5268, 10)])
        for type_id in expected:
            with self.subTest(type_id=type_id):
                params = items.params_of(type_id)
                self.assertEqual(items.root_of(type_id), items.TRASH)
                self.assertEqual((params['quest'], params['exchang'],
                                  params['cost'], params['g_cost']), (1, 0, 500, 0))
                self.assertFalse(barter.tradable(type_id))
                self.assertFalse(mail.postable(type_id))
                self.assertFalse(gold_trade.auctionable(type_id))
                self.assertFalse(combat.drops_on_death(type_id))
                self.assertEqual(gold_trade.afro_sale_unit(type_id, params), 0)
                self.assertTrue(quests.not_on_ground(type_id))

    def test_scanner_cap_has_no_additional_gap_or_quantity_multiplier(self):
        st=mobs.stats(1929)
        with patch.object(mobs,'carried',return_value=[]), \
             patch.object(mobs,'roll_table',return_value=[]), \
             patch.object(mobs,'quest_roll',return_value=[]), \
             patch.object(bosses,'blueprint_for',return_value=None), \
             patch.object(mob_equipment_loot,'roll',return_value=[]), \
             patch.object(cthulhu,'loot',return_value=[]):
            for gap in (.25,.9,1,1.3):
                for scanner in (1,1.5,2,3):
                    threshold=.25*min(2,scanner)
                    for draw,expected in ((threshold-1e-8,[(tm.FIGURES[0],1)]),(threshold,[])):
                        rng=NS(random=lambda:draw,choice=lambda values:values[0])
                        with self.subTest(gap=gap,scanner=scanner,draw=draw):
                            self.assertEqual(mobs.loot_for(st,rng,killer_level=st.level,
                                loc_id=100,multiplier=gap*scanner,gold_multiplier=gap,
                                scanner_multiplier=scanner),expected)
    def test_grey_and_coastal_gates_still_refuse_statues(self):
        st=mobs.stats(1929)
        rng=NS(random=lambda:0,choice=lambda values:values[0])
        self.assertEqual(mobs.loot_for(st,rng,killer_level=st.level+5,loc_id=100,
            multiplier=0,gold_multiplier=0,scanner_multiplier=3),[])
        with patch('coasts.without_loot',return_value=True):
            self.assertEqual(mobs.loot_for(st,rng,loc_id=100,scanner_multiplier=3),[])


if __name__=='__main__':run_cases(TransmutationLoot)
