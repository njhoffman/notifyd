"""Help, version, the man page and the completion scripts."""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from notifyd import __version__
from notifyd.cli import build_parser, main, subparser
from notifyd.completion import all_nodes, script, walk
from notifyd.send import build_parser as send_parser

ROOT = Path(__file__).resolve().parent.parent
MAN = ROOT / 'share' / 'man' / 'man1' / 'notifyd.1'
NOTIFYD = [sys.executable, str(ROOT / 'bin' / 'notifyd')]
NOTIFYD_SEND = [sys.executable, str(ROOT / 'bin' / 'notifyd-send')]


def commands():
    return [node.path[1:] for node in all_nodes(walk(build_parser())) if len(node.path) > 1]


def test_version_flags_and_command(capsys):
    for argv in (['--version'], ['-V']):
        with pytest.raises(SystemExit) as exit_info:
            main(argv)
        assert exit_info.value.code == 0
        assert capsys.readouterr().out.strip() == f'notifyd {__version__}'
    assert main(['version']) == 0
    assert capsys.readouterr().out.strip() == f'notifyd {__version__}'


@pytest.mark.parametrize('path', commands(), ids=' '.join)
def test_every_command_has_help(path, capsys):
    flag = '--help'   # send keeps -h for --hint
    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args([*path, flag])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith('notifyd ' + ' '.join(path) + ' - ')
    if path != ['send']:
        with pytest.raises(SystemExit):
            build_parser().parse_args([*path, '-h'])


