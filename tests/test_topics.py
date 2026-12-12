"""`notifyd help TOPIC` and `notifyd-send help TOPIC`: a page and a description for every literal value the
completion offers (the Completion data addendum of help-format v1)."""

import re
import shlex
import shutil
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

from notifyd.cli import build_parser, main
from notifyd.completion import script
from notifyd.config import preset_names
from notifyd.helptext import all_parsers
from notifyd.manpage import manpage
from notifyd.send import build_parser as send_parser
from notifyd.topics import TOPICS, duration_topic, fixed_topics, offered, render_topic, topic_for

ROOT = Path(__file__).resolve().parent.parent
NOTIFYD = [sys.executable, str(ROOT / 'bin' / 'notifyd')]
NOTIFYD_SEND = [sys.executable, str(ROOT / 'bin' / 'notifyd-send')]
ANSI = re.compile(r'\033\[[0-9;]*m')
PLAIN = {'NO_COLOR': '1', 'COLUMNS': '80', 'PATH': '/usr/bin:/bin'}


def tools():
    return [('notifyd', build_parser()), ('notifyd-send', send_parser('notifyd-send', standalone=True))]


def pages():
    """(tool, word) of every page: each value the tool offers, and (notifyd) each installed preset."""
    found = []
    for name, parser in tools():
        found += [(name, word) for word in offered(parser)]
    found += [('notifyd', word) for word in preset_names() if word not in TOPICS]
    return found


PAGES = pages()
PARSERS = dict(tools())


def page(name, word, width=80, color=False):
    topic, usage = topic_for(word, PARSERS[name])
    return render_topic(name, word, topic, usage, width=width, color=color)


@pytest.mark.parametrize('name, word', PAGES, ids=[f'{n} {w}' for n, w in PAGES])
def test_every_value_has_a_page_in_the_format(name, word):
    assert topic_for(word, PARSERS[name]) is not None, (name, word)
    text = page(name, word)
    lines = text.rstrip('\n').split('\n')
    first = re.fullmatch(rf'{re.escape(name)} {re.escape(word)} - (.+)', lines[0])
    assert first, lines[0]
    assert len(first[1]) <= 70 and not first[1].endswith('.'), first[1]
    headings = [line[:-1] for line in lines if re.fullmatch(r'[A-Z][A-Za-z ]*:', line)]
    assert headings in (['Usage', 'Description', 'Examples'], ['Usage', 'Description', 'Examples', 'See also'])
    assert '\n\n\n' not in text and not text.endswith('\n\n')
    for line in lines[1:]:
        assert line == '' or line.startswith('  ') or line.endswith(':'), line
    usage = text.split('\nUsage:\n', 1)[1].split('\n\n', 1)[0].split('\n')
    assert usage and all(line.startswith(f'  {name} ') for line in usage), usage
    assert all(re.search(rf'(?<![\w-]){re.escape(word)}(?![\w-])', line) for line in usage), usage
    block = text.split('\nExamples:\n', 1)[1].split('\n\n', 1)[0].split('\n')
    commands = [line for line in block if re.match(r'  \S', line)]
    assert 2 <= len(commands) <= 5, (name, word)
    assert all(re.match(r'  \S', line) or re.match(r'      \S', line) for line in block)
    for i, line in enumerate(block):          # each command has its explanation under it
        if re.match(r'  \S', line):
            assert line.startswith(f'  {name} ') and re.match(r'      \S', block[i + 1]), line


@pytest.mark.parametrize('name, word', PAGES, ids=[f'{n} {w}' for n, w in PAGES])
def test_page_examples_parse(name, word):
    """Each example is a command line the parser takes, copyable as written (up to a pipe or redirection)."""
    topic, _ = topic_for(word, PARSERS[name])
    from notifyd.topics import examples_for
    for line, explanation in examples_for(topic, name):
        assert explanation and '\n' not in explanation
        words = shlex.split(line)
        for stop in ('|', '>', '&&', ';'):
            words = words[:words.index(stop)] if stop in words else words
        if words[0] == 'notifyd-send':
            send_parser('notifyd-send', standalone=True).parse_args(words[1:])
        elif words[:2] == ['notifyd', 'send']:
            send_parser().parse_args(words[2:])
        else:
            assert words[0] == 'notifyd', line
            build_parser().parse_args(words[1:])


def test_colored_page_is_the_plain_one_colored():
    for name, word in [('notifyd', 'critical'), ('notifyd', '1h'), ('notifyd-send', 'top-left')]:
        colored = page(name, word, color=True)
        assert ANSI.search(colored) and ANSI.sub('', colored) == page(name, word)


@pytest.mark.parametrize('width', [60, 80, 100])
def test_pages_wrap_to_the_width(width):
    for name, word in PAGES:
        text = page(name, word, width=width)
        body = text.split('\nExamples:\n')[0]                           # usage and examples stay whole
        for line in body.split('\nDescription:\n', 1)[1].split('\n'):
            assert len(line) <= width or max(map(len, line.split())) > width - 40, (name, word, line)


