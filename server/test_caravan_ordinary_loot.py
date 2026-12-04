"""Same-level ordinary economics through the real caravan loot pipeline."""
import copy
import json
from pathlib import Path
import random
import unittest
from unittest.mock import patch

import caravan_loot
import caravans
import cthulhu
import items
import loot_rules
import maghrib_tokens
import mob_equipment_loot as equipment
import mobs
import transmutation
from testkit import run_cases


class OneRoll:
    def __init__(self,index,point):
        self.index,self.point,self.current=index,point,0
    def random(self):
        value=self.point if self.current==self.index else .999999
        self.current+=1
        return value


class AllHits:
    def random(self):return 0.


class CaravanOrdinaryLoot(unittest.TestCase):
    def test_only_active_humanoids_reuse_real_same_level_economic_rows(self):
        active={t for camel,guards,chief in caravans.KINDS.values() for t in (*guards,chief)}
        self.assertEqual(len(active),16)
        self.assertEqual(set(caravan_loot.ORDINARY_LOOT_SOURCES),active)
        records=loot_rules.records()
        raw=json.loads((Path(mobs.__file__).resolve().parents[1]/'data/loot_rebalance.json').read_text(encoding='utf-8'))['by_type']
        self.assertEqual(set(records),{int(k) for k in raw}|active)
        for tid,rows in raw.items():
            self.assertEqual(records[int(tid)],rows)
        for target,source in caravan_loot.ORDINARY_LOOT_SOURCES.items():
            self.assertEqual(mobs.stats(target).level,mobs.stats(source).level)
            self.assertEqual(records[target],records[source])
            self.assertIsNot(records[target],records[source])
            self.assertTrue(records[target])
            for a,b in zip(records[target],records[source]):
                self.assertIsNot(a,b)
                self.assertTrue(loot_rules.economic(a['type']))
                self.assertFalse(items.params_of(a['type']).get('quest'))
                self.assertIsNone(equipment.kind_of(a['type']))

    def test_native_six_percent_row_is_replaced_not_added_as_an_extra_roll(self):
        for target,source in caravan_loot.ORDINARY_LOOT_SOURCES.items():
            expected=sorted((r['type'],r['chance'],r['valuable']) for r in loot_rules.records()[source])
            economic=sorted(row for row in mobs.loot_table(target) if loot_rules.economic(row[0]))
            self.assertEqual(economic,expected)
            self.assertEqual(len(economic),len({t for t,c,v in economic}))
            for scanner in (1,3):
                self.assertEqual(len(mobs.roll_table(target,AllHits(),multiplier=.9*scanner,
                    gold_multiplier=.9,scanner_multiplier=scanner)),mobs.MAX_DROPS)

    def test_scanner_rare_chances_are_exactly_capped_at_twice_with_one_pool(self):
        for target in caravan_loot.ORDINARY_LOOT_SOURCES:
            rows=mobs.loot_table(target)
            for i,(tid,chance,valuable) in enumerate(rows):
                self.assertTrue(valuable)
                self.assertLess(chance,.5)
                midpoint=chance*1.5
                self.assertNotIn((tid,1),mobs.roll_table(target,OneRoll(i,midpoint),multiplier=1,scanner_multiplier=1))
                self.assertEqual(mobs.roll_table(target,OneRoll(i,midpoint),multiplier=3,scanner_multiplier=3),[(tid,1)])
                self.assertEqual(mobs.roll_table(target,OneRoll(i,2*chance),multiplier=3,scanner_multiplier=3),[])

    def test_real_pipeline_keeps_single_equipment_and_collection_paths(self):
        tokens={maghrib_tokens.ORDINARY,maghrib_tokens.FESTIVAL}
        for target in caravan_loot.ORDINARY_LOOT_SOURCES:
            st=mobs.stats(target)
            for scanner in (1,3):
                for seed in range(20):
                    with patch.object(equipment,'roll',wraps=equipment.roll) as eq,patch.object(cthulhu,'loot',wraps=cthulhu.loot) as pages,patch.object(transmutation,'loot',wraps=transmutation.loot) as figures:
                        loot=mobs.loot_for(st,random.Random(seed),loc_id=100,killer_level=st.level,
                            multiplier=.9*scanner,gold_multiplier=.9,scanner_multiplier=scanner)
                    eq.assert_called_once()
                    pages.assert_called_once()
                    figures.assert_called_once()
                    self.assertLessEqual(sum(1 for tid,n in loot if equipment.kind_of(tid) is not None),1)
                    self.assertFalse(tokens & {tid for tid,n in loot})
                    # The separately agreed personal statues may be quest
                    # flagged; the copied ordinary pool itself never is.
                    self.assertFalse(any(items.params_of(tid).get('quest')
                        for tid,n in loot if tid not in transmutation.FIGURES))
                    self.assertLessEqual(sum(n for tid,n in loot if tid in cthulhu.PAGES),1)
                    self.assertEqual(sum(n for tid,n in loot if tid==cthulhu.CLASP),int(target in cthulhu.CHIEFS))
                    self.assertLessEqual(sum(n for tid,n in loot if tid in transmutation.FIGURES),1)

    def test_carried_quantity_is_native_once_and_grey_gate_still_blocks(self):
        for target in caravan_loot.ORDINARY_LOOT_SOURCES:
            st=mobs.stats(target)
            for scanner in (1,3):
                carried=mobs.carried(st,random.Random(29))
                loot=mobs.loot_for(st,random.Random(29),loc_id=100,killer_level=st.level,
                    multiplier=.9*scanner,gold_multiplier=.9,scanner_multiplier=scanner)
                for tid,n in carried:
                    self.assertEqual(sum(count for t,count in loot if t==tid),int(n*items.scanner_quantity_multiplier(tid,scanner)))
            self.assertEqual(mobs.loot_for(st,random.Random(0),loc_id=100,killer_level=st.level+5,multiplier=3,scanner_multiplier=3),[])


if __name__=='__main__':run_cases(CaravanOrdinaryLoot)
