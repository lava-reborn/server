"""Warehouse damage-ranked capture and passive ownership use live memberships."""
import asyncio
import os
import unittest
from types import MethodType
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import combat
import holdings
import mobs
import rooms
import storage
import world
from test_clan_bases import ClanBases, SLOT
from testkit import attack_fixture, run_cases


class WarehouseAttackContribution(unittest.TestCase):
    """Attack completion and real checkpoint writes, with deterministic impacts."""
    def setUp(self):
        import accounts
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        self.enterContext(patch.object(combat.Fighter, 'reject_event_action', return_value=False))
        self.enterContext(patch.object(combat.Fighter, 'xp_reward', return_value=1))
        self.enterContext(patch.object(combat, 'roll', return_value=True))
        self.enterContext(patch.object(combat, 'now', return_value=100))
        self.enterContext(patch.object(mobs, 'adjacent', return_value=True))

    def attack(self, kind):
        f, ch, room, _used, frames, row = attack_fixture()
        f.level, f.ap, f.present = 8, 100, lambda _rc: True
        room.loc, room.key, room.ws = world.location(111), 111, True
        f.sess.loc = room.loc
        f.sess.inv.push_di = Mock()
        f.store = self.store
        f.store.item = lambda _uniq: row
        f.store.update_item = lambda _uniq, **fields: row.update(fields)
        f.hold_stats = f.release_stats = lambda: None
        f.award_xp = MethodType(combat.Fighter.award_xp, f)
        rc = f.rc
        rc.store, rc.within_fire = self.store, lambda *_args: True
        rc.after_hostile, rc.kill, rc.push_vitals, rc.hit_landed = Mock(), Mock(), Mock(), Mock()
        rc.melee_critical, rc.melee_damage = lambda *_args: False, lambda *_args: (50, 0)
        target = NS(is_player=False, alive=True, eid=100, type_id=7448, cell=1,
                    hp=50, sp=0, hp_max=50, sp_max=0, slot=SLOT, stats=NS(),
                    xp_ledger={}, capture_harm={}, present=lambda _rc: True,
                    sp_now=lambda: 0, dodge_melee=lambda: 0, crit_evade_melee=lambda: 0)
        def damage(h, s):
            target.hp = max(0, target.hp - h)
            target.sp = max(0, target.sp - s)
            return target.hp == 0
        target.apply_damage = Mock(side_effect=damage)
        def burst(shooter, mark, cell, weapon, live, others, **_kw):
            killed = target.apply_damage(50, 0)
            if kind == 'collateral':
                others.append((target, 50, 0, killed, 50))
                return 0, 0, 0, False
            return 50, 0, 1, killed
        rc.burst = Mock(side_effect=burst)
        weapon = NS(num_shots=1, max_range=10, skill=combat.progression.SHOOTING, spec=None)
        if kind == 'melee':
            run = lambda: combat.Fighter.strike_now(f, target, None, (50, 50), combat.SPEC_FIST, 5)
        else:
            run = lambda: combat.Fighter.fire_now(f, row['uniq'],
                None if kind == 'collateral' else target, 1, weapon, 5)
        return f, target, frames, row, run

    def test_membership_failure_cancels_before_damage_and_resource_consumption(self):
        for kind in ('ranged', 'collateral', 'melee'):
            with self.subTest(kind=kind):
                f, target, frames, row, run = self.attack(kind)
                before = (row['ammo_count'], row['brk'], f.ap)
                with patch.object(self.store, 'clan_member', side_effect=RuntimeError('membership unavailable')):
                    run()
                target.apply_damage.assert_not_called()
                f.rc.kill.assert_not_called()
                f.rc.burst.assert_not_called()
                self.assertEqual((row['ammo_count'], row['brk'], f.ap), before)
                self.assertFalse(getattr(f, 'recovery_until', 0))
                self.assertIn(('actionCancel', dict(release=1, stop_aim=1)), frames)
                self.assertIn(('c_ap', dict(ap=100)), frames)
                self.assertIsNone(self.store.holding_battle('wh_sever'))

    def test_lethal_hits_use_pre_damage_membership_without_a_second_read(self):
        for kind in ('ranged', 'collateral', 'melee'):
            with self.subTest(kind=kind):
                f, target, _frames, _row, run = self.attack(kind)
                def membership(_char):
                    self.assertEqual(target.hp, 50)
                    return dict(clan_id=10, clan_name='A')
                with patch.object(self.store, 'clan_member', side_effect=membership) as read:
                    run()
                read.assert_called_once_with(1)
                self.assertEqual(target.capture_contributions['1:10']['harm'], 50)
                self.assertEqual(target.capture_total, 50)
                f.rc.kill.assert_called_once()
                slot, state = self.store.holding_battle('wh_sever')
                self.assertEqual((slot, state['hp'], state['total']), (SLOT, 0, 50))
                self.assertEqual(state['contributions'], target.capture_contributions)

    def test_capture_membership_is_not_queried_outside_public_warehouses(self):
        f, _target, _frames, _row, _run = self.attack('ranged')
        with patch.object(self.store, 'clan_member', side_effect=AssertionError('unexpected lookup')):
            self.assertIs(holdings.contribution_member(f, NS(type_id=0)), holdings.CONTRIBUTION_UNSET)
            f.store = object()  # Private test actors use their own inventory store.
            self.assertIs(holdings.contribution_member(f), holdings.CONTRIBUTION_UNSET)
            f.store = self.store
            f.rc.room.key = (111, 1)
            self.assertIs(holdings.contribution_member(f), holdings.CONTRIBUTION_UNSET)
            f.rc.room.loc = world.location(31)
            f.rc.room.key = 31
            self.assertIs(holdings.contribution_member(f), holdings.CONTRIBUTION_UNSET)

    def test_xp_failure_still_checkpoints_capture_and_finishes_death(self):
        for kind in ('ranged', 'collateral', 'melee'):
            with self.subTest(kind=kind):
                f, target, _frames, _row, run = self.attack(kind)
                with patch.object(self.store, 'clan_member', return_value=dict(clan_id=10, clan_name='A')), \
                        patch.object(combat.Fighter, 'xp_reward', side_effect=RuntimeError('XP unavailable')):
                    with self.assertRaisesRegex(RuntimeError, 'XP unavailable'):
                        run()
                f.rc.kill.assert_called_once()
                self.assertEqual(self.store.holding_battle('wh_sever')[1]['contributions'],
                                 target.capture_contributions)
                self.assertEqual(target.capture_contributions['1:10']['harm'], 50)

    def test_checkpoint_write_failure_keeps_complete_in_memory_ledger(self):
        f, target, _frames, _row, run = self.attack('ranged')
        with patch.object(self.store, 'clan_member', return_value=dict(clan_id=10, clan_name='A')), \
                patch.object(self.store, 'save_holding_battle', side_effect=RuntimeError('write unavailable')):
            run()
        f.rc.kill.assert_called_once()
        self.assertEqual((target.capture_total, target.capture_contributions['1:10']['harm']), (50, 50))

    def test_primary_xp_failure_does_not_skip_collateral_warehouse_credit(self):
        f, target, _frames, row, _run = self.attack('collateral')
        guard = NS(is_player=False, eid=99, hp=1)
        award = f.award_xp
        def credit(skill, spec, harm, body, **kw):
            if body is guard:
                raise RuntimeError('primary XP unavailable')
            award(skill, spec, harm, body, **kw)
        f.award_xp = credit
        weapon = NS(num_shots=1, max_range=10, skill=combat.progression.SHOOTING, spec=None)
        with patch.object(self.store, 'clan_member', return_value=dict(clan_id=10, clan_name='A')):
            with self.assertRaisesRegex(RuntimeError, 'primary XP unavailable'):
                combat.Fighter.fire_now(f, row['uniq'], guard, None, weapon, 5)
        f.rc.kill.assert_called_once()
        self.assertEqual(target.capture_contributions['1:10']['harm'], 50)


