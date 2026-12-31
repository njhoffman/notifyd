"""Do not disturb and modes: by hand, for a while, by the schedule and by inhibitors (ctl inhibit)."""

import datetime
import time

from notifyd.clock import MAX_TIMED, WallTimer, _span

REINHIBIT_WAIT = 10_000   # ms after a restart for `ctl inhibit` clients to register again


class TimedMixin:
    """The part of Manager that pauses and switches modes."""

    def pause(self, on=True, seconds=None):
        """Pause (do not disturb) or resume; SECONDS ends a pause on its own after that long. Any pause or
        resume replaces a timed one."""
        if seconds and not 0 < seconds <= MAX_TIMED:
            raise ValueError(f'pause --for: at most {MAX_TIMED // 86400} days')
        self._cancel_timer_handle('inhibit_wait')
        # a pause by hand (or the schedule) outlasts the inhibitors
        theirs, self.inhibit_paused = self.inhibit_paused, False
        if not on and self.inhibitors:            # and a resume ends them
            self.log.emit('inhibit', message=f'ended by resume: {self._inhibit_reasons()}')
            self.inhibitors.clear()
        timed = self.pause_until is not None
        self._cancel_pause_timer()
        if on and seconds:
            self._time_pause(time.time() + seconds)
        if on == self.paused:
            if timed or theirs or self.pause_until is not None:
                self._save_state()
            return self.paused
        self.paused = on
        self.log.emit('paused' if on else 'resumed', message=f'{len(self.held_back)} held back' if not on
                      else f'for {_span(seconds)}' if self.pause_until is not None else '')
        if on:                                    # what waits for room does not come out either
            for nid in [nid for nid in self.waiting if self.why_held(self.active[nid]) == 'paused']:
                self.waiting.remove(nid)
                self.held_back.append(nid)
                self.log.emit('queued', self.active[nid], reason='paused')
            self._waiting_changed()
        else:
            self._release_held()
        self._save_state()
        return self.paused

    def set_mode(self, mode, seconds=None):
        """Switch to MODE; SECONDS switches back to the mode before it after that long (the one before a
        timed mode when one is running). Any switch replaces a timed one."""
        if seconds and not 0 < seconds <= MAX_TIMED:
            raise ValueError(f'mode --for: at most {MAX_TIMED // 86400} days')
        after = self.mode_after if self.mode_until is not None else self.mode
        timed = self.mode_until is not None
        self._cancel_timer_handle('mode_timer')
        self.mode_until = self.mode_after = None
        if seconds and mode != after:
            self._time_mode(time.time() + seconds, after)
        if mode != self.mode:
            self._switch_mode(mode)
            self.log.emit('mode', message=mode + (f' for {_span(seconds)}' if self.mode_until else ''))
            self._save_state()
        elif timed or self.mode_until is not None:
            self._save_state()
        return self.mode

    def _switch_mode(self, mode):
        """MODE counts for what is open too: what its rules skip and the last mode's did not goes off the screen,
        open, until a mode that does not skip it; the rest gets its look. One hidden or shown again by hand
        since, or brought back from the history, is left as it is."""
        def skipped():
            fresh = {nid: self._resolved(n) for nid, n in self.active.items() if not n.again}
            return {nid for nid, n in fresh.items() if n is not None and n.settings.get('skip')}
        before = skipped()
        self.mode = mode
        for n in self.active.values():
            n.mode = mode
        now = skipped()
        back = [nid for nid in self.mode_skips if nid not in now]
        going = [nid for nid in self.active if nid in now - before - self.mode_skips
                 and nid not in self.hidden and nid not in self.expired]
        self.filling = False                      # or one of those waiting would show only to be hidden
        try:
            for nid in going:
                if nid not in self.snoozed and nid not in self.held_back:     # these when their time comes
                    self.hide(nid)
        finally:
            self.filling = True
        self.mode_skips = self.mode_skips.difference(back) | set(going)
        self.restyle()
        for nid in sorted(back):
            if nid in self.hidden and not self._app_hidden(self.active[nid]):
                self.unhide(nid, asked=False)

    def _check_schedule(self):
        """Open the schedule windows that are open now and have not acted on this opening yet, then look
        again when the next one opens (at least every minute: a suspend or a clock change moves time)."""
        self._cancel_timer_handle('schedule_timer')
        windows = self.config.settings.get('schedule') or []
        now_ts = time.time()
        now = datetime.datetime.fromtimestamp(now_ts)
        changed = False
        for window in windows:
            found = window.around(now)
            if found is None or self.schedule_opened.get(window.key) == found[0].timestamp():
                continue
            self.schedule_opened[window.key] = found[0].timestamp()
            changed = True
            self._open_window(window, found[1], now_ts)
        keys = {window.key for window in windows}
        for key in [k for k in self.schedule_opened if k not in keys]:
            del self.schedule_opened[key]
            changed = True
        if changed:
            self._save_state()
        if windows:
            wait = min(window.next_open(now) for window in windows).timestamp() - now_ts
            self.schedule_timer = self.scheduler.call_later(min(max(wait, 0), 60) * 1000, self._schedule_tick)

    def _schedule_tick(self):
        self.schedule_timer = None
        self._check_schedule()

    def _open_window(self, window, closes, now_ts):
        """WINDOW opened: a pause or mode until CLOSES (a datetime), as `ctl pause --for` would start
        one. A pause or mode already on with no end is left alone; a timed one that ends sooner runs on
        to the window's end."""
        seconds = closes.timestamp() - now_ts
        until = f'{closes:%H:%M}'
        if window.pause:
            if self.paused and not self.inhibit_paused and (self.pause_until is None
                                                            or self.pause_until >= closes.timestamp()):
                self.log.info(f'schedule: {window.key}: already paused')
                return
            self.log.info(f'schedule: {window.key}: do not disturb until {until}')
            self.pause(True, seconds)
        else:
            if self.mode == window.mode and (self.mode_until is None or self.mode_until >= closes.timestamp()):
                self.log.info(f'schedule: {window.key}: already in {window.mode}')
                return
            self.log.info(f'schedule: {window.key}: mode {window.mode} until {until}')
            self.set_mode(window.mode, seconds)

    def _cancel_timer_handle(self, name):
        handle = getattr(self, name)
        if handle is not None:
            if isinstance(handle, WallTimer):
                handle.cancel()
            else:
                self.scheduler.cancel(handle)
            setattr(self, name, None)

    def _cancel_pause_timer(self):
        self._cancel_timer_handle('pause_timer')
        self.pause_until = None

    def _time_pause(self, until):
        self.pause_timer = WallTimer(self.scheduler, until, self._pause_over)
        self.pause_until = until

    def _pause_over(self):
        self.pause_timer = None
        self.pause_until = None
        if self.paused and self.inhibitors:       # the timed pause ends, but an inhibitor still holds on
            self.inhibit_paused = True
            self._save_state()
        elif self.paused:
            self.pause(False)

    def inhibit(self, reason, owner=None):
        """Hold notifications back (as a pause) for REASON until uninhibit(cookie); the cookie. A pause
        already on stays as it was when the last inhibitor ends."""
        reason = str(reason or '').strip() or 'inhibit'
        owned = self.inhibit_paused or not self.paused
        self._cancel_timer_handle('inhibit_wait')
        cookie = next(self.inhibit_cookies)
        if not self.paused:
            self.pause(True)
        self.inhibitors[cookie] = (reason, owner)
        self.inhibit_paused = owned
        self.log.emit('inhibit', message=f'{reason} ({len(self.inhibitors)} holding)')
        self._save_state()
        return cookie

    def uninhibit(self, cookie):
        """End inhibitor COOKIE; the last one ends the pause it started. False when it is not there."""
        entry = self.inhibitors.pop(cookie, None)
        if entry is None:
            return False
        self.log.emit('inhibit', message=f'{entry[0]} ended ({len(self.inhibitors)} holding)')
        if not self.inhibitors and self.inhibit_paused and self.paused:
            self.pause(False)
        return True

    def uninhibit_owner(self, owner):
        """OWNER (a bus name) went away: end its inhibitors; how many."""
        cookies = [cookie for cookie, (_reason, who) in self.inhibitors.items() if who == owner]
        for cookie in cookies:
            self.uninhibit(cookie)
        return len(cookies)

    def _inhibit_reasons(self):
        return ', '.join(reason for reason, _owner in self.inhibitors.values())

    def _inhibitors_gone(self):
        self.inhibit_wait = None
        if not self.inhibitors and self.inhibit_paused and self.paused:
            self.log.emit('inhibit', message='no inhibitor came back after the restart')
            self.pause(False)

    def _time_mode(self, until, after):
        self.mode_timer = WallTimer(self.scheduler, until, self._mode_over)
        self.mode_until, self.mode_after = until, after

    def _mode_over(self):
        after = self.mode_after or 'normal'
        self.mode_timer = None
        self.mode_until = self.mode_after = None
        self.set_mode(after)

    def _restore_timers(self, state):
        """Pick up a timed pause or mode the state file kept: what ended while notifyd was down ends now."""
        until = state.get('paused_until')
        if isinstance(until, (int, float)) and until - time.time() > MAX_TIMED:
            self.log.warn('state: a timed pause ends too far ahead (over 30 days); it ends now')
            until = 0
        if self.paused and isinstance(until, (int, float)):
            if until <= time.time():
                self.pause(False)
            else:
                self._time_pause(until)
        until, after = state.get('mode_until'), state.get('mode_after')
        if isinstance(until, (int, float)) and until - time.time() > MAX_TIMED:
            self.log.warn('state: a timed mode ends too far ahead (over 30 days); it ends now')
            until = 0
        if isinstance(until, (int, float)) and isinstance(after, str):
            if until <= time.time():
                self.set_mode(after)
            else:
                self._time_mode(until, after)
