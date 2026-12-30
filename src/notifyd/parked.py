"""Open notifications that are off the screen: snoozed until a time, or hidden (one, or an app's)."""

import time

from notifyd.clock import MAX_TIMED, MIN_RESUME_MS, WallTimer, _span


class ParkedMixin:
    """The part of Manager that snoozes and hides."""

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
                self.unhide_app(key)
            elif key in self.hidden:
                self.unhide(key)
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
        if nid in self.hidden:
            self._end_hide_timer(nid)
            if seconds:
                self._hide_until(nid, time.time() + seconds)
            return True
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
        ids = [nid for nid, n in self.active.items() if nid not in self.hidden and self._app_hidden(n)
               and app.casefold() in (n.app.casefold(), n.sent.get('app', n.app).casefold())]
        for nid in ids:
            self.hide(nid)
        self.log.emit('hidden', message=f'app {app}' + (f' for {_span(seconds)}' if seconds else ''))
        return len(ids)

    def unhide(self, nid=None):
        """Show hidden notification NID again (None: every one, and no app stays hidden), as a new arrival;
        how many came back."""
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
            self._hold_or_place(n)
        if self.held_back:
            self._save_state()
        return len(ids)

    def hidden_until(self):
        """The apps hidden for a while: casefolded name -> when they show again."""
        return {key: until for key, (_timer, until) in self.hide_timers.items() if isinstance(key, str)}

    def unhide_app(self, app):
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
            self.unhide(i)
        self._save_state()
        self.log.emit('unhidden', message=f'app {app}')
        return len(ids)
