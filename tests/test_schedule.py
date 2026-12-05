"""schedule: windows of the week (pure: local datetimes in, no clock)."""

import datetime

import pytest
import yaml

from notifyd.config import ConfigError
from notifyd.schedule import parse_days, parse_schedule, parse_time

MON = datetime.datetime(2026, 12, 7)       # a Monday


def at(day, hour, minute=0):
    return MON + datetime.timedelta(days=day, hours=hour, minutes=minute)


def test_times_quoted_or_as_yaml_reads_them_unquoted():
    raw = yaml.safe_load('a: 22:00\nb: 07:00\nc: 9:30\nd: "23:59"')
    assert [parse_time(raw[k], k) for k in 'abcd'] == [1320, 420, 570, 1439]
    for bad in ('24:00', '7', 'noon', True, '12:60'):
        with pytest.raises(ConfigError, match='expected a time'):
            parse_time(bad, 'from')
    with pytest.raises(ConfigError, match=r"25:00 is not a time of day .*quote times"):
        parse_time(yaml.safe_load('t: 25:00')['t'], 'from')                 # YAML's 1500


def test_days_names_ranges_and_sets():
    assert parse_days(None, 'd') == frozenset(range(7))
    assert parse_days('weekdays', 'd') == frozenset(range(5))
    assert parse_days(['Sat', 'sunday'], 'd') == frozenset({5, 6})
    assert parse_days(['mon-wed', 'fri'], 'd') == frozenset({0, 1, 2, 4})
    assert parse_days('fri-mon', 'd') == frozenset({4, 5, 6, 0})          # a range wraps the week
    for bad in ('someday', ['mon-tue-wed'], [], 'mo1'):
        with pytest.raises(ConfigError):
            parse_days(bad, 'd')


def test_entries_need_from_to_and_one_of_pause_or_mode():
    good = parse_schedule([{'pause': True, 'from': '22:00', 'to': '07:00', 'days': 'weekdays'},
                           {'mode': 'focus', 'from': '09:00', 'to': '12:00'}])
    assert [(w.pause, w.mode, w.start, w.end) for w in good] == [(True, None, 1320, 420),
                                                                 (False, 'focus', 540, 720)]
    assert good[0].key == 'pause 22:00-07:00 mon,tue,wed,thu,fri'
    assert parse_schedule(None) == []
    for bad, message in (
            ({'from': '1:00', 'to': '2:00'}, 'either pause: true or mode'),
            ({'pause': True, 'mode': 'x', 'from': '1:00', 'to': '2:00'}, 'either pause: true or mode'),
            ({'pause': True, 'to': '2:00'}, 'from: missing'),
            ({'pause': True, 'from': '2:00', 'to': '2:00'}, 'the same time'),
            ({'pause': True, 'from': '1:00', 'to': '2:00', 'when': 'x'}, "unknown key"),
            ({'mode': '', 'from': '1:00', 'to': '2:00'}, 'expected a mode name'),
            ('pause at night', 'expected a mapping')):
        with pytest.raises(ConfigError, match=message):
            parse_schedule([bad])
    with pytest.raises(ConfigError, match='expected a list'):
        parse_schedule({'pause': True})


def test_a_window_past_midnight_belongs_to_the_day_it_opens():
    night, = parse_schedule([{'pause': True, 'from': '22:00', 'to': '07:00', 'days': 'mon-fri'}])
    assert night.around(at(0, 21, 59)) is None
    assert night.around(at(0, 22)) == (at(0, 22), at(1, 7))
    assert night.around(at(1, 6, 59)) == (at(0, 22), at(1, 7))               # Tuesday morning: Monday's
    assert night.around(at(1, 7)) is None
    assert night.around(at(5, 23)) is None                                  # Saturday night: not opened
    assert night.around(at(5, 6)) == (at(4, 22), at(5, 7))                 # Saturday morning: Friday's
    assert night.next_open(at(0, 23)) == at(1, 22)
    assert night.next_open(at(4, 23)) == at(7, 22)                         # Friday night: next Monday


def test_a_window_inside_one_day():
    focus, = parse_schedule([{'mode': 'focus', 'from': '09:00', 'to': '12:00', 'days': ['wed']}])
    assert focus.around(at(2, 10)) == (at(2, 9), at(2, 12)) and focus.around(at(2, 12)) is None
    assert focus.next_open(at(2, 9)) == at(9, 9)                           # opening now is not "next"
