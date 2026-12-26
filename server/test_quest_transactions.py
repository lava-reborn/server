"""Quest resources, history and notifications commit as one operation.

PROTOCOL.md q_st/q_co/q_ca defines one acknowledgement per request. Faults
are injected into real handlers and an isolated SQLite store: no reward may
be lost between commits, and a repeated or disconnected hand-in cannot pay
twice. This suite does not exercise concurrent sockets or PostgreSQL.
"""
import copy
import logging
import os
import random
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

os.environ.pop("LAVA_DB_URL", None)
os.environ["LAVA_DB"] = ":memory:"
sys.path.insert(0, os.path.dirname(__file__))
logging.disable(logging.CRITICAL)
import accounts  # noqa: E402
import inventory  # noqa: E402
import items  # noqa: E402
import mobs  # noqa: E402
import progression  # noqa: E402
import quests  # noqa: E402
import server  # noqa: E402
import storage  # noqa: E402
from test_quest_state import contact, session  # noqa: E402
from testkit import run_cases  # noqa: E402


class QuestTransactions(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(":memory:")
        self.previous = server.STORE
        server.STORE = self.store
        self.addCleanup(setattr, server, "STORE", self.previous)
        self.addCleanup(self.store.close)
        account, _ = self.store.register("questtxn", "local-password")
        self.cid, _ = self.store.create_character(account, "questtxn", 0, "1")
        self.s = session(self.store, char_id=self.cid)
        self.s.char = progression.Character.load(self.store, self.cid)
        for skill in self.s.char.skill:
            skill[0] = 20
        self.s.char.afro = 10000
        self.s.char.gold = 10000
        self.s.char.recalc()
        self.s.char.save(self.store)
        self.s.active = self.store.character(self.cid)
        self.s.transport = None
        self.s.closed = False
        self.s.room = None
        self.s.loc = NS(id=49, spawns=[])
        contact(self.s, 1)
        self.s.over_weight = lambda *_args: False
        self.s.fee_shown, self.s.skill_shown = {}, {}
        self.frames = []
        self.s.send = lambda command, **p: self.frames.append((command, p))
        self.q = quests.Quest(dict(
            type=900099, kind="bring_l_obj", name="transaction probe", repeatable=True,
            give=[1], take=[1], objs=[{"obj": 6043, "num": 1}],
            rew_obj=[6106], num_rew_obj=[1]))
        self.enterContext(patch.dict(quests.QUESTS, {self.q.type: self.q}))
        self.enterContext(patch.object(quests, "given_by", return_value=[self.q.type]))

    def give(self, type_id):
        fields = inventory.new_fields(type_id)
        root = fields.pop("root")
        fields["slot"] = inventory.BAG
        return self.store.create_item(self.cid, type_id, root, **fields)

    def test_recount_without_item_objectives_skips_items_but_checks_fees(self):
        message = quests.Quest(dict(type=900098, kind="del_obj", name="message", give=[1], take=[1]))
        with patch.dict(quests.QUESTS, {message.type: message}):
            self.store.take_quest(self.cid, message.type, message.fresh_progress(), True)
            with patch.object(self.s.inv, 'bag_pieces', side_effect=AssertionError), \
                    patch.object(self.s, 'fee_recount') as fees:
                self.s.count_bag()
                fees.assert_called_once_with()
        self.assertEqual(self.frames, [])

    def test_recount_reads_once_for_bring_and_delivery_and_rechecks_locks(self):
        delivery = quests.Quest(dict(type=900098, kind="del_obj", name="delivery",
                                     give=[1], take=[1], obj=6104))
        with patch.dict(quests.QUESTS, {delivery.type: delivery}):
            qids = [self.store.take_quest(self.cid, q.type, q.fresh_progress(), False)
                    for q in (self.q, delivery)]
            first = self.give(6043)
            second = self.give(6104)
            self.give(6106)
            with patch.object(self.s.inv, 'bag_pieces', wraps=self.s.inv.bag_pieces) as read:
                self.s.count_bag()
                read.assert_called_once_with({6043, 6104})
            self.assertEqual([p['q_id'] for _, p in self.frames], qids)
            self.assertTrue(all(self.store.quest(i)['complete'] for i in qids))
            self.frames.clear()
            self.s.count_bag()
            self.assertEqual(self.frames, [])
            self.s.inv.locked.add(first['uniq'])
            self.store.update_item(second['uniq'], slot=inventory.BANK)
            self.s.count_bag()
            self.assertEqual([p['complete'] for _, p in self.frames], [0, 0])
            self.assertFalse(any(self.store.quest(i)['complete'] for i in qids))
            self.s.inv.locked.remove(first['uniq'])
            self.store.update_item(second['uniq'], slot=inventory.BAG)
            self.frames.clear()
            self.s.count_bag()
            self.assertEqual([p['complete'] for _, p in self.frames], [1, 1])

    def take_ready(self):
        self.give(6043)
        progress = self.q.bag_progress(self.s.inv.bag_pieces())
        return self.store.take_quest(self.cid, self.q.type, progress, True)

    def hand_in(self, qid):
        self.s.cmd_q_co(dict(q_id=qid, mob=1, obj_idx=0))

    def history(self):
        return self.store.db.execute(
            "SELECT COUNT(*) AS n FROM char_quests_done WHERE char_id=? AND type=?",
            (self.cid, self.q.type)).fetchone()["n"]

    def test_error_after_history_write_restores_quest_and_input(self):
        qid = self.take_ready()
        snapshot = self.s.quest_status_state(self.q.type)
        with patch.object(self.s.inv, "give_pieces", side_effect=RuntimeError("reward failed")):
            self.hand_in(qid)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.history(), 0)
        self.assertEqual(self.s.inv.bag_pieces().get(6043), 1)
        self.assertNotIn(6106, self.s.inv.bag_pieces())
        self.assertEqual([p["res"] for n, p in self.frames if n == "cmdAck"], [1])
        self.assertFalse(any(n.startswith("ss_") for n, _p in self.frames))
        self.assertIsNot(self.s.quest_status_state(self.q.type), snapshot)
        self.frames.clear()
        self.hand_in(qid)
        self.assertEqual(self.history(), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 1)

    def test_same_instance_hand_in_twice_pays_once(self):
        qid = self.take_ready()
        self.hand_in(qid)
        self.hand_in(qid)
        self.assertEqual(self.history(), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 1)
        self.assertEqual([p["res"] for n, p in self.frames if n == "cmdAck"],
                         [0, server.RES_NO_SUCH])

    def test_forgetting_required_specialisation_cannot_spend_inputs_or_reward_until_relearned(self):
        self.q.requires_spec = [2]
        self.s.char.set_spec(2, 1)
        qid = self.take_ready()
        self.s.char.forget_spec(2)
        before = (self.store.money(self.cid), self.s.inv.rows(), self.s.char.rows())
        self.hand_in(qid)
        self.assertEqual((self.store.money(self.cid), self.s.inv.rows(), self.s.char.rows()), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.history(), 0)
        self.assertEqual([p['res'] for cmd, p in self.frames if cmd == 'cmdAck'], [server.RES_NOT_AVAILABLE])
        self.frames.clear()
        self.s.char.set_spec(2, 0)
        self.hand_in(qid)
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.history(), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 1)

    def test_halfa_provisions_consumes_abu_bakr_quest_ful_and_rewards_once(self):
        self.q = quests.QUESTS[148]
        self.store.finish_quest(0, self.cid, 147)
        self.assertIn(334, items.stock_for(155, 50))
        self.assertIn(333, items.stock_for(155, 50))
        self.assertEqual(self.q.drops, [(t, 333, 0.3) for t in range(287, 299)])
        self.assertEqual(items.params_of(333)['weight'], 5000)
        self.assertEqual(items.params_of(334)['weight'], 2000)
        self.assertEqual(inventory.Inventory.pieces_weight(333, 5), 25000)
        self.assertEqual(inventory.Inventory.pieces_weight(334, 1), 2000)
        self.assertIn('5 мешков фасоли', self.q.texts[1])
        self.assertIn(334, items.stock_for(81, 35))
        contact(self.s, 718)
        for _ in range(6):
            self.give(333)
        wrong_ful = self.give(6899)
        self.assertEqual(self.q.bag_progress(self.s.inv.bag_pieces())['obj_num'], [5, 0])
        ful = self.give(334)
        progress = self.q.bag_progress(self.s.inv.bag_pieces())
        self.assertEqual(progress['obj_num'], [5, 1])
        qid = self.store.take_quest(self.cid, self.q.type, progress, True)
        before = self.s.char.afro
        self.hand_in(qid)
        self.assertIsNone(self.store.quest(qid))
        self.assertIsNone(self.store.item(ful['uniq']))
        self.assertIsNotNone(self.store.item(wrong_ful['uniq']))
        self.assertEqual(self.s.inv.bag_pieces().get(333), 1)
        self.assertEqual(self.s.char.afro - before, self.q.rew_afro)
        self.assertEqual(self.history(), 1)
        self.hand_in(qid)
        self.assertEqual(self.s.char.afro - before, self.q.rew_afro)
        self.assertEqual(self.history(), 1)

    def test_halfa_provisions_quest_loot_supplies_beans_not_ful(self):
        q = quests.QUESTS[148]
        rng = random.Random(148)
        drops = [t for _ in range(200)
                 for t, _n in mobs.loot_for(mobs.stats(287), rng, {333})]
        self.assertIn(333, drops)
        self.assertNotIn(334, drops)
        self.assertEqual(q.bag_progress({333: 5, 334: 1})['obj_num'], [5, 1])
        plain = [t for _ in range(200)
                 for t, _n in mobs.loot_for(mobs.stats(287), rng)]
        self.assertNotIn(333, plain)

    def test_halfa_provisions_four_sacks_cannot_be_handed_in(self):
        self.q = quests.QUESTS[148]
        self.store.finish_quest(0, self.cid, 147)
        contact(self.s, 718)
        for _ in range(4):
            self.give(333)
        self.give(334)
        before_items = self.s.inv.bag_pieces()
        progress = self.q.bag_progress(before_items)
        self.assertEqual(progress["obj_num"], [4, 1])
        self.assertFalse(self.q.is_complete(progress))
        qid = self.store.take_quest(self.cid, self.q.type, progress, False)
        before_money = self.s.char.afro
        self.hand_in(qid)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces(), before_items)
        self.assertEqual(self.s.char.afro, before_money)
        self.assertEqual(self.history(), 0)

    def test_failed_take_rolls_back_start_item_and_instance(self):
        self.q.start_obj = [(6043, 1)]
        original = self.store.take_quest
        def fail(*args, **kwargs):
            original(*args, **kwargs)
            raise RuntimeError("take failed after insert")
        with patch.object(self.store, "take_quest", fail):
            self.s.cmd_q_st(dict(mob=1, q_idx=0))
        self.assertEqual(self.store.quests(self.cid), [])
        self.assertNotIn(6043, self.s.inv.bag_pieces())
        self.assertFalse(any(n.startswith("ss_") or n.startswith("q_di") for n, _p in self.frames))

    def test_failed_cancel_preserves_instance_and_lent_items(self):
        qid = self.take_ready()
        self.q.start_obj = [(6043, 1)]
        original = self.s.inv.reclaim_pieces
        def fail(*args):
            original(*args)
            raise RuntimeError("cancel failed after reclaim")
        with patch.object(self.s.inv, "reclaim_pieces", fail):
            self.s.cmd_q_ca(dict(q_id=qid))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces().get(6043), 1)
        self.assertEqual([p["res"] for n, p in self.frames if n == "cmdAck"], [1])

    def test_commit_failure_restores_character_and_all_database_writes(self):
        qid = self.take_ready()
        self.q.rew_afro = 100
        before = copy.deepcopy(self.s.char.__dict__)
        raw = self.store.db.raw
        proxy = NS(commit=lambda: (_ for _ in ()).throw(RuntimeError("commit failed")),
                   rollback=raw.rollback)
        with patch.object(type(self.store.db), "raw", property(lambda _db: proxy)), \
                patch.object(self.s, "close") as close:
            self.hand_in(qid)
        close.assert_called_once_with(force=True)
        self.assertEqual(self.s.char.__dict__, before)
        self.assertEqual(self.store.character(self.cid)["afro"], 10000)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.history(), 0)
        self.assertNotIn(6106, self.s.inv.bag_pieces())

    def test_lost_database_commit_reply_cannot_overwrite_committed_reward(self):
        qid = self.take_ready()
        self.q.rew_afro = 100
        raw = self.store.db.raw

        def commit():
            raw.commit()
            raise ConnectionError("database committed but its reply was lost")

        def close(force):
            self.assertTrue(force)
            self.s.char.save(self.store)

        proxy = NS(commit=commit, rollback=raw.rollback)
        with patch.object(type(self.store.db), "raw", property(lambda _db: proxy)), \
                patch.object(self.s, "close", side_effect=close) as closed:
            self.hand_in(qid)
        closed.assert_called_once_with(force=True)
        self.assertEqual(self.store.character(self.cid)["afro"], 10100)
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.history(), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 1)
        self.assertFalse(any(command == "cmdAck" for command, _params in self.frames))

    def test_unreadable_commit_result_does_not_save_stale_character(self):
        qid = self.take_ready()
        raw = self.store.db.raw
        proxy = NS(commit=lambda: (_ for _ in ()).throw(ConnectionError("lost database")),
                   rollback=raw.rollback)
        with patch.object(type(self.store.db), "raw", property(lambda _db: proxy)), \
                patch.object(progression.Character, "load", side_effect=ConnectionError("offline")), \
                patch.object(self.s, "close") as closed:
            self.hand_in(qid)
        closed.assert_called_once_with(force=True)
        self.assertIsNone(self.s.char)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.history(), 0)

    def test_lost_database_reply_refunds_committed_unfulfilled_trip(self):
        qid = self.take_ready()
        self.q.cost_afro = 200
        self.q.rew_obj = []
        self.s.gx, self.s.gy = 0, 0
        raw = self.store.db.raw

        def commit():
            raw.commit()
            raise ConnectionError("database committed but its reply was lost")

        proxy = NS(commit=commit, rollback=raw.rollback)
        with patch.object(type(self.store.db), "raw", property(lambda _db: proxy)), \
                patch.object(server.travel, "is_quest_way", return_value=True), \
                patch.object(server.travel, "plan_quest_way"), \
                patch.object(self.s, "close") as closed:
            self.hand_in(qid)
        closed.assert_called_once_with(force=True)
        self.assertEqual(self.store.character(self.cid)["afro"], 10000)
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.history(), 1)

    def test_success_frames_are_published_after_commit(self):
        qid = self.take_ready()
        raw = self.store.db.raw
        committed = []
        def commit():
            raw.commit()
            committed.append(True)
        proxy = NS(commit=commit, rollback=raw.rollback)
        def send(command, **p):
            self.assertTrue(committed, command)
            self.frames.append((command, p))
        self.s.send = send
        with patch.object(type(self.store.db), "raw", property(lambda _db: proxy)):
            self.hand_in(qid)
        self.assertEqual([p["res"] for n, p in self.frames if n == "cmdAck"], [0])

    def test_lost_success_reply_does_not_rollback_or_duplicate_reward(self):
        qid = self.take_ready()
        def disconnect(command, **_params):
            if command == "cmdAck":
                raise ConnectionError("client lost success acknowledgement")
        self.s.send = disconnect
        with self.assertRaises(ConnectionError):
            self.hand_in(qid)
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.history(), 1)
        self.s.send = lambda command, **p: self.frames.append((command, p))
        self.hand_in(qid)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 1)
        self.assertEqual(self.history(), 1)

    def test_lost_way_reply_does_not_skip_committed_travel(self):
        qid = self.take_ready()
        self.s.gx, self.s.gy = 0, 0

        def disconnect(command, **_params):
            if command == "cmdAck":
                raise ConnectionError("client lost travel acknowledgement")

        self.s.send = disconnect
        with patch.object(server.travel, "is_quest_way", return_value=True), \
                patch.object(server.travel, "plan_quest_way"), \
                patch.object(self.s, "hand_in_way") as follow:
            with self.assertRaises(ConnectionError):
                self.hand_in(qid)
        follow.assert_called_once_with(qid, self.q)
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.history(), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 1)

    def test_caught_nested_database_failure_cannot_commit_partial_work(self):
        db = self.store.db
        db.execute("CREATE TABLE atomic_probe (n INTEGER)")
        db.commit()
        with self.assertRaises(RuntimeError):
            with storage.atomic(db):
                db.execute("INSERT INTO atomic_probe VALUES (1)")
                db.commit()
                try:
                    with db:
                        db.execute("INSERT INTO atomic_probe VALUES (2)")
                        raise ValueError("inner operation failed")
                except ValueError:
                    pass
                db.execute("INSERT INTO atomic_probe VALUES (3)")
        self.assertEqual(db.execute("SELECT COUNT(*) AS n FROM atomic_probe").fetchone()["n"], 0)


