"""Config loading: defaults, the user's YAML file, presets, durations.

Everything in the file is optional. A rule (see rules.py) is a partial config applied to the
notifications it matches, so the keys below are also what a rule can set.
"""

import copy
import math
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

PRESET_DIR = Path(__file__).parent / 'presets'

DEFAULTS = {
    'preset': 'deadd',
    'position': {
        'anchor': 'top-right',   # top-, center- or bottom- and left, center or right; center: the middle
        'x': None,               # pixels from the left of the work area (negative: from its right), over the anchor
        'y': None,               # pixels from its top (negative: from its bottom, and the stack grows upward)
        'margin': [30, 5],       # distance from the anchored edges: [vertical, horizontal]
        'gap': 10,               # space between stacked notifications
        'follow': 'mouse',       # mouse (the monitor under the pointer), focus (the focused window's) or none
        'monitor': 0,            # without follow (or when it finds none): an index or an output name (DP-1)
    },
    'width': 350,
    'height': None,              # px, at least; text past it is cut (hovering shows it)
    'max-width': None,           # instead of width: as wide as the content, up to this
    'max-height': None,          # no taller than this: text past it is cut (hovering shows it)
    'timeout': 8000,             # ms; 0 never expires; auto: by how much there is to read
    'timeout-critical': 0,       # critical notifications without a rule timeout
    'max-visible': 6,            # more wait until one closes
    'stack-duplicates': True,    # an identical notification (app, summary, body, urgency) replaces it, counted
    'rate-limit': None,          # {count: 5, per: 10s}: past COUNT new ones from an app in PER, one card counts on
    'group-by': [],              # e.g. [app]: a new one with the same app replaces the open one, counted
    'icon': {'size': 25, 'name': None},
    'image': {'size': 75, 'path': None, 'margin-right': 0, 'wrap': False},
    'title': {'max-lines': 0},   # 0: as many as it needs
    'body': {'max-lines': 6},
    'time-format': '%H:%M',      # strftime: the time on popups and in the center (%I:%M %p)
    'markup': 'full',            # full (Pango), strip (text only), plain (shown as typed)
    'lock': {'pause': False, 'processes': ['i3lock', 'xsecurelock', 'slock', 'betterlockscreen']},
    'indicate-waiting': True,    # +N on the last popup while N wait for room
    'timeout-bar': False,        # true: a thin bar along the popup drains as its timer runs
    'on-expire': 'close',        # or hide: once its time is up it leaves the screen but stays open in the center
    'ignore-close': False,       # true (in a rule): the app closing its own notification is ignored
    'fullscreen': 'show',        # or delay: wait while the focused window is fullscreen (not critical ones)
    'hide': [],                  # parts not shown: app-icon, app-name, time, title, body, image, actions, progress
    'class': None,               # extra CSS class for the notification
    'skip': False,               # true: not shown (still logged, and kept in history)
    'snooze-buttons': [],        # snooze buttons on the popup: [10m, 1h]
    'sound': None,               # a sound file or freedesktop sound name; false: silent (else the sender's hints)
    'buttons': [],               # extra buttons that run commands: [{label: Next, run: playerctl next}]
    'copy-code': True,           # a "Copy 123456" button when the text holds a one-time code
    'copy-code-clear': 60000,    # ms until a copied code leaves the clipboard (if still there); 0 never
    'actions': {'drop': []},     # the sender's actions left out, by key or label (text or /regex/)
    'run': None,                 # a shell command run for each matching notification (NOTIFYD_* env, JSON on stdin)
    'run-on': ['receive'],       # when run runs: any of receive, action (one is invoked), close
    'filter': None,              # a command that may rewrite it before it shows: prints a JSON object (see docs)
    'filter-timeout': 500,       # ms the filter may take; then it shows unchanged
    'idle-threshold': 0,         # no expiry while the user has been idle this long (0: off)
    'history': {'size': 100, 'keep': True, 'persist': True},   # persist: $XDG_STATE_HOME/notifyd/history.jsonl
    'log': {'format': 'pretty', 'color': 'auto', 'level': 'info', 'file': None},
    'click': {'left': 'dismiss', 'middle': 'dismiss-all', 'right': 'default-action'},
    'snooze-default': 600000,    # ms: ctl snooze ID and the center's z without a duration (10m)
    'center': {'width': 400, 'side': 'right', 'hide-on-leave': True, 'mpris': True, 'volume': True, 'brightness': True,
               'modes': True, 'time-format': None,      # of its cards: strftime or relative (5 min ago)
               'cards': 20, 'keyboard': True, 'remote-art': True, 'mpris-ignore': [], 'buttons': [], 'sliders': [],
               'group': False,
               'toggle-key': '<Super><Control>grave'},   # the WM's toggle binding, which the grab swallows
    'fade': {'in': 0, 'out': 150},   # ms; picom fades windows in, but not translucent ones out
    'style': {},
    'rules': [],
    'schedule': [],              # windows of the week that start a pause or a mode: see schedule.py
}

