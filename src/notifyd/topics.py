"""`notifyd help TOPIC` and `notifyd-send help TOPIC`: a page for each literal value the completion offers.

The values are the spec's: a switch's or operand's `choices`, or the words in its `.complete` (helptext.arg).
Each has a Topic here (its summary is the value's description in the completion list, unless the command's
Arguments table describes it there), a duration (any 90s, 1h, 2w) and a preset (the installed ones) get a
page made for them. A page is help-format v1: line 1 `NAME TOPIC - summary`, then Usage (made from the
places the parser offers the value), Description, Examples and See also. Like --help it reads no config and
talks to no daemon; a preset's page reads that preset's file.
"""

import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from notifyd.helptext import (
    Paint,
    all_parsers,
    help_width,
    operand,
    own_switches,
    paragraphs,
    placeholder,
    positionals,
    use_color,
    values,
    wrap,
)

SEND = '{send}'          # in a topic's text: `notifyd send`, or `notifyd-send` on notifyd-send's pages


@dataclass
class Topic:
    """SUMMARY is line 1 (at most 70 characters) and the value's completion description; DETAILS the
    Description; EXAMPLES (command, explanation) pairs, {send} standing for the send command: notifyd-send's
    page keeps those that start with it, unless SEND_EXAMPLES gives its own. USAGE adds notifyd usage forms
    the parser does not show (a mode from the daemon)."""

    summary: str
    details: str
    examples: list
    see_also: list = field(default_factory=list)
    send_examples: list | None = None
    usage: list = field(default_factory=list)


def _urgency(word, what, extra):
    return Topic(
        summary=f'The {word} urgency: {what}',
        details=f"""The urgency a sender gives a notification ({SEND} -u {word}). Rules match it with match:
        {{urgency: {word}}} and set it with urgency: {word}; the presets style each urgency apart. {extra}""",
        examples=[(f"{SEND} -u {word} 'Backup' 'done'", f'Send a {word} notification'),
                  (f'notifyd rules --app zsh --urgency {word}', f'What a {word} one from zsh gets'),
                  (f'notifyd ctl close --urgency {word}', f'Close every open {word} one')],
        send_examples=[(f"{SEND} -u {word} 'Backup' 'done'", f'Send a {word} notification'),
                       (f"{SEND} -u {word} -a battery 'Battery' '40% left'", f'A {word} one from battery')],
        see_also=['notifyd rules', 'notifyd ctl close'])


def _shell(word, script, send_script):
    return Topic(
        summary=f'The {word} completion script',
        details=f"""notifyd completion {word} prints the {word} completion of notifyd, notifyd-send --completion
        {word} that of notifyd-send; just completions in the source tree writes both where {word} looks. Presets
        complete from the installed ones; ids, app names, rules and modes from the running daemon.""",
        examples=[(f'notifyd completion {word} > {script}', f'Install the {word} completion of notifyd'),
                  (f'notifyd completion {word} | head', 'Look at its start')],
        send_examples=[(f'notifyd-send --completion {word} > {send_script}', 'Install it'),
                       (f'notifyd-send --completion {word} | head', 'Look at its start')],
        see_also=['notifyd completion', 'notifyd-send --completion'])


ANCHOR_PLACES = {
    'top-left': 'at the top left corner', 'top-center': 'in the middle of the top edge',
    'top-right': 'at the top right corner', 'center-left': 'in the middle of the left edge',
    'center': 'in the middle', 'center-right': 'in the middle of the right edge',
    'bottom-left': 'at the bottom left corner', 'bottom-center': 'in the middle of the bottom edge',
    'bottom-right': 'at the bottom right corner',
}


def _anchor(word):
    where = ANCHOR_PLACES[word]
    return Topic(
        summary=f'Show the notification {where} of the monitor',
        details=f"""An anchor of {SEND} --position: this notification shows {where} of the monitor's work
        area instead of where the config's position.anchor puts the others (top-right unless set). The same
        words go in position.anchor and in a rule's position, which starts a stack of its own.""",
        examples=[(f"{SEND} --position {word} 'Hello' 'world'", f'One notification {where}'),
                  (f"{SEND} --position {word} -u low 'Backup' 'done'", 'A low one there')],
        see_also=['notifyd-send(1)', 'notifyd(1) CONFIGURATION'])


