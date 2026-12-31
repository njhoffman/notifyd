"""share/systemd/notifyd.service: the user unit `just install` links."""

import configparser
from pathlib import Path

import pytest

UNIT = Path(__file__).resolve().parents[1] / 'share/systemd/notifyd.service'


def service():
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str
    parser.read(UNIT)
    return parser['Service']


def test_unit_claims_no_bus_name():
    # Another unit naming org.freedesktop.Notifications (dunst's) would make
    # systemd refuse whichever of the two it loads second.
    assert 'BusName' not in service()
    assert service().get('Type', 'simple') == 'simple'


def test_unit_runs_the_daemon_and_restarts():
    assert service()['ExecStart'] == '%h/.local/bin/notifyd daemon'
    # on failure only: a daemon replaced by `notifyd daemon --replace` exits cleanly and stays down
    assert service()['Restart'] == 'on-failure'


def test_odd_mpris_metadata_is_left_out():
    from notifyd.mpris import _state
    assert _state('org.mpris.MediaPlayer2.x', {'Metadata': 'oops'})['title'] == ''
    state = _state('org.mpris.MediaPlayer2.x', {'Metadata': {'xesam:title': 5, 'xesam:artist': ['A', 3, None, 'B'],
                                                            'mpris:artUrl': ['x']}, 'PlaybackStatus': 7})
    assert (state['title'], state['artist'], state['art'], state['status']) == ('', 'A, B', '', 'Stopped')


def test_the_desktop_icon_cache_is_capped(monkeypatch):
    from notifyd import images
    monkeypatch.setattr(images, '_desktop_icons', {})
    for i in range(images.DESKTOP_ICONS_KEPT + 50):
        images.desktop_icon(f'no-such-app-{i}')
    assert len(images._desktop_icons) == images.DESKTOP_ICONS_KEPT


def test_an_art_prune_racing_another_keeps_the_download(tmp_path, monkeypatch):
    import errno

    from notifyd import art
    for i in range(5):
        (tmp_path / f'f{i}').write_bytes(b'x')
    real_stat = type(tmp_path).stat
    def flaky_stat(self, *a, **k):                 # another prune deleted it meanwhile
        if self.name == 'f2':
            raise FileNotFoundError(errno.ENOENT, 'gone', str(self))
        return real_stat(self, *a, **k)
    monkeypatch.setattr(type(tmp_path), 'stat', flaky_stat)
    monkeypatch.setattr(art, 'KEEP', 2)
    art._prune(tmp_path)                           # no exception
    assert len([p for p in tmp_path.iterdir()]) <= 3


def test_mpris_pick_prefers_playing_and_passes_over_ignored_players():
    from notifyd.mpris import _state, pick

    def player(name, status, title='song'):
        return _state(f'org.mpris.MediaPlayer2.{name}', {'PlaybackStatus': status,
                                                           'Metadata': {'xesam:title': title}})
    spotify = player('spotify', 'Paused')
    firefox = player('firefox.instance_1_42', 'Playing')
    assert firefox['player'] == 'firefox'                          # the instance suffix is not the name
    assert pick([spotify, firefox]) is firefox                     # playing before paused
    assert pick([spotify, firefox], ignore=['Firefox']) is spotify     # any case
    assert pick([firefox], ignore=['firefox']) is None
    assert pick([player('mpv', 'Stopped'), player('vlc', 'Playing', title='')]) is None   # stopped, no title
    assert pick([None, spotify]) is spotify                        # a player that did not answer


def test_a_restart_leaves_what_it_started():
    assert service()['KillMode'] == 'process'


def test_seen_once_warns_once_per_key_and_keeps_only_the_last_ones():
    from notifyd.images import SeenOnce
    seen = SeenOnce(kept=3)
    assert seen.first('/tmp/a.png') and not seen.first('/tmp/a.png')
    for i in range(100):                                  # a new temp path each time
        assert seen.first(f'/tmp/x{i}.png')
    assert len(seen) == 3
    assert seen.first('/tmp/a.png')                       # pushed out long ago: warned again
    seen.clear()
    assert len(seen) == 0


def test_split_at_line_keeps_each_part_valid_markup():
    from notifyd.markup import parses, split_at_line
    head, tail = split_at_line('<span size="small"><b>a\nb</b>\nc</span>\nd', 1)
    assert (head, tail) == ('<span size="small"><b>a</b></span>', '<span size="small"><b>b</b>\nc</span>\nd')
    assert parses(head) and parses(tail)
    assert split_at_line('a\nb\nc', 2) == ('a\nb', 'c')
    assert split_at_line('a\nb', 5) == ('a\nb', '')            # no more lines than that
    assert split_at_line('a\nb', 0) == ('', 'a\nb')
    assert split_at_line('<a href="x\ny">l</a>\nz', 1) == ('<a href="x\ny">l</a>', 'z')   # a break in a tag


def test_image_wrap_setting_and_hint():
    from notifyd.config import ConfigError, load_config, parse_wrap
    from notifyd.rules import hint_settings
    assert [parse_wrap(v) for v in (False, None, 'off', True, 'auto', 'TRUE', 4, '7')] == \
        [False, False, False, 'auto', 'auto', 'auto', 4, 7]
    for bad in (0, -1, 'below', 2.5, [], 1001):
        with pytest.raises(ConfigError):
            parse_wrap(bad)
    assert load_config(text='image: {wrap: 4}').settings['image']['wrap'] == 4
    with pytest.raises(ConfigError, match=r'image\.wrap'):
        load_config(text='image: {wrap: under}')
    assert hint_settings({'x-notifyd-wrap': '3'}) == {'image': {'wrap': 3}}
    assert hint_settings({'x-notifyd-wrap': 'nonsense'}) == {}         # a value that makes no sense: not sent


def test_how_long_ago():
    from notifyd.clock import ago
    assert [ago(s) for s in (-5, 59, 60, 3599, 3600, 86399, 86400, 200_000)] == [
        'now', 'now', '1 min ago', '59 min ago', '1 h ago', '23 h ago', '1 d ago', '2 d ago']


def test_track_times_lengths_and_the_order_of_players():
    from notifyd.mpris import _state, candidates, track_time
    assert [track_time(s * 1_000_000) for s in (-1, 7, 187, 3723)] == ['0:00', '0:07', '3:07', '1:02:03']

    def state(name, status='Playing', length=5_000_000, track='/t/1', **props):
        return _state(f'org.mpris.MediaPlayer2.{name}', {'PlaybackStatus': status, 'Metadata': {
            'xesam:title': name, 'mpris:length': length, 'mpris:trackid': track}, **props})
    good = state('a', CanSeek=True, Rate=1.5)
    assert (good['length'], good['track'], good['can_seek'], good['rate']) == (5_000_000, '/t/1', True, 1.5)
    odd = state('a', length='long', track='not a path', CanSeek='yes', Rate=float('nan'))
    assert (odd['length'], odd['track'], odd['can_seek'], odd['rate']) == (0, '', False, 1.0)
    assert state('a', length=-5)['length'] == state('a', length=2**62)['length'] == 0
    states = [state('b', 'Paused'), state('c'), state('a'), state('d', 'Stopped')]
    assert [s['player'] for s in candidates(states)] == ['c', 'a', 'b']
