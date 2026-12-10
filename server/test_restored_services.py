"""Approved voucher/cargo services: sequential native hand-ins, fees and rollback."""
import random
import time
import unittest
from unittest.mock import patch

import accounts
import caravan_cargo
import barter
import combat
import gold_trade
import inventory
import items
import mobs
import progression
import quests
import rooms
import world
from test_release_battle import BattleFixes
from testkit import run_cases


class RestoredServices(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = BattleFixes()
        await self.case.asyncSetUp()
        self.s = self.case.players[0]
        self.store = self.case.store
        self.frames = self.s.writer.frames
        self.s.over_weight = lambda *_: False

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def at(self, loc, kind):
        location = world.location(loc)
        cell = next(cell for cell, t in location.spawns if t == kind)
        self.s.loc = self.case.room.loc = location
        self.s.room = self.case.room
        self.s.pos = cell
        self.case.room.npcs = {500: rooms.NPC(cell, kind, world.COMMONER)}

    def status(self, value, seconds=1000):
        ch = self.s.character()
        ch.premium = value
        ch.premium_until = time.time() + seconds
        ch.save(self.store)

    def acks(self):
        return [p['res'] for c, p in self.frames if c == 'cmdAck']

    def take(self, kind):
        self.frames.clear()
        npc = self.s.npc_type(500)
        self.s.cmd_q_st(dict(mob=500, q_idx=quests.given_by(npc).index(kind)))
        self.assertEqual(self.acks(), [0], kind)
        return next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == kind)

    def finish(self, qid, **extra):
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=500, q_id=qid, obj_idx=0, **extra))
        return self.acks()

    async def test_voucher_once_for_both_statuses_including_renewal_upgrade_and_replay(self):
        for self.s in self.case.players[:2]:
            self.frames = self.s.writer.frames
            self.s.over_weight = lambda *_: False
            self.at(1010, 806)
            self.status(1 if self.s is self.case.players[0] else 2)
            before = self.store.money(self.s.char_id)
            issue = self.take(quests.BAR_VOUCHER_ISSUE)
            self.assertEqual(self.finish(issue), [0])
            self.assertEqual(self.s.inv.bag_pieces().get(2186), 1)
            payout = self.take(quests.BAR_VOUCHER_PAYOUT)
            self.assertEqual(self.finish(payout), [0])
            self.assertEqual(self.store.money(self.s.char_id), (before[0], before[1] + 1000))
            self.assertNotIn(2186, self.s.inv.bag_pieces())
            self.assertFalse(combat.drops_on_death(2186))
            self.assertEqual(items.params_of(2186)['cost'], 0)
            self.assertFalse(barter.tradable(2186))
            self.assertNotEqual(self.finish(payout), [0])
            self.status(2, 100000)
            for kind in (quests.BAR_VOUCHER_ISSUE, quests.BAR_VOUCHER_PAYOUT):
                self.assertFalse(self.s.quest_available(quests.get(kind)))

    def voucher_peer(self):
        first, second = self.case.players[:2]
        aid = self.store.character(first.char_id)['account_id']
        self.store.db.execute('UPDATE characters SET account_id=?,slot=2 WHERE id=?',
                              (aid, second.char_id))
        self.store.db.commit()
        return second

    def voucher_player(self, player, status=1):
        self.s = player
        self.frames = player.writer.frames
        player.over_weight = lambda *_: False
        self.at(1010, 806)
        self.status(status)

    async def test_voucher_issuance_blocks_stale_second_character_but_not_first_payout(self):
        first, peer = self.s, self.voucher_peer()
        self.voucher_player(first)
        issue = self.take(quests.BAR_VOUCHER_ISSUE)
        self.voucher_player(peer, 2)
        stale = self.take(quests.BAR_VOUCHER_ISSUE)
        cached = peer.quest_status_state(quests.BAR_VOUCHER_ISSUE)
        self.voucher_player(first)
        self.assertEqual(self.finish(issue), [0])
        self.voucher_player(peer, 2)
        q = quests.get(quests.BAR_VOUCHER_ISSUE)
        self.assertFalse(peer.quest_available(q, cached))
        self.assertNotEqual(self.finish(stale), [0])
        self.assertNotIn(2186, peer.inv.bag_pieces())
        self.assertIsNotNone(self.store.quest(stale))
        self.voucher_player(first)
        before = self.store.money(first.char_id)
        self.assertEqual(self.finish(self.take(quests.BAR_VOUCHER_PAYOUT)), [0])
        self.assertEqual(self.store.money(first.char_id), (before[0], before[1]+1000))
        self.voucher_player(peer, 2)
        self.assertFalse(peer.quest_available(quests.get(quests.BAR_VOUCHER_PAYOUT)))

    async def test_legacy_vouchers_pay_only_once_on_same_account_and_keep_losing_item(self):
        first, peer = self.s, self.voucher_peer()
        ids = []
        for player in (first, peer):
            self.voucher_player(player)
            player.inv.give_pieces(2186, 1)
            ids.append(self.take(quests.BAR_VOUCHER_PAYOUT))
        self.voucher_player(first)
        self.assertEqual(self.finish(ids[0]), [0])
        self.voucher_player(peer)
        before = self.store.money(peer.char_id)
        self.assertNotEqual(self.finish(ids[1]), [0])
        self.assertEqual(self.store.money(peer.char_id), before)
        self.assertEqual(peer.inv.bag_pieces().get(2186), 1)
        self.assertIsNotNone(self.store.quest(ids[1]))
        # A retained receipt still blocks issuance after old character history goes.
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (first.char_id,))
        self.store.db.commit()
        first.inv.give_pieces(2186, 1)  # Another old copy is not another entitlement.
        self.voucher_player(first)
        self.assertFalse(first.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))
        self.assertFalse(first.quest_available(quests.get(quests.BAR_VOUCHER_PAYOUT)))

    async def test_legacy_payout_receipt_blocks_new_issue_without_personal_history(self):
        peer = self.voucher_peer()
        self.store.claim_account_quest(self.s.char_id, (quests.BAR_VOUCHER_PAYOUT,))
        self.store.db.commit()
        self.voucher_player(peer)
        self.assertFalse(peer.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))
        self.assertFalse(peer.quest_available(quests.get(quests.BAR_VOUCHER_PAYOUT)))

    async def test_historical_issue_migration_preserves_uncashed_payout(self):
        self.voucher_peer()
        self.voucher_player(self.s)
        self.store.finish_quest(0, self.s.char_id, quests.BAR_VOUCHER_ISSUE)
        self.s.inv.give_pieces(2186, 1)
        accounts.preserve_bar_vouchers(self.store.db)
        accounts.preserve_bar_vouchers(self.store.db)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (self.s.char_id,))
        self.store.db.commit()
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))
        self.assertFalse(self.store.account_quest_claimed(self.s.char_id, (quests.BAR_VOUCHER_PAYOUT,)))
        self.assertEqual(self.finish(self.take(quests.BAR_VOUCHER_PAYOUT)), [0])

    async def test_historical_payout_migration_spends_both_account_entitlements(self):
        first, peer = self.s, self.voucher_peer()
        self.store.finish_quest(0, first.char_id, quests.BAR_VOUCHER_PAYOUT)
        before = self.store.money(first.char_id)
        accounts.preserve_bar_vouchers(self.store.db)
        accounts.preserve_bar_vouchers(self.store.db)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (first.char_id,))
        self.store.db.commit()
        self.voucher_player(peer)
        for kind in (quests.BAR_VOUCHER_ISSUE, quests.BAR_VOUCHER_PAYOUT):
            self.assertTrue(self.store.account_quest_claimed(peer.char_id, quests.get(kind).account_once_group))
            self.assertFalse(peer.quest_available(quests.get(kind)))
        self.assertEqual(self.store.money(first.char_id), before)

    async def test_lost_legacy_voucher_recovers_before_payout_but_not_after_peer_cashout(self):
        first, peer = self.s, self.voucher_peer()
        for player in (first, peer):
            self.store.finish_quest(0, player.char_id, quests.BAR_VOUCHER_ISSUE)
            self.assertEqual(quests.recover_lost_intermediates(
                self.store, player.char_id, quests.BAR_VOUCHER_PAYOUT), [2186])
            self.assertEqual(quests.recover_lost_intermediates(
                self.store, player.char_id, quests.BAR_VOUCHER_PAYOUT), [])
            self.assertEqual(player.inv.bag_pieces().get(2186), 1)
        self.voucher_player(first)
        before = self.store.money(first.char_id)
        self.assertEqual(self.finish(self.take(quests.BAR_VOUCHER_PAYOUT)), [0])
        self.assertEqual(self.store.money(first.char_id), (before[0], before[1]+1000))
        # Already owned old copies stay intact; deleting one cannot reissue it.
        voucher = next(r for r in peer.inv.rows() if r['type_id'] == 2186)
        self.assertEqual(quests.recover_lost_intermediates(self.store, peer.char_id), [])
        self.assertEqual(self.store.item(voucher['uniq']), voucher)
        self.store.delete_item(voucher['uniq'])
        purse = self.store.money(peer.char_id)
        for consumer in (None, quests.BAR_VOUCHER_PAYOUT):
            self.assertEqual(quests.recover_lost_intermediates(self.store, peer.char_id, consumer), [])
            self.assertNotIn(2186, peer.inv.bag_pieces())
            self.assertEqual(self.store.money(peer.char_id), purse)

    async def test_voucher_recovery_respects_historical_payout_and_retained_account_receipt(self):
        first, peer = self.s, self.voucher_peer()
        self.store.finish_quest(0, peer.char_id, quests.BAR_VOUCHER_ISSUE)
        self.store.finish_quest(0, first.char_id, quests.BAR_VOUCHER_PAYOUT)
        self.assertEqual(quests.recover_lost_intermediates(self.store, peer.char_id), [])
        accounts.preserve_bar_vouchers(self.store.db)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (first.char_id,))
        self.store.db.commit()
        self.assertTrue(self.store.account_quest_claimed(peer.char_id, (quests.BAR_VOUCHER_PAYOUT,)))
        for consumer in (None, quests.BAR_VOUCHER_PAYOUT):
            self.assertEqual(quests.recover_lost_intermediates(self.store, peer.char_id, consumer), [])
            self.assertNotIn(2186, peer.inv.bag_pieces())

    async def test_failed_voucher_payout_rolls_back_item_money_and_account_receipt(self):
        self.voucher_player(self.s)
        self.s.inv.give_pieces(2186, 1)
        qid = self.take(quests.BAR_VOUCHER_PAYOUT)
        before = self.store.money(self.s.char_id)
        with patch.object(self.store, 'finish_quest', side_effect=RuntimeError('test rollback')):
            self.assertNotEqual(self.finish(qid), [0])
        self.assertFalse(self.store.account_quest_claimed(self.s.char_id, (quests.BAR_VOUCHER_PAYOUT,)))
        self.assertEqual(self.store.money(self.s.char_id), before)
        self.assertEqual(self.s.inv.bag_pieces().get(2186), 1)
        self.assertEqual(self.finish(qid), [0])

    async def test_voucher_level_and_persisted_status_rechecked_before_payment(self):
        self.at(1010, 806)
        self.status(1)
        self.s.character().set_skill(progression.SHOOTING, 11)
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_PAYOUT)))
        self.s.character().set_skill(progression.SHOOTING, 12)
        self.s.character().save(self.store)
        self.s.inv.give_pieces(2186, 1)  # Existing unclaimed native voucher.
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))
        payout = self.take(quests.BAR_VOUCHER_PAYOUT)
        before = self.store.money(self.s.char_id)
        self.store.db.execute('UPDATE characters SET premium_until=? WHERE id=?',
                              (time.time()-1, self.s.char_id))
        self.store.db.commit()
        self.assertNotEqual(self.finish(payout), [0])
        self.assertEqual(self.store.money(self.s.char_id), before)
        self.assertEqual(self.s.inv.bag_pieces().get(2186), 1)
        self.status(2)
        self.assertEqual(self.finish(payout), [0])

    async def test_issue_failure_rolls_back_receipt_and_does_not_replace_deleted_voucher(self):
        self.at(1010, 806)
        self.status(1)
        issue = self.take(quests.BAR_VOUCHER_ISSUE)
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('test rollback')):
            self.assertNotEqual(self.finish(issue), [0])
        self.assertFalse(self.store.quest_done(self.s.char_id, quests.BAR_VOUCHER_ISSUE))
        self.assertFalse(self.store.account_quest_claimed(
            self.s.char_id, quests.get(quests.BAR_VOUCHER_ISSUE).account_once_group))
        self.assertIsNotNone(self.store.quest(issue))
        self.assertEqual(self.finish(issue), [0])
        voucher = next(r for r in self.s.inv.rows() if r['type_id'] == 2186)
        self.s.inv.use_delete(dict(obj=inventory.oid_of(voucher)))
        self.assertFalse(self.s.quest_available(quests.get(quests.BAR_VOUCHER_ISSUE)))

    async def test_open_every_chapter_then_assemble_all_eleven_books(self):
        self.assertEqual(caravan_cargo.OPENING_FEES,
                         {4881: 2500, 4882: 5000, 4883: 7500, 4884: 10000})
        self.s.character().afro = 2000000
        self.s.character().save(self.store)
        before = self.store.money(self.s.char_id)[0]
        seen = set()
        spent = 0
        self.at(36, 6763)
        for pack, kind in caravan_cargo.OPENING_QUESTS.items():
            quest = quests.get(kind)
            self.assertFalse(quest.per_day)
            self.assertTrue(quest.service)
            self.assertEqual(quest.level, 0)
            self.assertEqual(quest.cost_afro, caravan_cargo.OPENING_FEES[pack])
            for chapter, num, weight in quest.rew_random:
                self.assertEqual((num, weight), (1, 1))
                self.s.inv.give_pieces(pack, 1)
                qid = self.take(kind)
                with patch.object(quests.RNG, 'choices', return_value=[(chapter, 1, 1)]):
                    self.assertEqual(self.finish(qid), [0])
                self.assertNotEqual(self.finish(qid), [0])
                self.assertEqual(self.s.inv.bag_pieces().get(chapter), 1)
                self.assertNotIn(pack, self.s.inv.bag_pieces())
                seen.add(chapter)
                self.assertTrue(combat.drops_on_death(chapter))
                spent += quest.cost_afro
        self.assertEqual(len(seen), 66)
        self.assertEqual(self.store.money(self.s.char_id)[0], before-spent)
        self.at(52, 6764)
        for kind in range(368, 379):
            quest = quests.get(kind)
            self.assertTrue(all(t in seen for t, _n in quest.wants()))
            qid = self.take(kind)
            self.assertEqual(self.finish(qid), [0])
            self.assertEqual(self.s.inv.bag_pieces().get(quest.rew_obj[0]), 1)
            spent += 25000
        self.assertEqual(self.store.money(self.s.char_id)[0], before-spent)
        self.assertFalse(seen.intersection(self.s.inv.bag_pieces()))

    async def test_missing_pack_money_and_failed_reward_never_spend_inputs(self):
        self.at(36, 6763)
        qid = self.take(18406)
        before = self.store.money(self.s.char_id)
        self.assertNotEqual(self.finish(qid), [0])
        self.s.inv.give_pieces(4881, 1)
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('test rollback')):
            self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.money(self.s.char_id), before)
        self.assertEqual(self.s.inv.bag_pieces().get(4881), 1)
        self.assertIsNotNone(self.store.quest(qid))
        self.s.character().afro = caravan_cargo.OPENING_FEES[4881] - 1
        self.s.character().save(self.store)
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces().get(4881), 1)

    async def test_each_native_camel_drops_exactly_one_pack_after_scanner_and_tables(self):
        for camel, pack in caravan_cargo.CAMEL_CARGO.items():
            stats = mobs.stats(camel)
            self.assertEqual(stats.level, {1949:8,1950:12,1951:16,1952:18}[camel])
            for scanner in (1, 3):
                loot = mobs.loot_for(stats, random.Random(12), killer_level=stats.level,
                                     multiplier=scanner, scanner_multiplier=scanner)
                self.assertEqual([(t,n) for t,n in loot if t in caravan_cargo.PACKS], [(pack,1)])
            self.assertTrue(items.params_of(pack)['exchang'])
            self.assertTrue(barter.tradable(pack))
            self.assertTrue(gold_trade.auctionable(pack))
            self.assertFalse(combat.drops_on_death(pack))
            gray = mobs.loot_for(stats, random.Random(12), killer_level=stats.level + 6)
            self.assertFalse(set(t for t, _n in gray) & caravan_cargo.PACKS)
        self.assertEqual(caravan_cargo.with_cargo([(4881,3),(4882,1),(2258,2)],1949),
                         [(2258,2),(4881,1),(4964,1)])


if __name__ == '__main__':
    run_cases(RestoredServices)
