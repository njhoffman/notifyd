from pathlib import Path

import yaml

from notifyd.config import load_config
from notifyd.importer import dump_config, import_deadd, import_dunst, parse_css

FIXTURES = Path(__file__).parent / 'fixtures'


def imported():
    return import_deadd((FIXTURES / 'deadd.yml').read_text(), (FIXTURES / 'deadd.css').read_text())


def test_this_desktops_deadd_config():
    config, report = imported()
    assert config['preset'] == 'deadd'
    assert config['width'] == 350
    assert config['position'] == {'margin': [30, 5], 'follow': 'mouse'}
    assert config['timeout'] == '8s'
    assert config['icon'] == {'size': 25}
    assert config['image'] == {'size': 75, 'margin-right': 0}
    # deadd.css here is exactly what the deadd preset has, so no style overrides
    assert 'style' not in config
    assert any('deadd.css' in line for line in report)


def test_modifications_become_rules():
    rules = {rule['match']['app']: rule for rule in imported()[0]['rules']}
    assert rules['Spotify'] == {'match': {'app': 'Spotify'}, 'timeout': '3s', 'class': 'Spotify',
                                'image': {'size': 80}}
    assert rules['backdrop'] == {'match': {'app': 'backdrop'}, 'image': {'size': 110}}
    assert rules['mpd-notification']['hide'] == ['title', 'app-icon', 'app-name']
    assert rules['mpd-notification']['image'] == {'margin-right': 15}
    assert rules['musicman']['hide'] == ['app-icon', 'app-name']


def test_dumped_config_loads_back():
    config, _ = imported()
    text = dump_config(dict(config))
    assert text.startswith('# notifyd config')
    loaded = load_config(text=text)
    assert loaded.warnings == []
    assert [rule.name for rule in loaded.rules] == ['Spotify', 'backdrop', 'Volume', 'tmux-session',
                                                   'mpd-notification', 'musicman']
    assert yaml.safe_load(text)['rules'][0]['timeout'] == '3s'


def test_css_differences_from_the_preset_are_kept():
    css = '''
    .blurredBG.notification { background: rgba(10, 10, 10, 0.9); }
    label { color: #ACF; }                 /* same as the preset, case aside */
    .title { font-weight: normal; font-size: 16px; }
    .notification.content { margin-left: 20px; margin-right: 20px; }
    '''
    config, _ = import_deadd('width: 300\n', css)
    assert config['style'] == {'background': 'rgba(10, 10, 10, 0.9)', 'title': {'weight': 'normal'},
                               'padding': [10, 20]}


def test_unsupported_keys_are_reported():
    yml = '''
notification-center: {hide-on-mouse-leave: true}
shortcuts: {}
notification:
  popup: {click-behavior: {dismiss: mouse1}}
  modifications:
    - match: {app-name: x, time: '1'}
      modify: {transient: true}
'''
    config, report = import_deadd(yml)
    text = '\n'.join(report)
    for needle in ('shortcuts', 'notification-center', 'click-behavior', 'match.time', 'modify.transient'):
        assert needle in text
    assert config['rules'] == [{'match': {'app': 'x'}}]


def test_parse_css_splits_selectors_and_drops_comments():
    rules = parse_css('/* c */ a, b.c { color: red; margin : 1px } d{}')
    assert rules == [('a', {'color': 'red', 'margin': '1px'}), ('b.c', {'color': 'red', 'margin': '1px'}),
                     ('d', {})]


# -- dunst -------------------------------------------------------------------------

def test_this_desktops_dunstrc():
    from notifyd.importer import import_dunst
    config, report = import_dunst((FIXTURES / 'dunstrc').read_text())
    assert config['preset'] == 'dunst'
    assert config['width'] == 250
    assert config['position'] == {'anchor': 'top-right', 'margin': [50, 15], 'follow': 'none'}
    assert config['timeout'] == '6s' and config['timeout-critical'] == '8s'
    assert config['click'] == {'left': 'dismiss', 'middle': 'default-action', 'right': 'dismiss-all'}
    # the dunst preset is this dunstrc, so only what it cannot know remains
    assert config['style'] == {'progress': {'height': 10}}
    assert 'idle-threshold' not in config         # 0: off
    assert any('format' in line for line in report)
    loaded = load_config(text=dump_config(dict(config), 'dunst'))
    assert loaded.warnings == []


