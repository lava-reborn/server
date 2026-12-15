"""Launcher IDs select real characters through the native Flash slot-zero path."""
import unittest
from unittest.mock import patch
from test_global_entry_session import GlobalEntrySessionTests as Fixture
from test_release_battle import Writer
from testkit import run_cases
import accounts
import server
import progression


class LauncherRoster(unittest.IsolatedAsyncioTestCase):
    on_map = Fixture.on_map
    asyncSetUp = Fixture.asyncSetUp
    asyncTearDown = Fixture.asyncTearDown

    def account(self, count=6, sparse=True):
        aid, _ = self.store.register('roster-test', 'local-test')
        ids = []
        for i in range(count):
            cid, _ = self.store.create_character(aid, 'Roster%d' % i, i % 2, '1', home=(181, 5965, 1728))
            self.store.save_character_state(cid, kit=1)
            ch = progression.Character.load(self.store, cid)
            ch.set_skill(progression.SHOOTING, i + 1)
            ch.afro = 10000 + i
            ch.save(self.store)
            ids.append(cid)
        if sparse:
            self.store.db.execute('UPDATE characters SET slot=slot+100 WHERE account_id=?', (aid,))
            for cid, slot in zip(ids, (0, 2, 7, 20, 50, 99)):
                self.store.db.execute('UPDATE characters SET slot=? WHERE id=?', (slot, cid))
            self.store.db.commit()
        return aid, ids

    def login(self, cid=None, raw=None):
        seat = server.Session(Writer(), 'local-roster')
        digest = accounts.credential('roster-test', 'local-test')
        seat.handle('hello', {'minor': 2, 'major': 0})
        seat.handle('login', {'hash': raw if raw is not None else digest + ('.%s' % cid if cid is not None else '')})
        self.addCleanup(lambda: seat.close(force=True))
        return seat

    @staticmethod
    def frames(seat, name):
        return [p for c, p in seat.writer.frames if c == name]

    def select(self, seat, cid, slot=0):
        seat.training_resume_char = cid
        seat.handle('selPers', {'num': slot})
        self.assertEqual(seat.char_id, cid)
        seat.handle('lenter', {'accept': 1})
        self.assertIsNotNone(seat.room)
        self.assertIn(seat, seat.room.players)
        self.assertTrue(self.frames(seat, 'lenter'))

    async def test_one_character_enters_the_world(self):
        _aid, ids = self.account(1)
        seat = self.login(ids[0])
        self.assertEqual([(p['cid'], p['num']) for p in self.frames(seat, 'persInfo')], [(ids[0], 0)])
        self.select(seat, ids[0])

    async def test_all_six_sparse_slots_enter_selected_character_without_rewriting_slots(self):
        aid, ids = self.account()
        before = [(r['id'], r['slot'], r['afro']) for r in self.store.characters(aid)]
        for cid in reversed(ids):
            with self.subTest(cid=cid):
                seat = self.login(cid)
                self.assertEqual([(p['cid'], p['num']) for p in self.frames(seat, 'persInfo')], [(cid, 0)])
                self.assertEqual(self.frames(seat, 'accountInfo')[-1]['nPers'], 1)
                self.select(seat, cid)
                seat.close(force=True)
        self.assertEqual([(r['id'], r['slot'], r['afro']) for r in self.store.characters(aid)], before)

    async def test_legacy_client_receives_real_slots_and_can_select_every_character(self):
        aid, ids = self.account()
        for row in self.store.characters(aid):
            seat = self.login()
            self.assertEqual([(p['cid'], p['num']) for p in self.frames(seat, 'persInfo')],
                             list(zip(ids, (0, 2, 7, 20, 50, 99))))
            self.select(seat, row['id'], row['slot'])
            seat.close(force=True)

    async def test_zero_characters_keeps_native_creation_flow(self):
        self.account(0)
        seat = self.login()
        self.assertEqual(self.frames(seat, 'persInfo'), [])
        self.assertEqual(self.frames(seat, 'accountInfo')[-1], {'nPers': 0, 'can_create': 1})

    async def test_native_creator_adds_sixth_and_enters_without_selecting_first(self):
        aid, ids = self.account(5)
        seat = self.login('create')
        self.assertEqual(self.frames(seat, 'persInfo'), [])
        self.assertEqual(self.frames(seat, 'accountInfo')[-1], {'nPers': 0, 'can_create': 1})
        seat.handle('selPers', {'num': 0})
        self.assertIsNone(seat.char_id)
        seat.handle('newPers', {'name': 'Roster0', 'sex': 0, 'res': '1'})
        self.assertEqual(self.frames(seat, 'cmdAck')[-1]['res'], 6)
        with patch.object(server.CLANS, 'forget', create=True):
            seat.handle('newPers', {'name': 'Sixth', 'sex': 128, 'res': '49327'})
        self.assertEqual(self.frames(seat, 'cmdAck')[-1]['res'], 0)
        self.assertNotIn(seat.char_id, ids)
        self.assertEqual(self.store.character(seat.char_id)['name'], 'Sixth')
        seat.handle('actPlayer', {})
        self.assertTrue(self.frames(seat, 'lcall'))
        self.assertEqual(len(self.store.characters(aid)), 6)
        self.assertFalse(self.login('create').logged_in)

    async def test_legacy_creation_does_not_depend_on_test_only_avatar_catalogue_entry(self):
        aid, _ = self.account(0)
        creator = self.login()
        catalogue = tuple(pair for pair in server.AVATARS if pair != ('1', 0))
        self.assertTrue(catalogue)
        with patch.object(server, 'AVATARS', catalogue), patch.object(server.CLANS, 'forget', create=True):
            creator.handle('newPers', {'name': 'LegacyCreation', 'sex': 1, 'res': '1'})
            self.assertEqual(self.frames(creator, 'cmdAck')[-1]['res'], 5)
            self.assertEqual(len(self.store.characters(aid)), 0)
            creator.handle('newPers', {'name': 'LegacyCreation', 'sex': 0, 'res': 1})
            self.assertEqual(self.frames(creator, 'cmdAck')[-1]['res'], 0)
        row = self.store.character(creator.char_id)
        self.assertEqual((row['account_id'], row['sex'], str(row['res'])), (aid, 0, '1'))
        creator.handle('actPlayer', {})
        self.assertTrue(self.frames(creator, 'lcall'))

    async def test_creation_rechecks_limit_and_preserves_oversized_accounts(self):
        aid, _ = self.account(5)
        pending = self.login('create')
        self.store.create_character(aid, 'Sixth', 0, '1')
        for seat in (pending, self.login()):
            seat.handle('newPers', {'name': 'Extra', 'sex': 0, 'res': '1'})
            self.assertNotEqual(self.frames(seat, 'cmdAck')[-1]['res'], 0)
        self.assertEqual(len(self.store.characters(aid)), 6)
        cid, _ = self.store.create_character(aid, 'Legacy', 0, '1', home=(181, 5965, 1728))
        self.assertEqual(len(self.frames(self.login(), 'persInfo')), 7)
        self.select(self.login(cid), cid)

    async def test_recreated_character_cannot_receive_a_stale_selection(self):
        aid, ids = self.account(1)
        seat = self.login(ids[0])
        self.store.db.execute('DELETE FROM characters WHERE id=?', (ids[0],))
        new_id, _ = self.store.create_character(aid, 'Roster0', 0, '1')
        self.assertNotEqual(ids[0], new_id)
        self.assertFalse(self.login(ids[0]).logged_in)
        seat.handle('selPers', {'num': 0})
        self.assertTrue(seat.closed)
        self.assertIsNone(seat.char_id)

    def ticket(self, selection):
        seat = server.Session(Writer(), 'local-roster')
        self.addCleanup(lambda: seat.close(force=True))
        seat.handle('hello', {'minor': 2, 'major': 0})
        digest = accounts.credential('roster-test', 'local-test')
        seat.handle('login', {'hash': digest + '.' + str(selection), 'launch': 1})
        self.assertFalse(seat.logged_in)
        self.assertIsNone(seat.account)
        self.assertFalse(self.frames(seat, 'persInfo'))
        return self.frames(seat, 'cmdAck')[-1]['token']

    async def test_ticket_is_single_use_and_bound_to_selection(self):
        _, ids = self.account(2)
        token = self.ticket(ids[1])
        seat = self.login(raw=token)
        self.assertEqual(self.frames(seat, 'persInfo')[0]['cid'], ids[1])
        self.assertFalse(self.login(raw=token).logged_in)
        self.assertFalse(self.login(raw=token + '.create').logged_in)
        self.select(seat, ids[1])

    async def test_launch_ticket_rechecks_address_and_password(self):
        aid, ids = self.account(1)
        other = server.Session(Writer(), ('192.0.2.10', 10001))
        self.addCleanup(lambda: other.close(force=True))
        other.handle('hello', {'minor': 2, 'major': 0})
        other.handle('login', {'hash': self.ticket(ids[0])})
        self.assertFalse(other.logged_in)
        self.assertIsNone(other.account)
        token = self.ticket(ids[0])
        pending = self.login(ids[0])
        self.store.set_password(aid, 'changed-for-test')
        self.assertFalse(self.login(raw=token).logged_in)
        pending.handle('selPers', {'num': 0})
        self.assertIsNone(pending.char_id)

    async def test_creation_ticket_expires_and_cannot_select(self):
        self.account(1)
        with patch.object(server, '_LAUNCH_TTL', -1):
            expired = self.ticket('create')
        self.assertFalse(self.login(raw=expired).logged_in)
        token = self.ticket('create')
        seat = self.login(raw=token)
        self.assertEqual(self.frames(seat, 'accountInfo')[-1]['can_create'], 1)
        seat.handle('selPers', {'num': 0})
        self.assertIsNone(seat.char_id)

    async def test_new_launch_replaces_previous_account_ticket_across_addresses(self):
        aid, ids = self.account(2)
        old = self.ticket(ids[0])
        row = dict(self.store.account_by_id(aid))
        other = server.launch_ticket(row, str(ids[1]), '192.0.2.10')
        self.assertNotIn(old, server._LAUNCH_TICKETS)
        self.assertFalse(self.login(raw=old).logged_in)
        seat = server.Session(Writer(), ('192.0.2.10', 10001))
        self.addCleanup(lambda: seat.close(force=True))
        seat.handle('hello', {'minor': 2, 'major': 0})
        seat.handle('login', {'hash': other})
        self.assertTrue(seat.logged_in)
        self.assertEqual(self.frames(seat, 'persInfo')[0]['cid'], ids[1])
        self.assertNotIn(aid, server._LAUNCH_ACCOUNT_TICKETS)

    async def test_ban_between_steps_blocks_creation_and_selection(self):
        aid, ids = self.account(1)
        token = self.ticket(ids[0])
        creator, player = self.login('create'), self.login(ids[0])
        self.store.set_banned(aid)
        self.assertFalse(self.login(raw=token).logged_in)
        player.handle('selPers', {'num': 0})
        self.assertIsNone(player.char_id)
        creator.handle('newPers', {'name': 'Blocked', 'sex': 0, 'res': '1'})
        self.assertEqual(len(self.store.characters(aid)), 1)

    async def test_invalid_creation_and_slot_inputs_are_rejected(self):
        aid, ids = self.account(1)
        creator = self.login('create')
        for change in (dict(name='A'), dict(name='a'*21), dict(name='a;b'),
                       dict(name=['a']), dict(sex=123), dict(res='missing')):
            creator.handle('newPers', dict({'name': 'TestName', 'sex': 0, 'res': '1'}, **change))
            self.assertEqual(self.frames(creator, 'cmdAck')[-1]['res'], 5)
        self.assertEqual(len(self.store.characters(aid)), 1)
        for value in (None, 0.5, '0', [0], -1, 100):
            player = self.login(ids[0])
            player.handle('selPers', {'num': value})
            self.assertIsNone(player.char_id)

    async def test_invalid_deleted_and_foreign_ids_never_fall_back_to_slot_zero(self):
        _aid, ids = self.account()
        deleted = ids.pop()
        self.store.db.execute('DELETE FROM characters WHERE id=?', (deleted,))
        self.store.db.commit()
        digest = accounts.credential('roster-test', 'local-test')
        for suffix in ('0', '-1', '+1', '01', 'none', '1.2', '', '1e2', '9223372036854775808',
                       str(deleted), str(self.s.char_id), '999999999'):
            with self.subTest(suffix=suffix):
                seat = self.login(raw=digest + '.' + suffix)
                self.assertEqual(self.frames(seat, 'cmdAck')[-1]['res'], 1)
                self.assertFalse(seat.logged_in)
                self.assertIsNone(seat.account)
                self.assertEqual(self.frames(seat, 'persInfo'), [])
                seat.handle('selPers', {'num': 0})
                self.assertIsNone(seat.char_id)

    async def test_ownership_change_or_deletion_after_login_is_rechecked(self):
        aid, ids = self.account()
        for legacy, delete in ((False, False), (False, True), (True, False), (True, True)):
            cid = ids.pop()
            row = self.store.character(cid)
            seat = self.login(None if legacy else cid)
            if delete:
                self.store.db.execute('DELETE FROM characters WHERE id=?', (cid,))
            else:
                self.store.db.execute('UPDATE characters SET account_id=?,slot=? WHERE id=?',
                                      (self.store.character(self.s.char_id)['account_id'], 80 + len(ids), cid))
            self.store.db.commit()
            seat.handle('selPers', {'num': row['slot'] if legacy else 0})
            self.assertIsNone(seat.char_id)
            self.assertTrue(seat.closed)

    async def test_selected_id_survives_real_slot_change_after_authorization(self):
        _aid, ids = self.account()
        seat = self.login(ids[-1])
        self.store.db.execute('UPDATE characters SET slot=98 WHERE id=?', (ids[-1],))
        self.store.db.commit()
        self.select(seat, ids[-1])

    async def test_virtual_slot_cannot_select_another_real_slot_or_create_character(self):
        aid, ids = self.account()
        seat = self.login(ids[-1])
        seat.handle('newPers', {'name': 'Unexpected', 'res': '1', 'sex': 0})
        self.assertEqual(len(self.store.characters(aid)), 6)
        seat.handle('selPers', {'num': 2})
        self.assertTrue(seat.closed)
        self.assertIsNone(seat.char_id)

    async def test_second_login_can_change_selection_before_entry_but_not_after(self):
        _aid, ids = self.account()
        seat = self.login(ids[0])
        digest = accounts.credential('roster-test', 'local-test')
        seat.handle('login', {'hash': digest + '.' + str(ids[-1])})
        self.select(seat, ids[-1])
        seat.handle('login', {'hash': digest + '.' + str(ids[0])})
        seat.handle('selPers', {'num': 0})
        self.assertEqual(seat.char_id, ids[-1])
        self.assertEqual(self.frames(seat, 'cmdAck')[-1]['res'], 1)

    async def test_failed_second_login_discards_prior_selection(self):
        self.account()
        seat = self.login()
        seat.handle('login', {'hash': 'wrong'})
        seat.handle('selPers', {'num': 0})
        self.assertFalse(seat.logged_in)
        self.assertIsNone(seat.char_id)

    async def test_roster_probe_is_read_only_for_every_character(self):
        aid, ids = self.account()
        before = [dict(r) for r in self.store.characters(aid)]
        stats = {cid: [dict(r) for r in self.store.load_stats(cid)] for cid in ids}
        for cid in [None] + ids:
            seat = self.login(cid)
            seat.close(force=True)
        self.assertEqual([dict(r) for r in self.store.characters(aid)], before)
        self.assertEqual({cid: [dict(r) for r in self.store.load_stats(cid)] for cid in ids}, stats)


