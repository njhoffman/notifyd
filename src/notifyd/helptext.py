"""--help in help-format v1: line 1 `NAME [SUB] - summary`, then Usage, Description, Commands, Arguments,
Switches, Environment, Files, Examples and See also, each heading at column 0 and its body indented 2.

The spec is the argparse tree: `HelpParser` carries a command's summary, description, examples and the rest,
and each argument its allowed values (`choices`, or the words in `.complete` that completion offers) and the
default shown (`.show_default`), which the help appends in parentheses. The completion scripts and the man
page read the same tree, so none of them can drift from the parser.

The text is the same with and without color; it wraps to $FZF_PREVIEW_COLUMNS, $COLUMNS or the terminal (at
most 100; 80 when none is known). This module imports nothing heavy: help must be fast.
"""

import argparse
import os
import re
import sys
import textwrap

MAX_WIDTH = 100
DEFAULT_WIDTH = 80
# a label column wider than this puts its description on the next line
MAX_LABEL = 28
SECTIONS = ('Usage', 'Description', 'Commands', 'Arguments', 'Switches', 'Environment', 'Files', 'Examples',
            'See also')

BOLD, DIM, UNDERLINE, ACCENT, RESET = '\033[1m', '\033[2m', '\033[4m', '\033[38;5;80m', '\033[0m'


class HelpParser(argparse.ArgumentParser):
    """An ArgumentParser whose help is help-format v1. SUMMARY is line 1's text (also the command's entry
    in its parent's Commands and its completion description), DETAILS the Description (paragraphs split by
    a blank line; a paragraph whose lines start with spaces is kept as it is), USAGE the usage forms
    without the command name (default: made from the arguments), ARGUMENTS rows (label, text) for operands
    (default: one per positional), EXAMPLES (command, explanation) pairs, SEE_ALSO names, ENVIRONMENT and
    FILES rows, SHARED a (heading, rows) section for the top-level help, GLOBAL the command whose --help
    lists the global switches (None: this is a top-level help)."""

    def __init__(self, *args, summary='', details='', usage_forms=None, arguments=None, examples=(),
                 see_also=(), environment=(), files=(), shared=None, global_help=None, **kwargs):
        kwargs.setdefault('add_help', True)
        super().__init__(*args, **kwargs)
        self.summary = summary
        self.details = details
        self.usage_forms = usage_forms
        self.arguments = arguments
        self.examples = list(examples)
        self.see_also = list(see_also)
        self.environment = list(environment)
        self.files = list(files)
        self.shared = shared
        self.global_help = global_help
        for action in self._actions:
            if isinstance(action, argparse._HelpAction) and action.help == 'show this help message and exit':
                action.help = 'Show this help'

    def format_help(self):
        return render(self)


def arg(parser, *flags, complete=None, show_default=None, **kwargs):
    """parser.add_argument with the spec's extras: COMPLETE ('files', a source in completion.SOURCES, or a
    list of words offered) and SHOW_DEFAULT (the default the help names)."""
    action = parser.add_argument(*flags, **kwargs)
    action.complete = complete
    action.show_default = show_default
    return action


# -- the spec, as the help, the man page and the tests read it -------------------------

def subcommands(parser):
    """{name: parser} of PARSER's subcommands, in order."""
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def own_switches(parser):
    """The switches PARSER's help lists: all but -h/--help in a subcommand (a global switch there)."""
    top = parser.global_help is None if isinstance(parser, HelpParser) else True
    found = []
    for action in parser._actions:
        if not action.option_strings or action.help == argparse.SUPPRESS:
            continue
        if isinstance(action, argparse._HelpAction) and not top and '-h' in action.option_strings:
            continue
        found.append(action)
    return found


def positionals(parser):
    return [a for a in parser._actions if not a.option_strings and not isinstance(a, argparse._SubParsersAction)
            and a.help != argparse.SUPPRESS]


def values(action):
    """(the values ACTION allows or completion offers, whether they are only suggestions), or ([], False)."""
    if action.choices:
        return [str(c) for c in action.choices], False
    complete = getattr(action, 'complete', None)
    if isinstance(complete, (list, tuple)):
        return [str(c) for c in complete], True
    return [], False


def description(action):
    """ACTION's help with its values and default last, in parentheses."""
    text = action.help or ''
    words, suggested = values(action)
    parts = []
    if words:
        parts.append(('e.g. ' if suggested else '') + ', '.join(words))
    default = getattr(action, 'show_default', None)
    if default is not None:
        parts.append(f'default: {default}')
    return f'{text} ({"; ".join(parts)})' if parts else text