def test_durations_and_presets():
    assert duration_topic('90s').summary == 'A duration: 90 seconds'
    assert duration_topic('1w').summary == 'A duration: 1 week'
    assert duration_topic('0s') is None and duration_topic('1y') is None and duration_topic('h') is None
    usage = topic_for('7m', PARSERS['notifyd'])[1]                      # any duration, not just the suggested
    assert 'notifyd ctl snooze ID 7m' in usage and 'notifyd ctl pause --for=7m' in usage
    assert topic_for('7m', PARSERS['notifyd-send']) is None                # notifyd-send takes none
    nord = page('notifyd', 'nord')
    assert nord.startswith('notifyd nord - The preset nord') and '  notifyd ctl preset nord' in nord
    deadd = page('notifyd', 'deadd')                     # an import source and a preset: both usages
    assert '  notifyd import deadd' in deadd and '  notifyd ctl preview deadd' in deadd


def test_is_preset_agrees_with_the_config(tmp_path, monkeypatch):
    from notifyd.topics import _is_preset
    assert all(_is_preset(word) for word in preset_names()) and not _is_preset('critical')
    (tmp_path / 'notifyd' / 'presets').mkdir(parents=True)
    (tmp_path / 'notifyd' / 'presets' / 'mine.yaml').write_text('style: {}\n')
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    assert _is_preset('mine') and 'mine' in preset_names()


def test_a_preset_page_needs_no_valid_preset(tmp_path, monkeypatch):
    (tmp_path / 'notifyd' / 'presets').mkdir(parents=True)
    (tmp_path / 'notifyd' / 'presets' / 'mine.yaml').write_text('style: [broken\n')
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    text = page('notifyd', 'mine')
    assert text.startswith('notifyd mine - The preset mine') and 'broken' in text


def run(argv, capsys):
    try:
        code = main(argv)
    except SystemExit as exc:
        code = exc.code
    return code, capsys.readouterr()


def test_help_topic_and_help_command(capsys, monkeypatch):
    for key, value in PLAIN.items():
        monkeypatch.setenv(key, value)
    code, out = run(['help', 'critical'], capsys)
    assert code == 0 and out.out.startswith('notifyd critical - ') and out.err == ''
    code, out = run(['help', 'ctl'], capsys)                     # a command still wins
    assert code == 0 and out.out.startswith('notifyd ctl - ')


@pytest.mark.parametrize('argv', [['help', 'nope'], ['help', 'critical', 'low'], ['help', '0s'],
                                  ['help', 'ctl', 'critical']])
def test_an_unknown_topic_is_an_error(argv, capsys):
    code, out = run(argv, capsys)
    assert code not in (0, None) and out.out == '' and out.err


@pytest.mark.parametrize('argv, code, start', [
    (['help', 'low'], 0, 'notifyd-send low - '),
    (['help', 'top-left'], 0, 'notifyd-send top-left - '),
    (['help'], 0, 'notifyd-send - '),
    (['help', 'gtk'], 2, ''),                      # notifyd's, not notifyd-send's
    (['help', 'nope'], 2, ''),
    (['help', 'low', 'high'], 2, ''),
])
def test_notifyd_send_help_sends_nothing(argv, code, start):
    """No session bus in the environment: anything that tried to send would fail with exit 1."""
    result = subprocess.run([*NOTIFYD_SEND, *argv], capture_output=True, text=True, env=PLAIN, check=False,
                            timeout=10)
    assert result.returncode == code, result.stderr
    assert result.stdout.startswith(start) if start else result.stdout == '' and result.stderr


def test_notifyd_send_dashdash_help_is_a_summary():
    from notifyd.send import expand_multi
    args = send_parser('notifyd-send', standalone=True).parse_args(expand_multi(['--', 'help', 'low']))
    assert (args.summary, args.body) == ('help', 'low')


def zsh_values(zsh, function):
    body = zsh.split(f'\n{function}() {{\n', 1)[1].split('\n}\n', 1)[0]
    items = re.findall(r"^    '((?:[^'\\]|\\.|'\\'')*)'$", body, re.M)
    return dict(re.split(r'(?<!\\):', item.replace("'\\''", "'"), maxsplit=1) for item in items)


@pytest.mark.parametrize('name', ['notifyd', 'notifyd-send'])
def test_zsh_describes_every_value(name):
    """Every literal value has a description in the list, in a values group of its own; the command's
    Arguments row when it has one, else its page's summary."""
    parser = PARSERS[name]
    zsh = script('zsh', parser, name=name)
    functions = re.findall(r'^(_[\w]+_values_\d+)\(\)', zsh, re.M)
    described = {}
    for function in functions:
        body = zsh.split(f'\n{function}() {{\n', 1)[1].split('\n}\n', 1)[0]
        assert '_describe -V -t values ' in body
        described.update(zsh_values(zsh, function))
    assert set(described) == set(offered(parser))
    assert all(text.strip() for text in described.values())
    lists = [zsh_values(zsh, function) for function in functions]
    for sub in all_parsers(parser):
        for label, text in sub.arguments or []:
            if label in offered(sub):
                assert any(items.get(label) == ' '.join(text.split()) for items in lists), (sub.prog, label)


