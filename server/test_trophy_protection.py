"""PvP trophies: pair cooldown, first pickup, persistence and atomicity."""
import os
import tempfile
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import accounts
import combat
import inventory
import items
import progression
import trophies
from test_ground_transfer_atomic import GroundTransfers
from testkit import run_cases

NOW = 2_000_000_000


def character(store, name):
    aid, _ = store.register(name, 'test-only')
    cid, _slot = store.create_character(aid, name, 0, '1')
    return cid


def player(store, cid, level=12, rc=None):
    return NS(store=store, level=level, rc=rc,
              sess=NS(char_id=cid, nick='Player%d' % cid, pos=42, say=Mock()))


def pvp_drop(store, killer, victim, now=NOW):
    with patch.object(trophies.time, 'time', return_value=now):
        return trophies.drop(killer, victim, combat.LOOT_OWNER, inventory.BAG)


def last_drop(store, killer, victim):
    row = store.db.execute('SELECT dropped_at FROM trophy_drop_pairs WHERE killer_id=? AND victim_id=?',
                           (killer, victim)).fetchone()
    return row['dropped_at'] if row else 0


class TrophyDrops(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        self.k = character(self.store, 'TrophyKiller')
        self.v = character(self.store, 'TrophyVictim')
        self.other = character(self.store, 'OtherKiller')
        self.rc = Mock(place=(100, None, None), heir=None)
        self.killer = player(self.store, self.k)
        self.victim = player(self.store, self.v, rc=self.rc)

    def drop(self, now=NOW, killer=None, victim=None):
        return pvp_drop(self.store, killer or self.killer, victim or self.victim, now)

    def test_level_boundaries_and_ineligible_kill_does_not_consume_hour(self):
        self.victim.level = 9
        self.assertIsNone(self.drop())
        self.assertEqual(last_drop(self.store, self.k, self.v), 0)
        self.victim.level = 10
        row = self.drop()
        self.assertIsNotNone(row)
        self.assertEqual(last_drop(self.store, self.k, self.v), NOW)
        self.assertEqual([trophies.falls(12, n) for n in (9, 10, 11, 12, 20)],
                         [False, True, True, True, True])

    def test_one_hour_per_pair_other_killer_independent_and_exact_boundary(self):
        first = self.drop()
        second_killer = player(self.store, self.other)
        other = self.drop(NOW+1, killer=second_killer)
        self.assertIsNotNone(other)
        for at in (NOW, NOW+1, NOW+3599):
            self.assertIsNone(self.drop(at))
        self.assertIsNone(self.drop(NOW+3599, killer=second_killer))
        self.assertEqual(last_drop(self.store,self.k,self.v),NOW)
        self.assertEqual(last_drop(self.store,self.other,self.v),NOW+1)
        second = self.drop(NOW+3600)
        self.assertNotEqual(first['uniq'],second['uniq'])
        self.assertIsNone(self.drop(NOW+3600,killer=second_killer))
        self.assertIsNotNone(self.drop(NOW+3601,killer=second_killer))

    def test_other_victims_have_independent_hours(self):
        self.assertIsNotNone(self.drop())
        other_victim = player(self.store, self.other, rc=self.rc)
        self.assertIsNotNone(self.drop(victim=other_victim))

    def test_fractional_kill_time_does_not_open_either_deadline_early(self):
        at = NOW + 0.75
        row = self.drop(at)
        rec = self.store.trophy(row['uniq'])
        self.assertEqual((rec['killed_at'], rec['pickup_until']), (NOW, at+900))
        self.assertEqual(last_drop(self.store, self.k, self.v), at)
        with patch.object(accounts.time, 'time', return_value=NOW+900.5):
            with self.assertRaises(accounts.TrophyReserved):
                self.store.pick_up([row['uniq']], self.other, inventory.BAG)
        self.assertIsNone(self.drop(NOW+3600.5))
        self.assertIsNotNone(self.drop(at+3600))

    def test_creation_reservation_and_ground_address_are_persisted_together(self):
        row = self.drop()
        rec = self.store.trophy(row['uniq'])
        self.assertEqual((rec['killer_id'], rec['killed_at'], rec['pickup_until']),
                         (self.k, NOW, NOW+900))
        ground = self.store.on_ground(0)
        self.assertEqual([(r['uniq'], r['loc'], r['cell'], r['expires_at']) for r in ground],
                         [(row['uniq'], 100, 42, NOW+combat.LOOT_LIFETIME)])
        self.rc.add_to_bag.assert_called_once_with(42, [row],
                                                  {row['uniq']: NOW+combat.LOOT_LIFETIME}, dropped_by=self.k)

    def test_expired_or_deleted_trophy_does_not_reset_pair_hour(self):
        row = self.drop()
        self.store.sweep_ground([row['uniq']], 0)
        self.assertIsNone(self.store.trophy(row['uniq']))
        self.assertIsNone(self.drop(NOW+1800))
        self.assertIsNotNone(self.drop(NOW+1800, killer=player(self.store, self.other)))
        self.assertIsNotNone(self.drop(NOW+3600))

    def test_registration_and_collection_deletion_do_not_reset_drop_hour(self):
        row = self.drop()
        with patch.object(accounts.time, 'time', return_value=NOW+1):
            self.store.pick_up([row['uniq']], self.k, inventory.BAG)
        owned = self.store.item(row['uniq'])
        self.assertTrue(self.store.register_trophy(owned, self.store.trophy(row['uniq']),
            self.k, NOW+2, True, (self.k, *self.store.money(self.k)), 1))
        self.assertTrue(self.store.delete_trophy(row['uniq'], self.k))
        self.assertIsNone(self.drop(NOW+3599))

    def test_ground_write_failure_rolls_back_item_metadata_and_cooldown(self):
        before = self.store.items_of(0)
        with patch.object(self.store, 'lay_down', side_effect=RuntimeError('ground failed')):
            with self.assertRaises(RuntimeError):
                self.drop()
        self.assertEqual(self.store.items_of(0), before)
        self.assertEqual(self.store.db.execute('SELECT COUNT(*) FROM trophies').fetchone()[0], 0)
        self.assertEqual(last_drop(self.store, self.k, self.v), 0)
        self.rc.add_to_bag.assert_not_called()
        self.assertIsNotNone(self.drop())

    def test_item_creation_failure_does_not_consume_pair_hour(self):
        with patch.object(self.store,'create_trophy',side_effect=RuntimeError('item creation failed')):
            with self.assertRaises(RuntimeError):self.drop()
        self.assertEqual(last_drop(self.store,self.k,self.v),0)
        self.assertEqual(self.store.items_of(0),[])
        self.assertIsNotNone(self.drop())

    def test_migration_preserves_exact_unpicked_time_and_never_overwrites_newer_pair(self):
        rec=trophies.record(self.k,'Killer',12,self.v,'Victim',12,NOW)
        row=self.store.create_trophy(0,inventory.BAG,trophies.EAR,items.TROPHY,rec)
        self.store.db.execute('UPDATE trophies SET pickup_until=? WHERE uniq=?',(NOW+.75+900,row['uniq']))
        self.store.db.execute('DELETE FROM migrations WHERE name=?',('trophy-drop-pairs-2026-12-03',))
        self.store.db.commit()
        with patch.object(accounts.time,'time',return_value=NOW+1):accounts.migrate(self.store.db)
        self.assertEqual(last_drop(self.store,self.k,self.v),NOW+.75)
        self.assertIsNone(self.drop(NOW+3600.5))
        self.assertIsNotNone(self.drop(NOW+3600.75))
        with patch.object(accounts.time,'time',return_value=NOW+3601):accounts.migrate(self.store.db)
        self.assertEqual(last_drop(self.store,self.k,self.v),NOW+3600.75)

    def test_self_and_same_clan_kills_do_not_consume_hour(self):
        self.assertIsNone(self.drop(killer=self.victim))
        with patch.object(self.store, 'same_clan', return_value=True):
            self.assertIsNone(self.drop())
        self.assertEqual(last_drop(self.store, self.k, self.v), 0)

    def test_restart_keeps_hour_and_first_pickup_deadline(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'restart.db')
            store = accounts.Store(path)
            try:
                k, v = character(store, 'PersistKiller'), character(store, 'PersistVictim')
                row = pvp_drop(store, player(store, k), player(store, v, rc=self.rc))
            finally:
                store.close()
            store = accounts.Store(path)
            try:
                self.assertEqual(store.trophy(row['uniq'])['pickup_until'], NOW+900)
                self.assertIsNone(pvp_drop(store, player(store, k),
                                          player(store, v, rc=self.rc), NOW+3599))
                with patch.object(accounts.time, 'time', return_value=NOW+1):
                    with self.assertRaises(accounts.TrophyReserved):
                        store.pick_up([row['uniq']], v, inventory.BAG)
                self.assertEqual(store.item(row['uniq'])['char_id'], 0)
            finally:
                store.close()

    def test_two_connections_competing_for_same_pair_create_only_one_trophy(self):
        self.competing_drops(same_pair=True)

    def test_two_connections_different_killers_of_same_victim_both_get_one(self):
        self.competing_drops(same_pair=False)

    def competing_drops(self, same_pair):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'race.db')
            store = accounts.Store(path)
            k, v = character(store, 'RaceKiller'), character(store, 'RaceVictim')
            other = character(store, 'RaceOther')
            store.close()
            gate, results, errors = threading.Barrier(2), [], []
            def kill(cid):
                local = None
                try:
                    local = accounts.Store(path)
                    gate.wait(10)
                    rec = trophies.record(cid, 'Killer', 12, v, 'Victim', 12, NOW)
                    row = local.create_pvp_trophy(0, inventory.BAG, trophies.EAR,
                        items.TROPHY, rec, trophies.DROP_REPEAT, trophies.FIRST_PICKUP)
                    results.append(None if row is None else row['uniq'])
                except BaseException as exc:
                    errors.append(repr(exc))
                finally:
                    if local is not None:
                        local.close()
            threads = [threading.Thread(target=kill, args=(cid,)) for cid in (k, k if same_pair else other)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(15)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(errors, [])
            self.assertEqual(len([r for r in results if r is not None]), 1 if same_pair else 2)
            self.assertEqual(results.count(None), 1 if same_pair else 0)

    def test_legacy_migration_counts_recent_kills_but_does_not_lock_old_trophies(self):
        recent = trophies.record(self.k, 'Killer', 12, self.v, 'Victim', 12, NOW-100)
        row = self.store.create_trophy(0, inventory.BAG, trophies.EAR, items.TROPHY, recent)
        self.store.db.execute('ALTER TABLE trophies DROP COLUMN pickup_until')
        self.store.db.execute('ALTER TABLE characters DROP COLUMN trophy_drop_at')
        self.store.db.execute('DELETE FROM migrations WHERE name=?',
                             ('trophy-drop-cooldown-2026-12-02',))
        self.store.db.execute('DELETE FROM migrations WHERE name=?', ('trophy-drop-pairs-2026-12-03',))
        self.store.db.commit()
        with patch.object(accounts.time, 'time', return_value=NOW):
            accounts.migrate(self.store.db)
        self.assertEqual(self.store.trophy(row['uniq'])['pickup_until'], 0)
        self.assertEqual(last_drop(self.store, self.k, self.v), NOW-100)
        self.assertIsNone(self.drop(NOW))
        self.assertIsNotNone(self.drop(NOW,killer=player(self.store,self.other)))
        with patch.object(accounts.time, 'time', return_value=NOW+20):
            accounts.migrate(self.store.db)
        self.assertEqual(last_drop(self.store, self.k, self.v), NOW-100)


class TrophyPickup(unittest.TestCase):
    def setUp(self):
        # Reuse the native loot-window fixture, without inheriting/rerunning its tests.
        self.game = GroundTransfers(methodName='runTest')
        self.game.setUp()
        self.game.room.players = []  # No connected observers in this pickup fixture.
        self.addCleanup(self.game.doCleanups)
        self.store = self.game.store
        self.k = self.game.cid
        self.v = character(self.store, 'PickupVictim')
        self.thief = character(self.store, 'PickupThief')

    def drop(self):
        victim = player(self.store, self.v, rc=self.game.rc)
        victim.sess.pos = 0
        row = pvp_drop(self.store, player(self.store, self.k), victim)
        self.game.frames.clear()
        return row

    def actor(self, cid):
        self.game.sess.char_id = cid
        self.game.sess.char = progression.Character.load(self.store, cid)

    def pickup(self, row=None, now=NOW+1, partial=True):
        with patch.object(accounts.time, 'time', return_value=now):
            if row is None:
                return combat.Fighter.ss_upd(self.game.fighter,dict(s_status=3,partial=int(partial)))
            return self.game.pickup(row)

    def test_thief_single_pickup_refused_without_changing_bag_or_owner(self):
        row = self.drop()
        self.actor(self.thief)
        self.pickup(row)
        self.assertEqual(self.game.frames, [('cmdAck', dict(
            res=inventory.RES_REFUSED, loot_error='Трофей пока может забрать только победитель.'))])
        self.assertEqual(self.store.item(row['uniq'])['char_id'], 0)
        self.assertEqual(self.game.rc.loot[0].uniqs, [row['uniq']])
        self.assertEqual(self.store.trophy(row['uniq'])['pickup_until'], NOW+900)

    def test_take_all_collects_ordinary_item_and_leaves_reserved_trophy(self):
        ordinary = self.game.ground()
        trophy = self.drop()
        self.actor(self.thief)
        self.pickup()
        self.assertEqual(self.game.frames, [('cmdAck', dict(res=inventory.RES_OK,
            loot_partial=1,loot_taken=[inventory.oid_of(ordinary)]))])
        self.assertEqual([self.store.item(r['uniq'])['char_id'] for r in (ordinary, trophy)], [self.thief, 0])
        self.assertEqual([r['uniq'] for r in self.store.on_ground(0)],[trophy['uniq']])
        self.assertEqual(self.game.rc.loot[0].uniqs, [trophy['uniq']])
        self.assertEqual(self.store.trophy(trophy['uniq'])['pickup_until'], NOW+900)
        self.game.frames.clear()
        self.pickup()
        self.assertEqual(self.game.frames,[('cmdAck',dict(res=inventory.RES_OK,loot_partial=1,loot_taken=[]))])

    def test_confirmed_partial_pickup_reports_only_visible_remaining_trophies(self):
        ordinary = self.game.ground()
        trophy = self.drop()
        self.actor(self.thief)
        with patch.object(accounts.time, 'time', return_value=NOW+1):
            for taken in ([inventory.oid_of(ordinary)], []):
                self.game.frames.clear()
                combat.Fighter.ss_upd(self.game.fighter, dict(s_status=3, partial=1, confirm_loot=1))
                self.assertEqual(self.game.frames, [('cmdAck', dict(
                    res=inventory.RES_OK, loot_partial=1, loot_taken=taken,
                    loot_remaining=[inventory.oid_of(trophy)]))])
                self.assertEqual(self.game.rc.loot[0].uniqs, [trophy['uniq']])

    def test_legacy_client_cannot_receive_success_for_partial_pickup(self):
        ordinary=self.game.ground();trophy=self.drop();self.actor(self.thief)
        self.pickup(partial=False)
        self.assertEqual(self.game.frames,[('cmdAck',dict(
            res=inventory.RES_REFUSED, loot_error='Трофей пока может забрать только победитель.'))])
        self.assertEqual([self.store.item(r['uniq'])['char_id'] for r in (ordinary,trophy)],[0,0])

    def test_partial_ack_removes_expired_cards_without_transferring_them(self):
        ordinary = self.game.ground()
        trophy = self.drop()
        self.actor(self.thief)
        self.game.fighter.loot = 0
        self.game.rc.room.loc.title = 'Test ground'
        self.game.rc.fighters = lambda: [self.game.fighter]
        bag = self.game.rc.loot[0]
        bag.until[ordinary['uniq']] = NOW + 1
        with patch.object(combat.time, 'time', return_value=NOW + 2):
            self.game.rc.expire_bag(0)
        self.game.frames.clear()
        self.pickup(now=NOW + 3)
        self.assertEqual(self.game.frames[0], ('cmdAck', dict(res=inventory.RES_OK,
            loot_partial=1, loot_taken=[], loot_removed=[inventory.oid_of(ordinary)])))
        self.assertIsNone(self.store.item(ordinary['uniq']))
        self.assertEqual(self.store.item(trophy['uniq'])['char_id'], 0)
        self.assertEqual(bag.uniqs, [trophy['uniq']])
        self.assertEqual(self.game.fighter.ran_out, [])

    def test_partial_pickup_failure_rolls_back_all_available_items(self):
        ordinary=self.game.ground();trophy=self.drop();self.actor(self.thief)
        original=self.store.pick_up
        def fail(*args):
            original(*args)
            raise RuntimeError('failed after ownership update')
        with patch.object(self.store,'pick_up',side_effect=fail):
            self.pickup()
        self.assertEqual(self.game.frames,[('cmdAck',dict(
            res=inventory.RES_REFUSED, loot_error='Не удалось забрать добычу. Попробуйте ещё раз.'))])
        self.assertEqual([self.store.item(r['uniq'])['char_id'] for r in (ordinary,trophy)],[0,0])

    def test_victim_takes_own_ammo_but_cannot_take_reserved_trophy(self):
        ordinary=self.game.ground();trophy=self.drop();self.actor(self.v)
        self.pickup()
        self.assertEqual(self.store.item(ordinary['uniq'])['char_id'],self.v)
        self.assertEqual(self.game.rc.loot[0].uniqs,[trophy['uniq']])
        self.assertEqual(self.store.trophy(trophy['uniq'])['pickup_until'],NOW+900)

    def test_reserved_trophy_weight_does_not_block_available_items(self):
        ordinary=self.game.ground();trophy=self.drop();self.actor(self.thief)
        limit=self.game.inv.total_weight()+inventory.weight_of(ordinary)
        with patch.object(self.game.inv,'carry_limit',return_value=limit):
            self.pickup()
        self.assertEqual(self.store.item(ordinary['uniq'])['char_id'],self.thief)
        self.assertEqual(self.store.item(trophy['uniq'])['char_id'],0)

    def test_killer_take_all_clears_protection_atomically(self):
        ordinary = self.game.ground()
        trophy = self.drop()
        self.pickup()
        self.assertEqual([self.store.item(r['uniq'])['char_id'] for r in (ordinary, trophy)],
                         [self.k, self.k])
        self.assertEqual(self.store.trophy(trophy['uniq'])['pickup_until'], 0)
        self.assertEqual(self.game.frames[0], ('cmdAck', dict(res=inventory.RES_OK)))
        self.assertEqual(self.game.rc.loot, {})

    def test_store_guard_cannot_be_bypassed_and_opens_at_exact_deadline(self):
        row = self.drop()
        for at in (NOW, NOW+899.99):
            with patch.object(accounts.time, 'time', return_value=at):
                with self.assertRaises(accounts.TrophyReserved):
                    self.store.pick_up([row['uniq']], self.thief, inventory.BAG)
        # A longer-lived test ground row isolates reservation expiry from the
        # ordinary fifteen-minute ground lifetime (which production leaves intact).
        self.store.lay_down({row['uniq']: NOW+1200}, self.game.rc.place, 0)
        with patch.object(accounts.time, 'time', return_value=NOW+900):
            self.store.pick_up([row['uniq']], self.thief, inventory.BAG)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.thief)
        self.assertEqual(self.store.trophy(row['uniq'])['pickup_until'], 0)

    def test_after_first_pickup_death_drop_can_be_taken_without_new_reservation(self):
        row = self.drop()
        self.pickup(row)
        owned = self.store.item(row['uniq'])
        self.assertEqual(combat.death_losses([owned], rng=NS(randint=lambda *_: 1)), [(owned, 1)])
        fallen = self.store.drop_items(self.k, [(owned, None)], 0, inventory.BAG)
        self.store.lay_down({owned['uniq']: NOW+1000}, self.game.rc.place, 0)
        self.game.rc.add_to_bag(0, fallen, {owned['uniq']: NOW+1000})
        self.game.frames.clear()
        self.actor(self.thief)
        self.pickup(fallen[0], now=NOW+2)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.thief)
        self.assertEqual(self.store.trophy(row['uniq'])['pickup_until'], 0)
        self.assertEqual(self.game.frames[0], ('cmdAck', dict(res=inventory.RES_OK)))

    def test_failed_pickup_restores_protection_and_all_rows(self):
        row = self.drop()
        execute = self.store.db.execute
        def fail(sql, args=()):
            if sql.startswith('DELETE FROM ground'):
                raise RuntimeError('ground delete failed')
            return execute(sql, args)
        with patch.object(self.store.db, 'execute', side_effect=fail):
            self.pickup(row)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], 0)
        self.assertEqual(self.store.trophy(row['uniq'])['pickup_until'], NOW+900)
        self.assertEqual(len(self.store.on_ground(0)), 1)
        self.assertEqual(self.game.rc.loot[0].uniqs, [row['uniq']])
        self.assertEqual(self.game.frames, [('cmdAck', dict(
            res=inventory.RES_REFUSED, loot_error='Не удалось забрать добычу. Попробуйте ещё раз.'))])

    def test_repeated_pickup_cannot_reclaim_trophy_from_new_owner(self):
        row = self.drop()
        self.pickup(row)
        self.game.frames.clear()
        self.actor(self.thief)
        self.pickup(row)
        self.assertEqual(self.store.item(row['uniq'])['char_id'], self.k)
        self.assertEqual(self.game.frames, [('cmdAck', dict(res=inventory.RES_NOT_FOUND))])


if __name__ == '__main__':
    run_cases(TrophyDrops, TrophyPickup)
