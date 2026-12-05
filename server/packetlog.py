"""Keep administrative packet history at INFO with bounded batched console I/O.

No background thread, dropped packets or network backpressure policy. The
short-lived buffer is flushed on size, time and normal logging shutdown.
Financial/error loggers retain their existing synchronous handlers.
"""
import asyncio
import logging

log = logging.getLogger('lava.traffic')
SECRET_KEYS = frozenset(('hash', 'password', 'passwd', 'credential', 'token', 'secret'))


def redact(params):
    return {key: '<hidden>' if key.lower() in SECRET_KEYS else value for key, value in params.items()}


def incoming(command, params):
    if log.isEnabledFor(logging.INFO):
        log.info('  C->S  %s %s', command, redact(params))


def outgoing(command, params, data):
    if log.isEnabledFor(logging.INFO):
        if any(key.lower() in SECRET_KEYS for key in params):
            log.info('  S->C  %s %s', command, redact(params))
        else:
            log.info('  S->C  %s', data[:-1].decode('utf-8', 'replace'))


class BatchStream(logging.Handler):
    """The ordinary StreamHandler's formatting/filters, fewer writes/flushes."""
    max_records = 256
    max_chars = 256 * 1024
    delay = .02

    def __init__(self, sink):
        super().__init__(sink.level)
        self.sink = sink
        self.pending = []
        self.chars = 0
        self.timer = None

    def emit(self, record):
        if not self.sink.filter(record):
            return
        try:
            line = self.sink.format(record) + self.sink.terminator
            if self.pending and self.chars + len(line) > self.max_chars:
                self.flush()
            self.pending.append(line)
            self.chars += len(line)
            if len(self.pending) >= self.max_records or self.chars >= self.max_chars:
                self.flush()
            elif self.timer is None:
                try:
                    self.timer = asyncio.get_running_loop().call_later(self.delay, self.flush)
                except RuntimeError:
                    self.flush()
        except Exception:
            self.handleError(record)

    def flush(self):
        self.acquire()
        try:
            if self.timer is not None:
                self.timer.cancel()
                self.timer = None
            if not self.pending:
                return
            payload = ''.join(self.pending)
            # Retain the buffer if a write fails; shutdown can retry it.
            self.sink.acquire()
            try:
                self.sink.stream.write(payload)
                self.sink.flush()
            finally:
                self.sink.release()
            self.pending.clear()
            self.chars = 0
        finally:
            self.release()

    def close(self):
        try:
            self.flush()
        finally:
            super().close()


def configure():
    """Called once after ordinary startup logging has installed its sinks."""
    if log.handlers:
        return
    for handler in logging.getLogger().handlers:
        log.addHandler(BatchStream(handler) if type(handler) is logging.StreamHandler else handler)
    log.propagate = not bool(log.handlers)
