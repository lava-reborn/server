"""Native NPC contact gates before quest mutations, including a walk in flight."""
import asyncio
import unittest
from unittest.mock import patch

import accounts
import inventory
import mobs
import progression
import quests
import rooms
import server
import world
from test_release_battle import Writer
from testkit import run_cases


class QuestContact(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.store = accounts.Store(':memory:')
        self.enterContext(patch.object(server, 'STORE', self.store))
        aid, _ = self.store.register('quest-contact', 'local-password')
        cid, _ = self.store.create_character(aid, 'QuestContact', 0, '1')
        self.s = server.Session(Writer(), 'local')
        self.s.char_id, self.s.active = cid, dict(self.store.character(cid))
        self.s.char = progression.Character.load(self.store, cid)
        self.s.char.set_skill(progression.SHOOTING, 17)
        self.s.char.save(self.store)
        self.rooms = rooms.Rooms(server.MOB_TYPES)
        self.place(37, 106)

    def place(self, loc_id, npc_type):
        if self.s.room is not None:
            self.s.room.players.pop(self.s, None)
        self.room = self.rooms.get(loc_id)
        self.s.loc, self.s.room = self.room.loc, self.room
        self.s.gx, self.s.gy = world.cell_of(loc_id)
        self.s.on_map = False
        self.room.players[self.s] = True
        self.npc = next(eid for eid, n in self.room.npcs.items() if n.type_id == npc_type)
        self.entry = self.room.npc(self.npc)
        occupied = {n.cell for n in self.room.npcs.values()}
        cells = [c for c in range(self.s.loc.width * self.s.loc.height)
                 if c not in self.s.loc.obstacles and c not in occupied]
        cells.sort(key=lambda c: abs(c % self.s.loc.width - self.entry.cell % self.s.loc.width)
                   + abs(c // self.s.loc.width - self.entry.cell // self.s.loc.width), reverse=True)
        for cell in cells:
            path = mobs.find_path(self.s.loc, cell, lambda c: progression.within_reach(
                c, self.entry.cell, self.s.loc.width, self.s.loc.height), occupied, limit=20000)
            if path and len(path) > 10:
                self.path = path
                break
        else:
            self.fail('native room must provide a reachable remote approach')
        self.far, self.near = self.path[0], self.path[-1]
        self.s.pos = self.near

    async def asyncTearDown(self):
        self.s.cancel_passage()
        self.s.combat.cancel_timers()
        clock = getattr(self.room, 'motion', None)
        if clock and clock.timer:
            clock.timer.cancel()
        if self.room.combat and self.room.combat.timer:
            self.room.combat.timer.cancel()
        self.store.close()

    def command(self, name, **params):
        self.s.writer.frames.clear()
        self.s.handle(name, params)
        return [p['res'] for c, p in self.s.writer.frames if c == 'cmdAck']

    def take(self, kind):
        return self.command('q_st', mob=self.npc, q_idx=quests.given_by(106).index(kind))

    def qid(self, kind):
        return next(r['q_id'] for r in self.store.quests(self.s.char_id) if r['type'] == kind)

    def ready_final(self):
        self.store.finish_quest(0, self.s.char_id, 231)
        for item in (416, 417, 418, 419):
            self.s.inv.give_pieces(item, 1)
        self.assertEqual(self.take(232), [0])
        return self.qid(232)

    def state(self):
        return (self.store.money(self.s.char_id), self.store.items_of(self.s.char_id),
                self.store.quests(self.s.char_id), [dict(r) for r in self.store.db.execute(
                    'SELECT * FROM char_quests_done WHERE char_id=? ORDER BY id', (self.s.char_id,))])

    async def test_far_take_refuses_before_log_items_money_or_history(self):
        self.s.pos = self.far
        before = self.state()
        self.assertEqual(self.take(231), [progression.ERR_TOO_FAR])
        self.assertEqual(self.state(), before)
        self.s.pos = self.near
        self.assertEqual(self.take(231), [0])
        self.assertEqual(self.command('q_co', mob=self.npc, q_id=self.qid(231)), [0])
        self.assertTrue(self.store.quest_done(self.s.char_id, 231))

    async def test_cheat_contact_only_prepares_position_and_native_quest_still_checks_it(self):
        self.s.pos = self.far
        before = self.state()
        self.assertEqual(self.take(231), [progression.ERR_TOO_FAR])
        with patch.object(server, 'CHEATS', True):
            self.command('userMsg', entry='/test-contact %d' % self.npc, group=0)
        self.assertIsNone(self.s.walk)
        self.assertTrue(progression.within_reach(
            self.s.live_cell(), self.entry.cell, self.s.loc.width, self.s.loc.height))
        self.assertEqual(self.state(), before)
        self.assertEqual(self.take(231), [0])

    async def test_cheat_contact_does_not_move_for_an_unknown_actor(self):
        self.s.pos = self.far
        with patch.object(server, 'CHEATS', True):
            self.command('userMsg', entry='/test-contact 999999999', group=0)
        self.assertEqual(self.s.pos, self.far)
        self.assertFalse(any(cmd == 'actionCancel' for cmd, _ in self.s.writer.frames))

    async def test_fixture_contact_command_is_disabled_without_cheats(self):
        self.s.pos = self.far
        with patch.object(server, 'CHEATS', False), patch.object(self.s, 'admin_test_contact') as place:
            self.command('userMsg', entry='/test-contact %d' % self.npc, group=0)
        place.assert_not_called()
        self.assertEqual(self.s.pos, self.far)

    async def test_far_hand_in_preserves_inputs_then_near_reward_and_replay_once(self):
        qid = self.ready_final()
        self.s.pos = self.far
        before = self.state()
        self.assertEqual(self.command('q_co', mob=self.npc, q_id=qid), [progression.ERR_TOO_FAR])
        self.assertEqual(self.state(), before)
        self.s.pos = self.near
        purse = self.store.money(self.s.char_id)
        self.assertEqual(self.command('q_co', mob=self.npc, q_id=qid), [0])
        self.assertEqual(self.store.money(self.s.char_id), (purse[0] + 75000, purse[1]))
        self.assertFalse(set(range(416, 420)) & self.s.inv.bag_pieces().keys())
        completed = self.state()
        self.assertEqual(self.command('q_co', mob=self.npc, q_id=qid), [server.RES_NO_SUCH])
        self.assertEqual(self.state(), completed)

    async def test_approaching_destination_is_not_contact_and_refusal_keeps_walk(self):
        loop = asyncio.get_running_loop()
        with patch.object(loop, 'time', return_value=100):
            self.s.pos = self.far
            self.s.move_in_location(dict(path=self.path))
            self.assertEqual(self.s.pos, self.near)
            self.assertEqual(self.s.live_cell(), self.far)
            walking = self.s.walk
            self.assertIsNotNone(walking)
            self.assertEqual(self.take(231), [progression.ERR_TOO_FAR])
            self.assertIs(self.s.walk, walking)
        with patch.object(loop, 'time', return_value=100 + len(self.path) * mobs.HEX_MS / 1000):
            self.assertEqual(self.s.live_cell(), self.near)
            self.assertEqual(self.take(231), [0])

    async def test_departing_live_contact_can_take_but_remote_finish_cannot_pay(self):
        loop = asyncio.get_running_loop()
        with patch.object(loop, 'time', return_value=100):
            self.s.move_in_location(dict(path=list(reversed(self.path))))
            self.assertEqual(self.s.pos, self.far)
            self.assertEqual(self.s.live_cell(), self.near)
            self.assertEqual(self.take(231), [0])
            qid = self.qid(231)
        with patch.object(loop, 'time', return_value=100 + len(self.path) * mobs.HEX_MS / 1000):
            before = self.state()
            self.assertEqual(self.command('q_co', mob=self.npc, q_id=qid), [progression.ERR_TOO_FAR])
            self.assertEqual(self.state(), before)

    async def test_near_reward_failure_rolls_back_then_retry_pays_once(self):
        qid = self.ready_final()
        before = self.state()
        with patch.object(self.s, 'push_money', side_effect=RuntimeError('reward publication failed')):
            self.assertEqual(self.command('q_co', mob=self.npc, q_id=qid), [1])
        self.assertEqual(self.state(), before)
        self.assertEqual(self.command('q_co', mob=self.npc, q_id=qid), [0])
        self.assertEqual(self.store.money(self.s.char_id)[0], before[0][0] + 75000)

    async def test_native_bank_requires_contact_but_replay_and_close_keep_contract(self):
        self.place(35, 729)
        self.s.pos = self.far
        self.assertEqual(self.command('ss_create', target=self.npc, s_type=inventory.SESSION_BANK),
                         [progression.ERR_TOO_FAR])
        self.assertIsNone(self.s.inv.bank)
        self.s.pos = self.near
        self.assertEqual(self.command('ss_create', target=self.npc, s_type=inventory.SESSION_BANK), [0])
        row = self.s.inv.give_pieces(7620, 1)[0]
        put = dict(s_status=inventory.BANK_PUT, obj=inventory.oid_of(row),
                   bank_count=1, bank_expected=1, bank_request=1)
        self.assertEqual(self.command('ss_upd', **put), [0])
        self.assertEqual(self.store.item(row['uniq'])['slot'], inventory.BANK)
        self.s.pos = self.far
        committed = self.state()
        self.assertEqual(self.command('ss_upd', **put), [0])
        self.assertEqual(self.state(), committed)
        get = dict(put, s_status=inventory.BANK_GET, bank_request=2)
        self.assertEqual(self.command('ss_upd', **get), [progression.ERR_TOO_FAR])
        self.assertEqual(self.command('ss_upd', s_status=inventory.BANK_GET,
                                      obj=put['obj']), [progression.ERR_TOO_FAR])
        self.assertEqual(self.command('ss_upd', s_status=inventory.BANK_INCREASE),
                         [progression.ERR_TOO_FAR])
        self.assertEqual(self.state(), committed)
        self.assertEqual(self.command('ss_upd', s_status=inventory.BANK_CLOSE), [])
        self.assertIsNone(self.s.inv.bank)

    async def test_native_trade_far_open_and_stale_mutations_cannot_touch_items_or_money(self):
        self.place(35, 81)
        self.s.pos = self.far
        self.assertEqual(self.command('ss_create', target=self.npc, s_type=inventory.SESSION_TRADE),
                         [progression.ERR_TOO_FAR])
        self.assertIsNone(self.s.inv.trade)
        self.s.pos = self.near
        self.assertEqual(self.command('ss_create', target=self.npc, s_type=inventory.SESSION_TRADE), [0])
        before = self.store.money(self.s.char_id)
        self.assertEqual(self.command('ss_upd', s_status=inventory.UPD_BUY, obj='0', param=1), [0])
        row = next(r for r in self.s.inv.rows() if r['type_id'] == 6043)
        self.assertLess(self.store.money(self.s.char_id)[0], before[0])
        self.s.pos = self.far
        saved = self.state()
        for code in (inventory.UPD_BUY, inventory.UPD_BUY_GOLD, inventory.UPD_SELL,
                     inventory.UPD_REPAIR, inventory.UPD_REPAIR_GOLD, inventory.UPD_RESTORE):
            with self.subTest(code=code):
                self.assertEqual(self.command('ss_upd', s_status=code,
                                              obj=inventory.oid_of(row), param=1),
                                 [progression.ERR_TOO_FAR])
                self.assertEqual(self.state(), saved)
        self.assertEqual(self.command('ss_upd', s_status=inventory.UPD_SELL,
                                      obj=inventory.oid_of(row), sale_stage='quote'),
                         [progression.ERR_TOO_FAR])
        self.assertEqual(self.command('ss_upd', s_status=inventory.UPD_CLOSE), [])
        self.assertIsNone(self.s.inv.trade)

    async def test_native_bank_uses_live_step_on_approach_and_departure(self):
        self.place(35, 729)
        row = self.s.inv.give_pieces(7620, 1)[0]
        loop = asyncio.get_running_loop()
        duration = len(self.path) * mobs.HEX_MS / 1000
        with patch.object(loop, 'time', return_value=100):
            self.s.pos = self.far
            self.s.move_in_location(dict(path=self.path))
            self.assertEqual(self.s.pos, self.near)
            self.assertEqual(self.s.live_cell(), self.far)
            self.assertEqual(self.command('ss_create', target=self.npc, s_type=inventory.SESSION_BANK),
                             [progression.ERR_TOO_FAR])
            self.assertIsNotNone(self.s.walk)
        with patch.object(loop, 'time', return_value=100 + duration):
            self.assertEqual(self.command('ss_create', target=self.npc, s_type=inventory.SESSION_BANK), [0])
            self.s.move_in_location(dict(path=list(reversed(self.path))))
            self.assertEqual(self.s.pos, self.far)
            self.assertEqual(self.s.live_cell(), self.near)
            self.assertEqual(self.command('ss_upd', s_status=inventory.BANK_PUT,
                                          obj=inventory.oid_of(row), bank_count=1,
                                          bank_expected=1, bank_request=1), [0])
        with patch.object(loop, 'time', return_value=100 + duration * 2):
            self.assertEqual(self.s.live_cell(), self.far)
            self.assertEqual(self.command('ss_upd', s_status=inventory.BANK_GET,
                                          obj=inventory.oid_of(row), bank_count=1,
                                          bank_expected=1, bank_request=2), [progression.ERR_TOO_FAR])

    async def test_wrong_npc_and_unknown_quest_keep_original_ack_precedence(self):
        qid = self.ready_final()
        self.s.pos = self.far
        before = self.state()
        self.assertEqual(self.command('q_co', mob=0, q_id=qid), [server.RES_WRONG_NPC])
        self.assertEqual(self.command('q_co', mob=self.npc, q_id=0), [server.RES_NO_SUCH])
        self.assertEqual(self.command('q_st', mob=self.npc, q_idx=-1), [server.RES_NO_SUCH])
        self.assertEqual(self.state(), before)


if __name__ == '__main__':
    run_cases(QuestContact)
