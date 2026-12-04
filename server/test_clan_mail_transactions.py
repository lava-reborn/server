"""Clan broadcast postage and delivery share one authoritative transaction."""
import unittest
from unittest.mock import patch

import mail
import test_mail_gold_loot as fixtures
from testkit import run_cases


class ClanMailTransactions(unittest.TestCase):
    def setUp(self):
        case = fixtures.MailGoldLootTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.store, self.s, self.box = case.store, case.s, case.box
        self.cid, self.recipient = case.cid, case.recipient
        self.frames = case.frames
        for name, result in (
                ('clan_member', dict(clan_id=1, clan_name='Test clan')),
                ('clan_member_perms', [(self.cid, 0), (self.recipient, 0)])):
            manager = patch.object(self.store, name, return_value=result)
            manager.start()
            self.addCleanup(manager.stop)

    def send(self, kind=mail.CLAN):
        self.box.sndml(dict(type=kind, subj='Gathering', body='At the warehouse'))

    def state(self):
        return (self.store.money(self.cid),
                self.store.db.execute('SELECT COUNT(*) FROM mail').fetchone()[0],
                len(self.store.ledger(self.cid)))

    def test_both_tariffs_read_locked_durable_purse_and_publish_only_after_commit(self):
        for kind in (mail.CLAN, mail.CLAN_EXPRESS):
            with self.subTest(kind=kind):
                before, count, ledger_count = self.state()
                # Another committed operation is newer than the live cache.
                durable = (before[0] + 37, before[1] + 43)
                self.store.set_money(self.cid, *durable)
                fee = mail.tariff(kind, 0)
                observed = []
                original_send = self.s.send
                def send(command, **params):
                    observed.append((command, self.store.money(self.cid),
                                     getattr(self.store.db, '_atomic_depth', 0)))
                    original_send(command, **params)
                self.frames.clear()
                with patch.object(self.s, 'send', side_effect=send):
                    self.send(kind)
                expected = tuple(value - cost for value, cost in zip(durable, fee))
                self.assertEqual(self.state()[:2], (expected, count + 1))
                self.assertEqual((self.s.char.afro, self.s.char.gold), expected)
                self.assertEqual([cmd for cmd, _p in self.frames[:2]], ['cmdAck', 'ctml'])
                self.assertEqual(self.frames[0][1]['res'], mail.RES_OK)
                self.assertTrue(all(purse == expected and depth == 0
                                    for _cmd, purse, depth in observed))
                self.assertEqual(len(self.store.ledger(self.cid)), ledger_count + 2)
                self.assertEqual(self.store.ledger(self.cid)[-1]['source'], 'mail')

    def test_insufficient_durable_purse_cannot_spend_stale_memory(self):
        self.store.set_money(self.cid, 9, 0)
        before = self.state()
        self.send()
        self.assertEqual(self.state(), before)
        self.assertEqual(self.frames, [('cmdAck', dict(res=mail.RES_NOT_IN_CLAN))])

    def test_sufficient_durable_purse_is_not_refused_by_stale_memory(self):
        self.s.char.afro = self.s.char.gold = 0
        before, count, _ledger = self.state()
        self.send()
        expected = (before[0] - 10, before[1])
        self.assertEqual(self.state()[:2], (expected, count + 1))
        self.assertEqual((self.s.char.afro, self.s.char.gold), expected)

    def test_failure_after_first_letter_rolls_back_every_letter_fee_and_ledger(self):
        aid, _ = self.store.register('second-recipient', 'test-only')
        other, _ = self.store.create_character(aid, 'Other recipient', 0, '1')
        before = self.state()
        memory = (self.s.char.afro, self.s.char.gold)
        original = self.store._mail_insert
        calls = []
        def insert(*args, **kwargs):
            calls.append(args[0])
            if len(calls) == 2:
                raise RuntimeError('second letter write failed')
            return original(*args, **kwargs)
        with patch.object(self.store, 'clan_member_perms',
                          return_value=[(self.cid, 0), (self.recipient, 0), (other, 0)]), \
                patch.object(self.store, '_mail_insert', side_effect=insert):
            self.send()
        self.assertEqual(calls, [self.recipient, other])
        self.assertEqual(self.state(), before)
        self.assertEqual((self.s.char.afro, self.s.char.gold), memory)
        self.assertEqual(self.frames, [('cmdAck', dict(res=mail.RES_NOT_IN_CLAN))])
        self.assertFalse(self.s.closed)

    def test_uncertain_commit_closes_reloads_and_logout_cannot_refund_postage(self):
        for committed in (False, True):
            for kind in (mail.CLAN, mail.CLAN_EXPRESS):
                with self.subTest(committed=committed, kind=kind):
                    before, count, ledger = self.state()
                    raw = self.store.db.raw
                    class LostCommitReply:
                        def commit(self):
                            if committed:
                                raw.commit()
                            raise ConnectionError('unknown COMMIT outcome')
                        def rollback(self):
                            raw.rollback()
                    self.frames.clear()
                    self.s.closed = False
                    with patch.object(type(self.store.db), 'raw',
                                      property(lambda _db: LostCommitReply())), \
                            patch.object(self.box, 'deliver') as deliver:
                        self.send(kind)
                    fee = mail.tariff(kind, 0) if committed else (0, 0)
                    expected = tuple(value - cost for value, cost in zip(before, fee))
                    self.assertTrue(self.s.closed)
                    self.assertEqual(self.frames, [])
                    deliver.assert_not_called()
                    self.assertEqual(self.state(), (expected, count + int(committed),
                                                    ledger + int(committed)))
                    self.assertEqual((self.s.char.afro, self.s.char.gold), expected)
                    self.s.char.save(self.store)
                    self.assertEqual(self.store.money(self.cid), expected)


if __name__ == '__main__':
    run_cases(ClanMailTransactions)
