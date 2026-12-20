"""Event identity, death retention, expiry, quest settlement and transport guards."""
import json
import asyncio
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

import auction
import accounts
import bank_storage
import barter
import bosses
import combat
import events
import inventory
import items
import mail
import mobs
import prison_armbands as bands
import quests
import server
import storage
import world
import test_release_battle as battle_fixtures
from test_prison_farm_economy import PrisonFarmEconomy
from testkit import run_cases


class PrisonArmbands(unittest.TestCase):
    place = PrisonFarmEconomy.place
    take = PrisonFarmEconomy.take
    finish = PrisonFarmEconomy.finish
    acks = PrisonFarmEconomy.acks

    def setUp(self):
        PrisonFarmEconomy.setUp(self)
        self.now = [self.medic_time]
        self.enterContext(patch.object(bosses, 'clock', side_effect=lambda:self.now[0]))
        self.s.on_map = False

    def give(self, n=10):
        result=self.inv.give_pieces(bands.TYPE,n)
        self.frames.clear()
        return result

    def test_collection_and_death_do_not_materialize_bank_items(self):
        self.give(10)
        fields = inventory.new_fields(6930)
        root = fields.pop('root')
        bank = [self.store.create_item(self.cid, 6930, root,
                **dict(fields, slot=inventory.BANK)) for _ in range(64)]
        before = [dict(self.store.item(row['uniq'])) for row in bank]
        original = self.inv.rows
        loaded = []

        def bag_only(*args, **kwargs):
            self.assertEqual(kwargs.get('slots'), (inventory.BAG,))
            rows = original(*args, **kwargs)
            loaded.extend(rows)
            return rows

        with patch.object(self.inv, 'rows', side_effect=bag_only):
            self.assertEqual(bands.take_pieces(self.inv, 3, (inventory.BAG,)), 3)
            plan, ground = bands.death_drop(self.inv, [])
        # Seven remain after the hand-in; death drops floor(7 * 30%) = 2.
        self.assertEqual(sum(r['count'] if n is None else n for r, n in plan), 2)
        self.assertEqual(sum(r['count'] for r in ground), 2)
        self.assertTrue(loaded)
        self.assertTrue(all(r['slot'] == inventory.BAG for r in loaded))
        self.assertEqual([dict(self.store.item(row['uniq'])) for row in bank], before)

    def depart(self, reason=bands.DEATH_RESPAWN, dest=41):
        origin=self.s.loc.id
        self.place(dest,0)
        return bands.reconcile(self.s,reason,origin)

    def test_death_retains_progress_then_return_and_hand_in_once(self):
        rows=self.give(10)
        qid=self.take(164,877)
        self.assertEqual(self.depart(),0)
        self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),10)
        self.assertFalse(bands.hand_in_allowed(self.s,quests.get(164)))
        self.assertEqual(self.inv.take_pieces(bands.TYPE,10),0)
        self.place(646,877)
        self.assertEqual(bands.reconcile(self.s),0)
        before=self.store.money(self.cid)
        self.finish(qid)
        self.assertEqual(self.store.money(self.cid),(before[0]+23500,before[1]))
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())
        self.assertFalse(any(self.store.item(r['uniq']) for r in rows))
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=1,q_id=qid,obj_idx=0))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.money(self.cid),(before[0]+23500,before[1]))

    def test_repeated_deaths_keep_the_same_instances_and_deadline(self):
        rows=self.give(4)
        original=[bands.metadata(self.store,r['uniq'])['expires_at'] for r in rows]
        for _ in range(3):
            self.depart()
            self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),4)
            self.assertTrue(all(self.inv.find(inventory.oid_of(r)) for r in rows))
            bands.reconcile(self.s,reason='travel',source_loc=36)
            self.place(646,877);bands.reconcile(self.s)
            self.now[0]+=10
        self.assertEqual([bands.metadata(self.store,r['uniq'])['expires_at'] for r in rows],original)
        self.assertEqual([r['uniq'] for r in self.inv.rows() if r['type_id']==bands.TYPE],
                         [r['uniq'] for r in rows])

    def test_voluntary_exit_and_cross_prison_revoke_only_the_bands(self):
        ordinary=self.inv.give_pieces(3156,1)[0]
        self.give(3)
        self.assertEqual(self.depart('travel'),3)
        self.assertIsNotNone(self.store.item(ordinary['uniq']))
        self.place(646,877);self.give(2)
        self.place(622,877)
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())
        self.assertEqual(bands.reconcile(self.s,'travel',646),2)
        self.give(1)
        self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),1)

    def test_go_home_propagates_explicit_server_reason_not_destination(self):
        self.give(2)
        self.s.cancel_travel=lambda:None
        observed=[]
        def enter(**kw):
            observed.append(kw.get('reason'))
            bands.reconcile(self.s,kw.get('reason'),646)
        self.s.enter_location=enter
        with patch.object(server.GMAP,'leave'):
            self.s.go_home(reason=bands.DEATH_RESPAWN)
            self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),2)
            self.place(646,877);bands.reconcile(self.s)
            self.s.go_home()
        self.assertEqual(observed,[bands.DEATH_RESPAWN,'travel'])
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())

    def test_resurrection_handler_uses_death_reason(self):
        f=combat.Fighter(self.s)
        f.dead=True
        seen=[]
        self.s.go_home=lambda **kw:seen.append(kw)
        f.resurrect(dict(res_type=0))
        self.assertEqual(seen,[dict(reason=bands.DEATH_RESPAWN)])
        self.assertFalse(f.dead)

    def test_expiry_inside_outside_and_offline_and_quest_progress(self):
        self.give(4)
        qid=self.take(164,877)
        self.depart()
        aid,_=self.store.register('offline-band-owner','local-test')
        other,_=self.store.create_character(aid,'OfflineBandOwner',0,'1')
        fields=inventory.new_fields(bands.TYPE)
        row=self.store.create_item(other,bands.TYPE,fields.pop('root'),**fields)
        bands.bind(self.store,row,bands.event_for(646))
        self.now[0]=bands.metadata(self.store,row['uniq'])['expires_at']
        # Eligibility is false before the deferred physical sweep even runs.
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())
        self.assertFalse(bands.hand_in_allowed(self.s,quests.get(164)))
        self.frames.clear()
        self.assertEqual(bands.sweep(self.store,NS(by_char={self.cid:self.s})),5)
        self.assertFalse(any(r['type_id']==bands.TYPE for r in self.inv.rows()))
        self.assertIsNone(self.store.item(row['uniq']))
        self.s.count_bag()
        updates=[p for c,p in self.frames if c.startswith('q_di_') and p['q_id']==qid]
        self.assertTrue(updates)
        self.assertEqual(updates[-1]['obj_num'],[0])

    def test_reload_and_next_event_cannot_extend_retention(self):
        rows=self.give(3)
        self.depart()
        snap=[dict(bands.metadata(self.store,r['uniq'])) for r in rows]
        other=inventory.Inventory(self.s,self.store)
        self.assertEqual(other.bag_pieces().get(bands.TYPE),3)
        self.assertEqual([bands.metadata(self.store,r['uniq']) for r in rows],snap)
        self.now[0]=snap[0]['event_start']+4*3600+25*60
        self.place(646,877)
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())
        self.assertEqual(bands.reconcile(self.s),3)
        self.give(1)
        self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),1)

    def test_other_prison_cannot_accept_previous_prison_collection(self):
        self.give(10)
        qid=self.take(164,877)
        self.depart()
        self.place(622,877)
        before=self.store.money(self.cid)
        self.frames.clear();self.s.cmd_q_co(dict(mob=1,q_id=qid,obj_idx=0))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.money(self.cid),before)

    def test_exact_deadline_denies_hand_in_but_preceding_instant_succeeds(self):
        self.give(20)
        qid=self.take(164,877)
        end=bands.event_for(646).end
        self.now[0]=end-.001
        self.finish(qid)
        qid=self.take(164,877)
        before=self.store.money(self.cid)
        self.now[0]=end
        self.frames.clear();self.s.cmd_q_co(dict(mob=1,q_id=qid,obj_idx=0))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.money(self.cid),before)
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())

    def test_failed_reward_rolls_back_items_bindings_and_money(self):
        rows=self.give(75);qid=self.take(167,879)
        before=self.store.money(self.cid)
        with patch.object(self.inv,'give_pieces',side_effect=RuntimeError('fault after input consumption')):
            self.frames.clear();self.s.cmd_q_co(dict(mob=1,q_id=qid,obj_idx=0))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.money(self.cid),before)
        self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),75)
        self.assertTrue(all(bands.metadata(self.store,r['uniq']) for r in rows))
        self.finish(qid)
        self.assertEqual(self.inv.bag_pieces().get(3570),1)

    def test_band_cannot_be_deleted_or_banked_by_either_protocol(self):
        row=self.give(1)[0];oid=inventory.oid_of(row)
        self.inv.use_delete(dict(obj=oid))
        self.assertNotIn(0,self.acks())
        with self.assertRaises(bank_storage.Refused):
            bank_storage.transfer(self.inv,oid,row['count'],row['count'],True)
        self.frames.clear();self.inv.bank_legacy_transfer(dict(obj=oid),True)
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.item(row['uniq']),row)

    def test_existing_quest_transfer_flags_and_death_protection(self):
        self.assertTrue(items.static_info(bands.TYPE)[1]['quest'])
        self.assertFalse(barter.tradable(bands.TYPE))
        self.assertFalse(mail.postable(bands.TYPE))
        row=self.give(1)[0]
        house=auction.Auction(self.s,self.store,NS(by_char={}))
        with patch.object(house,'at_auctioneer',return_value=True):
            result,lot=house._create(dict(obj=inventory.oid_of(row),time=24,a_bid=1))
        self.assertNotEqual(result,0)
        self.assertEqual(self.store.auction_count(self.cid,0),0)
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertFalse(combat.drops_on_death(bands.TYPE))

    def test_legacy_stock_is_archived_without_adoption_or_other_item_loss(self):
        fields=inventory.new_fields(bands.TYPE)
        row=self.store.create_item(self.cid,bands.TYPE,fields.pop('root'),**fields)
        other=self.inv.give_pieces(3156,1)[0]
        self.assertNotIn(bands.TYPE,self.inv.bag_pieces())
        with storage.atomic(self.store.db):bands.migrate_legacy(self.store.db)
        archived=self.store.db.execute('SELECT snapshot_json FROM prison_armband_legacy WHERE uniq=?',
                                       (row['uniq'],)).fetchone()
        self.assertEqual(json.loads(archived['snapshot_json']),row)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(self.store.item(other['uniq']),other)
        self.give(1)
        self.assertEqual(self.inv.bag_pieces().get(bands.TYPE),1)

    def test_one_prison_mob_yields_one_band_even_with_duplicate_native_source(self):
        rc=NS(room=NS(loc=world.location(647)),store=self.store)
        mob=NS(type_id=1113,stats=NS(role='mob'),quest_wants={bands.TYPE},
               loot_multiplier=3,scanner_multiplier=3)
        with patch.object(mobs,'loot_for',return_value=[(bands.TYPE,1),(bands.TYPE,2)]):
            rows=combat.RoomCombat.drop_loot(rc,mob)
        selected=[r for r in rows if r['type_id']==bands.TYPE]
        self.assertEqual(sum(r['count'] for r in selected),1)
        self.assertTrue(all(bands.metadata(self.store,r['uniq']) for r in selected))
        self.now[0]=bands.event_for(647).end
        self.assertEqual(events.loot(647,1113,random.Random(1)),[])

    def test_regular_entry_routes_remain_repeatable_during_open_window(self):
        import travel
        for yard,quest,loc in ((176,161,644),(159,634,618),(177,882,649)):
            with self.subTest(yard=yard):
                origin=world.location(yard)
                x,y=world.cell_of(yard)
                self.assertEqual(travel.plan_quest_way(origin,quest,x,y).loc_id,loc)
                q=quests.get(quest)
                self.assertTrue(q.repeatable)
                self.assertEqual(q.per_day,0)
                self.assertTrue(events.quest_open(quest,True))

    def test_old_entry_quest_and_direct_teleport_cannot_bypass_level_cap(self):
        self.s.char.set_skill(1,8)
        self.place(176,1791)
        qid=self.take(161,1791)
        before=self.store.money(self.cid)
        self.s.char.set_skill(1,13)
        self.frames.clear()
        self.s.cmd_q_co(dict(mob=1,q_id=qid,obj_idx=0))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.s.loc.id,176)
        self.assertEqual(self.store.money(self.cid),before)
        self.assertTrue(self.store.has_quest(self.cid,161))
        entries=[]
        self.s.enter_location=lambda **kw:entries.append(self.s.loc.id)
        self.s.go_to(644)
        self.assertEqual(entries,[])
        self.assertEqual(self.s.loc.id,176)
        self.s.char.set_skill(1,8)
        self.s.go_to(644)
        self.assertEqual(entries,[644])
        self.s.go_to(618)
        self.assertEqual(entries,[644])
        # Levelling up inside does not block walking to the medics or out.
        self.s.char.set_skill(1,13)
        self.s.go_to(646)
        self.s.go_to(176)
        self.assertEqual(entries,[644,646,176])

    def test_real_database_reopen_keeps_binding_but_not_expired_stock(self):
        rows=self.give(3)
        self.depart()
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'restart.sqlite3')
            copy=sqlite3.connect(path)
            self.store.db.raw.backup(copy);copy.close()
            for expired in (False,True):
                if expired:
                    self.now[0]=bands.metadata(self.store,rows[0]['uniq'])['expires_at']
                reopened=accounts.Store(path)
                try:
                    sess=NS(char_id=self.cid,loc=world.location(41))
                    sess.inv=inventory.Inventory(sess,reopened)
                    self.assertEqual(sess.inv.bag_pieces().get(bands.TYPE,0),0 if expired else 3)
                    if expired:
                        bands.sweep(reopened)
                        self.assertTrue(all(reopened.item(r['uniq']) is None for r in rows))
                    else:
                        self.assertTrue(all(bands.metadata(reopened,r['uniq'])['retained_outside'] for r in rows))
                finally:
                    reopened.close()


