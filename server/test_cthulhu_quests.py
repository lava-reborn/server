"""Cthulhu recipes through native NPC requests, with no invented loot sources."""
import random
import unittest
from unittest.mock import patch

import barter
import combat
import cthulhu
import gold_trade
import inventory
import items
import names
import mobs
import server
import quests
import world
from test_bar_recovery import BarRecovery
from testkit import run_cases


class CthulhuQuests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = BarRecovery.asyncSetUp
    asyncTearDown = BarRecovery.asyncTearDown
    at = BarRecovery.at
    entered = BarRecovery.entered
    npc = BarRecovery.npc
    take = BarRecovery.take
    finish = BarRecovery.finish

    def gustav(self):
        self.at(cthulhu.LOCATION)
        self.s.pos = self.s.room.npc(self.npc(cthulhu.GUSTAV))[0]
        self.s.gx, self.s.gy = world.cell_of(cthulhu.LOCATION)

    def accept(self, kind):
        qid, ack = self.take(kind, cthulhu.GUSTAV)
        self.assertEqual(ack, [inventory.RES_OK], kind)
        self.assertIsNotNone(qid)
        return qid

    def hand_in(self, qid):
        return self.finish(qid, cthulhu.GUSTAV)

    def supply(self, kinds):
        for kind in kinds:
            self.s.inv.give_pieces(kind, 1)
        self.s.count_bag()

    def caravan_materials(self, seed):
        """Use actual corpse loot, without an active Cthulhu quest."""
        self.assertFalse(any(q['type'] in range(18450, 18456)
                             for q in self.store.quests(self.s.char_id)))
        rng = random.Random(seed)
        # A single high-level guard family must now supply the entire book.
        st = mobs.stats(1945)
        found = set()
        for _ in range(2000):
            drops = mobs.loot_for(st, rng, killer_level=18)
            pages = [(t, n) for t, n in drops if t in cthulhu.PAGES]
            self.assertLessEqual(len(pages), 1)
            for t, n in pages:
                self.assertEqual(n, 1)
                self.s.inv.give_pieces(t, n)
                found.add(t)
            if found == set(cthulhu.PAGES):
                break
        self.assertEqual(found, set(cthulhu.PAGES))
        chief = 1944
        drops = mobs.loot_for(mobs.stats(chief), rng, killer_level=mobs.stats(chief).level)
        self.assertEqual([(t, n) for t, n in drops if t == cthulhu.CLASP], [(cthulhu.CLASP, 1)])
        self.s.inv.give_pieces(cthulhu.CLASP, 1)
        self.s.count_bag()

    def assemble(self, from_loot=None):
        if from_loot is None:
            self.supply((*cthulhu.PAGES, cthulhu.CLASP))
        else:
            self.caravan_materials(from_loot)
        for chapter in cthulhu.CHAPTERS:
            qid = self.accept(cthulhu.CHAPTER_QUESTS[chapter])
            before = self.s.inv.bag_pieces()
            self.assertEqual(self.hand_in(qid), [inventory.RES_OK])
            after = self.s.inv.bag_pieces()
            for page in cthulhu.CHAPTER_PAGES[chapter]:
                self.assertEqual(after.get(page, 0), before.get(page, 0) - 1)
            self.assertEqual(after.get(chapter, 0), before.get(chapter, 0) + 1)
            self.assertNotEqual(self.hand_in(qid), [inventory.RES_OK])
            self.assertEqual(self.s.inv.bag_pieces(), after)
        qid = self.accept(cthulhu.ASSEMBLY)
        self.assertEqual(self.hand_in(qid), [inventory.RES_OK])
        self.assertFalse(set((*cthulhu.CHAPTERS, cthulhu.CLASP)) & self.s.inv.bag_pieces().keys())
        self.assertEqual(self.s.inv.bag_pieces().get(cthulhu.BOOK), 1)
        return qid

    async def test_native_location_complete_four_chapters_book_return_and_multiple_cycles(self):
        self.gustav()
        self.assertEqual(world.cell_of(cthulhu.LOCATION), (5877, 2009))
        self.assertEqual(names.text(cthulhu.GUSTAV), 'Густав Стивенсон')
        money = self.store.money(self.s.char_id)
        unrelated = self.s.inv.create(6092, 7)
        unchanged = dict(self.store.item(unrelated['uniq']))
        # Seed the real ordinary daily ledger as exhausted, not a bypass of
        # daily_available. Crafting/cashing services must remain usable.
        self.assertTrue(self.s.counts_daily(quests.get(270)))
        for _ in range(server.DAILY_MAX):
            self.store.finish_quest(0, self.s.char_id, 270)
        self.assertEqual(self.s.daily_available(), 0)
        for cycle in range(3):
            assembly = self.assemble(from_loot=2013 + cycle)
            self.assertEqual(self.s.daily_available(), 0)
            self.assertNotEqual(self.hand_in(assembly), [inventory.RES_OK])
            qid = self.accept(cthulhu.RETURN)
            self.assertEqual(self.hand_in(qid), [inventory.RES_OK])
            self.assertNotIn(cthulhu.BOOK, self.s.inv.bag_pieces())
            expected = (money[0] + (cycle + 1) * 75000, money[1])
            self.assertEqual(self.store.money(self.s.char_id), expected)
            self.assertNotEqual(self.hand_in(qid), [inventory.RES_OK])
            self.assertEqual(self.store.money(self.s.char_id), expected)
            self.assertEqual(dict(self.store.item(unrelated['uniq'])), unchanged)
        # A fresh journal instance is not a new free book or payment.
        unpaid = self.accept(cthulhu.RETURN)
        for _ in range(3):
            self.assertNotEqual(self.hand_in(unpaid), [inventory.RES_OK])
        self.assertEqual(self.store.money(self.s.char_id), (money[0] + 225000, money[1]))
        self.assertIsNotNone(self.store.quest(unpaid))

    async def test_missing_one_page_or_clasp_cannot_consume_partial_set(self):
        self.gustav()
        chapter = cthulhu.CHAPTERS[0]
        qid = self.accept(cthulhu.CHAPTER_QUESTS[chapter])
        self.supply(cthulhu.CHAPTER_PAGES[chapter][:-1])
        before = self.s.inv.bag_pieces()
        purse = self.store.money(self.s.char_id)
        self.assertNotEqual(self.hand_in(qid), [inventory.RES_OK])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.supply(cthulhu.CHAPTER_PAGES[chapter][-1:])
        self.assertEqual(self.hand_in(qid), [inventory.RES_OK])
        self.supply(cthulhu.CHAPTERS[1:])
        assembly = self.accept(cthulhu.ASSEMBLY)
        before = self.s.inv.bag_pieces()
        self.assertNotEqual(self.hand_in(assembly), [inventory.RES_OK])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertEqual(self.store.money(self.s.char_id), purse)
        self.supply([cthulhu.CLASP])
        self.assertEqual(self.hand_in(assembly), [inventory.RES_OK])
        self.assertEqual(self.s.inv.bag_pieces().get(cthulhu.BOOK), 1)

    async def test_foreign_npc_cannot_accept_book_or_grant_reward(self):
        self.gustav()
        self.assemble()
        qid = self.accept(cthulhu.RETURN)
        before = self.s.inv.bag_pieces()
        purse = self.store.money(self.s.char_id)
        self.at(197)  # Existing native market, not an injected fake NPC.
        eid, npc = next(iter(self.s.room.npcs.items()))
        self.s.pos = npc.cell
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=eid, q_id=qid, obj_idx=0))
        self.assertNotEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [inventory.RES_OK])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertEqual(self.store.money(self.s.char_id), purse)
        self.assertIsNotNone(self.store.quest(qid))
        self.gustav()
        self.assertEqual(self.hand_in(qid), [inventory.RES_OK])
        self.assertEqual(self.store.money(self.s.char_id), (purse[0] + 75000, purse[1]))

    async def test_reward_failure_rolls_back_pages_and_keeps_journal_for_retry(self):
        self.gustav()
        chapter = cthulhu.CHAPTERS[0]
        self.supply(cthulhu.CHAPTER_PAGES[chapter])
        qid = self.accept(cthulhu.CHAPTER_QUESTS[chapter])
        before = self.s.inv.bag_pieces()
        purse = self.store.money(self.s.char_id)
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('injected reward failure')):
            self.assertNotEqual(self.hand_in(qid), [inventory.RES_OK])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertEqual(self.store.money(self.s.char_id), purse)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.hand_in(qid), [inventory.RES_OK])
        self.assertEqual(self.s.inv.bag_pieces().get(chapter), 1)
        self.assertFalse(set(cthulhu.CHAPTER_PAGES[chapter]) & self.s.inv.bag_pieces().keys())

    async def test_archive_names_and_trade_death_rules_are_narrow(self):
        self.gustav()
        for type_id in (*cthulhu.PAGES, *cthulhu.CHAPTERS, cthulhu.BOOK):
            with self.subTest(type_id=type_id):
                si = items.params_of(type_id)
                self.assertEqual((si['cost'], si['weight'], si['max_count'], si['quest']), (15, 10, 100, 0))
                self.assertTrue(names.text(items.STRING_ID_OFFSET + type_id))
                self.assertNotIn('Cthulhu', names.text(items.STRING_ID_OFFSET + type_id))
                self.assertTrue(names.text(si['desc']))
                self.assertFalse(combat.drops_on_death(type_id))
                self.assertEqual(barter.tradable(type_id), type_id in cthulhu.PAGES)
                self.assertTrue(gold_trade.auctionable(type_id))
        self.assertTrue(combat.drops_on_death(cthulhu.CLASP))
        self.assertTrue(barter.tradable(cthulhu.CLASP))
        self.assertTrue(gold_trade.auctionable(cthulhu.CLASP))
        self.assertFalse(gold_trade.auctionable(60040))  # Existing personal medical supplies.
        self.assertFalse(gold_trade.auctionable(4193))  # Existing personal Kruger letter.

    async def test_services_do_not_change_lamantin_rewards_or_global_daily_policy(self):
        collection = quests.get(270)
        expected = [(t, 1, 1) for t in range(4312, 4323)]
        expected += [(t, 1, 2) for t in range(416, 420)]
        self.assertEqual(collection.rew_random, expected)
        for type_id in (*cthulhu.CHAPTERS, cthulhu.ASSEMBLY, cthulhu.RETURN):
            qid = cthulhu.CHAPTER_QUESTS.get(type_id, type_id)
            quest = quests.get(qid)
            self.assertEqual((quest.level, quest.repeatable, quest.per_day), (0, 1, 0))
            self.assertTrue(quest.service)
            self.assertFalse(self.s.counts_daily(quest))
        self.assertEqual(server.DAILY_MAX, 10)

    async def test_gustav_hints_match_all_four_recipes_and_any_eligible_caravan(self):
        for chapter, quest_id in cthulhu.CHAPTER_QUESTS.items():
            quest = quests.get(quest_id)
            hint = quest.strings()[quest.si_frame()[1]['start_desc']]
            self.assertEqual(tuple(t for t, _ in quest.wants()), cthulhu.CHAPTER_PAGES[chapter])
            indices = [cthulhu.PAGES.index(t) + 1 for t, _ in quest.wants()]
            self.assertIn(f'части {indices[0]}–{indices[-1]}', hint)
            self.assertIn('у охраны любого каравана', hint)
            self.assertNotIn('обычная добыча', hint)
            self.assertNotIn('тюке', hint)

    async def test_exact_drop_boundary_one_random_page_and_no_quest_scanner_input(self):
        class Dice:
            def __init__(self, value, index=0):
                self.value, self.index, self.rolls, self.choices = value, index, 0, 0

            def random(self):
                self.rolls += 1
                return self.value

            def choice(self, choices):
                self.choices += 1
                return choices[self.index]

        self.assertEqual(len(cthulhu.SOURCE_MAPPING), 28)
        for family in cthulhu.GUARD_FAMILIES:
            for kind in family:
                for index, page in enumerate(cthulhu.PAGES):
                    hit = Dice(.249999, index)
                    self.assertEqual(cthulhu.loot(kind, hit), [(page, 1)])
                    self.assertEqual((hit.rolls, hit.choices), (1, 1))
                miss = Dice(.25)
                self.assertEqual(cthulhu.loot(kind, miss), [])
                self.assertEqual((miss.rolls, miss.choices), (1, 0))
        for chief in cthulhu.CHIEFS:
            dice = Dice(1)
            self.assertEqual(cthulhu.loot(chief, dice), [(cthulhu.CLASP, 1)])
            self.assertEqual((dice.rolls, dice.choices), (0, 0))
            self.assertEqual(cthulhu.loot(chief, Dice(0)), [(cthulhu.CLASP, 1)])
        for kind in (259, 279, 1730, 1949, 1952, 1953):
            dice = Dice(0)
            self.assertEqual(cthulhu.loot(kind, dice), [])
            self.assertEqual((dice.rolls, dice.choices), (0, 0))

    async def test_real_loot_hook_keeps_fixed_count_after_scanner_and_quest_pipeline(self):
        kind = cthulhu.GUARD_FAMILIES[0][0]
        st = mobs.stats(kind)
        page = cthulhu.CHAPTER_PAGES[cthulhu.CHAPTERS[0]][0]
        for scanner in (1, 3):
            with patch.object(cthulhu, 'loot', return_value=[(page, 1)]) as fixed_roll:
                drops = mobs.loot_for(st, random.Random(42), wanted=(),
                                      multiplier=scanner, scanner_multiplier=scanner,
                                      killer_level=st.level)
            self.assertEqual([(t, n) for t, n in drops if t in cthulhu.PAGES], [(page, 1)])
            self.assertEqual(fixed_roll.call_count, 1)
            self.assertEqual(fixed_roll.call_args.args[0], kind)
            self.assertEqual(len(fixed_roll.call_args.args), 2)
            self.assertEqual(fixed_roll.call_args.kwargs, {})

    async def test_existing_coast_and_grey_gates_keep_caravan_drops_blocked(self):
        caravan_items = set((*cthulhu.PAGES, cthulhu.CLASP))
        for kind in cthulhu.SOURCE_MAPPING:
            st = mobs.stats(kind)
            for kwargs in (dict(multiplier=0), dict(killer_level=st.level + 5)):
                drops = mobs.loot_for(st, random.Random(42), **kwargs)
                self.assertFalse(caravan_items.intersection(t for t, _n in drops))
            with patch('coasts.without_loot', return_value=True):
                drops = mobs.loot_for(st, random.Random(42))
            self.assertFalse(caravan_items.intersection(t for t, _n in drops))


if __name__ == '__main__':
    run_cases(CthulhuQuests)