PARTS = {
    'app-icon': 'the app icon', 'app-name': 'the app name', 'time': 'the time it arrived',
    'title': 'the title', 'body': 'the body text', 'image': 'the picture', 'actions': 'the action buttons',
    'progress': 'the progress bar',
}


def _part(word):
    what = PARTS[word]
    other = 'time' if word != 'time' else 'app-name'
    return Topic(
        summary=f'A part to leave out: {what}',
        details=f"""A part {SEND} --hide-parts leaves out of this notification, alone or in a comma-separated
        list ({other},{word}), on top of what the config's and the rules' hide: lists leave out. The parts:
        app-icon, app-name, time, title, body, image, actions and progress.""",
        examples=[(f"{SEND} --hide-parts {word} 'Hello' 'world'", f'Without {what}'),
                  (f"{SEND} --hide-parts {other},{word} 'Hello' 'world'", f'Without {PARTS[other]} either')],
        see_also=['notifyd-send(1)', 'notifyd(1) CONFIGURATION'])


TOPICS = {
    'low': _urgency('low', 'background news', 'notifyd ctl pause holds it back like a normal one.'),
    'normal': _urgency('normal', 'the usual one', """It is also the default mode (notifyd ctl mode normal),
                       which rules match with match: {mode: normal}."""),
    'critical': _urgency('critical', 'shown even while paused', """notifyd ctl pause holds back all but
                         critical ones, and timeout-critical (never) keeps them until they are closed."""),
    'gtk': Topic(
        summary='The renderer that draws the notifications as GTK3 popups',
        details="""notifyd daemon --renderer gtk, the default: popups, the notification center and the
        previews are GTK3 windows styled by the preset and the rules.""",
        examples=[('notifyd daemon --renderer gtk', 'Draw popups (the default)'),
                  ('notifyd daemon --renderer gtk --replace', 'Take over from the running daemon')],
        see_also=['notifyd daemon', 'none']),
    'none': Topic(
        summary='The renderer that draws nothing and only logs',
        details="""notifyd daemon --renderer none owns the notification name and logs every event but opens
        no window: for a headless session, tests and debugging the rules.""",
        examples=[('notifyd daemon --renderer none -v', 'Log every event, debug ones too, and draw nothing'),
                  ('notifyd daemon --renderer none --log-format json', 'One JSON object per event')],
        see_also=['notifyd daemon', 'gtk']),
    'pretty': Topic(
        summary='The colorful event log, one aligned line per event',
        details="""notifyd daemon --log-format pretty, the default unless the config's log.format says
        otherwise: a line per event with its time, kind, app and text, colored as --color says.""",
        examples=[('notifyd daemon --log-format pretty', 'The colored log'),
                  ('notifyd daemon --log-format pretty --color never', 'The same without color')],
        see_also=['notifyd daemon', 'json']),
    'json': Topic(
        summary='The event log as one JSON object per line',
        details="""notifyd daemon --log-format json prints each event as a JSON object, for scripts and jq;
        notifyd ctl watch --json follows the running daemon's log the same way.""",
        examples=[('notifyd daemon --log-format json', 'One JSON object per event'),
                  ('notifyd ctl watch --json', "The running daemon's events as JSON")],
        see_also=['notifyd daemon', 'notifyd ctl watch', 'pretty']),
    'auto': Topic(
        summary='Color the log on a terminal, unless NO_COLOR is set',
        details="""notifyd daemon --color auto, the default: the log is colored when it goes to a terminal
        and NO_COLOR is not set, and plain in a file or a pipe.""",
        examples=[('notifyd daemon --color auto', 'Colored on a terminal'),
                  ('notifyd daemon --color auto --renderer none', 'Only the log, colored on a terminal')],
        see_also=['notifyd daemon', 'always', 'never']),
    'always': Topic(
        summary='Color the log, also in a file or a pipe',
        details="""notifyd daemon --color always colors the log wherever it goes, so a pager or a log file
        keeps the colors.""",
        examples=[('notifyd daemon --color always --renderer none', 'A colored log, nothing drawn'),
                  ('notifyd daemon --color always -v', 'Colored, with debug events')],
        see_also=['notifyd daemon', 'auto', 'never']),
    'never': Topic(
        summary='A plain log without color',
        details="""notifyd daemon --color never writes the log without escape codes, also on a terminal;
        NO_COLOR does the same for --color auto.""",
        examples=[('notifyd daemon --color never', 'A plain log'),
                  ('notifyd daemon --color never --renderer none', 'Only the plain log')],
        see_also=['notifyd daemon', 'auto', 'always']),
    'show': Topic(
        summary='Show the notification center',
        details="""notifyd ctl center show opens the center, the full-height panel with the open
        notifications and the history; it does nothing when it is open already.""",
        examples=[('notifyd ctl center show', 'Open the center'),
                  ('notifyd ctl center show && notifyd ctl status', 'Open it and see the counts')],
        see_also=['notifyd ctl center', 'hide', 'toggle']),
    'hide': Topic(
        summary='Hide the notification center',
        details="""notifyd ctl center hide closes the center when it is open. To take a notification off the
        screen, see notifyd ctl hide.""",
        examples=[('notifyd ctl center hide', 'Close the center'),
                  ('notifyd ctl center hide && notifyd ctl close-all', 'Close it and clear the screen')],
        see_also=['notifyd ctl center', 'notifyd ctl hide', 'show', 'toggle']),
    'toggle': Topic(
        summary='Flip a state: the center shown or hidden, a rule on or off',
        details="""notifyd ctl center toggle shows the center when it is hidden, else hides it (the default
        of ctl center, and what SIGUSR1 does). notifyd ctl rule NAME toggle turns the rule on when it is
        off, else off. To pause or resume, see notifyd ctl toggle.""",
        examples=[('notifyd ctl center toggle', 'Show or hide the center'),
                  ('notifyd ctl rule song toggle', 'Turn the rule song on or off')],
        see_also=['notifyd ctl center', 'notifyd ctl rule', 'notifyd ctl toggle']),
    'on': Topic(
        summary='Turn a rule on',
        details="""notifyd ctl rule NAME on turns the rule on again; the choice is kept across restarts and
        reloads, also for a rule that has enabled: false in the config.""",
        examples=[('notifyd ctl rule song on', 'Turn the rule song on'),
                  ('notifyd ctl rule', 'Every rule, on or off')],
        see_also=['notifyd ctl rule', 'off', 'toggle']),
    'off': Topic(
        summary='Turn a rule off',
        details="""notifyd ctl rule NAME off turns the rule off until it is turned on again, across
        restarts and reloads; notifyd ctl status lists the rules turned off.""",
        examples=[('notifyd ctl rule song off', 'Turn the rule song off'),
                  ('notifyd ctl rule song', 'Whether it is on')],
        see_also=['notifyd ctl rule', 'on', 'toggle']),
    'deadd': Topic(
        summary="deadd-notification-center: import its config, or the preset",
        details="""notifyd import deadd converts deadd.yml and the deadd.css next to it to a notifyd config;
        style values equal to the deadd preset are left out. The deadd preset, the default one, looks like
        deadd-notification-center as configured here.""",
        examples=[('notifyd import deadd', "Print deadd's config as notifyd's"),
                  ('notifyd ctl preview deadd', 'Sample notifications in the deadd preset')],
        see_also=['notifyd import', 'notifyd presets', 'dunst']),
    'dunst': Topic(
        summary="dunst: import its dunstrc, or the preset that looks like it",
        details="""notifyd import dunst converts the dunstrc: geometry, font, frame, urgency colors,
        timeouts, mouse buttons and rule sections carry over, on top of the dunst preset, which looks like
        the dunstrc in use here.""",
        examples=[('notifyd import dunst', "Print dunst's config as notifyd's"),
                  ('notifyd ctl preview dunst', 'Sample notifications in the dunst preset')],
        see_also=['notifyd import', 'notifyd presets', 'deadd']),
    'zsh': _shell('zsh', '~/.local/share/zsh/site-functions/_notifyd',
                  '~/.local/share/zsh/site-functions/_notifyd-send'),
    'bash': _shell('bash', '~/.local/share/bash-completion/completions/notifyd',
                   '~/.local/share/bash-completion/completions/notifyd-send'),
    'fish': _shell('fish', '~/.config/fish/completions/notifyd.fish',
                   '~/.config/fish/completions/notifyd-send.fish'),
    'notifyd': Topic(
        summary="The man page notifyd(1): commands, the config, rules, styles",
        details="""notifyd manpage prints it; just install links share/man/man1/notifyd.1 into
        ~/.local/share/man/man1, so man notifyd shows it.""",
        examples=[('notifyd manpage notifyd | man -l -', 'Read it'),
                  ('notifyd manpage notifyd > notifyd.1', 'Write it to a file')],
        see_also=['notifyd manpage', 'notifyd-send']),
    'notifyd-send': Topic(
        summary="The man page notifyd-send(1): sending notifications",
        details="""notifyd manpage notifyd-send prints it; just install links share/man/man1/notifyd-send.1
        into ~/.local/share/man/man1, so man notifyd-send shows it.""",
        examples=[('notifyd manpage notifyd-send | man -l -', 'Read it'),
                  ('notifyd manpage notifyd-send > notifyd-send.1', 'Write it to a file')],
        see_also=['notifyd manpage', 'notifyd']),
    **{word: _anchor(word) for word in ANCHOR_PLACES},
    **{word: _part(word) for word in PARTS},
}
TOPICS['normal'].usage = ['notifyd ctl mode normal']

