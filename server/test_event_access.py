"""Event boundaries and durable damage attribution; run by CI, no game client."""
import os
os.environ['LAVA_BOSS_HOURS'] = '0,2,4,6,8,10,12,14,16,18,20,22'
os.environ['LAVA_WAREHOUSE_HOURS'] = '20'
os.environ['LAVA_BOSS_TZ'] = 'Europe/Moscow'
os.environ['LAVA_BOSS_STAY'] = '60'
os.environ.pop('LAVA_BOSS_CLOCK', None)
from datetime import datetime
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import accounts
import bosses
import event_access
import holdings
import world
from testkit import run_cases


def at(hour, minute=0):
    return datetime(2026, 12, 5, hour, minute, tzinfo=bosses.ZONE).timestamp()


class EventAccess(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.db.close)

    def test_native_config_and_upper_limits(self):
        event_access.check()
        for loc, limit in ((34, 4), (80, 5), (81, 7), (84, 9), (85, 10),
                           (88, 13), (89, 13), (90, 13), (92, 13)):
            self.assertEqual(event_access.configured(loc).max_level, limit)
        self.assertIsNone(event_access.configured(52))  # peaceful Maghrib training

    def test_camp_boundary_has_no_lower_entry_limit(self):
        for loc, cap in ((80, 5), (81, 7), (84, 9), (85, 10),
                        (88, 13), (89, 13), (90, 13), (92, 13)):
            for level in (0, cap - 1, cap, cap + 1, 20):
                blocked = event_access.denied(self.store, loc, level, now=at(20, 1))
                self.assertEqual(blocked is not None, level > cap)
            self.assertIsNone(event_access.denied(self.store, loc, 20, now=at(21, 1)))

    def test_abri_caps_cover_eviction_overtime_and_protected_loot(self):
        for loc, boss_id in ((88, 327), (89, 328), (90, 361), (92, 360)):
            with self.subTest(loc=loc):
                allowed = NS(char_id=1, skill_level=lambda: 13, leave_restricted_event=Mock())
                blocked = NS(char_id=2, skill_level=lambda: 14, leave_restricted_event=Mock())
                boss = NS(type_id=boss_id, away=False, alive=True, target=object(), aim=None)
                room = NS(loc=NS(id=loc), key=loc, players=[allowed, blocked])
                room.combat = NS(room=room, store=self.store, mobs={1: boss})
                with patch.object(bosses, 'clock', return_value=at(20, 1)):
                    event_access.evict(room.combat)
                allowed.leave_restricted_event.assert_not_called()
                blocked.leave_restricted_event.assert_called_once_with(event_access.configured(loc))
                self.assertIsNotNone(event_access.denied(self.store, loc, 14, room=room, now=at(21, 1)))
                boss.alive = False
                with patch.object(bosses, 'clock', return_value=at(21, 1)):
                    event_access.protect_rewards(room.combat, boss, 60)
                self.assertIsNone(event_access.denied(self.store, loc, 13, now=at(21, 1)))
                self.assertIsNotNone(event_access.denied(self.store, loc, 14, now=at(21, 2) - 1))
                self.assertIsNone(event_access.denied(self.store, loc, 14, now=at(21, 2)))

    def test_eligible_ai_candidates_do_not_query_clock_or_storage(self):
        with patch.object(event_access, 'active', side_effect=AssertionError('unnecessary policy read')):
            self.assertIsNone(event_access.denied(self.store, 80, 5))
            self.assertIsNone(event_access.denied(self.store, 111, 12, now=at(20, 5)))
            self.assertIsNone(event_access.denied(self.store, 128, 20, now=at(20, 5)))

    def test_warehouse_entry_and_reward_windows_are_separate_from_capture_minimum(self):
        for loc, minimum, cap, reward_end in ((111, 8, 12, 19.25), (113, 13, None, 19.25)):
            site = holdings.site_at(loc)
            self.assertEqual((site.min_level, site.max_level), (minimum, cap))
            self.assertIsNone(event_access.denied(self.store, loc, minimum - 1, now=at(20, 5)))
            self.assertEqual(event_access.denied(self.store, loc, 20, now=at(19, 5)) is not None,
                             loc == 111)
            self.assertEqual(event_access.denied(self.store, loc, 20, now=at(19, 20)) is None,
                             reward_end < 20)
        self.assertIsNone(event_access.denied(self.store, 128, 20, now=at(20, 5)))
        self.assertEqual(holdings.site_at(128).min_level, 17)
        self.assertIsNone(event_access.denied(self.store, 128, 0, now=at(20, 5)))
        self.assertIsNone(holdings.site_at(128).max_level)
        self.assertIsNone(event_access.denied(self.store, 128, 21, now=at(20, 5)))

    def test_open_event_rooms_keep_battle_protection_without_level_eviction(self):
        for loc in (91, 93, 98, 99, 132, 133, 168, 263, 274,
                    112, 113, 114, 128, 118, 609, 1442, 1443):
            with self.subTest(loc=loc), patch.object(bosses, 'clock', return_value=at(20, 5)):
                policy = event_access.active(self.store, loc)
                self.assertIsNotNone(policy)
                self.assertIsNone(policy.max_level)
                self.assertIsNone(event_access.denied(self.store, loc, 20))
                visitor = NS(char_id=1, skill_level=lambda: 20, leave_restricted_event=Mock())
                room = NS(loc=world.location(loc), players=[visitor])
                event_access.evict(NS(room=room, store=self.store))
                visitor.leave_restricted_event.assert_not_called()

    def test_only_halfa_has_a_capture_ceiling(self):
        for loc in (109, 110, 111, 1444, 1445):
            self.assertEqual(event_access.configured(loc).max_level, 12)
        for loc in (112, 113, 114, 128, 118, 1442):
            self.assertIsNone(holdings.site_at(loc).max_level)

    def test_loot_deadline_survives_room_recreation_and_does_not_spread_to_other_rooms(self):
        self.store.protect_event_rewards(80, at(21, 15))
        self.assertIsNotNone(event_access.denied(self.store, 80, 6, now=at(21, 10)))
        self.assertIsNone(event_access.denied(self.store, 82, 6, now=at(21, 10)))
        self.assertIsNone(event_access.denied(self.store, 80, 6, now=at(21, 16)))
        private = NS(loc=world.location(80), key=(80, 1, 2))
        self.assertIsNone(event_access.denied(self.store, 80, 6, room=private, now=at(20, 5)))

    def test_halfa_distribution_admits_only_current_owner_at_every_level(self):
        for loc in (109, 110, 111):
            site = holdings.site_at(loc)
            # Rights/tenure are deliberately not entry requirements: they
            # are rechecked atomically by the separate reward transaction.
            with patch.object(holdings, 'holder', return_value={'clan_id': 10}), \
                    patch.object(self.store, 'clan_member', return_value={'clan_id': 10}):
                for level in (0, 7, 12, 16, 17, 20):
                    self.assertIsNone(event_access.denied(self.store, loc, level,
                                                          char_id=1, now=at(19, 5)))
                foreign = NS(char_id=2, skill_level=lambda: 1, leave_restricted_event=Mock())
                owner = NS(char_id=1, skill_level=lambda: 20, leave_restricted_event=Mock())
                room = NS(loc=world.location(loc), key=loc, players=[owner, foreign])
                with patch.object(self.store, 'clan_member', side_effect=lambda c:
                                  {'clan_id': 10 if c == 1 else 20}), \
                        patch.object(bosses, 'clock', return_value=at(19, 5)):
                    event_access.evict(NS(room=room, store=self.store))
                owner.leave_restricted_event.assert_not_called()
                self.assertTrue(foreign.leave_restricted_event.call_args.args[0].owner_only)
            for membership in (None, {'clan_id': 20}):
                with patch.object(holdings, 'holder', return_value={'clan_id': 10}), \
                        patch.object(self.store, 'clan_member', return_value=membership):
                    policy = event_access.denied(self.store, loc, 1, char_id=1, now=at(19, 5))
                    self.assertTrue(policy.owner_only)
            with patch.object(holdings, 'holder', return_value=None):
                self.assertIsNotNone(event_access.denied(self.store, loc, 17,
                                                         char_id=1, now=at(19, 5)))

    def test_dongola_distribution_is_public_and_does_not_evict_visitors(self):
        for loc in (112, 113, 114):
            visitor = NS(char_id=1, skill_level=lambda: 20, leave_restricted_event=Mock())
            room = NS(loc=world.location(loc), key=loc, players=[visitor])
            with patch.object(holdings, 'holder', side_effect=AssertionError('no entry ownership check')):
                for moment in (at(19), at(19, 5), at(19, 14) + 59.999):
                    for level in (1, 13, 16, 20):
                        self.assertIsNone(event_access.denied(self.store, loc, level,
                                                             char_id=1, room=room, now=moment))
                    with patch.object(bosses, 'clock', return_value=moment):
                        event_access.evict(NS(room=room, store=self.store))
            visitor.leave_restricted_event.assert_not_called()

    def test_abu_distribution_is_public_without_level_or_membership_gate(self):
        for moment in (at(19), at(19, 5), at(19, 14) + 59.999):
            # A stale overtime battle/reward deadline must not restore the gate.
            boss = NS(type_id=7454, away=False, alive=True, target=object(), aim=None)
            room = NS(loc=world.location(128), key=128, combat=NS(mobs={1:boss}))
            self.store.protect_event_rewards(128, moment + 900)
            with patch.object(holdings, 'holder', side_effect=AssertionError('no entry ownership check')):
                for level in (0, 7, 17, 20, 21):
                    self.assertIsNone(event_access.denied(self.store, 128, level,
                                                         char_id=1, room=room, now=moment))
                self.assertIsNone(event_access.active(self.store, 128, room=room, now=moment))
                visitor = NS(char_id=1, skill_level=lambda:21, leave_restricted_event=Mock())
                room.players = [visitor]
                with patch.object(bosses, 'clock', return_value=moment):
                    event_access.evict(NS(room=room, store=self.store))
                visitor.leave_restricted_event.assert_not_called()

    def test_abu_distribution_allows_interception_but_battle_still_protects(self):
        with patch.object(world, 'location_at', return_value=128):
            for moment in (at(18, 59), at(19), at(19, 14) + 59.999, at(19, 15)):
                with patch.object(bosses, 'clock', return_value=moment):
                    self.assertFalse(event_access.interception_blocked(self.store, 1, 2, NS(rooms={})))
            with patch.object(bosses, 'clock', return_value=at(20, 5)):
                self.assertTrue(event_access.interception_blocked(self.store, 1, 2, NS(rooms={})))
                self.assertIsNone(event_access.denied(self.store, 128, 21))
        for loc in (111, 113):
            with patch.object(world, 'location_at', return_value=loc), \
                 patch.object(bosses, 'clock', return_value=at(19, 5)):
                self.assertTrue(event_access.interception_blocked(self.store, 1, 2, NS(rooms={})))

    def test_overtime_combat_remains_protected(self):
        boss = NS(type_id=269, away=False, alive=True, target=object(), aim=None)
        room = NS(loc=world.location(80), key=80, combat=NS(mobs={1: boss}))
        self.assertIsNotNone(event_access.denied(self.store, 80, 6, room=room, now=at(21, 5)))
        boss.target = None
        self.assertIsNone(event_access.denied(self.store, 80, 6, room=room, now=at(21, 5)))

    def test_interception_is_blocked_for_the_cell_not_the_players_level(self):
        with patch.object(world, 'location_at', return_value=80), patch.object(bosses, 'clock', return_value=at(20, 5)):
            self.assertTrue(event_access.interception_blocked(self.store, 123.8, 456.2, NS(rooms={})))
        with patch.object(world, 'location_at', return_value=52):
            self.assertFalse(event_access.interception_blocked(self.store, 123.8, 456.2, NS(rooms={})))

    def test_damage_is_bound_to_hit_time_clan_and_level_and_survives_departure(self):
        rc = NS(store=self.store, room=NS(loc=world.location(111)))
        mob = NS(type_id=7448, slot=at(20), hp_max=1000, sp_max=500, hp=900, sp=300)
        player = NS(rc=rc, sess=NS(char_id=1), dead=False, level=8)
        with patch.object(self.store, 'clan_member', return_value={'clan_id': 10, 'clan_name': 'A'}):
            holdings.record_contribution(player, mob, 100)
            player.sess.char_id = 2
            holdings.record_contribution(player, mob, 150)
            player.sess.char_id, player.level = 3, 13
            holdings.record_contribution(player, mob, 200)  # real harm, not eligible capture credit
        with patch.object(self.store, 'clan_member', return_value={'clan_id': 20, 'clan_name': 'B'}):
            player.sess.char_id, player.level = 1, 8
            holdings.record_contribution(player, mob, 300)
        player.dead, player.rc = True, None
        snap = dict(pool=1500, contributions=list(mob.capture_contributions.values()))
        self.assertEqual(holdings.warehouse_winner(snap, 2), (10, 'A', 250, 2))
        restored = NS(type_id=7448, hp_max=1000, sp_max=500)
        rc.push_vitals, rc.kill = Mock(), Mock()
        holdings.restore_battle(rc, restored, at(20))
        self.assertEqual((restored.hp, restored.sp, restored.capture_total), (900, 300, 750))
        self.assertEqual(restored.capture_contributions, mob.capture_contributions)
        holdings.restore_battle(rc, restored, at(20) + 86400)
        self.assertEqual(restored.capture_contributions, {})

    def test_private_copy_cannot_record_a_real_warehouse_capture(self):
        rc = NS(store=self.store, room=NS(loc=world.location(111), key=(111, 99)))
        mob = NS(type_id=7448, slot=at(20))
        player = NS(rc=rc, sess=NS(char_id=1), dead=False, level=8)
        holdings.record_contribution(player, mob, 100)
        self.assertIsNone(self.store.holding_battle('wh_sever'))
        self.assertIsNone(holdings.snapshot(rc, mob, player))

    def test_failed_membership_read_does_not_consume_capture_pool(self):
        rc = NS(store=self.store, room=NS(loc=world.location(111)))
        mob = NS(type_id=7448, slot=at(20), hp_max=1000, sp_max=500, hp=900, sp=300,
                 capture_total=200, capture_sequence=0, capture_contributions={})
        player = NS(rc=rc, sess=NS(char_id=1), dead=False, level=8)
        with patch.object(self.store, 'clan_member', side_effect=RuntimeError('membership unavailable')):
            with self.assertRaisesRegex(RuntimeError, 'membership unavailable'):
                holdings.record_contribution(player, mob, 100)
        self.assertEqual((mob.capture_total, mob.capture_sequence, mob.capture_contributions), (200, 0, {}))
        self.assertIsNone(self.store.holding_battle('wh_sever'))

    def test_failed_battle_read_can_retry_without_losing_saved_damage(self):
        contribution = dict(char=1, clan=10, clan_name='A', harm=300, order=1)
        state = dict(hp=900, sp=300, total=300, sequence=1,
                     contributions={'1:10': contribution})
        self.store.save_holding_battle('wh_sever', at(20), state)
        saved = self.store.holding_battle('wh_sever')
        rc = NS(store=self.store, room=NS(loc=world.location(111)),
                push_vitals=Mock(), kill=Mock())
        mob = NS(type_id=7448, hp_max=1000, sp_max=500, hp=1000, sp=500)
        with patch.object(self.store, 'holding_battle',
                          side_effect=[RuntimeError('checkpoint read failed'), saved]):
            with self.assertRaisesRegex(RuntimeError, 'checkpoint read failed'):
                holdings.restore_battle(rc, mob, at(20))
            self.assertIsNone(getattr(mob, '_capture_cycle', None))
            holdings.restore_battle(rc, mob, at(20))
        holdings.restore_battle(rc, mob, at(20))
        self.assertEqual((mob.hp, mob.sp, mob.capture_total), (900, 300, 300))
        self.assertEqual(mob.capture_contributions, state['contributions'])
        self.assertEqual(mob.capture_harm, {1: 300})
        rc.push_vitals.assert_called_once_with(mob)
        rc.kill.assert_not_called()

    def test_equal_totals_use_earlier_total_and_require_two_distinct_characters(self):
        rows = [dict(char=c, clan=k, clan_name=str(k), harm=h, order=n)
                for c, k, h, n in ((1, 10, 100, 1), (2, 10, 100, 2),
                                   (3, 20, 100, 3), (4, 20, 100, 4), (5, 30, 1000, 5))]
        self.assertEqual(holdings.warehouse_winner(dict(pool=2000, contributions=rows), 2), (10, '10', 200, 1))


if __name__ == '__main__':
    run_cases(EventAccess)