TOP_LEVEL = set(DEFAULTS)
SECTIONS = {key: set(value) for key, value in DEFAULTS.items() if isinstance(value, dict)}   # their known keys
# the parts of a style that are mappings themselves
STYLE_PARTS = ('title', 'title-end', 'body', 'appname', 'time', 'count', 'image-caption', 'low', 'normal', 'critical',
               'progress', 'timeout-bar', 'button', 'classes')
MAX_DURATION = 49 * 86400_000    # ms: GLib's timers count to about 49.7 days
DURATION_KEYS = ('timeout', 'timeout-critical', 'idle-threshold', 'filter-timeout', 'copy-code-clear',
                 'snooze-default')
AUTO = 'auto'             # timeout: reading_time() of its text
GROUP_FIELDS = ('app', 'summary', 'category', 'urgency')
RELATIVE = 'relative'     # center.time-format: 5 min ago
FOLLOW = ('mouse', 'focus', 'none')
ANCHORS = (*(f'{v}-{h}' for v in ('top', 'bottom') for h in ('left', 'center', 'right')),
           'center-left', 'center', 'center-right')
RUN_EVENTS = ('receive', 'action', 'close')
HIDE_PARTS = {'app-icon', 'app-name', 'time', 'title', 'body', 'image', 'actions', 'progress'}


class ConfigError(Exception):
    pass


def config_home():
    return Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / 'notifyd'


def default_path():
    return config_home() / 'config.yaml'