UNITS = {'ms': 'millisecond', 's': 'second', 'm': 'minute', 'h': 'hour', 'd': 'day', 'w': 'week'}
DURATION = re.compile(r'([1-9][0-9]*)(ms|s|m|h|d|w)')
DURATION_DETAILS = """{word} is {length}. A DURATION is a number and a unit: ms, s, m, h, d or w (1500ms, 90s, 30m,
1h, 1d, 2w); snooze and --for take up to 30 days, --since up to 10 years."""


def duration_topic(word):
    """The page of a duration such as 1h, or None."""
    match = DURATION.fullmatch(word)
    if not match:
        return None
    count, unit = int(match[1]), UNITS[match[2]]
    length = f'{count} {unit}{"s" if count != 1 else ""}'
    last = unit if count == 1 else length
    return Topic(
        summary=f'A duration: {length}',
        details=DURATION_DETAILS.format(word=word, length=length),
        examples=[(f'notifyd ctl pause --for {word}', f'Do not disturb for {length}'),
                  (f'notifyd ctl history --since {word}', f'The notifications of the last {last}'),
                  (f'notifyd ctl mode focus --for {word}', f'The focus mode for {length}, then back')],
        see_also=['notifyd --help (Durations)'])


def preset_topic(word):
    """The page of the installed preset WORD, or None."""
    from notifyd.config import ConfigError, load_preset, preset_names
    if word not in preset_names():
        return None
    try:
        about = load_preset(word)['description'] or ''
    except ConfigError as exc:                      # a broken preset still has a page that says so
        about = f'broken: {" ".join(str(exc).split())}'
    head = about.split(' - ')[0]
    summary = f'The preset {word}: {head}' if head and len(f'The preset {word}: {head}') <= 70 else \
        f'The preset {word}'
    return Topic(
        summary=summary,
        details=f"""{about + '.' if about else ''}

        A preset is a whole look: colors, fonts, frame, sizes. notifyd ctl preset {word} switches to it
        until the next reload, preset: {word} in the config keeps it; a file of the same name in
        ~/.config/notifyd/presets/ takes the place of a bundled one.""",
        examples=[(f'notifyd ctl preview {word}', f'Sample notifications in {word}'),
                  (f'notifyd ctl preset {word}', f'Switch to {word} until the next reload')],
        see_also=['notifyd presets', 'notifyd ctl preset', 'notifyd ctl preview'])


