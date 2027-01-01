"""Rules: match notifications and change how they look, how long they stay, or what they say.

A rule is a partial config plus a `match`:

    - name: songs                      # optional, shown in the log
      match: { app: [musicman, MPD], summary: '/^★/' }
      timeout: 12s                     # any config key: timeout, style, image, icon, hide, preset, ...
      summary: '{summary} (on {app})'  # rewrites: summary, body, app (templates), urgency, stack-tag

Match values are exact strings, /regex/ (with optional i flag), or a list of either (any of them).
Named regex groups can be used in templates. Rules apply in order, each seeing what the earlier ones
rewrote; a timeout set by a rule wins over the one the sender asked for.
"""

import math
import re
from dataclasses import dataclass, field

from notifyd.config import (
    AUTO,
    HIDE_PARTS,
    TOP_LEVEL,
    ConfigError,
    deep_merge,
    drop_empty_sections,
    lay_over,
    normalize,
    parse_position,
    parse_wrap,
)
from notifyd.model import CLICK_HIDE_HINT, HIDE_PARTS_HINT, POSITION_HINT, SIZE_HINTS, URGENCY_NAMES, WRAP_HINT

MAX_COLORS = 16      # of a sender's gradient
MAX_SIZE = 10_000   # px: the largest size a sender can ask for

MATCH_FIELDS = {
    'app': lambda n: n.app,
    'summary': lambda n: n.summary,
    'body': lambda n: n.body,
    'icon': lambda n: n.app_icon,
    'category': lambda n: n.category,
    'desktop-entry': lambda n: n.desktop_entry,
    'stack-tag': lambda n: n.stack_tag,
    'urgency': lambda n: n.urgency_name,
    'mode': lambda n: n.mode,
    # who sent it (the D-Bus client's process and its parent; empty when unknown)
    'process': lambda n: n.sender.get('process', ''),
    'parent': lambda n: n.sender.get('parent', ''),
    # the focused window on the stack's monitor was fullscreen when it arrived
    'fullscreen': lambda n: 'true' if n.fullscreen else 'false',
}
# dunst's per-notification color hints, as style keys (rules still override them)
COLOR_HINTS = {'fgcolor': ('foreground',), 'bgcolor': ('background',), 'frcolor': ('border-color',),
               'hlcolor': ('progress', 'color')}
# fgcolor colors all the text, as in dunst, so it also replaces the colors presets give the parts and the
# urgencies; the header's app name and time stay quieter than the text by opacity
FG_PARTS = {'title': {}, 'title-end': {}, 'body': {}, 'count': {}, 'image-caption': {},
            'appname': {'opacity': 0.75}, 'time': {'opacity': 0.75}}
REWRITE_KEYS = {'summary', 'body', 'app', 'urgency', 'stack-tag', 'group'}
SETTING_KEYS = TOP_LEVEL - {'rules', 'log', 'max-visible', 'center', 'lock',
                            'indicate-waiting', 'schedule', 'snooze-default'}


class _Fields(dict):
    def __missing__(self, key):
        return '{' + key + '}'


def _value_matcher(expected, where):
    """A function str -> captures dict (match) or None."""
    if isinstance(expected, list):
        matchers = [_value_matcher(item, where) for item in expected]

        def any_of(actual):
            for matcher in matchers:
                found = matcher(actual)
                if found is not None:
                    return found
            return None
        return any_of
    if isinstance(expected, bool):
        expected = 'true' if expected else 'false'
    expected = str(expected)
    regex = re.fullmatch(r'/(.*)/([i]*)', expected, re.S)
    if regex:
        try:
            pattern = re.compile(regex.group(1), re.I if 'i' in regex.group(2) else 0)
        except re.error as exc:
            raise ConfigError(f'{where}: bad regex {expected}: {exc}') from exc

        def search(actual):
            found = pattern.search(actual)
            return {k: v for k, v in found.groupdict().items() if v is not None} if found else None
        return search
    return lambda actual: {} if actual == expected else None


def _normalize_actual(value):
    if isinstance(value, bool):
        return 'true' if value else 'false'
    return '' if value is None else str(value)


@dataclass
class Rule:
    name: str
    matchers: list = field(default_factory=list)    # [(getter, matcher)]
    modify: dict = field(default_factory=dict)
    rewrite: dict = field(default_factory=dict)
    modes: tuple = ()                               # literal names in match.mode, for the center's picker
    enabled: bool = True                            # `enabled: false` starts it off (ctl rule NAME on)

    def match(self, n):
        """Captured groups when the rule matches N, else None."""
        captures = {}
        for getter, matcher in self.matchers:
            actual = getter(n)
            found = matcher(actual if actual is n else _normalize_actual(actual))
            if found is None:
                return None
            captures.update(found)
        return captures


