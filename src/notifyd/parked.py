"""Open notifications that are off the screen: snoozed until a time, hidden (one, or an app's), or left open
in the center after their time (on-expire: hide)."""

import time

from notifyd.clock import MAX_TIMED, MIN_RESUME_MS, WallTimer, _span
from notifyd.images import IMAGE_HINTS
from notifyd.model import EXPIRED

# on-expire: hide keeps this many open, for this long; then the oldest really close
MAX_EXPIRED, EXPIRED_KEPT = 50, 24 * 3600   # s
MAX_EXPIRED_BYTES = 64 * 1024 * 1024        # of the pictures their senders sent with them


def _image_bytes(n):
    """How much memory the pixels sent with N take."""
    return sum(len(data[6]) for data in map(n.hints.get, IMAGE_HINTS)
               if isinstance(data, (tuple, list)) and len(data) == 7 and hasattr(data[6], '__len__'))


class ParkedMixin:
    """The part of Manager that snoozes and hides."""

    def _keep_expired(self, n):
        """N's time is up and its on-expire is hide: off the screen, but open (its actions and reply work in the
        center) and counted as missed, until it is closed, replaced, or among the oldest past the limits."""
        nid = n.id
        self._cancel_timer(nid)
        self.hovered.pop(nid, None)
        self._end_hide_timer(nid)
        shown = nid in self.displayed
        for queue in (self.displayed, self.hidden):
            if nid in queue:
                queue.remove(nid)
        if shown:
            self._render('close', nid, nid)
        self.expired[nid] = WallTimer(self.scheduler, time.time() + EXPIRED_KEPT, lambda: self.close(nid, EXPIRED))
        n.expired_at = time.time()
        self.missed += 1
        self.log.emit('hidden', n, reason='its time is up; open in the center')
        self._save_state()
        while len(self.expired) > 1 and (
                len(self.expired) > MAX_EXPIRED
                or sum(_image_bytes(self.active[i]) for i in self.expired) > MAX_EXPIRED_BYTES):
            self.close(next(iter(self.expired)), EXPIRED)
        self._fill_waiting()
        self._waiting_changed()

    def _drop_expired(self, nid):
        """NID is no longer one of those left open after their time; whether it was."""
        timer = self.expired.pop(nid, None)
        if timer is not None:
            timer.cancel()
        return timer is not None

    def snooze(self, nid, seconds=0):
        """Hide open notification NID for SECONDS (0: snooze-default) and show it again then, as itself:
        it stays open, so its sender's actions still work. Snoozing it again moves its time. False when
        NID is not open."""
        seconds = seconds or self.config.settings['snooze-default'] / 1000
        if not 0 < seconds <= MAX_TIMED:
            raise ValueError(f'snooze: at most {MAX_TIMED // 86400} days')
        n = self.active.get(nid)
        if n is None:
            return False
        self._cancel_timer(nid)
        self.hovered.pop(nid, None)
        shown = nid in self.displayed
        for queue in (self.displayed, self.waiting, self.held_back, self.deferred, self.hidden):
            if nid in queue:
                queue.remove(nid)
        if shown:
            self._render('close', nid, nid)
        self._unpark(nid)
        self._drop_expired(nid)
        self._park(n, time.time() + seconds)
        self.log.emit('snoozed', n, reason=f'for {_span(seconds)}')
        self._fill_waiting()
        self._waiting_changed()
        return True

    def _park(self, n, until):
        self.snoozed[n.id] = (WallTimer(self.scheduler, until, lambda: self._wake(n.id)), until)
        self._save_state()

    def _unpark(self, nid):
        entry = self.snoozed.pop(nid, None)
        if entry is not None:
            entry[0].cancel()

    def _wake(self, nid):
        """NID's snooze is over: it comes back as a new arrival would (held back while paused)."""
        if self.snoozed.pop(nid, None) is None:
            return
        n = self.active.get(nid)
        if n is None:
            return
        self._hold_or_place(n)
        self._save_state()

    def unsnooze(self, nid=None):
        """End NID's snooze (None: every one) now; how many ended."""
        ids = [i for i in self.snoozed if nid is None or i == nid]
        for i in ids:
            self.snoozed[i][0].cancel()
            self._wake(i)
        return len(ids)

    def _restore_snoozed(self, records):
        """Snoozed ones from the state file: hidden again until their time (new ids, as held ones get)."""
        for record in records if isinstance(records, list) else []:
            until = record.get('until') if isinstance(record, dict) else None
            if not isinstance(until, (int, float)):
                continue
            # one whose time came while notifyd was down shows now, as a new arrival
            self.snooze_restore = until if until > time.time() else None
            try:
                self._restore_record(record, 'snoozed')
            finally:
                self.snooze_restore = None

    def _hidden_record(self, n):
        """Hidden N for the state file, with its id: its sender may go on updating it by that."""
        timer = self.hide_timers.get(n.id)
        return {**self._held_record(n), 'id': n.id, 'hidden_at': n.hidden_at, 'until': timer[1] if timer else None}

    def _restore_hidden(self, records):
        """Hidden ones from the state file: hidden again, those hidden for a while until their time."""
        def number(value):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        for record in records if isinstance(records, list) else []:
            if not isinstance(record, dict):
                continue
            until = record.get('until') if number(record.get('until')) else None
            # one whose time came while notifyd was down shows now, as a new arrival
            self.hidden_restore = until is None or until > time.time()
            try:
                nid = self._restore_record(record, 'hidden')
            finally:
                self.hidden_restore = False
            if nid in self.hidden:
                self.active[nid].hidden_at = record['hidden_at'] if number(record.get('hidden_at')) else 0
                if until is not None:
                    self._hide_until(nid, until)
        if records:
            self._save_state()                    # they are open again: after a crash open.json has them

    def _app_hidden(self, n):
        sent = n.sent.get('app', n.app)           # a rule may have rewritten the name: either one counts
        return any(app.casefold() in (n.app.casefold(), sent.casefold()) for app in self.hidden_apps)

    def _park_hidden(self, n, reason=None, ms=None):
        """N, open and in no queue, hidden: its clock runs on (for MS, else its timeout)."""
        self._end_hide_timer(n.id)
        self.hidden.append(n.id)
        self._start_timer(n, ms)
        self.log.emit('hidden', n, **({'reason': reason} if reason else {}))

    def _hide_until(self, key, until):
        """Unhide KEY (an id, or an app's casefolded name) at UNTIL, wall-clock time."""
        self._end_hide_timer(key)

        def over():
            self.hide_timers.pop(key, None)
            if isinstance(key, str):
                self.unhide_app(key, asked=False)
            elif key in self.hidden:
                self.unhide(key, asked=False)
        self.hide_timers[key] = (WallTimer(self.scheduler, until, over), until)

    def _end_hide_timer(self, key):
        found = self.hide_timers.pop(key, None)
        if found is not None:
            found[0].cancel()

    @staticmethod
    def _check_hide(seconds):
        if seconds and not 0 < seconds <= MAX_TIMED:
            raise ValueError(f'hide --for: at most {MAX_TIMED // 86400} days')

    def hide(self, nid, seconds=None):
        """Take open notification NID off the screen and leave it open: updates and replacements of it stay
        hidden too (one that turns critical shows), until unhide(), SECONDS from now or its time is up. False
        when NID is not open."""
        self._check_hide(seconds)
        n = self.active.get(nid)
        if n is None:
            return False
        self.mode_skips.discard(nid)              # hidden by hand: the end of a mode does not bring it back
        if nid in self.hidden:
            self._end_hide_timer(nid)
            if seconds:
                self._hide_until(nid, time.time() + seconds)
            return True
        if nid in self.expired and not seconds:   # off the screen already
            return True
        self._drop_expired(nid)
        timer = self._cancel_timer(nid)
        left = max(timer[1] - self.scheduler.now(), 0) if timer else 0
        left = max(left, self.hovered.pop(nid, 0))
        shown, snoozed = nid in self.displayed, nid in self.snoozed
        self._unpark(nid)
        held = snoozed or nid in self.held_back
        for queue in (self.displayed, self.waiting, self.held_back, self.deferred):
            if nid in queue:
                queue.remove(nid)
        if shown:
            self._render('close', nid, nid)
        n.hidden_at = time.time()
        self._park_hidden(n, ms=max(left, MIN_RESUME_MS) if n.timeout > 0 and left else None)
        if seconds:
            self._hide_until(nid, time.time() + seconds)
        if held:
            self._save_state()
        self._fill_waiting()
        self._waiting_changed()
        return True

    def hide_app(self, app, seconds=None):
        """Hide APP's open notifications and the ones still to come (critical ones show) until unhide_app() or
        SECONDS from now, also over a restart. How many were open."""
        self._check_hide(seconds)
        if not app.strip():
            raise ValueError('hide: an app name is needed')
        if app.casefold() not in [a.casefold() for a in self.hidden_apps]:
            self.hidden_apps.append(app)
        self._end_hide_timer(app.casefold())
        if seconds:
            self._hide_until(app.casefold(), time.time() + seconds)
        self._save_state()
        ids = [nid for nid, n in self.active.items()
               if nid not in self.hidden and nid not in self.expired and self._app_hidden(n)
               and app.casefold() in (n.app.casefold(), n.sent.get('app', n.app).casefold())]
        for nid in ids:
            self.hide(nid)
        self.log.emit('hidden', message=f'app {app}' + (f' for {_span(seconds)}' if seconds else ''))
        return len(ids)

    def unhide(self, nid=None, asked=True):
        """Show hidden notification NID again (None: every one, and no app stays hidden), as a new arrival;
        how many came back. By its id also one left open after its time (on-expire: hide).
        ASKED for by hand they show although paused; when a time or a mode ends they do not."""
        self.mode_skips = self.mode_skips - {nid} if nid is not None else set()
        if nid is not None and self._drop_expired(nid):
            self.log.emit('unhidden', self.active[nid])
            self._hold_or_place(self.active[nid], asked)
            return 1
        ids = [i for i in self.hidden if nid is None or i == nid]
        if nid is None and self.hidden_apps:
            for app in self.hidden_apps:
                self._end_hide_timer(app.casefold())
            self.hidden_apps = []
            self._save_state()
            self.log.emit('unhidden', message='every app')
        for i in ids:
            self.hidden.remove(i)
            self._end_hide_timer(i)
            self._cancel_timer(i)                 # its time starts again once it shows
            n = self.active[i]
            self.log.emit('unhidden', n)
            self._hold_or_place(n, asked)
        if self.held_back:
            self._save_state()
        return len(ids)

    def hidden_until(self):
        """The apps hidden for a while: casefolded name -> when they show again."""
        return {key: until for key, (_timer, until) in self.hide_timers.items() if isinstance(key, str)}

    def unhide_app(self, app, asked=True):
        """APP's notifications show again, the hidden ones now; how many came back, None when neither the app
        nor one of its notifications was hidden."""
        name = app.casefold()
        ids = [i for i in self.hidden if name in (self.active[i].app.casefold(),
                                                  self.active[i].sent.get('app', '').casefold())]
        was = [a for a in self.hidden_apps if a.casefold() == name]
        if not was and not ids:
            return None
        self.hidden_apps = [a for a in self.hidden_apps if a not in was]
        self._end_hide_timer(name)
        for i in ids:
            self.unhide(i, asked)
        self._save_state()
        self.log.emit('unhidden', message=f'app {app}')
        return len(ids)