# -- where the parser offers a value -------------------------------------------------

def offered(parser):
    """{word: [(subparser, action), ...]} of the literal values PARSER and its commands offer."""
    found = {}
    for sub in all_parsers(parser):
        for action in [*own_switches(sub), *positionals(sub)]:
            for word in values(action)[0]:
                found.setdefault(word, []).append((sub, action))
    return found


def usage_line(sub, action, word):
    """How SUB takes WORD for ACTION: notifyd daemon --renderer=gtk, notifyd ctl rule NAME on."""
    if action.option_strings:
        flag = max(action.option_strings, key=len)
        line = f'{sub.prog} {flag}={word}' if flag.startswith('--') else f'{sub.prog} {flag} {word}'
        # a value of a send switch goes with the notification it shapes
        return line + ' SUMMARY' if any(other.dest == 'summary' for other in positionals(sub)) else line
    before = []
    for other in positionals(sub):
        if other is action:
            break
        before.append(placeholder(other) if values(other)[0] == [] else operand(other).strip('[]'))
    return ' '.join([sub.prog, *before, word])


def places(parser, word, kind=None):
    """Usage lines for WORD: where PARSER offers it as a literal value, or (KIND) takes it from a completion
    source ('presets') or as a placeholder ('DURATION')."""
    lines = []
    for sub in all_parsers(parser):
        for action in [*own_switches(sub), *positionals(sub)]:
            if (word in values(action)[0] if kind is None else
                    getattr(action, 'complete', None) == kind or (kind == 'DURATION' and action.metavar == kind)):
                line = usage_line(sub, action, word)
                if line not in lines:
                    lines.append(line)
    return lines