def _matchers(match, where):
    """[(getter, matcher)] of the fields in MATCH, a rule's `match` or its `not`."""
    matchers = []
    for key, expected in match.items():
        if key == 'hint':
            if not isinstance(expected, dict):
                raise ConfigError(f'{where}.hint: expected a mapping of hint names to values')
            for hint, value in expected.items():
                matchers.append(((lambda h: lambda n: n.hints.get(h))(hint),
                                 _value_matcher(value, f'{where}.hint.{hint}')))
        elif key == 'not' and not where.endswith('.not'):
            if not isinstance(expected, dict) or not expected or expected == {'hint': {}}:
                raise ConfigError(f'{where}.not: expected a mapping of fields to values, such as {{app: discord}}')
            matchers.append((lambda n: n, _none_of(_matchers(expected, f'{where}.not'))))
        elif key in MATCH_FIELDS:
            matchers.append((MATCH_FIELDS[key], _value_matcher(expected, f'{where}.{key}')))
        else:
            known = sorted([*MATCH_FIELDS, 'hint', *([] if where.endswith('.not') else ['not'])])
            raise ConfigError(f'{where}: unknown field {key!r} (known: {", ".join(known)})')
    return matchers


def _none_of(matchers):
    """A function notification -> captures (none) unless all of MATCHERS match it: then None."""
    def differs(n):
        same = all(matcher(_normalize_actual(getter(n))) is not None for getter, matcher in matchers)
        return None if same else {}
    return differs


def _mode_names(match):
    """The modes MATCH names, but for regexes."""
    mode = match.get('mode')
    names = mode if isinstance(mode, list) else [mode] if mode is not None else []
    return [str(m) for m in names if not re.fullmatch(r'/.*/i*', str(m), re.S)]


def compile_rule(raw, index, first=0):
    where = f'rules[{index}]'
    if not isinstance(raw, dict):
        raise ConfigError(f'{where}: expected a mapping')
    raw = drop_empty_sections(dict(raw))
    name = str(raw.pop('name', '') or '')
    enabled = raw.pop('enabled', True)
    if not isinstance(enabled, bool):
        raise ConfigError(f'{where}: enabled: expected true or false')
    match = raw.pop('match', None) or {}
    if not isinstance(match, dict):
        raise ConfigError(f'{where}: match: expected a mapping')
    matchers = _matchers(match, f'{where}: match')
    # text rewrites the field; `body` as a mapping ({max-lines: 2}) is the body setting, not a rewrite
    rewrite = {k: raw.pop(k) for k in list(raw) if k in REWRITE_KEYS and not isinstance(raw[k], dict)}
    if 'urgency' in rewrite and rewrite['urgency'] not in URGENCY_NAMES:
        raise ConfigError(f'{where}: urgency: expected one of {", ".join(URGENCY_NAMES)}')
    for key, template in rewrite.items():
        if key == 'urgency':
            continue
        if not isinstance(template, (str, int, float)) or isinstance(template, bool):
            raise ConfigError(f'{where}: {key}: expected a template such as "{{summary}} (x)"')
        try:
            str(template).format_map(_Fields())
        except (ValueError, IndexError, AttributeError, KeyError, TypeError) as exc:
            raise ConfigError(f'{where}: {key}: bad template {template!r}: {exc} '
                              '(write {{ and }} for literal braces)') from exc
    if isinstance(raw.get('history'), dict):
        global_only = [k for k in raw['history'] if k != 'keep']
        if global_only:
            raise ConfigError(f'{where}: history.{global_only[0]}: set it at the top of the config; a rule '
                              'can only set history.keep')
    unknown = [k for k in raw if k not in SETTING_KEYS]
    if unknown:
        raise ConfigError(f'{where}: unknown key(s) {", ".join(map(repr, unknown))}')
    warnings = normalize(raw, where)
    if not name:
        apps = match.get('app')
        name = (apps if isinstance(apps, str) else ','.join(map(str, apps))) if apps else f'rule{first + index + 1}'
    modes = (*_mode_names(match), *_mode_names(match.get('not') or {}))
    return Rule(name=name, matchers=matchers, modify=raw, rewrite=rewrite, modes=modes, enabled=enabled), warnings


def known_modes(rules, current='normal'):
    """'normal', then every mode a rule matches on by name, then CURRENT: each once, in that order."""
    names = ['normal', *(m for rule in rules for m in rule.modes), current]
    return list(dict.fromkeys(names))


def compile_rules(raw_rules, first=0):
    """The Rules of a config's list, and warnings. FIRST: how many come before them, in the files it includes."""
    rules, warnings = [], []
    for index, raw in enumerate(raw_rules):
        if isinstance(raw, Rule):
            rules.append(raw)
            continue
        rule, rule_warnings = compile_rule(raw, index, first)
        rules.append(rule)
        warnings += rule_warnings
    return rules, warnings