class LaunchTicketPool(unittest.TestCase):
    def setUp(self):
        for field in ('_LAUNCH_TICKETS', '_LAUNCH_ACCOUNT_TICKETS'):
            patcher = patch.object(server, field, {})
            patcher.start()
            self.addCleanup(patcher.stop)
        clock = patch.object(server.time, 'monotonic', return_value=100)
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    @staticmethod
    def account(aid):
        return dict(id=aid, hash='a' * 32)

    def test_one_account_cannot_exhaust_capacity_even_from_many_addresses(self):
        first = None
        for i in range(5000):
            token = server.launch_ticket(self.account(1), str(i + 1), 'address-%d' % i)
            self.assertIsNotNone(token)
            if first is None:
                first = token
        self.assertNotIn(first, server._LAUNCH_TICKETS)
        self.assertEqual(len(server._LAUNCH_TICKETS), 1)
        self.assertEqual(server._LAUNCH_ACCOUNT_TICKETS, {1: token})
        self.assertIsNotNone(server.launch_ticket(self.account(2), 'create', 'address-0'))
        self.assertEqual(len(server._LAUNCH_TICKETS), 2)

    def test_accounts_behind_same_address_keep_independent_tickets(self):
        a = server.launch_ticket(self.account(1), '1', 'shared')
        b = server.launch_ticket(self.account(2), 'create', 'shared')
        self.assertEqual(set(server._LAUNCH_TICKETS), {a, b})
        self.assertEqual(server.take_launch_ticket(a)[2:], (1, 'a' * 32, '1'))
        self.assertEqual(server._LAUNCH_ACCOUNT_TICKETS, {2: b})
        self.assertIsNone(server.take_launch_ticket(a))

    def test_expired_entries_release_both_indexes_and_full_pool_can_refresh(self):
        with patch.object(server, '_LAUNCH_LIMIT', 2):
            a = server.launch_ticket(self.account(1), '1', 'a')
            self.clock.return_value = 110
            b = server.launch_ticket(self.account(2), 'create', 'b')
            self.assertIsNone(server.launch_ticket(self.account(3), 'create', 'c'))
            refreshed = server.launch_ticket(self.account(1), '2', 'a-new')
            self.assertIsNotNone(refreshed)
            self.assertNotIn(a, server._LAUNCH_TICKETS)
            self.clock.return_value = 170
            c = server.launch_ticket(self.account(3), 'create', 'c')
        self.assertIsNotNone(c)
        self.assertEqual(set(server._LAUNCH_TICKETS), {c})
        self.assertEqual(server._LAUNCH_ACCOUNT_TICKETS, {3: c})
        self.assertIsNone(server.take_launch_ticket(b))
        self.assertIsNone(server.take_launch_ticket(refreshed))


if __name__ == '__main__':
    run_cases(LauncherRoster, LaunchTicketPool)
