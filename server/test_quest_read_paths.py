"""Fresh escrow rights and mutable reward-catalogue index compatibility."""
import json
import unittest
from unittest.mock import patch

import inventory
import quests
import server
import ufo_quests
from test_release_quest_content import ReleaseQuests
from testkit import run_cases
from types import SimpleNamespace as NS


class RecoveryReadPaths(unittest.TestCase):
    give = ReleaseQuests.give
    done = ReleaseQuests.done
    take = ReleaseQuests.take
    hand_in = ReleaseQuests.hand_in

    def setUp(self):
        ReleaseQuests.setUp(self)
        self.s.loc = server.world.location(127)
        self.s.room = NS(npc=lambda _id: (0, 1757, server.world.COMMONER),
                         npcs={1:NS(type_id=1757)})
        self.s.npc_type = lambda _id: 1757
        self.s.live_cell = lambda: 0

    def mail(self, payload, cid=None):
        cid = self.cid if cid is None else cid
        cursor = self.store.db.execute(
            'INSERT INTO mail(from_char,to_char,subject,body,items_json,sent_at) VALUES(?,?,?,?,?,?)',
            (cid, cid, 'fixture', '', payload, 123))
        self.store.db.commit()
        return cursor.lastrowid

    def status(self, kind=18430):
        self.frames.clear()
        self.s.cmd_q_status(dict(q_type=kind))
        return next(p['status'] for c, p in self.frames if c == 'q_status')

    def test_each_current_mail_counts_once_without_reusing_mutable_totals(self):
        raw = json.dumps([dict(type_id=4193, count=2)])
        self.mail(raw)
        self.mail(raw)
        first = quests.recovery_owned_counts(self.store, self.cid, (4193, 4194))
        first[4193] = 100
        second = quests.recovery_owned_counts(self.store, self.cid, (4193, 4194))
        self.assertEqual(second, {4193:4, 4194:0})
        self.assertEqual(quests.recovery_owned_counts(self.store, self.cid, (4194,)), {4194:0})

    def test_new_mail_bank_and_history_are_seen_by_each_native_status_request(self):
        self.done(887)
        self.assertEqual(self.status(), 1)
        mail_id = self.mail(json.dumps([dict(type_id=4193, count=1)]))
        self.assertEqual(self.status(), 0)
        self.store.db.execute('DELETE FROM mail WHERE id=?', (mail_id,))
        self.assertEqual(self.status(), 1)
        bank = self.give(4193, slot=inventory.BANK)
        self.assertEqual(self.status(), 0)
        self.store.delete_item(bank['uniq'])
        self.assertEqual(self.status(), 1)
        # Bypass the old display-history revision deliberately. Boer rights
        # must still observe another writer's current history on this request.
        self.store.db.execute(
            'INSERT INTO char_quests_done(char_id,type,done_at) VALUES(?,?,?)', (self.cid,889,1))
        self.assertEqual(self.status(), 0)

    def test_different_owner_and_auction_payload_identity_never_share_entitlements(self):
        raw = json.dumps([dict(type_id=4193, count=2)])
        self.mail(raw)
        self.assertEqual(quests.recovery_owned_counts(self.store,self.cid,(4193,)), {4193:2})
        self.assertEqual(quests.recovery_owned_counts(self.store,self.cid+1,(4193,)), {4193:0})
        # A grandfathered lot is still owned escrow. New personal letters
        # cannot be listed by handlers; the Store fixture models an old lot.
        row = self.give(4193, slot=inventory.BANK)
        lot = dict(item_uniq=row['uniq'],type_id=row['type_id'],root=row['root'],
                   item_json=json.dumps(dict(row)),seller=self.cid,
                   seller_name='Legacy',currency=0,start_bid=1,buyout=0,
                   fee=0,hours=24,created_at=1,ends_at=2)
        self.assertTrue(self.store.auction_list(row['uniq'],self.cid,lot))
        self.assertEqual(quests.recovery_owned_counts(self.store,self.cid,(4193,)), {4193:3})
        self.store.db.execute('UPDATE auction_lots SET item_json=? WHERE seller=?',
                              (json.dumps(dict(type_id=4194,count=1)),self.cid))
        self.assertIsNone(quests.recovery_owned_counts(self.store,self.cid,(4193,)))

    def test_malformed_payloads_fail_closed_and_fix_is_read_fresh(self):
        mail_id = self.mail('[]')
        for raw in ('{broken', 'null', '{}', '[1]', '[{"type_id":true}]',
                    '[{"type_id":4193,"count":0}]', '[{"type_id":4193,"count":true}]'):
            with self.subTest(payload=raw):
                self.store.db.execute('UPDATE mail SET items_json=? WHERE id=?', (raw,mail_id))
                self.assertIsNone(quests.recovery_owned_counts(self.store,self.cid,(4193,)))
        self.store.db.execute('UPDATE mail SET items_json=? WHERE id=?',
                              (json.dumps([dict(type_id=4193,count=1)]),mail_id))
        self.assertEqual(quests.recovery_owned_counts(self.store,self.cid,(4193,)), {4193:1})

    def test_large_valid_payloads_are_counted_and_large_invalid_payloads_fail_closed(self):
        large = json.dumps([dict(type_id=4193,count=1,padding='x'*3000)])
        changed = self.mail(large)
        self.mail(large)
        self.assertEqual(quests.recovery_owned_counts(self.store,self.cid,(4193,)), {4193:2})
        self.store.db.execute('UPDATE mail SET items_json=? WHERE id=?', (' '*3000+'null',changed))
        self.assertIsNone(quests.recovery_owned_counts(self.store,self.cid,(4193,)))
        self.store.db.execute('UPDATE mail SET items_json=? WHERE id=?', ('[]',changed))
        self.assertEqual(quests.recovery_owned_counts(self.store,self.cid,(4193,)), {4193:1})

    def test_final_handin_rechecks_under_write_lock_after_menu_and_replay_stays_closed(self):
        self.done(887)
        self.mail(json.dumps([dict(type_id=4881,count=1)]))
        self.assertEqual(self.status(),1)
        qid = self.take(18430,1757)
        bank = self.give(4193,slot=inventory.BANK)
        observed = []
        original = quests.boer_recovery_plan
        def plan(*args,**kwargs):
            observed.append(self.store.db.raw.in_transaction)
            return original(*args,**kwargs)
        with patch.object(quests,'boer_recovery_plan',side_effect=plan):
            self.assertEqual(self.hand_in(qid),[server.RES_NOT_AVAILABLE])
        self.assertTrue(observed and all(observed))
        self.assertIsNotNone(self.store.quest(qid))
        self.store.delete_item(bank['uniq'])
        self.assertEqual(self.hand_in(qid),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(4193),1)
        self.assertEqual(self.hand_in(qid),[server.RES_NO_SUCH])
        self.assertEqual(self.s.inv.bag_pieces().get(4193),1)

    def test_new_malformed_mail_after_take_blocks_final_without_consuming_right(self):
        self.done(887)
        self.assertEqual(self.status(),1)
        qid = self.take(18430,1757)
        mail_id = self.mail('null')
        self.assertEqual(self.hand_in(qid),[server.RES_NOT_AVAILABLE])
        self.assertIsNotNone(self.store.quest(qid))
        self.assertNotIn(4193,self.s.inv.bag_pieces())
        self.store.db.execute('DELETE FROM mail WHERE id=?',(mail_id,))
        self.assertEqual(self.hand_in(qid),[0])


