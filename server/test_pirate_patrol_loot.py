"""Boss-free Somali patrols retain their native ordinary and equipment loot."""
import unittest
from unittest.mock import patch
from types import SimpleNamespace as NS

import camp_loot
import coasts
import items
import mob_equipment_loot
import mobs
import mortimer
import world
from test_scanner_loot import FixedRandom
from testkit import run_cases


class PiratePatrolLoot(unittest.TestCase):
    def patrols(self):
        return {loc_id:[r['type'] for r in world.placements().get(loc_id,())
                        if r.get('patrol')==132 and str(r['type']) in mobs.TYPES]
                for loc_id,camp in camp_loot._camp_locations().items()
                if camp==132 and loc_id not in (132,133)}

    def test_all_seven_boss_free_patrols_have_eight_eligible_fighters(self):
        patrols=self.patrols()
        self.assertEqual(len(patrols),7)
        for loc_id,types in patrols.items():
            self.assertEqual(len(types),8)
            for type_id in types:
                st=mobs.stats(type_id)
                self.assertEqual(st.role,'mob')
                self.assertFalse(coasts.without_loot(loc_id,type_id))
                self.assertTrue(any(chance>0 for _t,chance,_v in mobs.loot_table(type_id)))
                self.assertTrue(all(options for _kind,options,_chance in mob_equipment_loot.categories(st,loc_id)))

    def test_ordinary_valuable_and_equipment_drop_without_a_boss(self):
        for loc_id,types in self.patrols().items():
            for type_id in types:
                st=mobs.stats(type_id)
                for scanner in (1,3):
                    factor=mobs.loot_level_factor(0)
                    drops=mobs.loot_for(st,FixedRandom(),loc_id=loc_id,killer_level=st.level,
                        multiplier=factor*scanner,gold_multiplier=factor,scanner_multiplier=scanner)
                    self.assertTrue(drops)
                    self.assertTrue(any(mob_equipment_loot.kind_of(t) for t,_n in drops))
                    self.assertTrue(all(not items.acquisition_blocked(t) and
                                        mob_equipment_loot.random_drop_allowed(t) for t,_n in drops))
                # Force a valuable success while failing earlier economic rows;
                # all-success RNG legitimately fills the shared MAX_DROPS first.
                draws=iter(0 if t in mortimer.VALUABLES else 1
                           for t,chance,_v in mobs.loot_table(type_id) if chance<mobs.SURE)
                rng=NS(random=lambda:next(draws,1),choice=lambda values:values[0])
                valued=mobs.roll_table(type_id,rng,.9,gold_multiplier=.9)
                self.assertTrue(any(t in mortimer.VALUABLES for t,_n in valued))

    def test_same_type_does_not_lose_its_table_on_a_boss_free_location(self):
        for loc_id,types in self.patrols().items():
            for type_id in types:
                st=mobs.stats(type_id)
                def loot(place):
                    return mobs.loot_for(st,FixedRandom(),loc_id=place,killer_level=st.level,
                        multiplier=.9,gold_multiplier=.9,scanner_multiplier=1)
                # The same economic drops, plus the patrol-only magazine roll.
                self.assertCountEqual(loot(loc_id), loot(132) + [(420, 1)])


if __name__=='__main__':run_cases(PiratePatrolLoot)
