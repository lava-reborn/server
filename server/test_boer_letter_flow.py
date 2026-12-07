"""Both Kruger letters, all oasis branches and legacy duplicate conservation."""
import json
import unittest
from unittest.mock import patch

import inventory
import quests
import server
import test_release_quest_content as fixtures
from testkit import run_cases


class BoerLetters(unittest.TestCase):
    setUp = fixtures.ReleaseQuests.setUp
    at = fixtures.ReleaseQuests.at
    give = fixtures.ReleaseQuests.give
    done = fixtures.ReleaseQuests.done
    take = fixtures.ReleaseQuests.take

    def prepare(self, kind):
        self.at(127, 1757)
        self.done(886)
        if kind == 888:
            self.done(887)
        qid = self.take(kind, 1757)
        for type_id in range(4189, 4193):
            self.give(type_id)
        return qid

    def finish(self, qid, index=0):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=1, q_id=qid, obj_idx=index))
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def total_letters(self):
        return sum(quests.recovery_owned_counts(self.store, self.cid, quests.BOER_ROUTES).values())

    def test_six_daily_slots_allow_both_first_and_repeat_assembly(self):
        for kind in (887, 888):
            with self.subTest(kind=kind):
                # Each run has its own persisted history and bags.
                game = BoerLetters('runTest')
                game.setUp()
                try:
                    qid = game.prepare(kind)
                    counted = [q for q in quests.QUESTS.values()
                               if server.Session.counts_daily(q) and q.type != 888][:4]
                    for q in counted:
                        game.store.finish_quest(0, game.cid, q.type, game.s.day_start() + 1)
                    self.assertEqual(game.s.daily_available(), 6)
                    self.assertEqual(game.finish(qid), [0])
                    self.assertEqual(game.s.daily_available(), 5 if kind == 888 else 6)
                    self.assertEqual(game.s.inv.bag_pieces().get(4193), 1)
                finally:
                    game.doCleanups()

    def test_closed_route_matches_reported_refusal_without_daily_limit_or_lost_parts(self):
        for kind in (887, 888):
            game = BoerLetters('runTest')
            game.setUp()
            try:
                qid = game.prepare(kind)
                game.done(889)
                before = game.s.inv.bag_pieces()
                self.assertEqual(game.finish(qid), [server.RES_NOT_AVAILABLE])
                self.assertEqual(game.s.inv.bag_pieces(), before)
                self.assertIsNotNone(game.store.quest(qid))
                self.assertTrue(any('Этот архив уже найден' in str(p) for c, p in game.frames))
                self.assertEqual(game.finish(qid, 1), [0])
                self.assertEqual(game.s.inv.bag_pieces().get(4194), 1)
                self.assertNotEqual(game.finish(qid, 1), [0])
            finally:
                game.doCleanups()

    def test_same_letter_in_bag_bank_mail_and_auction_cannot_be_assembled_again(self):
        for kind in (887, 888):
            for place in ('bag', 'bank', 'mail', 'auction'):
                with self.subTest(kind=kind, place=place):
                    game = BoerLetters('runTest')
                    game.setUp()
                    try:
                        qid = game.prepare(kind)
                        row = game.give(4193, slot=inventory.BANK if place == 'bank' else inventory.BAG)
                        if place == 'mail':
                            game.store.delete_item(row['uniq'])
                            game.store.db.execute(
                                'INSERT INTO mail(from_char,to_char,items_json,sent_at) VALUES(?,?,?,?)',
                                (game.cid, game.cid, json.dumps([dict(row)]), 1))
                        elif place == 'auction':
                            lot = dict(item_uniq=row['uniq'], type_id=4193, root=row['root'],
                                       item_json=json.dumps(dict(row)), seller=game.cid, seller_name='Legacy',
                                       currency=0, start_bid=1, buyout=0, fee=0, hours=24, created_at=1, ends_at=2)
                            self.assertTrue(game.store.auction_list(row['uniq'], game.cid, lot))
                        before = game.s.inv.bag_pieces()
                        self.assertEqual(game.finish(qid), [server.RES_NOT_AVAILABLE])
                        self.assertEqual(game.s.inv.bag_pieces(), before)
                        self.assertEqual(game.total_letters(), 1)
                        self.assertEqual(game.finish(qid, 1), [0])
                        self.assertEqual(game.total_letters(), 2)
                    finally:
                        game.doCleanups()

    def test_all_four_oasis_routes_pay_once_and_further_assembly_is_not_offered(self):
        for index, oasis in enumerate((62, 76, 195, 196)):
            self.at(127, 1757)
            if not index:
                self.done(886)
            # Move only the daily boundary; every receipt is written by hand-in.
            with patch.object(self.s, 'day_start', return_value=self.s.day_start() + index * 86400):
                qid = self.take(888 if index else 887, 1757)
                for part in range(4189, 4193):
                    self.give(part)
                self.assertEqual(self.finish(qid, index), [0])
            self.at(oasis, 1753 + index)
            qid = self.take(889 + index, 1753 + index)
            self.assertEqual(self.finish(qid), [0])
            self.at(127, 1757)
            qid = self.take(893 + index, 1757)
            self.assertEqual(self.finish(qid), [0])
            reward = quests.get(893 + index).rew_obj[0]
            self.assertEqual(self.s.inv.bag_pieces().get(reward), 100)
            self.assertFalse(self.s.quest_available(quests.get(893 + index)))
        self.assertFalse(self.s.quest_available(quests.get(888)))
        self.assertEqual(self.total_letters(), 0)
        for kind in range(18430, 18434):
            self.assertFalse(self.s.quest_available(quests.get(kind)))

    def test_all_pending_routes_already_have_letters_and_stale_task_keeps_parts(self):
        qid = self.prepare(888)
        for letter in quests.BOER_ROUTES:
            self.give(letter)
        self.assertFalse(quests.boer_letters_available(self.store, self.cid))
        before = self.s.inv.bag_pieces()
        self.assertEqual(self.finish(qid), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertFalse(self.s.quest_available(quests.get(888)))

    def test_earned_duplicate_can_be_exchanged_but_does_not_inflate_letter_rights(self):
        self.at(127, 1757)
        self.done(887)
        self.done(888)
        self.give(4193)
        self.give(4193, slot=inventory.BANK)
        qid = self.take(18431, 1757)
        before = self.total_letters(), self.s.daily_available(), self.store.money(self.cid)
        self.assertEqual(self.finish(qid), [0])
        self.assertEqual((self.total_letters(), self.s.daily_available(), self.store.money(self.cid)), before)
        self.assertEqual(quests.recovery_owned_counts(self.store, self.cid, quests.BOER_ROUTES),
                         {4193: 1, 4194: 1, 4195: 0, 4196: 0})
        self.assertIsNone(quests.boer_recovery_plan(self.store, self.cid, 18432, self.s.inv.bag_pieces()))

    def test_extra_unearned_duplicate_cannot_manufacture_recovery_rights(self):
        self.at(127, 1757)
        self.done(887)
        self.give(4193)
        self.give(4193)
        self.assertIsNone(quests.boer_recovery_plan(self.store, self.cid, 18431, self.s.inv.bag_pieces()))
        self.assertEqual(self.total_letters(), 2)

    def test_wrong_oasis_incomplete_parts_and_real_daily_cap_are_distinct(self):
        qid = self.prepare(888)
        missing = next(r for r in self.s.inv.rows() if r['type_id'] == 4189)
        self.store.update_item(missing['uniq'], slot=inventory.BANK)
        self.assertEqual(self.finish(qid), [server.RES_NOT_READY])
        self.store.update_item(missing['uniq'], slot=inventory.BAG)
        with patch.object(self.s, 'daily_available', return_value=0):
            self.assertEqual(self.finish(qid), [server.RES_DAILY_LIMIT])
        self.assertEqual(self.finish(qid), [0])
        self.at(76, 1754)
        wrong = self.take(890, 1754)
        self.assertEqual(self.finish(wrong), [server.RES_NOT_READY])
        self.assertEqual(self.s.inv.bag_pieces().get(4193), 1)

    def test_failed_letter_reward_rolls_back_parts_history_and_daily_count(self):
        qid = self.prepare(888)
        before = self.s.inv.bag_pieces(), self.s.daily_available()
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('reward unavailable')):
            self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual((self.s.inv.bag_pieces(), self.s.daily_available()), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.finish(qid), [0])

    def test_completed_final_receipts_close_all_routes_for_a_stale_assembly(self):
        qid = self.prepare(888)
        for final in range(893, 897):
            self.done(final)
        before = self.s.inv.bag_pieces()
        self.assertEqual(self.finish(qid), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertTrue(any('Все четыре архива' in str(p) for c, p in self.frames))
        self.s.cmd_q_ca(dict(q_id=qid))
        self.assertFalse(self.s.quest_available(quests.get(888)))

    def test_obsolete_letter_still_exchanges_only_with_a_proven_unused_right(self):
        self.at(127, 1757)
        for kind in (887, 888, 888, 889):
            self.done(kind)
        self.give(4193)
        self.give(4194, slot=inventory.BANK)
        qid = self.take(18432, 1757)
        self.assertEqual(self.finish(qid), [0])
        self.assertEqual(quests.recovery_owned_counts(self.store, self.cid, quests.BOER_ROUTES),
                         {4193: 0, 4194: 1, 4195: 1, 4196: 0})

    def test_new_mail_after_acceptance_blocks_duplicate_swap_and_malformed_mail_blocks_assembly(self):
        self.at(127, 1757)
        self.done(887)
        self.done(888)
        self.give(4193)
        self.give(4193)
        qid = self.take(18431, 1757)
        letter = dict(type_id=4194, count=1)
        cursor = self.store.db.execute(
            'INSERT INTO mail(from_char,to_char,items_json,sent_at) VALUES(?,?,?,?)',
            (self.cid, self.cid, json.dumps([letter]), 1))
        before = self.s.inv.bag_pieces()
        self.assertEqual(self.finish(qid), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.store.db.execute('UPDATE mail SET items_json=? WHERE id=?', ('null', cursor.lastrowid))
        # A retained assembly instance must fail closed on unknown escrow.
        assembly = self.store.take_quest(self.cid, 888, {}, False)
        for part in range(4189, 4193):
            self.give(part)
        before = self.s.inv.bag_pieces()
        self.assertEqual(self.finish(assembly, 2), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.bag_pieces(), before)

    def test_repeat_assembly_has_its_own_daily_gate_and_reopens_after_reset(self):
        qid = self.prepare(888)
        self.assertEqual(self.finish(qid), [0])
        self.assertGreater(self.s.daily_available(), 0)
        self.assertFalse(self.s.quest_available(quests.get(888)))
        with patch.object(self.s, 'day_start', return_value=self.s.day_start() + 86400):
            self.assertTrue(self.s.quest_available(quests.get(888)))
            next_day = self.take(888, 1757)
            for part in range(4189, 4193):
                self.give(part)
            self.assertEqual(self.finish(next_day, 1), [0])
        self.assertEqual(self.total_letters(), 2)

    def test_stale_repeat_instance_cannot_bypass_its_own_daily_receipt(self):
        qid = self.prepare(888)
        self.store.finish_quest(0, self.cid, 888)
        self.assertGreater(self.s.daily_available(), 0)
        before = self.s.inv.bag_pieces()
        self.assertEqual(self.finish(qid), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertIsNotNone(self.store.quest(qid))


if __name__ == '__main__':
    run_cases(BoerLetters)
