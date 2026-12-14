"""Wadi Halfa base reuses Dongola mechanics with its approved capture band."""
import asyncio
import copy
import logging
import os
import unittest
from collections import Counter
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'
logging.disable(logging.CRITICAL)

import accounts
import bosses
import combat
import holdings
import progression
import quests
import rooms
import server
import storage
import travel
import world
from testkit import run_cases

SLOT = datetime(2026, 12, 5, 20, tzinfo=bosses.ZONE).timestamp()


class HalfaClanBase(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(':memory:')
        self.addCleanup(self.store.close)
        self.enterContext(patch.object(server, 'STORE', self.store))
        self.clock = SLOT + 10
        self.enterContext(patch.object(bosses, 'clock', lambda: self.clock))
        self.base = holdings.site('base_halfa')
        self.aid, _ = self.store.register('halfa-base-head', 'local-only')
        self.cid, _ = self.store.create_character(self.aid, 'HalfaBaseHead', 0, '1')
        self.clan = self.store.clan_create(self.cid, 'Halfa base clan', 'halfa-base', '', None)
        self.store.clan_treasury_adjust(self.clan, 4_500_000, 'admin')
        self.enterContext(patch.object(server.GMAP, 'enter', Mock()))
        self.enterContext(patch.object(server.ENCOUNTERS, 'left', Mock()))
        self.enterContext(patch.object(server.CARAVANS, 'begin_visit', Mock()))

    def scene(self, loc_id=1444):
        room = rooms.Room(world.location(loc_id), rooms.IdAllocator(), world.mob_types())
        room.combat = combat.RoomCombat(room, self.store)
        return room, room.combat

    def player(self, level, room=None):
        writer = NS(write=lambda _: None, get_extra_info=lambda *_: None,
                    is_closing=lambda: False, close=lambda: None)
        sess = server.Session(writer, 'halfa-base')
        sess.char_id, sess.char = self.cid, progression.Character.load(self.store, self.cid)
        for skill in sess.char.skill:
            skill[0] = level
        sess.char.recalc()
        sess.active, sess.account = self.store.character(self.cid), {'id': self.aid}
        sess.loc, sess.room = world.location(1444) if room is None else room.loc, room
        sess.pos = sess.loc.entry_cell()
        sess.gx, sess.gy = 6041, 1764
        sess.frames = []
        sess.send = lambda cmd, **p: sess.frames.append((cmd, p))
        sess.answer = lambda text: sess.send('answer', text=text)
        sess.send_marks = Mock()
        sess.save_place = Mock()
        sess.training_resume_char = self.cid
        self.addCleanup(sess.combat.cancel_timers)
        if room is not None:
            room.players[sess] = True
        return sess

    def master(self, rc):
        return next(m for m in rc.mobs.values() if m.type_id == self.base.boss)

    def dead(self, rc, slot=SLOT):
        self.store.boss_killed(rc.boss_spot(self.master(rc)), slot)

    def snapshot(self, levels=(8, 10, 12)):
        fighters = [dict(char=self.cid if i == 0 else self.cid + i, clan=self.clan,
                         clan_name='Halfa base clan', here=True, alive=True, level=level, harm=10)
                    for i, level in enumerate(levels)]
        return dict(site=self.base.key, slot=SLOT, at=self.clock, pool=100,
                    fighters=fighters, killer=self.cid, killer_actor=self.cid,
                    killer_clan=self.clan)

    def test_only_approved_dongola_differences_are_configured(self):
        dongola = holdings.site('base_dn')
        for field in ('boss', 'flag', 'guards', 'troops', 'traders', 'rent', 'battle', 'payment',
                      'health_scale', 'guard_health_scale', 'troop_health_scale',
                      'damage_scale', 'guard_damage_scale', 'troop_damage_scale'):
            self.assertEqual(getattr(self.base, field), getattr(dongola, field), field)
        self.assertEqual((self.base.loc, self.base.rooms, self.base.rent_quest), (1444, (1444, 1445), 18212))
        self.assertEqual((self.base.min_level, self.base.max_level), (8, 12))
        self.assertEqual((self.base.level_offset, self.base.health_multiplier, self.base.damage_multiplier), (-2, .7, .7))
        self.assertEqual(dongola.max_level, 20)
        self.assertEqual((dongola.level_offset, dongola.health_multiplier, dongola.damage_multiplier), (0, 1, 1))

    def test_all_four_supply_counters_have_exactly_the_dongola_stock(self):
        import items
        import shop_bands
        self.assertEqual(shop_bands.band(1445), shop_bands.band(1443))
        for trader in self.base.traders:
            with self.subTest(trader=trader):
                self.assertEqual(items.stock_for(trader, 1445), items.stock_for(trader, 1443))
        self.assertTrue(items.stock_for(5240, 1445))
        self.assertTrue(items.stock_for(1013, 1445))
        self.assertTrue(items.stock_for(2018, 1445))

    def test_native_world_both_passages_and_same_roster_are_available(self):
        self.assertEqual(world.location_at(6041.5, 1764.5), 1444)
        self.assertEqual(world.cell_of(1444), (6041, 1764))
        self.assertIsNone(world.cell_of(1445))
        self.assertTrue(all(world.passable(x, y) for x in range(6040, 6043) for y in range(1763, 1766)))
        self.assertEqual(Counter(r['type'] for r in world.placed_in(1444)),
                         Counter({7451: 1, 4828: 3, 918: 10}))
        for source, qid, target in ((1444, 18205, 1445), (1445, 18206, 1444)):
            way = travel.plan_quest_way(world.location(source), qid, 6041, 1764)
            self.assertEqual((way.loc_id, way.gx, way.gy), (target, 6041, 1764))
            self.assertNotIn(way.pos, world.location(target).obstacles)

    def test_local_final_stats_reduce_hp_damage_once_and_preserve_other_parameters(self):
        _, old = self.scene(1442)
        _, new = self.scene()
        originals = {m.type_id: copy.deepcopy(vars(m.stats)) for m in old.mobs.values()}
        for target in new.mobs.values():
            source = originals[target.type_id]
            current = vars(target.stats)
            self.assertEqual(target.stats.level, source['level'] - 2)
            self.assertEqual(target.hp, round(source['hp_max'] * .7))
            self.assertEqual(target.sp, source['sp_max'])
            for field in ('dmg_min', 'dmg_max'):
                self.assertEqual(current[field], round(source[field] * .7))
            for field in ('armor', 'hit', 'dodge', 'ap_max', 'weapon_type_id', 'range', 'shots', 'xp_pool'):
                self.assertEqual(current.get(field), source.get(field), field)
            for mode, reference in zip(current.get('balanced_modes', ()), source.get('balanced_modes', ())):
                for field in reference:
                    expected = round(reference[field] * .7) if field in ('dmin', 'dmax', 'sdmin', 'sdmax') else reference[field]
                    self.assertEqual(mode[field], expected, field)
            target.hp = target.sp = 1
        holdings.prepare_room(new)
        self.assertTrue(all((m.hp, m.sp) == (1, 1) for m in new.mobs.values()))
        self.assertEqual({m.type_id: vars(m.stats) for m in old.mobs.values()}, originals)

    def test_capture_requires_three_living_contributors_and_finisher_in_8_to_12_band(self):
        for levels, valid in (((8, 8, 8), True), ((12, 12, 12), True), ((8, 10, 12), True),
                              ((7, 8, 12), False), ((13, 8, 12), False),
                              ((8, 7, 12), False), ((8, 13, 12), False)):
            with self.subTest(levels=levels):
                snap = self.snapshot(levels)
                self.assertEqual(holdings.winner(snap, 3, 8, max_level=12) is not None, valid)
        for change in (dict(alive=False), dict(here=False), dict(harm=0)):
            snap = self.snapshot()
            snap['fighters'][1].update(change)
            self.assertIsNone(holdings.winner(snap, 3, 8, max_level=12))

    def test_real_settlement_persists_capture_and_opens_upper_level_gate(self):
        room, rc = self.scene()
        master = self.master(rc)
        master.capture = self.snapshot()
        self.assertEqual(holdings.capture_entry_limit(self.store, 1444), 12)
        self.assertEqual(holdings.settle(rc, master), 'capture')
        self.assertEqual(self.store.holding(self.base.key)['clan_id'], self.clan)
        self.assertIsNone(holdings.capture_entry_limit(self.store, 1444))
        self.assertIsNone(holdings.capture_entry_limit(self.store, 1445))
        self.assertIsNone(master.capture)
        self.assertIsNone(holdings.settle(rc, master))

    def test_high_level_finisher_cannot_capture_even_with_three_eligible_helpers(self):
        _, rc = self.scene()
        snap = self.snapshot((13, 8, 12))
        snap['fighters'].append(dict(snap['fighters'][1], char=self.cid+3))
        self.master(rc).capture = snap
        self.assertEqual(holdings.settle(rc, self.master(rc)), 'none')
        self.assertIsNone(self.store.holding(self.base.key))

    def test_same_week_payment_one_base_reservation_and_existing_benefits(self):
        self.store.holding_capture(self.base.key, self.clan, SLOT, self.cid, self.clock,
                                   base_sites=holdings.base_keys())
        self.assertEqual(holdings.pay_rent(self.store, self.base, self.cid, self.clock), 3_000_000)
        self.assertIsNotNone(holdings.paid_base_for(self.store, 1445, self.cid, self.clock))
        self.assertTrue(self.store.base_reserved(self.clan, holdings.base_keys(), self.clock, 'base_dn'))
        self.clock = SLOT + 7 * 86400 - 300
        self.assertIsNone(holdings.paid_base_for(self.store, 1445, self.cid, self.clock))

    def test_capture_window_edges_are_moscow_time_with_finite_base_caps(self):
        for seconds, expected in ((-1, None), (0, 12), (3599, 12), (3600, None), (86400, None)):
            self.clock = SLOT + seconds
            for loc_id in (1444, 1445):
                self.assertEqual(holdings.capture_entry_limit(self.store, loc_id), expected)
            for loc_id in (118, 609, 1442, 1443):
                self.assertEqual(holdings.capture_entry_limit(self.store, loc_id),
                                 20 if expected is not None else None)

    def test_durable_death_survives_room_restart_but_next_week_closes_again(self):
        _, rc = self.scene()
        self.dead(rc)
        _, restarted = self.scene()
        self.assertIsNone(holdings.capture_entry_limit(self.store, 1444))
        self.clock = SLOT + 7 * 86400
        self.assertEqual(holdings.capture_entry_limit(self.store, 1444), 12)
        self.assertEqual(holdings.capture_entry_limit(self.store, 1445), 12)
        self.assertEqual(rc.boss_spot(self.master(rc)), restarted.boss_spot(self.master(restarted)))

    def test_actor_absence_or_ownership_does_not_replace_a_durable_death(self):
        room, rc = self.scene()
        master = self.master(rc)
        master.away, master.alive = True, False
        room.npcs.pop(master.eid, None)
        self.store.holding_set(self.base.key, self.clan, 'admin', slot=SLOT, when=self.clock)
        self.assertEqual(holdings.capture_entry_limit(self.store, 1444), 12)
        self.dead(rc)
        self.assertIsNone(holdings.capture_entry_limit(self.store, 1444))

    def test_rolled_back_death_does_not_open_capture_gate(self):
        _, rc = self.scene()
        with self.assertRaisesRegex(RuntimeError, 'rollback'):
            with storage.atomic(self.store.db):
                self.dead(rc)
                raise RuntimeError('rollback')
        self.assertEqual(holdings.capture_entry_limit(self.store, 1444), 12)

    def test_spawn_evicts_13_before_master_publication_without_waiting_for_combat(self):
        async def scenario():
            self.clock = SLOT - 1
            room, rc = self.scene()
            rc.keep_hours()
            high = self.player(13, room)
            low = self.player(12, room)
            high.combat.last_hit = combat.now()
            high.combat.aim = pending = Mock()
            original = rc.boss_arrives
            publications = []
            def arrives(mob, due):
                if mob.type_id == self.base.boss:
                    self.assertNotIn(high, room.players)
                    self.assertIn(low, room.players)
                    self.assertTrue(high.on_map)
                    publications.append(mob.eid)
                return original(mob, due)
            self.clock = SLOT
            with patch.object(rc, 'boss_arrives', arrives):
                rc.keep_hours()
            self.assertTrue(publications)
            self.assertIsNone(high.room)
            self.assertEqual((high.gx, high.gy), (6041, 1764))
            self.assertIn('gmap', [n for n, _ in high.frames])
            pending.cancel.assert_called()
            if rc.timer is not None:
                rc.timer.cancel()
        asyncio.run(scenario())

    def test_bunker_visitors_are_evicted_too_and_death_keeps_high_level_inside(self):
        room, rc = self.scene(1445)
        high = self.player(13, room)
        rc.keep_hours()
        self.assertTrue(high.on_map)
        _, courtyard = self.scene()
        self.dead(courtyard)
        newcomer = self.player(13, room)
        rc.keep_hours()
        self.assertIn(newcomer, room.players)
        self.assertFalse(newcomer.on_map)

    def test_login_and_direct_teleport_use_same_gate_before_location_is_loaded(self):
        online = NS(by_char={}, add=Mock())
        for reason in ('travel', 'quest', 'reconnect'):
            high = self.player(13)
            with patch.object(server, 'ONLINE', online), patch.object(server.PARTIES, 'online'), \
                    patch.object(server.CLANS, 'online'), patch.object(server, 'broadcast_online_count'):
                high.enter_location(reason=reason)
            self.assertTrue(high.on_map)
            self.assertNotIn('lcall', [n for n, _ in high.frames])
        high = self.player(13)
        high.loc = world.location(41)
        with patch.object(server, 'ONLINE', online), patch.object(server.PARTIES, 'online'), \
                patch.object(server.CLANS, 'online'), patch.object(server, 'broadcast_online_count'):
            high.go_to(1444)
        self.assertTrue(high.on_map)
        self.assertNotIn('lcall', [n for n, _ in high.frames])

    def test_paid_native_lift_keeps_shared_indices_and_completes_only_its_local_passage(self):
        room, rc = self.scene()
        self.dead(rc)
        self.store.holding_capture(self.base.key, self.clan, SLOT, self.cid, self.clock,
                                   base_sites=holdings.base_keys())
        self.assertEqual(holdings.pay_rent(self.store, self.base, self.cid, self.clock), 3_000_000)
        owner = self.player(12, room)
        eid, npc = next((eid, npc) for eid, npc in room.npcs.items() if npc.type_id == 5275)
        owner.pos = npc.cell
        owner.send_npc_info(eid)
        frame = next(p for name, p in reversed(owner.frames) if name.startswith('userInfo'))
        self.assertEqual(frame['give_quests'], [18203, 18205])
        self.assertFalse(owner.quest_available(quests.get(18203)))
        self.assertTrue(owner.quest_available(quests.get(18205)))
        owner.cmd_q_st(dict(mob=eid, q_idx=0))
        self.assertFalse(self.store.has_quest(self.cid, 18203))
        owner.cmd_q_st(dict(mob=eid, q_idx=1))
        row = next(r for r in self.store.quests(self.cid) if r['type'] == 18205)
        with patch.object(owner, 'enter_location'), patch.object(owner, 'hold_line', return_value=None):
            owner.cmd_q_co(dict(q_id=row['q_id'], mob=eid))
        self.assertIsNone(self.store.quest(row['q_id']))
        self.assertTrue(self.store.quest_done(self.cid, 18205))
        self.assertEqual(owner.loc.id, 1445)
        self.assertEqual(quests.given_by(5275), [18203, 18205])

    def test_retained_body_reconnect_rechecks_gate_before_lcall(self):
        for active in (True, False):
            with self.subTest(active=active):
                self.clock = SLOT + (1 if active else 3600)
                room, rc = self.scene()
                old = self.player(13, room)
                old.closed = True
                old.linger = presence = Mock()
                old.evict_replaced = Mock()
                old.schedule_residence = Mock()
                incoming = self.player(13)
                incoming.char_id, incoming.char = None, None
                incoming.cmd_login({'hash': self.store.account_by_id(self.aid)['hash']})
                self.assertTrue(incoming.logged_in)
                incoming.evict_other_account_sessions = Mock()
                online = NS(by_char={self.cid: old}, add=Mock())
                with patch.object(server, 'ONLINE', online), \
                        patch.object(server.DEVICE_GUARD, 'conflict', return_value=None), \
                        patch.object(server.PARTIES, 'online'), patch.object(server.CLANS, 'online'), \
                        patch.object(server, 'broadcast_online_count'):
                    incoming.cmd_selPers(dict(num=0))
                self.assertIs(incoming.resumed, old)
                presence.cancel.assert_called_once()
                self.assertEqual(old.on_map, active)
                self.assertEqual('lcall' in [name for name, _ in old.frames], not active)
                if active:
                    self.assertIsNone(old.room)
                    self.assertNotIn(old, room.players)

    def test_lenter_rechecks_loading_race_and_an_unselected_session_is_still_refused(self):
        high = self.player(13)
        high.cmd_lenter({})
        self.assertTrue(high.on_map)
        self.assertNotIn('lenter', [n for n, _ in high.frames])
        high.char_id, high.loc = None, None
        high.on_map = False
        high.frames.clear()
        high.cmd_lenter({})
        self.assertEqual(high.frames, [('cmdAck', dict(res=1))])


if __name__ == '__main__':
    run_cases(HalfaClanBase)