def placeholder(action):
    return str(action.metavar) if action.metavar is not None else action.dest.upper()


def switch_label(action):
    """-c, --config=PATH: the short forms first, a value as =VALUE on the long ones (-n N alone)."""
    shorts = [f for f in action.option_strings if not f.startswith('--')]
    longs = [f for f in action.option_strings if f.startswith('--')]
    if action.nargs == 0:
        return ', '.join(shorts + longs)
    value = placeholder(action)
    if not longs:
        return ', '.join(f'{f} {value}' for f in shorts)
    return ', '.join(shorts + [f'{f}={value}' for f in longs])


def operand(action):
    """A positional as usage writes it: NAME, [NAME], A | B, NAME ..."""
    words, suggested = values(action)
    text = ' | '.join(words) if words and not suggested else placeholder(action)
    if action.nargs == argparse.REMAINDER:
        return text
    if action.nargs in ('*', '+'):
        text = f'{text} ...'
    return f'[{text}]' if action.nargs in ('?', '*') else text


def usage_lines(parser):
    if parser.usage_forms is not None:
        return [f'{parser.prog} {form}'.rstrip() for form in parser.usage_forms]
    parts = [parser.prog]
    if subcommands(parser):
        parts.append('COMMAND')
    parts += [operand(a) for a in positionals(parser)]
    if any(not isinstance(a, (argparse._HelpAction, argparse._VersionAction)) for a in own_switches(parser)):
        parts.append('[switches]')
    return [' '.join(parts)]


def argument_rows(parser):
    if parser.arguments is not None:
        return list(parser.arguments)
    rows = []
    for action in positionals(parser):
        words, suggested = values(action)
        label = ' | '.join(words) if words and not suggested else placeholder(action)
        rows.append((label, action.help if words and not suggested and action.show_default is None
                     else description(action)))
    return rows


def command_rows(parser):
    return [(name, sub.summary) for name, sub in subcommands(parser).items()]


def all_parsers(parser):
    """PARSER and its subcommands' parsers, depth first."""
    yield parser
    for sub in subcommands(parser).values():
        yield from all_parsers(sub)


# -- layout ---------------------------------------------------------------------------

def help_width(env=None, stream=None):
    """$FZF_PREVIEW_COLUMNS, then $COLUMNS, then the terminal's width, at most 100; 80 when none is known."""
    env = os.environ if env is None else env
    for name in ('FZF_PREVIEW_COLUMNS', 'COLUMNS'):
        value = (env.get(name) or '').strip()
        if value.isdigit() and int(value) > 0:
            return min(int(value), MAX_WIDTH)
    stream = sys.stdout if stream is None else stream
    try:
        columns = os.get_terminal_size(stream.fileno()).columns
    except (AttributeError, OSError, ValueError):
        columns = 0
    return min(columns, MAX_WIDTH) if columns > 0 else DEFAULT_WIDTH


def use_color(env=None, stream=None):
    """Off with NO_COLOR; on with CLICOLOR_FORCE (fzf previews pipe the help) or on a terminal."""
    env = os.environ if env is None else env
    if env.get('NO_COLOR'):
        return False
    if env.get('CLICOLOR_FORCE', '0') not in ('', '0'):
        return True
    stream = sys.stdout if stream is None else stream
    try:
        return stream.isatty()
    except (AttributeError, ValueError):
        return False


class Paint:
    """The colors, or none: every painter returns its text unchanged when off."""

    TOKEN = re.compile(r'(?<![\w-])(--?[A-Za-z][\w-]*)(=[^\s,|\]]+)?|(?<![\w-])([A-Z][A-Z0-9_]+)(?![\w-])')

    def __init__(self, on):
        self.on = on

    def _wrap(self, code, text):
        return f'{code}{text}{RESET}' if self.on and text else text

    def heading(self, text):
        return self._wrap(BOLD, text)

    def accent(self, text):
        return self._wrap(ACCENT, text)

    def dim(self, text):
        return self._wrap(DIM, text)

    def placeholder(self, text):
        return self._wrap(UNDERLINE, text)

    def words(self, text):
        """Switches in the accent color (a =VALUE as a placeholder), UPPERCASE placeholders underlined."""
        if not self.on:
            return text

        def one(match):
            if match.group(1):
                value = match.group(2) or ''
                return self.accent(match.group(1)) + ('=' + self.placeholder(value[1:]) if value else '')
            return self.placeholder(match.group(3))
        return self.TOKEN.sub(one, text)

    def command_line(self, text, prog):
        """A usage line or an example: the command name in the accent color, then words()."""
        if text.startswith(prog):
            return self.accent(prog) + self.words(text[len(prog):])
        return self.words(text)

    def literal(self, label):
        """An Arguments label: placeholders underlined, literal values in the accent color."""
        if not self.on:
            return label
        return ' '.join(self.words(w) if re.fullmatch(r'[A-Z][A-Z0-9_]*(\.\.\.)?|[\[\]|.]+|-.*', w)
                        or not w[:1].isalnum() else self.accent(w) for w in label.split(' '))

    def trailing(self, lines):
        """Wrapped description lines with their closing (values; default) dim, also where it wraps."""
        if not self.on:
            return lines
        joined = ' '.join(lines)
        match = re.search(r'\([^()]*\)$', joined)
        if not match:
            return lines
        out, offset = [], 0
        for line in lines:
            start = max(match.start() - offset, 0)
            offset += len(line) + 1
            out.append(line if start >= len(line) else line[:start] + self.dim(line[start:]))
        return out


