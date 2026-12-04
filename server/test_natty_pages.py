"""Passive magazine boundaries and native grey-recovery/ground transactions."""
import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import combat
import inventory
import mobs
import natty_pages as pages
import quests
import rooms
import world
from test_quest_recovery import QuestRecovery
from test_scanner_loot import FixedRandom
from testkit import run_cases


class FixedPages(unittest.TestCase):
    def test_exact_independent_passive_boundaries_and_new_sources(self):
        for source, first, chance in ((259,420,.05),(271,422,.05),(301,424,.05),
                (315,426,.05),(348,428,.05),(362,430,.05),(395,432,.025),(399,434,.025)):
            self.assertEqual(pages.loot(source, FixedRandom(chance-1e-8)), [(first,1),(first+1,1)])
            self.assertEqual(pages.loot(source, FixedRandom(chance)), [])
            self.assertEqual(pages.loot(source, FixedRandom(0), {first}), [(first,1)])
            self.assertEqual(pages.loot(source, FixedRandom(0), set()), [])
        self.assertEqual(pages.loot(279, FixedRandom(0)), [])

    def test_one_fixed_path_no_generic_quest_roll_scanner_or_ordinary_cap(self):
        source=259;st=mobs.stats(source)
        for scanner in (1,3):
            with patch.object(pages,'loot',wraps=pages.loot) as draw:
                found=mobs.loot_for(st,FixedRandom(0),wanted={420,421},killer_level=st.level,
                                    multiplier=scanner,scanner_multiplier=scanner)
            self.assertEqual([(t,n)for t,n in found if t in pages.PAGES],[(420,1),(421,1)])
            self.assertEqual(draw.call_count,1)
        self.assertFalse(set(t for t,n in mobs.quest_roll(source,{420,421},FixedRandom(0))) & pages.PAGES)
        self.assertTrue(all(not(set(t for t,p,v in mobs.loot_table(src)) & pages.PAGES) for src in pages.SOURCES))
        with patch('coasts.without_loot',return_value=True),patch.object(pages,'loot',wraps=pages.loot) as draw:
            self.assertEqual(mobs.loot_for(st,FixedRandom(0),wanted={420,421}),[])
            draw.assert_not_called()
        self.assertFalse(set(t for t,n in mobs.loot_for(st,FixedRandom(0),killer_level=st.level+5)) & pages.PAGES)

    def test_quest_metadata_matches_only_live_passive_sources_and_reviewed_hints(self):
        import importlib.util
        root=Path(__file__).resolve().parents[1]
        spec=importlib.util.spec_from_file_location('natty_archive_builder',root/'data/build_orig_misc.py')
        builder=importlib.util.module_from_spec(spec);spec.loader.exec_module(builder)
        rows={r['type']:r for r in json.loads((root/'data/quests.json').read_text(encoding='utf-8'))['quests']}
        markers={233:(5969,1723),234:(5993,1720),235:(5867,1853),236:(5921,2010)}
        all_pages=set()
        for kind in range(233,237):
            quest=quests.get(kind)
            all_pages.update(t for t,n in quest.wants())
            cell=markers[kind]
            self.assertEqual(quest.loc,world.pack(*cell))
            self.assertEqual(world.location_at(*cell),quest.loc)
            room=rooms.Room(world.location(quest.loc),rooms.IdAllocator(),world.mob_types())
            first=min(t for t,n in quest.wants())
            primary={source for source,(pair,chance)in pages.SOURCES.items()if first in pair}
            self.assertTrue(primary & {npc.type_id for npc in room.npcs.values()})
            for item,num,carriers in quest.objs:
                expected={source for source,(pair,chance)in pages.SOURCES.items()if item in pair}
                self.assertEqual(set(carriers),expected)
            self.assertEqual((quest.service,quest.repeatable,quest.per_day),(True,1,0))
            digest=hashlib.sha256(rows[kind]['start'].encode()).hexdigest()
            self.assertEqual(builder.REVIEWED_LIVE_TEXTS[kind,'start'],digest)
        self.assertEqual(all_pages,set(range(420,436)))
        self.assertEqual(quests.get(232).rew_afro,75000)
        self.assertEqual(quests.get(232).repeatable,0)


