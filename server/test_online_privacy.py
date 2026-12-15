"""Count-only presence, including legacy opt-ins; no sockets or server process."""
import os
os.environ['LAVA_DB'] = ':memory:'
os.environ.pop('LAVA_DB_URL', None)

from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import server


class OnlinePrivacy(unittest.TestCase):
    def test_cards_and_equipment_follow_live_visibility(self):
        room = NS(players=set())
        world = server.rooms.GlobalMapRoom(5)
        directory = server.rooms.Directory()
        def actor(cid):
            s = object.__new__(server.Session)
            s.char_id, s.active, s.closed = cid, {}, False
            s.room, s.on_map = room, False
            s.send = Mock()
            room.players.add(s)
            directory.by_char[cid] = s
            return s

        viewer, target = actor(1), actor(2)
        def check(visible):
            viewer.send.reset_mock()
            viewer.cmd_getInfo(dict(id=target.pid))
            self.assertEqual([c.args[0] for c in viewer.send.call_args_list],
                             ["userInfo_Player", "usrUp"] if visible else [])
            self.assertEqual(viewer.char_for_entity(target.pid), 2 if visible else None)

        with patch.object(server, "ONLINE", directory), patch.object(server, "GMAP", world), \
                patch.object(server, "CHEATS", False), patch.object(server.CLANS, "tag_for"), \
                patch.object(server.rooms, "player_info", return_value={"name": "Local"}), \
                patch.object(server.rooms, "player_health", return_value={}):
            check(True)
            room.players.remove(target)
            check(False)
            target.room = NS(players={target})
            check(False)
            target.room = None
            target.on_map = True
            check(False)
            viewer.on_map, viewer.room = True, None
            viewer.current_pos = lambda: (0, 0)
            target.current_pos = lambda: (3, 4)
            check(False)
            world.seen = {viewer: {target}, target: {viewer}}
            check(True)
            target.current_pos = lambda: (3, 5)
            check(False)
            directory.by_char.clear()
            check(False)

    def test_hello_accepts_both_counter_versions_without_a_roster_flag(self):
        guard = NS(is_gateway_hello=Mock(return_value=False),
                   resolve_hello=Mock(return_value=('127.0.0.1', None)))
        with patch.object(server, 'DEVICE_GUARD', guard):
            for value, expected in [(None, False), (0, False), (1, True),
                                    (2, True), (3, False), ('2', False)]:
                with self.subTest(value=value):
                    sess = NS(peer_ip='127.0.0.1', send=Mock())
                    server.Session.cmd_hello(sess, dict(online=value, names=True))
                    self.assertEqual(sess.online_counter, expected)
                    self.assertFalse(hasattr(sess, 'online_names'))
                    sess.send.assert_called_once_with('hello', minor=2, major=0)

    def test_broadcast_never_reads_or_transmits_names(self):
        class Presence:
            def __init__(self, *, subscribed=True, closed=False):
                self.online_counter, self.closed = subscribed, closed

            @property
            def nick(self):
                raise AssertionError('The counter must not enumerate nicknames')

        first, legacy = Presence(), Presence()
        unsubscribed, disconnected = Presence(subscribed=False), Presence(closed=True)
        # A stale/custom client-side flag cannot restore the retired capability.
        legacy.online_names = True
        online = [first, legacy, unsubscribed, disconnected]
        with patch.object(server, 'ONLINE', online), patch.object(server.rooms, 'send_to') as send:
            server.broadcast_online_count()
            self.assertEqual(send.call_args_list, [
                unittest.mock.call(first, 'online', dict(count=3)),
                unittest.mock.call(legacy, 'online', dict(count=3)),
            ])
            send.reset_mock()
            legacy.closed = True
            server.broadcast_online_count()
            send.assert_called_once_with(first, 'online', dict(count=2))
            send.reset_mock()
            first.closed = True
            server.broadcast_online_count()
            send.assert_not_called()


if __name__ == '__main__':
    unittest.main()
