"""--help in help-format v1 for notifyd, every subcommand and notifyd-send; the files made from the same spec."""

import re
import subprocess
import sys
import time
import warnings
from pathlib import Path

import pytest

from notifyd.cli import build_parser, main
from notifyd.completion import script
from notifyd.helptext import (
    SECTIONS,
    all_parsers,
    help_width,
    own_switches,
    positionals,
    render,
    subcommands,
    use_color,
    values,
)
from notifyd.send import build_parser as send_parser

ROOT = Path(__file__).resolve().parent.parent
NOTIFYD = [sys.executable, str(ROOT / 'bin' / 'notifyd')]
NOTIFYD_SEND = [sys.executable, str(ROOT / 'bin' / 'notifyd-send')]
ANSI = re.compile(r'\033\[[0-9;]*m')
PLAIN = {'NO_COLOR': '1', 'COLUMNS': '80'}


def parsers():
    """(path, parser) of notifyd and every command under it, and notifyd-send."""
    found = [(sub.prog.split()[1:], sub) for sub in all_parsers(build_parser())]
    return [*found, (['<notifyd-send>'], send_parser('notifyd-send', standalone=True))]


PARSERS = parsers()
IDS = [' '.join(path) or 'notifyd' for path, _ in PARSERS]
COMMANDS = [path for path, _ in PARSERS if path and path != ['<notifyd-send>']]


def plain(parser, width=80):
    return render(parser, width=width, color=False)


@pytest.mark.parametrize('path, parser', PARSERS, ids=IDS)
def test_layout(path, parser):
    text = plain(parser)
    lines = text.rstrip('\n').split('\n')
    name = parser.prog
    first = re.fullmatch(rf'{re.escape(name)} - (.+)', lines[0])
    assert first, lines[0]
    assert len(first[1]) <= 70 and not first[1].endswith('.'), first[1]
    assert '\n\n\n' not in text and not text.endswith('\n\n')
    headings = [line[:-1] for line in lines if re.fullmatch(r'[A-Z][A-Za-z ]*:', line)]
    top = parser.global_help is None
    allowed = list(SECTIONS)
    if top and parser.shared:
        allowed.insert(allowed.index('Arguments'), parser.shared[0])
    assert headings[0] == 'Usage'
    assert [h for h in allowed if h in headings] == headings, headings          # known ones, in order
    for line in lines[1:]:
        assert line == '' or line.startswith('  ') or line.endswith(':') or line.startswith('Run '), line
    usage = lines[lines.index('Usage:') + 1:lines.index('', lines.index('Usage:'))]
    assert all(line.startswith(f'  {name}') for line in usage), usage
    if subcommands(parser) and top:
        assert lines[-1] == f'Run {name} COMMAND --help for details.'
    if not top:
        assert f'  Global switches: {parser.global_help} --help' in lines


@pytest.mark.parametrize('path, parser', PARSERS, ids=IDS)
def test_every_switch_and_operand_is_in_the_help(path, parser):
    text = plain(parser)
    switches = text.split('\nSwitches:\n', 1)[1].split('\n\n', 1)[0]
    entries = [re.split(r'  +', line.strip(), maxsplit=1)[0] for line in switches.split('\n') if
               re.match(r'  \S', line) and 'Global switches' not in line]
    forms = {re.sub(r'[= ].*', '', form) for entry in entries for form in entry.split(', ')}
    expected = {flag for action in own_switches(parser) for flag in action.option_strings}
    assert forms == expected
    accepted = {flag for action in parser._actions for flag in action.option_strings}
    assert accepted - expected <= {'-h', '--help'}
    for action in positionals(parser):
        words, suggested = values(action)
        shown = words if words and not suggested else [str(action.metavar or action.dest.upper()).split()[-1]]
        for word in shown:
            assert re.search(rf'(?<![\w-]){re.escape(word)}(?![\w-])', text), (word, parser.prog)


@pytest.mark.parametrize('path, parser', PARSERS, ids=IDS)
def test_examples(path, parser):
    assert 2 <= len(parser.examples) <= 5, parser.prog
    tool = parser.prog.split()[0]
    for line, explanation in parser.examples:
        assert line.startswith(parser.prog) or line.startswith(tool), line
        assert explanation and '\n' not in explanation
    text = plain(parser)
    if parser.examples:
        block = text.split('\nExamples:\n', 1)[1].split('\n\n', 1)[0].rstrip('\n').split('\n')
        assert all(re.match(r'  \S', line) or re.match(r'      \S', line) for line in block)


def table_values(text, flag):
    """The values a switch's entry lists in its closing parentheses: (a, b; default: x) -> [a, b]."""
    section = text.split('\nSwitches:\n', 1)[1].split('\n\n', 1)[0]
    entry, on = [], False
    for line in section.split('\n'):
        if re.match(r'  \S', line):
            on = flag in [re.sub(r'[= ].*', '', form) for form in re.split(r'  +', line.strip())[0].split(', ')]
        if on:
            entry.append(line.strip())
    joined = ' '.join(entry)
    match = re.search(r'\(([^()]*)\)$', joined)
    if not match:
        return []
    first = match[1].split('; ')[0]
    if first.startswith('default: '):
        return []
    return [word.strip() for word in first.removeprefix('e.g. ').split(',')]


