"""`schedule:` windows of the week that start a timed pause (do not disturb) or a mode.

    schedule:
      - { pause: true, from: '22:00', to: '07:00', days: weekdays }   # past midnight: ends the next day
      - { mode: focus, from: '09:00', to: '12:00', days: [mon-wed, fri] }

A window acts once, when it opens: the daemon starts a pause or mode that ends with the window (the
same as `ctl pause --for` / `ctl mode NAME --for`), so a change by hand inside the window wins until
the next one. `days` are the days a window opens on (default every day).
"""

import datetime
import re
from dataclasses import dataclass

from notifyd.config import ConfigError

DAYS = ('mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun')
DAY_SETS = {'weekdays': frozenset(range(5)), 'weekends': frozenset({5, 6}), 'daily': frozenset(range(7))}
ENTRY_KEYS = {'pause', 'mode', 'from', 'to', 'days'}


@dataclass(frozen=True)
class Window:
    pause: bool
    mode: str | None
    start: int              # minutes after midnight
    end: int                # minutes after midnight; at or before start: the next day
    days: frozenset         # weekdays it opens on, 0 = Monday

    @property
    def key(self):
        """What identifies it in the state file (its place in the list may change)."""
        what = 'pause' if self.pause else f'mode {self.mode}'
        days = ','.join(DAYS[d] for d in sorted(self.days))
        return f'{what} {_clock(self.start)}-{_clock(self.end)} {days}'

    @property
    def length(self):
        """Its length in minutes."""
        return (self.end - self.start) % 1440 or 1440

    def around(self, now):
        """(opened, closes) as datetimes when the local datetime NOW is inside an opening of it, else None."""
        for back in (0, 1):                       # opened today, or yesterday and runs past midnight
            day = now.date() - datetime.timedelta(days=back)
            if day.weekday() not in self.days:
                continue
            opened = datetime.datetime.combine(day, datetime.time()) + datetime.timedelta(minutes=self.start)
            closes = opened + datetime.timedelta(minutes=self.length)
            if opened <= now < closes:
                return opened, closes
        return None

    def next_open(self, now):
        """The first local datetime after NOW at which it opens."""
        for ahead in range(8):
            day = now.date() + datetime.timedelta(days=ahead)
            opened = datetime.datetime.combine(day, datetime.time()) + datetime.timedelta(minutes=self.start)
            if day.weekday() in self.days and opened > now:
                return opened
        raise AssertionError('a window opens at least once a week')   # days is never empty


def _clock(minutes):
    return f'{minutes // 60:02d}:{minutes % 60:02d}'


def parse_time(value, where):
    """'HH:MM' (or YAML 1.1's reading of an unquoted 22:00: the integer 1320, minutes) as minutes."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 1440:
        return value
    match = re.fullmatch(r'([01]?\d|2[0-3]):([0-5]\d)', str(value).strip()) if isinstance(value, str) else None
    if not match:
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            # YAML read an unquoted 25:00 as 1500: say it the way it was written
            raise ConfigError(f"{where}: {value // 60}:{value % 60:02d} is not a time of day (00:00 to 23:59; "
                              "quote times: '22:00')")
        raise ConfigError(f"{where}: expected a time such as '22:00', got {value!r}")
    return int(match.group(1)) * 60 + int(match.group(2))


def parse_days(value, where):
    """Day names (mon or monday, any case), ranges (mon-fri, fri-mon), weekdays, weekends or daily."""
    if value is None:
        return DAY_SETS['daily']
    items = [value] if isinstance(value, str) else value
    if not isinstance(items, list) or not items:
        raise ConfigError(f'{where}: expected day names such as [mon-fri] or weekdays')
    days = set()
    for item in items:
        text = str(item).strip().lower()
        if text in DAY_SETS:
            days |= DAY_SETS[text]
            continue
        ends = [_day(part, where) for part in text.split('-')]
        if len(ends) == 1:
            days.add(ends[0])
        elif len(ends) == 2:
            first, last = ends
            days |= {(first + i) % 7 for i in range((last - first) % 7 + 1)}
        else:
            raise ConfigError(f'{where}: {item!r}: expected a day or a range such as mon-fri')
    return frozenset(days)


def _day(text, where):
    name = text.strip()[:3]
    if name not in DAYS or not text.strip().isalpha():
        raise ConfigError(f'{where}: {text!r} is not a day (mon, tue, wed, thu, fri, sat, sun)')
    return DAYS.index(name)


def parse_schedule(raw, where='schedule'):
    """The config's `schedule:` list as Windows; ConfigError on a bad entry."""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError(f'{where}: expected a list of windows')
    windows = []
    for index, entry in enumerate(raw):
        at = f'{where}[{index}]'
        if not isinstance(entry, dict):
            raise ConfigError(f'{at}: expected a mapping with from, to and pause: true or mode: NAME')
        unknown = sorted(set(entry) - ENTRY_KEYS)
        if unknown:
            raise ConfigError(f'{at}: unknown key(s) {", ".join(map(repr, unknown))} '
                              f'(known: {", ".join(sorted(ENTRY_KEYS))})')
        pause, mode = entry.get('pause'), entry.get('mode')
        if pause not in (None, True, False):
            raise ConfigError(f'{at}: pause: expected true')
        if (pause is True) == (mode is not None):
            raise ConfigError(f'{at}: give either pause: true or mode: NAME')
        if mode is not None and (not isinstance(mode, str) or not mode.strip()):
            raise ConfigError(f'{at}: mode: expected a mode name')
        for key in ('from', 'to'):
            if key not in entry:
                raise ConfigError(f'{at}: {key}: missing (a time such as \'22:00\')')
        start, end = parse_time(entry['from'], f'{at}: from'), parse_time(entry['to'], f'{at}: to')
        if start == end:
            raise ConfigError(f'{at}: from and to are the same time')
        windows.append(Window(pause=pause is True, mode=mode.strip() if mode else None, start=start, end=end,
                              days=parse_days(entry.get('days'), f'{at}: days')))
    return windows
