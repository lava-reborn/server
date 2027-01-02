"""Bounded packet logging keeps history and credentials out of the log."""
import asyncio
import io
import logging
import unittest
from unittest.mock import patch
import packetlog
from testkit import run_cases


class PacketLog(unittest.TestCase):
    def setUp(self):
        # Combat fixtures can silence logging globally when collected together.
        self.addCleanup(logging.disable, logging.root.manager.disable)
        logging.disable(logging.NOTSET)
        for logger in (logging.getLogger('lava'), packetlog.log):
            self.enterContext(patch.object(logger, 'disabled', False))

    def shot_stream(self):
        stream = io.StringIO()
        sink = logging.StreamHandler(stream)
        sink.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        batch = packetlog.BatchStream(sink)
        sink.addFilter(packetlog.FlushBefore(batch))
        self.addCleanup(batch.close)
        logger = packetlog.log
        self.enterContext(patch.object(logger, 'handlers', [batch, logging.NullHandler(logging.WARNING)]))
        self.enterContext(patch.object(logger, 'propagate', False))
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.INFO)
        return stream, batch

    def test_individual_combat_frames_use_the_same_ordered_console_path(self):
        stream, batch = self.shot_stream()
        names = ('userMove', 'faAim', 'faShot', 'faHit', 'faMiss', 'faWall', 'usrUp', 'ss_obj_move')
        with patch.object(packetlog.log, 'info', side_effect=AssertionError):
            for name in names:
                packetlog.outgoing(name, {'id': 42}, (name + ';id=42;\0').encode())
        self.assertEqual([line.split('   S->C  ')[1] for line in stream.getvalue().splitlines()],
                         [name + ';id=42;' for name in names])
        self.assertNotIn('usrUp', packetlog.SHOT_COMMANDS)
        with patch.object(batch.sink, 'filters', [lambda record: False]):
            packetlog.outgoing('usrUp', {}, b'usrUp;hidden;\0')
        self.assertEqual(len(stream.getvalue().splitlines()), len(names))

    def test_aim_keeps_console_format_filters_and_redaction(self):
        stream, batch = self.shot_stream()
        frame = b'faAim;id=1;num_shots=9;\0'
        with patch.object(packetlog.log, 'info', side_effect=AssertionError):
            packetlog.outgoing('faAim', {'id': 1, 'num_shots': 9}, frame)
        self.assertTrue(stream.getvalue().endswith('   S->C  faAim;id=1;num_shots=9;\n'))
        with patch.object(batch.sink, 'filters', [lambda record: False]):
            packetlog.outgoing('faAim', {}, frame)
        packetlog.outgoing('faAim', {'token': 'private'}, b'faAim;token=private;\0')
        self.assertEqual(len(stream.getvalue().splitlines()), 2)
        self.assertNotIn('private', stream.getvalue())
        self.assertIn('<hidden>', stream.getvalue())

    def test_single_frame_calls_reuse_timestamp_but_never_payload_or_new_format(self):
        stream, batch = self.shot_stream()
        fmt = batch.sink.formatter

        async def scenario():
            with patch.object(fmt, 'formatTime', wraps=fmt.formatTime) as formatted, \
                    patch('time.time_ns', return_value=1700000000123000000):
                for i in range(100):
                    packetlog.outgoing('usrUp', {'id': i}, ('usrUp;id=%d;\0' % i).encode())
                self.assertEqual(formatted.call_count, 1)
                fmt.datefmt = 'changed-%S'
                packetlog.outgoing('faShot', {}, b'faShot;id=0;\0')
                self.assertEqual(formatted.call_count, 2)
                batch.flush()
        asyncio.run(scenario())
        lines = stream.getvalue().splitlines()
        self.assertEqual([x.split('   S->C  ')[1] for x in lines[:-1]],
                         ['usrUp;id=%d;' % i for i in range(100)])
        self.assertTrue(lines[-1].startswith('changed-'))

    def test_grouped_shots_match_console_across_millisecond_and_flush_boundaries(self):
        stream, batch = self.shot_stream()
        parts = [(cmd, {'id': i}, ('%s;id=%d;\0' % (cmd, i)).encode())
                 for i, cmd in enumerate(('faShot', 'faHit', 'faWall', 'faMiss') * 75)]
        times = [1700000000999 + i // 10 for i in range(len(parts))]

        async def scenario():
            for ms, part in zip(times, parts):
                with patch('time.time_ns', return_value=ms * 1000000), \
                        patch('time.time', return_value=(ms + .5) / 1000):
                    packetlog.outgoing(*part)
            batch.flush()
            expected = stream.getvalue()
            stream.seek(0)
            stream.truncate()
            with patch('time.time_ns', side_effect=[ms * 1000000 for ms in times]), \
                    patch.object(packetlog.log, 'info', side_effect=AssertionError):
                packetlog.outgoing_shots(parts)
            self.assertEqual(len(batch.pending), len(parts) - batch.max_records)
            self.assertIsNotNone(batch.timer)
            batch.sink.handle(logging.LogRecord('lava', logging.WARNING, '', 0, 'audit', (), None))
            self.assertTrue(stream.getvalue().startswith(expected))
            self.assertEqual(len(stream.getvalue().splitlines()), len(parts) + 1)
            self.assertTrue(stream.getvalue().endswith('audit\n'))
            self.assertIsNone(batch.timer)
        asyncio.run(scenario())

    def test_grouped_shots_honor_filters_extra_handlers_and_secrets(self):
        stream, batch = self.shot_stream()
        parts = [('faShot', {}, b'faShot;id=1;\0')]
        for target in (packetlog.log, batch, batch.sink):
            with patch.object(target, 'filters', [lambda r: False]):
                packetlog.outgoing_shots(parts)
        self.assertEqual(stream.getvalue(), '')
        other = io.StringIO()
        with patch.object(packetlog.log, 'handlers', [batch, logging.StreamHandler(other)]):
            packetlog.outgoing_shots(parts)
        self.assertIn('faShot;id=1;', other.getvalue())
        batch.sink.setFormatter(logging.Formatter('custom %(message)s'))
        packetlog.outgoing_shots(parts)
        self.assertIn('custom   S->C  faShot;id=1;', stream.getvalue())
        batch.sink.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
        packetlog.outgoing_shots([('faHit', {'token': 'private'}, b'faHit;token=private;\0')])
        self.assertNotIn('private', stream.getvalue())
        self.assertIn('<hidden>', stream.getvalue())
        packetlog.log.setLevel(logging.WARNING)
        packetlog.outgoing_shots([('faShot', {}, object())])

    def test_grouped_shots_keep_order_after_temporary_write_error(self):
        stream, batch = self.shot_stream()
        batch.max_chars = 1
        parts = [('faShot', {}, b'faShot;status=1;\0'), ('faShot', {}, b'faShot;status=0;\0')]
        write = stream.write
        calls = []

        def fail_once(text):
            calls.append(text)
            if len(calls) == 1:
                raise OSError('temporary')
            return write(text)

        with patch.object(stream, 'write', fail_once), patch.object(batch, 'handleError') as error:
            packetlog.outgoing_shots(parts)
            error.assert_called_once()
        self.assertEqual([line.split('S->C  ')[1] for line in stream.getvalue().splitlines()],
                         ['faShot;status=1;', 'faShot;status=0;'])
        self.assertFalse(batch.pending)

    def test_batched_records_are_ordered_complete_and_flushed_on_close(self):
        async def scenario():
            stream = io.StringIO()
            handler = packetlog.BatchStream(logging.StreamHandler(stream))
            for i in range(1000):
                handler.handle(logging.LogRecord('traffic', logging.INFO, '', 0, 'packet %s', (i,), None))
                self.assertLess(len(handler.pending), handler.max_records)
            handler.flush()
            self.assertEqual(stream.getvalue().splitlines(), ['packet %d' % i for i in range(1000)])
            self.assertIsNone(handler.timer)
            handler.close()
        asyncio.run(scenario())

    def test_time_flush_and_disabled_info_skip_decoding(self):
        async def scenario():
            stream = io.StringIO()
            handler = packetlog.BatchStream(logging.StreamHandler(stream))
            handler.delay = 0
            handler.handle(logging.LogRecord('traffic', logging.INFO, '', 0, 'retained', (), None))
            await asyncio.sleep(.001)
            self.assertEqual(stream.getvalue(), 'retained\n')
            handler.close()
        asyncio.run(scenario())
        with patch.object(packetlog.log, 'isEnabledFor', return_value=False):
            packetlog.outgoing('anything', {}, object())

    def test_important_log_flushes_the_packets_that_preceded_it(self):
        async def scenario():
            stream=io.StringIO()
            sink=logging.StreamHandler(stream)
            batch=packetlog.BatchStream(sink)
            sink.addFilter(packetlog.FlushBefore(batch))
            batch.handle(logging.LogRecord(packetlog.log.name,logging.INFO,'',0,'packet',(),None))
            sink.handle(logging.LogRecord('lava',logging.INFO,'',0,'financial audit',(),None))
            self.assertEqual(stream.getvalue().splitlines(),['packet','financial audit'])
            batch.close()
        asyncio.run(scenario())

    def test_login_digest_is_hidden_without_changing_original_params(self):
        params = dict(hash='never-log-this', name='Admin')
        with self.assertLogs(packetlog.log, logging.INFO) as captured:
            packetlog.incoming('login', params)
        self.assertNotIn('never-log-this', captured.output[0])
        self.assertIn('Admin', captured.output[0])
        self.assertEqual(params['hash'], 'never-log-this')

    def test_malformed_login_hides_payload_and_exception_value_but_keeps_stack(self):
        credential = 'secret-in-parser-error'
        try:
            int(credential)
        except ValueError as exc:
            with self.assertLogs('lava', logging.ERROR) as captured:
                packetlog.malformed(b'login;hash=payload-secret;', exc)
        text='\n'.join(captured.output)
        self.assertNotIn('secret-in-parser-error', text)
        self.assertNotIn('payload-secret', text)
        self.assertIn('command=login', text)
        self.assertIn('parser=ValueError', text)
        self.assertIn('Traceback', text)


if __name__ == '__main__':
    run_cases(PacketLog)