class RecoveryPages(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = QuestRecovery.asyncSetUp
    asyncTearDown = QuestRecovery.asyncTearDown
    at = QuestRecovery.at
    done = QuestRecovery.done
    take = QuestRecovery.take
    finish = QuestRecovery.finish
    corpse = QuestRecovery.corpse
    def start_chapter(self):
        self.at(37,106)
        self.assertEqual(self.finish(self.take(231)),[0])
        self.take(233)

    async def test_grey_recovery_checks_bank_and_completed_first_journal(self):
        self.start_chapter()
        row=self.s.inv.create(420,1,slot=inventory.BANK)
        wanted=quests.wanted_things(self.store,self.cid,self.s.inv.bag_pieces())
        self.assertNotIn(420,wanted);self.assertIn(421,wanted)
        result=self.corpse(259,scanner=3)
        self.assertEqual([r['type_id']for r in result],[421])
        self.store.delete_item(row['uniq'])
        self.assertIn(420,quests.wanted_things(self.store,self.cid,self.s.inv.bag_pieces()))
        self.done(232)  # Deliberately model retained old active chapter after its final.
        self.assertFalse(quests.wanted_things(self.store,self.cid,self.s.inv.bag_pieces()) & pages.PAGES)
        self.assertEqual(self.corpse(259),[])
        # Finishing the first journal never shuts ordinary passive trading drops.
        self.assertEqual(pages.loot(259,FixedRandom(0)),[(420,1),(421,1)])

    async def test_native_wishes_read_escrow_only_for_relevant_grey_pages(self):
        self.start_chapter()
        bank = self.s.inv.create(420, 1, slot=inventory.BANK)
        for source, restricted, expected, reads in (
                (259, False, set(), 0), (301, True, set(), 0),
                (259, True, {421}, 1)):
            mob = mobs.Mob(999, source, self.s.pos)
            mob.loot_multiplier = 0 if restricted else 1
            with patch.object(quests, "recovery_owned_counts",
                              wraps=quests.recovery_owned_counts) as owned:
                wanted = self.rc.quest_wants(mob, self.s.combat)
            self.assertEqual(wanted & pages.PAGES, expected)
            self.assertEqual(owned.call_count, reads)
        self.store.delete_item(bank["uniq"])
        self.assertEqual(self.rc.quest_wants(mob, self.s.combat) & pages.PAGES, {420, 421})

    async def test_malformed_owned_snapshot_refuses_only_page_recovery(self):
        self.start_chapter()
        with patch.object(quests,'recovery_owned_counts',return_value=None):
            self.assertFalse(quests.wanted_things(self.store,self.cid,{}) & pages.PAGES)
        self.assertEqual([r['type_id']for r in self.corpse(259)],[420,421])

    async def test_passive_ground_failure_rollback_and_retry_create_one_pair(self):
        mob=mobs.Mob(999,259,self.s.pos)
        mob.quest_wants=frozenset();mob.loot_multiplier=1;mob.scanner_multiplier=3
        def count():
            return self.store.db.execute('SELECT COUNT(*) AS n FROM items WHERE type_id IN (420,421)').fetchone()['n']
        before=count()
        with patch.object(combat,'RNG',FixedRandom(0)):
            with patch.object(self.store,'lay_down',side_effect=RuntimeError('ground write failed')):
                with self.assertRaises(RuntimeError):self.rc.materialize_loot(mob)
            self.assertEqual(count(),before);self.assertFalse(getattr(mob,'_loot_materialized',False))
            self.rc.materialize_loot(mob);self.rc.materialize_loot(mob)
        self.assertEqual(count(),before+2)


if __name__=='__main__':
    run_cases(FixedPages,RecoveryPages)