def zsh_values(zsh, function):
    """[(word, description)] the zsh values FUNCTION offers: its WORD:TEXT items."""
    body = zsh.split(f'\n{function}() {{\n', 1)[1].split('\n}\n', 1)[0]
    items = re.findall(r"^    '((?:[^'\\]|\\.|'\\'')*)'$", body, re.M)
    return [tuple(re.split(r'(?<!\\):', item.replace("'\\''", "'"), maxsplit=1)) for item in items]


def completion_words(script_text, flag, zsh):
    """The fixed words the zsh completion offers after FLAG: those of the values function its spec line
    names (or a plain (a b c) action)."""
    found = set()
    for line in script_text.split('\n'):
        if re.search(rf'(?<![\w-]){re.escape(flag)}(?![\w-])', line.split('[', 1)[0]):
            match = re.search(r":(_[\w]+_values_\d+)'( \\)?$", line)
            if match:
                found.add(tuple(word for word, _ in zsh_values(zsh, match[1])))
            match = re.search(r":\(([^)]*)\)'( \\)?$", line)
            if match:
                found.add(tuple(match[1].split()))
    return found


@pytest.mark.parametrize('path, parser', PARSERS, ids=IDS)
def test_help_names_exactly_the_values_completion_offers(path, parser):
    text = plain(parser, width=100)
    for action in own_switches(parser):
        if action.nargs == 0:
            continue
        words, _ = values(action)
        flag = action.option_strings[-1]
        assert table_values(text, flag) == words, (parser.prog, flag)
    # and the zsh script offers those words for the switch, in the command's own function
    name = 'notifyd-send' if parser.prog == 'notifyd-send' else 'notifyd'
    root = parser if name == 'notifyd-send' else build_parser()
    zsh = script('zsh', root, name=name)
    function = '_' + name.replace('-', '_') + '_cmd_' + '_'.join(p.replace('-', '_') for p in parser.prog.split())
    body = zsh.split(f'\n{function}() {{\n', 1)[1].split('\n}\n', 1)[0]
    for action in own_switches(parser):
        words, _ = values(action)
        if action.nargs != 0 and words:
            assert completion_words(body, action.option_strings[-1], zsh) == {tuple(words)}, (parser.prog, action.dest)


@pytest.mark.parametrize('path', COMMANDS, ids=' '.join)
def test_help_flags_and_help_command_print_the_same(path, capsys, monkeypatch):
    for name, value in PLAIN.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv('CLICOLOR_FORCE', raising=False)
    monkeypatch.delenv('FZF_PREVIEW_COLUMNS', raising=False)
    outputs = []
    flags = ['--help'] if path[0] == 'send' else ['--help', '-h']        # -h is send's --hint
    for argv in [[*path, flag] for flag in flags] + [['help', *path]]:
        try:
            code = main(argv)
        except SystemExit as exc:
            code = exc.code
        captured = capsys.readouterr()
        assert code in (0, None) and captured.err == '', argv
        outputs.append(captured.out)
    assert len(set(outputs)) == 1
    assert outputs[0].startswith(f'notifyd {" ".join(path)} - ')


def test_send_minus_h_is_hint_and_notifyd_send_help():
    result = subprocess.run([*NOTIFYD_SEND, '--help'], capture_output=True, text=True,
                            env={**PLAIN, 'PATH': '/usr/bin'}, check=False)
    assert result.returncode == 0 and result.stdout.startswith('notifyd-send - ')
    assert '  -h, --hint=TYPE:NAME:VALUE' in result.stdout and 'Global switches' not in result.stdout
    assert '--completion=SHELL' in result.stdout


@pytest.mark.parametrize('argv', [['nope'], ['ctl', 'nope'], ['help', 'nope'], ['help', 'ctl', 'nope']])
def test_an_unknown_command_is_an_error(argv, capsys):
    try:
        code = main(argv)
    except SystemExit as exc:
        code = exc.code
    captured = capsys.readouterr()
    assert code not in (0, None) and captured.out == '' and captured.err


def test_width():
    assert help_width({'FZF_PREVIEW_COLUMNS': '60', 'COLUMNS': '120'}) == 60
    assert help_width({'COLUMNS': '120'}) == 100
    assert help_width({'COLUMNS': '72'}) == 72
    with open('/dev/null', 'w') as null:
        assert help_width({}, null) == 80
    parser = build_parser()
    for width in (60, 80, 100):
        for sub in all_parsers(parser):
            text = render(sub, width=width, color=False)
            body = text.split('\nExamples:\n')[0]                           # examples stay copyable whole
            for line in body.split('\n')[1:]:
                if not line.startswith(f'  {sub.prog}') and ' ' in line.strip():
                    longest = max(len(w) for w in line.split())
                    assert len(line) <= width or longest > width - 40, (sub.prog, width, line)