def deep_merge(base, over):
    """BASE with OVER on top: dicts merge key by key, anything else is replaced. Returns a new dict."""
    out = copy.deepcopy(base)
    for key, value in (over or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


_DURATION = re.compile(r'^\s*(\d+(?:\.\d+)?)\s*(ms|s|m|h|d|w)?\s*$')


def _whole_ms(value, key, most):
    if not value <= most:                        # also what is not a number
        raise ConfigError(f'{key}: a duration is at most {most // 86400_000} days')
    return int(value)


def parse_duration(value, key='timeout', most=MAX_DURATION):
    """Milliseconds (at most MOST) from 8000, '8s', '1500ms', '2m', '1h', '7d', '2w', 'never' (0) or 0."""
    if isinstance(value, bool):
        raise ConfigError(f'{key}: expected a duration such as 8s, got {value!r}')
    if isinstance(value, (int, float)):
        if value < 0:
            raise ConfigError(f'{key}: a duration cannot be negative ({value})')
        return _whole_ms(value, key, most)
    if isinstance(value, str):
        if value.strip() == 'never':
            return 0
        found = _DURATION.match(value)
        if found:
            number, unit = float(found.group(1)), found.group(2) or 'ms'
            return _whole_ms(number * {'ms': 1, 's': 1000, 'm': 60000, 'h': 3600000, 'd': 86400_000,
                                       'w': 7 * 86400_000}[unit], key, most)
    raise ConfigError(f'{key}: expected a duration such as 8s, 1500ms or never, got {value!r}')


def format_duration(ms):
    if ms == 0:
        return 'never'
    if ms % 60000 == 0:
        return f'{ms // 60000}m'
    if ms % 1000 == 0:
        return f'{ms // 1000}s'
    return f'{ms}ms'


# settings the renderer reads as whole numbers: (path, may be negative)
NUMBER_KEYS = ((('width',), False), (('height',), False), (('max-width',), False), (('max-height',), False),
               (('position', 'x'), True), (('position', 'y'), True),
               (('image', 'size'), False), (('image', 'margin-right'), True),
               (('icon', 'size'), False), (('title', 'max-lines'), False), (('body', 'max-lines'), False),
               (('position', 'monitor'), False), (('history', 'size'), False), (('max-visible',), False),
               (('center', 'width'), False), (('center', 'cards'), False),
               (('position', 'gap'), True))
# of those, the ones that an empty value (`gap:` and nothing) does not unset
NUMBERS_NEEDED = (('position', 'gap'), ('image', 'margin-right'))


def _check_numbers(settings, where):
    for path, negative in NUMBER_KEYS:
        parent = settings
        for key in path[:-1]:
            parent = parent.get(key) if isinstance(parent, dict) else None
        if not isinstance(parent, dict) or path[-1] not in parent:
            continue
        if parent[path[-1]] is None and path not in NUMBERS_NEEDED:
            continue
        value = parent[path[-1]]
        if path == ('position', 'monitor') and isinstance(value, str) and not value.lstrip('-').isdigit():
            continue                                         # an output name
        if isinstance(value, str) and value.strip().lstrip('-').isdigit():
            value = int(value)
        if isinstance(value, bool) or not isinstance(value, int) or (value < 0 and not negative):
            kind = 'a whole number' if negative else 'a whole number >= 0'
            raise ConfigError(f'{where}: {".".join(path)}: expected {kind}, got {parent[path[-1]]!r}')
        parent[path[-1]] = value


def _check_position(settings, where):
    """position.follow is one of FOLLOW; position.monitor an index or an output name (kept as text)."""
    position = settings.get('position')
    if not isinstance(position, dict):
        return
    if 'anchor' in position and position['anchor'] not in ANCHORS:
        raise ConfigError(f'{where}: position.anchor: expected one of {", ".join(ANCHORS)}, '
                          f'got {position["anchor"]!r}')
    if 'follow' in position and position['follow'] not in FOLLOW:
        raise ConfigError(f'{where}: position.follow: expected one of {", ".join(FOLLOW)}, '
                          f'got {position["follow"]!r}')
    monitor = position.get('monitor')
    if isinstance(monitor, str) and monitor.strip() and not monitor.strip().lstrip('-').isdigit():
        position['monitor'] = monitor.strip()


def parse_position(text):
    """The `position` settings of a --position: an anchor (top-center) or pixels X,Y."""
    text = str(text).strip()
    if text in ANCHORS:
        return {'anchor': text, 'x': None, 'y': None}
    found = re.fullmatch(r'(-?\d{1,5})\s*,\s*(-?\d{1,5})', text)
    if not found:
        raise ConfigError(f'position: expected X,Y in pixels or one of {", ".join(ANCHORS)}, got {text!r}')
    return {'x': int(found.group(1)), 'y': int(found.group(2))}


# a size and the maximum that replaces it: the one set last (the config, the hints, each rule) counts
SIZE_PAIRS = (('width', 'max-width'), ('height', 'max-height'))


def parse_wrap(value, where='image.wrap'):
    """image.wrap: False (beside the picture, the default), 'auto' (true: the lines that start below the
    picture use the full width) or the first line under it (a number from 1; the title is line 1)."""
    if value is None or value is False or (isinstance(value, str) and value.strip().lower() in ('false', 'off')):
        return False
    if value is True or (isinstance(value, str) and value.strip().lower() in ('auto', 'true', 'on')):
        return 'auto'
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value)
    if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 1000:
        return value
    raise ConfigError(f'{where}: expected auto, false or a line number from 1 (the title is line 1), '
                      f'got {value!r}')


