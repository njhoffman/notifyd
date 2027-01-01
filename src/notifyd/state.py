"""What the manager keeps over a restart or a crash: the history, the state file (modes, pause, what is held
back, snoozed or hidden) and the notifications that were open."""

import json
import time
from pathlib import Path

from notifyd.files import write_private
from notifyd.history import History, valid_entry

OPEN_SAVE_MS = 100       # what is open is saved this long after a change, so a burst is one write
OPEN_UPDATE_MS = 10_000  # and this long after an update of one already open: a live card updates every second


class StateMixin:
    """The part of Manager that saves and restores it."""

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
        seen = state.get('seen_at')
        if isinstance(seen, (int, float)) and not isinstance(seen, bool) and seen < self.seen_at:
            self.seen_at = self.unread_since = seen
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
        """Bring back a notification _held_record() kept; its id (a new one, unless the record has one that is
        free), or 0 when the record is broken."""
        try:
            kept = record.get('id')
            kept = kept if isinstance(kept, int) and kept not in self.active else 0
            actions = [item for pair in record.get('actions') or [] for item in pair]
            nid = self.notify(app=str(record.get('app', '')), replaces_id=kept, summary=str(record.get('summary', '')),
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

    def _open_changed(self, update=False):
        """Something opened or closed: save what is open soon. An UPDATE of one already open can wait longer."""
        if not (self.keep_open and self.open_path and self.started):
            return
        if self.open_timer is not None:
            if update or self.open_soon:
                return
            self._cancel_timer_handle('open_timer')      # a slow one is running: this cannot wait for it
        self.open_soon = not update
        self.open_timer = self.scheduler.call_later(OPEN_UPDATE_MS if update else OPEN_SAVE_MS, self._save_open)

    def _save_open(self):
        """What is open, for the next start should this daemon crash: not what state.json keeps (snoozed, held
        back by a pause), nor what the history would not (transient, history.keep: false)."""
        self._cancel_timer_handle('open_timer')
        if not self.keep_open or not self.open_path or not self.started:
            return
        elsewhere = {*self.snoozed, *(self.held_back if self.paused else ())}
        self._write_open([{'entry': self._entry(n), 'record': self._held_record(n), 'restored': n.restored,
                           **({'expired': True} if nid in self.expired else {})}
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
            if record.get('expired'):             # its popup had timed out: counted as missed then
                self.history.append({**entry, 'closed': 'expired', 'closed_at': time.time()})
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

    def _load_state(self):
        if not self.state_path:
            return {}
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}
        return state if isinstance(state, dict) else {}

    def _state_changed(self):
        """A notification was held back: save the state soon, once for a burst of them (a flood while paused
        would otherwise write every held one again for each arrival)."""
        if self.state_path and self.state_timer is None:
            self.state_timer = self.scheduler.call_later(OPEN_SAVE_MS, self._save_state)

    def _save_state(self):
        self._cancel_timer_handle('state_timer')
        if not self.state_path:
            return
        try:
            held = [self._held_record(self.active[nid]) for nid in self.held_back if nid in self.active]
            write_private(self.state_path, json.dumps({
                'mode': self.mode, 'paused': self.paused, 'held': held, 'missed': self.missed,
                'seen_at': self.seen_at,
                'paused_until': self.pause_until, 'mode_until': self.mode_until, 'mode_after': self.mode_after,
                'hidden_apps': self.hidden_apps, 'hidden_until': self.hidden_until(),
                'hidden': self.hidden_kept,
                'rules': self.rule_overrides, 'schedule': self.schedule_opened,
                'inhibited': self.paused and self.inhibit_paused, 'next_id': self.next_id,
                'snoozed': [{**self._held_record(self.active[nid]), 'until': until}
                            for nid, (_handle, until) in self.snoozed.items() if nid in self.active]}))
        except OSError as exc:
            self.log.warn(f'state {self.state_path}: {exc.strerror}')
        self._save_open()                         # one held or snoozed now is in one file, not both
