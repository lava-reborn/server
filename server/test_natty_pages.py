"""Passive magazine boundaries and native grey-recovery/ground transactions."""
import unittest
from unittest.mock import patch

import combat
import cthulhu
import inventory
import mobs
import natty_pages as pages
import orig_texts
import quests
import rooms
import world
from test_quest_recovery import QuestRecovery
from test_scanner_loot import FixedRandom
from testkit import run_cases


def patrol_for(kind):
    return next(loc for loc, rows in world.placements().items()
                if any(r.get('patrol') and r['type'] == kind for r in rows))


class FixedPages(unittest.TestCase):
    def test_uniform_passive_boundaries_and_grey_recovery(self):
        for source, first, chance in ((259,420,.05),(271,422,.05),(301,424,.05),
                (315,426,.05),(348,428,.05),(362,430,.05),(395,432,.025),(399,434,.025)):
            loc = patrol_for(source)
            rate = .10 if first < 432 else .08
            self.assertEqual(pages.loot(source, FixedRandom(rate-1e-8), loc_id=loc), [(420,1)])
            self.assertEqual(pages.loot(source, FixedRandom(rate), loc_id=loc), [])
            self.assertEqual(pages.loot(source, FixedRandom(0), {first}), [(first,1)])
            self.assertEqual(pages.loot(source, FixedRandom(chance), {first}), [])
            self.assertEqual(pages.loot(source, FixedRandom(0), set()), [])

    def test_eligible_patrols_can_give_any_page_but_never_a_book_page(self):
        for loc, rows in world.placements().items():
            for kind in {r['type'] for r in rows if r.get('patrol')}:
                if not 1 <= mobs.stats(kind).level <= 20:
                    self.assertEqual(pages.loot(kind, FixedRandom(0), loc_id=loc), [])
                    continue
                self.assertNotIn(kind, cthulhu.SOURCE_MAPPING)
                rate = .10 if pages.SOURCES.get(kind, ((), 0))[1] == .05 else .08
                self.assertEqual(pages.loot(kind, FixedRandom(rate), loc_id=loc), [])
                for i, page in enumerate(range(420, 436)):
                    dice = FixedRandom(rate - 1e-8)
                    dice.choice = lambda choices: choices[i]
                    self.assertEqual(pages.loot(kind, dice, loc_id=loc), [(page, 1)])

    def test_abu_hamed_patrols_keep_eight_percent_and_level_limits(self):
        for kind in (765, 769, 773, 1025, 1029, 1034, 1728, 1734):
            loc = patrol_for(kind)
            self.assertEqual(pages.loot(kind, FixedRandom(.079999), loc_id=loc), [(420, 1)])
            self.assertEqual(pages.loot(kind, FixedRandom(.08), loc_id=loc), [])
        self.assertEqual(pages.loot(258, FixedRandom(0), loc_id=patrol_for(258)), [])
        with patch.object(mobs.stats(1734), 'level', 21):
            self.assertEqual(pages.loot(1734, FixedRandom(0), loc_id=patrol_for(1734)), [])

    def test_only_the_matching_patrol_can_roll_the_magazine(self):
        loc = patrol_for(259)
        for kind, place in ((259, 80), (259, 37), (1730, loc), (1945, loc), (1949, loc)):
            with self.subTest(kind=kind, place=place):
                self.assertEqual(pages.loot(kind, FixedRandom(0), loc_id=place), [])

    def test_one_fixed_path_no_generic_quest_roll_scanner_or_ordinary_cap(self):
        source=259;st=mobs.stats(source)
        for scanner in (1,3):
            with patch.object(pages,'loot',wraps=pages.loot) as draw:
                found=mobs.loot_for(st,FixedRandom(0),wanted={420,421},killer_level=st.level,
                                    loc_id=patrol_for(source),
                                    multiplier=scanner,scanner_multiplier=scanner)
            self.assertEqual([(t,n)for t,n in found if t in pages.PAGES],[(420,1)])
            self.assertEqual(draw.call_count,1)
        self.assertFalse(set(t for t,n in mobs.quest_roll(source,{420,421},FixedRandom(0))) & pages.PAGES)
        self.assertTrue(all(not(set(t for t,p,v in mobs.loot_table(src)) & pages.PAGES) for src in pages.SOURCES))
        with patch('coasts.without_loot',return_value=True),patch.object(pages,'loot',wraps=pages.loot) as draw:
            self.assertEqual(mobs.loot_for(st,FixedRandom(0),wanted={420,421}),[])
            draw.assert_not_called()
        self.assertFalse(set(t for t,n in mobs.loot_for(st,FixedRandom(0),killer_level=st.level+5)) & pages.PAGES)

    def test_short_first_chapter_dialogue(self):
        quest = quests.get(233)
        self.assertEqual(quest.strings()[quest.si_frame()[1]['start_desc']],
                         'Принеси мне первые четыре страницы журнала "Верблюжьи холмы", '
                         'чтобы мы могли собрать первую часть.'
                         '<Br><Br><b>Задача:</b> принести Натти страницы № 1–4.')

    def test_original_chapter_dialogue(self):
        originals = orig_texts.quests()
        for kind in range(234, 237):
            quest = quests.get(kind)
            first = min(t for t, _ in quest.wants()) - 419
            self.assertNotIn('start', quest.own_texts)
            self.assertEqual(quest.strings()[quest.si_frame()[1]['start_desc']],
                             originals[kind]['start'] + '<Br><Br><b>Задача:</b> принести Натти '
                             f'страницы № {first}–{first + 3}.')

    def test_quest_recovery_sources_and_locations(self):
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
        self.assertEqual(all_pages,set(range(420,436)))
        self.assertEqual(quests.get(232).rew_afro,75000)
        self.assertEqual((quests.get(232).repeatable, quests.get(232).service), (1, True))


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

    async def test_repeat_journal_requires_new_parts_each_time(self):
        import barter
        import gold_trade
        import mail

        self.at(37, 106)
        for item in range(416, 436):
            self.assertTrue(barter.tradable(item), item)
            self.assertTrue(mail.postable(item), item)
            self.assertTrue(gold_trade.auctionable(item), item)
        # Pages can be collected before meeting Natty.
        for item in pages.ALL_PAGES:
            self.s.inv.create(item)
        self.assertEqual(self.finish(self.take(231)), [0])
        before = self.store.money(self.cid)[0]
        for cycle in range(3):
            final = self.take(pages.FINAL)
            self.assertNotEqual(self.finish(final), [0])
            if cycle:
                for item in pages.ALL_PAGES:
                    self.s.inv.create(item)
            for chapter in range(233, 237):
                instance = self.take(chapter)
                self.assertEqual(self.finish(instance), [0])
                self.assertNotEqual(self.finish(instance), [0])
            bag = self.s.inv.bag_pieces()
            self.assertFalse(pages.PAGES.intersection(bag))
            self.assertEqual([bag.get(t) for t in range(416, 420)], [1] * 4)
            self.assertEqual(self.finish(final), [0])
            self.assertFalse(set(range(416, 420)).intersection(self.s.inv.bag_pieces()))
            self.assertTrue(self.s.quest_available(quests.get(pages.FINAL)))
            self.assertNotEqual(self.finish(final), [0])
            self.assertEqual(self.store.money(self.cid)[0], before + 75000 * (cycle + 1))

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
        self.assertEqual(pages.loot(259,FixedRandom(0),loc_id=patrol_for(259)),[(420,1)])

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

    async def test_corpse_pages_do_not_cross_sources_or_restore_grey_loot(self):
        for kind, loc, expected in ((259, patrol_for(259), [420]), (1730, patrol_for(1730), [420]),
                                    (259, 37, []), (1945, 100, [4719]), (1944, 100, []),
                                    (1949, 100, [])):
            self.case.loc.id = loc
            for gap in (4, 5):
                mob = mobs.Mob(999, kind, self.s.pos)
                mob.quest_wants = frozenset()
                mob.loot_level = mob.stats.level + gap
                with patch.object(combat, 'RNG', FixedRandom(0)):
                    drops = self.rc.drop_loot(mob)
                found = [(r['type_id'], r['count']) for r in drops
                         if r['type_id'] in pages.PAGES or r['type_id'] in cthulhu.PAGES]
                self.assertEqual(found, [(t, 1) for t in expected] if gap == 4 else [], (kind, gap))

    async def test_passive_ground_failure_rollback_and_retry_create_one_page(self):
        self.case.loc.id = patrol_for(259)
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
        self.assertEqual(count(),before+1)


if __name__=='__main__':
    run_cases(FixedPages,RecoveryPages)