def lay_over(base, over):
    """deep_merge, but a width in OVER ends a max-width in BASE and the other way round (heights too), and
    an anchor ends x and y."""
    out = deep_merge(base, over)
    for pair in SIZE_PAIRS:
        for mine, other in (pair, pair[::-1]):
            if over.get(mine) and not over.get(other):
                out[other] = None
    position = over.get('position')
    if isinstance(position, dict) and 'anchor' in position:
        out['position'].update(x=position.get('x'), y=position.get('y'))
    return out


def drop_empty_sections(settings):
    """SETTINGS without its empty sections (a `center:` whose lines are all commented out): the defaults."""
    return {key: value for key, value in settings.items() if not (value is None and key in SECTIONS)}


def _check_sections(settings, where):
    """Each section is a mapping; returns a warning for each key in one that nothing reads."""
    warnings = []
    for section, known in SECTIONS.items():
        if section not in settings:
            continue
        value = settings[section]
        if not isinstance(value, dict):
            raise ConfigError(f'{where}: {section}: expected a mapping ({section}: {{...}}), got {value!r}')
        if section == 'style':
            check_style(value, f'{where}: style')
        elif section != 'click':                 # an unknown click button is an error of its own
            warnings += [f'{where}: unknown key {f"{section}.{key}"!r} (ignored)'
                         for key in value if key not in known]
    for path in (('icon', 'name'), ('image', 'path'), ('center', 'toggle-key'), ('log', 'file')):
        _present, value = _get_path(settings, path)
        if value is not None and not isinstance(value, str):
            raise ConfigError(f'{where}: {".".join(path)}: expected text, got {value!r}')
    return warnings


def check_style(style, where):
    """The parts of a style (a config's, a rule's or a preset's) that are mappings."""
    for part in STYLE_PARTS:
        if style.get(part) is not None and not isinstance(style[part], dict):
            raise ConfigError(f'{where}.{part}: expected a mapping, got {style[part]!r}')
    for name, attributes in (style.get('classes') or {}).items():
        if not isinstance(attributes, dict):
            raise ConfigError(f'{where}.classes.{name}: expected a mapping of text attributes '
                              f'such as {{foreground: red}}, got {attributes!r}')


def _is_slider(spec):
    if not isinstance(spec, dict) or not set(spec) <= {'label', 'get', 'set', 'min', 'max', 'icon'}:
        return False
    low, high = spec.get('min', 0), spec.get('max', 100)
    return (all(isinstance(spec.get(key), str) and spec[key].strip() for key in ('label', 'get', 'set'))
            and isinstance(spec.get('icon', ''), str)
            and all(isinstance(n, int) and not isinstance(n, bool) for n in (low, high)) and low < high)