class PrisonGround(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from datetime import datetime
        self.case=battle_fixtures.BattleFixes()
        await self.case.asyncSetUp()
        self.store,self.rc=self.case.store,self.case.rc
        self.s=self.case.players[0]
        self.case.loc.id=647
        self.now=[datetime(2026,11,23,13,25,tzinfo=bosses.ZONE).timestamp()]
        self.enterContext(patch.object(bosses,'clock',side_effect=lambda:self.now[0]))

    async def asyncTearDown(self):
        bands.stop(self.store)
        for bag in self.rc.loot.values():
            if bag.expiry:bag.expiry.cancel()
        await self.case.asyncTearDown()

    def ground(self,type_id=bands.TYPE):
        fields=inventory.new_fields(type_id)
        row=self.store.create_item(0,type_id,fields.pop('root'),**fields)
        if type_id==bands.TYPE:bands.bind(self.store,row,bands.event_for(647))
        self.rc.add_to_bag(self.s.pos,[row])
        self.s.combat.open_loot(dict(target=self.s.pos))
        self.s.writer.frames.clear()
        return row

    def acks(self):
        return [p['res'] for c,p in self.s.writer.frames if c=='cmdAck']

    async def test_only_prison_rooms_register_for_armband_expiry(self):
        self.assertNotIn(self.rc,bands._GROUND)
        self.case.loc.id=100
        bands.register_ground(self.rc)
        self.assertNotIn(self.rc,bands._GROUND)
        self.case.loc.id=647
        bands.register_ground(self.rc)
        self.assertIn(self.rc,bands._GROUND)

    async def test_death_bag_drops_thirty_percent_and_return_recovers_same_event_bands(self):
        self.s.inv.give_pieces(bands.TYPE,10)
        original=bands.event_for(647)
        with patch.object(combat,'death_losses',return_value=[]):
            self.s.combat.drop_on_death()
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),7)
        bag=self.rc.loot[self.s.pos]
        ground=[self.store.item(u) for u in bag.uniqs]
        self.assertEqual(sum(r['count'] for r in ground),3)
        self.assertTrue(all(bands.metadata(self.store,r['uniq'])['event_start']==original.start
                            and bands.metadata(self.store,r['uniq'])['expires_at']==original.end
                            for r in ground))
        origin=self.s.loc
        self.s.loc=world.location(41)
        bands.reconcile(self.s,bands.DEATH_RESPAWN,647)
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),7)
        with patch.object(combat,'death_losses',return_value=[]):
            self.s.combat.drop_on_death()
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),7)
        self.s.loc=origin
        bands.reconcile(self.s)
        self.s.combat.open_loot(dict(target=self.s.pos))
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=3))
        self.assertEqual(self.acks(),[0])
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),10)
        with patch.object(combat,'death_losses',return_value=[]):
            self.s.combat.drop_on_death()
        self.assertEqual(self.s.inv.bag_pieces().get(bands.TYPE),7)
        self.now[0]=original.end
        bands.sweep(self.store,NS(by_char={self.s.char_id:self.s}))
        self.assertNotIn(bands.TYPE,self.s.inv.bag_pieces())
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM items WHERE type_id=?',
                                               (bands.TYPE,)).fetchone()['n'],0)

    async def test_armband_expiry_respects_pending_bag_retry(self):
        row = self.ground()
        bag = self.rc.loot[self.s.pos]
        self.now[0] = bands.metadata(self.store, row['uniq'])['expires_at']
        with patch.object(self.store, 'sweep_ground', side_effect=RuntimeError('busy')) as sweep, \
                patch.object(combat.log, 'exception'):
            bands.expire_ground(self.rc)
            retry = bag.expiry
            bands.expire_ground(self.rc)
            self.assertEqual(sweep.call_count, 1)
            self.assertIs(bag.expiry, retry)
            self.assertFalse(retry.cancelled())
        retry._callback(*retry._args)
        self.assertNotIn(self.s.pos, self.rc.loot)
        self.assertIsNone(self.store.item(row['uniq']))

    async def test_global_sweep_during_retry_preserves_viewers_removal(self):
        await self._check_retry_removal(self.ground(), global_sweep=True)

    async def test_ground_commit_reply_lost_preserves_viewers_removal(self):
        await self._check_retry_removal(self.ground(3156), global_sweep=False)

    async def _check_retry_removal(self, expired, global_sweep):
        ordinary = self.ground(3156)
        bag = self.rc.loot[self.s.pos]
        for viewer in self.case.players[1:]:
            viewer.pos = self.s.pos
            viewer.combat.open_loot(dict(target=self.s.pos))
            self.assertEqual(len(viewer.combat.session_items()), 2)
        if global_sweep:
            self.now[0] = bands.metadata(self.store, expired['uniq'])['expires_at']
            failure = RuntimeError('busy')
        else:
            bag.until[expired['uniq']] = 0
            sweep = self.store.sweep_ground

            def failure(*args):
                sweep(*args)
                raise storage.CommitError('lost commit reply')

        with patch.object(self.store, 'sweep_ground', side_effect=failure), \
                patch.object(combat.log, 'exception'):
            if global_sweep:
                bands.expire_ground(self.rc)
            else:
                self.rc.expire_bag(self.s.pos)
        retry = bag.expiry
        self.assertTrue(bag.expiry_failed)
        if global_sweep:
            for _ in range(2):
                bands.sweep(self.store)
        for viewer in self.case.players:
            self.assertFalse(viewer.combat.ran_out)
        self.assertIsNone(self.store.item(expired['uniq']))
        self.assertIs(bag.expiry, retry)
        retry._callback(*retry._args)
        self.assertFalse(bag.expiry_failed)
        self.assertEqual(bag.uniqs, [ordinary['uniq']])
        for viewer in self.case.players:
            self.assertEqual([r['uniq'] for r in viewer.combat.ran_out], [expired['uniq']])
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=3))
        self.assertEqual(self.acks(), [0])
        frames = self.s.writer.frames
        removed = [i for i, (cmd, p) in enumerate(frames) if cmd == 'ss_obj_status'
                   and p.get('obj') == inventory.oid_of(expired) and p.get('status') == 0]
        self.assertEqual(len(removed), 1)
        self.assertLess(next(i for i, (cmd, _) in enumerate(frames) if cmd == 'cmdAck'), removed[0])
        self.assertEqual(self.store.item(ordinary['uniq'])['char_id'], self.s.char_id)

    async def test_empty_prison_ground_needs_no_expiry_query(self):
        with patch.object(self.store.db,'execute',side_effect=AssertionError('Unexpected query')):
            bands.expire_ground(self.rc)

    async def test_take_all_keeps_foreign_trophy_but_takes_valid_armband(self):
        import trophies
        row=self.ground()
        rec=trophies.record(self.s.char_id+100,'Killer',12,self.s.char_id,'Victim',12)
        trophy=self.store.create_trophy(0,inventory.BAG,trophies.EAR,items.TROPHY,rec)
        self.store.db.execute('UPDATE trophies SET pickup_until=? WHERE uniq=?',
                              (combat.time.time()+900,trophy['uniq']))
        self.store.db.commit()
        self.rc.add_to_bag(self.s.pos,[trophy])
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=3,partial=1))
        self.assertEqual(self.store.item(row['uniq'])['char_id'],self.s.char_id)
        self.assertEqual(self.rc.loot[self.s.pos].uniqs,[trophy['uniq']])
        ack=next(p for c,p in self.s.writer.frames if c=='cmdAck')
        self.assertEqual(ack,dict(res=0,loot_partial=1,loot_taken=[inventory.oid_of(row)]))

    async def test_native_pickup_commits_once_and_rejects_forged_identity_and_discard(self):
        row=self.ground();oid=inventory.oid_of(row)
        forged=inventory.oid_of(dict(row,type_id=3156))
        self.s.combat.ss_upd(dict(s_status=1,obj=forged))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.item(row['uniq'])['char_id'],0)
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=1,obj=oid))
        self.assertEqual(self.acks(),[0])
        self.assertEqual(self.store.item(row['uniq'])['char_id'],self.s.char_id)
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=1,obj=oid))
        self.assertNotIn(0,self.acks())
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=2,obj=oid))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.item(row['uniq'])['char_id'],self.s.char_id)

    async def test_wrong_prison_and_exact_expiry_cannot_pick_up(self):
        row=self.ground()
        self.s.loc.id=620
        self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(row)))
        self.assertNotIn(0,self.acks())
        self.s.loc.id=647;self.s.writer.frames.clear()
        self.now[0]=bands.metadata(self.store,row['uniq'])['expires_at']
        self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(row)))
        self.assertNotIn(0,self.acks())
        self.assertIsNone(self.store.item(row['uniq']))

    async def test_stale_take_all_removes_expired_band_after_ack_preserves_other_loot(self):
        row=self.ground();ordinary=self.ground(3156)
        self.now[0]=bands.metadata(self.store,row['uniq'])['expires_at']
        self.s.combat.ss_upd(dict(s_status=3))
        self.assertEqual(self.acks(),[0])
        frames=self.s.writer.frames
        ack=next(i for i,(c,p) in enumerate(frames) if c=='cmdAck')
        removed=next(i for i,(c,p) in enumerate(frames)
                     if c=='ss_obj_status' and p.get('obj')==inventory.oid_of(row) and p.get('status')==0)
        self.assertLess(ack,removed)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertEqual(self.store.item(ordinary['uniq'])['char_id'],self.s.char_id)

    async def test_pickup_database_failure_rolls_back_without_success_or_memory_loss(self):
        row=self.ground()
        original=self.store.pick_up
        def fail(*args):
            original(*args)
            raise RuntimeError('after ownership update')
        with patch.object(self.store,'pick_up',side_effect=fail):
            self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(row)))
        self.assertNotIn(0,self.acks())
        self.assertEqual(self.store.item(row['uniq'])['char_id'],0)
        self.assertIn(row['uniq'],self.rc.loot[self.s.pos].uniqs)
        self.s.writer.frames.clear()
        self.s.combat.ss_upd(dict(s_status=1,obj=inventory.oid_of(row)))
        self.assertEqual(self.acks(),[0])

    async def test_deadline_scheduler_expires_offline_and_outside_without_occupied_prison(self):
        row=self.s.inv.give_pieces(bands.TYPE,2)[0]
        origin=self.s.loc.id
        self.s.loc=world.location(41)
        bands.reconcile(self.s,bands.DEATH_RESPAWN,origin)
        end=bands.metadata(self.store,row['uniq'])['expires_at']
        # No sessions and no occupied prison are needed for expiry.
        bands.start(self.store,NS(by_char={}))
        self.assertIsNotNone(bands._SCHEDULERS[self.store]['timer'])
        self.now[0]=end
        bands._arm(self.store)
        await asyncio.sleep(.12)
        self.assertIsNone(self.store.item(row['uniq']))
        self.assertIsNone(bands._SCHEDULERS[self.store]['timer'])


if __name__=='__main__':
    run_cases(PrisonArmbands,PrisonGround)