class AccountDailyGold(unittest.TestCase):
    setUp = QuestTransactions.setUp
    hand_in = QuestTransactions.hand_in

    def give(self, type_id):
        return self.s.inv.create(type_id)

    def take_ready(self):
        self.give(6043)
        progress = self.q.bag_progress(self.s.inv.bag_pieces())
        return self.store.take_quest(self.s.char_id, self.q.type, progress, True)

    def prepare(self):
        self.q.per_day, self.q.rew_gold = 1, 2
        self.day = self.s.day_start()
        account = self.store.character(self.cid)['account_id']
        cid, _ = self.store.create_character(account, 'DailyAlt', 0, '1')
        other = session(self.store, char_id=cid)
        other.char = progression.Character.load(self.store, cid)
        for skill in other.char.skill:
            skill[0] = 20
        other.char.recalc()
        other.char.save(self.store)
        other.active = self.store.character(cid)
        other.transport, other.closed = None, False
        other.over_weight = lambda *_args: False
        other.fee_shown, other.skill_shown = {}, {}
        other.send = lambda command, **p: self.frames.append((command, p))
        contact(other, 1)
        return other

    def test_only_daily_direct_gold_rewards_are_account_limited(self):
        self.assertEqual({q.type for q in quests.QUESTS.values() if q.account_daily_gold},
                         {51, 54, 55, 62, 221, 18460})
        for kind in (9, 10, 20, 23, 140, 157, 301, 18223, 18405):
            self.assertFalse(quests.get(kind).account_daily_gold, kind)
        for q in quests.QUESTS.values():
            if q.account_daily_gold:
                note = 'Задание можно выполнить один раз в сутки на аккаунт.'
                self.assertEqual(q.texts[1].count(note), 1)
                self.assertEqual(quests.served(q, quests.START, q.texts[1]), q.texts[1])

    def test_other_character_cannot_take_or_finish_until_the_exact_next_reset(self):
        other = self.prepare()
        qid = self.take_ready()
        first = self.s
        self.s = other
        alt_qid = self.take_ready()
        cached = other.quest_status_state(self.q.type)
        self.s = first
        before_gold = first.char.gold
        self.hand_in(qid)
        self.assertEqual(first.char.gold - before_gold, 2)
        self.assertFalse(other.quest_available(self.q))
        self.assertFalse(other.quest_available(self.q, cached))
        self.s = other
        before = other.char.gold, other.inv.rows()
        with patch.object(server.time, 'time', return_value=self.day + 86399.99):
            self.hand_in(alt_qid)
            self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'][-1],
                             server.RES_NOT_AVAILABLE)
            other.cmd_q_st(dict(mob=1, q_idx=0))
        self.assertEqual((other.char.gold, other.inv.rows()), before)
        self.assertIsNotNone(self.store.quest(alt_qid))
        with patch.object(server.time, 'time', return_value=self.day + 86400):
            self.assertTrue(other.quest_available(self.q))
            self.hand_in(alt_qid)
        self.assertIsNone(self.store.quest(alt_qid))
        self.assertEqual(other.char.gold - before[0], 2)

    def test_failed_reward_releases_claim_and_preserves_input_for_retry(self):
        other = self.prepare()
        qid = self.take_ready()
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('reward failed')):
            self.hand_in(qid)
        self.assertFalse(self.store.account_daily_quest_claimed(other.char_id, self.q.type, self.day))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces().get(6043), 1)
        self.hand_in(qid)
        self.assertTrue(self.store.account_daily_quest_claimed(other.char_id, self.q.type, self.day))

    def test_legacy_history_counts_but_other_quests_and_accounts_are_independent(self):
        other = self.prepare()
        self.store.finish_quest(0, self.cid, self.q.type, when=self.day + 1)
        self.assertFalse(other.quest_available(self.q))
        with storage.atomic(self.store.db):
            self.assertFalse(self.store.claim_account_daily_quest(other.char_id, self.q.type, self.day))
            self.assertTrue(self.store.claim_account_daily_quest(other.char_id, 51, self.day))
        aid, _ = self.store.register('daily-independent', 'test-only')
        cid, _ = self.store.create_character(aid, 'DailyIndependent', 0, '1')
        with storage.atomic(self.store.db):
            self.assertTrue(self.store.claim_account_daily_quest(cid, self.q.type, self.day))
        # A new claim persists independently of character history cleanup.
        self.store.db.execute('DELETE FROM char_quests_done')
        self.store.db.commit()
        self.assertTrue(self.store.account_daily_quest_claimed(cid, self.q.type, self.day))

    def test_two_connections_competing_from_different_characters_claim_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'daily-gold.sqlite')
            setup = accounts.Store(path)
            aid, _ = setup.register('daily-race', 'test-only')
            chars = [setup.create_character(aid, 'DailyRace%d' % n, 0, '1')[0] for n in range(2)]
            setup.close()
            gate, results, errors = threading.Barrier(2), [], []
            def race(cid):
                store = None
                try:
                    store = accounts.Store(path)
                    gate.wait(timeout=5)
                    with storage.atomic(store.db):
                        won = store.claim_account_daily_quest(cid, 51, 86400)
                        if won:
                            store.finish_quest(0, cid, 51, when=86401)
                        results.append(won)
                except Exception as exc:
                    errors.append(repr(exc))
                finally:
                    if store is not None:
                        store.close()
            threads = [threading.Thread(target=race, args=(cid,)) for cid in chars]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(errors, [])
            self.assertEqual(sorted(results), [False, True])

    def test_new_account_does_not_inherit_claims_under_reused_id(self):
        self.store.db.execute(
            'INSERT INTO account_daily_quest_claims (account_id,type,day) VALUES (?,?,?)', (2, 51, 86400))
        self.store.db.commit()
        aid, _ = self.store.register('new-daily-account', 'test-only')
        self.assertEqual(aid, 2)
        cid, _ = self.store.create_character(aid, 'NewDailyAccount', 0, '1')
        self.assertFalse(self.store.account_daily_quest_claimed(cid, 51, 86400))