def normalize(settings, where='config'):
    """Parse durations and check value shapes in place; returns the list of warnings."""
    warnings = _check_sections(settings, where)
    _check_position(settings, where)
    _check_numbers(settings, where)
    for key in DURATION_KEYS:
        if key in settings:
            if key == 'timeout' and settings[key] == AUTO:
                continue
            settings[key] = parse_duration(settings[key], f'{where}: {key}')
    if 'snooze-default' in settings and not 1000 <= settings['snooze-default'] <= 30 * 86400_000:
        raise ConfigError(f'{where}: snooze-default: from 1s to 30 days')
    if isinstance(settings.get('image'), dict) and 'wrap' in settings['image']:
        settings['image']['wrap'] = parse_wrap(settings['image']['wrap'], f'{where}: image.wrap')
    if 'hide' in settings:
        hide = settings['hide']
        if isinstance(hide, str):
            hide = [hide]
        if not isinstance(hide, list):
            raise ConfigError(f'{where}: hide: expected a list of parts')
        unknown = [part for part in hide if part not in HIDE_PARTS]
        if unknown:
            warnings.append(f'{where}: hide: unknown part(s) {", ".join(map(str, unknown))} '
                            f'(known: {", ".join(sorted(HIDE_PARTS))})')
        settings['hide'] = [part for part in hide if part in HIDE_PARTS]
    if isinstance(settings.get('fade'), dict):
        for key in ('in', 'out'):
            if key in settings['fade']:
                settings['fade'][key] = parse_duration(settings['fade'][key], f'{where}: fade.{key}')
    if 'group-by' in settings:
        group = settings['group-by'] or []
        group = [group] if isinstance(group, str) else group
        if not isinstance(group, list) or any(f not in GROUP_FIELDS for f in group):
            raise ConfigError(f'{where}: group-by: expected a list of {", ".join(GROUP_FIELDS)}')
        settings['group-by'] = group
    if settings.get('rate-limit') not in (None, False):
        limit = settings['rate-limit']
        if not isinstance(limit, dict) or set(limit) != {'count', 'per'} or isinstance(limit['count'], bool) \
                or not isinstance(limit['count'], int) or limit['count'] < 1:
            raise ConfigError(f'{where}: rate-limit: expected {{count: N, per: DURATION}}, '
                              'such as {count: 5, per: 10s}')
        per = parse_duration(limit['per'], f'{where}: rate-limit.per')
        if per <= 0:
            raise ConfigError(f'{where}: rate-limit.per: expected a duration such as 10s')
        settings['rate-limit'] = {'count': limit['count'], 'per': per}
    elif 'rate-limit' in settings:
        settings['rate-limit'] = None
    if 'snooze-buttons' in settings:
        spans = settings['snooze-buttons'] or []
        spans = [spans] if isinstance(spans, (str, int)) and not isinstance(spans, bool) else spans
        if not isinstance(spans, list):
            raise ConfigError(f'{where}: snooze-buttons: expected a list of durations such as [10m, 1h]')
        spans = [parse_duration(span, f'{where}: snooze-buttons') for span in spans]
        if any(not 1000 <= span <= 30 * 86400_000 for span in spans):
            raise ConfigError(f'{where}: snooze-buttons: each from 1s to 30 days')
        settings['snooze-buttons'] = spans
    if 'buttons' in settings:
        buttons = settings['buttons'] or []
        if not isinstance(buttons, list) or not all(
                isinstance(b, dict) and isinstance(b.get('label'), str) and isinstance(b.get('run'), str)
                for b in buttons):
            raise ConfigError(f'{where}: buttons: expected a list of {{label: TEXT, run: COMMAND}}')
        settings['buttons'] = buttons
    if isinstance(settings.get('actions'), dict) and 'drop' in settings['actions']:
        drop = settings['actions']['drop'] or []
        drop = [drop] if isinstance(drop, str) else drop
        if not isinstance(drop, list) or not all(isinstance(item, str) for item in drop):
            raise ConfigError(f'{where}: actions.drop: expected a list of action keys or labels (text or /regex/)')
        for item in drop:
            regex = re.fullmatch(r'/(.*)/([i]*)', item, re.S)
            if regex:
                try:
                    re.compile(regex.group(1))
                except re.error as exc:
                    raise ConfigError(f'{where}: actions.drop: bad regex {item}: {exc}') from exc
        settings['actions']['drop'] = drop
    elif 'actions' in settings and not isinstance(settings['actions'], dict):
        raise ConfigError(f'{where}: actions: expected {{drop: [KEY or LABEL, ...]}}')
    if 'history' in settings:
        history = settings['history']
        if not isinstance(history, dict):
            raise ConfigError(f'{where}: history: expected {{size: N, keep: true|false, persist: true|false}}')
        if 'size' in history and history['size'] is None:
            raise ConfigError(f'{where}: history.size: expected a whole number >= 0')
    if 'run-on' in settings:
        events = settings['run-on'] or []
        events = [events] if isinstance(events, str) else events
        if not isinstance(events, list) or any(event not in RUN_EVENTS for event in events):
            raise ConfigError(f'{where}: run-on: expected a list of {", ".join(RUN_EVENTS)}')
        settings['run-on'] = events
    if 'copy-code' in settings and not isinstance(settings['copy-code'], bool):
        raise ConfigError(f'{where}: copy-code: expected true or false')
    if settings.get('filter') is not None and not isinstance(settings['filter'], str):
        raise ConfigError(f'{where}: filter: expected a shell command')
    if settings.get('run') is not None and not isinstance(settings['run'], str):
        raise ConfigError(f'{where}: run: expected a shell command')
    if settings.get('sound') not in (None, False) and not isinstance(settings['sound'], str):
        raise ConfigError(f'{where}: sound: expected a file, a sound name, or false')
    center = settings.get('center')
    if isinstance(center, dict) and 'buttons' in center:
        buttons = center['buttons'] or []
        if not isinstance(buttons, list) or not all(
                isinstance(b, dict) and isinstance(b.get('label'), str) and isinstance(b.get('run'), str)
                and isinstance(b.get('state', ''), str) and isinstance(b.get('icon', ''), str) for b in buttons):
            raise ConfigError(f'{where}: center.buttons: expected a list of {{label: TEXT, run: COMMAND, '
                              'state: COMMAND, icon: NAME}} (state and icon are optional)')
        center['buttons'] = buttons
    if isinstance(center, dict) and 'sliders' in center:
        center['sliders'] = center['sliders'] or []
        if not isinstance(center['sliders'], list) or not all(map(_is_slider, center['sliders'])):
            raise ConfigError(f'{where}: center.sliders: expected a list of {{label: TEXT, get: COMMAND, set: COMMAND, '
                              'min: N, max: N, icon: NAME}} (min, max and icon are optional; min below max)')
    if isinstance(center, dict) and 'mpris-ignore' in center:
        ignore = center['mpris-ignore'] or []
        if not isinstance(ignore, list) or not all(isinstance(name, str) for name in ignore):
            raise ConfigError(f'{where}: center.mpris-ignore: expected a list of player names')
        center['mpris-ignore'] = ignore
    if isinstance(settings.get('lock'), dict):
        lock = settings['lock']
        if not isinstance(lock.get('pause', False), bool):
            raise ConfigError(f'{where}: lock.pause: expected true or false')
        processes = lock.get('processes', [])
        if not isinstance(processes, list) or not all(isinstance(p, str) for p in processes):
            raise ConfigError(f'{where}: lock.processes: expected a list of process names')
    if not isinstance(settings.get('timeout-bar', False), bool):
        raise ConfigError(f'{where}: timeout-bar: expected true or false')
    if not isinstance(settings.get('ignore-close', False), bool):
        raise ConfigError(f'{where}: ignore-close: expected true or false')
    if 'fullscreen' in settings and settings['fullscreen'] not in ('show', 'delay'):
        raise ConfigError(f'{where}: fullscreen: expected show or delay, got {settings["fullscreen"]!r}')
    if 'markup' in settings and settings['markup'] not in ('full', 'strip', 'plain'):
        raise ConfigError(f'{where}: markup: expected full, strip or plain, got {settings["markup"]!r}')
    for path in (('time-format',), ('center', 'time-format')):
        present, value = _get_path(settings, path)
        if present and not (value is None and len(path) == 2) and (
                not isinstance(value, str) or not value.strip() or (value == RELATIVE and len(path) == 1)):
            raise ConfigError(f'{where}: {".".join(path)}: expected a strftime format such as "%I:%M %p"'
                              f'{" or relative" if len(path) == 2 else ""}, got {value!r}')
    _check_shapes(settings, where)
    return warnings


