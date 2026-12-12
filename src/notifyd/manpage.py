"""`notifyd manpage [notifyd | notifyd-send]`: the man pages, from the same spec as --help (notifyd.helptext).

notifyd(1) is notifyd.1.in (the prose: description, configuration, files, ...) with its SYNOPSIS, COMMANDS and
EXAMPLES made from the parser; notifyd-send(1) is made from notifyd-send's parser alone. share/man/man1 holds
both (`just manpages` writes them); a test fails when they differ from what this prints.
"""

import argparse
import re
from pathlib import Path

from notifyd import __version__
from notifyd.helptext import (
    all_parsers,
    argument_rows,
    blocks,
    command_rows,
    description,
    own_switches,
    subcommands,
    switch_label,
    usage_lines,
)

TEMPLATE = Path(__file__).with_name('notifyd.1.in')


def escaped(text):
    """TEXT as roff shows it: backslashes, hyphens that copy as hyphens, and no line read as a request."""
    text = str(text).replace('\\', '\\e').replace('-', '\\-')
    return '\n'.join(f'\\&{line}' if line[:1] in ('.', "'") else line for line in text.split('\n'))


def bold(text):
    return f'\\fB{escaped(text)}\\fR'


def italic(text):
    return f'\\fI{escaped(text)}\\fR'


def label(text):
    """A switch or usage label: placeholders in italics, the rest bold."""
    parts = re.split(r'((?<![\w-])[A-Z][A-Z0-9_]+(?![\w-]))', text)
    return ''.join(italic(part) if i % 2 else bold(part) if part else '' for i, part in enumerate(parts))


def item(head, text):
    return ['.TP', head, escaped(text)]


def details(text):
    """A Description's paragraphs; preformatted ones (lines starting with spaces) in .nf."""
    import textwrap
    out = []
    for block in blocks(text):
        out.append('.PP')
        if block.startswith(' '):
            out += ['.nf', escaped(textwrap.dedent(block)), '.fi']
        else:
            out.append(escaped(' '.join(block.split())))
    return out


def command_section(parser, title):
    """A command's part of COMMANDS: what its --help says, in roff."""
    lines = [f'.SS {escaped(title)}', escaped(parser.summary + '.'), '.PP', '.nf',
             *[escaped(line) for line in usage_lines(parser)], '.fi']
    if parser.details:
        lines += details(parser.details)
    for name, summary in command_rows(parser):
        lines += item(bold(name), summary)
    for name, text in argument_rows(parser):
        lines += item(label(name), text)
    for action in own_switches(parser):
        lines += item(label(switch_label(action)), description(action))
    for name, text in [*parser.environment, *parser.files]:
        lines += item(italic(name), text)
    if parser.examples:
        lines += ['.PP', 'Examples:']
        for line, text in parser.examples:
            lines += item(bold(line), text)
    if parser.see_also:
        lines += ['.PP', escaped('See also: ' + ', '.join(parser.see_also) + '.')]
    return lines


def topics_section(parser, name):
    """TOPICS: the values the completion offers, each with the summary of its page (NAME help TOPIC)."""
    from notifyd.topics import fixed_topics
    more = ', and of an installed preset' if name == 'notifyd' else ''
    lines = ['.SH TOPICS', escaped(f'{name} help TOPIC shows the page of a value the completion offers: its usage, '
                                   f'what it does and examples. These have one{more}; an unknown one exits 2.')]
    for word, summary in fixed_topics(parser):
        lines += item(bold(word), summary)
    return lines


def header(name, summary):
    return [f'.TH {name.upper().replace("-", chr(92) + "-")} 1 "" "notifyd {escaped(__version__)}" "User Commands"',
            '.SH NAME', f'{escaped(name)} \\- {escaped(summary)}']


def notifyd_page():
    from notifyd.cli import build_parser
    parser = build_parser()
    synopsis = []
    for sub in all_parsers(parser):
        if sub is parser or not subcommands(sub):
            synopsis += [escaped(line) for line in usage_lines(sub)]
    commands = ['.SH SWITCHES']
    for action in own_switches(parser):
        commands += item(label(switch_label(action)), description(action))
    commands.append('.SH COMMANDS')
    for sub in all_parsers(parser):
        if sub is not parser:
            commands += command_section(sub, sub.prog.removeprefix('notifyd '))
    commands += topics_section(parser, 'notifyd')
    examples = ['.SH EXAMPLES']
    for line, text in [example for sub in all_parsers(parser) for example in sub.examples[:2]]:
        examples += item(bold(line), text)
    text = TEMPLATE.read_text()
    page = [*header('notifyd', parser.summary), '.SH SYNOPSIS', '.nf', *synopsis, '.fi']
    return ('\n'.join(page) + '\n' + text.replace('@COMMANDS@', '\n'.join(commands))
            .replace('@EXAMPLES@', '\n'.join(examples)))


def send_page():
    from notifyd.send import build_parser
    parser = build_parser('notifyd-send', standalone=True)
    lines = [*header('notifyd-send', parser.summary), '.SH SYNOPSIS', '.nf',
             *[escaped(line) for line in usage_lines(parser)], '.fi', '.SH DESCRIPTION',
             *details(parser.details)[1:], '.SH ARGUMENTS']
    for name, text in argument_rows(parser):
        lines += item(label(name), text)
    lines.append('.SH SWITCHES')
    for action in own_switches(parser):
        lines += item(label(switch_label(action)), description(action))
    lines += topics_section(parser, 'notifyd-send')
    lines.append('.SH ENVIRONMENT')
    for name, text in parser.environment:
        lines += item(italic(name), text)
    lines.append('.SH FILES')
    for name, text in parser.files:
        lines += item(italic(name), text)
    lines.append('.SH EXAMPLES')
    for line, text in parser.examples:
        lines += item(bold(line), text)
    lines += ['.SH EXIT STATUS', escaped('0 on success; 1 when the daemon cannot be reached, or --listen finds no '
                                         'such notification; 2 for a wrong command line.'),
              '.SH SEE ALSO', escaped(', '.join([*parser.see_also, 'notifyd(1)']) + '.')]
    return '\n'.join(lines) + '\n'


def manpage(page='notifyd'):
    """The man page PAGE (notifyd or notifyd-send), in roff."""
    if page == 'notifyd-send':
        return send_page()
    if page == 'notifyd':
        return notifyd_page()
    raise argparse.ArgumentTypeError(f'no man page {page!r}')
