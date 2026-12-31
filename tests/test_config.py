import re

import pytest

from notifyd.config import (
    DEFAULTS,
    ConfigError,
    deep_merge,
    format_duration,
    load_config,
    load_preset,
    parse_duration,
    preset_names,
)


@pytest.mark.parametrize('value, ms', [
    (8000, 8000), ('8s', 8000), ('1500ms', 1500), ('2m', 120000), ('1.5s', 1500), ('never', 0), (0, 0), ('250', 250),
])
def test_parse_duration(value, ms):
    assert parse_duration(value) == ms


@pytest.mark.parametrize('value', ['soon', -1, True, '8 hours', None, [1]])
def test_parse_duration_rejects(value):
    with pytest.raises(ConfigError):
        parse_duration(value)


@pytest.mark.parametrize('ms, text', [(0, 'never'), (8000, '8s'), (1500, '1500ms'), (120000, '2m')])
def test_format_duration(ms, text):
    assert format_duration(ms) == text


def test_deep_merge_merges_dicts_and_replaces_the_rest():
    base = {'a': {'x': 1, 'y': 2}, 'b': [1, 2], 'c': 1}
    merged = deep_merge(base, {'a': {'y': 3}, 'b': [9]})
    assert merged == {'a': {'x': 1, 'y': 3}, 'b': [9], 'c': 1}
    assert base['a']['y'] == 2   # not changed in place


def test_empty_config_is_the_defaults():
    config = load_config(text='')
    assert config.settings['preset'] == 'deadd'
    assert config.settings['timeout'] == DEFAULTS['timeout']
    assert config.rules == [] and config.warnings == []


def test_missing_file_is_the_defaults(tmp_path):
    config = load_config(tmp_path / 'nope.yaml')
    assert config.settings['width'] == 350


def test_user_values_override_defaults():
    config = load_config(text='width: 400\ntimeout: 12s\nposition: {anchor: bottom-left}\n')
    assert config.settings['width'] == 400
    assert config.settings['timeout'] == 12000
    assert config.settings['position']['anchor'] == 'bottom-left'
    assert config.settings['position']['gap'] == 10   # the rest of position stays


def test_unknown_keys_warn_and_are_ignored():
    config = load_config(text='widht: 400\n')
    assert config.warnings == ["unknown key 'widht' (ignored)"]
    assert config.settings['width'] == 350


def test_unknown_hide_part_warns():
    config = load_config(text='hide: [app-name, sparkles]\n')
    assert config.settings['hide'] == ['app-name']
    assert 'sparkles' in config.warnings[0]


@pytest.mark.parametrize('text', ['[1, 2]', 'timeout: soon', 'markup: html', 'preset: nonexistent', 'a: [b',
                                  'rules: {app: x}'])
def test_broken_configs_raise(text):
    with pytest.raises(ConfigError):
        load_config(text=text)


def test_bundled_presets_load_and_have_valid_colors():
    names = preset_names()
    assert {'deadd', 'dunst', 'minimal', 'card', 'tokyonight', 'high-contrast'} <= set(names)
    for name in names:
        style = load_preset(name)['style']
        for key, value in style.items():
            values = value.values() if isinstance(value, dict) else [value]
            for item in values:
                # an unquoted rgba(...) in a YAML flow mapping splits at its commas
                if isinstance(item, str) and item.startswith('rgba'):
                    assert item.endswith(')'), f'{name}.{key}: {item}'


def test_bundled_presets_have_the_documented_classes_and_a_source():
    from pathlib import Path

    import notifyd
    bundled = sorted((Path(notifyd.__file__).parent / 'presets').glob('*.yaml'))
    assert len(bundled) >= 17
    for path in bundled:
        style = load_preset(path.stem)['style']
        assert {'accent', 'muted', 'good', 'warn', 'bad', 'tag'} <= set(style.get('classes', {})), path.stem
        assert {'background', 'foreground'} <= set(style), path.stem


def test_deadd_preset_matches_deadd_css():
    style = load_preset('deadd')['style']
    assert style['background'] == 'rgba(0, 0, 0, 0.8)'
    assert style['foreground'] == '#acf'
    assert style['title'] == {'size': '16px', 'weight': 'bold'}
    assert style['critical'] == {'background': 'rgba(255, 0, 0, 0.5)', 'foreground': '#faa'}