# settings that must be true or false (a string such as "no" would count as true)
BOOL_KEYS = (('stack-duplicates',), ('indicate-waiting',), ('skip',), ('copy-code',), ('history', 'keep'),
             ('history', 'persist'), ('center', 'hide-on-leave'), ('center', 'mpris'), ('center', 'volume'),
             ('center', 'brightness'), ('center', 'modes'), ('center', 'keyboard'), ('center', 'remote-art'),
             ('center', 'group'))
# settings with a fixed set of values (anything else silently did nothing)
CHOICE_KEYS = {('on-expire',): ('close', 'hide'),
               ('center', 'side'): ('left', 'right'), ('log', 'level'): ('debug', 'info', 'warn', 'error'),
               ('log', 'format'): ('pretty', 'json'), ('log', 'color'): ('auto', 'always', 'never')}
CLICK_VALUES = ('dismiss', 'dismiss-all', 'default-action', 'hide', 'hide-app', 'none')


def _get_path(settings, path):
    parent = settings
    for key in path[:-1]:
        parent = parent.get(key) if isinstance(parent, dict) else None
    if isinstance(parent, dict) and path[-1] in parent:
        return True, parent[path[-1]]
    return False, None


def _check_shapes(settings, where):
    """Booleans, choices, margins, click values and a rule's preset: values that would fail or do nothing
    at runtime are config errors, so `notifyd check` finds them."""
    for path in BOOL_KEYS:
        present, value = _get_path(settings, path)
        if present and not isinstance(value, bool):
            raise ConfigError(f'{where}: {".".join(path)}: expected true or false, got {value!r}')
    for path, choices in CHOICE_KEYS.items():
        present, value = _get_path(settings, path)
        if present and value not in choices:
            raise ConfigError(f'{where}: {".".join(path)}: expected one of {", ".join(choices)}, got {value!r}')
    present, margin = _get_path(settings, ('position', 'margin'))
    if present:
        values = margin if isinstance(margin, list) else [margin]
        if not 1 <= len(values) <= 2 or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                 and math.isfinite(v) for v in values):
            raise ConfigError(f'{where}: position.margin: expected a number or [vertical, horizontal], '
                              f'got {margin!r}')
    click = settings.get('click')
    if isinstance(click, dict):
        for button, value in click.items():
            if button not in ('left', 'middle', 'right'):
                raise ConfigError(f'{where}: click.{button}: expected left, middle or right')
            if not (value in CLICK_VALUES or (isinstance(value, str) and value.startswith('exec:')
                                               and value[len('exec:'):].strip())):
                raise ConfigError(f'{where}: click.{button}: expected one of {", ".join(CLICK_VALUES)} or '
                                  f'"exec: COMMAND", got {value!r}')
    elif 'click' in settings:
        raise ConfigError(f'{where}: click: expected {{left: ..., middle: ..., right: ...}}')
    if where != 'config' and 'preset' in settings:
        load_preset(settings['preset'])          # a rule's preset: fail early, as the config's does


