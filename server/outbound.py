"""Bound the native transport of a receiver that no longer reads its socket."""
import asyncio
import logging

SOFT_LIMIT = 512 * 1024
HARD_LIMIT = 8 * 1024 * 1024
STALL_SECONDS = 30
CHECK_SECONDS = 1
CLOSE_SECONDS = 5
log = logging.getLogger('lava')


def cancel(sess):
    guard = getattr(sess, '_output_guard', None)
    if guard is not None:
        guard.cancel()
        sess._output_guard = None


def close_writer(writer):
    writer.close()
    if (isinstance(writer, asyncio.StreamWriter) and writer.transport.get_write_buffer_size()
            and getattr(writer, '_lava_close_waiter', None) is None):
        # A closed Session must not leave an unread TCP buffer alive for the
        # OS timeout. The waiter holds only this transport, never its owner.
        writer._lava_close_waiter = asyncio.get_running_loop().create_task(_finish_close(writer))


async def _finish_close(writer):
    timer = asyncio.get_running_loop().call_later(CLOSE_SECONDS, writer.transport.abort)
    try:
        await writer.wait_closed()
    except OSError:
        pass
    finally:
        timer.cancel()
        writer._lava_close_waiter = None


def abort(sess, writer, size):
    # Do not close the Session from a broadcast: its native read/finally
    # retains an ordinary disconnected body and cleans up outside the fanout.
    if sess.writer is not writer or getattr(sess, '_failed_fanout_writer', None) is writer:
        return
    sess._failed_fanout_writer = writer
    cancel(sess)
    log.warning('outbound receiver stalled: character=%s queued_bytes=%s', sess.char_id, size)
    writer.transport.abort()


def observe(sess, written=0):
    writer = sess.writer
    transport = getattr(writer, 'transport', None)
    if transport is None:
        return
    guard = getattr(sess, '_output_guard', None)
    if guard is not None and guard.writer is not writer:
        cancel(sess)
        guard = None
    size = transport.get_write_buffer_size()
    if not isinstance(size, int):
        return
    if guard is not None:
        guard.written += written
    if size >= HARD_LIMIT:
        abort(sess, writer, size)
    elif size >= SOFT_LIMIT and guard is None:
        sess._output_guard = Guard(sess, size)


class Guard:
    def __init__(self, sess, size):
        self.sess, self.writer = sess, sess.writer
        self.loop = asyncio.get_running_loop()
        self.size, self.progress_at = size, self.loop.time()
        self.written = 0
        self.timer = self.loop.call_later(CHECK_SECONDS, self.check)

    def cancel(self):
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None
        self.sess = self.writer = None

    def check(self):
        self.timer = None
        sess, writer = self.sess, self.writer
        if sess is None:
            return
        if sess.closed or sess.writer is not writer or writer.is_closing():
            if getattr(sess, '_output_guard', None) is self:
                sess._output_guard = None
            self.cancel()
            return
        size = writer.transport.get_write_buffer_size()
        if size < SOFT_LIMIT:
            cancel(sess)
            return
        instant = self.loop.time()
        # A steady backlog can still drain while new frames replenish it.
        # Count accepted writes only inside this guard, resetting each check.
        if size < self.size + self.written:
            self.progress_at = instant
        self.written = 0
        self.size = size
        if size >= HARD_LIMIT or instant - self.progress_at >= STALL_SECONDS:
            abort(sess, writer, size)
            return
        self.timer = self.loop.call_later(CHECK_SECONDS, self.check)
