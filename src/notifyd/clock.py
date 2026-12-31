"""Timers for the manager: GLib's, and ones that go by the wall clock."""

import time

WALL_CHECK_MS = 60_000   # a wall-clock timer looks at the clock this often (a suspend moves it on)
MAX_TIMED = 30 * 86400   # s: the longest timed pause or mode (GLib timers end at about 49 days)
MIN_RESUME_MS = 1000   # a notification left by the pointer stays at least this long


def _span(seconds):
    """SECONDS as a short duration: 90 -> 1m30s, 3600 -> 1h."""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return ''.join(f'{v}{u}' for v, u in ((hours, 'h'), (minutes, 'm'), (secs, 's')) if v) or '0s'


def ago(seconds):
    """SECONDS since something as the center shows it: now, 5 min ago, 3 h ago, 2 d ago."""
    minutes = int(max(seconds, 0) // 60)
    if minutes < 1:
        return 'now'
    if minutes < 60:
        return f'{minutes} min ago'
    if minutes < 24 * 60:
        return f'{minutes // 60} h ago'
    return f'{minutes // (24 * 60)} d ago'


class GLibScheduler:
    def __init__(self):
        from gi.repository import GLib
        self.GLib = GLib

    def now(self):
        return time.monotonic() * 1000

    def call_later(self, ms, fn):
        def fire():
            fn()
            return False
        return self.GLib.timeout_add(max(int(ms), 0), fire)

    def cancel(self, handle):
        source = self.GLib.main_context_default().find_source_by_id(handle)
        if source and not source.is_destroyed():
            source.destroy()


class WallTimer:
    """Calls FN at UNTIL (wall-clock time). GLib's timers stop while the machine sleeps, so one long timer
    would fire that much late: this looks at the clock again at least every WALL_CHECK_MS. It also fires
    once the time there was to wait has run, so a clock set back does not put the end off."""

    def __init__(self, scheduler, until, fn):
        self.scheduler, self.until, self.fn = scheduler, until, fn
        self.deadline = scheduler.now() + max(until - time.time(), 0) * 1000
        self._wait()

    def _wait(self):
        left = min((self.until - time.time()) * 1000, self.deadline - self.scheduler.now())
        self.handle = self.scheduler.call_later(min(max(left, 0), WALL_CHECK_MS), self._check)

    def _check(self):
        self.handle = None
        if time.time() >= self.until or self.scheduler.now() >= self.deadline:
            self.fn()
        else:
            self._wait()

    def cancel(self):
        if self.handle is not None:
            self.scheduler.cancel(self.handle)
            self.handle = None