def _apply_rewrite(n, rewrite, captures):
    fields = _Fields({'app': n.app, 'summary': n.summary, 'body': n.body, 'category': n.category,
                      'urgency': n.urgency_name, **captures})       # a named group wins over the field
    for key, template in rewrite.items():
        if key == 'urgency':
            n.hints['urgency'] = URGENCY_NAMES.index(template)
        elif key == 'group':
            n.group = str(template).format_map(fields).strip()
        elif key == 'stack-tag':
            n.hints['x-dunst-stack-tag'] = str(template).format_map(fields)
        else:
            setattr(n, key, str(template).format_map(fields))


_HEX = re.compile(r'#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})')
_RGB = re.compile(r'rgba?\(\s*\d{1,3}%?\s*,\s*\d{1,3}%?\s*,\s*\d{1,3}%?\s*(,\s*(0|1|0?\.\d+|\d{1,3}%)\s*)?\)')
_NAME = re.compile(r'[a-zA-Z]{3,20}')


def css_color(value):
    """VALUE as a CSS color GTK 3 reads, or None when it is not one: #rgb, #rrggbb, rgb()/rgba(), a color
    name; #rgba and #rrggbbaa (dunst's form, which GTK 3's CSS lacks) become rgba(). Only these get from a
    sender's hint into the stylesheet, so a hint cannot add rules of its own."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    found = _HEX.fullmatch(value)
    if found:
        digits = found.group(1)
        if len(digits) in (3, 6):
            return value
        if len(digits) == 4:
            digits = ''.join(c * 2 for c in digits)
        r, g, b, a = (int(digits[i:i + 2], 16) for i in range(0, 8, 2))
        return f'rgba({r}, {g}, {b}, {round(a / 255, 3)})'
    if _RGB.fullmatch(value) or _NAME.fullmatch(value):
        return value
    return None


def hint_style(hints, rules_set_foreground=False):
    """The style dunst's color hints in HINTS ask for. fgcolor is left out when RULES_SET_FOREGROUND (a matching
    rule's foreground wins over it, parts and all)."""
    style = {}
    for hint, path in COLOR_HINTS.items():
        value, colors = hints.get(hint), []
        if hint == 'hlcolor' and isinstance(value, (list, tuple)):    # dunst: a gradient over them
            colors = [color for color in map(css_color, value[:MAX_COLORS]) if color]
            value = colors[0] if colors else None
        value = css_color(value)
        if value is None or (hint == 'fgcolor' and rules_set_foreground):
            continue
        if len(path) == 1:
            style[path[0]] = value
        else:
            style.setdefault(path[0], {})[path[1]] = value
        if hint == 'hlcolor':
            style['progress']['colors'] = colors or [value]     # it recolors a gradient too (fill and motion stay)
            if len(colors) > 1:
                style['progress']['fill'] = 'gradient'
        if hint == 'fgcolor':
            for part, extra in FG_PARTS.items():
                style[part] = {'color': value, **extra}
            for urgency in URGENCY_NAMES:
                style[urgency] = {'foreground': value}
    return style


def hint_settings(hints):
    """The settings notifyd's own hints in HINTS ask for (sizes, position, left-out parts, click to hide); a
    value that makes no sense counts as not sent."""
    out = {}
    for hint, key in SIZE_HINTS.items():
        value = hints.get(hint)
        if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= MAX_SIZE:
            out[key] = value
    if hints.get(POSITION_HINT):
        try:
            out['position'] = parse_position(hints[POSITION_HINT])
        except ConfigError:
            pass
    if isinstance(hints.get(HIDE_PARTS_HINT), str):
        out['hide'] = [part for part in re.split(r'[,\s]+', hints[HIDE_PARTS_HINT]) if part in HIDE_PARTS]
    if hints.get(CLICK_HIDE_HINT) is True:
        out['click'] = {'left': 'hide'}
    if isinstance(hints.get(WRAP_HINT), (str, int)) and not isinstance(hints.get(WRAP_HINT), bool):
        try:
            out['image'] = {'wrap': parse_wrap(hints[WRAP_HINT])}
        except ConfigError:
            pass
    return out


def drop_actions(n, where='actions.drop'):
    """Leave out N's actions whose key or label its settings' actions.drop names (text or /regex/).
    Returns the dropped (key, label) pairs."""
    drop = (n.settings.get('actions') or {}).get('drop') or []
    if not drop or not n.actions:
        return []
    matcher = _value_matcher(drop, where)
    dropped = [(key, label) for key, label in n.actions
               if matcher(key) is not None or matcher(label or '') is not None]
    n.actions = [pair for pair in n.actions if pair not in dropped]
    return dropped


