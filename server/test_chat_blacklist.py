"""Persistent chat preferences and private refusals through real Session frames."""
import unittest
from unittest.mock import patch

import chat_blacklist
import party
import rooms
import server
import test_release_battle as fixtures
from testkit import run_cases


class ChatBlacklist(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.case = fixtures.BattleFixes()
        await self.case.asyncSetUp()
        self.store = self.case.store
        self.a, self.b, self.c = self.case.players
        directory = rooms.Directory()
        for seat in self.case.players:
            directory.add(seat)
        self.enterContext(patch.object(server, 'ONLINE', directory))
        parties = party.Parties(directory)
        group = party.Party(self.a.char_id)
        group.members = [seat.char_id for seat in self.case.players]
        group.present = set(group.members)
        parties.by_char = {cid: group for cid in group.members}
        self.enterContext(patch.object(server, 'PARTIES', parties))
        self.clear()

    async def asyncTearDown(self):
        await self.case.asyncTearDown()

    def clear(self):
        for seat in self.case.players:
            seat.writer.frames.clear()

    def update(self, owner, target, public=1, private=1):
        owner.handle('bl', dict(op='add', nick=target.nick.swapcase(), req=1))
        owner.handle('bl', dict(op='set', nick=target.nick, public=public, private=private, req=2))
        self.clear()

    def test_add_flags_remove_and_new_session_cache_persist_by_character(self):
        self.update(self.a, self.b, public=0, private=1)
        fresh = chat_blacklist.Blacklist(self.a, self.store)
        self.assertTrue(fresh.blocks(self.b.char_id, private=True))
        self.assertFalse(fresh.blocks(self.b.char_id))
        self.assertFalse(self.c.chat_blacklist.blocks(self.b.char_id, private=True))
        # Re-adding does not silently re-enable a flag the owner turned off.
        self.a.handle('bl', dict(op='add', nick=self.b.nick, req=3))
        self.assertFalse(self.a.chat_blacklist.blocks(self.b.char_id))
        self.a.handle('bl', dict(op='remove', nick=self.b.nick.swapcase(), req=4))
        self.assertFalse(chat_blacklist.Blacklist(self.a, self.store).blocks(self.b.char_id, private=True))

    def test_mutual_private_refusal_has_one_ack_and_notifies_only_sender(self):
        self.update(self.a, self.b, public=0, private=1)
        for sender, target in ((self.a, self.b), (self.b, self.a)):
            with self.subTest(sender=sender.nick):
                self.clear()
                sender.cmd_userMsg(dict(to=target.nick, entry='Do not deliver this'))
                expected = dict(res=9, blocked=1)
                if sender is self.a:
                    expected['own'] = 1
                self.assertEqual(sender.writer.frames, [('cmdAck', expected)])
                self.assertEqual(target.writer.frames, [])
                self.assertEqual(self.c.writer.frames, [])

    def test_own_notice_wins_when_both_players_block_private_messages(self):
        self.update(self.a, self.b, public=0, private=1)
        self.update(self.b, self.a, public=0, private=1)
        for sender, target in ((self.a, self.b), (self.b, self.a)):
            self.clear()
            sender.cmd_userMsg(dict(to=target.nick, entry='Do not deliver'))
            self.assertEqual(sender.writer.frames, [('cmdAck', dict(res=9, blocked=1, own=1))])
            self.assertEqual(target.writer.frames, [])
            self.assertEqual(self.c.writer.frames, [])

    def test_public_only_restriction_does_not_block_private_messages(self):
        self.update(self.a, self.b, public=1, private=0)
        for sender, target in ((self.a, self.b), (self.b, self.a)):
            self.clear()
            sender.cmd_userMsg(dict(to=target.nick, entry='Allowed'))
            self.assertEqual(sender.writer.frames, [('cmdAck', dict(res=0))])
            self.assertEqual(target.writer.frames[0][0], 'userMsg')
            self.assertEqual(target.writer.frames[0][1]['entry'], 'Allowed')

    def test_public_routes_filter_and_preserve_system_lines(self):
        self.update(self.a, self.b, public=1, private=0)
        for group in (0, 1, 4, 6):
            with self.subTest(group=group):
                self.clear()
                params = dict(group=group, nick=self.b.nick, entry='Hidden')
                params.update({'from': self.b.pid})
                self.a.send('userMsg', **params)
                self.c.send('userMsg', **params)
                self.assertEqual(self.a.writer.frames, [])
                self.assertEqual(len(self.c.writer.frames), 1)
        self.a.answer('System line')
        self.assertEqual(self.a.writer.frames[-1][1]['entry'], 'System line')

    def test_clan_remains_visible_for_every_checkbox_combination(self):
        for public in (0, 1):
            for private in (0, 1):
                self.update(self.a, self.b, public=public, private=private)
                for group in (2,):
                    self.clear()
                    params = dict(group=group, nick=self.b.nick, entry='Coordination remains visible')
                    params.update({'player':self.b.char_id} if group == 2 else {'from':self.b.pid})
                    self.a.send('userMsg', **params)
                    self.assertEqual(self.a.writer.frames[0][1]['entry'],params['entry'])

    def test_private_only_restriction_keeps_public_messages(self):
        self.update(self.a, self.b, public=0, private=1)
        self.a.send('userMsg', group=4, nick=self.b.nick, entry='Visible', **{'from': self.b.pid})
        self.assertEqual(self.a.writer.frames[0][1]['entry'], 'Visible')

    def test_loaded_restrictions_use_no_database_queries_per_message(self):
        self.update(self.a, self.b)
        manager = self.a.chat_blacklist
        manager.load()
        with patch.object(self.store.db, 'execute', side_effect=AssertionError('Unexpected query')):
            for _ in range(10):
                self.assertTrue(manager.blocks_frame({'group': 4, 'from': self.b.pid}))
                self.assertTrue(manager.blocks_frame({'group': 1, 'from': self.b.pid}))
                self.assertFalse(manager.blocks_frame({'group': 2, 'player': self.b.char_id}))

    def test_invalid_targets_and_flags_do_not_change_existing_restrictions(self):
        self.a.handle('bl', dict(op='add', nick=self.a.nick, req=1))
        self.a.handle('bl', dict(op='add', nick='MissingCharacter999', req=2))
        self.assertEqual(self.a.chat_blacklist.load(), {})
        self.update(self.a, self.b)
        self.a.handle('bl', dict(op='set', nick=self.b.nick, public=2, private=0, req=3))
        self.assertTrue(self.a.chat_blacklist.blocks(self.b.char_id, private=True))
        self.assertTrue(self.a.chat_blacklist.blocks(self.b.char_id))

    def test_preferences_follow_selected_character_and_do_not_change_equipment(self):
        self.update(self.a, self.b)
        before = self.store.items_of(self.a.char_id)
        owner = self.a.char_id
        self.a.char_id = self.c.char_id
        self.assertFalse(self.a.chat_blacklist.blocks(self.b.char_id))
        self.a.char_id = owner
        self.assertTrue(self.a.chat_blacklist.blocks(self.b.char_id))
        self.assertEqual(self.store.items_of(owner), before)


    def test_world_trade_and_location_handlers_filter_only_the_owners_incoming_messages(self):
        self.update(self.a, self.b, public=1, private=0)
        for channel, group in (('location', 0), ('party', 1), ('trade', 4), ('world', 6)):
            with self.subTest(channel=channel):
                self.clear()
                self.b.cmd_userMsg(dict(group=group, entry='Hidden from owner'))
                self.assertEqual(self.a.writer.frames, [])
                self.assertEqual(self.b.writer.frames, [('cmdAck', dict(res=0))])
                self.assertEqual(self.c.writer.frames, [('userMsg', dict(
                    group=group, nick=self.b.nick, entry='Hidden from owner',
                    **{'from': self.b.pid}))])
                # A different author in the same channel remains visible.
                self.clear()
                self.c.cmd_userMsg(dict(group=group, entry='Visible author'))
                self.assertEqual(self.a.writer.frames[0][1]['entry'], 'Visible author')

    def test_clearing_public_checkbox_restores_each_public_route_without_removing_entry(self):
        self.update(self.a, self.b)
        self.a.handle('bl', dict(op='set', nick=self.b.nick, public=0, private=1, req=3))
        for group in (0, 1, 4, 6):
            with self.subTest(group=group):
                self.clear()
                self.b.cmd_userMsg(dict(group=group, entry='Public enabled again'))
                self.assertEqual(self.a.writer.frames[0][1]['entry'], 'Public enabled again')
        self.assertTrue(self.a.chat_blacklist.blocks(self.b.char_id, private=True))

    def test_clearing_private_checkbox_restores_both_directions_but_keeps_public_ignore(self):
        self.update(self.a, self.b)
        self.a.handle('bl', dict(op='set', nick=self.b.nick, public=1, private=0, req=3))
        for sender, recipient in ((self.a, self.b), (self.b, self.a)):
            with self.subTest(sender=sender.nick):
                self.clear()
                sender.cmd_userMsg(dict(to=recipient.nick, entry='Private enabled again'))
                self.assertEqual(sender.writer.frames, [('cmdAck', dict(res=0))])
                self.assertEqual(recipient.writer.frames[0][1]['entry'], 'Private enabled again')
                self.assertEqual(self.c.writer.frames, [])
        self.assertTrue(self.a.chat_blacklist.blocks(self.b.char_id))

    def test_offline_ignored_recipient_still_cannot_be_messaged_by_owner(self):
        self.update(self.a, self.b, public=0, private=1)
        with patch.object(server.ONLINE, 'by_nick', return_value=None):
            self.a.cmd_userMsg(dict(to=self.b.nick.swapcase(), entry='Blocked while offline'))
        self.assertEqual(self.a.writer.frames, [('cmdAck', dict(res=9, blocked=1, own=1))])
        self.assertEqual(self.b.writer.frames, [])
        self.assertEqual(self.c.writer.frames, [])

    def test_removing_entry_restores_public_and_private_delivery(self):
        self.update(self.a, self.b)
        self.a.handle('bl', dict(op='remove', nick=self.b.nick, req=3))
        for group in (0, 1, 4, 6):
            self.clear()
            self.b.cmd_userMsg(dict(group=group, entry='Removed from blacklist'))
            self.assertEqual(self.a.writer.frames[0][1]['entry'], 'Removed from blacklist')
        for sender, recipient in ((self.a, self.b), (self.b, self.a)):
            self.clear()
            sender.cmd_userMsg(dict(to=recipient.nick, entry='Private restored'))
            self.assertEqual(sender.writer.frames, [('cmdAck', dict(res=0))])
            self.assertEqual(recipient.writer.frames[0][1]['entry'], 'Private restored')

    def test_fresh_session_manager_loads_saved_flags_before_public_and_private_delivery(self):
        self.update(self.a, self.b)
        self.a.chat_blacklist = chat_blacklist.Blacklist(self.a, self.store)
        for group in (0, 1, 4, 6):
            self.clear()
            self.b.cmd_userMsg(dict(group=group, entry='Still ignored after reload'))
            self.assertEqual(self.a.writer.frames, [])
            self.assertEqual(self.c.writer.frames[0][1]['entry'], 'Still ignored after reload')
        self.clear()
        self.b.cmd_userMsg(dict(to=self.a.nick, entry='Still blocked after reload'))
        self.assertEqual(self.b.writer.frames, [('cmdAck', dict(res=9, blocked=1))])
        self.assertEqual(self.a.writer.frames, [])


    def test_map_location_chat_also_filters_ignored_sender(self):
        self.update(self.a, self.b, public=1, private=0)
        world_chat = rooms.GlobalMapRoom(10)
        world_chat.seen = {seat:set() for seat in self.case.players}
        for seat in self.case.players:
            seat.on_map = True
        with patch.object(server, 'GMAP', world_chat):
            self.b.cmd_userMsg(dict(group=0, entry='Nearby on global map'))
        self.assertEqual(self.a.writer.frames, [])
        self.assertEqual(self.c.writer.frames[0][1]['entry'], 'Nearby on global map')


if __name__ == '__main__':
    run_cases(ChatBlacklist)
