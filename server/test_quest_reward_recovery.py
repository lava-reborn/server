"""Medical daily hand-ins and proven lost-item recovery without duplicate rewards."""
import json
import random
import time
import unittest
from unittest.mock import patch

import inventory
import mobs
import progression
import quests
from test_caravan_quest_followup import QuestFollowup
from testkit import run_cases


class Roll(random.Random):
    def __init__(self, value):
        super().__init__(0)
        self.value = value

    def random(self):
        return self.value


class QuestRewardRecovery(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = QuestFollowup.asyncSetUp
    asyncTearDown = QuestFollowup.asyncTearDown
    at = QuestFollowup.at
    take = QuestFollowup.take
    finish = QuestFollowup.finish
    acks = QuestFollowup.acks
    done = QuestFollowup.done

    def level(self, value):
        for skill in self.s.char.skill:
            skill[0] = value
        self.s.char.recalc()
        self.s.char.save(self.store)

    def refused(self, kind):
        self.frames.clear()
        npc = self.s.npc_type(500)
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(npc).index(kind)))
        self.assertNotEqual(self.acks(), [0])

    def quest_drop(self, mob, material, roll):
        wanted = quests.wanted_things(self.store, self.s.char_id, self.s.inv.bag_pieces())
        return [(kind, count) for kind, count in mobs.loot_for(
            mobs.stats(mob), Roll(roll), wanted, killer_level=20, multiplier=0)
                if kind == material]

    async def test_two_medical_dailies_require_sixteen_and_pay_50000_spec_xp_once_for_25(self):
        for kind, material, mob, spec in ((18420, 60040, 1027, 8), (18421, 60041, 766, 9)):
            with self.subTest(quest=kind):
                self.at(1295, 1427)
                self.s.char.set_spec(spec, -1)
                self.level(15)
                self.refused(kind)
                self.level(16)
                self.refused(kind)  # The rewarded specialisation must be learned.
                self.s.char.set_spec(spec, 3)
                self.s.char.save(self.store)
                self.assertEqual(self.quest_drop(mob, material, .749999), [])
                qid = self.take(kind)
                self.assertEqual(self.quest_drop(mob, material, .750001), [])
                before_skill = list(self.s.char.skill[progression.MEDICINE])
                before_money = self.store.money(self.s.char_id)
                for _ in range(24):
                    self.assertEqual(self.quest_drop(mob, material, .749999), [(material, 1)])
                    self.s.inv.give_pieces(material, 1)
                self.s.count_bag()
                self.assertNotEqual(self.finish(qid), [0])
                self.assertEqual(self.s.inv.bag_pieces().get(material), 24)
                self.assertEqual(self.s.char.spec[spec][1], 0)
                self.assertEqual(self.quest_drop(mob, material, .749999), [(material, 1)])
                self.s.inv.give_pieces(material, 1)
                self.s.count_bag()
                self.assertEqual(self.quest_drop(mob, material, .749999), [])
                self.assertEqual(self.finish(qid), [0])
                self.assertNotIn(material, self.s.inv.bag_pieces())
                self.assertEqual(self.s.char.spec[spec][:2], [3, 50000])
                self.assertEqual(self.s.char.skill[progression.MEDICINE], before_skill)
                self.assertEqual(self.store.money(self.s.char_id), before_money)
                self.assertEqual(progression.Character.load(self.store, self.s.char_id).spec[spec][:2], [3, 50000])
                self.assertNotEqual(self.finish(qid), [0])
                self.refused(kind)
                self.assertEqual(self.s.char.spec[spec][:2], [3, 50000])
                tomorrow = self.s.day_start() + 86400
                with patch.object(self.s, 'day_start', return_value=tomorrow):
                    self.s._quest_status_snapshot = None
                    self.assertTrue(self.s.quest_available(quests.get(kind)))
                    self.s.char.set_spec(spec, progression.SPEC_MAX)
                    self.s._quest_status_snapshot = None
                    self.assertFalse(self.s.quest_available(quests.get(kind)))
                self.s._quest_status_snapshot = None

    async def test_academy_knives_drop_75_percent_only_when_needed_without_scanner_bonus(self):
        self.level(16)
        self.s.char.set_spec(0, 3)
        self.s.char.save(self.store)
        self.at(1295, 1425)
        def drops(wanted, chance, scanner):
            return [(t, n) for t, n in mobs.loot_for(mobs.stats(1027), Roll(chance),
                wanted, loc_id=168, killer_level=16, multiplier=scanner,
                scanner_multiplier=scanner) if t == 4203]
        self.assertEqual(drops((), 0, 3), [])
        self.take(967)
        wanted = quests.wanted_things(self.store, self.s.char_id, self.s.inv.bag_pieces())
        self.assertIn(4203, wanted)
        for scanner in (1, 3):
            self.assertEqual(drops(wanted, .749999, scanner), [(4203, 1)])
            self.assertEqual(drops(wanted, .75, scanner), [])
            self.assertEqual(sum(sum(n for _, n in drops(wanted, roll/100, scanner))
                                 for roll in range(100)), 75)
        self.assertEqual(mobs.quest_roll(1032, wanted, Roll(0)), [])
        self.s.inv.give_pieces(4203, 50)
        self.s.count_bag()
        wanted = quests.wanted_things(self.store, self.s.char_id, self.s.inv.bag_pieces())
        self.assertNotIn(4203, wanted)
        self.assertEqual(drops(wanted, 0, 3), [])

    async def test_boer_recovery_spends_only_one_proven_unused_letter_right(self):
        self.level(16)
        self.at(127, 1757)
        self.refused(18430)
        self.done(887)  # Legacy receipt: one earned letter, now genuinely lost.
        before = self.store.money(self.s.char_id)
        qid = self.take(18430)
        self.assertEqual(self.finish(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(4193), 1)
        self.assertNotEqual(self.finish(qid), [0])
        for kind in (18430, 18431, 18432, 18433):
            self.refused(kind)
        row = next(r for r in self.s.inv.rows() if r['type_id'] == 4193)
        self.store.delete_item(row['uniq'])
        retry = self.take(18430)
        self.assertEqual(self.finish(retry), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(4193), 1)
        self.assertEqual(self.store.money(self.s.char_id), before)
        self.assertFalse(self.store.quest_done(self.s.char_id, 889))
        self.assertFalse(self.store.quest_done(self.s.char_id, 893))

    async def test_lost_boer_archive_requires_progress_and_final_reward_never_reissues(self):
        self.level(16)
        self.at(127, 1757)
        self.refused(893)
        self.done(887)
        self.done(889)  # The rock was already exchanged; its archive was lost.
        qid = self.take(893)
        self.assertEqual(self.s.inv.bag_pieces().get(4197), 1)
        self.s.recover_lost_intermediates(893)
        self.assertEqual(self.s.inv.bag_pieces().get(4197), 1)
        self.assertEqual(self.finish(qid), [0])
        self.assertNotIn(4197, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(6155), 100)
        self.assertNotEqual(self.finish(qid), [0])
        self.refused(893)
        self.refused(18430)
        self.s.recover_lost_intermediates(893)
        self.assertNotIn(4197, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(6155), 100)

    async def test_bert_legacy_bank_mail_and_auction_block_duplicate_then_lost_certificate_pays_once(self):
        self.level(10)  # Assault-rifle certificate exchange requires Shooting 10.
        self.done(357)  # Completed native course, not a second free graduation.
        self.at(102, 5)
        certificate = self.s.inv.give_pieces(3742, 1)[0]
        self.store.update_item(certificate['uniq'], slot=inventory.BANK)
        saved = dict(self.store.item(certificate['uniq']))
        qid = self.take(366)
        self.assertNotIn(3742, self.s.inv.bag_pieces())
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.item(certificate['uniq']), saved)
        # Current certificates are personal. These are legacy escrow snapshots,
        # deliberately set up without bypassing the present mail/auction rules.
        self.store.delete_item(certificate['uniq'])
        mail_id = self.store.db.insert(
            'INSERT INTO mail(to_char,from_char,sent_at,items_json) VALUES(?,?,?,?)',
            (self.s.char_id, self.case.players[1].char_id, 1, json.dumps([saved])))
        self.store.db.commit()
        self.assertNotEqual(self.finish(qid), [0])
        self.assertNotIn(3742, self.s.inv.bag_pieces())
        self.store.db.execute('DELETE FROM mail WHERE id=?', (mail_id,))
        lot_id = self.store.db.insert(
            'INSERT INTO auction_lots(item_uniq,type_id,root,item_json,seller,seller_name,start_bid,hours,created_at,ends_at)'
            ' VALUES(?,?,?,?,?,?,1,24,1,?)',
            (saved['uniq'], 3742, saved['root'], json.dumps(saved), self.s.char_id, 'legacy', time.time() + 3600))
        self.store.db.commit()
        self.assertNotEqual(self.finish(qid), [0])
        self.assertNotIn(3742, self.s.inv.bag_pieces())
        self.store.db.execute('DELETE FROM auction_lots WHERE id=?', (lot_id,))
        self.store.db.commit()
        self.assertEqual(self.finish(qid), [0])
        self.assertNotIn(3742, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(5077), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(46652), 1)
        self.assertNotEqual(self.finish(qid), [0])
        self.refused(366)
        second = self.store.take_quest(self.s.char_id, 366, {}, True)  # Saved legacy instance.
        self.assertNotEqual(self.finish(second), [0])
        self.assertNotIn(3742, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(5077), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(46652), 1)


if __name__ == '__main__':
    run_cases(QuestRewardRecovery)