def test_send_help_through_main():
    result = subprocess.run([*NOTIFYD, 'send', '--help'], capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert '--hint=TYPE:NAME:VALUE' in result.stdout and '\nExamples:\n' in result.stdout


def test_notifyd_send_help_and_version():
    result = subprocess.run([*NOTIFYD_SEND, '--help'], capture_output=True, text=True, check=False)
    assert result.returncode == 0 and result.stdout.startswith('notifyd-send - ')
    for section in ('Usage:', 'Switches:', 'Examples:', '--completion=SHELL'):
        assert section in result.stdout
    for flag in ('-v', '--version'):
        result = subprocess.run([*NOTIFYD_SEND, flag], capture_output=True, text=True, check=False)
        assert result.stdout.strip() == f'notifyd-send {__version__}'
    result = subprocess.run([*NOTIFYD_SEND], capture_output=True, text=True, check=False)
    assert result.returncode == 2 and 'a summary is required' in result.stderr


def test_every_option_has_help_text():
    for node in all_nodes(walk(build_parser())):
        for option in node.options:
            assert option.help, f'{" ".join(node.path)} {option.flags}'
        for positional in node.positionals:
            assert positional.help, f'{" ".join(node.path)} {positional.name}'


def test_help_command(capsys):
    assert main(['help', 'ctl', 'history']) == 0
    assert capsys.readouterr().out.startswith('notifyd ctl history - ')
    assert main(['help']) == 0
    assert '\nCommands:\n' in capsys.readouterr().out
    assert main(['help', 'nope']) == 2
    assert subparser(build_parser(), ['ctl', 'nope']) is None


# -- man page ---------------------------------------------------------------------

def man_text():
    return MAN.read_text().replace('\\-', '-')


def test_version_file_matches():
    assert (MAN.parents[3] / 'VERSION').read_text().strip() == __version__, 'bump VERSION and __version__ together'


def test_man_page_version_matches():
    assert f'"notifyd {__version__}"' in MAN.read_text().splitlines()[0]


def test_man_page_names_every_command_and_option():
    text = man_text()
    missing = []
    for node in all_nodes(walk(build_parser())):
        for name in node.path[1:]:
            if not re.search(rf'(?<![\w-]){re.escape(name)}(?![\w-])', text):
                missing.append(name)
        for option in node.options:
            for flag in option.flags:
                if flag not in ('-h', '--help') and flag not in text:
                    missing.append(f'{" ".join(node.path)} {flag}')
    assert missing == []


def test_man_page_names_every_notifyd_send_option():
    text = man_text()
    flags = [f for a in send_parser('notifyd-send', standalone=True)._actions for f in a.option_strings]
    assert [f for f in flags if f not in ('-h', '--help') and f not in text] == []
    assert 'notifyd-send' in text and (MAN.parent / 'notifyd-send.1').read_text().startswith('.TH NOTIFYD\\-SEND 1')


@pytest.mark.skipif(not shutil.which('groff'), reason='needs groff')
def test_man_page_renders_without_warnings():
    result = subprocess.run(['groff', '-man', '-ww', '-z', str(MAN)], capture_output=True, text=True, check=False)
    assert result.returncode == 0 and result.stderr == ''


# -- completions --------------------------------------------------------------------

@pytest.mark.parametrize('shell, checker', [('bash', ['bash', '-n']), ('zsh', ['zsh', '-n']),
                                            ('fish', ['fish', '--no-execute'])])
def test_completion_scripts_parse(shell, checker, tmp_path):
    if not shutil.which(checker[0]):
        pytest.skip(f'needs {checker[0]}')
    path = tmp_path / f'notifyd.{shell}'
    path.write_text(script(shell, build_parser()))
    result = subprocess.run([*checker, str(path)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('shell, checker', [('bash', ['bash', '-n']), ('zsh', ['zsh', '-n']),
                                            ('fish', ['fish', '--no-execute'])])
def test_notifyd_send_completion_scripts_parse(shell, checker, tmp_path):
    if not shutil.which(checker[0]):
        pytest.skip(f'needs {checker[0]}')
    path = tmp_path / f'notifyd-send.{shell}'
    result = subprocess.run([*NOTIFYD_SEND, '--completion', shell], capture_output=True, text=True, check=True)
    path.write_text(result.stdout)
    result = subprocess.run([*checker, str(path)], capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr


def test_notifyd_send_completion_names_do_not_clash():
    """_notifyd and _notifyd-send load side by side: no function or variable of one is defined by the other."""
    own = send_parser('notifyd-send', standalone=True)
    for shell in ('bash', 'zsh', 'fish'):
        notifyd_script, send_script = script(shell, build_parser()), script(shell, own, name='notifyd-send')
        functions = re.findall(r'^(?:function )?(_\w[\w-]*)(?:\(\)| *$)', send_script, re.M)
        variables = re.findall(r'^(?:declare -gA|set -g) (\w+)', send_script, re.M)
        defined = set(functions) | set(variables)
        assert len(defined) >= 3, (shell, defined)
        assert all('notifyd_send' in name or 'notifyd-send' in name for name in defined), (shell, defined)
        assert not any(re.search(rf'^(?:function )?{re.escape(name)}\b', notifyd_script, re.M) for name in defined)
    zsh_script = script('zsh', own, name='notifyd-send')
    assert zsh_script.startswith('#compdef notifyd-send\n')
    assert "'(--close)--close[Close notification ID and exit]:id:_notifyd_send_ids'" not in zsh_script
    assert "'--close[Close notification ID and exit]:id:_notifyd_send_ids'" in zsh_script
    assert "'(--completion)--completion" not in zsh_script and "--completion[" in zsh_script


def test_completion_command(capsys):
    assert main(['completion', 'zsh']) == 0
    assert capsys.readouterr().out.startswith('#compdef notifyd')


def bash_complete(tmp_path, *words, fake=None):
    """What bash completes for WORDS; FAKE is the script of a `notifyd` the completion asks for its lists."""
    path = tmp_path / 'c.bash'
    if words[0] == 'notifyd-send':
        path.write_text(script('bash', send_parser('notifyd-send', standalone=True), name='notifyd-send'))
    else:
        path.write_text(script('bash', build_parser()))
    quoted = ' '.join(f"'{w}'" for w in words)
    function = '_' + words[0].replace('-', '_')
    code = (f'source {path}; COMP_WORDS=({quoted}); COMP_CWORD=$((${{#COMP_WORDS[@]}}-1)); {function}; '
            'printf "%s\\n" "${COMPREPLY[@]}"')
    env = {'PATH': f'{ROOT / "bin"}:/usr/bin:/bin', 'HOME': str(tmp_path)}
    if fake:
        (tmp_path / 'fake').mkdir(exist_ok=True)
        (tmp_path / 'fake' / 'notifyd').write_text('#!/bin/sh\n' + fake)
        (tmp_path / 'fake' / 'notifyd').chmod(0o755)
        env['PATH'] = f'{tmp_path / "fake"}:{env["PATH"]}'
    result = subprocess.run(['bash', '-c', code], capture_output=True, text=True, env=env, check=False, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    return result.stdout.split() if not fake else result.stdout.splitlines()


FAKE_DAEMON = '''case "$*" in
  'ctl history --apps') printf 'mail app\\nchat\\n' ;;
  'ctl history --ids') printf '12\\tchat: hi\\n9\\tmail app: one\\n' ;;
  'ctl list --ids') printf '20\\tchat: open\\n' ;;
  'ctl mode --names') printf 'normal\\ndnd\\nfocus\\n' ;;
esac
'''


@pytest.mark.skipif(not shutil.which('bash'), reason='needs bash')
@pytest.mark.parametrize('words, expected', [
    (['notifyd', 'ctl', 'hide', '--app', 'ma'], ['mail app']),           # a name with a space stays one
    (['notifyd', 'ctl', 'history', '--app', ''], ['mail app', 'chat']),
    (['notifyd', 'ctl', 'pop', '1'], ['12']),
    (['notifyd', 'ctl', 'forget', ''], ['12', '9']),
    (['notifyd', 'ctl', 'mode', ''], ['normal', 'dnd', 'focus']),
    (['notifyd', 'rules', '--mode', 'f'], ['focus']),
    (['notifyd', 'rules', '--id', '9'], ['9']),
    (['notifyd-send', '-a', 'c'], ['chat']),
    (['notifyd-send', '-r', ''], ['20']),
])
def test_bash_completes_from_the_daemon(tmp_path, words, expected):
    assert bash_complete(tmp_path, *words, fake=FAKE_DAEMON) == expected


def test_app_names_most_frequent_first():
    from notifyd.cli import app_names
    history = [{'app': 'mail'}, {'app': 'chat'}, {'app': 'chat'}, {'app': ''}, {'app': None}, {'app': 'a\tb\nc'}]
    assert app_names(history, [{'app': 'mail'}, {'app': 'mail'}]) == ['mail', 'chat', 'a b c']


@pytest.mark.skipif(not shutil.which('bash'), reason='needs bash')
@pytest.mark.parametrize('words, expected', [
    (['notifyd', ''], ['daemon', 'send', 'ctl', 'presets', 'icons', 'import', 'check', 'rules', 'completion',
                       'manpage', 'help', 'version']),
    (['notifyd', 'ctl', 'pr'], ['preset', 'preview']),
    (['notifyd', 'ctl', 'preset', 'de'], ['deadd']),
    (['notifyd', 'daemon', '--renderer', ''], ['gtk', 'none']),
    (['notifyd', 'send', '-u', 'c'], ['critical']),
    (['notifyd', 'send', '--prog'], ['--progress']),
    (['notifyd', 'completion', ''], ['zsh', 'bash', 'fish']),
    (['notifyd', 'help', 'c'], ['ctl', 'check', 'completion', 'center', 'center-left', 'center-right', 'critical']),
    (['notifyd', 'help', 'ctl', 'h'], ['history', 'hide']),          # ctl's commands, no topics
    (['notifyd', 'ctl', 'history', '-n', '5', '--'], ['--help', '--app', '--grep', '--since', '--json', '--pick',
                                                       '--ids', '--apps']),
    (['notifyd', 'ctl', 'hide', '--for', '1'], ['10m', '1h', '1d', '1w']),
    (['notifyd', 'ctl', 'snooze', '3', '1'], ['10m', '1h', '1d', '1w']),
    (['notifyd', 'ctl', 'close', '--urgency', 'c'], ['critical']),
    (['notifyd-send', '--position', 'top-'], ['top-left', 'top-center', 'top-right']),
    (['notifyd-send', '--hide-parts', 'app'], ['app-icon', 'app-name']),
    (['notifyd-send', '--comp'], ['--completion']),
    (['notifyd-send', '--completion', ''], ['zsh', 'bash', 'fish']),
    (['notifyd-send', '-u', 'l'], ['low']),
    (['notifyd-send', '--repl'], ['--replace-id', '--replaces-id', '--replace-name', '--replaces-process']),
    (['notifyd', 'send', '--comp'], []),                  # only notifyd-send has --completion
])
def test_bash_completion(tmp_path, words, expected):
    assert bash_complete(tmp_path, *words) == expected


@pytest.mark.skipif(not shutil.which('bash'), reason='needs bash')
def test_bash_completes_files_for_paths(tmp_path):
    (tmp_path / 'deadd.yml').write_text('')
    assert 'deadd.yml' in bash_complete(tmp_path, 'notifyd', 'import', 'deadd', '--yml', 'dea')


def test_zsh_script_shape():
    text = script('zsh', build_parser())
    assert "{-c,--config}'[The config file to use]:path:_files'" in text
    assert "'*'{-h,--hint}" in text                     # repeatable, no exclusion list
    assert '_notifyd_cmd_notifyd_ctl_preset' in text
    assert ":name:_notifyd_presets'" in text
    assert ("'--renderer[gtk draws popups; none only logs, for headless use and debugging]:renderer:"
            "_notifyd_values_") in text
    assert "    'gtk:The renderer that draws the notifications as GTK3 popups'" in text
    assert "_describe -V -t values 'renderer' values" in text


def test_fish_script_shape():
    text = script('fish', build_parser())
    assert "complete -c notifyd -n '__notifyd_is \"notifyd\"' -a ctl -d 'Control the running daemon'" in text
    assert "-l renderer -x -a 'gtk none'" in text
    assert "-n '__notifyd_is \"notifyd ctl preset\"' -x -a '(notifyd presets --names 2>/dev/null)'" in text
    assert "-s c -l config -r -F" in text


def test_bar_line():
    from notifyd.cli import bar_line
    fmt = '{paused} {mode} {held}'
    assert bar_line({'paused': False, 'mode': 'normal', 'held_back': 0}, fmt, '') == ''
    assert bar_line({'paused': True, 'mode': 'normal', 'held_back': 3}, fmt, '') == 'dnd 3'
    assert bar_line({'paused': False, 'mode': 'presentation', 'held_back': 0}, fmt, 'x') == 'presentation'
    assert bar_line({'paused': True, 'mode': 'normal', 'held_back': 0}, ' {shown}', '') == '0'


def test_man_page_names_the_current_version():
    th = next(line for line in MAN.read_text().splitlines() if line.startswith('.TH '))
    assert f'"notifyd {__version__}"' in th, f'{th} (bump the man page with the version)'


def test_bar_line_missed_counts_only_when_shown():
    from notifyd.cli import bar_line
    status = {'paused': False, 'mode': 'normal', 'held_back': 0, 'missed': 3}
    assert bar_line(status, '{paused} {mode} {held}', 'idle') == 'idle'      # not in the format: idle as before
    assert bar_line(status, '{paused} {missed}', 'idle') == '3'
    assert bar_line({**status, 'missed': 0}, '{paused} {missed}', 'idle') == 'idle'


def test_for_durations():
    from notifyd.cli import duration_seconds
    given = (None, '1h', '30m', '90s', '1500ms')
    assert [duration_seconds(v, 'pause --for') for v in given] == [None, 3600, 1800, 90, 2]
    for bad in ('30', 'soon', '0s', '721h'):
        with pytest.raises(SystemExit):
            duration_seconds(bad, 'pause --for')


def test_check_exits_2_for_errors_and_a_missing_path(tmp_path, capsys):
    bad = tmp_path / 'bad.yaml'
    bad.write_text('max-visible: many\n')
    for path in (bad, tmp_path / 'typo.yaml'):
        with pytest.raises(SystemExit) as exit_info:
            main(['check', '-c', str(path)])
        assert exit_info.value.code == 2
    assert 'no such file' in capsys.readouterr().err


def test_check_warns_about_progress_styles_drawn_as_unset(tmp_path, capsys):
    path = tmp_path / 'n.yaml'
    path.write_text("style: {progress: {fill: dotted}}\nrules:\n- name: bars\n  match: {app: a}\n"
                    "  style: {progress: {fill: gradient, colors: [red, blue], animation: spin}}\n")
    assert main(['check', '-c', str(path)]) == 1
    out = capsys.readouterr().out
    assert "warning: style progress.fill 'dotted'" in out
    assert "warning: rule 'bars': style progress.animation 'spin'" in out
    path.write_text("style: {progress: {fill: striped, animation: flow}}\n")
    assert main(['check', '-c', str(path)]) == 0


def test_bar_shown_counts_only_when_the_format_shows_it():
    from notifyd.cli import bar_line
    status = {'paused': False, 'mode': 'normal', 'held_back': 0, 'displayed': 2}
    assert bar_line(status, '{paused} {held}', 'idle') == 'idle'
    assert bar_line(status, '{shown} on screen', 'idle') == '2 on screen'
    assert bar_line({**status, 'displayed': 0}, '{shown} on screen', 'idle') == 'idle'


def test_bar_snoozed_and_inhibit():
    from notifyd.cli import bar_line
    status = {'paused': False, 'mode': 'normal', 'held_back': 0, 'snoozed': 2, 'inhibited_by': ['obs', 'mpv']}
    assert bar_line(status, '{paused} {held}', 'idle') == 'idle'
    assert bar_line(status, '{paused} {snoozed}', 'idle') == '2'
    assert bar_line(status, '{inhibit}', 'idle') == 'obs, mpv'
    assert bar_line({**status, 'snoozed': 0, 'inhibited_by': []}, '{snoozed} {inhibit}', 'idle') == 'idle'


def test_bar_refuses_an_unknown_placeholder(capsys):
    assert main(['ctl', 'bar', '--format', '{locked}']) == 2
    assert '{locked} is not one of' in capsys.readouterr().err


def test_bar_format_specs():
    from notifyd.cli import bar_line
    status = {'paused': True, 'mode': 'normal', 'held_back': 0, 'displayed': 3, 'missed': 0}
    assert bar_line(status, '{paused} {shown:02d}', '-') == 'dnd 03'
    assert bar_line({**status, 'paused': False}, '{shown:>2}', '-') == '3'       # a spec still counts
    assert bar_line(status, '{paused} {held:02d}', '-') == 'dnd'                 # empty field: plain


@pytest.mark.parametrize('argv', [['forget', '0'], ['forget', '-1'], ['close', '-5'], ['pop', '0'],
                                  ['action', '4294967296'], ['reply', '0', 'hi'], ['forget', 'x']])
def test_ctl_ids_must_name_a_notification(argv, capsys):
    # 0 is never an id (Forget(0) clears the whole history); D-Bus ids are uint32
    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args(['ctl', *argv])
    assert exit_info.value.code == 2
    expected = "'x' is not a whole number" if argv[-1] == 'x' else 'an id must be 1 to 4294967295'
    assert expected in capsys.readouterr().err


def test_ctl_without_a_session_bus_says_so():
    env = {**os.environ, 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/nonexistent/notifyd-test-bus'}
    result = subprocess.run([*NOTIFYD, 'ctl', 'status'], env=env, capture_output=True, text=True, timeout=30,
                            check=False)
    assert result.returncode == 1, result
    assert 'notifyd ctl: no session bus' in result.stderr and 'Traceback' not in result.stderr, result.stderr
    bar = subprocess.run([*NOTIFYD, 'ctl', 'bar', '--offline', 'off'], env=env, capture_output=True, text=True,
                         timeout=30, check=False)
    assert (bar.returncode, bar.stdout.strip()) == (0, 'off'), bar


@pytest.mark.parametrize('count', ['-1', '4294967296', 'x'])
def test_ctl_history_n_must_be_a_count(count, capsys):
    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args(['ctl', 'history', '-n', count])
    assert exit_info.value.code == 2 and 'argument -n' in capsys.readouterr().err


def test_an_older_running_daemon_is_named():
    from notifyd.cli import older_daemon
    assert older_daemon({'version': __version__}) == ''
    assert '0.1.0' in older_daemon({'version': '0.1.0'}) and __version__ in older_daemon({'version': '0.1.0'})


def test_bar_line_names_hidden_apps():
    from notifyd.cli import bar_line
    status = {'paused': False, 'mode': 'normal', 'held_back': 0, 'hidden': 2, 'hidden_apps': ['Slack', 'mail']}
    assert bar_line(status, '{paused} {mode} {held}', 'idle') == 'idle'
    assert bar_line(status, '{hidden}', 'idle') == 'Slack, mail'
    assert bar_line({**status, 'hidden_apps': []}, '{hidden}', 'idle') == '2'
    assert bar_line({**status, 'hidden_apps': [], 'hidden': 0}, '{hidden}', 'idle') == 'idle'


def test_history_matching():
    import time

    from notifyd.cli import history_matching
    now = time.time()
    entries = [{'id': 1, 'app': 'Slack', 'summary': 'Build <b>failed</b>', 'body': '', 'received': now - 7200},
               {'id': 2, 'app': 'mail', 'summary': 'x', 'body': 'the build', 'received': now - 60},
               {'id': 3, 'app': 'Slack', 'summary': 'lunch', 'received': now - 60}]

    def ids(**kwargs):
        return [e['id'] for e in history_matching(entries, **kwargs)]
    assert ids(app='Slack') == [1, 3] and ids(app='slack') == [] and ids(app='/slack/i') == [1, 3]
    assert ids(grep='BUILD') == [1, 2] and ids(grep='build failed') == [1] and ids(grep='/^the/') == []
    assert ids(grep='/the b/') == [2] and ids(since='1h') == [2, 3]
    assert ids(app='Slack', grep='build', since='1h') == []
    with pytest.raises(SystemExit):
        ids(grep='/(/')
    with pytest.raises(SystemExit):
        ids(since='5')


def test_rules_shows_what_a_rule_changed(tmp_path, capsys):
    from notifyd.cli import main
    config = tmp_path / 'c.yaml'
    config.write_text('rules:\n- match: {app: a}\n  click: {left: hide}\n  timeout-bar: true\n')
    main(['rules', '-c', str(config), '--app', 'a', '--hint', 'x-notifyd-max-width=500'])
    out = capsys.readouterr().out
    assert '"timeout-bar": true' in out and '"max-width": 500' in out and '"left": "hide"' in out
    main(['rules', '-c', str(config), '--app', 'b'])
    out = capsys.readouterr().out
    assert 'timeout-bar' not in out and '"click"' not in out


def test_check_tries_the_styles(tmp_path, capsys):
    pytest.importorskip('gi')
    path = tmp_path / 'c.yaml'
    path.write_text('rules:\n- {name: fine, match: {app: a}, style: {foreground: "#fff"}}\n'
                    '- {name: odd, match: {app: b}, style: {title: {color: nocolor}}}\n')
    assert main(['check', '-c', str(path)]) == 1
    out = capsys.readouterr().out
    assert "warning: rule 'odd': style: " in out and 'nocolor' in out and "'fine'" not in out
    path.write_text('style: {css: "& .title { colr: red; }"}\n' + path.read_text().replace('nocolor', 'red'))
    assert main(['check', '-c', str(path)]) == 1
    out = capsys.readouterr().out
    assert out.count('warning: ') == 1 and 'colr' in out             # once, not for each rule
    path.write_text('rules:\n- {match: {app: b}, preset: card}\n')
    assert main(['check', '-c', str(path)]) == 0


def test_every_preset_parses(tmp_path):
    pytest.importorskip('gi')
    from notifyd.cli import style_warnings
    from notifyd.config import load_config, preset_dirs
    names = sorted({f.stem for d in preset_dirs() for f in d.glob('*.yaml')})
    assert len(names) >= 17
    for name in names:
        assert style_warnings(load_config(text=f'preset: {name}\n')) == [], name


def test_history_stats(capsys):
    from notifyd.cli import history_stats, print_stats
    entries = [{'app': 'mail', 'closed': 'expired', 'rules': ['r', 'r']}, {'app': 'mail', 'closed': 'dismissed'},
               {'app': 'mail', 'closed': 'flood', 'rules': []}, {'app': 'Chat', 'closed': 'suppressed', 'rules': ['r']},
               {'app': ''}]
    stats = history_stats(entries)
    assert list(stats['apps']) == ['mail', '', 'Chat'] and stats['apps']['mail']['total'] == 3
    assert stats['apps']['mail']['expired'] == stats['apps']['mail']['flood'] == stats['apps']['']['closed'] == 1
    assert stats['rules']['r'] == {'total': 2, 'expired': 1, 'dismissed': 0, 'closed': 0, 'suppressed': 1}
    print_stats(stats)
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].split() == ['app', 'total', 'expired', 'dismissed', 'closed', 'suppressed', 'flood']
    assert lines[1].split() == ['mail', '3', '1', '1', '-', '-', '1'] and '(no name)' in lines[2]
    assert lines[4] == '' and lines[5].startswith('rule ') and lines[6].split()[:2] == ['r', '2']
    print_stats(history_stats([]))
    assert capsys.readouterr().out == ''


def test_since_takes_days_and_names_its_command(capsys):
    import time

    from notifyd.cli import history_matching
    entries = [{'id': 1, 'received': time.time() - 40 * 86400}, {'id': 2, 'received': time.time() - 3 * 86400}]
    assert [e['id'] for e in history_matching(entries, since='7d')] == [2]
    assert [e['id'] for e in history_matching(entries, since='8w')] == [1, 2]
    with pytest.raises(SystemExit):
        history_matching(entries, since='soon', command='stats')
    assert 'stats --since' in capsys.readouterr().err


def test_a_broken_preset_is_named_in_the_list(tmp_path, monkeypatch, capsys):
    from notifyd.cli import main
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    (tmp_path / 'notifyd' / 'presets').mkdir(parents=True)
    (tmp_path / 'notifyd' / 'presets' / 'odd.yaml').write_text('a: [')
    assert main(['presets']) == 0
    out = capsys.readouterr().out
    assert '(broken: preset odd' in out and 'deadd ' in out


def test_send_completes_the_anchors_and_parts_config_takes():
    from notifyd import config, send
    assert sorted(send.ANCHORS) == sorted(config.ANCHORS)      # send's in screen order
    assert set(send.HIDE_PARTS) == config.HIDE_PARTS
