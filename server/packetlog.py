"""Keep administrative packet history at INFO with bounded batched console I/O.

No background thread, dropped packets or network backpressure policy. The
short-lived buffer is flushed on size, time and normal logging shutdown.
Financial/error loggers retain their existing synchronous handlers.
"""
import asyncio
import logging
import re
import time
from types import SimpleNamespace

log = logging.getLogger('lava.traffic')
SECRET_KEYS = frozenset(('hash', 'password', 'passwd', 'credential', 'token', 'secret'))
COMMAND = re.compile(rb'^([A-Za-z_][A-Za-z_0-9]{0,31});')
SHOT_COMMANDS = frozenset(('faShot', 'faHit', 'faWall', 'faMiss'))
COMBAT_FRAMES = SHOT_COMMANDS | {'faAim', 'usrUp', 'userMove', 'ss_obj_move'}


class MalformedFrame(ValueError):
    """Sanitized parser error; its traceback keeps source positions, not values."""


def malformed(raw, error):
    command = COMMAND.match(raw[:64])
    name = command[1].decode('ascii') if command else '<unknown>'
    logging.getLogger('lava').error(
        '  bad frame command=%s bytes=%s parser=%s', name, len(raw), type(error).__name__,
        exc_info=(MalformedFrame, MalformedFrame(type(error).__name__), error.__traceback__))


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
            if command in COMBAT_FRAMES:
                stream = _combat_stream()
                if stream is not None:
                    stream.write_shots(((command, params, data),))
                    return
            log.info('  S->C  %s', data[:-1].decode('utf-8', 'replace'))


def _combat_stream():
    handlers = [h for h in log.handlers if h.level <= logging.INFO]
    if (len(handlers) == 1 and type(handlers[0]) is BatchStream
            and handlers[0].standard_format()):
        return handlers[0]
    return None


def outgoing_shots(parts):
    """Keep one line per frame, even when the socket gets a single write."""
    stream = _combat_stream()
    if stream is not None:
        if not log.isEnabledFor(logging.INFO):
            return
        if all(cmd in SHOT_COMMANDS and not any(k.lower() in SECRET_KEYS for k in params)
               for cmd, params, _ in parts):
            stream.write_shots(parts)
            return
    for command, params, data in parts:
        outgoing(command, params, data)


class BatchStream(logging.Handler):
    """The ordinary StreamHandler's formatting/filters, fewer writes/flushes."""
    max_records = 256
    max_chars = 256 * 1024
    delay = .02

    def __init__(self, sink):
        super().__init__(sink.level)
        self.sink = sink
        self._stamp = None
        self._prefix = None
        self.pending = []
        self.chars = 0
        self.timer = None

    def standard_format(self):
        sink = self.sink
        fmt = sink.formatter
        return (not log.propagate and not log.filters
                and logging.getLogRecordFactory() is logging.LogRecord
                and not self.filters and type(sink) is logging.StreamHandler
                and all(type(f) is FlushBefore for f in sink.filters)
                and type(fmt) is logging.Formatter
                and getattr(fmt, '_fmt', None) == '%(asctime)s %(message)s')

    def write_shots(self, parts):
        # The default console only uses time and message. Reuse its timestamp
        # within a millisecond, retaining the same lock, buffer and flush order.
        self.acquire()
        try:
            for _, _, data in parts:
                try:
                    ms = time.time_ns() // 1_000_000
                    fmt = self.sink.formatter
                    # One broadcast invokes write_shots separately for each viewer.
                    # Retain only the formatted timestamp, never a packet or its fields.
                    stamp = (ms, fmt, fmt.datefmt, fmt.default_time_format,
                             fmt.default_msec_format, fmt.converter)
                    if self._stamp != stamp:
                        clock = SimpleNamespace(created=ms / 1000, msecs=ms % 1000)
                        self._prefix = fmt.formatTime(clock, fmt.datefmt) + '   S->C  '
                        self._stamp = stamp
                    self._append(self._prefix + data[:-1].decode('utf-8', 'replace') + self.sink.terminator)
                except Exception:
                    self.handleError(logging.LogRecord(log.name, logging.INFO, __file__, 0,
                                                       'writing grouped shot', (), None))
        finally:
            self.release()

    def emit(self, record):
        if not self.sink.filter(record):
            return
        try:
            self._append(self.sink.format(record) + self.sink.terminator)
        except Exception:
            self.handleError(record)

    def _append(self, line):
        if self.pending and (len(self.pending) >= self.max_records
                             or self.chars + len(line) > self.max_chars):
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


class FlushBefore(logging.Filter):
    """Keep administrative/financial messages after the packets that caused them."""
    def __init__(self, batch):
        super().__init__()
        self.batch = batch

    def filter(self, record):
        if record.name != log.name:
            try:
                self.batch.flush()
            except OSError:
                # The ordinary StreamHandler reports its own sink failure;
                # a diagnostic filter must never abort a game command.
                pass
        return True


def configure():
    """Called once after ordinary startup logging has installed its sinks."""
    if log.handlers:
        return
    for handler in logging.getLogger().handlers:
        if type(handler) is logging.StreamHandler:
            batch = BatchStream(handler)
            handler.addFilter(FlushBefore(batch))
            log.addHandler(batch)
        else:
            log.addHandler(handler)
    log.propagate = not bool(log.handlers)