class RewardCatalogueIndex(unittest.TestCase):
    @staticmethod
    def quest(kind, **reward):
        return quests.Quest(dict(type=kind,kind='del_obj',obj=0,name='fixture',**reward))

    def assert_native(self, types):
        expected = [q.type for q in quests.QUESTS.values()
                    if (set(q.rew_obj)|{t for t,_ in q.rew_also}
                        |{t for t,_,_ in q.rew_random}) & types]
        self.assertEqual(ufo_quests._reward_quests(types),expected)

    def test_real_catalogue_matches_native_scan_for_all_known_reward_forms(self):
        for types in (ufo_quests.PERSONAL,ufo_quests.CONVERTED,
                      frozenset((1571,)),frozenset((6190,1573)),frozenset()):
            self.assert_native(types)

    def test_patch_dict_add_replace_remove_and_restoration_refresh_index(self):
        table = {900001:self.quest(900001)}
        with patch.object(quests,'QUESTS',table):
            self.assert_native(ufo_quests.PERSONAL)
            legacy = self.quest(900002,rew_obj=[1571])
            with patch.dict(table,{legacy.type:legacy}):
                self.assert_native(ufo_quests.PERSONAL)
                with patch.dict(table,{legacy.type:self.quest(legacy.type)}):
                    self.assert_native(ufo_quests.PERSONAL)
                self.assert_native(ufo_quests.PERSONAL)
                del table[legacy.type]
                self.assert_native(ufo_quests.PERSONAL)
            self.assert_native(ufo_quests.PERSONAL)
        self.assert_native(ufo_quests.PERSONAL)

    def test_in_place_reward_lists_are_copied_and_rechecked(self):
        q = self.quest(900003)
        with patch.object(quests,'QUESTS',{q.type:q}):
            self.assert_native(ufo_quests.PERSONAL)
            for attr, reward in (('rew_obj',1571),('rew_also',(1570,1)),
                                 ('rew_random',(1569,1,1))):
                rows = getattr(q,attr)
                rows.append(reward)
                self.assert_native(ufo_quests.PERSONAL)
                rows.clear()
                self.assert_native(ufo_quests.PERSONAL)

    def test_catalogue_reordering_and_reload_preserve_native_order(self):
        first = self.quest(900004,rew_obj=[1571])
        second = self.quest(900005,rew_obj=[1547])
        table = {first.type:first,second.type:second}
        with patch.object(quests,'QUESTS',table):
            self.assert_native(ufo_quests.PERSONAL)
            table[first.type] = table.pop(first.type)
            self.assert_native(ufo_quests.PERSONAL)
            with patch.object(quests,'QUESTS',{first.type:first}):
                self.assert_native(ufo_quests.PERSONAL)
            self.assert_native(ufo_quests.PERSONAL)

    def test_unchanged_definitions_reuse_index_but_never_return_its_mutable_rows(self):
        first = ufo_quests._reward_index()
        result = ufo_quests._reward_quests(ufo_quests.PERSONAL)
        result.clear()
        self.assertIs(ufo_quests._reward_index(),first)
        self.assert_native(ufo_quests.PERSONAL)


if __name__ == '__main__':
    run_cases(RecoveryReadPaths,RewardCatalogueIndex)