class WarehouseSettlementRecovery(unittest.TestCase):
    setUp = ClanBases.setUp
    supporters = ClanBases.supporters

    def test_closed_window_recovery_never_reads_or_settles_a_private_scene(self):
        site, rc, mob = self.scene()
        rc.room.key = (site.loc, 'private')
        mob._warehouse_pending_loaded = False
        before = mob.slot, mob.alive, mob.away, mob.hp, mob.sp
        with patch.object(self.store, 'holding_battle', side_effect=AssertionError('private read')):
            holdings.recover_pending_warehouse_death(rc, mob, SLOT + 3601)
        self.assertEqual((mob.slot, mob.alive, mob.away, mob.hp, mob.sp), before)
        self.assertFalse(mob._warehouse_pending_loaded)

    def scene(self):
        site = holdings.site('wh_sever')
        room = rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types())
        rc = combat.RoomCombat(room, self.store)
        rc.keep_hours()
        mob = next(m for m in rc.mobs.values() if m.type_id == site.boss)
        own = [self.cid, self.supporters()[0]['char']]
        seats = WarehouseCaptureRules.fighters(self, own, site.min_level)
        mob.hp = mob.sp = 0
        for seat in seats:
            seat.combat.rc = rc
            holdings.record_contribution(seat.combat, mob, (mob.hp_max + mob.sp_max) / 2)
        return site, rc, mob

    def test_repeated_settlement_failures_keep_snapshot_and_retry_without_replaying_death(self):
        async def check():
            site, rc, mob = self.scene()
            original = self.store.holding_set
            attempts = 0
            def unavailable(*args, **kw):
                nonlocal attempts
                attempts += 1
                if attempts <= 2:
                    raise RuntimeError('capture unavailable')
                return original(*args, **kw)
            with patch.object(self.store, 'holding_set', side_effect=unavailable), \
                    patch.object(combat.RoomCombat, 'materialize_loot') as loot, \
                    patch.object(rc, 'settle_xp') as xp, patch.object(holdings, 'refresh'):
                rc.kill(mob, None)
                snap = mob.capture
                self.assertIsNotNone(snap)
                rc.corpse_gone(mob, [])
                self.assertIs(mob.capture, snap)
                self.assertFalse(mob._corpse_done)
                self.assertIsNotNone(mob._corpse_timer)
                self.assertEqual(self.store.boss_kills([rc.boss_spot(mob)]),
                                 {rc.boss_spot(mob): mob.slot})
                self.assertFalse(self.store.holding_battle(site.key)[1]['settled'])
                rc.corpse_gone(mob, [])
                self.assertTrue(mob._corpse_done)
                self.assertIsNone(mob.capture)
                self.assertTrue(self.store.holding_battle(site.key)[1]['settled'])
                self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)
                counts = loot.call_count, xp.call_count, attempts
                rc.corpse_gone(mob, [])
                self.assertEqual((loot.call_count, xp.call_count, attempts), counts)
        asyncio.run(check())

    def test_restart_recovers_pending_capture_despite_legacy_death_marker(self):
        site, old, mob = self.scene()
        self.store.boss_killed(old.boss_spot(mob), mob.slot)
        room = rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types())
        rc = combat.RoomCombat(room, self.store)
        dead = next(m for m in rc.mobs.values() if m.type_id == site.boss)
        self.assertTrue(dead.away and not dead.alive)
        with patch.object(rc, 'kill') as kill, patch.object(rc, 'settle_xp') as xp, \
                patch.object(combat.RoomCombat, 'materialize_loot') as loot, \
                patch.object(holdings, 'refresh'):
            with patch.object(self.store, 'holding_set', side_effect=RuntimeError('still unavailable')):
                rc.keep_hours()
            self.assertIsNone(getattr(dead, '_capture_cycle', None))
            self.assertIsNone(self.store.holding(site.key))
            rc.keep_hours()
            self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)
            self.assertTrue(self.store.holding_battle(site.key)[1]['settled'])
            rc.keep_hours()
            kill.assert_not_called()
            xp.assert_not_called()
            loot.assert_not_called()
            self.assertTrue(dead.away and not dead.alive)

    def test_previous_day_pending_capture_does_not_claim_new_day(self):
        site, rc, mob = self.scene()
        mob.capture = holdings.snapshot(rc, mob, None)
        self.now += 86400
        self.assertEqual(holdings.settle(rc, mob), 'none')
        self.assertIsNone(mob.capture)
        self.assertIsNone(self.store.holding(site.key))

    def test_restart_pays_pending_loot_without_replaying_committed_capture(self):
        self.restart_pending_loot(close_window=False)

    def test_lethal_checkpoint_before_kill_recovers_capture_and_loot_after_closing(self):
        async def check():
            site, _old, _mob = self.scene()
            self.now += 2 * 3600
            rc = combat.RoomCombat(
                rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types()), self.store)
            mob = next(m for m in rc.mobs.values() if m.type_id == site.boss)
            with patch.object(mobs, 'loot_for', return_value=[(217, 2)]) as roll:
                rc.keep_hours()
                self.addCleanup(mob._corpse_timer.cancel)
                self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)
                state = self.store.holding_battle(site.key)[1]
                self.assertTrue(state['settled'] and state['loot']['paid'])
                rows = list(self.store.db.execute('SELECT * FROM ground'))
                self.assertTrue(rows)
                rc.keep_hours()
                self.assertEqual(roll.call_count, 1)
                self.assertEqual(list(self.store.db.execute('SELECT * FROM ground')), rows)
                self.assertEqual(len(self.store.holding_log(site.key)), 1)
        asyncio.run(check())

    def test_restart_pays_pending_loot_after_2100_without_replaying_capture(self):
        self.restart_pending_loot(close_window=True)

    def restart_pending_loot(self, close_window):
        async def check():
            site, old, mob = self.scene()
            mob.cell += 1
            cell = mob.cell
            with patch.object(old, 'drop_loot', side_effect=RuntimeError('loot insert unavailable')), \
                    patch.object(combat.RoomCombat, 'loot_multiplier', side_effect=[0.4, 0.8]):
                old.kill(mob, None)
                old.corpse_gone(mob, [])
            self.addCleanup(mob._corpse_timer.cancel)
            state = self.store.holding_battle(site.key)[1]
            self.assertTrue(state['settled'])
            self.assertFalse(state['loot']['paid'])
            self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)
            self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM ground').fetchone()['n'], 0)
            if close_window:
                self.now += 2 * 3600
            rc = combat.RoomCombat(
                rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types()), self.store)
            dead = next(m for m in rc.mobs.values() if m.type_id == site.boss)
            with patch.object(mobs, 'loot_for', return_value=[(217, 2)]) as roll, \
                    patch.object(rc, 'settle_xp') as xp:
                rc.keep_hours()
                self.assertEqual(roll.call_count, 1)
                self.assertEqual(roll.call_args.kwargs['multiplier'], 0.4)
                self.assertEqual(roll.call_args.kwargs['gold_multiplier'], 0.8)
                xp.assert_called_once_with(dead)
                self.assertEqual(dead.cell, cell)
                self.assertTrue(dead.away and not dead.alive)
                self.assertTrue(self.store.holding_battle(site.key)[1]['loot']['paid'])
                rows = list(self.store.db.execute('SELECT * FROM ground'))
                self.assertTrue(rows)
                rc.keep_hours()
                again = combat.RoomCombat(
                    rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types()), self.store)
                again.keep_hours()
                self.assertEqual(roll.call_count, 1)
                self.assertEqual(list(self.store.db.execute('SELECT * FROM ground')), rows)
                self.assertEqual(len(self.store.holding_log(site.key)), 1)
        asyncio.run(check())

    def test_materializing_loot_reads_its_receipt_once_inside_the_transaction(self):
        async def check():
            site, rc, mob = self.scene()
            with patch.object(rc, 'drop_loot', side_effect=RuntimeError('pending loot')):
                rc.kill(mob, None)
            self.addCleanup(mob._corpse_timer.cancel)
            state = self.store.holding_battle(site.key)[1]
            state['settled'] = True
            self.store.save_holding_battle(site.key, mob.slot, state)
            original = self.store.holding_battle
            def read(key):
                self.assertGreater(self.store.db._atomic_depth, 0)
                return original(key)
            with patch.object(self.store, 'holding_battle', side_effect=read) as lookup, \
                    patch.object(mobs, 'loot_for', return_value=[(217, 2)]):
                rc.materialize_loot(mob)
            lookup.assert_called_once_with(site.key)
            saved = original(site.key)[1]
            self.assertTrue(saved['settled'])
            self.assertTrue(saved['loot']['paid'])
        asyncio.run(check())

    def test_paid_receipt_from_an_older_spawn_does_not_suppress_current_loot(self):
        async def check():
            site, rc, mob = self.scene()
            with patch.object(rc, 'drop_loot', side_effect=RuntimeError('pending loot')):
                rc.kill(mob, None)
            self.addCleanup(mob._corpse_timer.cancel)
            self.store.save_holding_battle(site.key, mob.slot - 1,
                                          dict(settled=True, loot=dict(paid=True)))
            with patch.object(mobs, 'loot_for', return_value=[(217, 2)]):
                rc.materialize_loot(mob)
            slot, state = self.store.holding_battle(site.key)
            self.assertEqual(slot, mob.slot)
            self.assertFalse(state['settled'])
            self.assertTrue(state['loot']['paid'])
            self.assertTrue(list(self.store.db.execute('SELECT * FROM ground')))
        asyncio.run(check())

    def test_loot_receipt_rolls_back_with_items_and_recovers_an_uncertain_commit(self):
        async def check():
            site, rc, mob = self.scene()
            with patch.object(rc, 'drop_loot', side_effect=RuntimeError('pending loot')):
                rc.kill(mob, None)
            self.addCleanup(mob._corpse_timer.cancel)
            for operation in ('lay_down', 'save_holding_battle'):
                with patch.object(mobs, 'loot_for', return_value=[(217, 2)]), \
                        patch.object(self.store, operation, side_effect=RuntimeError('loot write failed')):
                    with self.assertRaisesRegex(RuntimeError, 'loot write failed'):
                        rc.materialize_loot(mob)
                self.assertFalse(self.store.holding_battle(site.key)[1]['loot']['paid'])
                self.assertEqual(self.store.db.execute('SELECT COUNT(*) AS n FROM items WHERE char_id = 0').fetchone()['n'], 0)
            raw = self.store.db.raw
            def no_commit():
                raise ConnectionError('commit did not reach database')
            proxy = NS(commit=no_commit, rollback=raw.rollback)
            with patch.object(mobs, 'loot_for', return_value=[(217, 2)]), \
                    patch.object(type(self.store.db), 'raw', property(lambda _db: proxy)), \
                    self.assertRaises(storage.CommitError):
                rc.materialize_loot(mob)
            self.assertFalse(self.store.holding_battle(site.key)[1]['loot']['paid'])
            self.assertEqual(list(self.store.db.execute('SELECT * FROM ground')), [])
            def lost_reply():
                raw.commit()
                raise ConnectionError('commit reply lost')
            proxy = NS(commit=lost_reply, rollback=raw.rollback)
            with patch.object(mobs, 'loot_for', return_value=[(217, 2)]), \
                    patch.object(type(self.store.db), 'raw', property(lambda _db: proxy)), \
                    self.assertRaises(storage.CommitError):
                rc.materialize_loot(mob)
            self.assertTrue(self.store.holding_battle(site.key)[1]['loot']['paid'])
            # A later pending-capture checkpoint must not undo the committed
            # receipt just because the in-memory COMMIT outcome is unknown.
            mob.capture = holdings.snapshot(rc, mob, None)
            state = self.store.holding_battle(site.key)[1]
            state['settled'] = False
            self.store.save_holding_battle(site.key, mob.slot, state)
            holdings.checkpoint_pending_death(rc, mob)
            self.assertTrue(self.store.holding_battle(site.key)[1]['loot']['paid'])
            before = list(self.store.db.execute('SELECT * FROM ground'))
            self.assertTrue(before)
            with patch.object(rc, 'drop_loot', side_effect=AssertionError('duplicate loot')):
                rc.materialize_loot(mob)
            self.assertEqual(list(self.store.db.execute('SELECT * FROM ground')), before)
            self.assertIn(mob.cell, rc.loot)
        asyncio.run(check())

    def test_boss_disappearing_alive_does_not_complete_capture(self):
        site, rc, mob = self.scene()
        mob.hp = mob.hp_max // 2
        self.store.save_holding_battle(site.key, mob.slot, holdings._battle_state(mob))
        with patch.object(holdings, 'settle') as settle:
            rc.boss_leaves(mob)
            restored = combat.RoomCombat(
                rooms.Room(world.location(site.loc), rooms.IdAllocator(), world.mob_types()), self.store)
            restored.keep_hours()
            settle.assert_not_called()
        self.assertIsNone(self.store.holding(site.key))
        self.assertEqual(self.store.holding_log(site.key), [])
        self.assertEqual(self.store.boss_kills([rc.boss_spot(mob)]), {})
        returned = next(m for m in restored.mobs.values() if m.type_id == site.boss)
        self.assertTrue(returned.alive)
        self.assertEqual(returned.hp, mob.hp)

    def test_committed_capture_with_lost_confirmation_is_not_settled_twice(self):
        site, rc, mob = self.scene()
        mob.capture = holdings.snapshot(rc, mob, None)
        snap = mob.capture
        raw = self.store.db.raw
        def lost_reply():
            raw.commit()
            raise ConnectionError('commit reply lost')
        proxy = NS(commit=lost_reply, rollback=raw.rollback)
        with patch.object(type(self.store.db), 'raw', property(lambda _db: proxy)), \
                self.assertRaises(storage.CommitError):
            holdings.settle(rc, mob)
        self.assertIs(mob.capture, snap)
        self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)
        holdings.checkpoint_pending_death(rc, mob)
        self.assertTrue(self.store.holding_battle(site.key)[1]['settled'])
        self.assertIsNone(holdings.settle(rc, mob))
        self.assertIsNone(mob.capture)
        self.assertEqual(len(self.store.holding_log(site.key)), 1)

    def test_pending_death_and_battle_checkpoint_roll_back_together(self):
        site, rc, mob = self.scene()
        mob.capture = holdings.snapshot(rc, mob, None)
        before = self.store.holding_battle(site.key)
        mob.capture_sequence += 1
        with patch.object(self.store, 'boss_killed', side_effect=RuntimeError('death write failed')), \
                self.assertRaises(RuntimeError):
            holdings.checkpoint_pending_death(rc, mob)
        self.assertEqual(self.store.holding_battle(site.key), before)
        self.assertEqual(self.store.boss_kills([rc.boss_spot(mob)]), {})
        self.assertIsNotNone(mob.capture)
        holdings.checkpoint_pending_death(rc, mob)
        self.assertEqual(self.store.holding_battle(site.key)[1]['sequence'], mob.capture_sequence)
        self.assertEqual(self.store.boss_kills([rc.boss_spot(mob)]), {rc.boss_spot(mob): mob.slot})