def test_user_presets_shadow_bundled_ones(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    (tmp_path / 'notifyd' / 'presets').mkdir(parents=True)
    (tmp_path / 'notifyd' / 'presets' / 'deadd.yaml').write_text('description: mine\nstyle: {foreground: red}\n')
    assert load_preset('deadd')['style'] == {'foreground': 'red'}


def test_preset_descriptions_are_read_whole():
    # an unquoted ' #acf' in YAML starts a comment and cut the description there
    from pathlib import Path

    import notifyd
    presets = Path(notifyd.__file__).parent / 'presets'
    for name in preset_names():
        path = presets / f'{name}.yaml'
        if not path.exists():
            continue                           # a user preset elsewhere
        first = path.read_text().splitlines()[0]
        assert first.startswith('description: '), path
        raw = first[len('description: '):].strip().strip('\'"')
        assert load_preset(name)['description'] == raw, name


@pytest.mark.parametrize('text, message', [
    ('width: wide', 'width: expected a whole number >= 0'),
    ('image: {size: -3}', 'image.size: expected a whole number >= 0'),
    ('icon: {size: 1.5}', 'icon.size: expected a whole number >= 0'),
    ('body: {max-lines: true}', 'body.max-lines'),
    ('position: {gap: x}', 'position.gap: expected a whole number,'),
    ('rules:\n- match: {app: a}\n  width: big', 'width: expected a whole number >= 0'),
])
def test_numeric_settings_are_checked(text, message):
    with pytest.raises(ConfigError, match=re.escape(message)):
        load_config(text=text)


def test_numeric_settings_accept_digit_strings_and_negative_offsets():
    config = load_config(text="width: '420'\nposition: {gap: -4}\nimage: {margin-right: -2}")
    assert config.settings['width'] == 420
    assert config.settings['position']['gap'] == -4
    assert config.settings['image']['margin-right'] == -2


def test_an_unreadable_preset_is_a_config_error(tmp_path, monkeypatch):
    from notifyd import config as config_module
    monkeypatch.setattr(config_module, 'preset_dirs', lambda: [tmp_path])
    (tmp_path / 'broken.yaml').write_bytes(b'\xff\xfe style: x')
    with pytest.raises(ConfigError, match='preset broken'):
        config_module.load_preset('broken')


def test_fullscreen_setting_is_checked():
    assert load_config(text='fullscreen: delay').settings['fullscreen'] == 'delay'
    assert load_config(text='').settings['fullscreen'] == 'show'      # not the user's own config
    with pytest.raises(ConfigError, match='fullscreen: expected show or delay'):
        load_config(text='fullscreen: pushback')


def test_lock_settings():
    config = load_config(text='lock: {pause: true}')
    assert config.settings['lock'] == {'pause': True, 'processes': ['i3lock', 'xsecurelock', 'slock',
                                                                     'betterlockscreen']}
    with pytest.raises(ConfigError, match=r'lock\.pause'):
        load_config(text='lock: {pause: maybe}')
    with pytest.raises(ConfigError, match=r'lock\.processes'):
        load_config(text='lock: {processes: i3lock}')
    with pytest.raises(ConfigError, match='lock'):
        load_config(text='rules:\n- match: {app: a}\n  lock: {pause: true}\n')


def test_ignore_close_is_a_boolean():
    assert load_config(text='').settings['ignore-close'] is False
    with pytest.raises(ConfigError, match='ignore-close'):
        load_config(text='ignore-close: sometimes')


def test_mpris_ignore_is_a_list_of_names():
    assert load_config(text='center: {mpris-ignore: [firefox]}').settings['center']['mpris-ignore'] == ['firefox']
    with pytest.raises(ConfigError, match=r'center\.mpris-ignore'):
        load_config(text='center: {mpris-ignore: firefox}')


def test_center_buttons_are_checked():
    buttons = load_config(text='center: {buttons: [{label: Wifi, run: nmcli r wifi on, state: "true"}]}')
    assert buttons.settings['center']['buttons'][0]['label'] == 'Wifi'
    with pytest.raises(ConfigError, match=r'center\.buttons'):
        load_config(text='center: {buttons: [{label: Wifi}]}')


def test_position_follow_and_monitor_by_name():
    config = load_config(text='position: {follow: focus, monitor: DP-1}\n')
    assert config.settings['position']['follow'] == 'focus'
    assert config.settings['position']['monitor'] == 'DP-1'
    assert load_config(text="position: {monitor: '1'}\n").settings['position']['monitor'] == 1
    with pytest.raises(ConfigError):
        load_config(text='position: {follow: keyboard}\n')
    with pytest.raises(ConfigError):
        load_config(text='position: {monitor: -1}\n')


@pytest.mark.parametrize('text', ['history: {size: -1}', 'history: {size: abc}', 'history: 5',
                                  'history: {size: null}'])
def test_bad_history_settings_are_config_errors(text):
    with pytest.raises(ConfigError):
        load_config(text=text)


def test_a_config_file_that_is_not_utf8(tmp_path):
    path = tmp_path / 'config.yaml'
    path.write_bytes(b'timeout: 5s\n# caf\xe9\n')
    with pytest.raises(ConfigError, match='not UTF-8'):
        load_config(path)


@pytest.mark.parametrize('text', [
    'max-visible: many', 'stack-duplicates: "no"', 'position: {margin: "30 5"}', 'position: {margin: [1, 2, 3]}',
    'center: {width: wide}', 'center: {cards: lots}', 'center: {side: middle}', 'center: {group: "yes"}',
    'click: {left: open-it}', 'click: {left: "exec:"}', 'click: {top: dismiss}', 'click: dismiss',
    'log: {level: chatty}', 'log: {format: xml}', 'history: {keep: 1}',
    'rules:\n  - match: {app: x}\n    preset: nosuchpreset\n',
])
def test_values_that_would_fail_at_runtime_are_config_errors(text):
    with pytest.raises(ConfigError):
        load_config(text=text)


def test_good_shapes_still_load():
    config = load_config(text='max-visible: 3\nposition: {margin: [30, 5.5]}\nclick: {middle: "exec: true"}\n'
                              'center: {side: left, cards: 10}\nlog: {level: warn}\n')
    assert config.settings['max-visible'] == 3 and config.settings['click']['middle'] == 'exec: true'


@pytest.mark.parametrize('text', [
    'position: top-right', 'image: 50', 'icon: 25', 'center: false', 'fade: 100', 'lock: true', 'log: debug',
    'style: red', 'title: 2', 'body: 3', 'style: {title: 5}', 'style: {classes: {accent: red}}',
    'style: {progress: 4}', 'icon: {name: 5}', 'image: {path: [a]}', 'center: {toggle-key: 5}',
    'center: {brightness: "no"}', 'group-by: 5', 'group-by: [[app]]', 'timeout: .inf', 'timeout: .nan',
    'center: {sliders: [{label: x, get: a}]}', 'center: {sliders: [{label: x, get: a, set: b, min: 5, max: 5}]}',
    'on-expire: stay', 'time-format: 5', 'time-format: relative', 'center: {time-format: ""}',
    'timeout: 2000h', 'timeout: ' + '9' * 400 + 'h', 'snooze-default: never', 'snooze-default: 800h',
    'rules: [{match: {app: a}, image: 40}]', 'rules: [{match: {app: a}, position: top-left}]',
    'rules: [{match: {app: a}, style: {classes: {accent: red}}}]',
])
def test_values_that_would_lose_popups_are_errors(text):
    with pytest.raises(ConfigError):
        load_config(text=text)


@pytest.mark.parametrize('section', sorted(k for k, v in DEFAULTS.items() if isinstance(v, dict)))
def test_an_empty_section_is_its_defaults(section):
    assert load_config(text=f'{section}:\n').settings[section] == load_config(text='').settings[section]


def test_an_empty_section_in_a_rule_changes_nothing():
    rule, = load_config(text='rules:\n  - match: {app: a}\n    image:\n    position:\n    width: 300\n').rules
    assert rule.modify == {'width': 300}


def test_unknown_keys_in_a_section_are_warned_of():
    config = load_config(text='position: {anchr: top-left}\ncenter: {hide_on_leave: false}\n'
                              'style: {anything: 1}\nrules: [{match: {app: a}, icon: {sise: 4}}]\n')
    assert config.warnings == ["config: unknown key 'position.anchr' (ignored)",
                               "config: unknown key 'center.hide_on_leave' (ignored)",
                               "rules[0]: unknown key 'icon.sise' (ignored)"]


def test_a_preset_with_a_broken_style_is_an_error(tmp_path, monkeypatch):
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    presets = tmp_path / 'notifyd' / 'presets'
    presets.mkdir(parents=True)
    (presets / 'mine.yaml').write_text('style: {classes: {accent: red}}\n')
    with pytest.raises(ConfigError, match=r'preset mine: style\.classes\.accent'):
        load_config(text='preset: mine')


@pytest.mark.parametrize('name', preset_names())
def test_every_preset_loads(name):
    assert load_preset(name)['style']


@pytest.mark.parametrize('text', ['x: 2026-13-45', 'a: ' + '[' * 3000, 'position: {gap: }', 'image: {margin-right: }',
                                  'position: {margin: .inf}', 'position: {margin: [.nan, 3]}'])
def test_yaml_that_python_or_the_drawing_cannot_take_is_a_config_error(text):
    with pytest.raises(ConfigError):
        load_config(text=text)


def test_a_preset_with_a_bad_date_is_a_config_error(tmp_path, monkeypatch):
    from notifyd.config import load_preset
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    (tmp_path / 'notifyd' / 'presets').mkdir(parents=True)
    (tmp_path / 'notifyd' / 'presets' / 'odd.yaml').write_text('x: 2026-13-45')
    with pytest.raises(ConfigError, match='preset odd'):
        load_preset('odd')


def test_days_and_weeks():
    assert parse_duration('7d') == 7 * 86400_000 and parse_duration('2w') == 14 * 86400_000
    with pytest.raises(ConfigError, match='at most 49 days'):
        parse_duration('8w')


def test_include_merges_files_and_joins_rules(tmp_path):
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'common.yaml').write_text(
        'include: more.yaml\ntimeout: 3s\nmax-width: 500\nposition: {gap: 4, x: 5}\nrules: [{match: {app: a}}]\n')
    (tmp_path / 'sub' / 'more.yaml').write_text('timeout: 1s\nmax-visible: 2\nrules: [{width: 1}, {width: 2}]\n')
    main = tmp_path / 'config.yaml'
    main.write_text('include: [sub/common.yaml, sub/more.yaml, gone.yaml]\nwidth: 300\n'
                    'position: {anchor: center}\nrules: [{width: 3}]\n')
    config = load_config(main)
    settings = config.settings
    assert (settings['timeout'], settings['max-visible'], settings['width']) == (3000, 2, 300)
    assert settings['max-width'] is None and settings['position']['gap'] == 4 and settings['position']['x'] is None
    assert [rule.name for rule in config.rules] == ['rule1', 'rule2', 'a', 'rule4']
    assert config.warnings == [f'{main}: include: {tmp_path}/gone.yaml: no such file']
    assert config.files == [main, *(tmp_path / name for name in ('sub/common.yaml', 'sub/more.yaml', 'gone.yaml'))]


def test_include_names_the_file_of_a_problem_and_refuses_loops(tmp_path):
    main, other = tmp_path / 'config.yaml', tmp_path / 'other.yaml'
    main.write_text('include: other.yaml\n')
    other.write_text('typo: 1\n')
    assert load_config(main).warnings == [f"{other}: unknown key 'typo' (ignored)"]
    for text, message in (('width: wide', 'width: expected'), ('rules: [{nope: 1}]', r'rules\[0\]: unknown'),
                          ('- a', 'expected a mapping'), ('a: [', 'while parsing'), ('preset: nope', 'unknown preset'),
                          ('include: config.yaml', 'it includes this file'), ('include: other.yaml', 'includes this')):
        other.write_text(text)
        files = []
        with pytest.raises(ConfigError, match=message) as error:
            load_config(main, files=files)
        assert str(other) in str(error.value) and other in files, text
    main.write_text('include: {a: b}\n')
    with pytest.raises(ConfigError, match='expected a file or a list of files'):
        load_config(main)