def topic_for(word, parser):
    """(Topic, usage lines) of WORD as PARSER's command offers it, or None: a fixed value, a duration, a
    preset (notifyd only)."""
    standalone = parser.prog == 'notifyd-send'
    lines = places(parser, word)
    if word in TOPICS and lines:
        topic = TOPICS[word]
        if not standalone:
            lines += [*(places(parser, word, 'presets') if _is_preset(word) else []), *topic.usage]
        return topic, lines
    if standalone:
        return None
    topic = duration_topic(word)
    if topic:
        return topic, places(parser, word, 'DURATION')
    topic = preset_topic(word)
    if topic:
        return topic, places(parser, word, 'presets')
    return None


def _is_preset(word):
    """Whether a preset WORD is installed: config.preset_dirs' files, looked for without importing the config
    module (and YAML), which a fixed value's page does not need."""
    home = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'notifyd' / 'presets'
    return any((directory / f'{word}.yaml').is_file() for directory in (home, Path(__file__).parent / 'presets'))


def value_descriptions(parser, action):
    """[(word, description)] of the literal values ACTION offers in PARSER: the row of PARSER's Arguments
    table that names the word, else its topic's summary."""
    rows = dict(parser.arguments or []) if not action.option_strings else {}
    out = []
    for word in values(action)[0]:
        text = rows.get(word)
        if not text:
            topic = TOPICS.get(word) or duration_topic(word)
            text = topic.summary if topic else ''
        out.append((word, text))
    return out


# -- the page ------------------------------------------------------------------------

def examples_for(topic, prog):
    if prog == 'notifyd-send':
        chosen = topic.send_examples if topic.send_examples is not None else \
            [pair for pair in topic.examples if pair[0].startswith(SEND)]
    else:
        chosen = topic.examples
    send = 'notifyd-send' if prog == 'notifyd-send' else 'notifyd send'
    return [(line.replace(SEND, send), text.replace(SEND, send)) for line, text in chosen]


def render_topic(prog, word, topic, usage, width=None, color=None, env=None, stream=None):
    """The page of WORD for command PROG (notifyd or notifyd-send)."""
    width = help_width(env, stream) if width is None else width
    paint = Paint(use_color(env, stream) if color is None else color)
    send = 'notifyd-send' if prog == 'notifyd-send' else 'notifyd send'
    sections = [[f'{paint.heading(prog)} {paint.accent(word)} - {topic.summary}']]

    def section(title, lines):
        if lines:
            sections.append([paint.heading(f'{title}:'), *lines])

    section('Usage', ['  ' + paint.command_line(line, line.split()[0]) for line in usage])
    section('Description', paragraphs(topic.details.replace(SEND, send), width))
    lines = []
    for line, text in examples_for(topic, prog):
        lines.append('  ' + paint.command_line(line, line.split()[0]))
        lines += ['      ' + part for part in wrap(text, width - 6)]
    section('Examples', lines)
    if topic.see_also:
        section('See also', ['  ' + line for line in wrap(', '.join(topic.see_also), width - 2)])
    return '\n\n'.join('\n'.join(lines) for lines in sections) + '\n'


def show(parser, word, out, err):
    """Print WORD's page for PARSER's command to OUT; an unknown topic is an error on ERR, exit 2."""
    found = topic_for(word, parser)
    if found is None:
        print(f'{parser.prog} help: no command or topic {word!r}', file=err)
        return 2
    out.write(render_topic(parser.prog, word, *found))
    return 0


def fixed_topics(parser):
    """[(word, summary)] of the values PARSER's command offers that have a page: the fixed ones sorted, then
    the suggested durations, for completion and the man page (presets come from the installed ones)."""
    words = offered(parser)
    fixed = sorted((word, TOPICS[word].summary) for word in words if word in TOPICS)
    return fixed + [(word, duration_topic(word).summary) for word in words if word not in TOPICS
                    and duration_topic(word)]
