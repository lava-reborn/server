"""Bounded packet logging keeps history and credentials out of the log."""
import asyncio
import io
import logging
import unittest
from unittest.mock import patch
import packetlog
from testkit import run_cases


class PacketLog(unittest.TestCase):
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