class BertExchanges(unittest.TestCase):
    setUp = QuestTransactions.setUp
    give = QuestTransactions.give
    hand_in = QuestTransactions.hand_in

    def prepare(self, kind=4):
        self.q = quests.get(kind)
        self.s.loc = NS(id=102, spawns=[])
        contact(self.s, 5)
        self.store.finish_quest(0, self.cid, 357)
        certificate = self.give(quests.BERT_CERTIFICATE)
        qid = self.store.take_quest(self.cid, kind,
                                    self.q.bag_progress(self.s.inv.bag_pieces()), True)
        self.frames.clear()
        return certificate, qid

    def shooting(self, base, bonus=0):
        for skill in self.s.char.skill:
            skill[0] = 0
        self.s.char.set_skill(progression.SHOOTING, base)
        self.s.char.bonus_skills[progression.SHOOTING] = bonus

    def test_all_thresholds_accept_effective_shooting_above_base_character_level(self):
        for kind, spec in quests.BERT_EXCHANGE_SPECS.items():
            with self.subTest(kind=kind):
                self.prepare(kind)
                minimum = progression.SPEC_MIN_SKILL[spec]
                self.shooting(minimum - 1, bonus=1)
                self.assertEqual(self.s.skill_level(), minimum - 1)
                self.assertEqual(self.q.level, minimum)  # displayed threshold stays intact
                self.assertTrue(self.s.quest_available(self.q))

    def test_equipment_bonus_allows_real_take_and_hand_in_below_base_level(self):
        certificate, old = self.prepare(366)
        self.store.drop_quest(old)
        self.shooting(9)
        self.assertFalse(self.s.quest_available(self.q))
        self.s.char.bonus_skills[progression.SHOOTING] = 1
        self.assertTrue(self.s.quest_available(self.q))
        with patch.object(quests, 'given_by', return_value=[366]):
            self.s.cmd_q_st(dict(mob=1, q_idx=0))
        active = self.store.quests(self.cid)
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]['type'], 366)
        self.frames.clear()
        self.hand_in(active[0]['q_id'])
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertTrue(self.store.quest_done(self.cid, 366))
        self.assertIsNone(self.store.item(certificate['uniq']))
        self.assertEqual(self.s.inv.bag_pieces().get(self.q.rew_obj[0]), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(46652), 1)

    def test_low_level_stale_exchange_explains_refusal_and_keeps_inputs(self):
        certificate, qid = self.prepare(366)
        self.shooting(6)
        before = self.s.inv.bag_pieces(), self.store.money(self.cid)
        self.hand_in(qid)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'],
                         [server.RES_NOT_AVAILABLE])
        self.assertIn('Недостаточный уровень навыка для обучения. Задание и предметы сохранены.',
                      [p['entry'] for c, p in self.frames if c == 'userMsg'])
        self.assertEqual((self.s.inv.bag_pieces(), self.store.money(self.cid)), before)
        self.assertIsNotNone(self.store.item(certificate['uniq']))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(self.cid, 366))
        self.assertFalse(self.store.account_quest_claimed(self.cid, quests.BERT_EXCHANGES))

    def test_ordinary_quest_retains_base_character_level_gate(self):
        self.q.level = 10
        self.shooting(9, bonus=1)
        self.assertFalse(self.s.quest_available(self.q))
        before = self.s.inv.bag_pieces(), self.store.money(self.cid)
        self.give(6043)
        qid = self.store.take_quest(self.cid, self.q.type, {'obj_num': [1]}, True)
        self.hand_in(qid)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces().get(6043), 1)
        self.assertEqual(self.store.money(self.cid), before[1])
        self.assertNotIn(6106, self.s.inv.bag_pieces())

    def test_all_class_thresholds_and_stale_instances_keep_certificate_on_refusal(self):
        for kind, spec in quests.BERT_EXCHANGE_SPECS.items():
            with self.subTest(kind=kind):
                minimum = progression.SPEC_MIN_SKILL[spec]
                certificate, qid = self.prepare(kind)
                self.assertFalse(self.q.repeatable)
                self.assertEqual(self.q.level, minimum)
                self.assertIn('один раз на аккаунт', self.q.texts[quests.START])
                self.s.char.set_skill(progression.SHOOTING, minimum - 1)
                # Other skills stay at 20: a high character level is insufficient.
                before = self.s.inv.bag_pieces(), self.store.money(self.cid)
                self.assertFalse(self.s.quest_available(self.q))
                self.hand_in(qid)
                self.assertNotEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
                self.assertEqual((self.s.inv.bag_pieces(), self.store.money(self.cid)), before)
                self.assertIsNotNone(self.store.item(certificate['uniq']))
                self.assertIsNotNone(self.store.quest(qid))
                self.assertFalse(self.store.account_quest_claimed(self.cid, quests.BERT_EXCHANGES))
                self.s.char.set_skill(progression.SHOOTING, minimum)
                self.assertTrue(self.q.training_skill_ready(self.s.char))

    def test_one_reward_closes_all_six_for_the_account_and_keeps_stale_inputs(self):
        certificate, qid = self.prepare()
        self.hand_in(qid)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertIsNone(self.store.item(certificate['uniq']))
        self.assertEqual(self.s.inv.bag_pieces().get(5047), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(46652), 1)
        aid = self.store.character(self.cid)['account_id']
        peer, slot = self.store.create_character(aid, 'BertPeer', 0, '1')
        self.assertEqual(slot, 1)
        self.assertTrue(self.store.account_quest_claimed(peer, quests.BERT_EXCHANGES))
        self.store.finish_quest(0, peer, 357)
        self.assertEqual(quests.recover_lost_intermediates(self.store, peer, 366), [])
        with storage.atomic(self.store.db):
            self.assertFalse(self.store.claim_account_quest(peer, quests.BERT_EXCHANGES))
        for kind in quests.BERT_EXCHANGES:
            self.assertFalse(self.s.quest_available(quests.get(kind)))
        certificate, stale = self.prepare(366)
        before = self.s.inv.bag_pieces()
        self.hand_in(stale)
        self.assertNotEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertIsNotNone(self.store.item(certificate['uniq']))
        other, _ = self.store.register('bert-other-account', 'test-only')
        cid, _ = self.store.create_character(other, 'BertOther', 0, '1')
        self.assertFalse(self.store.account_quest_claimed(cid, quests.BERT_EXCHANGES))

    def test_failed_reward_rolls_back_quota_certificate_and_history(self):
        certificate, qid = self.prepare()
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('reward failure')):
            self.hand_in(qid)
        self.assertIsNotNone(self.store.item(certificate['uniq']))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertFalse(self.store.quest_done(self.cid, 4))
        self.assertFalse(self.store.account_quest_claimed(self.cid, quests.BERT_EXCHANGES))
        self.frames.clear()
        self.hand_in(qid)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertEqual(self.s.inv.bag_pieces().get(5047), 1)

    def test_legacy_exchange_is_preserved_when_character_history_is_removed(self):
        self.store.finish_quest(0, self.cid, 1895)
        accounts.preserve_bert_exchanges(self.store.db)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (self.cid,))
        self.store.db.commit()
        self.assertTrue(self.store.account_quest_claimed(self.cid, quests.BERT_EXCHANGES))
        with storage.atomic(self.store.db):
            self.assertFalse(self.store.claim_account_quest(self.cid, quests.BERT_EXCHANGES))