def test_zsh_groups_commands_switches_and_topics_apart():
    zsh = script('zsh', build_parser())
    for function in re.findall(r'^(_\w+_commands)\(\)', zsh, re.M):
        body = zsh.split(f'\n{function}() {{\n', 1)[1].split('\n}\n', 1)[0]
        assert '_describe -t commands command commands' in body
        assert not re.search(r"^    '-", body, re.M)                   # no switch among the commands
    topics = zsh_values(zsh, '_notifyd_topics')
    assert topics == dict(fixed_topics(build_parser()))
    assert '_describe -V -t topics topic topics' in zsh
    help_body = zsh.split('\n_notifyd_help() {\n', 1)[1].split('\n}\n', 1)[0]
    assert "'') _notifyd_cmd_notifyd_commands && ret=0" in help_body
    assert '_notifyd_topics && ret=0' in help_body and '_notifyd_presets && ret=0' in help_body
    assert "'ctl') _notifyd_cmd_notifyd_ctl_commands && ret=0 ;;" in help_body
    assert "'*:command:_notifyd_help'" in zsh


def test_every_topic_is_offered_somewhere():
    words = set(offered(build_parser())) | set(offered(PARSERS['notifyd-send']))
    assert set(TOPICS) <= words, set(TOPICS) - words


def test_man_pages_list_the_topics():
    for name, parser in tools():
        text = manpage(name).replace('\\-', '-').replace('\\fB', '').replace('\\fR', '')
        section = text.split('.SH TOPICS\n', 1)[1].split('\n.SH ', 1)[0]
        for word, summary in fixed_topics(parser):
            assert f'.TP\n{word}\n{summary}' in section, (name, word)


@pytest.mark.skipif(not shutil.which('zsh'), reason='needs zsh')
@pytest.mark.parametrize('kind, output, expected', [
    ('presets', 'nord      Nord - slate card\ndeadd     deadd as configured: here',
     ['nord:Nord - slate card', 'deadd:deadd as configured: here']),
    ('rules', 'on   song\noff  Claude Code', ['song:A rule, on now', 'Claude Code:A rule, off now']),
    ('modes', 'normal\nfocus', ['normal:The default mode', 'focus:A mode the rules match on']),
    ('apps', 'musicman\nKDE Connect', ['musicman:An app in the history', 'KDE Connect:An app in the history']),
])
def test_zsh_sources_describe_what_the_daemon_lists(tmp_path, kind, output, expected):
    """The values asked of notifyd at Tab time get a description too (a fake notifyd prints OUTPUT)."""
    (tmp_path / 'notifyd').write_text(f"#!/bin/sh\ncat <<'EOF'\n{output}\nEOF\n")
    (tmp_path / 'notifyd').chmod(0o755)
    (tmp_path / '_notifyd').write_text(script('zsh', build_parser()))
    code = (f'compdef() {{ :; }}; _describe() {{ print -rl -- "${{(@P)argv[-1]}}"; }}; '
            f'source {tmp_path / "_notifyd"}; _notifyd_{kind}')
    result = subprocess.run(['zsh', '-f', '-c', code], capture_output=True, text=True, check=False, timeout=10,
                            env={'PATH': f'{tmp_path}:/usr/bin:/bin', 'HOME': str(tmp_path)})
    assert result.stdout.split('\n')[:-1] == expected, result.stderr


def test_topic_pages_are_fast():
    """A warning above 300 ms, a failure above 2 s, the best of up to three runs (fzf-tab previews run them)."""
    slow = []
    for argv in [[*NOTIFYD, 'help', 'critical'], [*NOTIFYD, 'help', '1h'], [*NOTIFYD, 'help', 'nord'],
                 [*NOTIFYD_SEND, 'help', 'low'], [*NOTIFYD, 'help', 'nope']]:
        took = None
        for _ in range(3):
            start = time.monotonic()
            subprocess.run(argv, capture_output=True, text=True, env=PLAIN, check=False, timeout=10)
            took = min(took or 99, time.monotonic() - start)
            if took <= 0.3:
                break
        assert took < 2, f'{" ".join(argv[2:])} took {took:.2f}s'
        if took > 0.3:
            slow.append(f'{" ".join(argv[2:])} ({took * 1000:.0f} ms)')
    if slow:
        warnings.warn(f'topic pages slower than 300 ms: {", ".join(slow)}', stacklevel=1)