def wrap(text, width):
    return textwrap.wrap(text, max(width, 20), break_long_words=False, break_on_hyphens=False) or ['']


def blocks(text):
    """The paragraphs of a DETAILS text written as a docstring: its first line unindented, the rest by the
    indent they share; a paragraph still indented after that is preformatted."""
    first, _, rest = text.strip('\n').partition('\n')
    return (first.strip() + '\n' + textwrap.dedent(rest)).strip('\n').split('\n\n')


def paragraphs(text, width):
    """DETAILS at indent 2: paragraphs wrapped, preformatted ones (lines starting with spaces) as they are."""
    lines = []
    for block in blocks(text):
        if lines:
            lines.append('')
        if block.startswith(' '):
            lines += ['  ' + line for line in block.split('\n')]
        else:
            lines += ['  ' + line for line in wrap(' '.join(block.split()), width - 2)]
    return lines


def table(rows, width, paint, label_paint):
    """Two columns at indent 2: labels padded to one width, descriptions wrapped in their column; a label
    wider than MAX_LABEL has its description start on the next line, in the column."""
    fitting = [len(label) for label, _ in rows if len(label) <= MAX_LABEL]
    column = (max(fitting) if fitting else MAX_LABEL) + 4
    lines = []
    for label, text in rows:
        wrapped = paint.trailing(wrap(text, width - column))
        head = '  ' + label_paint(label)
        if len(label) > column - 4:
            lines.append(head)
            lines += [' ' * column + line for line in wrapped]
            continue
        lines.append(head + ' ' * (column - 2 - len(label)) + wrapped[0])
        lines += [' ' * column + line for line in wrapped[1:]]
    return lines


def render(parser, width=None, color=None, env=None, stream=None):
    """PARSER's help text."""
    width = help_width(env, stream) if width is None else width
    paint = Paint(use_color(env, stream) if color is None else color)
    prog = parser.prog
    top = parser.global_help is None
    sections = [[f'{paint.heading(prog)} - {parser.summary}']]

    def section(title, lines):
        if lines:
            sections.append([paint.heading(f'{title}:'), *lines])

    section('Usage', ['  ' + paint.command_line(line, prog) for line in usage_lines(parser)])
    if not top or parser.details:
        section('Description', paragraphs(parser.details, width) if parser.details else [])
    section('Commands', table(command_rows(parser), width, paint, paint.accent))
    if top and parser.shared:
        heading, rows = parser.shared
        section(heading, table(rows, width, paint, paint.literal))
    section('Arguments', table(argument_rows(parser), width, paint, paint.literal))
    switch_rows = [(switch_label(a), description(a)) for a in own_switches(parser)]
    switches = table(switch_rows, width, paint, paint.words)
    if not top:
        switches.append('  ' + paint.dim(f'Global switches: {parser.global_help} --help'))
    section('Switches', switches)
    section('Environment', table(parser.environment, width, paint, paint.placeholder))
    section('Files', table(parser.files, width, paint, lambda text: text))
    examples = []
    for line, text in parser.examples:
        examples.append('  ' + paint.command_line(line, prog.split()[0]))
        examples += ['      ' + part for part in wrap(text, width - 6)]
    section('Examples', examples)
    if parser.see_also:
        section('See also', ['  ' + line for line in wrap(', '.join(parser.see_also), width - 2)])
    if top and subcommands(parser):
        sections.append([f'Run {prog} COMMAND --help for details.'])
    return '\n\n'.join('\n'.join(lines) for lines in sections) + '\n'
