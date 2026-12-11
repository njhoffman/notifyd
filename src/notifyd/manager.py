"""The state of all notifications: ids, replacement, timers, the waiting queue, pause and history.

No D-Bus and no toolkit here: the server calls notify/close/invoke, a renderer shows what it is
told to show and reports clicks and hovers back, and timers come from a scheduler, so the whole
thing runs in tests with fakes.
"""

import datetime
import itertools
import json
import time
from pathlib import Path

from notifyd.config import ConfigError
from notifyd.effects import sound_for
from notifyd.files import write_private
from notifyd.history import History, valid_entry
from notifyd.images import MAX_THUMB_SIZE, THUMB_SIZE, prune_thumbnails, save_thumbnail
from notifyd.markup import cut, markup_error, one_time_code, plain_text
from notifyd.model import (
    BODY_END_HINT,
    CLOSED,
    COPY_CODE_ACTION,
    DISMISSED,
    EXPIRED,
    KEEP_ACTIONS_HINT,
    REASON_NAMES,
    REPLY_ACTION,
    TITLE_END_HINT,
    UNDEFINED,
    Notification,
    actions_from_list,
)
from notifyd.rules import MATCH_FIELDS, _normalize_actual, _value_matcher, apply_filter, drop_actions, resolve, settle


def _span(seconds):
    """SECONDS as a short duration: 90 -> 1m30s, 3600 -> 1h."""
    seconds = int(seconds)
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    return ''.join(f'{v}{u}' for v, u in ((hours, 'h'), (minutes, 'm'), (secs, 's')) if v) or '0s'


SNOOZE_ACTION = 'notifyd-snooze-'   # + seconds: a snooze-buttons button (notifyd's own, the sender never hears)
REINHIBIT_WAIT = 10_000   # ms after a restart for `ctl inhibit` clients to register again
MAX_TIMED = 30 * 86400   # s: the longest timed pause or mode (GLib timers end at about 49 days)
MAX_ARRIVAL_APPS = 1000   # apps whose recent arrivals rate-limit remembers
# the most of a notification's text taken (characters, and lines of the body): what it costs to parse and lay
# out grows faster than its length, and the main loop waits for it
MAX_SUMMARY, MAX_BODY, MAX_BODY_LINES = 1000, 16_000, 500
MIN_RESUME_MS = 1000   # a notification left by the pointer stays at least this long
WALL_CHECK_MS = 60_000   # a wall-clock timer looks at the clock this often (a suspend moves it on)
OPEN_SAVE_MS = 100       # what is open is saved this long after a change, so a burst is one write
IDLE_RECHECK_MS = 2000  # while the user is idle, expiry is asked again this often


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


class NullRenderer:
    """Shows nothing: notifyd as a log-only daemon (and in tests)."""

    def show(self, n):
        pass

    def update(self, n):
        pass

    def close(self, nid):
        pass


