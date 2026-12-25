"""Weekly registration uses the native status and atomic afro hand-in."""
import unittest
from unittest.mock import patch

import quests
import residence
from test_residence import Residence
from testkit import run_cases


class WeeklyRegistration(unittest.TestCase):
    setUp = Residence.setUp
    ready = Residence.ready
    finish = Residence.finish
    status = Residence.status

    def fund(self, afro=1000000):
        self.ch.afro = afro
        self.ch.save(self.store)

    def test_said_offers_afro_service_without_daily_quota_or_gold_fee(self):
        q = quests.get(residence.WEEKLY_REGISTRATION)
        self.assertEqual((q.give, q.take), ([44], [44]))
        self.assertEqual((q.cost_afro, q.cost_gold), (500000, 0))
        self.assertTrue(q.repeatable and q.service)
        self.assertFalse(q.per_day or self.s.counts_daily(q))
        self.assertTrue(self.s.quest_available(q))
        self.s.cmd_q_st(dict(mob=100, q_idx=quests.given_by(44).index(q.type)))
        self.assertTrue(self.store.has_quest(self.cid, q.type))
        self.assertEqual(self.store.money(self.cid), (1000000, 10000))

    def test_exact_weekly_price_matches_said(self):
        q = quests.get(residence.WEEKLY_REGISTRATION)
        self.assertIn('500 000 афро', q.texts[1])
        self.assertNotIn('2 500 000', q.texts[1])
        self.fund(500000)
        self.assertEqual(self.finish(self.ready(q.type)), [0])
        self.assertEqual(self.store.money(self.cid), (0, 10000))

    def test_payment_grants_exactly_seven_days_and_duplicate_cannot_charge(self):
        self.fund()
        stamp = 2000000000
        qid = self.ready(residence.WEEKLY_REGISTRATION)
        with patch.object(residence.time, 'time', return_value=stamp):
            self.assertEqual(self.finish(qid), [0])
            saved = self.store.character(self.cid)
            self.assertEqual((saved['afro'], saved['gold'], saved['premium'], saved['premium_until']),
                             (500000, 10000, residence.REGISTRATION, stamp + 7 * 86400))
            self.assertEqual(self.ch.max_weight(), 65000)
            self.assertEqual(residence.frame(self.ch)['residence_days'], 7)
            self.assertIn('+15% опыта', residence.frame(self.ch)['residence_text'])
            self.assertNotEqual(self.finish(qid), [0])
            self.assertEqual(self.store.money(self.cid), (500000, 10000))
            for kind in (2129, residence.WEEKLY_REGISTRATION):
                self.assertFalse(self.s.quest_available(quests.get(kind)))
            self.assertTrue(self.s.quest_available(quests.get(2130)))

    def test_insufficient_afro_and_distance_refuse_without_using_gold(self):
        self.fund(499999)
        qid = self.ready(residence.WEEKLY_REGISTRATION)
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.money(self.cid), (499999, 10000))
        self.assertEqual(self.store.character(self.cid)['premium'], 0)
        self.fund(500000)
        self.s.pos = 399
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.money(self.cid), (500000, 10000))
        self.assertEqual(self.store.character(self.cid)['premium'], 0)

    def test_weekly_blocks_monthly_until_exact_expiry_without_charging_gold(self):
        self.fund()
        stamp = 2000000000
        deadline = stamp + 604800
        with patch.object(residence.time, 'time', return_value=stamp):
            self.assertEqual(self.finish(self.ready(residence.WEEKLY_REGISTRATION)), [0])
            self.ch = self.s.char = type(self.ch).load(self.store, self.cid)
            self.assertEqual(self.ch.premium_until, deadline)
        for now in (stamp, deadline - 1):
            with patch.object(residence.time, 'time', return_value=now):
                self.assertFalse(self.s.quest_available(quests.get(2129)))
                self.assertNotEqual(self.finish(self.ready(2129)), [0])
                self.assertEqual(self.store.money(self.cid), (500000, 10000))
                self.assertEqual(self.store.character(self.cid)['premium_until'], deadline)
        with patch.object(residence.time, 'time', return_value=deadline):
            self.s.expire_residence()
            self.assertTrue(self.s.quest_available(quests.get(2129)))
            self.assertEqual(self.finish(self.ready(2129)), [0])
            self.assertEqual(self.store.money(self.cid), (500000, 9000))
            self.assertEqual(self.store.character(self.cid)['premium_until'], deadline + 2592000)

    def test_active_registration_or_permit_blocks_stale_weekly_hand_in(self):
        self.fund()
        for level in (residence.REGISTRATION, residence.PERMIT):
            self.status(level)
            deadline = self.ch.premium_until
            self.assertFalse(self.s.quest_available(quests.get(residence.WEEKLY_REGISTRATION)))
            self.assertNotEqual(self.finish(self.ready(residence.WEEKLY_REGISTRATION)), [0])
            saved = self.store.character(self.cid)
            self.assertEqual((saved['afro'], saved['gold'], saved['premium'], saved['premium_until']),
                             (1000000, 10000, level, deadline))

    def test_exact_expiry_allows_a_new_paid_week_without_extending_active_status(self):
        self.fund(1000000)
        stamp = 2000000000
        with patch.object(residence.time, 'time', return_value=stamp):
            self.assertEqual(self.finish(self.ready(residence.WEEKLY_REGISTRATION)), [0])
        deadline = stamp + 7 * 86400
        with patch.object(residence.time, 'time', return_value=deadline - 1):
            self.assertEqual(self.ch.premium_level(), residence.REGISTRATION)
            self.assertFalse(self.s.quest_available(quests.get(residence.WEEKLY_REGISTRATION)))
        with patch.object(residence.time, 'time', return_value=deadline):
            self.assertEqual(self.ch.premium_level(), 0)
            self.s.expire_residence()
            self.assertEqual(self.ch.max_weight(), 40000)
            self.assertTrue(self.s.quest_available(quests.get(residence.WEEKLY_REGISTRATION)))
            self.assertEqual(self.finish(self.ready(residence.WEEKLY_REGISTRATION)), [0])
            self.assertEqual(self.store.character(self.cid)['premium_until'], deadline + 7 * 86400)
            self.assertEqual(self.store.money(self.cid), (0, 10000))

    def test_failed_reward_rolls_back_afro_status_and_quest_history(self):
        self.fund()
        qid = self.ready(residence.WEEKLY_REGISTRATION)
        with patch.object(self.ch, 'save', side_effect=RuntimeError('after weekly status CAS')):
            self.assertNotEqual(self.finish(qid), [0])
        saved = self.store.character(self.cid)
        self.assertEqual((saved['afro'], saved['gold'], saved['premium'], saved['premium_until']),
                         (1000000, 10000, 0, None))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(self.cid, residence.WEEKLY_REGISTRATION))

    def test_weekly_registration_upgrades_to_existing_permit_only_with_confirmation(self):
        self.fund()
        stamp = 2000000000
        with patch.object(residence.time, 'time', return_value=stamp):
            self.assertEqual(self.finish(self.ready(residence.WEEKLY_REGISTRATION)), [0])
            previous = self.ch.premium_until
            qid = self.ready(2130)
            self.assertNotEqual(self.finish(qid), [0])
            self.assertEqual(self.store.money(self.cid), (500000, 10000))
            self.assertEqual(self.finish(qid, residence_from=previous), [0])
            saved = self.store.character(self.cid)
            self.assertEqual((saved['afro'], saved['gold'], saved['premium'], saved['premium_until']),
                             (500000, 7000, residence.PERMIT, stamp + residence.SECONDS))


if __name__ == '__main__':
    run_cases(WeeklyRegistration)
