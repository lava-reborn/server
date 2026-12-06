"""Native lab recipes: scarce daily factory pouches and wear-preserving A0 exchanges."""
import asyncio
import logging
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime
from types import SimpleNamespace as NS
from unittest.mock import patch

os.environ.pop("LAVA_DB_URL", None)
os.environ["LAVA_DB"] = ":memory:"
logging.disable(logging.CRITICAL)

import accounts
import auction
import barter
import bosses
import combat
import events
import gold_trade
import holdings
import inventory
import items
import mail
import names
import progression
import protocol
import quests
import rooms
import server
import storage
from testkit import run_cases


class Laborant(unittest.TestCase):
    def setUp(self):
        self.store = accounts.Store(":memory:")
        self.addCleanup(self.store.close)
        self.enterContext(patch.object(server, "STORE", self.store))
        # Start after the daily capture, so results do not depend on CI wall time.
        self.now = int(datetime(2026, 11, 26, 20, 5, tzinfo=bosses.ZONE).timestamp())
        self.enterContext(patch.object(time, "time", lambda: self.now))
        self.enterContext(patch.object(bosses, "clock", lambda: self.now))
        account, _ = self.store.register("lab-test", "local-password")
        self.cid, _ = self.store.create_character(account, "LabOwner", 0, "1")
        self.other, _ = self.store.create_character(account, "LabOther", 0, "1")
        self.clan = self.store.clan_create(self.cid, "Lab clan", "lab-clan", "", None)
        self.store.clan_member_add(self.other, self.clan, 0, "", self.cid)
        self.store.holding_capture("wh_ah_center", self.clan, self.now, self.cid, self.now)
        self.room = rooms.Room(server.world.location(128), rooms.IdAllocator(),
                               server.world.mob_types())
        self.rc = combat.room_combat(self.room, self.store)
        events.keep(self.rc)
        self.s = self.native(self.cid)

    def native(self, cid):
        s = server.Session(NS(write=lambda data: None, get_extra_info=lambda *_: None), "lab-test")
        s.char_id, s.char = cid, progression.Character.load(self.store, cid)
        for skill in s.char.skill:
            skill[0] = 20
        s.char.recalc()
        s.char.save(self.store)
        s.active = self.store.character(cid)
        s.account = {'id': s.active['account_id']}
        s.loc, s.room = self.room.loc, self.room
        s.pos = next(c for c, t in s.loc.spawns if t == quests.LABORANT_NPC)
        s.frames = []
        s.send = lambda command, **p: s.frames.append((command, p))
        s.answer = lambda text: s.send("answer", text=text)
        self.room.players[s] = None
        self.addCleanup(self.room.players.pop, s, None)
        self.addCleanup(s.combat.cancel_timers)
        return s

    def lab(self):
        return next(e for e, n in self.room.npcs.items() if n.type_id == quests.LABORANT_NPC)

    def ready(self, kind=18306, sess=None):
        s = sess or self.s
        q = quests.get(kind)
        for obj, count in q.wants():
            s.inv.give_pieces(obj, count)
        return self.take(kind, s)

    def take(self, kind, sess=None):
        s = sess or self.s
        s.frames.clear()
        s.handle("q_st", dict(mob=self.lab(), q_idx=quests.given_by(1407).index(kind)))
        rows = [p["q_id"] for n, p in s.frames if n.startswith("q_di_")]
        self.assertTrue(rows, s.frames)
        s.frames.clear()
        return rows[0]

    def visit(self, loc_id, trader):
        s = self.s
        s.room.players.pop(s, None)
        s.inv.close()
        s.room = self.room if loc_id == 128 else rooms.Room(
            server.world.location(loc_id), rooms.IdAllocator(), server.world.mob_types())
        s.loc = s.room.loc
        s.room.players[s] = None
        npc_id, npc = next((e, n) for e, n in s.room.npcs.items() if n.type_id == trader)
        s.pos = npc.cell
        s.frames.clear()
        s.inv.open_trade(dict(target=npc_id))
        self.assertEqual([p["res"] for n, p in s.frames if n == "cmdAck"], [0])

    def buy(self, type_id, gold):
        s = self.s
        stock = items.stock_for(s.inv.trade.trader_type, s.inv.trade.loc_id)
        s.frames.clear()
        s.inv.buy(dict(obj=format(stock.index(type_id), "x"), param=1),
                  inventory.UPD_BUY_GOLD if gold else inventory.UPD_BUY)
        self.assertEqual([p["res"] for n, p in s.frames if n == "cmdAck"], [0])

    def buy_research_kit(self):
        s = self.s
        before = self.store.money(self.cid)
        s.room.players.pop(s, None)
        s.inv.close()
        s.room = rooms.Room(server.world.location(60), rooms.IdAllocator(), server.MOB_TYPES)
        s.loc = s.room.loc
        s.room.players[s] = None
        mob, npc = next((e, n) for e, n in s.room.npcs.items() if n.type_id == 6522)
        self.assertEqual(npc.root, server.world.COMMONER)
        s.pos = npc.cell
        s.frames.clear()
        s.handle('q_st', dict(mob=mob, q_idx=quests.given_by(6522).index(18445)))
        self.assertEqual([p['res'] for n, p in s.frames if n == 'cmdAck'], [0])
        qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == 18445)
        self.assertEqual(self.finish(qid, mob=mob), [0])
        self.assertEqual(self.store.money(self.cid), (before[0] - 250000, before[1]))

    def finish(self, qid, sess=None, mob=None):
        s = sess or self.s
        s.frames.clear()
        s.handle("q_co", dict(q_id=qid, mob=self.lab() if mob is None else mob, obj_idx=0))
        return [p["res"] for n, p in s.frames if n == "cmdAck"]

    def advance_day(self, *, recapture=True):
        self.now = quests.laborant_cycle(self.now) + 86400
        holdings.reset_warehouses(self.store)
        if recapture:
            # Independent recipe scenarios need ownership in each new cycle.
            # Do not alter the lab's daily claim or the warehouse reward ledger.
            site = holdings.site('wh_ah_center')
            if holdings.holder(self.store, site) is None:
                slot = holdings.warehouse_reset_at(self.now)
                self.assertEqual(self.store.holding_capture(
                    site.key, self.clan, slot, self.cid, slot + 1), (None, 'ok'))
        events.keep(self.rc)

    def test_laborant_appears_only_after_capture_and_leaves_if_ownership_is_cleared(self):
        old_lab = self.lab()
        self.store.holding_clear('wh_ah_center', 'admin')
        self.s.frames.clear()
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
        self.assertIn(('lch', dict(lostUser=old_lab)), self.s.frames)
        self.assertFalse(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))
        rebuilt = rooms.Room(self.room.loc, rooms.IdAllocator(), server.world.mob_types())
        rebuilt_rc = combat.room_combat(rebuilt, self.store)
        events.keep(rebuilt_rc)
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in rebuilt.npcs.values()))
        self.store.holding_capture('wh_ah_center', self.clan, self.now + 1, self.cid, self.now + 1)
        self.s.frames.clear()
        events.keep(self.rc)
        current = self.lab()
        self.assertNotEqual(current, old_lab)
        self.assertTrue(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))
        self.assertTrue(any(n == 'lch' and p.get('newUser') == current for n, p in self.s.frames))
        self.assertTrue(any(n.startswith('userInfo') and p.get('id') == current for n, p in self.s.frames))

    def test_clearing_warehouse_without_qualified_capture_does_not_spawn_laborant(self):
        self.store.holding_clear('wh_ah_center', 'admin')
        fresh = rooms.Room(self.room.loc, rooms.IdAllocator(), server.world.mob_types())
        rc = combat.room_combat(fresh, self.store)
        self.s.room, self.s.loc = fresh, fresh.loc
        fresh.players[self.s] = None
        rc.keep_hours()
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in fresh.npcs.values()))
        boss = next(m for m in rc.mobs.values() if m.type_id == 7454)
        boss.capture_harm = {self.cid: 1}  # one fighter cannot capture this warehouse
        async def kill_and_fade():
            rc.kill(boss, self.s.combat)
            rc.corpse_gone(boss, [self.s])
            events.keep(rc)
        asyncio.run(kill_and_fade())
        self.assertIsNone(holdings.holder(self.store, holdings.site('wh_ah_center')))
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in fresh.npcs.values()))
        self.assertFalse(self.s.quest_available(quests.get(18306)))

    def test_restart_preserves_capture_claim_and_need_to_recapture_after_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'lab-capture.sqlite')
            store = accounts.Store(path)
            account, _ = store.register('persist-lab', 'test-only')
            cid, _ = store.create_character(account, 'PersistLab', 0, '1')
            clan = store.clan_create(cid, 'Persist lab', 'persist-lab', '', None)
            store.holding_capture('wh_ah_center', clan, self.now, cid, self.now)
            store.close()
            def reopen_visible():
                current = accounts.Store(path)
                self.addCleanup(current.close)
                room = rooms.Room(self.room.loc, rooms.IdAllocator(), server.world.mob_types())
                events.keep(combat.room_combat(room, current))
                visible = any(n.type_id == quests.LABORANT_NPC for n in room.npcs.values())
                return current, visible
            current, visible = reopen_visible()
            self.assertTrue(visible)
            self.assertTrue(current.boss_claim(quests.LABORANT_SPOT, quests.laborant_cycle()))
            current.close()
            current, visible = reopen_visible()
            self.assertFalse(visible)
            current.close()
            self.now = quests.laborant_cycle() + 86400
            current, visible = reopen_visible()
            self.assertFalse(visible)
            self.assertIsNotNone(current.holding('wh_ah_center'))
            self.assertIsNone(holdings.holder(current, holdings.site('wh_ah_center')))
            current.holding_capture('wh_ah_center', clan, self.now, cid, self.now + 1)
            current.close()
            current, visible = reopen_visible()
            self.assertTrue(visible)
            current.close()

    def test_laborant_arrival_reaches_other_players_after_a_spectator_disconnects(self):
        for failed_phase in ('placement', 'details'):
            with self.subTest(phase=failed_phase):
                fresh = rooms.Room(self.room.loc, rooms.IdAllocator(), server.world.mob_types())
                rc = combat.room_combat(fresh, self.store)
                self.s.room, self.s.loc = fresh, fresh.loc
                self.s.frames.clear()
                stale = self.native(self.other)
                stale.room, stale.loc = fresh, fresh.loc
                stale.writer = NS(close=lambda: None)
                fresh.players.update({stale: None, self.s: None})
                def broken(*_args, **_kwargs):
                    raise BrokenPipeError('spectator disconnected')
                if failed_phase == 'placement':
                    stale.send = broken
                else:
                    stale.send_npc_info = broken
                events.keep(rc)
                lab = next(e for e, n in fresh.npcs.items() if n.type_id == quests.LABORANT_NPC)
                self.assertIn(('lch', dict(newUser=lab, pos=fresh.npcs[lab].cell,
                                          rtype=fresh.npcs[lab].root)), self.s.frames)
                self.assertTrue(any(n.startswith('userInfo') and p.get('id') == lab
                                    for n, p in self.s.frames))
                self.s.frames.clear()
                events.keep(rc)
                self.assertFalse(any(n == 'lch' and p.get('newUser') == lab
                                     for n, p in self.s.frames))

    def test_laborant_offer_refresh_reaches_other_players_after_details_disconnect(self):
        stale = self.native(self.other)
        stale.writer = NS(close=lambda: None)
        self.room.players.clear()
        self.room.players.update({stale: None, self.s: None})
        previous = self.lab()
        def broken(*_args, **_kwargs):
            raise ConnectionResetError('spectator disconnected during NPC info')
        stale.send_npc_info = broken
        self.s.frames.clear()
        events.touch(quests.LABORANT_NPC)
        events.keep(self.rc)
        lab = self.lab()
        self.assertNotEqual(lab, previous)
        self.assertIn(('lch', dict(lostUser=previous)), self.s.frames)
        self.assertTrue(any(n == 'lch' and p.get('newUser') == lab for n, p in self.s.frames))
        self.assertTrue(any(n.startswith('userInfo') and p.get('id') == lab
                            for n, p in self.s.frames))

    def test_native_warehouse_kill_settles_despite_disconnected_corpse_or_flag_viewer(self):
        for failed_phase in ('corpse', 'flag'):
            with self.subTest(phase=failed_phase):
                self.store.holding_clear('wh_ah_center', 'admin')
                # Each notification-failure phase starts a separate native kill.
                source = next(m for m in self.rc.mobs.values() if m.type_id == 7454)
                with storage.atomic(self.store.db):
                    self.store.db.execute('DELETE FROM boss_kills WHERE spot=?',
                                          (self.rc.boss_spot(source),))
                    self.store.db.execute('DELETE FROM holding_battles WHERE site=?',
                                          ('wh_ah_center',))
                fresh = rooms.Room(self.room.loc, rooms.IdAllocator(), server.world.mob_types())
                rc = combat.room_combat(fresh, self.store)
                self.s.room, self.s.loc = fresh, fresh.loc
                stale = self.native(self.other)
                stale.room, stale.loc = fresh, fresh.loc
                stale.writer = NS(write=lambda _data: None, close=lambda: None)
                fresh.players.update({stale: None, self.s: None})
                rc.keep_hours()
                boss = next(m for m in rc.mobs.values() if m.type_id == 7454)
                self.assertTrue(boss.alive)
                boss.capture_harm = {self.cid: 1, self.other: 1}
                boss.capture_contributions = {
                    str(cid): dict(char=cid, clan=self.clan, clan_name='Lab clan', harm=1, order=i)
                    for i, cid in enumerate((self.cid, self.other), 1)}
                boss.hp = boss.sp = 0
                async def kill_and_fade():
                    def broken(*_args, **_kwargs):
                        raise BrokenPipeError('spectator disconnected after kill')
                    if failed_phase == 'flag':
                        stale.send_npc_info = broken
                    rc.kill(boss, self.s.combat)
                    # The owner and death checkpoint now commit at the kill,
                    # before either notification path or the corpse timer.
                    self.assertIsNone(boss.capture)
                    self.assertEqual(self.store.holding('wh_ah_center')['clan_id'], self.clan)
                    if failed_phase == 'corpse':
                        stale.send = broken
                    rc.corpse_gone(boss, [stale, self.s])
                    events.keep(rc)
                self.s.frames.clear()
                asyncio.run(kill_and_fade())
                self.assertEqual(self.store.holding('wh_ah_center')['clan_id'], self.clan)
                self.assertIsNone(boss.capture)
                self.assertTrue(boss.away)
                self.assertEqual(self.store.boss_kills([rc.boss_spot(boss)]),
                                 {rc.boss_spot(boss): boss.slot})
                self.assertTrue(self.store.holding_battle('wh_ah_center')[1]['settled'])
                self.assertTrue(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))
                flag = next(e for e, n in fresh.npcs.items() if n.type_id == 1011)
                self.assertTrue(any(n == 'userInfo_Trader' and p.get('id') == flag
                                    for n, p in self.s.frames))
                lab = next(e for e, n in fresh.npcs.items() if n.type_id == quests.LABORANT_NPC)
                self.assertTrue(any(n == 'lch' and p.get('newUser') == lab for n, p in self.s.frames))
                # The persistent boss kill prevents replay after rebuilding the room.
                restored = rooms.Room(fresh.loc, rooms.IdAllocator(), server.world.mob_types())
                restored_rc = combat.room_combat(restored, self.store)
                self.assertFalse(next(m for m in restored_rc.mobs.values() if m.type_id == 7454).alive)

    def test_personal_part_and_cached_offer_do_not_reset_at_UTC_midnight(self):
        qid = self.ready(quests.LABORANT_DETAIL)
        self.assertEqual(self.finish(qid), [0])
        cycle = quests.laborant_cycle()
        self.now = self.s.day_start() + 86400
        self.assertEqual(quests.laborant_cycle(), cycle)
        events.keep(self.rc)
        detail = quests.get(quests.LABORANT_DETAIL)
        self.assertFalse(self.s.quest_available(detail))
        self.assertFalse(self.s.quest_available(detail, self.s.quest_status_state(detail.type)))
        self.assertEqual(self.s.inv.bag_pieces(), {quests.LABORANT_PART: 1})
        self.advance_day()
        self.assertTrue(self.s.quest_available(detail, self.s.quest_status_state(detail.type)))
        self.assertEqual(self.finish(self.ready(detail.type)), [0])
        self.assertEqual(self.s.inv.bag_pieces(), {quests.LABORANT_PART: 2})

    def test_evening_reset_opens_next_experiment_on_the_same_UTC_day(self):
        self.now = quests.laborant_cycle() + 86400 - 10
        utc_day = self.s.day_start()
        self.assertEqual(self.finish(self.ready()), [0])
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
        self.now += 9
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
        self.advance_day()
        self.assertEqual(self.s.day_start(), utc_day)
        self.assertEqual(self.finish(self.ready(18307)), [0])
        self.assertFalse(quests.laborant_available(self.store, quests.laborant_cycle()))

    def test_handin_crossing_warehouse_boundary_keeps_inputs_and_claim(self):
        self.now = quests.laborant_cycle() + 86400 - 1
        qid = self.ready()
        before = self.s.inv.rows()
        original = quests.laborant_wear
        def cross_boundary(quest, inv):
            wear = original(quest, inv)
            self.now += 1
            return wear
        with patch.object(quests, 'laborant_wear', cross_boundary):
            self.assertEqual(self.finish(qid), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.rows(), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})

    def test_legacy_shared_claim_migration_keeps_paid_cycle_items_and_history(self):
        migration = 'laborant-warehouse-cycle-2026-12-02'
        with tempfile.TemporaryDirectory() as tmp:
            for label, completed, legacy, expected in (
                    ('known_after_twenty', self.now, self.s.day_start(), float(self.now)),
                    ('unknown_recent', None, self.s.day_start(), float(self.now)),
                    ('unknown_old', None, self.s.day_start() - 3 * 86400,
                     float(self.s.day_start() - 2 * 86400 - 1))):
                with self.subTest(case=label):
                    path = os.path.join(tmp, label + '.sqlite')
                    old = accounts.Store(path)
                    aid, _ = old.register('legacy-lab', 'test-only')
                    cid, _ = old.create_character(aid, 'LegacyLab', 0, '1')
                    clan = old.clan_create(cid, 'Legacy lab', 'legacy-lab', '', None)
                    old.holding_capture('wh_ah_center', clan, self.now, cid, self.now)
                    if completed is not None:
                        old.db.execute('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)',
                                       (cid, 18306, completed))
                    old.boss_killed(quests.LABORANT_SPOT, legacy)
                    old.boss_killed('unrelated:warehouse', legacy)
                    old.create_item(cid, quests.LABORANT_PART, items.root_of(quests.LABORANT_PART), count=3)
                    before_items = old.items_of(cid)
                    before_history = [tuple(r) for r in old.db.execute('SELECT * FROM char_quests_done')]
                    old.db.execute('DELETE FROM migrations WHERE name=?', (migration,))
                    old.db.commit()
                    old.close()
                    for restart in range(2):
                        restored = accounts.Store(path)
                        try:
                            self.assertEqual(restored.boss_kills([quests.LABORANT_SPOT]),
                                             {quests.LABORANT_SPOT: expected})
                            self.assertEqual(restored.boss_kills(['unrelated:warehouse']),
                                             {'unrelated:warehouse': float(legacy)})
                            self.assertEqual(restored.items_of(cid), before_items)
                            self.assertEqual([tuple(r) for r in restored.db.execute(
                                'SELECT * FROM char_quests_done')], before_history)
                            self.assertTrue(accounts.ran(restored.db, migration))
                            self.assertEqual(quests.laborant_available(restored, quests.laborant_cycle()),
                                             label == 'unknown_old')
                            next_cycle = quests.laborant_cycle() + 86400
                            self.assertFalse(quests.laborant_available(restored, next_cycle, now=next_cycle))
                        finally:
                            restored.close()

    def test_local_lab_retry_resets_only_own_current_detail_and_shared_craft(self):
        self.enterContext(patch.object(server, 'CHEATS', True))
        day = quests.laborant_cycle()
        records = [(self.cid, quests.LABORANT_DETAIL, day - 1),
                   (self.cid, quests.LABORANT_DETAIL, day),
                   (self.cid, quests.LABORANT_DETAIL, day + 86400),
                   (self.other, quests.LABORANT_DETAIL, day), (self.cid, 18306, day)]
        self.store.db.executemany('INSERT INTO char_quests_done (char_id,type,done_at) VALUES (?,?,?)', records)
        self.store.boss_killed(quests.LABORANT_SPOT, day)
        self.store.boss_killed('unrelated:boss', day)
        self.store.db.commit()
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))
        before = (self.store.items_of(self.cid), dict(self.store.holding('wh_ah_center')), bosses._OFFSET)
        self.assertIn('Лаборант возвращён', self.s.admin_laborant_respawn())
        self.assertTrue(any(n.type_id == 1407 for n in self.room.npcs.values()))
        remaining = [tuple(row) for row in self.store.db.execute(
            'SELECT char_id,type,done_at FROM char_quests_done ORDER BY char_id,type,done_at')]
        self.assertEqual(sorted(remaining), sorted(records[:1] + records[2:]))
        self.assertEqual(self.store.boss_kills(['unrelated:boss']), {'unrelated:boss': day})
        self.assertEqual(before, (self.store.items_of(self.cid), dict(self.store.holding('wh_ah_center')), bosses._OFFSET))

    def test_local_lab_retry_still_enforces_owner_and_one_global_craft(self):
        self.enterContext(patch.object(server, 'CHEATS', True))
        self.assertEqual(self.finish(self.ready()), [0])
        self.assertIn('Лаборант возвращён', self.s.admin_laborant_respawn())
        self.assertEqual(self.finish(self.ready(18307)), [0])
        self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))
        # The ordinary reset must also restore a lab in a newly entered room.
        self.advance_day()
        fresh = rooms.Room(self.room.loc, rooms.IdAllocator(), server.world.mob_types())
        events.keep(combat.room_combat(fresh, self.store))
        self.assertTrue(any(n.type_id == 1407 for n in fresh.npcs.values()))
        self.assertTrue(self.s.quest_available(quests.get(18306)))

    def test_local_commands_are_disabled_without_cheats_and_require_local_room(self):
        with patch.object(server, 'CHEATS', False):
            self.assertIn('только в локальном', self.s.admin_laborant_respawn())
            self.assertIn('только в локальном', self.s.admin_warehouse_reward(True))
        with patch.object(server, 'CHEATS', True), patch.object(self.s, 'on_map', True):
            self.assertIn('/goto 128', self.s.admin_laborant_respawn())
            self.assertIn('/goto 128', self.s.admin_warehouse_reward(True))
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})

    def test_local_box_default_preserves_tenure_and_native_24_hour_gate(self):
        self.enterContext(patch.object(server, 'CHEATS', True))
        self.enterContext(patch.object(events, '_LOCAL_QUEST_WINDOWS', {}))
        joined = self.now - 86399
        self.store.db.execute('UPDATE clan_members SET joined_at=? WHERE char_id=?', (joined, self.cid))
        self.store.db.commit()
        offset = bosses._OFFSET
        self.assertIn('Стаж членства сохранён', self.s.admin_warehouse_reward())
        self.assertEqual(self.store.clan_member(self.cid)['joined_at'], joined)
        q = quests.get(18226)
        self.assertTrue(events.quest_open(q.type, carried=True))
        self.assertFalse(self.s.quest_available(q))
        self.now += 1
        self.assertTrue(self.s.quest_available(q))
        self.assertFalse(self.store.holding_gold_claimed('wh_ah_center', self.s.day_start()))
        self.assertEqual(bosses._OFFSET, offset)

    def test_local_box_prepare_grants_native_ingots_once_and_preserves_other_members(self):
        self.enterContext(patch.object(server, 'CHEATS', True))
        self.enterContext(patch.object(events, '_LOCAL_QUEST_WINDOWS', {}))
        other_joined = self.store.clan_member(self.other)['joined_at']
        self.assertIn('стаж подготовлен', self.s.admin_warehouse_reward(True))
        self.assertEqual(self.store.clan_member(self.cid)['joined_at'], self.now - 86400)
        self.assertEqual(self.store.clan_member(self.other)['joined_at'], other_joined)
        self.now += 10
        self.s.admin_warehouse_reward(True)
        self.assertEqual(self.store.clan_member(self.cid)['joined_at'], self.now - 86410)
        box = next(e for e, n in self.room.npcs.items() if n.type_id == 6830)
        self.s.pos = self.room.npcs[box].cell
        self.s.frames.clear()
        self.s.handle('q_st', dict(mob=box, q_idx=quests.given_by(6830).index(18226)))
        qids = [p['q_id'] for name, p in self.s.frames if name.startswith('q_di_')]
        self.assertTrue(qids, self.s.frames)
        before = self.s.inv.bag_pieces()
        self.s.frames.clear()
        self.s.handle('q_co', dict(q_id=qids[0], mob=box, obj_idx=0))
        self.assertEqual([p['res'] for name, p in self.s.frames if name == 'cmdAck'], [0])
        after = self.s.inv.bag_pieces()
        self.assertEqual((after.get(4796, 0) - before.get(4796, 0),
                          after.get(7620, 0) - before.get(7620, 0)), (1, 2))
        self.assertIn('сегодня уже забрали', self.s.admin_warehouse_reward(True))
        self.s.handle('q_co', dict(q_id=qids[0], mob=box, obj_idx=0))
        self.assertEqual(self.s.inv.bag_pieces(), after)

    def test_local_box_refuses_nonowners_and_members_without_treasury_rights(self):
        self.enterContext(patch.object(server, 'CHEATS', True))
        self.enterContext(patch.object(events, '_LOCAL_QUEST_WINDOWS', {}))
        other = self.native(self.other)
        joined = self.store.clan_member(self.other)['joined_at']
        for perm in (0, 1, 0x200, 0x800):
            self.store.db.execute('UPDATE clan_members SET perm=? WHERE char_id=?', (perm, self.other))
            self.store.db.commit()
            self.assertIn('правом расходовать', other.admin_warehouse_reward(True))
            self.assertEqual(self.store.clan_member(self.other)['joined_at'], joined)
            self.assertEqual(events._LOCAL_QUEST_WINDOWS, {})
        self.store.db.execute('UPDATE clan_members SET perm=? WHERE char_id=?', (0x400, self.other))
        self.store.db.commit()
        self.assertIn('стаж подготовлен', other.admin_warehouse_reward(True))
        self.store.holding_clear('wh_ah_center', 'test')
        self.assertIn('должен принадлежать', self.s.admin_warehouse_reward(True))

    def test_local_box_window_expires_without_changing_native_schedule(self):
        self.enterContext(patch.object(server, 'CHEATS', True))
        self.enterContext(patch.object(events, '_LOCAL_QUEST_WINDOWS', {}))
        gate = events.table().gates[18226]
        self.s.admin_warehouse_reward()
        self.now += 900
        self.assertEqual(events.quest_open(18226, carried=True), gate[0].is_open(bosses.clock()))
        events.keep(self.rc)
        self.assertEqual(events._LOCAL_QUEST_WINDOWS, {})
        self.assertIs(events.table().gates[18226], gate)

    def test_local_clock_failure_keeps_running_clock_unchanged(self):
        with patch.object(server, 'CHEATS', True), patch.object(bosses, 'save_test_offset', side_effect=OSError('disk full')):
            previous = bosses._OFFSET
            self.assertIn('время не изменено', self.s.admin_test_clock(previous + 100))
            self.assertEqual(bosses._OFFSET, previous)

    def test_seven_recipes_use_exact_archive_inputs_and_separate_plain_A1(self):
        self.assertEqual(len(quests.LABORANT_RECIPES), 7)
        for kind, (base, output) in quests.LABORANT_RECIPES.items():
            q = quests.get(kind)
            self.assertEqual(dict(q.wants()), {3726: 1, base: 1, 3741: 5, 1573: 1})
            self.assertEqual((q.rew_obj, q.num_rew_obj, q.level, q.service), ([output], [1], 16, True))
            self.assertEqual(q.start_obj, [])
            self.assertEqual(q.holders, "wh_ah_center")
            # Actual fresh output is covered by test_all_final_pouches_are_factory_new_from_broken_or_repaired_inputs.
        si = items.params_of(3726)
        self.assertEqual((si["g_cost"], si["cost"], si["armor_class"], si["max_break_abs"],
                          si["weight"], si["bonus_ce"], si["bonus_skills"], si["bonus_specs"]),
                         (3600, 0, 5, 5000, 100, 20, [3], [3, 3]))
        self.assertIn("спецназовца", names.ALL[items.STRING_ID_OFFSET + 3737])
        self.assertEqual(items.params_of(3737)["bonus_specs_m"], 131)

    def test_four_A0_routes_charge_six_G_preserve_wear_and_keep_experiment(self):
        self.store.set_money(self.cid, 1000, 10000)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
        for kind, source in quests.LABORANT_MOD_UPGRADES.items():
            with self.subTest(source=source):
                quest = quests.get(kind)
                self.assertEqual((dict(quest.wants()), quest.cost_gold, quest.rew_obj),
                                 ({source: 1}, 600, [3726]))
                self.assertEqual(items.params_of(source)['g_cost'] + quest.cost_gold,
                                 items.params_of(3726)['g_cost'])
                qid = self.ready(kind)
                row = next(r for r in self.s.inv.rows() if r['type_id'] == source)
                self.store.update_item(row['uniq'], brk=1000, max_break_cur=4000)
                before = self.store.money(self.cid)
                self.assertEqual(self.finish(qid), [0])
                self.assertEqual(self.store.money(self.cid), (before[0], before[1] - 600))
                output = next(r for r in self.s.inv.rows() if r['type_id'] == 3726)
                self.assertEqual((output['brk'], output['max_break_cur']), (1000, 4000))
                self.assertNotIn(source, self.s.inv.bag_pieces())
                self.assertNotEqual(self.finish(qid), [0])
                self.assertEqual(self.store.money(self.cid), (before[0], before[1] - 600))
                self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})
                self.assertTrue(self.s.quest_available(quests.get(18306)))
                self.s.inv.take_pieces(3726, 1)

    def test_A0_route_failure_rolls_back_fee_item_and_wear_then_retries(self):
        self.store.set_money(self.cid, 1000, 600)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
        qid = self.ready(18308)
        before = self.s.inv.rows()
        original = self.s.inv.give_pieces
        def fail(*args):
            original(*args)
            raise RuntimeError('A0 reward failed after insertion')
        with patch.object(self.s.inv, 'give_pieces', fail):
            self.assertEqual(self.finish(qid), [1])
        self.assertEqual(self.store.money(self.cid), (1000, 600))
        self.assertEqual(self.s.inv.rows(), before)
        self.assertIsNotNone(self.store.quest(qid))
        self.assertEqual(self.finish(qid), [0])
        self.assertEqual(self.store.money(self.cid), (1000, 0))
        self.assertEqual(self.s.inv.bag_pieces(), {3726: 1})

    def test_A0_route_refuses_changed_ownership_insufficient_money_and_reserved_input(self):
        self.store.set_money(self.cid, 1000, 600)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
        qid = self.ready(18308)
        row = next(r for r in self.s.inv.rows() if r['type_id'] == 3722)
        self.s.inv.locked.add(row['uniq'])
        self.assertNotEqual(self.finish(qid), [0])
        self.s.inv.locked.clear()
        self.s.char.gold = 599
        self.store.set_money(self.cid, 1000, 599)
        self.assertNotEqual(self.finish(qid), [0])
        self.store.holding_clear('wh_ah_center', 'admin')
        self.assertNotEqual(self.finish(qid), [0])
        self.assertIsNotNone(self.store.item(row['uniq']))
        self.assertEqual(self.store.money(self.cid), (1000, 599))

    def test_research_kit_from_maurizio_reaches_saved_laboratory(self):
        self.assertEqual(items.params_of(1573)['max_count'], 1)
        for loc in (35, 104):
            self.assertNotIn(1573, items.stock_for(81, loc))
        self.store.set_money(self.cid, 500000, 0)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
        before = self.s.inv.total_weight()
        self.s.room.players.pop(self.s, None)
        self.s.inv.close()
        self.s.room = rooms.Room(server.world.location(60), rooms.IdAllocator(), server.MOB_TYPES)
        self.s.loc = self.s.room.loc
        self.s.room.players[self.s] = None
        mob, npc = next((e, n) for e, n in self.s.room.npcs.items() if n.type_id == 6522)
        self.assertEqual(npc.root, server.world.COMMONER)
        self.s.pos = npc.cell
        self.s.frames.clear()
        self.s.handle('q_st', dict(mob=mob, q_idx=quests.given_by(6522).index(18445)))
        self.assertEqual([p['res'] for n, p in self.s.frames if n == 'cmdAck'], [0])
        qid = next(r['q_id'] for r in self.store.quests(self.cid) if r['type'] == 18445)
        self.assertEqual(self.finish(qid, mob=mob), [0])
        self.assertEqual(self.store.money(self.cid), (250000, 0))
        self.assertEqual(self.s.inv.total_weight() - before, 2500)
        self.assertLessEqual(self.s.inv.total_weight(), self.s.inv.carry_limit())
        rows = self.s.inv.rows()
        self.store.save_position(self.cid, 128, self.room.loc.entry_cell(), 0, 0, False)
        reloaded = self.native(self.cid)
        self.assertEqual(reloaded.inv.rows(), rows)
        self.assertEqual(reloaded.inv.total_weight(), self.s.inv.total_weight())
        self.assertEqual(self.store.character(self.cid)['loc'], 128)

    def test_large_ammunition_stall_can_purchase_last_calibre_row_after_index_sixty_four(self):
        self.store.set_money(self.cid, 1000000, 100000)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
        self.visit(195, 1230)
        stock = items.stock_for(1230, 195)
        self.assertGreater(len(stock), 64)
        type_id = stock[-1]
        self.assertEqual(items.root_of(type_id), items.AMMO)
        before = self.s.inv.bag_pieces().get(type_id, 0)
        self.buy(type_id, bool(items.params_of(type_id).get('g_cost')))
        self.assertEqual(self.s.inv.bag_pieces()[type_id], before + 1)

    def test_all_A1_items_share_tier_sixteen_and_cannot_transfer_to_low_levels(self):
        types = [3726] + [output for _base, output in quests.LABORANT_RECIPES.values()]
        for type_id in types:
            row = dict(type_id=type_id, root=items.WEAR)
            self.assertEqual(inventory.item_level(type_id), 16)
            minimum = 16  # Pouches are outside the weapon/set +3 allowance.
            for level in range(minimum):
                self.assertFalse(inventory.wearable(row, level), (type_id, level))
            self.assertTrue(inventory.wearable(row, minimum))
            self.assertTrue(inventory.wearable(row, 17))
            for skill in self.s.char.skill:
                skill[0] = 16
            self.assertEqual(inventory.wear_multiplier(row, self.s.char), 1)
        stock = items.stock_for(1219, 126)
        for type_id in (3722, 3723, 3724, 3725, 3726):
            self.assertEqual(stock.count(type_id), 1)
        self.assertEqual([items.params_of(t)["g_cost"] for t in (3735, 3736, 3738, 5615)],
                         [6000, 5500, 7000, 6000])
        for _base, output in quests.LABORANT_RECIPES.values():
            self.assertEqual(stock.count(output), 1)

    def test_finished_pouches_require_real_level_and_old_equipped_copy_is_preserved(self):
        finished = {output for _base, output in quests.LABORANT_RECIPES.values()}
        self.assertEqual(items.STRICT_LEVEL_GEAR, finished)
        for skill in self.s.char.skill:
            skill[0] = 15
        self.assertEqual(self.s.char.level, 15)
        for type_id in finished:
            row = self.s.inv.create(type_id, slot=inventory.BELT)
            error = inventory.weapon_requirement_error(row, self.s.char)
            self.assertIn('уровень персонажа 16', error)
            self.assertIn('с 16-го уровня', inventory.level_line(row, 15))
            self.assertEqual(items.equipment_level_text(type_id), 'Можно надеть только с 16-го уровня.')
            self.assertEqual(self.s.inv.over_level_to_bag(), [row['uniq']])
            self.assertEqual(self.store.item(row['uniq'])['slot'], inventory.BAG)
            self.store.delete_item(row['uniq'])

    def test_all_finished_pouches_can_be_bought_without_consuming_the_laboratory_quota(self):
        self.store.set_money(self.cid, 0, 100000)
        self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
        self.visit(126, 1219)
        for _base, output in quests.LABORANT_RECIPES.values():
            before = self.store.money(self.cid)
            self.buy(output, True)
            self.assertEqual(self.store.money(self.cid),
                             (before[0], before[1] - items.params_of(output)['g_cost']))
            self.assertEqual(self.s.inv.bag_pieces()[output], 1)
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})

    def test_crafting_each_retail_pouch_saves_money_without_resale_arbitrage(self):
        mod = items.params_of(quests.LABORANT_MOD)
        kit = items.params_of(1573)
        self.assertEqual((mod['g_cost'], kit['cost']), (3600, 250000))
        retail = set(items.stock_for(1219, 126))
        rate = progression.GOLD_TO_AFRO_RATE // progression.GOLD_OUNCE
        compared = []
        for base, output in quests.LABORANT_RECIPES.values():
            if output not in retail:
                continue
            with self.subTest(output=output):
                source = items.params_of(base)
                made = items.params_of(output)
                inputs = mod['g_cost'] + source['g_cost']
                self.assertGreaterEqual(made['g_cost'] * rate
                                        - inputs * rate - kit['cost'], 250000)
                for share in (gold_trade.NPC_SALE_SHARE, gold_trade.BASE_SALE_SHARE):
                    self.assertLessEqual(gold_trade.sale_unit(output, made, share),
                                         gold_trade.sale_unit(quests.LABORANT_MOD, mod, share)
                                         + gold_trade.sale_unit(base, source, share))
                compared.append(output)
        self.assertCountEqual(compared, [output for _base, output in quests.LABORANT_RECIPES.values()])

    def test_original_inputs_and_ready_pouch_combat_stats_stay_unchanged(self):
        for type_id, price, attr in ((3722, 3000, [3]), (3723, 3000, [3]),
                                     (3724, 3000, [3]), (3725, 3000, [4])):
            si = items.params_of(type_id)
            self.assertEqual((si['g_cost'], si['bonus_attribs'], si['max_break_abs'], si['weight']),
                             (price, attr, 5000, 100))
        for type_id, price, mask in ((3599, 1000, 2), (3600, 400, 8),
                                    (3602, 2000, 1), (5614, 800, 2)):
            si = items.params_of(type_id)
            self.assertEqual((si['g_cost'], si['bonus_attribs'], si['bonus_attribs_m'],
                              si['armor_class'], si['max_break_abs'], si['weight']),
                             (price, [1], mask, 5, 600, 700))
        for type_id in (3735, 3736, 3738, 5615):
            si = items.params_of(type_id)
            self.assertEqual((si['armor_class'], si['bonus_ce'], si['max_break_abs'],
                              si['weight'], si['need_attribs']), (5, 20, 5600, 700, [5]))

    def test_detail_and_craft_need_live_central_warehouse_owner(self):
        detail = quests.get(quests.LABORANT_DETAIL)
        craft = quests.get(18306)
        self.assertEqual(detail.holders, 'wh_ah_center')
        other = self.native(self.other)
        # The lab's own daily counters stay personal: no box tenure or
        # shared-account quota is silently added to these quests.
        qid = self.ready(quests.LABORANT_DETAIL)
        self.assertEqual(self.finish(qid), [0])
        qid = self.ready(quests.LABORANT_DETAIL, other)
        self.assertEqual(self.finish(qid, other), [0])
        self.assertTrue(self.s.quest_available(craft))
        craft_id = self.ready()
        before = self.s.inv.rows()
        outsider_id, _ = self.store.create_character(self.s.active['account_id'], 'LabOutsider', 0, '1')
        outsider = self.native(outsider_id)
        self.assertFalse(outsider.quest_available(detail))
        self.assertFalse(outsider.quest_available(craft))
        rival = self.store.clan_create(outsider_id, 'Rival lab', 'rival-lab', '', None)
        self.store.holding_capture('wh_ah_center', rival, self.now + 1, outsider_id, self.now + 1)
        self.assertFalse(self.s.quest_available(craft))
        self.assertTrue(outsider.quest_available(detail))
        self.assertEqual(self.finish(craft_id), [server.RES_NOT_AVAILABLE])
        self.assertEqual(self.s.inv.rows(), before)
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})
        self.store.holding_capture('wh_ah_center', self.clan, self.now + 2, self.cid, self.now + 2)
        self.assertEqual(self.finish(craft_id), [0])

    def test_personal_part_daily_take_cancel_and_relog_cannot_duplicate(self):
        qid = self.ready(quests.LABORANT_DETAIL)
        self.assertEqual(self.finish(qid), [0])
        self.assertEqual(self.s.inv.bag_pieces(), {3741: 1})
        self.assertFalse(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))
        # A forged second active instance is checked against committed history.
        qid = self.store.take_quest(self.cid, quests.LABORANT_DETAIL, {}, True)
        self.assertNotEqual(self.finish(qid), [0])
        reloaded = self.native(self.cid)
        # Carried quests stay in the journal; their live hand-in gate still
        # checks today's committed reward after a reconnect.
        self.assertTrue(reloaded.quest_available(quests.get(quests.LABORANT_DETAIL)))
        self.assertEqual(self.finish(qid, reloaded), [server.RES_NOT_AVAILABLE])
        self.advance_day()
        self.assertEqual(self.finish(qid, reloaded), [0])
        self.assertEqual(reloaded.inv.bag_pieces(), {3741: 2})
        self.assertTrue(self.native(self.other).quest_available(quests.get(quests.LABORANT_DETAIL)))

    def test_live_ownership_change_refreshes_laborant_offer_without_relogin(self):
        other_id, _ = self.store.create_character(self.s.active['account_id'], 'LabRival', 0, '1')
        rival = self.store.clan_create(other_id, 'Lab rival', 'lab-rival', '', None)
        site = holdings.site('wh_ah_center')
        previous = self.lab()
        holdings.order_hold(self.store, [self.s], site, rival)
        events.keep(self.rc)
        self.assertNotEqual(self.lab(), previous)
        self.assertFalse(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))
        previous = self.lab()
        holdings.order_hold(self.store, [self.s], site, self.clan)
        events.keep(self.rc)
        self.assertNotEqual(self.lab(), previous)
        self.assertTrue(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))

    def test_all_seven_real_native_handins_create_exact_outputs_once(self):
        for kind, (_base, output) in quests.LABORANT_RECIPES.items():
            with self.subTest(quest=kind):
                qid = self.ready(kind)
                old_lab = self.lab()
                before = self.s.inv.bag_pieces()
                self.assertEqual(self.finish(qid), [0])
                self.assertEqual(self.s.inv.bag_pieces().get(output, 0), before.get(output, 0) + 1)
                self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))
                self.assertIn(("lch", {"dead": old_lab}), self.s.frames)
                self.assertIn(("lch", {"lostUser": old_lab}), self.s.frames)
                self.assertEqual(self.finish(qid, mob=old_lab), [server.RES_NO_SUCH])
                self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]),
                                 {quests.LABORANT_SPOT: float(quests.laborant_cycle())})
                self.advance_day(recapture=True)
                self.assertNotEqual(self.lab(), old_lab)

    def test_player_menu_detail_and_each_recipe_complete_through_advertised_indices(self):
        def request(command, **params):
            self.s.frames.clear()
            self.s.handle(*protocol.decode(protocol.encode(command, **params)))
            return [protocol.decode(protocol.encode(name, **p)) for name, p in self.s.frames]

        def menu_take(kind):
            eid = self.lab()
            frames = request('getInfo', id=eid)
            info = next(p for name, p in frames if name.startswith('userInfo_'))
            self.assertEqual(info['ally'], 1)
            self.assertIn(kind, info['give_quests'])
            self.assertIn(kind, info['take_quests'])
            self.assertEqual(request('q_status', q_type=kind)[-1][1]['status'], 1)
            frames = request('q_si', q_type=kind)
            si = next(p for name, p in frames if name.startswith('q_si_'))
            self.assertEqual(si['type'], kind)
            frames = request('q_st', mob=eid, q_idx=info['give_quests'].index(kind))
            self.assertEqual([p['res'] for name, p in frames if name == 'cmdAck'], [0])
            dynamic = next(p for name, p in frames if name.startswith('q_di_'))
            self.assertEqual(dynamic['complete'], 1)
            return eid, dynamic['q_id']

        for kind, (_base, output) in quests.LABORANT_RECIPES.items():
            with self.subTest(recipe=kind):
                eid, qid = menu_take(quests.LABORANT_DETAIL)
                frames = request('q_co', mob=eid, q_id=qid, obj_idx=0)
                self.assertEqual([p['res'] for name, p in frames if name == 'cmdAck'], [0])
                self.assertEqual(self.s.inv.bag_pieces().get(quests.LABORANT_PART), 1)
                self.assertEqual(request('q_status', q_type=quests.LABORANT_DETAIL)[-1][1]['status'], 0)
                for obj, count in quests.get(kind).wants():
                    self.s.inv.give_pieces(obj, count - (1 if obj == quests.LABORANT_PART else 0))
                eid, qid = menu_take(kind)
                frames = request('q_co', mob=eid, q_id=qid, obj_idx=0)
                self.assertEqual([p['res'] for name, p in frames if name == 'cmdAck'], [0])
                made = next(r for r in self.s.inv.rows() if r['type_id'] == output)
                self.assertEqual(made['brk'], items.params_of(output)['max_break_abs'])
                self.assertIn(('lch', dict(lostUser=eid)), frames)
                self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
                self.assertEqual(request('q_status', q_type=kind)[-1][1]['status'], 0)
                self.assertEqual(request('q_co', mob=eid, q_id=qid)[-1][1]['res'], server.RES_NO_SUCH)
                self.advance_day(recapture=True)

    def test_laboratory_daily_return_does_not_extend_expired_warehouse_ownership(self):
        self.assertEqual(self.finish(self.ready()), [0])
        claims = self.store.boss_kills([quests.LABORANT_SPOT])
        self.advance_day(recapture=False)
        site = holdings.site('wh_ah_center')
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
        self.assertIsNone(holdings.holder(self.store, site))
        self.assertFalse(self.s.quest_available(quests.get(18307)))
        holdings.reset_warehouses(self.store)
        self.assertIsNone(self.store.holding(site.key))
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), claims)
        slot = holdings.warehouse_reset_at(self.now)
        self.assertEqual(self.store.holding_capture(
            site.key, self.clan, slot, self.cid, slot + 1), (None, 'ok'))
        events.keep(self.rc)
        self.assertTrue(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
        self.assertTrue(self.s.quest_available(quests.get(18307)))
        self.assertEqual(self.finish(self.ready(18307)), [0])

    def test_changing_warehouse_owner_cannot_reopen_server_wide_daily_craft(self):
        qid = self.ready()
        self.assertEqual(self.finish(qid), [0])
        claimed = self.store.boss_kills([quests.LABORANT_SPOT])
        account, _ = self.store.register('new-lab-owner', 'test-only')
        cid, _ = self.store.create_character(account, 'NewLabOwner', 0, '1')
        clan = self.store.clan_create(cid, 'New lab clan', 'new-lab-clan', '', None)
        self.store.holding_capture('wh_ah_center', clan, self.now + 1, cid, self.now + 1)
        other = self.native(cid)
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == quests.LABORANT_NPC for n in self.room.npcs.values()))
        self.assertFalse(other.quest_available(quests.get(18307)))
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), claimed)
        self.advance_day(recapture=False)
        cycle = quests.laborant_cycle()
        self.assertEqual(self.store.holding_capture('wh_ah_center', clan, cycle, cid, cycle + 1),
                         (None, 'ok'))
        events.keep(self.rc)
        self.assertTrue(other.quest_available(quests.get(18307)))
        self.assertFalse(self.s.quest_available(quests.get(18307)))
        self.assertEqual(self.finish(self.ready(18307, other), other), [0])

    def test_other_character_competing_recipe_keeps_all_inputs_after_winner(self):
        other = self.native(self.other)
        qid = self.ready(18306)
        second = self.ready(18307, other)
        before = other.inv.bag_pieces()
        old_lab = self.lab()
        self.assertEqual(self.finish(qid), [0])
        self.assertNotEqual(self.finish(second, other, old_lab), [0])
        self.assertEqual(other.inv.bag_pieces(), before)
        self.assertIsNotNone(self.store.quest(second))
        # Same location rebuilt after restart: claim suppresses the NPC.
        rebuilt = rooms.Room(server.world.location(128), rooms.IdAllocator(), server.world.mob_types())
        events.keep(combat.room_combat(rebuilt, self.store))
        self.assertFalse(any(n.type_id == 1407 for n in rebuilt.npcs.values()))
        self.advance_day()
        self.assertEqual(self.finish(second, other), [0])

    def test_failure_after_sql_claim_and_physical_item_restores_everything(self):
        qid = self.ready()
        for row in self.s.inv.rows():
            if row['type_id'] in (3726, 3599):
                self.store.update_item(row['uniq'], brk=1, max_break_cur=10)
        before = self.s.inv.rows()
        original = self.s.inv.give_pieces

        def fail(*args):
            original(*args)
            raise RuntimeError("failure after native reward item insertion")

        with patch.object(self.s.inv, "give_pieces", fail):
            self.assertEqual(self.finish(qid), [1])
        self.assertEqual(self.s.inv.rows(), before)
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})
        self.assertFalse(self.store.quest_done(self.cid, 18306))
        self.assertIsNotNone(self.store.quest(qid))
        self.assertTrue(any(n.type_id == 1407 for n in self.room.npcs.values()))
        self.assertEqual(self.finish(qid), [0])
        made = next(r for r in self.s.inv.rows() if r['type_id'] == 3735)
        factory = items.params_of(3735)['max_break_abs']
        self.assertEqual((made['brk'], made['max_break_cur']), (factory, factory))

    def test_missing_locked_or_equipped_input_never_consumes_daily_claim(self):
        qid = self.ready()
        mod = next(r for r in self.s.inv.rows() if r["type_id"] == 3726)
        self.s.inv.locked.add(mod["uniq"])
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})
        self.s.inv.locked.clear()
        self.store.update_item(mod["uniq"], slot=inventory.BELT)
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})
        self.store.update_item(mod["uniq"], slot=inventory.BAG)
        self.s.inv.take_pieces(3741, 1)
        self.assertNotEqual(self.finish(qid), [0])
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})
        self.s.inv.give_pieces(3741, 1)
        self.assertEqual(self.finish(qid), [0])

    def test_cancel_keeps_owned_components_and_never_grants_a_free_kit(self):
        qid = self.ready()
        before = self.s.inv.bag_pieces()
        self.s.handle("q_ca", dict(q_id=qid))
        self.assertIsNone(self.store.quest(qid))
        self.assertEqual(self.s.inv.bag_pieces(), before)
        self.assertEqual(self.store.boss_kills([quests.LABORANT_SPOT]), {})

    def test_reserved_inputs_are_kept_and_worn_copies_create_a_fresh_final_pouch(self):
        qid = self.ready()
        reserved = [r for r in self.s.inv.rows() if r["type_id"] in (3726, 3599)]
        self.s.inv.locked.update(r["uniq"] for r in reserved)
        for type_id, brk, top in ((3726, 2500, 5000), (3599, 150, 300)):
            self.s.inv.give_pieces(type_id, 1)
            row = next(r for r in reversed(self.s.inv.rows()) if r["type_id"] == type_id)
            self.store.update_item(row["uniq"], brk=brk, max_break_cur=top)
        self.assertEqual(self.finish(qid), [0])
        for row in reserved:
            self.assertEqual(self.store.item(row["uniq"]), row)
        output = next(r for r in self.s.inv.rows() if r["type_id"] == 3735)
        factory = items.params_of(3735)['max_break_abs']
        self.assertEqual((output["brk"], output["max_break_cur"]), (factory, factory))
        self.assertEqual([r['uniq'] for r in self.s.inv.rows() if r['type_id'] in (3726, 3599)],
                         [r['uniq'] for r in reserved])

    def test_personal_parts_cannot_be_dropped_killed_out_or_picked_from_legacy_ground(self):
        async def scenario():
            row = self.s.inv.give_pieces(quests.LABORANT_PART, 5)[0]
            fighter = self.s.combat
            fighter.open_loot(dict(target=self.s.pos))
            for _ in range(3):
                self.s.frames.clear()
                fighter.ss_upd(dict(s_status=2, obj=inventory.oid_of(row)))
                self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"],
                                 [inventory.RES_REFUSED])
                self.assertEqual(self.store.item(row["uniq"]), row)
                self.assertFalse(self.rc.loot)
            self.assertFalse(combat.drops_on_death(quests.LABORANT_PART))
            with patch.object(combat, "RNG", NS(randint=lambda *_: 1)):
                fighter.drop_on_death()
            self.assertEqual(self.store.item(row["uniq"]), row)
            self.assertFalse(self.rc.loot)
            # A legacy/admin-created shared bag also cannot transfer a part,
            # individually or by a replayed take-all with ordinary loot.
            fields = inventory.new_fields(quests.LABORANT_PART)
            root = fields.pop("root")
            old = self.store.create_item(combat.LOOT_OWNER, quests.LABORANT_PART, root, **fields)
            fields = inventory.new_fields(6946)
            root = fields.pop("root")
            ordinary = self.store.create_item(combat.LOOT_OWNER, 6946, root, **fields)
            self.rc.add_to_bag(self.s.pos, [old, ordinary])
            try:
                forged = inventory.oid_of(dict(old, type_id=6946))
                for code, oid in ((1, inventory.oid_of(old)), (3, inventory.oid_of(old)),
                                  (1, forged), (3, forged)):
                    self.s.frames.clear()
                    fighter.ss_upd(dict(s_status=code, obj=oid))
                    expected = inventory.RES_NOT_FOUND if code == 1 and oid == forged else inventory.RES_REFUSED
                    self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"],
                                     [expected])
                    self.assertEqual(self.store.item(old["uniq"])["char_id"], combat.LOOT_OWNER)
                    self.assertEqual(self.store.item(ordinary["uniq"])["char_id"], combat.LOOT_OWNER)
                    self.assertEqual(self.s.inv.bag_pieces(), {quests.LABORANT_PART: 5})
                self.s.frames.clear()
                fighter.ss_upd(dict(s_status=1, obj=inventory.oid_of(ordinary)))
                self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"],
                                 [inventory.RES_OK])
                self.assertEqual(self.store.item(ordinary["uniq"])["char_id"], self.cid)
            finally:
                for bag in self.rc.loot.values():
                    if bag.expiry:
                        bag.expiry.cancel()
        asyncio.run(scenario())

    def test_personal_parts_refuse_native_mail_barter_auction_and_vendor(self):
        row = self.s.inv.give_pieces(quests.LABORANT_PART, 5)[0]
        before = self.s.inv.rows(), self.store.money(self.cid)
        self.assertFalse(barter.tradable(quests.LABORANT_PART))
        self.assertFalse(mail.postable(quests.LABORANT_PART))
        self.assertEqual(items.params_of(quests.LABORANT_PART)["cost"], 0)
        for kind in (mail.LETTER, mail.LETTER_EXPRESS, mail.TRADE, mail.TRADE_EXPRESS):
            self.s.frames.clear()
            self.s.handle("sndml", dict(to="LabOther", type=kind, item=inventory.oid_of(row),
                                        subj="Part", body="test"))
            self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"],
                             [mail.RES_REFUSED])
        other = self.native(self.other)
        me, them = barter.Side(self.s), barter.Side(other)
        self.s.frames.clear()
        self.s.barter.put(NS(open=True), me, them, dict(obj=inventory.oid_of(row)))
        self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"], [barter.RES_CANT])
        self.assertEqual(me.items, {})
        self.s.frames.clear()
        with patch.object(self.s.auction, "at_auctioneer", return_value=True):
            self.s.handle("ah_create", dict(target=1, obj=inventory.oid_of(row), time=6, a_bid=1000))
        self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"], [auction.RES_REFUSED])
        self.visit(126, 1219)
        self.s.frames.clear()
        self.s.inv.sell(dict(obj=inventory.oid_of(row), param=5))
        self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"], [inventory.RES_REFUSED])
        self.assertEqual((self.s.inv.rows(), self.store.money(self.cid)), before)
        self.assertEqual(self.store.mail_inbox(self.other), [])
        self.assertEqual(self.store.auction_count(self.cid, self.now), 0)
        # The bought kit keeps its existing non-exchange article flag;
        # the new personal-reward/ground/death restrictions do not bind it.
        self.assertNotIn(1573, items.PERSONAL_QUEST_REWARDS)
        self.assertFalse(barter.tradable(1573))
        self.assertFalse(mail.postable(1573))
        self.assertFalse(quests.not_on_ground(1573))
        self.assertFalse(combat.drops_on_death(1573))  # its pre-existing quest flag
        self.assertEqual((items.params_of(1573)["cost"], items.params_of(1573)["quest"]),
                         (250000, 1))

    def test_all_final_pouches_are_factory_new_from_broken_or_repaired_inputs(self):
        cases = ((1, 1, 0, 1), (0, 1, 1, 1), (.5, .5, .5, 1),
                 (.2, 1, 1 / 6, .5), (1, 1, 1, 1))
        for kind, (pouch, output) in quests.LABORANT_RECIPES.items():
            for mod_brk, mod_top, bag_brk, bag_top in cases:
                with self.subTest(quest=kind, condition=(mod_brk, mod_top, bag_brk, bag_top)):
                    qid = self.ready(kind)
                    for row in self.s.inv.rows():
                        if row['type_id'] in (3726, pouch):
                            factory = items.params_of(row['type_id'])['max_break_abs']
                            brk, top = ((mod_brk, mod_top) if row['type_id'] == 3726
                                        else (bag_brk, bag_top))
                            self.store.update_item(row['uniq'], brk=int(factory * brk),
                                                   max_break_cur=int(factory * top))
                    self.assertEqual(self.finish(qid), [0])
                    made = next(r for r in reversed(self.s.inv.rows()) if r['type_id'] == output)
                    factory = items.params_of(output)['max_break_abs']
                    self.assertEqual((made['brk'], made['max_break_cur']), (factory, factory))
                    self.assertEqual(gold_trade.sale_quality(made, items.params_of(output)), 1)
                    self.advance_day(recapture=True)

    def test_real_shop_buy_craft_and_paid_base_resale_never_make_profit(self):
        clan = self.clan
        slot = self.now - 3600
        base = holdings.site("base_ah")
        self.store.clan_treasury_adjust(clan, 3_000_000, "admin")
        self.store.holding_capture(base.key, clan, slot, self.cid, slot)
        self.assertIsNotNone(self.store.holding_rent(
            base.key, clan, self.cid, slot, slot + 7 * 86400,
            base.rent, base.rent_quest, slot + 1, base_sites=holdings.base_keys()))
        # Each path actually buys both wearable inputs and the kit, uses the
        # native quest and confirms a real85%base quote. Rent is not counted,
        # making this profitability check stricter than the real expense.
        for kind, (pouch, output) in quests.LABORANT_RECIPES.items():
            for condition in (1, 0.2):
                with self.subTest(quest=kind, condition=condition):
                    self.store.set_money(self.cid, 10_000_000, 100_000)
                    self.s.char.afro, self.s.char.gold = self.store.money(self.cid)
                    before = self.store.money(self.cid)
                    self.visit(126, 1219)
                    self.buy(3726, True)
                    self.visit(102 if pouch in (3603, 3604) else 126,
                               1204 if pouch in (3603, 3604) else 1219)
                    self.buy(pouch, True)
                    self.buy_research_kit()
                    sources = [r for r in self.s.inv.rows() if r["type_id"] in (3726, pouch)]
                    if condition < 1:
                        for row in sources:
                            self.store.update_item(row["uniq"], brk=int(row["brk"] * condition))
                    self.s.inv.give_pieces(3741, 5)
                    self.s.room.players.pop(self.s, None)
                    self.s.inv.close()
                    self.s.room, self.s.loc = self.room, self.room.loc
                    self.room.players[self.s] = None
                    self.s.pos = self.room.npcs[self.lab()].cell
                    qid = self.take(kind)
                    old_lab = self.lab()
                    self.assertEqual(self.finish(qid), [0])
                    row = next(r for r in self.s.inv.rows() if r["type_id"] == output)
                    self.assertEqual(gold_trade.sale_quality(row, items.params_of(output)), 1)
                    completed = self.s.inv.rows()
                    self.assertEqual(self.finish(qid, mob=old_lab), [server.RES_NO_SUCH])
                    self.assertEqual(self.s.inv.rows(), completed)
                    self.assertFalse(quests.laborant_available(self.store, quests.laborant_cycle()))
                    self.visit(609, 714)
                    request = dict(obj=inventory.oid_of(row), param=1)
                    self.s.frames.clear()
                    self.s.inv.quote_gold_sale(request)
                    quote = next(p for n, p in self.s.frames if n == "cmdAck")
                    self.assertEqual(quote["res"], 0)
                    self.s.frames.clear()
                    self.s.inv.sell(dict(request, sale_token=quote["token"], confirmation="ПРОДАТЬ"))
                    self.assertEqual([p["res"] for n, p in self.s.frames if n == "cmdAck"], [0])
                    after = self.store.money(self.cid)
                    value = lambda money: money[0] + money[1] * progression.GOLD_TO_AFRO_RATE / 100
                    self.assertLess(value(after), value(before))
                    # Five personal daily parts and the shared daily slot
                    # intentionally buy a full repair of worn ingredients.
                    # This can lift their resale value, but not fund a
                    # buy-fresh/craft/sell loop (checked above), nor replay
                    # the daily experiment (checked before selling).
                    input_floor = sum(gold_trade.sale_unit(r["type_id"], items.params_of(r["type_id"]),
                                                          gold_trade.BASE_SALE_SHARE) * condition
                                      for r in sources) + 250000
                    if condition < 1:
                        self.assertGreater(quote['price'], input_floor)
                    else:
                        self.assertLessEqual(quote['price'], input_floor)
                    self.advance_day(recapture=True)
                    # Keep a paid lease in each independent scenario; the
                    # weekly-expiry policy itself is covered by clan suites.
                    self.store.db.execute("UPDATE clan_holdings SET slot=?,paid_until=? WHERE site=?",
                                          (self.now - 3600, self.now + 6 * 86400, base.key))
                    self.store.db.commit()

    def test_unknown_commit_reply_cannot_repeat_the_reward_after_reconnect(self):
        qid = self.ready()
        old_lab = self.lab()
        raw = self.store.db.raw

        def commit():
            raw.commit()
            raise ConnectionError("COMMIT succeeded, reply lost")

        proxy = NS(commit=commit, rollback=raw.rollback)
        with patch.object(type(self.store.db), "raw", property(lambda _: proxy)), \
                patch.object(self.s, "close") as close:
            self.finish(qid)
        close.assert_called_once_with(force=True)
        reloaded = self.native(self.cid)
        self.assertEqual(reloaded.inv.bag_pieces(), {3735: 1})
        self.assertEqual(self.finish(qid, reloaded, old_lab), [server.RES_NO_SUCH])
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))

    def test_new_day_boundaries_do_not_reset_warehouse_boss_or_unrelated_rows(self):
        old = quests.laborant_cycle(self.now)
        self.assertEqual(quests.laborant_cycle(old - 1), old - 86400)
        self.assertEqual(quests.laborant_cycle(old), old)
        self.store.boss_killed("128:100:7454", old + 20 * 3600)
        self.store.boss_claim(quests.LABORANT_SPOT, old)
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))
        self.now = old + 86400 - 1
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))
        self.now += 1
        events.keep(self.rc)
        self.assertFalse(any(n.type_id == 1407 for n in self.room.npcs.values()))
        self.assertIsNotNone(self.store.holding('wh_ah_center'))  # cleanup has not run
        self.assertIsNone(holdings.holder(self.store, holdings.site('wh_ah_center')))
        self.assertEqual(self.store.boss_kills(["128:100:7454"]), {"128:100:7454": old + 20 * 3600})

    def test_live_laborant_refreshes_daily_quest_offer_without_a_relogin(self):
        qid = self.ready(quests.LABORANT_DETAIL)
        self.assertEqual(self.finish(qid), [0])
        old_lab = self.lab()
        self.assertFalse(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))
        self.s.frames.clear()
        self.advance_day()
        self.assertNotEqual(self.lab(), old_lab)
        self.assertIn(("lch", dict(lostUser=old_lab)), self.s.frames)
        self.assertTrue(any(n == "lch" and p.get("newUser") == self.lab()
                            for n, p in self.s.frames))
        self.assertTrue(self.s.quest_available(quests.get(quests.LABORANT_DETAIL)))

    def test_two_database_connections_cannot_complete_different_recipes_same_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "lab-race.sqlite")
            setup = accounts.Store(path)
            aid, _ = setup.register("lab-race", "password")
            cids = [setup.create_character(aid, "RaceLab%d" % i, 0, "1")[0] for i in range(2)]
            setup.close()
            barrier = threading.Barrier(2)
            results, errors = [], []

            def complete(cid, kind):
                connection = None
                try:
                    connection = accounts.Store(path)
                    barrier.wait(timeout=10)
                    with storage.atomic(connection.db):
                        won = connection.boss_claim(quests.LABORANT_SPOT, quests.laborant_cycle())
                        if won:
                            target = quests.LABORANT_RECIPES[kind][1]
                            fields = inventory.new_fields(target)
                            root = fields.pop("root")
                            fields["slot"] = inventory.BAG
                            connection.create_item(cid, target, root, **fields)
                    results.append(won)
                except Exception as exc:
                    errors.append(repr(exc))
                finally:
                    if connection is not None:
                        connection.close()

            threads = [threading.Thread(target=complete, args=(cid, kind))
                       for cid, kind in zip(cids, (18306, 18307))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)
            self.assertFalse(any(thread.is_alive() for thread in threads))
            self.assertEqual(errors, [])
            self.assertEqual(sorted(results), [False, True])
            restored = accounts.Store(path)
            try:
                self.assertEqual(sum(len(restored.items_of(cid)) for cid in cids), 1)
                self.assertFalse(restored.boss_claim(quests.LABORANT_SPOT, quests.laborant_cycle()))
            finally:
                restored.close()


if __name__ == "__main__":
    run_cases(Laborant)
