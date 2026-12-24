"""Mixed offline buff policies with real storage and lifecycle hooks."""
import copy
import logging
logging.disable(logging.CRITICAL)
import unittest
from unittest.mock import patch

import accounts
import boss_switch
import combat
import effects
import new_year
import progression
import server
from protocol import decode
import test_training_ground as fixtures
from testkit import run_cases


class OnlineEffects(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await fixtures.TrainingGround.asyncSetUp(self)
        self.s.account = self.store.by_credential(accounts.credential('training-test', 'test-only'))
        boss_switch.bind(self.store, self.s, server.DEVICE_GUARD, history=True)

    asyncTearDown = fixtures.TrainingGround.asyncTearDown

    def reconnect(self):
        incoming = server.Session(fixtures.Writer(), 'reconnect')
        incoming.cmd_login(dict(hash=accounts.credential('training-test', 'test-only')))
        self.assertTrue(incoming.logged_in)
        self.assertEqual(incoming.account['id'], self.s.account['id'])
        return incoming

    def manager(self):
        self.now = 1000000.0
        self.enterContext(patch.object(effects.time, 'time', lambda: self.now))
        self.s.char.set_skill(progression.SHOOTING, 17)
        self.s.on_map = False
        self.s.room.players[self.s] = True
        self.s.room.combat = combat.RoomCombat(self.s.room, self.store)
        self.s.effects = effects.Effects(self.s)
        self.s.effects.load()
        self.addCleanup(self.s.effects.close)
        return self.s.effects

    def activate(self, source):
        row = self.s.inv.create(source)
        effects.activate(self.s.combat, row['uniq'], self.s.combat, 0)
        remaining = self.store.item(row['uniq'])
        self.assertEqual(remaining['use_count'] if remaining else 0, row['use_count'] - 1)
        return self.s.effects.active[effects.definition(source)['family']]

    async def test_only_development_boosters_survive_long_offline(self):
        manager = self.manager()
        for source in (4183, 4185, 3470, 3473, 3476, 4936, 4956, 3897, 3561, 3789):
            self.activate(source)
        self.assertEqual(len(manager.active), 10)
        self.now += 125
        manager.close()
        self.now += 7 * 86400
        manager.load()
        self.assertEqual(set(manager.active), {'experience_up', 'mob_drop'})
        for active in manager.active.values():
            self.assertEqual(active.deadline - self.now,
                             effects.definition(active.source)['duration'] - 125)
        self.assertEqual({row['source'] for row in self.store.effects_for(self.s.char_id)}, {3561, 3789})

    async def test_xp_anti_xp_and_loot_freeze_offline_but_expire_online(self):
        manager = self.manager()
        sources = (effects.EXPERIENCE_UP + effects.EXPERIENCE_DOWN + effects.SCANNERS
                   + (60118, 60119, 60120, new_year.ICICLE, new_year.FROZEN_TIME))
        self.assertCountEqual(effects.ONLINE_ONLY, sources)
        for source in sources:
            with self.subTest(source=source):
                self.now = new_year.midnight(2026, 12, 23)
                active = self.activate(source)
                self.now += 45
                manager.close()
                self.now += 7 * 86400
                manager.load()
                restored = manager.active[effects.definition(source)['family']]
                self.assertEqual(restored.deadline - self.now, active.deadline - active.started - 45)
                manager.dynamic(effects.FIRST + source)
                self.assertEqual(decode(self.s.writer.frames[-1][:-1])[1]['time'], 45000)
                self.now = restored.deadline
                manager.refresh(notify=False)
                self.assertFalse(manager.active)
                self.assertEqual(self.store.effects_for(self.s.char_id), [])

    async def test_lingering_expiry_does_not_spend_or_apply_development_boosters(self):
        manager = self.manager()
        for source in (3114, 3789, 3115):
            self.activate(source)
        self.now += 30
        with patch.object(self.s, 'should_linger', return_value=True):
            self.s.close()
        before = copy.deepcopy(manager.active)
        rows = {r['source']: r for r in self.store.effects_for(self.s.char_id)}
        self.assertEqual(effects.multiplier(self.s, 'mob_exp'), 1)
        self.assertEqual(effects.multiplier(self.s, 'mob_drop'), 1)
        self.now += 7 * 86400
        timer = manager.timer
        timer._callback(*timer._args)
        self.assertEqual(set(manager.active), {'experience_up', 'mob_drop'})
        self.assertEqual(self.s.char.bonus_cp, 0)
        self.assertIsNone(manager.timer)
        self.assertEqual({r['source']: r for r in self.store.effects_for(self.s.char_id)},
                         {source: rows[source] for source in (3114, 3789)})
        incoming = self.reconnect()
        with patch.dict(server.ONLINE.by_char, {self.s.char_id: self.s}):
            incoming.cmd_selPers(dict(num=incoming.characters[0]['slot']))
        self.assertIs(incoming.resumed, self.s)
        self.assertFalse(self.s.closed)
        for family in ('experience_up', 'mob_drop'):
            self.assertEqual(manager.active[family].deadline - self.now,
                             before[family].deadline - (self.now - 7 * 86400))
        self.assertGreater(effects.multiplier(self.s, 'mob_exp'), 1)
        self.assertGreater(effects.multiplier(self.s, 'mob_drop'), 1)

    async def test_repeated_pause_resume_never_spends_development_booster_offline(self):
        manager = self.manager()
        for source in (3114, 3789, 3115):
            self.activate(source)
        for _ in range(10):
            self.now += 7
            manager.pause()
            manager.pause()
            self.now += 17
            manager.resume()
            manager.resume()
        self.assertEqual(manager.active['experience_up'].deadline - self.now,
                         effects.definition(3114)['duration'] - 70)
        self.assertEqual(manager.active['mob_drop'].deadline - self.now,
                         effects.definition(3789)['duration'] - 70)
        self.assertEqual(manager.active['critical_probability'].deadline - self.now, 600 - 240)

    async def test_process_loss_preserves_boosters_from_last_online_checkpoint(self):
        manager = self.manager()
        for source in (3114, 3789, 3115):
            self.activate(source)
        self.now += 120
        self.store.checkpoint_effects([self.s.char_id], self.now)
        manager.timer.cancel()
        manager.timer = None
        self.now += 7 * 86400
        fresh = effects.Effects(self.s)
        fresh.load()
        self.addCleanup(fresh.close)
        self.assertEqual(set(fresh.active), {'experience_up', 'mob_drop'})
        for active in fresh.active.values():
            self.assertEqual(active.deadline - self.now, effects.definition(active.source)['duration'] - 120)
        manager.active.clear()

    async def test_legacy_development_booster_without_checkpoint_does_not_resurrect(self):
        manager = self.manager()
        self.store.put_effect(self.s.char_id, 'experience_up', 3114, self.now - 100, self.now + 1700)
        self.store.put_effect(self.s.char_id, 'mob_drop', 3789, self.now - 2000, self.now - 200)
        manager.load()
        self.assertEqual(set(manager.active), {'experience_up'})
        self.assertEqual(manager.active['experience_up'].deadline - self.now, 1700)

    async def test_failed_mixed_resume_rolls_back_all_boosters_before_retry(self):
        manager = self.manager()
        for source in (3114, 3789, 3115):
            self.activate(source)
        self.now += 20
        manager.pause()
        before = copy.deepcopy(manager.active)
        rows = self.store.effects_for(self.s.char_id)
        self.now += 7 * 86400
        original = self.store.put_effect
        def fail_second(char_id, family, *args, **kwargs):
            if family == 'mob_drop':
                raise RuntimeError('write failed')
            return original(char_id, family, *args, **kwargs)
        with patch.object(self.store, 'put_effect', side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                manager.resume()
        self.assertEqual(manager.active, before)
        self.assertIsNotNone(manager._paused_at)
        self.assertEqual(self.store.effects_for(self.s.char_id), rows)
        manager.resume()
        self.assertEqual(set(manager.active), {'experience_up', 'mob_drop'})
        self.assertEqual(manager.active['experience_up'].deadline - self.now,
                         effects.definition(3114)['duration'] - 20)

    async def test_upgrade_preserves_only_development_boosters_at_migration_checkpoint(self):
        manager = self.manager()
        for family, source in (('experience_up', 3114), ('mob_drop', 3789),
                               ('critical_probability', 3115)):
            self.store.put_effect(self.s.char_id, family, source, self.now, self.now + 600)
        self.store.db.execute('ALTER TABLE char_effects DROP COLUMN checkpoint_at')
        self.store.db.commit()
        self.now += 120
        accounts.migrate(self.store.db)
        self.now += 7 * 86400
        manager.load()
        self.assertEqual(set(manager.active), {'experience_up', 'mob_drop'})
        self.assertTrue(all(active.deadline - self.now == 480 for active in manager.active.values()))

    async def test_repeated_disconnect_resume_consumes_offline_time(self):
        manager = self.manager()
        self.activate(3115)
        total = effects.definition(3115)['duration']
        for _ in range(10):
            self.now += 7
            manager.pause()
            self.assertIsNotNone(manager.timer)
            self.now += 17
            manager.resume()
        row = manager.active['critical_probability']
        self.assertEqual(row.deadline - self.now, total - 240)
        self.assertEqual(self.now - row.started, 240)

    async def test_paused_lingering_body_consumes_absolute_time(self):
        manager = self.manager()
        self.activate(3473)
        before = copy.deepcopy(manager.bonus)
        self.now += 5
        manager.pause()
        self.now += 100
        manager.refresh(notify=False)
        self.assertEqual(manager.clock(), self.now)
        self.assertEqual(manager.bonus, before)
        self.assertIsNotNone(manager.timer)
        manager.resume()
        self.assertEqual(manager.active['Дофрамин'].deadline - self.now, 3495)

    async def test_lingering_body_expires_at_deadline_and_reconnect_cannot_restore_bonus(self):
        manager = self.manager()
        active = self.activate(3115)
        with patch.object(self.s, 'should_linger', return_value=True):
            self.s.close()
        self.assertIsNotNone(self.s.linger)
        timer = manager.timer
        self.assertIsNotNone(timer)
        self.assertFalse(timer.cancelled())
        self.now = active.deadline
        # Execute the actual scheduled callback, without waiting ten minutes.
        timer._callback(*timer._args)
        self.assertFalse(manager.active)
        self.assertEqual(self.s.char.bonus_cp, 0)
        self.assertIsNone(manager.timer)
        manager.resume()
        self.assertFalse(manager.active)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])
        self.s.close(force=True)

    async def test_short_offline_preserves_absolute_periodic_phase(self):
        manager = self.manager()
        active = self.activate(3914)
        self.now += 650
        manager.close()
        self.now += 550
        manager.load()
        self.assertEqual(manager.active[effects.definition(3914)['family']], active)
        self.assertEqual(manager.bonus['attribs'][:2], [2, 2])

    async def test_periodic_effect_expires_offline_without_catching_up(self):
        manager = self.manager()
        self.activate(3914)
        self.now += 650
        manager.refresh(notify=False)
        self.assertEqual(manager.bonus['attribs'][:2], [1, 1])
        manager.close()
        self.now += 8 * 86400
        manager.load()
        self.assertFalse(manager.active)
        self.assertEqual(manager.bonus, effects.zero())

    async def test_heartbeat_checkpoint_does_not_preserve_buff_after_process_loss(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 120
        self.store.checkpoint_effects([self.s.char_id], self.now)
        # Simulate abrupt process loss, without invoking close or pause.
        manager.timer.cancel()
        manager.timer = None
        self.now += 9 * 86400
        fresh = effects.Effects(self.s)
        fresh.load()
        self.addCleanup(fresh.close)
        self.assertFalse(fresh.active)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])
        manager.active.clear()

    async def test_expiration_is_committed_and_cannot_resurrect_after_restart(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 600
        manager.refresh(notify=False)
        self.assertFalse(manager.active)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])
        self.now += 86400
        manager.load()
        self.assertFalse(manager.active)

    async def test_failed_checkpoint_does_not_preserve_expired_bonus_or_stop_other_timer(self):
        manager = self.manager()
        self.activate(3115)
        self.activate(3473)
        old_timer = manager.timer
        self.now += 600
        with patch.object(self.store, 'checkpoint_effects', side_effect=RuntimeError('SQL unavailable')), \
                patch.object(self.store, 'items_of', side_effect=RuntimeError('SQL unavailable')) as rows:
            manager.refresh()
            rows.assert_not_called()
        self.assertTrue(old_timer.cancelled())
        self.assertIsNotNone(manager.timer)
        self.assertFalse(manager.timer.cancelled())
        self.assertEqual(set(manager.active), {'Дофрамин'})
        self.assertEqual(manager.bonus['cp'], 0)
        self.assertEqual(self.s.char.effects['cp'], 0)
        self.assertEqual(self.s.char.bonus_cp, 0)
        command, packet = decode(self.s.writer.frames[-1][:-1])
        self.assertEqual(command, 'e_list')
        self.assertEqual(packet['effects'], [effects.FIRST + 3473])
        # The existing batched heartbeat retries storage, including deleting
        # expired rows, without an extra per-effect polling timer.
        with patch.object(server, 'SESSIONS', {self.s}):
            server.publish_online()
        rows = self.store.effects_for(self.s.char_id)
        self.assertEqual([row['source'] for row in rows], [3473])
        self.assertEqual(rows[0]['checkpoint_at'], self.now)
        manager.close()
        self.now += 86400
        manager.load()
        self.assertFalse(manager.active)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])

    async def test_failed_last_expiry_then_logout_before_heartbeat_cannot_restore_the_dose(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 600
        with patch.object(self.store, 'checkpoint_effects', side_effect=RuntimeError('SQL unavailable')):
            manager.refresh(notify=False)
        self.assertFalse(manager.active)
        self.assertIsNone(manager.timer)
        self.assertEqual(len(self.store.effects_for(self.s.char_id)), 1)
        # The DB recovers, but this player leaves before the next heartbeat.
        self.s.close(force=True)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])
        self.now += 86400
        manager.load()
        self.assertFalse(manager.active)
        self.assertEqual(self.s.char.bonus_cp, 0)
        self.assertEqual(manager.bonus, effects.zero())
        self.assertFalse(any(row['type_id'] == 3115 for row in self.s.inv.rows()))

    async def test_effect_delta_and_normal_gear_recount_do_not_double_or_erase_bonuses(self):
        manager = self.manager()
        baseline = self.s.char.bonus_cp
        self.activate(3115)
        bonus = effects.definition(3115)['bonuses']['cp']
        for _ in range(3):
            manager.refresh(notify=False)
            self.assertEqual(self.s.char.bonus_cp, baseline + bonus)
            self.s.inv.refresh_gear(push=False)
            self.assertEqual(self.s.char.bonus_cp, baseline + bonus)
        self.now += 600
        manager.refresh(notify=False)
        self.assertEqual(self.s.char.bonus_cp, baseline)
        self.s.inv.refresh_gear(push=False)
        self.assertEqual(self.s.char.bonus_cp, baseline)

    async def test_notification_failure_does_not_stop_the_next_expiry_timer(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 1
        old_timer = manager.timer
        with patch.object(self.s, 'push_stats', side_effect=RuntimeError('notification failed')):
            with self.assertRaises(RuntimeError):
                manager.refresh()
        self.assertTrue(old_timer.cancelled())
        self.assertIsNotNone(manager.timer)
        self.assertFalse(manager.timer.cancelled())
        self.now += 599
        manager.refresh(notify=False)
        self.assertFalse(manager.active)
        self.assertEqual(self.s.char.bonus_cp, 0)

    async def test_periodic_pulses_and_final_expiry_continue_during_checkpoint_failure(self):
        manager = self.manager()
        active = self.activate(3914)
        with patch.object(self.store, 'checkpoint_effects', side_effect=RuntimeError('SQL unavailable')):
            self.now += 650
            manager.refresh(notify=False)
            self.assertEqual(manager.bonus['attribs'][:2], [1, 1])
            self.assertIsNotNone(manager.timer)
            self.now = active.deadline
            manager.refresh(notify=False)
            self.assertFalse(manager.active)
            self.assertEqual(manager.bonus, effects.zero())
            self.assertIsNone(manager.timer)
        with patch.object(server, 'SESSIONS', {self.s}):
            server.publish_online()
        self.assertEqual(self.store.effects_for(self.s.char_id), [])

    async def test_heartbeat_only_updates_online_characters(self):
        manager = self.manager()
        self.activate(3115)
        other = self.s.char_id + 999
        before = self.store.effects_for(self.s.char_id)
        self.now += 90
        self.store.checkpoint_effects([other], self.now)
        self.assertEqual(self.store.effects_for(self.s.char_id), before)
        self.store.checkpoint_effects([self.s.char_id], self.now)
        self.assertEqual(self.store.effects_for(self.s.char_id)[0]['checkpoint_at'], self.now)

    async def test_legacy_rows_use_absolute_deadlines_and_drop_expired_buffs(self):
        manager = self.manager()
        self.store.put_effect(self.s.char_id, 'critical_probability', 3115, self.now - 200, self.now + 400)
        self.store.put_effect(self.s.char_id, 'critical_evade', 3208, self.now - 500, self.now - 1)
        manager.load()
        self.assertEqual(list(manager.active), ['critical_probability'])
        self.assertEqual(manager.active['critical_probability'].deadline - self.now, 400)
        self.assertEqual(len(self.store.effects_for(self.s.char_id)), 1)

    async def test_wire_elapsed_includes_offline_time(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 45
        manager.close()
        self.now += 15
        manager.load()
        self.s.writer.frames.clear()
        manager.dynamic(effects.FIRST + 3115)
        command, packet = decode(self.s.writer.frames[-1][:-1])
        self.assertEqual((command, packet['time']), ('e_di', 60000))

    async def test_resume_does_not_shift_absolute_interval(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 12
        manager.pause()
        before = copy.deepcopy(manager.active)
        self.now += 30
        manager.resume()
        self.assertEqual(manager.active, before)
        self.assertIsNone(manager._paused_at)
        self.assertEqual(manager.active['critical_probability'].deadline - self.now, 558)

    async def test_online_directory_heartbeat_checkpoints_only_connected_players(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 12
        with patch.object(server, 'SESSIONS', {self.s}):
            server.publish_online()
            self.assertEqual(self.store.effects_for(self.s.char_id)[0]['checkpoint_at'], self.now)
            self.s.closed = True
            self.now += 20
            server.publish_online()
        self.assertEqual(self.store.effects_for(self.s.char_id)[0]['checkpoint_at'], self.now - 20)
        self.s.closed = False

    async def test_native_forced_logout_consumes_offline_time(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 45
        self.s.close(force=True)
        self.assertFalse(manager.active)
        self.assertEqual(self.store.effects_for(self.s.char_id)[0]['checkpoint_at'], self.now)
        self.now += 15
        manager.load()
        self.assertEqual(manager.active['critical_probability'].deadline - self.now, 540)

    async def test_native_reconnect_keeps_absolute_deadline_and_drops_expired_bonus(self):
        manager = self.manager()
        active = self.activate(3115)
        self.now = active.started + 15
        for elapsed in (30, 600):
            with patch.object(self.s, 'should_linger', return_value=True):
                self.s.close()
            incoming = self.reconnect()
            self.now = active.started + elapsed
            with patch.dict(server.ONLINE.by_char, {self.s.char_id: self.s}):
                incoming.cmd_selPers(dict(num=incoming.characters[0]['slot']))
            self.assertIs(incoming.resumed, self.s)
            self.assertFalse(self.s.closed)
            self.assertIsNone(self.s.linger)
            self.assertIsNone(manager._paused_at)
            if elapsed < 600:
                self.assertEqual(manager.active['critical_probability'], active)
            else:
                self.assertFalse(manager.active)
                self.assertEqual(self.s.char.bonus_cp, 0)
                self.assertEqual(self.store.effects_for(self.s.char_id), [])

    async def test_upgrade_does_not_freeze_existing_buff_before_first_new_login(self):
        manager = self.manager()
        self.store.put_effect(self.s.char_id, 'critical_probability', 3115,
                              self.now, self.now + 600)
        self.store.db.execute('ALTER TABLE char_effects DROP COLUMN checkpoint_at')
        self.store.db.commit()
        self.now += 120
        accounts.migrate(self.store.db)
        self.now += 7 * 86400
        manager.load()
        self.assertFalse(manager.active)
        self.assertEqual(self.store.effects_for(self.s.char_id), [])

    async def test_failed_reconnect_keeps_old_socket_and_linger_until_retry(self):
        manager = self.manager()
        self.activate(3115)
        self.now += 15
        with patch.object(self.s, 'should_linger', return_value=True):
            self.s.close()
        old_writer, old_linger = self.s.writer, self.s.linger
        incoming = self.reconnect()
        try:
            with patch.dict(server.ONLINE.by_char, {self.s.char_id: self.s}), \
                    patch.object(manager, 'resume', side_effect=RuntimeError('SQL failure')):
                with self.assertRaises(RuntimeError):
                    incoming.cmd_selPers(dict(num=incoming.characters[0]['slot']))
            self.assertIs(self.s.writer, old_writer)
            self.assertIs(self.s.linger, old_linger)
            self.assertFalse(old_linger.cancelled())
            self.assertTrue(self.s.closed)
            self.assertIsNone(incoming.resumed)
        finally:
            self.s.close(force=True)


if __name__ == '__main__':
    run_cases(OnlineEffects)