class DouglasRewards(unittest.TestCase):
    setUp = QuestTransactions.setUp
    give = QuestTransactions.give
    hand_in = QuestTransactions.hand_in

    def test_account_predecessor_refuses_missing_character_without_querying_store(self):
        exchange = quests.get(18410)
        for char_id in (None, 0):
            with self.subTest(char_id=char_id), patch.object(
                    self.store, 'account_quest_claimed', side_effect=AssertionError('unexpected query')):
                self.assertFalse(exchange.account_prerequisites_met(self.store, char_id))
                self.assertTrue(quests.get(9).account_prerequisites_met(self.store, char_id))
                self.s.char_id = char_id
                self.assertFalse(self.s.quest_available(exchange))

    def prepare(self):
        self.q = quests.get(10)
        self.s.loc = NS(id=183, spawns=[])
        contact(self.s, 5206)
        self.give(7620)
        return self.store.take_quest(self.cid, 10,
                                     self.q.bag_progress(self.s.inv.bag_pieces()), True)

    def ground_ingot(self):
        fields = inventory.new_fields(7620)
        return self.store.create_item(0, 7620, fields.pop('root'), **fields)

    def prepare_service(self):
        self.q = quests.get(18410)
        self.s.loc = NS(id=183, spawns=[])
        contact(self.s, 5206)
        self.give(7620)
        return self.store.take_quest(self.cid, self.q.type,
                                     self.q.bag_progress(self.s.inv.bag_pieces()), True)

    def peer(self):
        aid = self.store.character(self.cid)['account_id']
        cid, slot = self.store.create_character(aid, 'DouglasPeer', 0, '1')
        self.assertEqual(slot, 1)
        return cid

    def test_exchange_pays_one_gold_once_and_keeps_stale_inputs(self):
        qid = self.prepare()
        before = self.s.char.gold
        self.hand_in(qid)
        self.assertEqual(self.s.char.gold - before, 100)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
        self.assertFalse(self.q.repeatable)
        peer = self.peer()
        self.assertTrue(self.store.account_quest_claimed(peer, (10,)))
        self.assertFalse(self.s.quest_available(self.q))
        stale = self.prepare()
        inputs = self.s.inv.bag_pieces()
        self.hand_in(stale)
        self.assertEqual(self.s.inv.bag_pieces(), inputs)
        self.assertEqual(self.s.char.gold - before, 100)
        with storage.atomic(self.store.db):
            self.assertFalse(self.store.claim_account_quest(peer, (10,)))

    def test_old_one_of_two_instance_becomes_ready_without_changing_the_bag(self):
        # Saved under the old two-ingot requirement: count 1, complete false.
        for path in ('journal', 'bag', 'hand_in'):
            with self.subTest(path=path):
                qid = self.prepare()
                self.store.update_quest(qid, {'obj_num': [1]}, False)
                self.frames.clear()
                if path == 'journal':
                    self.s.cmd_q_di(dict(q_id=qid))
                    row = self.store.quest(qid)
                    self.assertTrue(row['complete'])
                    self.assertEqual([p['complete'] for c, p in self.frames
                                      if c == 'q_di_bring_l_obj'], [1])
                elif path == 'bag':
                    changed = quests.bring_progress(self.store, self.cid, self.s.inv.bag_pieces())
                    self.assertTrue(self.store.quest(qid)['complete'])
                    self.assertTrue(any(p['q_id'] == qid and p['complete'] == 1 for c, p in changed))
                else:
                    before = self.s.char.gold
                    self.hand_in(qid)
                    self.assertEqual(self.s.char.gold - before, 100)
                    self.assertIsNone(self.store.quest(qid))
                if path != 'hand_in':
                    self.store.drop_quest(qid, self.cid)
                    self.s.inv.take_pieces(7620, 1)

    def test_old_ready_two_ingot_instance_consumes_only_one(self):
        qid = self.prepare()
        self.give(7620)
        self.store.update_quest(qid, {'obj_num': [2]}, True)
        before = self.s.char.gold
        self.hand_in(qid)
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.s.char.gold - before, 100)
        self.assertEqual(self.s.inv.bag_pieces().get(7620), 1)

    def test_unavailable_old_instances_can_be_cancelled_without_losing_inputs(self):
        for kind in (10, 1895):
            with self.subTest(kind=kind):
                if kind == 10:
                    qid = self.prepare()
                    group = (10,)
                else:
                    self.q = quests.get(kind)
                    self.store.finish_quest(0, self.cid, 357)
                    self.give(quests.BERT_CERTIFICATE)
                    qid = self.store.take_quest(self.cid, kind, {'obj_num': [1]}, True)
                    group = quests.BERT_EXCHANGES
                with storage.atomic(self.store.db):
                    self.assertTrue(self.store.claim_account_quest(self.cid, group))
                before = self.s.inv.bag_pieces(), self.store.money(self.cid)
                self.frames.clear()
                self.s.cmd_q_ca(dict(q_id=qid))
                self.assertIsNone(self.store.quest(qid))
                self.assertEqual((self.s.inv.bag_pieces(), self.store.money(self.cid)), before)
                self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
                self.assertTrue(self.store.account_quest_claimed(self.cid, group))

    def test_failed_exchange_rolls_back_quota_and_ingots(self):
        qid = self.prepare()
        before = self.s.inv.bag_pieces(), self.store.money(self.cid)
        with patch.object(self.store, 'finish_quest', side_effect=RuntimeError('history failure')):
            self.hand_in(qid)
        self.assertEqual((self.s.inv.bag_pieces(), self.store.money(self.cid)), before)
        self.assertFalse(self.store.account_quest_claimed(self.cid, (10,)))
        self.assertIsNotNone(self.store.quest(qid))

    def test_gold_pickup_remains_repeatable_after_the_first_quest(self):
        self.store.finish_quest(0, self.cid, 10)
        for owner in (self.cid, self.cid, self.peer()):
            row = self.ground_ingot()
            self.store.pick_up([row['uniq']], owner, inventory.BAG)
            self.assertEqual(self.store.item(row['uniq'])['char_id'], owner)

    def test_repeat_service_requires_first_account_reward_even_for_stale_instances(self):
        qid = self.prepare_service()
        self.assertFalse(self.s.quest_available(self.q))
        before = self.s.inv.bag_pieces(), self.store.money(self.cid)
        self.hand_in(qid)
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'],
                         [server.RES_NOT_AVAILABLE])
        self.assertEqual((self.s.inv.bag_pieces(), self.store.money(self.cid)), before)
        self.assertIsNotNone(self.store.quest(qid))

    def test_first_reward_unlocks_repeat_cashing_without_daily_limit(self):
        first = self.prepare()
        before = self.s.char.gold
        self.hand_in(first)
        self.assertEqual(self.s.char.gold - before, 100)
        peer = self.peer()
        service = quests.get(18410)
        self.assertTrue(service.account_prerequisites_met(self.store, peer))
        self.assertTrue(service.repeatable and service.service)
        self.assertFalse(service.account_once_group)
        self.assertFalse(service.account_daily_gold)
        self.assertNotIn(service.type, quests.repeatable_types())
        with patch.object(self.s, 'daily_available', return_value=0):
            for i in range(2):
                qid = self.prepare_service()
                self.assertTrue(self.s.quest_available(self.q))
                self.frames.clear()
                self.hand_in(qid)
                self.assertEqual(self.s.char.gold - before, 100 + 95 * (i + 1))
                self.assertIsNone(self.store.quest(qid))
                self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])
                self.hand_in(qid)
                self.assertEqual(self.s.char.gold - before, 100 + 95 * (i + 1))
                self.assertNotIn(7620, self.s.inv.bag_pieces())

    def test_repeat_cashing_failure_rolls_back_ingot_history_and_money(self):
        self.store.finish_quest(0, self.cid, 10)
        qid = self.prepare_service()
        before = self.s.inv.bag_pieces(), self.store.money(self.cid)
        with patch.object(self.store, 'finish_quest', side_effect=RuntimeError('history failure')):
            self.hand_in(qid)
        self.assertEqual((self.s.inv.bag_pieces(), self.store.money(self.cid)), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.hand_in(qid)
        self.assertEqual(self.s.char.gold, before[1][1] + 95)

    def test_old_nubian_gold_rewards_survive_character_history_removal(self):
        for kind in (9, 10):
            self.store.finish_quest(0, self.cid, kind)
        accounts.preserve_nubian_gold_rewards(self.store.db)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (self.cid,))
        self.store.db.commit()
        peer = self.peer()
        for kind in (9, 10):
            self.assertTrue(self.store.account_quest_claimed(peer, (kind,)))
            self.assertEqual(quests.get(kind).account_once_group, (kind,))
        self.assertTrue(quests.get(18410).account_prerequisites_met(self.store, peer))