class WarehouseCaptureRules(unittest.TestCase):
    setUp = ClanBases.setUp
    supporters = ClanBases.supporters

    def sites(self):
        return [s for s in holdings.sites().values() if s.kind == 'warehouse']

    def fighters(self, ids, level):
        seats = []
        for char_id in ids:
            sess = NS(char_id=char_id, send=Mock())
            sess.combat = NS(is_player=True, store=self.store, sess=sess,
                             dead=False, level=level, cell=100,
                             present=lambda _rc: True, preparing=lambda: False)
            seats.append(sess)
        return seats

    def capture_scene(self, site, seats, harm):
        room = NS(loc=world.location(site.loc), players=seats, npcs={})
        rc = NS(store=self.store, room=room, boss_spot=lambda mob: 'warehouse-test-'+site.key)
        mob = NS(type_id=site.boss, slot=SLOT, hp_max=1000, sp_max=1000,
                 capture_harm=harm, hp=1000, sp=1000)
        for seat in seats:
            seat.combat.rc = rc
            holdings.record_contribution(seat.combat, mob, harm.get(seat.char_id, 0))
        return rc, mob

    def test_all_seven_warehouses_use_damage_ranking_and_settle_each_cycle_once(self):
        self.assertEqual(len(self.sites()), 7)
        self.assertEqual((holdings.table().squad, holdings.BASE_SQUAD), (2, 3))
        own = [self.cid, self.supporters()[0]['char']]
        account, _ = self.store.register('warehouse-rival', 'test-only')
        rival, _ = self.store.create_character(account, 'WarehouseRival', 0, '1')
        rival_clan = self.store.clan_create(rival, 'Rival clan', 'warehouse-rival', '', None)
        rivals = [rival, self.supporters(rival_clan)[0]['char']]
        for site in self.sites():
            with self.subTest(site=site.key):
                seats = self.fighters(own + rivals, site.min_level)
                rc, mob = self.capture_scene(site, seats,
                    {**dict.fromkeys(own, 1), **dict.fromkeys(rivals, 500)})
                mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                with patch.object(holdings, 'refresh'):
                    self.assertEqual(holdings.settle(rc, mob), 'capture')
                held = self.store.holding(site.key)
                self.assertEqual((held['clan_id'], held['by_char']), (rival_clan, rival))
                self.assertIsNone(holdings.settle(rc, mob))
                mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                self.assertIsNone(holdings.settle(rc, mob))
                self.assertEqual(self.store.holding(site.key)['since'], held['since'])

    def test_eligibility_is_checked_at_hit_and_not_retroactively_at_death(self):
        own = [self.cid, self.supporters()[0]['char']]
        cases = ('one', 'predead', 'low', 'high', 'no_damage', 'duplicate',
                 'dead_after', 'away_after', 'left_clan_after', 'no_killer')
        for site in self.sites():
            for index, case in enumerate(cases):
                with self.subTest(site=site.key, case=case), patch('bosses.clock', return_value=SLOT+index*86400+1):
                    seats = self.fighters(own, site.min_level)
                    harm = dict.fromkeys(own, 10)
                    if case == 'one': harm.pop(own[-1])
                    if case == 'predead': seats[-1].combat.dead = True
                    if case == 'low': seats[-1].combat.level -= 1
                    if case == 'high': seats[-1].combat.level = (site.max_level or 20)+1
                    if case == 'no_damage': harm[own[-1]] = 0
                    if case == 'duplicate': seats = seats[:1]+seats[:1]
                    rc, mob = self.capture_scene(site, seats, harm)
                    mob.slot = SLOT+index*86400
                    if case == 'dead_after': seats[-1].combat.dead = True
                    if case == 'away_after': rc.room.players = []
                    if case == 'left_clan_after': self.store.clan_member_remove(own[-1], self.clan)
                    killer = None if case == 'no_killer' else seats[0].combat
                    mob.capture = holdings.snapshot(rc, mob, killer)
                    valid = case in ('dead_after', 'away_after', 'left_clan_after', 'no_killer') or case == 'high' and site.max_level is None
                    with patch.object(holdings, 'refresh'):
                        self.assertEqual(holdings.settle(rc, mob), 'capture' if valid else 'none')
                    self.assertEqual(self.store.holding(site.key) is not None, valid)
                    if case == 'left_clan_after': self.store.clan_member_add(own[-1], self.clan, 0, '')

    def test_return_home_and_regeneration_do_not_erase_the_first_warehouse_contributor(self):
        own = [self.cid, self.supporters()[0]['char']]
        for site in self.sites():
            with self.subTest(site=site.key):
                seats = self.fighters(own, site.min_level)
                rc, mob = self.capture_scene(site, seats, {own[1]: 700})
                rc.push_vitals = Mock()
                mob.hp = mob.sp = 500
                combat.RoomCombat.mob_recover(rc, mob)
                combat.RoomCombat.regen_mob(rc, mob, 10**9)
                self.assertEqual((mob.hp, mob.sp), (500, 500))
                self.assertEqual(mob.capture_harm, {own[1]: 700})
                rc.push_vitals.assert_not_called()
                mob.capture_harm[own[0]] = 100
                holdings.record_contribution(seats[0].combat, mob, 100)
                mob.hp = 0
                mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                with patch.object(holdings, 'refresh'):
                    self.assertEqual(holdings.settle(rc, mob), 'capture')
                self.assertEqual(self.store.holding(site.key)['clan_id'], self.clan)

    def test_halfa_south_and_north_have_identical_mixed_level_capture_rules(self):
        own = [self.cid, self.supporters()[0]['char']]
        for site in (holdings.site('wh_sever'), holdings.site('wh_ug')):
            for index, helper_level in enumerate((12, 16, 17)):
                with self.subTest(site=site.key, levels=(12, helper_level)), \
                        patch('bosses.clock', return_value=SLOT+index*86400+1):
                    seats = self.fighters(own, 12)
                    seats[1].combat.level = helper_level
                    rc, mob = self.capture_scene(site, seats, dict.fromkeys(own, 100))
                    mob.slot = SLOT+index*86400
                    mob.capture = holdings.snapshot(rc, mob, seats[0].combat)
                    with patch.object(holdings, 'refresh'):
                        self.assertEqual(holdings.settle(rc, mob),
                                         'capture' if helper_level == 12 else 'none')
                    self.assertEqual(self.store.holding(site.key) is not None, helper_level == 12)

    def test_warehouse_defenders_are_passive_but_retaliate_against_the_owner(self):
        member = self.supporters()[0]['char']
        owner, outsider = [s.combat for s in self.fighters((member, 999999), 20)]
        for site in self.sites():
            self.store.holding_set(site.key, self.clan, 'admin')
            for kind in (site.boss, *site.guards):
                with self.subTest(site=site.key, type_id=kind):
                    rc = combat.RoomCombat.__new__(combat.RoomCombat)
                    rc.store = self.store
                    rc.room = NS(loc=world.location(site.loc))
                    rc.set_ws = Mock()
                    mob = mobs.Mob(123, kind, owner.cell)
                    rc.fighters = lambda: [owner]
                    self.assertTrue(holdings.warehouse_defender_passive(rc, mob, owner))
                    self.assertFalse(holdings.defender_friendly(rc, mob, owner))
                    self.assertIsNone(rc.nearest_fighter(mob.cell, 20, mob))
                    rc.aggro(mob, owner, t=100)
                    self.assertIsNone(mob.target)
                    rc.set_ws.assert_not_called()
                    rc.fighters = lambda: [owner, outsider]
                    self.assertIs(rc.nearest_fighter(mob.cell, 20, mob), outsider)
                    rc.aggro(mob, outsider, t=100)
                    self.assertIs(mob.target, outsider)
                    mob.target = None
                    with patch.object(combat, 'now', return_value=100):
                        rc.after_hostile(owner, mob)
                    self.assertIs(mob.target, owner)
                    self.store.holding_clear(site.key, 'admin')
                    self.assertFalse(holdings.warehouse_defender_passive(rc, mob, owner))
                    self.store.holding_set(site.key, self.clan, 'admin')
        self.assertTrue(self.store.clan_member_remove(member, self.clan))
        self.assertFalse(holdings.warehouse_defender_passive(rc, mob, owner))

    def test_warehouse_passivity_does_not_cover_unrelated_mobs_or_private_clones(self):
        site = self.sites()[0]
        self.store.holding_set(site.key, self.clan, 'admin')
        owner = self.fighters((self.cid,), 20)[0].combat
        rc = NS(store=self.store, room=NS(loc=world.location(site.loc)))
        self.assertFalse(holdings.warehouse_defender_passive(rc, mobs.Mob(1, 82, 100), owner))
        owner.store = object()
        self.assertFalse(holdings.warehouse_defender_passive(rc, mobs.Mob(2, site.boss, 100), owner))


if __name__ == '__main__':
    run_cases(WarehouseCaptureRules, WarehouseAttackContribution, WarehouseSettlementRecovery)