@dataclass
class Config:
    settings: dict
    path: Path | None = None
    warnings: list = field(default_factory=list)
    files: list = field(default_factory=list)       # PATH and every file it includes, missing ones too

    @property
    def rules(self):
        return self.settings['rules']

    def base(self):
        """The settings every notification starts from (no rules)."""
        return {k: v for k, v in self.settings.items() if k not in ('rules', 'schedule')}


def _read(path):
    try:
        return path.read_text()
    except OSError as exc:
        raise ConfigError(f'{path}: {exc.strerror}') from exc
    except UnicodeDecodeError as exc:
        raise ConfigError(f'{path}: not UTF-8 text (byte {exc.start})') from exc


def _parse(text, name):
    try:
        user = yaml.safe_load(text) or {}
    except (yaml.YAMLError, ValueError, RecursionError) as exc:   # ValueError: a date such as 2026-13-45
        raise ConfigError(f'{name}: {exc}') from exc
    if not isinstance(user, dict):
        raise ConfigError(f'{name}: expected a mapping at the top level')
    return user


def _gather(path, text, files, above=()):
    """[(path, its mapping, warnings)] of the config at PATH and the files it includes, those first. FILES gets each
    path as it is met, missing ones too; ABOVE: the files that led here. One met before counts where it was."""
    user = _parse(text, path or 'config')
    includes = user.pop('include', None) or []
    includes = [includes] if isinstance(includes, str) else includes
    if not isinstance(includes, list) or not all(isinstance(name, str) and name.strip() for name in includes):
        raise ConfigError(f'{path or "config"}: include: expected a file or a list of files')
    above = (*above, *([path.resolve()] if path else ()))
    parts, warnings = [], []
    for name in includes:
        child = (path.parent if path else config_home()) / Path(name).expanduser()
        if child.resolve() in above:
            raise ConfigError(f'{path}: include: {name}: it includes this file')
        if child.resolve() in {file.resolve() for file in files}:
            continue
        files.append(child)
        if not child.exists():
            warnings.append(f'include: {child}: no such file')
            continue
        parts += _gather(child, _read(child), files, above)
    return [*parts, (path, user, warnings)]