DUNSTRC_RULES = '''
[global]
    font = "DejaVu Sans 10"
    transparency = 20
    idle_threshold = 120
    follow = keyboard
    shrink = yes

[urgency_low]
    background = "#222222"
    foreground = "#888888"
    timeout = 4

[urgency_normal]
    background = "#285577"
    timeout = 10

[spotify]
    appname = Spotify
    new_icon = spotify-client
    timeout = 12
    set_stack_tag = song

[mute_chat]
    appname = "*chat*"
    summary = "Re:?*"
    skip_display = yes
    history_ignore = yes
    script = ~/bin/log-chat

[urgent_mail]
    category = email.arrived
    msg_urgency = critical
    background = "#aa0000"
    frame_color = "#ff0000"
    format = "%s"

[regex]
    match_type = regex
    body = ^[0-9]+%$

[disabled]
    enabled = false
    appname = x
'''


def test_dunst_rules_and_globals():
    from notifyd.importer import import_dunst
    config, report = import_dunst(DUNSTRC_RULES)
    assert config['style']['font-family'] == 'DejaVu Sans'
    assert config['style']['font-size'] == '10pt'
    assert config['style']['background'] == 'rgba(40, 85, 119, 0.8)'      # transparency 20
    assert config['style']['low'] == {'background': 'rgba(34, 34, 34, 0.8)', 'foreground': '#888888'}
    assert config['idle-threshold'] == '2m'
    assert config['timeout'] == '10s'
    rules = {rule['name']: rule for rule in config['rules']}
    assert rules['low urgency'] == {'name': 'low urgency', 'match': {'urgency': 'low'}, 'timeout': '4s'}
    assert rules['spotify'] == {'name': 'spotify', 'match': {'app': 'Spotify'}, 'icon': {'name': 'spotify-client'},
                                'timeout': '12s', 'stack-tag': 'song'}
    assert rules['mute_chat']['match'] == {'app': '/^.*chat.*$/', 'summary': '/^Re:..*$/'}
    assert rules['mute_chat']['skip'] is True and rules['mute_chat']['history'] == {'keep': False}
    assert rules['mute_chat']['run'] == '~/bin/log-chat'
    assert rules['urgent_mail']['match'] == {'category': 'email.arrived', 'urgency': 'critical'}
    assert rules['urgent_mail']['style'] == {'background': '#aa0000', 'border-color': '#ff0000'}
    assert rules['regex']['match'] == {'body': '/^[0-9]+%$/'}
    assert 'disabled' not in rules
    text = '\n'.join(report)
    assert 'global.shrink' in text and '[urgent_mail] format' in text
    assert 'follow = keyboard' not in text and config['position']['follow'] == 'focus'   # follows focus
    loaded = load_config(text=dump_config(dict(config), 'dunst'))
    assert [rule.name for rule in loaded.rules][:2] == ['low urgency', 'spotify']


def test_glob_rules_match_like_dunst():
    from notifyd.importer import import_dunst
    from notifyd.model import Notification
    from notifyd.rules import resolve
    config, _ = import_dunst(DUNSTRC_RULES)
    loaded = load_config(text=dump_config(dict(config), 'dunst'))
    n = resolve(loaded, Notification(app='slack-chat-app', summary='Re: lunch'))
    assert 'mute_chat' in n.rules and n.settings['skip'] is True
    n = resolve(loaded, Notification(app='slack-chat-app', summary='Hi'))
    assert 'mute_chat' not in n.rules


def test_dunst_fullscreen():
    from notifyd.importer import import_dunst
    config, report = import_dunst('[global]\n    fullscreen = delay\n\n[game]\n    appname = Steam\n'
                                  '    fullscreen = pushback\n\n[video]\n    appname = mpv\n    fullscreen = show\n')
    assert config['fullscreen'] == 'delay'
    rules = {rule['name']: rule for rule in config['rules']}
    assert rules['game']['fullscreen'] == 'show' and rules['video']['fullscreen'] == 'show'
    assert '[game] fullscreen pushback: not supported, using show' in report
    assert not [line for line in report if 'global.fullscreen' in line]
    load_config(text=dump_config(dict(config), 'dunst'))


def test_dunst_ignore_dbusclose():
    from notifyd.importer import import_dunst
    config, report = import_dunst('[global]\n    ignore_dbusclose = true\n\n[chat]\n    appname = Signal\n'
                                  '    ignore_dbusclose = yes\n')
    assert config['ignore-close'] is True
    assert {r['name']: r for r in config['rules']}['chat']['ignore-close'] is True
    assert not [line for line in report if 'ignore_dbusclose' in line]
    load_config(text=dump_config(dict(config), 'dunst'))


def test_dunst_monitor_by_index_or_name():
    from notifyd.importer import import_dunst
    for value, expected in (('1', 1), ('DP-2', 'DP-2')):
        config, _report = import_dunst(f'[global]\n    monitor = {value}\n')
        assert config['position']['monitor'] == expected
    config, _report = import_dunst('[global]\n    monitor = 0\n    follow = none\n')
    assert config['position'] == {'follow': 'none'}                   # 0 is the default


