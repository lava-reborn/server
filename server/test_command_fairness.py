"""Buffered commands preserve FIFO while sharing the real server event loop."""
import asyncio
import os
import unittest
from unittest.mock import patch

os.environ.pop('LAVA_DB_URL', None)
os.environ['LAVA_DB'] = ':memory:'

import server
from protocol import frame
from testkit import run_cases


class Reader:
    def __init__(self, count):
        self.payload = b''.join(frame('getInfo', id=i) for i in range(count))

    async def read(self, size):
        chunk, self.payload = self.payload[:size], self.payload[size:]
        return chunk


class Writer:
    def __init__(self, label):
        self.label = label

    def get_extra_info(self, name):
        return self.label

    async def drain(self):
        pass


class CommandFairness(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, *, interrupt=False):
        clock, history, sessions = [0.0], [], []
        loop = asyncio.get_running_loop()

        class Session:
            def __init__(self, writer, peer):
                self.writer, self.closed, self.resumed = writer, False, None
                self.commands = []
                sessions.append(self)

            def handle(self, name, params):
                self.commands.append((name, params['id']))
                history.append((self.writer.label, params['id']))
                clock[0] += server.COMMAND_TIME_SLICE * 1.1
                if interrupt and len(self.commands) == 1:
                    loop.call_soon(setattr, self, 'closed', True)

            def close(self):
                self.closed = True

        with patch.object(server, 'Session', Session), \
                patch.object(server, 'SESSIONS', set()), \
                patch.object(loop, 'time', side_effect=lambda: clock[0]):
            if interrupt:
                await server.handle_client(Reader(40), Writer('old'))
            else:
                await asyncio.gather(
                    server.handle_client(Reader(80), Writer('busy')),
                    server.handle_client(Reader(1), Writer('chat')))
            self.assertEqual(server.SESSIONS, set())
        return history, sessions

    async def test_buffered_connection_does_not_starve_another_player(self):
        history, sessions = await self.exercise()
        chat = history.index(('chat', 0))
        self.assertLess(chat, history.index(('busy', 79)))
        busy = next(s for s in sessions if s.writer.label == 'busy')
        self.assertEqual(busy.commands, [('getInfo', i) for i in range(80)])
        self.assertTrue(all(s.closed for s in sessions))

    async def test_close_during_yield_discards_remaining_old_socket_commands(self):
        history, sessions = await self.exercise(interrupt=True)
        self.assertEqual(history, [('old', 0)])
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0].closed)


if __name__ == '__main__':
    try:
        run_cases(CommandFairness)
    finally:
        server.STORE.close()