FILTER_KEYS = ('summary', 'body', 'icon', 'urgency', 'progress', 'hints', 'skip')
URGENCY_VALUES = {'low': 0, 'normal': 1, 'critical': 2}


def _clean(value):
    """JSON's VALUE with only text that D-Bus and GTK take: no lone surrogates, no NUL."""
    if isinstance(value, str):
        return value.encode('utf-8', 'replace').decode().replace('\0', '')
    if isinstance(value, dict):
        return {_clean(key): _clean(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_clean(item) for item in value]
    return value


def apply_filter(n, result):
    """Merge a filter command's JSON object RESULT into N (its rules are not matched again). Returns
    what was left out and why."""
    result = _clean(result)
    problems = [f'{key}: not a field it can set ({", ".join(FILTER_KEYS)})' for key in result
                if key not in FILTER_KEYS]
    for key in ('summary', 'body'):
        if key in result:
            if isinstance(result[key], str):
                setattr(n, key, result[key].strip())
            else:
                problems.append(f'{key}: expected text')
    if 'icon' in result:
        if isinstance(result['icon'], str):
            n.app_icon = result['icon']
        else:
            problems.append('icon: expected an icon name or path')
    if 'urgency' in result:
        value = result['urgency']
        value = URGENCY_VALUES.get(value, value) if isinstance(value, str) else value
        if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 2:
            n.hints['urgency'] = value
        else:
            problems.append('urgency: expected low, normal, critical or 0-2')
    if 'progress' in result:
        value = result['progress']
        if value is None:
            n.hints.pop('value', None)
        elif isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            n.hints['value'] = min(max(int(value), 0), 100)
        else:
            problems.append('progress: expected a number 0-100 or null')   # NaN and Infinity too (JSON allows)
    if 'hints' in result:
        if isinstance(result['hints'], dict):
            n.hints.update(result['hints'])
        else:
            problems.append('hints: expected an object')
    if 'skip' in result:
        if isinstance(result['skip'], bool):
            n.settings['skip'] = result['skip']
        else:
            problems.append('skip: expected true or false')
    return problems


def resolve(config, n, extra=None, enabled=None, rewrite=True):
    """Apply CONFIG's rules to notification N in place: its settings, matched rule names and timeout.
    EXTRA (a settings mapping) goes on top of everything, for previews. ENABLED(rule) says whether a rule
    counts (default: its `enabled`; the daemon's also follows `ctl rule NAME on|off`). Without REWRITE the rules
    leave N's text alone (one from the history: they rewrote it when it came)."""
    ruled = {}            # the matching rules' settings, merged: they go on top of the hints'
    rule_timeout = None
    n.rules = []
    for rule in config.rules:
        if not (enabled(rule) if enabled else rule.enabled):
            continue
        captures = rule.match(n)
        if captures is None:
            continue
        ruled = lay_over(ruled, rule.modify)
        if rewrite:
            _apply_rewrite(n, rule.rewrite, captures)
        n.rules.append(rule.name)
        if 'timeout' in rule.modify:
            rule_timeout = rule.modify['timeout']
    n.ruled = (ruled, rule_timeout, extra)
    return settle(config, n)


# timeout: auto, in ms
READ_BASE, READ_PER_CHARACTER, READ_LEAST, READ_MOST = 3000, 60, 4000, 30_000


def reading_time(n):
    """How long N should stay for its title and body to be read, in ms."""
    from notifyd.markup import plain_text
    body = n.body if n.settings.get('markup') == 'plain' else plain_text(n.body)
    return min(max(READ_BASE + READ_PER_CHARACTER * len(f'{n.summary}{body}'), READ_LEAST), READ_MOST)


def settle(config, n):
    """N's settings and timeout from CONFIG, its hints and what its rules said (n.ruled): resolve()'s second
    half, and again once a filter changed the hints."""
    ruled, rule_timeout, extra = n.ruled
    settings = config.base()
    hinted = hint_style(n.hints, rules_set_foreground='foreground' in (ruled.get('style') or {}))
    if hinted:
        settings = deep_merge(settings, {'style': hinted})
    asked = hint_settings(n.hints)
    if asked:
        asked['hide'] = [*(settings.get('hide') or []), *asked.get('hide', [])]
        settings = lay_over(settings, asked)
    settings = lay_over(settings, ruled)
    if extra:
        settings = lay_over(settings, extra)
        if 'timeout' in extra:
            rule_timeout = extra['timeout']
    n.settings = settings
    if rule_timeout is not None:
        n.timeout = rule_timeout
    elif n.requested_timeout >= 0:
        n.timeout = n.requested_timeout
    elif n.urgency == 2:
        n.timeout = settings['timeout-critical']
    else:
        n.timeout = settings['timeout']
    if n.timeout == AUTO:
        n.timeout = reading_time(n)
    return n