class AccountEquipmentRewards(unittest.TestCase):
    setUp = QuestTransactions.setUp
    give = QuestTransactions.give
    hand_in = QuestTransactions.hand_in
    take_ready = QuestTransactions.take_ready

    def prepare(self, kind=269):
        self.q.type = kind
        self.enterContext(patch.dict(quests.QUESTS, {kind: self.q}))
        self.q.repeatable = 0
        self.q.rew_obj = [60055]
        self.q.num_rew_obj = [1]
        self.q.rew_also = [(6106, 3)]
        self.q.rew_afro = 17
        return self.take_ready()

    def test_only_reserved_quest_keeps_account_equipment_limit(self):
        self.assertEqual({q.type for q in quests.QUESTS.values() if q.account_equipment_rewards},
                         {269})
        self.assertEqual(quests.get(269).account_equipment_rewards, frozenset({7085}))
        note = 'Снаряжение за это задание выдаётся один раз на аккаунт.'
        for kind in (20, 32, 40, 269, 18441):
            q = quests.get(kind)
            self.assertFalse(q.repeatable)
            if kind == 269:
                self.assertIn(note, q.texts[quests.START])
            else:
                self.assertNotIn(note, q.texts[quests.START])

    def test_first_reward_pays_equipment_and_other_prizes(self):
        qid = self.prepare()
        self.hand_in(qid)
        self.assertEqual(self.s.inv.bag_pieces().get(60055), 1)
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 3)
        self.assertTrue(self.store.account_quest_claimed(self.cid, (self.q.type,)))
        self.assertTrue(self.store.quest_done(self.cid, self.q.type))

    def test_peer_history_removes_only_equipment_and_keeps_story_completion(self):
        qid = self.prepare()
        aid = self.store.character(self.cid)['account_id']
        peer, slot = self.store.create_character(aid, 'EquipmentPeer', 0, '1')
        self.assertEqual(slot, 1)
        self.store.finish_quest(0, peer, self.q.type)
        before = self.store.money(self.cid)
        self.hand_in(qid)
        self.assertIsNone(self.store.quest(qid))
        self.assertTrue(self.store.quest_done(self.cid, self.q.type))
        self.assertNotIn(60055, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 3)
        self.assertEqual(self.store.money(self.cid), (before[0] + 17, before[1]))
        self.assertEqual([p['res'] for c, p in self.frames if c == 'cmdAck'], [0])

    def test_peer_history_does_not_remove_story_equipment(self):
        aid = self.store.character(self.cid)['account_id']
        peer, slot = self.store.create_character(aid, 'EquipmentPeer', 0, '1')
        self.assertEqual(slot, 1)
        for kind in (20, 32, 40, 18441):
            with self.subTest(quest=kind):
                catalogue = quests.get(kind)
                self.assertFalse(catalogue.account_equipment_rewards)
                qid = self.prepare(kind)
                self.q.rew_obj = list(catalogue.rew_obj)
                self.q.num_rew_obj = list(catalogue.num_rew_obj)
                self.store.finish_quest(0, peer, kind)
                self.hand_in(qid)
                self.assertTrue(self.store.quest_done(peer, kind))
                self.assertTrue(self.store.quest_done(self.cid, kind))
                for obj, num in zip(self.q.rew_obj, self.q.num_rew_obj):
                    self.assertEqual(self.s.inv.bag_pieces().get(obj), num)
                self.assertEqual(self.store.db.execute(
                    'SELECT COUNT(*) AS n FROM account_quest_claims WHERE type=?',
                    (kind,)).fetchone()['n'], 0)

    def test_reward_failure_rolls_back_quota_input_and_history(self):
        qid = self.prepare()
        with patch.object(self.s.inv, 'give_pieces', side_effect=RuntimeError('reward failure')):
            self.hand_in(qid)
        self.assertFalse(self.store.account_quest_claimed(self.cid, (self.q.type,)))
        self.assertFalse(self.store.quest_done(self.cid, self.q.type))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces().get(6043), 1)
        self.hand_in(qid)
        self.assertEqual(self.s.inv.bag_pieces().get(60055), 1)

    def test_overweight_refusal_does_not_spend_quota(self):
        qid = self.prepare()
        self.s.over_weight = lambda *_args: True
        with patch.object(server, 'QUEST_ITEMS_PAST_WEIGHT', False):
            self.hand_in(qid)
        self.assertFalse(self.store.account_quest_claimed(self.cid, (self.q.type,)))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces().get(6043), 1)

    def test_lost_shared_claim_still_completes_story_without_equipment(self):
        qid = self.prepare()
        with patch.object(self.store, 'claim_account_quest', return_value=False):
            self.hand_in(qid)
        self.assertTrue(self.store.quest_done(self.cid, self.q.type))
        self.assertNotIn(60055, self.s.inv.bag_pieces())
        self.assertEqual(self.s.inv.bag_pieces().get(6106), 3)

    def test_repeatable_equipment_service_keeps_its_existing_rules(self):
        qid = self.prepare()
        self.q.repeatable = 1
        self.hand_in(qid)
        self.assertEqual(self.s.inv.bag_pieces().get(60055), 1)
        self.assertEqual(self.store.db.execute(
            'SELECT COUNT(*) AS n FROM account_quest_claims WHERE type=?',
            (self.q.type,)).fetchone()['n'], 0)

    def test_migration_preserves_only_reserved_reward_after_history_deletion(self):
        for kind in (20, 32, 40, 269, 18441):
            self.store.finish_quest(0, self.cid, kind)
        accounts.preserve_equipment_rewards(self.store.db)
        self.store.db.execute('DELETE FROM char_quests_done WHERE char_id=?', (self.cid,))
        self.store.db.commit()
        self.assertTrue(self.store.account_quest_claimed(self.cid, (269,)))
        for kind in (20, 32, 40, 18441):
            self.assertFalse(self.store.account_quest_claimed(self.cid, (kind,)))


if __name__ == "__main__":
    try:
        run_cases(QuestTransactions, AccountDailyGold, BertExchanges, DouglasRewards,
                  AccountEquipmentRewards)
    finally:
        server.STORE.close()
