"""One monotonic lifetime for a body whose transport has gone away."""
import asyncio
import logging


GLOBAL_DELAY = 30
NORMAL_DURATION = 180
MAX_DURATION = 600
log = logging.getLogger('lava')


def retained_on_map(sess):
    """Only a current server presence may expose an offline target for 30s.

    A stale TimerHandle/object is not a presence entitlement. The clock
    gate also covers a delayed entry callback without extending visibility.
    """
    state = getattr(sess, 'linger', None)
    return (isinstance(state, Presence) and state.sess is sess and state.current()
            and sess.on_map and state.loop.time() < state.started + GLOBAL_DELAY)


class Presence:
    def __init__(self, sess, duration=NORMAL_DURATION, *, started=None, fixed_until=None):
        self.sess = sess
        self.loop = asyncio.get_running_loop()
        self.started = self.loop.time() if started is None else started
        self.normal_until = self.started + min(duration, NORMAL_DURATION)
        self.until = self.started + MAX_DURATION
        if fixed_until is not None:
            # One deadline whether fighting or idle between waves.
            self.normal_until = self.until = min(self.until, fixed_until)
        self._cancelled = False
        self.expiry = self.loop.call_later(max(0, self.normal_until - self.loop.time()), self.normal_expiry)
        self.limit = (None if fixed_until is not None else
                      self.loop.call_later(max(0, self.until - self.loop.time()), self.finish))
        self.map_entry = (self.loop.call_later(max(0, self.started + GLOBAL_DELAY - self.loop.time()), self.enter_local)
                          if sess.on_map else None)

    def current(self):
        return not self._cancelled and self.sess.closed and self.sess.linger is self

    def cancel(self):
        self._cancelled = True
        for name in ('expiry', 'limit', 'map_entry'):
            handle = getattr(self, name)
            if handle is not None:
                handle.cancel()
                setattr(self, name, None)

    def when(self):
        """The ordinary deadline, retained for diagnostics of Session.linger."""
        return self.normal_until

    def cancelled(self):
        return self._cancelled

    def finish(self):
        if self.current():
            self.sess.close(force=True)

    def normal_expiry(self):
        # asyncio timers may run one clock-resolution early. A check before
        # the absolute deadline must not consume the sole ordinary timer.
        self.expiry = None
        self.check()
        if self.current() and self.loop.time() < self.normal_until:
            self.expiry = self.loop.call_later(
                max(.001, self.normal_until - self.loop.time()), self.normal_expiry)

    def check(self):
        if not self.current():
            return
        t = self.loop.time()
        if (t >= self.until or self.sess.combat.dead
                or t >= self.normal_until and not self.sess.presence_in_combat()):
            self.finish()

    def entered(self, *, reason='travel'):
        """Cancel map entry; transitions may shorten, never extend the lifetime."""
        if self.map_entry is not None:
            self.map_entry.cancel()
            self.map_entry = None
        if self.current():
            # A caught map presence keeps its original lifetime even over
            # peaceful ground. Location PvP permissions still apply normally.
            if not self.sess.should_linger():
                self.finish()
            else:
                if reason != 'interception':
                    # Becoming safe may shorten a presence, never extend it.
                    until = min(self.normal_until, self.started + self.sess.presence_duration())
                    if until < self.normal_until:
                        self.normal_until = until
                        if self.expiry is not None:
                            self.expiry.cancel()
                        self.expiry = self.loop.call_later(
                            max(0, until - self.loop.time()), self.normal_expiry)
                self.check()

    def enter_local(self):
        if not self.current() or not self.sess.on_map:
            return
        self.map_entry = None
        # A busy loop may deliver this callback after the absolute deadline.
        # Do not create a new room or body that has already expired.
        if self.loop.time() >= self.normal_until:
            self.check()
            return
        try:
            if not self.sess.enter_cell():
                self.finish()
        except Exception:
            log.exception('could not place disconnected character %s', self.sess.char_id)
            # The frozen map checkpoint was saved on close; never persist an
            # unaccepted local spawn. A failed placement has no retry loop.
            self.sess._failed_location_entry = True
            self.finish()
