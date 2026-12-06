"""Durable prison bindings and transactional revocation on SQLite/PostgreSQL."""
from datetime import datetime
import json
import threading
import unittest
import uuid
from types import SimpleNamespace as NS
from unittest.mock import patch

import accounts
import bosses
import inventory
import prison_armbands as bands
import storage
from testkit import run_cases


class PrisonStorage(unittest.TestCase):
    def setUp(self):
        self.store=accounts.Store()
        self.addCleanup(self.store.close)
        aid,error=self.store.register('bands-'+uuid.uuid4().hex[:12],'local-test')
        self.assertIsNone(error)
        self.cid,_=self.store.create_character(aid,'B'+uuid.uuid4().hex[:15],0,'1')
        self.now=[datetime(2026,11,23,13,25,tzinfo=bosses.ZONE).timestamp()]
        self.enterContext(patch.object(bosses,'clock',side_effect=lambda:self.now[0]))
        self.frames=[]
        self.s=NS(char_id=self.cid,loc=NS(id=647),on_map=False,
                  send=lambda cmd,**p:self.frames.append((cmd,p)),
                  bag_changed=lambda:None)
        self.s.inv=inventory.Inventory(self.s,self.store)
        # Inventory notifications normally schedule Session.count_bag.
        self.s.inv.bag_changed=lambda:None

    def test_bound_state_survives_second_connection_and_expiry(self):
        row=self.s.inv.create(bands.TYPE)
        original=bands.metadata(self.store,row['uniq'])
        self.s.loc=NS(id=41)
        bands.reconcile(self.s,bands.DEATH_RESPAWN,647)
        other=accounts.Store()
        try:
            if storage.using_postgres(other.db):
                meta=bands.metadata(other,row['uniq'])
                self.assertEqual(meta['event_start'],original['event_start'])
                self.assertEqual(meta['expires_at'],original['expires_at'])
                self.assertEqual(meta['retained_outside'],1)
        finally:other.close()
        self.now[0]=original['expires_at']
        self.assertNotIn(bands.TYPE,self.s.inv.bag_pieces())
        bands.sweep(self.store)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertIsNone(bands.metadata(self.store,row['uniq']))

    def test_nested_failure_rolls_back_binding_deletion_and_publishes_nothing(self):
        row=self.s.inv.create(bands.TYPE)
        before=bands.metadata(self.store,row['uniq'])
        with self.assertRaises(RuntimeError):
            with storage.atomic(self.store.db):
                bands._remove(self.store,[row])
                raise RuntimeError('rollback')
        self.assertEqual(self.store.item(row['uniq']),row)
        self.assertEqual(bands.metadata(self.store,row['uniq']),before)
        self.assertEqual(self.frames,[])

    def test_legacy_migration_archives_exact_state_and_is_idempotent(self):
        fields=inventory.new_fields(bands.TYPE,2)
        row=self.store.create_item(self.cid,bands.TYPE,fields.pop('root'),**fields)
        with storage.atomic(self.store.db):bands.migrate_legacy(self.store.db)
        with storage.atomic(self.store.db):bands.migrate_legacy(self.store.db)
        archived=self.store.db.execute('SELECT * FROM prison_armband_legacy WHERE uniq=?',
                                       (row['uniq'],)).fetchone()
        self.assertEqual(json.loads(archived['snapshot_json']),row)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertIsNone(bands.metadata(self.store,row['uniq']))

    def test_voluntary_exit_removes_only_matching_owner_bands(self):
        row=self.s.inv.create(bands.TYPE)
        ordinary=self.s.inv.create(3156)
        self.s.loc=NS(id=41)
        self.assertEqual(bands.reconcile(self.s,'travel',647),1)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(self.store.item(ordinary['uniq']),ordinary)

    def test_two_competing_pickups_commit_at_most_one_owner(self):
        fields=inventory.new_fields(bands.TYPE)
        row=self.store.create_item(0,bands.TYPE,fields.pop('root'),**fields)
        bands.bind(self.store,row,bands.event_for(647))
        second,_=self.store.create_character(self.store.character(self.cid)['account_id'],
                                            'C'+uuid.uuid4().hex[:15],0,'1')
        self.assertIsNotNone(second)
        results={}
        def pick(store,cid):
            sess=NS(char_id=cid,loc=NS(id=647),send=lambda *a,**kw:None)
            sess.inv=inventory.Inventory(sess,store)
            sess.inv.total_weight=lambda:0
            sess.inv.carry_limit=lambda:100000
            acks=[]
            fighter=NS(store=store,sess=sess,ack=acks.append,ran_out=[],rc=NS(close_bag=lambda cell:None))
            bag=NS(uniqs=[row['uniq']],until={},dropped_by={},cell=0)
            bands.pickup(fighter,bag,[row])
            results[cid]=acks
        if storage.using_postgres(self.store.db):
            ready=threading.Barrier(2);errors=[]
            def worker(cid):
                db=accounts.Store()
                try:
                    ready.wait(timeout=10)
                    pick(db,cid)
                except BaseException as exc:errors.append(exc)
                finally:db.close()
            threads=[threading.Thread(target=worker,args=(cid,)) for cid in (self.cid,second)]
            for thread in threads:thread.start()
            for thread in threads:thread.join(timeout=20)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(errors,[])
        else:
            pick(self.store,self.cid);pick(self.store,second)
        self.assertEqual(sum(acks==[0] for acks in results.values()),1)
        winner=next(cid for cid,acks in results.items() if acks==[0])
        self.assertEqual(self.store.item(row['uniq'])['char_id'],winner)

    def test_stale_owner_cannot_delete_another_owners_binding(self):
        row=self.s.inv.create(bands.TYPE)
        before=bands.metadata(self.store,row['uniq'])
        self.store.update_item(row['uniq'],char_id=0)
        with storage.atomic(self.store.db):
            self.assertEqual(bands._remove(self.store,[row]),[])
        self.assertEqual(bands.metadata(self.store,row['uniq']),before)
        self.assertEqual(self.store.item(row['uniq'])['char_id'],0)

    def test_death_cap_is_global_floor_and_cannot_be_evaded_by_splitting_stock(self):
        for count in (1,2,3,4,9,10,11,33,100):
            with self.subTest(count=count):
                self.s.inv.give_pieces(bands.TYPE,count)
                plan,ground=bands.death_drop(self.s.inv,[])
                lost=sum(r['count'] for r in ground)
                self.assertEqual(lost,count*30//100)
                self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE,0),count-lost)
                self.assertTrue(all(bands.live(bands.metadata(self.store,r['uniq']),self.now[0])
                                    for r in ground))
                self.now[0]=bands.event_for(647).end
                bands.sweep(self.store)
                self.now[0]-=60

    def test_split_death_binding_and_ordinary_loot_roll_back_together(self):
        rows=self.s.inv.give_pieces(bands.TYPE,10)
        ordinary=self.s.inv.create(3156)
        before={r['uniq']:dict(r) for r in self.s.inv.rows()}
        self.frames.clear()
        original=self.store.drop_items
        def fail(*args):
            original(*args)
            raise RuntimeError('after death ownership update')
        with patch.object(self.store,'drop_items',side_effect=fail):
            with self.assertRaises(RuntimeError):
                bands.death_drop(self.s.inv,[(ordinary,None)])
        self.assertEqual({r['uniq']:dict(r) for r in self.s.inv.rows()},before)
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),10)
        self.assertTrue(all(bands.metadata(self.store,r['uniq']) for r in rows))
        self.assertEqual(self.frames,[])

    def test_settlement_window_has_one_identity_and_expires_at_minute_forty(self):
        row=self.s.inv.create(bands.TYPE)
        event=bands.event_for(647)
        self.assertEqual(event.end-event.start,40*60)
        self.now[0]=event.start+35*60
        self.assertEqual(bands.event_for(647),event)
        self.assertTrue(bands.live(bands.metadata(self.store,row['uniq']),self.now[0]))
        self.now[0]=event.end
        self.assertIsNone(bands.event_for(647))
        self.assertFalse(bands.live(bands.metadata(self.store,row['uniq']),self.now[0]))

    def test_ten_separate_stacks_still_drop_three_pieces(self):
        for _ in range(10):
            self.s.inv.create(bands.TYPE)
        plan,ground=bands.death_drop(self.s.inv,[])
        self.assertEqual(sum(r['count'] for r in ground),3)
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),7)

    def test_new_split_binding_failure_rolls_back_both_halves(self):
        row=self.s.inv.create(bands.TYPE,count=10)
        original=bands.bind
        def fail(*args):
            original(*args)
            raise RuntimeError('after binding the split')
        with patch.object(bands,'bind',side_effect=fail):
            with self.assertRaises(RuntimeError):
                bands.death_drop(self.s.inv,[])
        self.assertEqual(self.store.item(row['uniq']),row)
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),10)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM items WHERE char_id=0 AND type_id=?',
                                               (bands.TYPE,)).fetchone()['n'],0)


if __name__=='__main__':run_cases(PrisonStorage)