def _check(user, first_rule=0):
    """The rules of USER, one file's mapping, compiled (numbered from FIRST_RULE), and the warnings for all of it;
    ConfigError when something in it is wrong."""
    warnings = [f'unknown key {key!r} (ignored)' for key in user if key not in TOP_LEVEL]
    settings = deep_merge(DEFAULTS, drop_empty_sections({k: v for k, v in user.items() if k in TOP_LEVEL}))
    warnings += normalize(settings)
    rules = settings.get('rules') or []
    if not isinstance(rules, list):
        raise ConfigError('rules: expected a list')
    from notifyd.rules import compile_rules  # rules imports this module
    rules, rule_warnings = compile_rules(rules, first_rule)
    from notifyd.schedule import parse_schedule  # schedule imports this module
    parse_schedule(settings.get('schedule'))
    load_preset(settings['preset'])   # fail early on an unknown preset
    return rules, warnings + rule_warnings


def load_config(path=None, text=None, files=None):
    """The config from PATH (default ~/.config/notifyd/config.yaml), or from TEXT, on top of the files it includes.
    A missing file is the defaults; a broken one raises ConfigError. FILES, a list, gets the path of each file
    that counts, also when one is broken."""
    files = [] if files is None else files
    if text is None:
        path = Path(path) if path else default_path()
        files.append(path)
        text = _read(path) if path.exists() else ''
    merged, rules, warnings = {}, [], []
    parts = _gather(path, text, files)
    named = len(files) > 1                        # several files: say which one
    for part, user, found in parts:
        try:
            more, problems = _check(user, len(rules))
        except ConfigError as exc:
            raise ConfigError(f'{part or "config"}: {exc}' if named else str(exc)) from exc
        rules += more
        warnings += [f'{part or "config"}: {problem}' if named else problem for problem in (*found, *problems)]
        merged = lay_over(merged, drop_empty_sections({k: v for k, v in user.items()
                                                       if k in TOP_LEVEL and k != 'rules'}))
    settings = deep_merge(DEFAULTS, merged)
    normalize(settings)
    settings['rules'] = rules
    from notifyd.schedule import parse_schedule
    settings['schedule'] = parse_schedule(settings.get('schedule'))
    return Config(settings=settings, path=path, warnings=warnings, files=files)


# -- presets -----------------------------------------------------------------

def preset_dirs():
    return [config_home() / 'presets', PRESET_DIR]


def preset_names():
    names = set()
    for directory in preset_dirs():
        if directory.is_dir():
            names.update(p.stem for p in directory.glob('*.yaml'))
    return sorted(names)


_preset_cache = {}


def load_preset(name):
    """A preset's data: {'name', 'description', 'style'}. User presets shadow bundled ones."""
    for directory in preset_dirs():
        path = directory / f'{name}.yaml'
        if path.is_file():
            mtime = path.stat().st_mtime
            cached = _preset_cache.get(path)
            if cached and cached[0] == mtime:
                return cached[1]
            try:
                data = yaml.safe_load(path.read_text()) or {}
            except yaml.YAMLError as exc:
                raise ConfigError(f'preset {name}: {exc}') from exc
            except (OSError, UnicodeDecodeError) as exc:   # unreadable: a ConfigError, so callers fall back
                raise ConfigError(f'preset {name}: {path}: {getattr(exc, "strerror", None) or exc}') from exc
            except (ValueError, RecursionError) as exc:    # a date such as 2026-13-45
                raise ConfigError(f'preset {name}: {exc}') from exc
            if not isinstance(data, dict) or not isinstance(data.get('style', {}), dict):
                raise ConfigError(f'preset {name}: expected a mapping with a style mapping')
            check_style(data.get('style') or {}, f'preset {name}: style')
            preset = {'name': name, 'description': data.get('description', ''), 'style': data.get('style') or {}}
            _preset_cache[path] = (mtime, preset)
            return preset
    raise ConfigError(f'unknown preset {name!r} (have: {", ".join(preset_names())})')