class Manager:
    def __init__(self, config, log, scheduler, renderer=None, on_closed=None, on_action=None, history_path=None,
                 state_path=None, runner=None, sound=None, idle=None, thumbs_path=None, filter_runner=None,
                 load_saved=True):
        self.config = config
        self.log = log
        self.scheduler = scheduler
        self.renderer = renderer or NullRenderer()
        self.on_closed = on_closed or (lambda nid, reason: None)
        self.on_action = on_action or (lambda nid, key: None)
        self.on_reply = lambda nid, text: None    # the server emits NotificationReplied
        self.next_id = 1
        self.active = {}        # id -> Notification: shown, waiting or held back by pause
        self.displayed = []     # ids on screen, newest first
        self.waiting = []       # ids for which there was no room, oldest first
        self.filling = True     # False while several are closed at once (_close_each)
        self.held_back = []     # ids that arrived while paused, oldest first
        self.deferred = []      # ids waiting for a fullscreen window to go (fullscreen: delay), oldest first
        self.fullscreen_check = None
        self.timers = {}        # id -> (handle, deadline)
        self.hovered = {}       # id -> remaining ms
        self.paused = False
        self.pause_until = None     # wall-clock time a timed pause (ctl pause --for) ends, else None
        self.pause_timer = None
        self.mode_until = None      # a timed mode (ctl mode NAME --for) ends then, back to mode_after
        self.mode_after = None
        self.mode_timer = None
        self.missed = 0             # expired without being clicked or closed since the center was last opened
        self.locked = False     # the screen is locked (lock.pause): hold back everything, critical too
        self.history_path = history_path
        self.history = History(config.settings['history']['size'], None, log)   # load_saved() reads the file
        self.runner = runner or (lambda command, n, what='run', env=None: None)
        # filter_runner(command, n, timeout_ms, done): done(result, error) later; none: shown unfiltered
        self.filter_runner = filter_runner or (lambda command, n, timeout_ms, done: done({}, None))
        self.filtering = {}     # id -> (Notification, replace target): waiting for its filter command
        self.sound = sound or (lambda name: None)
        self.idle = idle or (lambda: 0)
        self.state_path = Path(state_path) if state_path else None
        # what is open, for a crash; only with a history to put it in (history.persist)
        self.open_path = self.state_path.with_name('open.json') if self.state_path else None
        self.keep_open = bool(history_path)
        self.open_timer = None
        self.crash_records = []     # what the file held at start: open when the last daemon crashed
        self.started = False        # until start() has dealt with those, the file stays as it is
        self.thumbs_path = Path(thumbs_path) if thumbs_path else None   # image-data kept for the history
        self.thumb_seq = itertools.count()       # in thumbnail names: two closes in one millisecond differ
        self.mode = 'normal'
        self.rule_overrides = {}    # rule name -> on (True) or off, set with ctl rule; kept in the state file
        self.schedule_opened = {}   # schedule window key -> when its latest opening started its pause or mode
        self.schedule_timer = None
        self.arrivals = {}          # app -> (when its recent new cards came, when they stop counting), for rate-limit
        self.snoozed = {}           # id -> (WallTimer, wall-clock time it shows again): hidden, still open
        self.hidden = []            # ids hidden (ctl hide, a click), still open: updates leave them hidden
        self.hidden_apps = []       # apps whose notifications come in hidden (ctl hide --app), kept over a restart
        self.hide_timers = {}       # id, or an app's casefolded name -> (WallTimer, until): hidden for a while
        self.snooze_restore = None  # while load restores snoozed ones: when the one being restored wakes
        self.inhibitors = {}        # cookie -> (reason, owner): ctl inhibit holding notifications back
        self.inhibit_paused = False # the pause is theirs: it ends with the last of them
        self.inhibit_cookies = itertools.count(1)
        self.inhibit_wait = None    # after a restart: resume unless an inhibitor registers again
        self.forgotten = []         # the history entries forgotten last, for unforget()
        self.saved_timers = None
        self.loaded = False
        if load_saved:
            self.load_saved()

    def load_saved(self):
        """Read the history and state files: the daemon does it once it owns the bus name, so a daemon it
        replaces (--replace) has written its last entries and state by then."""
        if self.loaded:
            return
        self.loaded = True
        self.history = History(self.config.settings['history']['size'], self.history_path, self.log)
        for entry in self.history:                # a picture deleted meanwhile: its card is drawn without
            for key in ('thumb', 'image'):
                path = Path(str(entry.get(key) or ''))
                if self.thumbs_path and path.parent == self.thumbs_path and not path.exists():
                    del entry[key]
        state = self._load_state()
        self.mode = state.get('mode') or 'normal'
        rules = state.get('rules')
        self.rule_overrides = {str(k): v for k, v in rules.items() if isinstance(v, bool)} \
            if isinstance(rules, dict) else {}
        self._prune_rule_overrides()
        apps = state.get('hidden_apps')
        self.hidden_apps = [app for app in apps if isinstance(app, str)] if isinstance(apps, list) else []
        ends = state.get('hidden_until') if isinstance(state.get('hidden_until'), dict) else {}
        for app in list(self.hidden_apps):
            until = ends.get(app.casefold())
            if isinstance(until, (int, float)) and not isinstance(until, bool):
                if until <= time.time():          # its time came while notifyd was down
                    self.hidden_apps.remove(app)
                else:
                    self._hide_until(app.casefold(), until)
        opened = state.get('schedule')
        self.schedule_opened = {str(k): v for k, v in opened.items() if isinstance(v, (int, float))} \
            if isinstance(opened, dict) else {}
        self.missed = state.get('missed') if isinstance(state.get('missed'), int) else 0
        self._remember_crashed()
        # ids go on from the kept history, so pop and forget never mix up an old one with a new one
        self.next_id = max((e.get('id', 0) for e in self.history), default=0) % 0xFFFFFFFF + 1
        saved_id = state.get('next_id')           # also past those cleared from it, whose ids scripts may hold
        if isinstance(saved_id, int) and self.next_id < saved_id <= 0xFFFFFFFF:
            self.next_id = saved_id
        if state.get('paused') is True:
            self._restore_held(state.get('held'))
            self.inhibit_paused = state.get('inhibited') is True
        self.saved_timers = state                 # start() picks a timed pause or mode up again
        self._prune_thumbnails()                  # of entries that did not survive the restart

    # -- incoming -------------------------------------------------------
    def notify(self, app='', replaces_id=0, app_icon='', summary='', body='', actions=(), hints=None,
               timeout=-1, extra=None, sender=None, again=False):
        # edge newlines and spaces would draw blank lines (chat apps and scripts send them)
        summary, body = (summary or '').strip(), (body or '').strip()
        hints = dict(hints or {})
        whole = summary, body
        summary, body = cut(summary, MAX_SUMMARY), cut(body, MAX_BODY, MAX_BODY_LINES)
        for hint in (TITLE_END_HINT, BODY_END_HINT):
            if isinstance(hints.get(hint), str):
                hints[hint] = cut(hints[hint], MAX_SUMMARY)
        n = Notification(app=app, summary=summary, body=body, app_icon=app_icon,
                         actions=actions_from_list(actions), hints=hints,
                         requested_timeout=timeout, replaces_id=replaces_id, mode=self.mode, again=again)
        n.sender = dict(sender or {})
        n.sent = {'app': app, 'summary': summary, 'body': body, 'hints': dict(n.hints), 'extra': extra}
        if n.hints.get('desktop-entry'):
            n.sender['desktop_entry'] = str(n.hints['desktop-entry'])
        n.fullscreen = self._fullscreen()
        resolve(self.config, n, extra, self.rule_on, rewrite=not again)
        target = self._replace_target(n)
        if target and not n.actions and n.hints.get(KEEP_ACTIONS_HINT):
            self._keep_actions(n, target)
        drop_actions(n)                               # before the rule's own buttons join them
        for index, button in enumerate(n.settings.get('buttons') or []):
            key = f'notifyd-button-{index}'
            n.actions.append((key, button['label']))
            n.commands[key] = button['run']
        for ms in n.settings.get('snooze-buttons') or []:
            n.actions.append((f'{SNOOZE_ACTION}{ms // 1000}', f'Snooze {_span(ms // 1000)}'))
        n.id = target or self._free_replaces_id(n) or self._new_id()
        if (summary, body) != whole:
            self.log.warn(f'#{n.id} from {app}: {len("".join(whole))} characters of text, shown cut')
        self.filtering.pop(n.id, None)            # a newer one with its id: the older filter's answer is moot
        if target not in self.active:             # it replaced one still in its filter: that one never showed
            target = 0
        if n.settings.get('filter'):
            self.filtering[n.id] = (n, target)
            self.filter_runner(n.settings['filter'], n, int(n.settings.get('filter-timeout') or 500),
                               lambda result, error: self._filtered(n, result, error))
            return n.id
        return self._admit(n, target)

    def _filtered(self, n, result, error):
        """N's filter answered: apply what it printed and let N in, unless N was replaced or closed
        meanwhile."""
        pending = self.filtering.get(n.id)
        if pending is None or pending[0] is not n:
            return
        del self.filtering[n.id]
        target = pending[1] if pending[1] in self.active else None
        command = n.settings['filter']
        if error:
            self.log.warn(f'#{n.id} filter {command!r}: {error}; shown unchanged')
        else:
            n.filtered = bool(result)
            try:
                problems = apply_filter(n, result)
            except Exception as exc:  # it must come in all the same: its sender may be waiting
                problems = [f'{exc}; shown as far as it applied']
            skip = n.settings.get('skip')
            settle(self.config, n)                # its new hints and urgency count
            n.settings['skip'] = skip
            for problem in problems:
                self.log.warn(f'#{n.id} filter {command!r}: {problem}')
        self._admit(n, target)

    def _admit(self, n, target):
        """Let N (ready, filtered when it has a filter) in: shown, replacing TARGET, held back or skipped."""
        self._offer_code(n)
        for part, text in (('summary', n.summary), ('body', n.body), (TITLE_END_HINT, n.title_end),
                           (BODY_END_HINT, n.body_end)):
            error = markup_error(text, n.settings.get('markup', 'full'))
            if error:
                self.log.warn(f'#{n.id} {part} is not valid markup, shown as typed: {error}')
        self._hook(n, 'receive')
        if n.settings.get('skip'):
            if target:
                self.close(target, CLOSED, quiet=True)
            self._remember(n)
            self.log.emit('suppressed', n)
            # after the reply to Notify, so a waiting sender sees its id first
            self.scheduler.call_later(0, lambda: self.on_closed(n.id, EXPIRED))
            return n.id
        if target:
            self._replace(n, self.active[target])
        elif self.snooze_restore is not None:     # snoozed when the daemon stopped: hidden until then
            self.active[n.id] = n
            self._park(n, self.snooze_restore)
        elif self._app_hidden(n) and n.urgency < 2 and not n.again:
            self.active[n.id] = n
            self._park_hidden(n, f'{n.app} is hidden')
        elif self.locked or (self.paused and n.urgency < 2 and not n.again):
            self.active[n.id] = n
            self.held_back.append(n.id)
            self.log.emit('queued', n, reason='locked' if self.locked else 'paused')
            self._save_state()                    # held ones outlive a restart (or a crash)
        elif n.fullscreen and n.urgency < 2 and not n.again and n.settings.get('fullscreen') == 'delay':
            self.active[n.id] = n
            self.deferred.append(n.id)
            self.log.emit('queued', n, reason='fullscreen')
            self._watch_fullscreen()
        else:
            self.active[n.id] = n
            self._place(n)
        self._open_changed()
        return n.id

    def _keep_actions(self, n, target):
        """N replaces TARGET and sent no actions but the keep-actions hint: it takes TARGET's own actions
        (not the ones rules or notifyd added: N gets those from its own rules, which may also drop some),
        and TARGET's action-icons hint unless N sent one."""
        old = self.active.get(target) or (self.filtering.get(target) or (None,))[0]
        if old is None:
            return
        kept = [(key, label) for key, label in old.actions if not key.startswith('notifyd-')]
        n.actions = kept
        if kept and 'action-icons' not in n.hints and 'action-icons' in old.hints:
            n.hints['action-icons'] = old.hints['action-icons']

    def _free_replaces_id(self, n):
        """The spec returns a non-zero replaces_id as it is, also when that notification is gone (a
        script keeping a fixed id, notify-send -r 100): reuse it when it is free, that is, nothing
        open has it and it was issued before (so the counter does not hand it out again soon)."""
        nid = n.replaces_id
        if isinstance(nid, int) and 0 < nid < self.next_id and nid not in self.active:
            return nid
        return 0

    def _fullscreen(self):
        check = getattr(self.renderer, 'fullscreen', None)
        try:
            return bool(check and check())
        except Exception as exc:   # an X error must not lose the notification
            self.log.warn(f'fullscreen check: {type(exc).__name__}: {exc}')
            return False

    FULLSCREEN_POLL = 1000   # ms between checks while some wait for fullscreen to end

    def _watch_fullscreen(self):
        if self.fullscreen_check is None:
            self.fullscreen_check = self.scheduler.call_later(self.FULLSCREEN_POLL, self._check_fullscreen)

    def _check_fullscreen(self):
        self.fullscreen_check = None
        if not self.deferred:
            return
        if self._fullscreen():
            self._watch_fullscreen()
            return
        deferred, self.deferred = self.deferred, []
        for nid in deferred:
            n = self.active.get(nid)
            if n is None:
                continue
            self._hold_or_place(n)              # do not disturb may have come on meanwhile
        if self.paused:
            self._save_state()

    def reserve_id(self):
        """An id for a reply that shows nothing (a control message)."""
        return self._new_id()

    def _new_id(self):
        nid = self.next_id
        self.next_id = self.next_id + 1 if self.next_id < 0xFFFFFFFF else 1
        return nid

    def _open_and_filtering(self):
        """(id, notification) of what is open, then of what waits for its filter (not open yet)."""
        return [*self.active.items(),
                *((nid, pending[0]) for nid, pending in self.filtering.items() if nid not in self.active)]

    def _replace_target(self, n):
        """The id N replaces: its replaces_id, the same app and stack tag, its group-by group or an identical
        one (stack-duplicates), open or still in its filter; else 0. The last two and rate-limit pass over a
        snoozed or hidden one (a new message must not vanish into it) and over a critical one when N is not."""
        if n.replaces_id and (n.replaces_id in self.active or n.replaces_id in self.filtering):
            return n.replaces_id
        others = self._open_and_filtering()
        tag = n.stack_tag
        if tag:
            for nid, other in others:
                if other.app == n.app and other.stack_tag == tag:
                    return nid
        others = [(nid, other) for nid, other in others
                  if nid not in self.snoozed and nid not in self.hidden
                  and not (other.urgency >= 2 and n.urgency < 2)]
        group = n.settings.get('group-by') or []
        if group:
            key = [getattr(n, field) for field in group]
            for nid, other in others:
                if [getattr(other, field) for field in group] == key:
                    n.duplicates = other.duplicates + 1
                    n.grouped = True
                    return nid
        if n.settings.get('stack-duplicates'):
            for nid, other in others:
                if (other.app, other.summary, other.body, other.urgency) == (n.app, n.summary, n.body, n.urgency):
                    n.duplicates = other.duplicates + 1
                    return nid
        return self._flood_target(n, others)

    def _flood_target(self, n, others):
        """rate-limit: N would be a new card; past COUNT of those from its app within PER it joins the app's
        flood card (counted, as group-by counts), or becomes it; else 0."""
        limit = n.settings.get('rate-limit')
        if not limit:
            return 0
        now = self.scheduler.now()
        times = [t for t in self.arrivals.pop(n.app, ((), 0))[0] if now - t < limit['per']]
        flooding = len(times) >= limit['count']
        # apps by their last arrival, oldest first: the ones past their time go, and a sender that makes up names
        # cannot grow it without end
        for app, (_times, until) in list(self.arrivals.items()):
            if until > now and len(self.arrivals) < MAX_ARRIVAL_APPS:
                break
            del self.arrivals[app]
        self.arrivals[n.app] = ([*times, now], now + limit['per'])
        if not flooding:
            return 0
        n.flood = True
        for nid, other in others:
            if other.flood and other.app == n.app:
                n.duplicates = other.duplicates + 1
                n.grouped = True
                return nid
        return 0

    def _replace(self, n, old):
        reason = None
        if n.duplicates > old.duplicates:
            reason = f'{"flood" if n.flood else "grouped" if n.grouped else "duplicate"} x{n.duplicates}'
        if n.flood and old.flood:                 # each one the flood card stood for stays in the history
            self._remember(old, closed='flood')
        self.active[n.id] = n
        if n.id in self.displayed:
            self._render('update', n.id, n)       # on failure the old window stays, with a fresh timer
            self._cancel_timer(n.id)
            if n.id in self.hovered:
                self.hovered[n.id] = n.timeout
            else:
                self._start_timer(n)
        self.log.emit('replaced', n, **({'reason': reason} if reason else {}))
        # held back or deferred: an update that turns critical shows now, as a new critical one would (the
        # lock holds critical ones too); one still held is saved with its new text
        if n.id in self.snoozed:                  # it stays hidden until its time, with the new text
            if n.urgency >= 2 and old.urgency < 2:    # unless it turned critical
                self._unpark(n.id)
                self._hold_or_place(n)
            self._save_state()
        elif n.id in self.hidden:                 # so does a hidden one, with a fresh clock
            self._cancel_timer(n.id)
            if n.urgency >= 2 and old.urgency < 2:
                self.hidden.remove(n.id)
                self._hold_or_place(n)
            else:
                self._start_timer(n)
        elif n.id in self.held_back:
            if n.urgency >= 2 and not self.locked:
                self.held_back.remove(n.id)
                self._place(n)
            self._save_state()
        elif n.id in self.deferred and n.urgency >= 2:
            self.deferred.remove(n.id)
            self._place(n)
        if n.id in self.displayed and n.stack != old.stack:   # a rule moved it: the stack it left has room,
            self._trim_stacks()                               # the one it joined may be over max-visible
            self._fill_waiting()
            self._waiting_changed()

    def _stack_count(self, stack):
        return sum(1 for nid in self.displayed if nid in self.active and self.active[nid].stack == stack)

    def _room(self, n):
        """Whether N's stack has room under max-visible (each stack counts its own)."""
        limit = self.config.settings.get('max-visible') or 0
        return not limit or self._stack_count(n.stack) < limit

    def _fill_waiting(self):
        """Show what waits, oldest first, as far as its stack has room; in each stack one that does not fit
        stops the ones after it (they keep their order), while other stacks go on."""
        if not self.filling:
            return
        blocked = set()
        for nid in list(self.waiting):
            n = self.active.get(nid)
            if n is None or n.stack in blocked:
                continue
            if self._room(n) and self._fits(n):
                self.waiting.remove(nid)
                self._show(n)
            else:
                blocked.add(n.stack)

    def _waiting_changed(self):
        """The waiting queue grew or shrank: the renderer's +N follows (when it has one)."""
        hook = getattr(self.renderer, 'waiting_changed', None)
        if hook is None:
            return
        try:
            hook()
        except Exception as exc:   # a cosmetic count must not break placing notifications
            self.log.error(f'waiting count: {type(exc).__name__}: {exc}')

    def _fits(self, n):
        fits = getattr(self.renderer, 'fits', None)
        return fits is None or fits(n)

    def _place(self, n):
        if self._room(n) and self._fits(n):
            self._show(n)
        else:
            self.waiting.append(n.id)
            self.log.emit('waiting', n, reason=f'{self._stack_count(n.stack)} on screen')
            self._waiting_changed()

    def _render(self, what, nid, arg):
        """renderer.WHAT(ARG); an exception (a bad style value, an unreadable preset) is logged instead
        of leaving the manager half way through a change. True when it worked."""
        try:
            getattr(self.renderer, what)(arg)
            return True
        except Exception as exc:   # any renderer failure: the queues must not be left half changed
            self.log.error(f'#{nid} could not be drawn ({what}): {type(exc).__name__}: {exc}')
            return False

    def _show(self, n):
        self.displayed.insert(0, n.id)
        if not self._render('show', n.id, n):
            self.close(n.id, UNDEFINED)           # into history, NotificationClosed, slot freed
            return
        self._start_timer(n)
        self.log.emit('shown', n)
        sound = sound_for(n)
        if sound:
            self.sound(sound)

    # -- timers ---------------------------------------------------------
    def _start_timer(self, n, ms=None):
        ms = n.timeout if ms is None else ms
        if ms <= 0:
            return
        nid = n.id
        handle = self.scheduler.call_later(ms, lambda: self._expire(nid))
        self.timers[nid] = (handle, self.scheduler.now() + ms)

    def _expire(self, nid):
        """Time is up for NID, unless the user is away (idle-threshold): then it waits for them."""
        n = self.active.get(nid)
        if n is None:
            return
        threshold = n.settings.get('idle-threshold') or 0
        if threshold and self.idle() >= threshold:
            self.timers.pop(nid, None)
            self._start_timer(n, IDLE_RECHECK_MS)
            return
        self.close(nid, EXPIRED)

    def _cancel_timer(self, nid):
        timer = self.timers.pop(nid, None)
        if timer:
            self.scheduler.cancel(timer[0])
        return timer

    def hold(self, nid):
        """The pointer is over NID: stop its clock."""
        if nid not in self.displayed or nid in self.hovered:
            return
        timer = self._cancel_timer(nid)
        self.hovered[nid] = max(timer[1] - self.scheduler.now(), 0) if timer else 0

    def remaining(self, nid):
        """Milliseconds left on NID's clock (frozen while hovered), or None when it has none."""
        if nid in self.hovered:
            return self.hovered[nid]
        timer = self.timers.get(nid)
        return max(timer[1] - self.scheduler.now(), 0) if timer else None

    def release(self, nid):
        """The pointer left NID: its clock runs again, for what was left (at least a second)."""
        if nid not in self.hovered:
            return
        remaining = self.hovered.pop(nid)
        n = self.active.get(nid)
        if n and n.timeout > 0:
            self._start_timer(n, max(remaining, MIN_RESUME_MS))

    # -- closing --------------------------------------------------------
    def close(self, nid, reason=CLOSED, quiet=False, pending_too=False):
        """Close NID. A replacement of it still in its filter (same id) stays and shows as a new one when
        the filter answers, unless PENDING_TOO (close all, close by fields)."""
        if pending_too and nid in self.active:
            self.filtering.pop(nid, None)
        n = self.active.pop(nid, None)
        self._open_changed()
        if n is None:
            pending = self.filtering.pop(nid, None)   # closed while its filter runs: it never shows
            if pending is None:
                return False
            if not quiet:
                self._remember(pending[0], reason)
                self.log.emit(REASON_NAMES.get(reason, 'closed'), pending[0])
                self.on_closed(nid, reason)
            return True
        self._cancel_timer(nid)
        self.hovered.pop(nid, None)
        shown = nid in self.displayed
        held = nid in self.held_back or nid in self.snoozed
        self._unpark(nid)
        for queue in (self.displayed, self.waiting, self.held_back, self.deferred, self.hidden):
            if nid in queue:
                queue.remove(nid)
        if shown:
            self._render('close', nid, nid)
        if not quiet:
            self._remember(n, reason)
            self.log.emit(REASON_NAMES.get(reason, 'closed'), n)
            self.on_closed(nid, reason)
            self._hook(n, 'close', NOTIFYD_CLOSE_REASON=REASON_NAMES.get(reason, 'closed'))
            if reason == EXPIRED:                  # it timed out unclicked: missed until the center opens
                self.missed += 1
                self._save_state()
        if held:
            self._save_state()
        self._fill_waiting()
        self._waiting_changed()
        return True

    def sender_close(self, nid):
        """The app closes its own notification (CloseNotification); a rule's `ignore-close: true` keeps
        it open (dunst's ignore_dbusclose). `ctl close` and the user still close it."""
        n = self.active.get(nid)
        if n is not None and n.settings.get('ignore-close'):
            self.log.emit('kept', n, reason='the sender closed it; ignore-close')
            return False
        return self.close(nid, CLOSED, pending_too=True)   # its update in a filter goes too: the app is done

    def close_matching(self, criteria, reason=CLOSED):
        """Close every open notification (on screen, waiting, held back) whose fields match CRITERIA, a
        mapping of match fields as in rules (text or /regex/). How many closed."""
        if not isinstance(criteria, dict) or not criteria:
            raise ValueError('close: give at least one field to match')
        unknown = [key for key in criteria if key not in MATCH_FIELDS]
        if unknown:
            raise ValueError(f'close: unknown field {unknown[0]!r} (fields: {", ".join(sorted(MATCH_FIELDS))})')
        try:
            matchers = [(MATCH_FIELDS[key], _value_matcher(value, f'close --{key}'))
                        for key, value in criteria.items()]
        except ConfigError as exc:
            raise ValueError(str(exc)) from exc
        ids = [nid for nid, n in self._open_and_filtering()
               if all(matcher(_normalize_actual(get(n))) is not None for get, matcher in matchers)]
        self._close_each(ids, reason)
        return len(ids)

    def close_all(self, reason=DISMISSED):
        # a replacement still in its filter goes with the one it replaces (same id), one not open yet too
        ids = list(self.displayed) + list(self.waiting) + list(self.deferred)
        ids += [nid for nid in self.filtering if nid not in self.active]
        self._close_each(ids, reason)
        return len(ids)

    def _close_each(self, ids, reason):
        """Close IDS; what waits for room gets it once they are all closed, or one closed here would put the
        next on screen only for that to be closed too."""
        self.filling = False
        try:
            for nid in ids:
                self.close(nid, reason, pending_too=True)
        finally:
            self.filling = True
        self._fill_waiting()
        self._waiting_changed()

    def invoke(self, nid, key):
        """Invoke action KEY of NID; False (nothing signalled, nothing closed) when it does not offer it."""
        n = self.active.get(nid)
        if n is None or key not in {k for k, _label in n.actions}:
            return False
        if key == COPY_CODE_ACTION:               # notifyd's own: the sender never hears of it
            return self._copy_code(n)
        if key.startswith(SNOOZE_ACTION):         # a snooze-buttons button: notifyd's own too
            return self.snooze(nid, int(key[len(SNOOZE_ACTION):]))
        if key == REPLY_ACTION:                   # it wants text: the renderer asks for it (the center)
            start = getattr(self.renderer, 'start_reply', None)
            return bool(start and start(nid) is not False)
        self.log.emit('action', n, action=key)
        self._hook(n, 'action', NOTIFYD_ACTION=key)
        if key in n.commands:
            self.runner(n.commands[key], n, 'button')
        else:
            self.on_action(nid, key)
        if not n.resident:
            self.close(nid, DISMISSED)
        return True

    def default_target(self):
        """(id, action key) of the newest notification on screen (by arrival: one that waited for room
        does not outrank later ones) that has a default action, or exactly one action of its sender's
        (notifyd's own buttons and Copy do not count, nor an empty key); None when none has. A lone
        inline-reply counts: invoking it opens the reply field."""
        shown = [self.active[nid] for nid in self.displayed if nid in self.active]
        for n in sorted(shown, key=lambda n: n.received, reverse=True):
            nid = n.id
            keys = [key for key, _label in n.actions if key and not key.startswith('notifyd-')]
            if 'default' in keys:
                return nid, 'default'
            if len(keys) == 1:
                return nid, keys[0]
        return None

    def invoke_default(self):
        """Invoke default_target()'s action (a key binding's "do it"): its id, or 0 when nothing on screen
        has one."""
        target = self.default_target()
        if target is None or not self.invoke(*target):
            return 0
        return target[0]

    def reply(self, nid, text):
        """Answer NID's inline-reply action with TEXT: NotificationReplied, the action hook (NOTIFYD_REPLY),
        and it closes unless resident. False when NID is not open or takes no reply."""
        n = self.active.get(nid)
        if n is None or not n.can_reply or not text.strip():
            return False
        self.log.emit('action', n, action=REPLY_ACTION, reason='replied')
        self._hook(n, 'action', NOTIFYD_ACTION=REPLY_ACTION, NOTIFYD_REPLY=text)
        self.on_reply(nid, text)
        if not n.resident:
            self.close(nid, DISMISSED)
        return True

    def _offer_code(self, n):
        """copy-code: a "Copy CODE" action when N's summary or body holds a one-time code."""
        if not n.settings.get('copy-code', True) or any(key == COPY_CODE_ACTION for key, _ in n.actions):
            return
        if n.settings.get('markup', 'full') == 'plain':
            text = f'{n.summary}\n{n.body}'
        else:
            text = f'{plain_text(n.summary)}\n{plain_text(n.body)}'
        code = one_time_code(text)
        if code:
            n.code = code
            n.actions.append((COPY_CODE_ACTION, f'Copy {code}'))

    def _copy_code(self, n):
        """Put N's one-time code on the clipboard (the renderer's), then close N unless resident."""
        copy = getattr(self.renderer, 'copy_text', None)
        if copy is None or copy(n.code, int(n.settings.get('copy-code-clear') or 0)) is False:
            self.log.warn(f'#{n.id} code not copied: no clipboard (needs the GTK renderer)')
            return False
        self.log.emit('action', n, action=COPY_CODE_ACTION, reason='copied')
        if not n.resident:
            self.close(n.id, DISMISSED)
        return True

    def _hook(self, n, event, **env):
        """Run N's rule command (`run`) for EVENT when its `run-on` lists it, with NOTIFYD_EVENT and ENV."""
        if n.settings.get('run') and event in (n.settings.get('run-on') or ['receive']):
            self.runner(n.settings['run'], n, 'run', env={'NOTIFYD_EVENT': event, **env})

    def click(self, nid, button):
        """A click on NID with BUTTON (left, middle, right), as config.click says."""
        n = self.active.get(nid)
        if n is None:
            return
        what = n.settings.get('click', {}).get(button, 'dismiss')
        if isinstance(what, str) and what.startswith('exec:'):
            command = what[len('exec:'):].strip()
            if command:
                self.runner(command, n, 'click', env={'NOTIFYD_EVENT': 'click', 'NOTIFYD_BUTTON': button})
            self.close(nid, DISMISSED)
        elif what == 'dismiss':
            self.close(nid, DISMISSED)
        elif what == 'hide':
            self.hide(nid)
        elif what == 'hide-app':
            app = n.sent.get('app') or n.app
            self.hide_app(app) if app.strip() else self.hide(nid)
        elif what == 'dismiss-all':
            self.close_all()
        elif what == 'default-action':
            if n.action_label('default') is not None:
                self.invoke(nid, 'default')
            elif n.actions:
                self.invoke(nid, n.actions[0][0])
            else:
                self.close(nid, DISMISSED)

    # -- pause, reload, history ------------------------------------------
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
            for nid in [nid for nid in self.waiting if self.active[nid].urgency < 2]:
                self.waiting.remove(nid)
                self.held_back.append(nid)
                self.log.emit('queued', self.active[nid], reason='paused')
            self._waiting_changed()
        else:
            self._release_held()
        self._save_state()
        return self.paused

    def set_locked(self, on):
        """The screen locked or unlocked (lock.pause): while locked everything is held back, critical
        ones too, and what is on screen goes, since popups can stack above an X locker. Unlocking shows
        them unless paused."""
        on = bool(on)
        if on == self.locked:
            return self.locked
        self.locked = on
        self.log.emit('locked' if on else 'unlocked', message='' if on else f'{len(self.held_back)} held back')
        if on:
            self._hold_all()
        else:
            self._release_held()
        return self.locked

    def _hold_all(self):
        """The screen locked: what is on screen, waiting or put off for a fullscreen window is held back with
        the rest (its clock starts again when it shows), and the center closes."""
        shown = list(self.displayed)
        open_ids = [*shown, *self.waiting, *self.deferred]
        self.displayed, self.waiting, self.deferred = [], [], []
        for nid in open_ids:
            self._cancel_timer(nid)
            self.hovered.pop(nid, None)
        for nid in shown:
            self._render('close', nid, nid)
        self.held_back = sorted([*self.held_back, *open_ids], key=lambda nid: self.active[nid].received)
        for nid in sorted(open_ids):
            self.log.emit('queued', self.active[nid], reason='locked')
        if getattr(self.renderer, 'screen_locked', None) is not None:
            self._render('screen_locked', 'center', None)
        if open_ids:
            self._save_state()
        self._waiting_changed()

    def _release_held(self):
        """Show what was held back, as far as pause and lock allow (critical ones only pause lets through)."""
        if self.locked:
            return
        held, self.held_back = self.held_back, []
        for nid in held:
            n = self.active.get(nid)
            if n is None:
                continue
            if self.paused and n.urgency < 2:
                self.held_back.append(nid)
            else:
                self._hold_or_place(n)            # or wait for a fullscreen window
        if self.paused:
            self._save_state()

    def shutdown(self):
        """The daemon stops: keep the paused state and the held-back queue for the next start (their
        ids end here, so their senders hear UNDEFINED), and close the rest."""
        self._save_state()
        # updates of open ones still in their filter never showed: they go with them (one signal per id)
        self.filtering = {nid: pending for nid, pending in self.filtering.items() if nid not in self.active}
        for nid in list(self.snoozed):          # kept in the state file; their ids end here
            self._unpark(nid)
            if self.active.pop(nid, None) is not None:
                self.on_closed(nid, UNDEFINED)
        held, self.held_back = self.held_back, []
        for nid in held:
            if not self.paused:                 # held only by the lock: not kept, so into history
                self.held_back.append(nid)
                self.close(nid, UNDEFINED)
            elif self.active.pop(nid, None) is not None:
                self.on_closed(nid, UNDEFINED)
        count = self.close_all(CLOSED) + len(self.hidden)
        self._close_each(list(self.hidden), CLOSED)
        self._save_open()                         # nothing is open any more: the next start finds no crash
        return count

    @staticmethod
    def _held_record(n):
        """N as JSON for state.json: what notify() needs to bring it back (image-data bytes are not kept)."""
        def plain(value):
            return isinstance(value, (str, int, float, bool)) or value is None
        actions = [[key, label] for key, label in n.actions if not key.startswith('notifyd-')]   # ours come back
        text, hints = {'app': n.app, 'summary': n.summary, 'body': n.body}, n.hints
        if n.sent and not n.filtered:       # as it was sent: the rules rewrite it again when it comes back
            text = {key: n.sent[key] for key in text}
            hints = {**n.sent['hints'], **{k: hints[k] for k in ('action-icons',) if k in hints}}
        return {**text, 'app_icon': n.app_icon,
                'actions': actions, 'hints': {k: v for k, v in hints.items() if plain(v)},
                'timeout': n.requested_timeout, 'sender': n.sender, 'received': n.received}

    def _restore_held(self, records):
        """Pause again and hold back what was held when the daemon stopped (new ids; rules apply again,
        but their `run:` commands ran when these first arrived)."""
        self.paused = True
        restored = 0
        for record in records if isinstance(records, list) else []:
            if isinstance(record, dict) and self._restore_record(record, 'held-back'):
                restored += 1
        self.log.emit('paused', message=f'restored, {restored} held back' if restored else 'restored')

    def _restore_record(self, record, what):
        """Bring back a notification _held_record() kept; its new id, or 0 when the record is broken."""
        try:
            actions = [item for pair in record.get('actions') or [] for item in pair]
            nid = self.notify(app=str(record.get('app', '')), summary=str(record.get('summary', '')),
                              body=str(record.get('body', '')), app_icon=str(record.get('app_icon', '')),
                              actions=actions, hints=dict(record.get('hints') or {}),
                              timeout=int(record.get('timeout', -1)),
                              extra={'run': None, 'filter': None, 'rate-limit': None},   # not a flood: they came before
                              sender=record.get('sender') or {})
        except (TypeError, ValueError, AttributeError) as exc:
            self.log.warn(f'state: a {what} notification could not be restored: {exc}')
            return 0
        n = self.active.get(nid)
        if n is not None and isinstance(record.get('received'), (int, float)):
            n.received = record['received']
        return nid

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
            self.mode = mode
            self.log.emit('mode', message=mode + (f' for {_span(seconds)}' if self.mode_until else ''))
            self._save_state()
        elif timed or self.mode_until is not None:
            self._save_state()
        return self.mode

    # -- rules on and off -----------------------------------------------
    def rule_on(self, rule):
        """Whether RULE counts: as `ctl rule NAME on|off` set it, else its `enabled` (true unless the config
        says false)."""
        return self.rule_overrides.get(rule.name, rule.enabled)

    def rule_listing(self):
        """Each rule name once, in config order: {name, on, default} (default: what the config says)."""
        out = {}
        for rule in self.config.rules:
            entry = out.setdefault(rule.name, {'name': rule.name, 'on': False, 'default': False})
            entry['on'] = entry['on'] or self.rule_on(rule)
            entry['default'] = entry['default'] or rule.enabled
        return list(out.values())

    def set_rule(self, name, what):
        """Turn the rules named NAME on, off or (WHAT toggle) the other way; whether they are on now, or None
        when no rule has that name. Open notifications take the change, as after a reload."""
        entry = next((e for e in self.rule_listing() if e['name'] == name), None)
        if entry is None:
            return None
        on = {'on': True, 'off': False}.get(what, not entry['on'])
        if on == entry['default'] and all(r.enabled == on for r in self.config.rules if r.name == name):
            self.rule_overrides.pop(name, None)      # back to what the config says
        else:
            self.rule_overrides[name] = on
        self._save_state()
        if on != entry['on']:
            self.log.emit('rule', message=f'{name} {"on" if on else "off"}')
            self.restyle()
        return on

    def _prune_rule_overrides(self):
        """Drop the on/off of rules the config no longer has; whether any went."""
        names = {rule.name for rule in self.config.rules}
        stale = [name for name in self.rule_overrides if name not in names]
        for name in stale:
            del self.rule_overrides[name]
        return bool(stale)

    # -- schedule -------------------------------------------------------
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

    # -- timed pause and mode -------------------------------------------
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

    # -- snooze ----------------------------------------------------------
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

    def _hold_or_place(self, n):
        """N, open but nowhere yet, as a new arrival: held back while paused or locked, put off for a fullscreen
        window, else placed."""
        if self.locked or (self.paused and n.urgency < 2):
            self.held_back.append(n.id)
            self.log.emit('queued', n, reason='locked' if self.locked else 'paused')
        elif n.urgency < 2 and n.settings.get('fullscreen') == 'delay' and self._fullscreen():
            self.deferred.append(n.id)
            self.log.emit('queued', n, reason='fullscreen')
            self._watch_fullscreen()
        else:
            self._place(n)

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

    # -- hiding (ctl hide, a click) -------------------------------------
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

    # -- inhibit (ctl inhibit -- CMD) -----------------------------------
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

    def start(self):
        """The daemon is wired (renderer and server attached): pick up a timed pause or mode the state file
        kept. Ending one that ran out shows what was held back, which needs both: before them those
        would be on screen with no window and close without a NotificationClosed."""
        state, self.saved_timers = self.saved_timers, None
        self.started = True
        self._restore_crashed()
        if state:
            self._restore_timers(state)
            self._restore_snoozed(state.get('snoozed'))   # their time may have come while notifyd was down
        if self.inhibit_paused and self.paused and not self.inhibitors:
            # the clients of the last daemon (ctl inhibit) register again when they see this one
            self.inhibit_wait = self.scheduler.call_later(REINHIBIT_WAIT, self._inhibitors_gone)
        self._check_schedule()                    # a window open now, also one that opened while notifyd was down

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

    # -- open ones over a crash -----------------------------------------
    def _open_changed(self):
        """Something opened, changed or closed: save what is open soon."""
        if self.keep_open and self.open_path and self.started and self.open_timer is None:
            self.open_timer = self.scheduler.call_later(OPEN_SAVE_MS, self._save_open)

    def _save_open(self):
        """What is open, for the next start should this daemon crash: not what state.json keeps (snoozed, held
        back by a pause), nor what the history would not (transient, history.keep: false)."""
        self._cancel_timer_handle('open_timer')
        if not self.keep_open or not self.open_path or not self.started:
            return
        elsewhere = {*self.snoozed, *(self.held_back if self.paused else ())}
        self._write_open([{'entry': self._entry(n), 'record': self._held_record(n), 'restored': n.restored}
                          for nid, n in self.active.items() if nid not in elsewhere and self._kept(n)])

    def _write_open(self, records):
        try:
            if records:
                write_private(self.open_path, json.dumps(records))
            else:
                self.open_path.unlink(missing_ok=True)
        except OSError as exc:
            self.log.warn(f'state {self.open_path}: {exc.strerror}')

    def _remember_crashed(self):
        """What was open when the last daemon crashed (one that stops closes all it has) goes into the history,
        as missed; the critical ones wait for start() to show them again. Only once: one shown again before
        may be what crashed it."""
        if not self.keep_open or not self.open_path:
            return
        try:
            records = json.loads(self.open_path.read_text())
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            self.log.warn(f'state {self.open_path}: {exc}')
            return
        missed = 0
        for record in records if isinstance(records, list) else []:
            entry = record.get('entry') if isinstance(record, dict) else None
            if not valid_entry(entry):
                continue
            if entry.get('urgency') == 'critical' and not record.get('restored') \
                    and isinstance(record.get('record'), dict):
                self.crash_records.append({**record, 'restored': True})
                continue
            self.history.append({**entry, 'closed': 'crash', 'closed_at': time.time()})
            missed += 1
        self.missed += missed
        if missed or self.crash_records:
            self.log.warn(f'notifyd did not stop cleanly last time: of what was open, {missed} went to the history '
                          f'and {len(self.crash_records)} critical shown again')

    def _restore_crashed(self):
        records, self.crash_records = self.crash_records, []
        if self.open_path:
            # marked as shown again before they are (see _remember_crashed); without a history to keep, removed
            self._write_open(records)
        for record in records:
            n = self.active.get(self._restore_record(record['record'], 'critical'))
            if n is not None:
                n.restored = True
        self._save_open()

    def seen(self):
        """The center opened: what was missed has been seen."""
        if self.missed:
            self.missed = 0
            self.log.emit('missed', level='debug', message='0')
            self._save_state()

    def _load_state(self):
        if not self.state_path:
            return {}
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _save_state(self):
        if not self.state_path:
            return
        try:
            held = [self._held_record(self.active[nid]) for nid in self.held_back if nid in self.active]
            write_private(self.state_path, json.dumps({
                'mode': self.mode, 'paused': self.paused, 'held': held, 'missed': self.missed,
                'paused_until': self.pause_until, 'mode_until': self.mode_until, 'mode_after': self.mode_after,
                'hidden_apps': self.hidden_apps, 'hidden_until': self.hidden_until(),
                'rules': self.rule_overrides, 'schedule': self.schedule_opened,
                'inhibited': self.paused and self.inhibit_paused, 'next_id': self.next_id,
                'snoozed': [{**self._held_record(self.active[nid]), 'until': until}
                            for nid, (_handle, until) in self.snoozed.items() if nid in self.active]}))
        except OSError as exc:
            self.log.warn(f'state {self.state_path}: {exc.strerror}')
        self._save_open()                         # one held or snoozed now is in one file, not both

    def forget(self, nid=None, entry=None):
        """Remove ENTRY (or a list of them), else NID's entries, else all of the history; how many entries went."""
        before = list(self.history)
        removed = self.history.remove(nid, entry)
        if removed:
            left = {id(e) for e in self.history}
            self.forgotten = [e for e in before if id(e) not in left]
            self.log.emit('history', message=f'forgot {removed}')
            self._prune_thumbnails()
            self._save_state()                    # next_id: the history no longer tells it
        return removed

    def unforget(self):
        """Put back what was last forgotten (since the start; once); how many entries came back."""
        entries, self.forgotten = self.forgotten, []
        restored = self.history.restore(entries)
        if restored:
            self.log.emit('history', message=f'{restored} back')
        self._prune_thumbnails()
        return restored

    def entry_hints(self, entry):
        """The hints a history entry brings back: urgency, category, the title end, its picture and
        desktop entry."""
        hints = {'urgency': ('low', 'normal', 'critical').index(entry.get('urgency', 'normal'))}
        if entry.get('category'):
            hints['category'] = entry['category']
        if entry.get('title_end'):
            hints[TITLE_END_HINT] = entry['title_end']
        if entry.get('body_end'):
            hints[BODY_END_HINT] = entry['body_end']
        image = entry.get('image') or entry.get('thumb')
        if image:
            hints['image-path'] = image
        if (entry.get('sender') or {}).get('desktop_entry'):
            hints['desktop-entry'] = entry['sender']['desktop_entry']
        return hints

    def entry_notification(self, entry):
        """A history entry as a notification with today's rules applied (not shown, not counted): the
        center draws its card with the same look, hidden parts and picture sizes as the popup had."""
        n = Notification(app=entry.get('app', ''), summary=entry.get('summary', ''), body=entry.get('body', ''),
                         app_icon=entry.get('app_icon', ''), hints=self.entry_hints(entry),
                         mode=entry.get('mode', self.mode))
        n.sender = dict(entry.get('sender') or {})
        n.id = entry.get('id', 0)
        n.received = entry.get('received', n.received)
        n.duplicates = entry.get('duplicates', 1)
        try:
            resolve(self.config, n, {'run': None, 'sound': False}, self.rule_on, rewrite=False)
        except Exception as exc:   # an entry the rules cannot take is still drawn, plainly
            self.log.warn(f'#{n.id} history card: {type(exc).__name__}: {exc}')
            n.settings = self.config.base()
        if entry.get('markup'):
            n.settings['markup'] = entry['markup']
        return n

    def pop(self, nid=0, entry=None):
        """Show a closed notification again (ENTRY, else the last one with NID, else the last one); its
        new id, or 0 when none."""
        if entry is None:
            entries = [e for e in self.history if not nid or e['id'] == nid]
            if not entries:
                return 0
            entry = entries[-1]
        hints = self.entry_hints(entry)
        # a look back, not a new arrival: rules style it again, but their rewrites, commands and sounds are over,
        # and it shows although paused or its app is hidden
        return self.notify(entry.get('app', ''), 0, entry.get('app_icon', ''), entry.get('summary', ''),
                           entry.get('body', ''), [], hints,
                           extra={'run': None, 'filter': None, 'sound': False, 'rate-limit': None},
                           sender=entry.get('sender'), again=True)

    # settings a reload carries over to open notifications: their look and place (position: which stack),
    # not their clock or actions
    RELOAD_LOOK = ('preset', 'style', 'hide', 'markup', 'image', 'icon', 'title', 'body', 'width',
                   'height', 'max-width', 'max-height', 'timeout-bar', 'fade', 'class', 'position', 'click')

    def reload(self, config):
        self.config = config
        self.history.resize(config.settings['history']['size'])
        if self._prune_rule_overrides():
            self._save_state()
        self.restyle()
        self._check_schedule()                    # windows added, moved or gone
        self.log.emit('reload', message=str(config.path or 'defaults'))

    def restyle(self):
        """Apply the config (its rules, preset, positions) again to everything open, waiting and held, draw
        it again, and refill the stacks: after a reload or a preset switch."""
        for n in self.active.values():
            self._restyle(n)
        renderer_reload = getattr(self.renderer, 'reload', None)
        if renderer_reload is not None:           # new looks first, so what shows next is measured with them
            try:
                renderer_reload()
            except Exception as exc:              # a broken style must not leave the queues half done
                self.log.error(f'reload: drawing again: {type(exc).__name__}: {exc}')
        self._trim_stacks()                       # stacks and max-visible may have changed
        self._fill_waiting()
        self._waiting_changed()

    def _trim_stacks(self):
        """A stack over max-visible (after a reload, or a replace that moved one between stacks) sends its
        newest extras back to the front of the waiting queue; they show again when there is room."""
        limit = self.config.settings.get('max-visible') or 0
        if not limit:
            return
        counts, extra = {}, []
        for nid in reversed(self.displayed):      # oldest first: those keep their place
            n = self.active.get(nid)
            if n is None:
                continue
            counts[n.stack] = counts.get(n.stack, 0) + 1
            if counts[n.stack] > limit:
                extra.append(n)
        for n in extra:
            self.displayed.remove(n.id)
            self._cancel_timer(n.id)
            self.hovered.pop(n.id, None)
            self._render('close', n.id, n.id)
            self.log.emit('waiting', n, reason='its stack is full after a change')
        self.waiting[:0] = [n.id for n in extra]

    def _restyle(self, n):
        """Apply the (new) rules to what N was sent and take over their look; its text, timer, actions
        and commands stay as they are, and `run:` does not fire again."""
        if not n.sent:
            return
        fresh = Notification(app=n.sent['app'], summary=n.sent['summary'], body=n.sent['body'],
                             app_icon=n.app_icon, hints=dict(n.sent['hints']), mode=n.mode)
        fresh.sender, fresh.fullscreen = n.sender, n.fullscreen
        try:
            resolve(self.config, fresh, n.sent.get('extra'), self.rule_on, rewrite=not n.again)
        except Exception as exc:   # a rule that cannot apply keeps the old look
            self.log.warn(f'#{n.id} reload: {type(exc).__name__}: {exc}')
            return
        for key in self.RELOAD_LOOK:
            if key in fresh.settings:
                n.settings[key] = fresh.settings[key]
            else:
                n.settings.pop(key, None)
        n.rules = fresh.rules

    @staticmethod
    def _kept(n):
        """Whether N goes into the history."""
        return not n.transient and n.settings.get('history', {}).get('keep', True)

    @staticmethod
    def _entry(n):
        """N as a history entry, but for how and when it closed."""
        entry = n.summary_dict()
        if n.settings.get('markup', 'full') != 'full':
            entry['markup'] = n.settings['markup']
        return entry

    def _remember(self, n, reason=None, closed=None):
        if not self._kept(n):
            return
        entry = self._entry(n)
        entry['closed'] = closed or (REASON_NAMES.get(reason) if reason else 'suppressed')
        entry['closed_at'] = time.time()
        if self.thumbs_path and 'image' not in entry:
            # named by id, time and a sequence number: ids repeat when a sender reuses a replaces_id, and two
            # closes can fall in one millisecond
            name = f'{n.id}-{int(entry["closed_at"] * 1000)}-{next(self.thumb_seq)}'
            # as it is drawn, twice over for a HiDPI screen
            size = 2 * int((n.settings.get('image') or {}).get('size') or 0)
            thumb = save_thumbnail(n.hints, self.thumbs_path, name, min(max(size, THUMB_SIZE), MAX_THUMB_SIZE))
            if thumb:
                entry['thumb'] = str(thumb)
        self.history.append(entry)
        self._prune_thumbnails()

    def _prune_thumbnails(self):
        """Thumbnails go with their history entries; one a popped entry's image points at stays."""
        if not (self.thumbs_path and self.thumbs_path.is_dir()):
            return
        keep = {Path(str(entry.get(key))).name for entry in [*self.history, *self.forgotten]
                for key in ('thumb', 'image')
                if entry.get(key) and Path(str(entry[key])).parent == self.thumbs_path}
        prune_thumbnails(self.thumbs_path, keep)

    def listing(self):
        """Open notifications: on screen (newest first), waiting, held back, waiting for a fullscreen
        window to go, then new ones still in their filter (an update in its filter lists as the open one)."""
        out = []
        for state, ids in (('shown', self.displayed), ('waiting', self.waiting), ('held', self.held_back),
                           ('fullscreen', self.deferred), ('snoozed', list(self.snoozed)),
                           ('hidden', list(self.hidden))):
            for nid in ids:
                n = self.active[nid]
                out.append({**n.summary_dict(), 'state': state, 'action_labels': dict(n.actions),
                            **({'snoozed_until': self.snoozed[nid][1]} if state == 'snoozed' else {})})
        listed = {entry['id'] for entry in out}
        for nid, (n, _target) in self.filtering.items():
            if nid not in listed:
                out.append({**n.summary_dict(), 'state': 'filtering', 'action_labels': dict(n.actions)})
        return out

    def status(self):
        return {
            'paused': self.paused,
            'paused_until': self.pause_until,
            'locked': self.locked,
            'mode': self.mode,
            'mode_until': self.mode_until,
            'missed': self.missed,
            'displayed': len(self.displayed),
            'waiting': len(self.waiting),
            'held_back': len(self.held_back),
            'snoozed': len(self.snoozed),
            'hidden': len(self.hidden),
            'hidden_apps': list(self.hidden_apps),
            'hidden_until': self.hidden_until(),
            'deferred': len(self.deferred),
            'history': len(self.history),
            'rules_off': [e['name'] for e in self.rule_listing() if not e['on']],
            'inhibited_by': [reason for reason, _owner in self.inhibitors.values()],
            'preset': self.config.settings['preset'],
            'config': str(self.config.path) if self.config.path else None,
        }