def test_color():
    assert use_color({'NO_COLOR': '1', 'CLICOLOR_FORCE': '1'}) is False
    assert use_color({'CLICOLOR_FORCE': '1'}) is True
    with open('/dev/null', 'w') as null:
        assert use_color({}, null) is False
    for _path, parser in PARSERS:
        colored = render(parser, width=80, color=True)
        assert ANSI.search(colored)
        assert ANSI.sub('', colored) == render(parser, width=80, color=False)


def test_color_and_width_from_the_environment():
    env = {'PATH': '/usr/bin:/bin', 'CLICOLOR_FORCE': '1', 'FZF_PREVIEW_COLUMNS': '60'}
    colored = subprocess.run([*NOTIFYD, 'ctl', 'history', '--help'], capture_output=True, text=True, env=env,
                             check=True).stdout
    assert ANSI.search(colored)
    assert max(len(line) for line in ANSI.sub('', colored).split('\n')[1:] if not line.startswith('  notifyd')) <= 60
    off = subprocess.run([*NOTIFYD, 'ctl', 'history', '--help'], capture_output=True, text=True,
                         env={**env, 'NO_COLOR': '1'}, check=True).stdout
    assert not ANSI.search(off) and off == ANSI.sub('', colored)


def test_every_help_is_fast():
    """A warning above 300 ms, a failure above 2 s: fzf-tab previews run them on each cursor move. The best of up
    to three runs counts, so a busy machine (a parallel test run) does not fail it alone."""
    slow = []
    for argv in [[*NOTIFYD, '--help'], [*NOTIFYD_SEND, '--help']] + [[*NOTIFYD, *path, '--help'] for path in COMMANDS]:
        took = None
        for _ in range(3):
            start = time.monotonic()
            result = subprocess.run(argv, capture_output=True, text=True, env=PLAIN | {'PATH': '/usr/bin:/bin'},
                                    check=False, timeout=10)
            assert result.returncode == 0, argv
            took = min(took or 99, time.monotonic() - start)
            if took <= 0.3:
                break
        assert took < 2, f'{" ".join(argv[2:])} took {took:.2f}s'
        if took > 0.3:
            slow.append(f'{" ".join(argv[2:])} ({took * 1000:.0f} ms)')
    if slow:
        warnings.warn(f'help slower than 300 ms: {", ".join(slow)}', stacklevel=1)


def test_generated_files_are_current():
    result = subprocess.run([sys.executable, str(ROOT / 'tools' / 'docs.py'), '--check'], capture_output=True,
                            text=True, check=False)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('page, path', [('notifyd', None), ('notifyd-send', ['<notifyd-send>'])])
def test_man_pages_name_every_command_and_switch(page, path):
    from notifyd.manpage import manpage
    text = manpage(page).replace('\\-', '-').replace('\\fB', '').replace('\\fI', '').replace('\\fR', '')
    for sub_path, parser in PARSERS:
        if (path is None) == (sub_path == ['<notifyd-send>']):
            continue
        if path is None and sub_path:
            assert f'.SS {" ".join(sub_path)}\n' in text
        for action in own_switches(parser):
            for flag in action.option_strings:
                assert re.search(rf'(?<![\w-]){re.escape(flag)}(?![\w-])', text), (parser.prog, flag)


def test_completions_have_every_command_and_switch():
    for name, parser in (('notifyd', build_parser()), ('notifyd-send', send_parser('notifyd-send', standalone=True))):
        for shell in ('zsh', 'bash'):
            text = script(shell, parser, name=name)
            for sub in all_parsers(parser):
                if sub is not parser:
                    assert sub.prog.split()[-1] in text
                    if shell == 'zsh':
                        assert sub.summary.replace(':', '\\:').replace("'", "'\\''") in text, sub.prog
                for action in own_switches(sub):
                    for flag in action.option_strings:
                        assert flag in text, (shell, sub.prog, flag)


def test_zsh_sets_the_context_previews_read():
    text = script('zsh', build_parser())
    assert 'curcontext="${curcontext%:*:*}:notifyd-$words[1]:"' in text
    assert 'curcontext="${curcontext%:*:*}:notifyd-ctl-$words[1]:"' in text


@pytest.mark.parametrize('path, parser', PARSERS, ids=IDS)
def test_examples_parse(path, parser):
    """Every example is a command line its parser takes (up to a pipe, redirection or &&)."""
    import shlex
    for line, _ in parser.examples:
        words = shlex.split(re.sub(r'"\$\([^)]*\)"', '1', line))
        for stop in ('|', '>', '&&', ';'):
            words = words[:words.index(stop)] if stop in words else words
        if words[0] == 'notifyd-send' or words[:2] == ['notifyd', 'send']:
            target, argv = send_parser(), words[1 if words[0] == 'notifyd-send' else 2:]
        else:
            target, argv = build_parser(), words[1:]
        target.parse_args(argv)
