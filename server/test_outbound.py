"""One bounded slow-reader timer; no cross-connection teardown or retained owner."""
import asyncio
import socket
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import outbound
from testkit import run_cases


class Session:
    closed = False
    char_id = 1


class Outbound(unittest.IsolatedAsyncioTestCase):
    def peer(self, size):
        transport = NS(get_write_buffer_size=Mock(return_value=size), abort=Mock())
        sess = Session()
        sess.writer = NS(transport=transport, is_closing=lambda:False)
        self.addCleanup(outbound.cancel, sess)
        return sess, transport

    async def test_quiet_and_draining_connections_do_not_keep_a_timer(self):
        sess, transport = self.peer(0)
        for _ in range(100):
            outbound.observe(sess)
        self.assertIsNone(getattr(sess, '_output_guard', None))
        transport.get_write_buffer_size.return_value = outbound.SOFT_LIMIT
        for _ in range(100):
            outbound.observe(sess)
        guard = sess._output_guard
        timer = guard.timer
        self.assertIsNotNone(timer)
        outbound.observe(sess)
        self.assertIs(guard.timer, timer)
        timer.cancel()
        transport.get_write_buffer_size.return_value = 0
        guard.check()
        self.assertIsNone(sess._output_guard)
        self.assertIsNone(guard.sess)
        transport.abort.assert_not_called()

    async def test_stalled_reader_aborts_only_its_original_transport(self):
        sess, transport = self.peer(outbound.SOFT_LIMIT)
        healthy, healthy_transport = self.peer(0)
        outbound.observe(sess)
        guard = sess._output_guard
        guard.timer.cancel()
        with patch.object(guard.loop, 'time', return_value=guard.progress_at+outbound.STALL_SECONDS):
            guard.check()
        transport.abort.assert_called_once()
        healthy_transport.abort.assert_not_called()
        self.assertIs(sess._failed_fanout_writer, sess.writer)
        self.assertIsNone(sess._output_guard)
        self.assertFalse(sess.closed, 'native reader finally owns Session teardown')

    async def test_slow_but_progressing_reader_gets_time_to_drain(self):
        sess, transport = self.peer(outbound.SOFT_LIMIT+100)
        outbound.observe(sess)
        guard = sess._output_guard
        guard.timer.cancel()
        start = guard.progress_at
        transport.get_write_buffer_size.return_value -= 1
        with patch.object(guard.loop, 'time', return_value=start+outbound.STALL_SECONDS):
            guard.check()
        self.assertEqual(guard.progress_at, start+outbound.STALL_SECONDS)
        transport.abort.assert_not_called()
        self.assertIsNotNone(guard.timer)

    async def test_steady_backlog_with_real_outgoing_progress_is_not_a_stall(self):
        import server
        sess, transport = self.peer(outbound.SOFT_LIMIT+100)
        sess.writer.write = Mock()
        outbound.observe(sess)
        guard = sess._output_guard
        start = guard.progress_at
        for step in range(1, 4):
            guard.timer.cancel()
            # The receiver drains each new frame, leaving the old backlog
            # unchanged. Looking at buffer size alone mistakes this for no I/O.
            server.Session._send(sess, 'faHit', dict(id=1, dmg=10))
            instant = start + step*outbound.STALL_SECONDS
            with patch.object(guard.loop, 'time', return_value=instant):
                guard.check()
            transport.abort.assert_not_called()
            self.assertEqual(guard.progress_at, instant)
            self.assertIs(sess._output_guard, guard)
        # Past progress must not mask a later complete stall.
        guard.timer.cancel()
        with patch.object(guard.loop, 'time', return_value=start+4*outbound.STALL_SECONDS):
            guard.check()
        transport.abort.assert_called_once()
        self.assertIsNone(sess._output_guard)

    async def test_new_frames_without_any_drain_cannot_keep_stalled_socket_alive(self):
        import server
        sess, transport = self.peer(outbound.SOFT_LIMIT+100)
        def enqueue(data):
            transport.get_write_buffer_size.return_value += len(data)
        sess.writer.write = enqueue
        outbound.observe(sess)
        guard = sess._output_guard
        guard.timer.cancel()
        for _ in range(10):
            server.Session._send(sess, 'faHit', dict(id=1, dmg=10))
        with patch.object(guard.loop, 'time', return_value=guard.progress_at+outbound.STALL_SECONDS):
            guard.check()
        transport.abort.assert_called_once()
        self.assertIsNone(sess._output_guard)

    async def test_hard_limit_is_bounded_even_while_an_owner_keeps_sending(self):
        sess, transport = self.peer(outbound.HARD_LIMIT)
        outbound.observe(sess)
        outbound.observe(sess)
        transport.abort.assert_called_once()
        self.assertIsNone(getattr(sess, '_output_guard', None))

    async def test_reconnect_and_closed_owner_cannot_abort_a_replacement_writer(self):
        for closed in (False, True):
            sess, transport = self.peer(outbound.SOFT_LIMIT)
            outbound.observe(sess)
            guard = sess._output_guard
            guard.timer.cancel()
            if closed:
                sess.closed = True
            else:
                sess.writer = NS(transport=Mock(),is_closing=lambda:False)
            guard.check()
            transport.abort.assert_not_called()
            self.assertIsNone(sess._output_guard)
            self.assertIsNone(guard.sess)

    async def test_cancel_releases_owner_and_writer_and_is_idempotent(self):
        sess, transport = self.peer(outbound.SOFT_LIMIT)
        outbound.observe(sess)
        guard = sess._output_guard
        timer = guard.timer
        outbound.cancel(sess)
        outbound.cancel(sess)
        self.assertTrue(timer.cancelled())
        self.assertIsNone(guard.sess)
        self.assertIsNone(guard.writer)
        guard.check()

    async def test_native_close_cannot_retain_an_unread_buffer_until_the_os_timeout(self):
        admitted = asyncio.get_running_loop().create_future()
        listener = await asyncio.start_server(lambda r,w:admitted.set_result(w),'127.0.0.1',0)
        client = writer = None
        try:
            _, client = await asyncio.open_connection('127.0.0.1',listener.sockets[0].getsockname()[1])
            writer = await admitted
            client.get_extra_info('socket').setsockopt(socket.SOL_SOCKET,socket.SO_RCVBUF,4096)
            writer.get_extra_info('socket').setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,8192)
            client.transport.pause_reading()
            for _ in range(128):
                writer.write(b'x'*(64*1024))
                await asyncio.sleep(.001)
                if writer.transport.get_write_buffer_size() >= outbound.SOFT_LIMIT:
                    break
            self.assertGreater(writer.transport.get_write_buffer_size(),0)
            with patch.object(outbound,'CLOSE_SECONDS',.01):
                outbound.close_writer(writer)
                waiter = writer._lava_close_waiter
                outbound.close_writer(writer)
                self.assertIs(writer._lava_close_waiter,waiter)
                await asyncio.wait_for(writer.wait_closed(),2)
            await asyncio.sleep(0)
            self.assertEqual(writer.transport.get_write_buffer_size(),0)
            self.assertIsNone(writer._lava_close_waiter)
        finally:
            for peer in (client,writer):
                if peer is not None:
                    peer.transport.abort()
            listener.close()
            await listener.wait_closed()


if __name__ == '__main__':
    run_cases(Outbound)