def test_deadd_import_reports_bad_input_instead_of_failing():
    import pytest

    from notifyd.config import ConfigError
    config, report = import_deadd('notification: {popup: {default-timeout: 5s}}')
    assert config['timeout'] == '5s'
    config, report = import_deadd('notification: {modifications: [{match: [x], modify: {}}]}\nnotification-center: {}')
    assert any('modifications[0]: expected match' in line for line in report) and 'rules' not in config
    assert sum('notification-center' in line for line in report) == 1          # once, and not "not built yet"
    for text in ('- a\n- b', 'a: [', 'notification: 5'):
        with pytest.raises(ConfigError):
            import_deadd(text)


def test_deadd_popup_margins_win_and_margin_between_is_the_gap():
    config, _report = import_deadd('margin-top: 30\nmargin-right: 5\n'
                                   'notification: {popup: {margin-top: 50, margin-right: 40, margin-between: 20}}\n')
    assert config['position']['margin'] == [50, 40] and config['position']['gap'] == 20
    config, _report = import_deadd('margin-top: 30\nmargin-right: 5\n')
    assert config['position']['margin'] == [30, 5] and 'gap' not in config['position']   # as before


def test_import_writes_a_file_refuses_to_overwrite_and_force_replaces(tmp_path, monkeypatch, capsys):
    import pytest

    from notifyd.cli import main
    rc = str(FIXTURES / 'dunstrc')
    out = tmp_path / 'out.yaml'
    assert main(['import', 'dunst', '--rc', rc, '-o', str(out)]) == 0
    written = out.read_text()
    assert load_config(out).settings and f'wrote {out}' in capsys.readouterr().err
    out.write_text('mine: true\n')
    with pytest.raises(SystemExit) as refused:
        main(['import', 'dunst', '--rc', rc, '-o', str(out)])
    assert 'exists (--force replaces it)' in str(refused.value) and out.read_text() == 'mine: true\n'
    assert main(['import', 'dunst', '--rc', rc, '-o', str(out), '--force']) == 0
    assert out.read_text() == written
    # -o config: the default config path, under XDG_CONFIG_HOME, its directory made
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))
    assert main(['import', 'dunst', '--rc', rc, '-o', 'config']) == 0
    assert (tmp_path / 'xdg' / 'notifyd' / 'config.yaml').read_text() == written


def test_import_dunst_drops_values_notifyd_would_not_read_and_the_result_loads(tmp_path, capsys):
    from notifyd.cli import main
    rc = tmp_path / 'dunstrc'
    rc.write_text('[global]\nhistory_length = lots\nidle_threshold = soon\n'
                  '[urgency_low]\ntimeout = abc\n[urgency_normal]\ntimeout = 5\n'
                  '[spam]\nappname = spam\ntimeout = later\n')
    config, report = import_dunst(rc.read_text())
    assert 'history' not in config and 'idle-threshold' not in config
    assert "urgency_low.timeout 'abc': not a duration (ignored)" in report
    assert "[spam] timeout 'later': not a duration (ignored)" in report
    assert "global.history_length 'lots': not a whole number (ignored)" in report
    out = tmp_path / 'out.yaml'
    assert main(['import', 'dunst', '--rc', str(rc), '-o', str(out)]) == 0
    assert load_config(out).settings                                   # notifyd check would pass it
    assert 'not a duration' in capsys.readouterr().err


def test_import_refuses_files_that_are_not_utf8(tmp_path):
    import pytest

    from notifyd.cli import main
    rc = tmp_path / 'dunstrc'
    rc.write_bytes(b'[global]\nfont = Caf\xe9\n')
    with pytest.raises(SystemExit) as dunst:
        main(['import', 'dunst', '--rc', str(rc)])
    assert str(dunst.value) == f'notifyd import: {rc}: not UTF-8 text'
    yml, css = tmp_path / 'deadd.yml', tmp_path / 'deadd.css'
    yml.write_text('notification: {}\n')
    css.write_bytes(b'.title { color: \xff; }\n')
    with pytest.raises(SystemExit) as deadd:
        main(['import', 'deadd', '--yml', str(yml), '--css', str(css)])
    assert str(deadd.value) == f'notifyd import: {css}: not UTF-8 text'


def test_import_refuses_a_result_that_does_not_load(tmp_path, monkeypatch):
    import pytest

    import notifyd.importer
    from notifyd.cli import main
    monkeypatch.setattr(notifyd.importer, 'import_dunst', lambda _text: ({'timeout': 'whenever'}, []))
    rc, out = tmp_path / 'dunstrc', tmp_path / 'out.yaml'
    rc.write_text('[global]\n')
    with pytest.raises(SystemExit) as refused:
        main(['import', 'dunst', '--rc', str(rc), '-o', str(out)])
    assert 'does not load' in str(refused.value) and 'nothing written' in str(refused.value)
    assert not out.exists()
