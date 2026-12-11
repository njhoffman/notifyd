"""notifyd's command line.

    notifyd daemon [-c CONFIG] [--renderer gtk|none] [--replace] [--log-format pretty|json] [--color ...]
    notifyd send SUMMARY [BODY] [notify-send flags]
    notifyd ctl status | list [--hidden] | history [-n N] [--app X] [--grep TEXT] [--since DUR] [--json|--pick]
              | stats [--since DUR] | pop [ID] | forget ID|--all|--undo | center [toggle|show|hide]
              | close [ID] [--app X ...] | action [ID [KEY]] [--pick|--menu CMD] | reply ID TEXT | close-all
              | pause|toggle [--for DUR] | resume | mode [NAME] [--for DUR]
              | rule [NAME [on|off|toggle]] [--names] | inhibit [--reason TEXT] -- COMMAND ...
              | snooze ID [DURATION] | unsnooze [ID] | hide ID|--app NAME [--for DUR] | unhide [ID|--app NAME]
              | bar [--follow] [--format FMT] [--idle TEXT] [--offline TEXT] | reload | preset NAME
              | preview [PRESET] | watch [--json]
    notifyd presets [--pick | --names]
    notifyd icons [PATTERN] [--context NAME | --contexts] [--theme NAME] [--names | --pick] [--preview [--size PX]]
    notifyd import deadd [--yml PATH] [--css PATH] | dunst [--rc PATH]  [-o OUT] [--force]
    notifyd check [-c CONFIG]
    notifyd rules [-c CONFIG] [--id ID] [--app A] [--summary S] [--body B] [--urgency U] [--hint NAME=VALUE]
    notifyd completion zsh|bash|fish
    notifyd help [COMMAND...] | version
"""

import argparse
import json
import os
import re
import shlex
import shutil
import string
import subprocess
import sys
import time
from pathlib import Path

from notifyd import __version__
from notifyd.argtypes import COUNT, EXISTING_ID


def gio():
    from gi.repository import Gio, GLib
    return Gio, GLib


# -- ctl -----------------------------------------------------------------------

# fields `ctl close` matches on (any of the rules' match fields)
CLOSE_FIELDS = ('app', 'summary', 'body', 'category', 'urgency', 'stack-tag', 'desktop-entry')


def usage_error(message):
    """A wrong command line: MESSAGE on stderr and exit 2, as the man page says (1 is for a failure)."""
    print(message, file=sys.stderr)
    raise SystemExit(2)


def duration_seconds(value, where, most=30):
    """Whole seconds of a DURATION (30m, 1h, 90s, 500ms rounds up) of at most MOST days, or None when not given."""
    if value is None:
        return None
    from notifyd.config import ConfigError, parse_duration
    if str(value).strip() == 'never':
        option = where.split()[-1]
        usage_error(f'notifyd ctl {where}: give how long (30m, 1h); for no end, leave {option} out')
    if str(value).strip().replace('.', '', 1).isdigit():
        usage_error(f'notifyd ctl {where}: give a unit, e.g. {value}m or {value}s')
    try:
        ms = parse_duration(value, where, most * 86400_000)
    except ConfigError as exc:
        usage_error(f'notifyd ctl {exc}')
    if ms <= 0:
        usage_error(f'notifyd ctl {where}: expected a duration above 0, got {value!r}')
    return -(-ms // 1000)


def session_bus():
    """The session bus, or exit with a message (not a traceback) when it cannot be reached."""
    Gio, GLib = gio()
    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as exc:
        raise SystemExit(f'notifyd ctl: no session bus ({exc.message})') from exc


def control_call(method, params=None, reply='(s)'):
    Gio, GLib = gio()
    from notifyd.server import CONTROL_IFACE, CONTROL_NAME, OBJECT_PATH, owner_description
    connection = session_bus()
    try:
        result = connection.call_sync(CONTROL_NAME, OBJECT_PATH, CONTROL_IFACE, method, params,
                                      GLib.VariantType(reply), Gio.DBusCallFlags.NONE, 5000, None)
    except GLib.Error as exc:
        if 'ServiceUnknown' in (exc.message or '') or 'was not provided' in (exc.message or ''):
            owner = owner_description(connection, 'org.freedesktop.Notifications')
            raise SystemExit(f'notifyd is not running (notifications go to {owner or "no daemon"})') from exc
        if exc.matches(Gio.dbus_error_quark(), Gio.DBusError.UNKNOWN_METHOD):
            raise SystemExit(f'notifyd ctl: the running daemon has no {method}: it is older than this notifyd '
                             f'({__version__}); restart it') from exc
        raise SystemExit(f'notifyd ctl: {exc.message}') from exc
    return result.unpack()[0]


def older_daemon(status):
    """A line when the daemon with STATUS runs another version than the one installed, else ''."""
    version = status.get('version')
    if version == __version__:
        return ''
    return f'notifyd: the running daemon is {version}, installed is {__version__}: restart it to update'


def ctl(args):
    _Gio, GLib = gio()
    from notifyd.log import format_pretty, one_line, use_color
    command = args.command
    if command == 'status':
        status = json.loads(control_call('Status'))
        width = max(map(len, status))
        for key, value in status.items():
            print(f'{key:<{width}}  {value}')
        note = older_daemon(status)
        if note:
            print(note, file=sys.stderr)
    elif command == 'history' and args.apps:
        print('\n'.join(app_names(json.loads(control_call('History', GLib.Variant('(u)', (0,)))),
                                   json.loads(control_call('List')))))
    elif command == 'history':
        narrowed = args.app is not None or args.grep is not None or args.since is not None
        entries = json.loads(control_call('History', GLib.Variant('(u)', (0 if narrowed else args.n,))))
        if narrowed:
            entries = history_matching(entries, args.app, args.grep, args.since)
            entries = entries[-args.n:] if args.n else entries
        if args.pick:
            return pick_history(entries)
        if args.json:
            print(json.dumps(entries, ensure_ascii=False, indent=2))
        elif args.ids:
            for entry in reversed(entries):
                print(f'{entry["id"]}\t{one_line(entry["app"], 60)}: {one_line(entry["summary"], 60)}')
        else:
            color = use_color('auto', sys.stdout)
            for entry in entries:
                print(format_pretty({'event': entry.get('closed') or 'closed', 'time': entry['received'],
                                     'n': entry}, color))
    elif command == 'stats':
        entries = json.loads(control_call('History', GLib.Variant('(u)', (0,))))
        stats = history_stats(history_matching(entries, since=args.since, command='stats'))
        if args.json:
            print(json.dumps(stats, ensure_ascii=False, indent=2))
        else:
            print_stats(stats)
    elif command == 'close':
        criteria = {field: value for field, value in ((f, getattr(args, f.replace('-', '_'), None))
                                                      for f in CLOSE_FIELDS) if value is not None}
        if args.id is None and not criteria:
            usage_error('notifyd ctl close: give an ID or fields to match (--app, --summary, ...)')
        if args.id is not None and criteria:
            usage_error('notifyd ctl close: give an ID or fields to match, not both')
        if criteria:
            print(control_call('CloseMatching', GLib.Variant('(s)', (json.dumps(criteria),)), '(u)'))
        elif not control_call('Close', GLib.Variant('(u)', (args.id,)), '(b)'):
            raise SystemExit(f'no notification {args.id}')
    elif command == 'list':
        entries = json.loads(control_call('List'))
        if args.hidden:
            entries = [entry for entry in entries if entry['state'] == 'hidden']
        if args.json:
            print(json.dumps(entries, ensure_ascii=False, indent=2))
        elif args.ids:
            for entry in entries:
                print(f'{entry["id"]}\t{one_line(entry["app"], 60)}: {one_line(entry["summary"], 60)}')
        else:
            color = use_color('auto', sys.stdout)
            for entry in entries:
                print(format_pretty({'event': entry['state'], 'time': entry['received'], 'n': entry}, color))
    elif command == 'center':
        visible = control_call('Center', GLib.Variant('(s)', (args.what,)), '(b)')
        print('shown' if visible else 'hidden')
    elif command == 'forget':
        if args.undo:
            if args.all or args.id is not None:
                usage_error('notifyd ctl forget --undo: no ID or --all with it')
            print(f'{control_call("Unforget", reply="(u)")} back')
            return 0
        if args.id is None and not args.all:
            usage_error('notifyd ctl forget: give an ID, --all or --undo')
        removed = control_call('Forget', GLib.Variant('(u)', (0 if args.all else args.id,)), '(u)')
        if not removed and not args.all:          # as pop, close and action do for an unknown id
            raise SystemExit(f'no notification {args.id} in history')
        print(f'forgot {removed}')
    elif command == 'pop':
        nid = control_call('Pop', GLib.Variant('(u)', (args.id or 0,)), '(u)')
        if not nid:
            raise SystemExit('nothing in history' if not args.id else f'no notification {args.id} in history')
        print(nid)
    elif command == 'mode' and args.names:
        if args.name or args.for_:
            usage_error('notifyd ctl mode --names: no NAME or --for with it')
        print('\n'.join(json.loads(control_call('Status')).get('modes') or ()))
    elif command == 'mode':
        seconds = duration_seconds(args.for_, 'mode --for')
        if seconds and not args.name:
            usage_error('notifyd ctl mode --for: give the mode to switch to')
        if seconds:
            print(control_call('SetModeFor', GLib.Variant('(su)', (args.name, seconds))))
        else:
            print(control_call('SetMode', GLib.Variant('(s)', (args.name or '',))))
    elif command == 'inhibit':
        return inhibit(args)
    elif command == 'snooze':
        from notifyd.config import ConfigError, parse_duration
        try:
            ms = parse_duration(args.duration, 'snooze') if args.duration else 0
        except ConfigError as exc:
            usage_error(f'notifyd ctl {exc}')
        if args.duration and not 1000 <= ms <= 30 * 86400_000:
            usage_error('notifyd ctl snooze: from 1s to 30 days')
        if not control_call('Snooze', GLib.Variant('(uu)', (args.id, ms // 1000)), '(b)'):
            raise SystemExit(f'no notification {args.id} open')
    elif command == 'unsnooze':
        count = control_call('Unsnooze', GLib.Variant('(u)', (args.id or 0,)), '(u)')
        if not count and args.id:
            raise SystemExit(f'notification {args.id} is not snoozed')
        print(count)
    elif command in ('hide', 'unhide'):
        if args.id is not None and args.app is not None:
            usage_error(f'notifyd ctl {command}: give an ID or --app, not both')
        if args.app is not None and not args.app.strip():
            usage_error(f'notifyd ctl {command} --app: an app name is needed')
        if command == 'hide' and args.id is None and args.app is None:
            usage_error('notifyd ctl hide: give an ID or --app NAME')
        seconds = duration_seconds(args.for_, 'hide --for') if command == 'hide' else None
        if seconds:
            count = control_call('HideFor', GLib.Variant('(usu)', (args.id or 0, args.app or '', seconds)), '(i)')
        else:
            count = control_call(command.capitalize(), GLib.Variant('(us)', (args.id or 0, args.app or '')), '(i)')
        if count < 0:
            raise SystemExit(f'no notification {args.id} open' if command == 'hide'
                             else f'notification {args.id} is not hidden' if args.id else f'{args.app} is not hidden')
        print(count)
    elif command == 'rule':
        rules = json.loads(control_call('Rules'))
        if args.names:
            for entry in rules:
                print(entry['name'])
        elif args.name is None:
            if not rules:
                print('no rules')
            for entry in rules:
                changed = '' if entry['on'] == entry['default'] else '  (set with ctl rule)'
                print(f'{"on " if entry["on"] else "off"}  {entry["name"]}{changed}')
        elif args.state is None:
            entry = next((e for e in rules if e['name'] == args.name), None)
            if entry is None:
                raise SystemExit(f'no rule {args.name!r} (notifyd ctl rule lists them)')
            print('on' if entry['on'] else 'off')
        else:
            state = control_call('SetRule', GLib.Variant('(ss)', (args.name, args.state)))
            if not state:
                raise SystemExit(f'no rule {args.name!r} (notifyd ctl rule lists them)')
            print(f'{args.name} {state}')
    elif command == 'action':
        if args.pick or args.menu:
            if args.key:
                usage_error('notifyd ctl action --pick/--menu: choose the action in the picker, not as KEY')
            return pick_action(json.loads(control_call('List')), args.id, args.menu)
        if args.id is None:                       # the newest on screen with a default (or single) action
            if not control_call('InvokeDefault', None, '(u)'):
                raise SystemExit('no notification on screen with a default action')
        elif not control_call('Invoke', GLib.Variant('(us)', (args.id, args.key or '')), '(b)'):
            raise SystemExit(f'no notification {args.id} with that action')
    elif command == 'reply':
        if not control_call('Reply', GLib.Variant('(us)', (args.id, args.text)), '(b)'):
            raise SystemExit(f'no notification {args.id} that takes a reply')
    elif command == 'close-all':
        print(control_call('CloseAll', None, '(u)'))
    elif command in ('pause', 'resume', 'toggle'):
        on = command == 'pause'
        if command == 'toggle':
            on = not json.loads(control_call('Status'))['paused']
        seconds = duration_seconds(getattr(args, 'for_', None), f'{command} --for')
        if on and seconds:
            paused = control_call('PauseFor', GLib.Variant('(u)', (seconds,)), '(b)')
        else:
            paused = control_call('Pause', GLib.Variant('(b)', (on,)), '(b)')
        print('paused' if paused else 'resumed')
    elif command == 'reload':
        result = control_call('Reload')
        print(result)
        return 1 if result.startswith('error') else 0
    elif command == 'preset':
        result = control_call('SetPreset', GLib.Variant('(s)', (args.name,)))
        print(result)
        return 1 if result.startswith('error') else 0
    elif command == 'preview':
        control_call('Preview', GLib.Variant('(s)', (args.preset or '',)), '(u)')
    elif command == 'watch':
        return watch(args.json)
    elif command == 'bar':
        return bar(args)
    return 0


def app_names(history, open_entries):
    """The app names of the open notifications and the history, the most frequent first (for completion)."""
    counts = {}
    for entry in (*open_entries, *history):
        app = one_line_app(entry.get('app'))
        if app:
            counts[app] = counts.get(app, 0) + 1
    return sorted(counts, key=lambda app: (-counts[app], app))


def one_line_app(app):
    """An app name fit for a completion list: on one line, without tabs, else ''."""
    return ' '.join(str(app).split()) if isinstance(app, str) else ''


def history_matching(entries, app=None, grep=None, since=None, command='history'):
    """The ENTRIES from APP (its name, or /regex/) whose title or body holds GREP (any case, or /regex/) and that
    came at most SINCE (a duration) ago."""
    from notifyd.config import ConfigError
    from notifyd.markup import plain_text
    from notifyd.rules import _value_matcher
    seconds = duration_seconds(since, f'{command} --since', most=3650)
    start = time.time() - seconds if seconds else 0
    try:
        app_matches = _value_matcher(app, 'history --app') if app is not None else None
        regex = grep is not None and re.fullmatch(r'/.*/i?', grep, re.S)
        text_matches = _value_matcher(grep, 'history --grep') if regex else None
    except ConfigError as exc:
        usage_error(f'notifyd ctl {exc}')
    found = []
    for entry in entries:
        text = plain_text(entry.get('summary') or '') + '\n' + plain_text(entry.get('body') or '')
        if app_matches and app_matches(entry.get('app', '')) is None:
            continue
        if text_matches and text_matches(text) is None:
            continue
        if grep is not None and not text_matches and grep.casefold() not in text.casefold():
            continue
        if (entry.get('received') or 0) >= start:
            found.append(entry)
    return found


STAT_COLUMNS = ('expired', 'dismissed', 'closed', 'suppressed')


def history_stats(entries):
    """How the ENTRIES of the history ended, per app and per rule: {'apps': {name: {'total': N, 'expired': N,
    ...}}, 'rules': {...}}, the most frequent first."""
    stats = {'apps': {}, 'rules': {}}
    for entry in entries:
        ended = entry.get('closed') or 'closed'
        for kind, names in (('apps', [entry.get('app') or '']), ('rules', dict.fromkeys(entry.get('rules') or ()))):
            for name in names:
                counts = stats[kind].setdefault(name, {'total': 0, **dict.fromkeys(STAT_COLUMNS, 0)})
                counts['total'] += 1
                counts[ended] = counts.get(ended, 0) + 1
    return {kind: dict(sorted(found.items(), key=lambda item: (-item[1]['total'], item[0].casefold())))
            for kind, found in stats.items()}


def print_stats(stats):
    from notifyd.log import printable
    everything = [counts for found in stats.values() for counts in found.values()]
    others = sorted({key for counts in everything for key in counts} - {'total', *STAT_COLUMNS})
    columns = ('total', *STAT_COLUMNS, *others)       # others: flood, crash, ...: only when there were some
    names = {name: printable(name) or '(no name)' for found in stats.values() for name in found}
    width = max((len(name) for name in names.values()), default=0)
    for kind, title in (('apps', 'app'), ('rules', 'rule')):
        if not stats[kind]:
            continue
        if kind == 'rules':
            print()
        print(f'{title:<{width}}  ' + '  '.join(f'{column:>{max(len(column), 5)}}' for column in columns))
        for name, counts in stats[kind].items():
            print(f'{names[name]:<{width}}  '
                  + '  '.join(f'{counts.get(column) or "-":>{max(len(column), 5)}}' for column in columns))


def pick_history(entries):
    """fzf over the history, newest first; enter shows the chosen one again."""
    from notifyd.log import one_line
    if not shutil.which('fzf'):
        raise SystemExit('notifyd ctl history --pick needs fzf')
    lines = []
    for entry in reversed(entries):
        stamp = time.strftime('%H:%M', time.localtime(entry.get('received', 0)))
        text = one_line(entry.get('summary', '') + (' | ' + entry['body'] if entry.get('body') else ''), 90)
        lines.append(f'{entry["id"]}\t{stamp}  {one_line(entry.get("app", ""), 14):<14}  {text}')
    result = subprocess.run(['fzf', '--delimiter', '\t', '--with-nth', '2', '--prompt', 'history> ',
                             '--header', 'enter shows it again'], input='\n'.join(lines), text=True,
                            stdout=subprocess.PIPE, check=False)
    if result.returncode != 0 or not result.stdout.strip():
        return result.returncode
    return ctl(argparse.Namespace(command='pop', id=int(result.stdout.split('\t', 1)[0])))


def inhibit(args):
    """Run COMMAND and hold notifications back (as a pause) until it exits; its exit status. When the
    daemon restarts meanwhile, register again with the new one."""
    import signal
    Gio, GLib = gio()
    from notifyd.server import CONTROL_IFACE, CONTROL_NAME, OBJECT_PATH
    command = args.run[1:] if args.run[:1] == ['--'] else args.run
    if not command:
        usage_error('notifyd ctl inhibit: give the command to run, after --')
    reason = args.reason or os.path.basename(command[0])
    connection = session_bus()
    held = {'cookie': None}

    def call(method, value, reply):
        return connection.call_sync(CONTROL_NAME, OBJECT_PATH, CONTROL_IFACE, method, value,
                                    GLib.VariantType(reply), Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]

    def register():
        try:
            held['cookie'] = call('Inhibit', GLib.Variant('(s)', (reason,)), '(u)')
        except GLib.Error as exc:
            held['cookie'] = None
            print(f'notifyd ctl inhibit: not holding notifications back ({exc.message}); running anyway',
                  file=sys.stderr)

    def owner_changed(_connection, _sender, _path, _iface, _signal, params):
        _name, _old, new = params.unpack()
        if new:
            register()                       # a new daemon (restart, --replace): hold on with it too
        else:
            held['cookie'] = None
    connection.signal_subscribe('org.freedesktop.DBus', 'org.freedesktop.DBus', 'NameOwnerChanged',
                                '/org/freedesktop/DBus', CONTROL_NAME, Gio.DBusSignalFlags.NONE, owner_changed)
    register()
    try:
        child = subprocess.Popen(command)
    except OSError as exc:
        if held['cookie'] is not None:
            call('Uninhibit', GLib.Variant('(u)', (held['cookie'],)), '(b)')
        raise SystemExit(f'notifyd ctl inhibit: {command[0]}: {exc.strerror}') from exc
    from notifyd.unixsignal import signal_add
    loop = GLib.MainLoop()
    status = {'code': 1}

    def exited(_pid, wait_status):
        status['code'] = os.waitstatus_to_exitcode(wait_status)
        loop.quit()

    def forward(signum):
        child.send_signal(signum)
        return GLib.SOURCE_CONTINUE
    GLib.child_watch_add(GLib.PRIORITY_DEFAULT, child.pid, exited)
    # a terminal's ctrl-c reaches the child itself (same process group): wait for it to end
    signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, lambda: GLib.SOURCE_CONTINUE)
    for signum in (signal.SIGTERM, signal.SIGHUP):
        signal_add(GLib.PRIORITY_DEFAULT, signum, forward, signum)
    loop.run()
    child.returncode = status['code']          # reaped by GLib: Popen must not wait for it again
    if held['cookie'] is not None:
        try:
            call('Uninhibit', GLib.Variant('(u)', (held['cookie'],)), '(b)')
        except GLib.Error:
            pass                             # the daemon went away: nothing is held any more
    code = status['code']
    return 128 - code if code < 0 else code    # killed by a signal: 128 + its number, as shells say


def action_choices(entries, nid=None):
    """(id, key, line) for each action of the open notifications (or NID's), newest first: the lines a
    picker shows."""
    from notifyd.log import one_line
    choices = []
    for entry in entries:
        if nid is not None and entry['id'] != nid:
            continue
        labels = entry.get('action_labels') or {}
        for key in entry.get('actions') or []:
            label = one_line(labels.get(key) or key, 60)
            text = one_line(entry.get('summary', ''), 60)
            choices.append((entry['id'], key, f'{label}  \u2014  {one_line(entry.get("app", ""), 60)}: {text}'))
    return choices


def pick_action(entries, nid=None, menu=None):
    """Choose an action of an open notification (NID's, else any) in fzf, or in MENU, a dmenu-style
    command (`rofi -dmenu`, `dmenu -l 10`) that reads the lines on stdin and prints the chosen one, and
    invoke it."""
    choices = action_choices(entries, nid)
    if not choices:
        raise SystemExit(f'no notification {nid} with actions' if nid is not None
                         else 'no open notification with actions')
    if menu:
        command = shlex.split(menu)
        if not command or not shutil.which(command[0]):
            raise SystemExit(f'notifyd ctl action --menu: {menu!r} not found')
        lines = [f'{n}: {line}' for n, _key, line in choices]
        result = subprocess.run(command, input='\n'.join(lines), text=True, stdout=subprocess.PIPE, check=False)
        picked = result.stdout.strip()
        found = next((choice for choice, line in zip(choices, lines, strict=True) if line == picked), None)
    else:
        if not shutil.which('fzf'):
            raise SystemExit('notifyd ctl action --pick needs fzf (or --menu \'rofi -dmenu\')')
        lines = [f'{index}\t{line}' for index, (_n, _key, line) in enumerate(choices)]
        result = subprocess.run(['fzf', '--delimiter', '\t', '--with-nth', '2', '--prompt', 'action> '],
                                input='\n'.join(lines), text=True, stdout=subprocess.PIPE, check=False)
        picked = result.stdout.strip()
        found = choices[int(picked.split('\t', 1)[0])] if picked else None
    if found is None:
        return result.returncode or 1           # nothing chosen
    return ctl(argparse.Namespace(command='action', id=found[0], key=found[1], pick=False, menu=None))


BAR_EVENTS = {'paused', 'resumed', 'locked', 'unlocked', 'mode', 'queued', 'shown', 'reload', 'expired', 'missed',
              'dismissed', 'closed', 'undefined', 'waiting', 'snoozed', 'hidden', 'unhidden', 'inhibit'}
BAR_FIELDS = ('paused', 'mode', 'held', 'shown', 'missed', 'snoozed', 'inhibit', 'hidden')


def bar_line(status, fmt, idle_text):
    """The status bar text: FMT with {mode} {held} {shown} {paused} {missed} {snoozed} {inhibit} {hidden}
    (the hidden apps, else how many are hidden), or IDLE_TEXT when nothing is special (missed, shown, snoozed
    and hidden ones and inhibitors count only when FMT shows them)."""
    fields = bar_fields(fmt)
    missed = status.get('missed') if 'missed' in fields else 0
    shown = status.get('displayed') if 'shown' in fields else 0
    hidden = ', '.join(status.get('hidden_apps') or ()) or status.get('hidden') or ''
    if (not status.get('paused') and status.get('mode') == 'normal' and not status.get('held_back')
            and not missed and not shown and not (status.get('snoozed') and 'snoozed' in fields)
            and not (status.get('inhibited_by') and 'inhibit' in fields)
            and not (hidden and 'hidden' in fields)):
        return idle_text
    values = dict(mode='' if status.get('mode') == 'normal' else status.get('mode'),
                  held=status.get('held_back') or '', shown=status.get('displayed', 0),
                  paused='dnd' if status.get('paused') else '', missed=status.get('missed') or '',
                  snoozed=status.get('snoozed') or '', inhibit=', '.join(status.get('inhibited_by') or ()),
                  hidden=hidden)
    try:
        text = fmt.format(**values)
    except (ValueError, TypeError):               # a spec such as {held:02d} on an empty field: plain then
        text = re.sub(r'\{(\w+)[^{}]*\}', r'{\1}', fmt).format(**values)
    return ' '.join(text.split())


def bar_fields(fmt):
    """The field names FMT uses ({shown:>2} is shown); ValueError when FMT is not a format string."""
    return {name.split('.')[0].split('[')[0] for _text, name, _spec, _conv in string.Formatter().parse(fmt)
            if name}


def bar(args):
    """One line for a status bar; with --follow a new line whenever it changes (polybar tail = true)."""
    Gio, GLib = gio()
    from notifyd.server import CONTROL_IFACE, CONTROL_NAME, OBJECT_PATH
    try:
        unknown = sorted(bar_fields(args.format) - set(BAR_FIELDS))
    except ValueError as exc:
        print(f'notifyd ctl bar: --format {args.format!r}: {exc}', file=sys.stderr)
        return 2
    if unknown:
        print(f'notifyd ctl bar: --format {args.format!r}: {{{unknown[0]}}} is not one of '
              f'{" ".join("{" + f + "}" for f in BAR_FIELDS)}', file=sys.stderr)
        return 2

    def current():
        try:
            return bar_line(json.loads(control_call('Status')), args.format, args.idle)
        except SystemExit:
            return args.offline
    last = current()
    print(last, flush=True)
    if not args.follow:
        return 0
    connection = session_bus()
    loop = GLib.MainLoop()

    def update(*_args):
        nonlocal last
        line = current()
        if line != last:
            last = line
            try:
                print(line, flush=True)
            except BrokenPipeError:
                loop.quit()

    def on_event(_conn, _sender, _path, _iface, _member, params):
        if json.loads(params.unpack()[0]).get('event') in BAR_EVENTS:
            update()
    connection.signal_subscribe(CONTROL_NAME, CONTROL_IFACE, 'Event', OBJECT_PATH, None,
                                Gio.DBusSignalFlags.NONE, on_event)
    # the daemon starting or stopping
    connection.signal_subscribe('org.freedesktop.DBus', 'org.freedesktop.DBus', 'NameOwnerChanged',
                                '/org/freedesktop/DBus', CONTROL_NAME, Gio.DBusSignalFlags.NONE, update)
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    return 0


def watch(as_json):
    Gio, GLib = gio()
    from notifyd.log import format_pretty, use_color
    from notifyd.server import CONTROL_IFACE, CONTROL_NAME, OBJECT_PATH
    control_call('Status')   # fails clearly when notifyd is not running
    connection = session_bus()
    color = use_color('auto', sys.stdout)

    def on_event(_conn, _sender, _path, _iface, _member, params):
        text = params.unpack()[0]
        try:
            print(text if as_json else format_pretty(json.loads(text), color), flush=True)
        except BrokenPipeError:
            loop.quit()
    connection.signal_subscribe(CONTROL_NAME, CONTROL_IFACE, 'Event', OBJECT_PATH, None,
                                Gio.DBusSignalFlags.NONE, on_event)
    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    return 0


# -- presets ---------------------------------------------------------------------

def presets(args):
    from notifyd.config import ConfigError, load_preset, preset_names

    def description(name):
        try:
            return load_preset(name)['description']
        except ConfigError as exc:               # one broken preset does not take the list with it
            return f'(broken: {" ".join(str(exc).split())})'
    names = preset_names()
    if args.names:
        print('\n'.join(names))
        return 0
    if not args.pick:
        width = max(map(len, names))
        for name in names:
            print(f'{name:<{width}}  {description(name)}')
        return 0
    if not shutil.which('fzf'):
        raise SystemExit('notifyd presets --pick needs fzf')
    me = shlex.quote(os.path.realpath(sys.argv[0])) if sys.argv[0].endswith('notifyd') else 'notifyd'
    lines = '\n'.join(f'{name}\t{description(name)}' for name in names)
    result = subprocess.run(
        ['fzf', '--delimiter', '\t', '--with-nth', '1,2', '--prompt', 'preset> ',
         '--header', 'moving previews the preset; enter makes it current (until the next reload)',
         '--bind', f'focus:execute-silent({me} ctl preview {{1}})',
         '--preview-window', 'hidden'],
        input=lines, text=True, stdout=subprocess.PIPE)
    if result.returncode != 0 or not result.stdout.strip():
        return result.returncode
    name = result.stdout.split('\t', 1)[0].strip()
    return ctl(argparse.Namespace(command='preset', name=name))


# -- icons -------------------------------------------------------------------------

def copy_command():
    """A shell command that copies stdin to the clipboard, or None."""
    for tool, command in (('wl-copy', 'wl-copy'), ('xclip', 'xclip -selection clipboard'),
                          ('xsel', 'xsel --clipboard --input')):
        if shutil.which(tool):
            return command
    return None


def icon_preview(theme, theme_name, name, size):
    """What `icons --preview NAME` prints: where the icon comes from, then the icon itself (chafa), sized
    to fzf's preview pane."""
    from gi.repository import GLib, Gtk
    info = theme.lookup_icon(name, size, Gtk.IconLookupFlags.FORCE_SIZE | Gtk.IconLookupFlags.GENERIC_FALLBACK)
    print(f'{name}  ({theme_name})')
    if info is None:
        print('not in this theme')
        return 1
    print(info.get_filename() or '(built in)')
    sizes = sorted(s for s in theme.get_icon_sizes(name) if s > 0)
    scalable = -1 in theme.get_icon_sizes(name)
    print('sizes: ' + ', '.join(map(str, sizes)) + (' + scalable' if scalable else '') if sizes or scalable else '')
    if not shutil.which('chafa'):
        print('(install chafa to see the icon here)')
        return 0
    cache = Path(GLib.get_user_cache_dir()) / 'notifyd'
    cache.mkdir(parents=True, exist_ok=True)
    target = cache / 'icon-preview.png'
    try:
        info.load_icon().savev(str(target), 'png', [], [])
    except GLib.Error as exc:
        print(f'cannot draw it: {exc.message}')
        return 1
    columns = int(os.environ.get('FZF_PREVIEW_COLUMNS') or 40)
    lines = max(int(os.environ.get('FZF_PREVIEW_LINES') or 20) - 4, 4)
    sys.stdout.flush()
    # on the background the theme is drawn for: most themes' glyphs are dark (breeze), *-dark ones light
    background = '#2b2b2b' if 'dark' in theme_name.lower() else '#e8e8e8'
    subprocess.run(['chafa', '--size', f'{columns}x{lines}', '--bg', background, str(target)], check=False)
    return 0


def icons_command(args):
    import fnmatch

    from notifyd import icons
    if args.theme and not icons.theme_installed(args.theme):
        raise SystemExit(f'notifyd icons: no icon theme {args.theme!r} installed')
    theme, theme_name = icons.icon_theme(args.theme)
    if args.preview:
        return icon_preview(theme, theme_name, args.preview, args.size)
    if args.contexts:
        for context in sorted(theme.list_contexts()):
            print(f'{context:<16} {len(theme.list_icons(context))}')
        return 0
    rows = icons.list_icons(theme, args.context)
    if args.pattern:
        pattern = args.pattern.lower()
        if any(c in pattern for c in '*?['):
            rows = [(n, c) for n, c in rows if fnmatch.fnmatch(n.lower(), pattern)]
        else:
            rows = [(n, c) for n, c in rows if pattern in n.lower()]
    if not rows:
        print(f'notifyd icons: nothing matches in {theme_name!r}', file=sys.stderr)
        return 1
    if args.names:
        print('\n'.join(n for n, _c in rows))
        return 0
    if not args.pick:
        width = max(len(n) for n, _c in rows)
        for name, context in rows:
            print(f'{name:<{width}}  {context}')
        print(f'{len(rows)} icon(s) in {theme_name!r}', file=sys.stderr)
        return 0
    if not shutil.which('fzf'):
        raise SystemExit('notifyd icons --pick needs fzf')
    me = os.path.realpath(sys.argv[0]) if sys.argv[0].endswith('notifyd') else shutil.which('notifyd') or 'notifyd'
    sender = os.path.join(os.path.dirname(me), 'notifyd-send')
    sender = sender if os.path.exists(sender) else 'notifyd-send'
    theme_option = f' --theme {shlex.quote(args.theme)}' if args.theme else ''
    binds = ['--bind', f'focus:execute-silent({shlex.quote(sender)} -e -a icons --tag notifyd-icons -t 5000 '
             f'-i {{1}} --image {{1}} {{1}} {{2}})']
    copier = copy_command()
    header = 'moving shows it in a popup too; enter prints the name'
    if copier:
        binds += ['--bind', f'ctrl-y:execute-silent(printf %s {{1}} | {copier})']
        header += '; ctrl-y copies it'
    result = subprocess.run(
        ['fzf', '--delimiter', '\t', '--with-nth', '1,2', '--prompt', f'icon ({theme_name})> ', '--header', header,
         '--preview', f'{shlex.quote(me)} icons{theme_option} --preview {{1}}', '--preview-window', 'right,50%',
         *binds],
        input='\n'.join(f'{n}\t{c}' for n, c in rows), text=True, stdout=subprocess.PIPE)
    if result.returncode == 0 and result.stdout.strip():
        print(result.stdout.split('\t', 1)[0].strip())
    return result.returncode


# -- import, check, rules -----------------------------------------------------------

def import_command(args):
    from notifyd.config import ConfigError, default_path
    from notifyd.importer import dump_config, import_deadd, import_dunst
    home = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')

    def read(path):
        try:
            return path.read_text()
        except OSError as exc:
            raise SystemExit(f'notifyd import: {path}: {exc.strerror}') from exc
    if args.source == 'deadd':
        yml = Path(args.yml) if args.yml else home / 'deadd' / 'deadd.yml'
        css = Path(args.css) if args.css else yml.with_suffix('.css')
        if args.css and not css.is_file():         # one asked for by name must be there (the default may not)
            usage_error(f'notifyd import: {css}: no such file')
        try:
            config, report = import_deadd(read(yml), css.read_text() if css.is_file() else None)
        except ConfigError as exc:
            raise SystemExit(f'notifyd import: {yml}: {exc}') from exc
        text = dump_config(config, 'deadd-notification-center')
    else:
        config, report = import_dunst(read(Path(args.rc) if args.rc else home / 'dunst' / 'dunstrc'))
        text = dump_config(config, 'dunst')
    for line in report:
        print(f'note: {line}', file=sys.stderr)
    if not args.output:
        sys.stdout.write(text)
        return 0
    out = default_path() if args.output == 'config' else Path(args.output).expanduser()
    if out.exists() and not args.force:
        raise SystemExit(f'notifyd import: {out} exists (--force replaces it)')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text)
    print(f'wrote {out}', file=sys.stderr)
    return 0


def sender_timeout(text):
    """`rules --timeout`: a duration (8s, 1500ms, 8000, never) as the ms a sender would ask for."""
    from notifyd.config import ConfigError, parse_duration
    try:
        return parse_duration(text, '--timeout')
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None


def load_or_exit(path):
    """The config at PATH (the default one when None); a config error, or a PATH given that does not exist,
    prints it and exits 2."""
    from notifyd.config import ConfigError, load_config
    if path is not None and not Path(path).expanduser().exists():
        print(f'notifyd: {path}: no such file', file=sys.stderr)
        raise SystemExit(2)
    try:
        return load_config(path)
    except ConfigError as exc:
        print(f'notifyd: {exc}', file=sys.stderr)
        raise SystemExit(2) from exc


def picture_warnings(config):
    """Warnings for icon.name and image.path settings (top level and in rules) that would not draw."""
    from notifyd.icons import icon_theme, why_missing
    sources = [('', config.settings)] + [(f'rule {rule.name!r}: ', rule.modify) for rule in config.rules]
    theme = None
    found = []
    for where, settings in sources:
        for key, part, what in (('icon', 'name', 'icon.name'), ('image', 'path', 'image.path')):
            value = (settings.get(key) or {}).get(part) if isinstance(settings.get(key), dict) else None
            if not value:
                continue
            if theme is None:
                theme = icon_theme()
            reason = why_missing(str(value), *theme)
            if reason:
                found.append(f'{where}{what} {value!r}: {reason}')
    return found


def progress_warnings(config):
    """Warnings for progress.fill and progress.animation values (top level and in rules) that would be
    drawn as if unset."""
    from notifyd.render.css import progress_look
    sources = [('', config.settings)] + [(f'rule {rule.name!r}: ', rule.modify) for rule in config.rules]
    found = []
    for where, settings in sources:
        style = settings.get('style')
        if isinstance(style, dict) and isinstance(style.get('progress'), dict):
            found += [f'{where}style {problem}' for problem in progress_look(style)['problems']]
    return found


def style_warnings(config):
    """Warnings for styles (the preset with the config's style, and each rule's preset or style) that GTK's CSS
    parser refuses: a popup with one is drawn without its style."""
    from notifyd.config import ConfigError, deep_merge, load_preset
    from notifyd.render.css import build_css, resolve_style
    try:
        import gi
        gi.require_version('Gtk', '3.0')
        from gi.repository import GLib, Gtk
    except (ImportError, ValueError):
        return []

    def problem(preset, style):
        try:
            css = build_css(resolve_style(load_preset(preset)['style'], style), 'check')
            Gtk.CssProvider().load_from_data(css.encode())
        except ConfigError as exc:
            return str(exc)
        except GLib.Error as exc:
            place, lines = re.match(r'<data>:(\d+):\d+', exc.message), css.splitlines()
            at = lines[int(place[1]) - 1].strip() if place and 0 < int(place[1]) <= len(lines) else ''
            return f'style: {exc.message[place.end() if place else 0:].strip()}' + (f' (in {at!r})' if at else '')
        return None

    preset, style = config.settings['preset'], config.settings.get('style') or {}
    base = problem(preset, style)
    found = [base] if base else []
    for rule in config.rules:
        if rule.modify.get('preset') or rule.modify.get('style'):
            wrong = problem(rule.modify.get('preset') or preset, deep_merge(style, rule.modify.get('style') or {}))
            if wrong and wrong != base:            # the config's own mistake is in every rule's style too
                found.append(f'rule {rule.name!r}: {wrong}')
    return found


def check(args):
    config = load_or_exit(args.config)
    warnings = list(config.warnings) + picture_warnings(config) + progress_warnings(config) + style_warnings(config)
    for warning in warnings:
        print(f'warning: {warning}')
    windows = len(config.settings.get('schedule') or [])
    print(f'{config.path}: ok, preset {config.settings["preset"]}, {len(config.rules)} rule(s)'
          + (f', {windows} schedule window(s)' if windows else ''))
    return 1 if warnings else 0


def history_entry(nid):
    """Notification NID of the running daemon: an open one, else the last closed one with that id."""
    _Gio, GLib = gio()
    for entry in json.loads(control_call('List')):
        if entry['id'] == nid:
            return entry
    for entry in reversed(json.loads(control_call('History', GLib.Variant('(u)', (0,))))):
        if entry['id'] == nid:
            return entry
    raise SystemExit(f'no notification {nid} open or in the history')


def running_rules():
    """The running daemon's status and its rules (name -> on); both empty when none runs (none is started)."""
    Gio, GLib = gio()
    from notifyd.server import CONTROL_IFACE, CONTROL_NAME, OBJECT_PATH
    try:
        status, rules = (json.loads(session_bus().call_sync(
            CONTROL_NAME, OBJECT_PATH, CONTROL_IFACE, method, None, GLib.VariantType('(s)'),
            Gio.DBusCallFlags.NO_AUTO_START, 2000, None).unpack()[0]) for method in ('Status', 'Rules'))
    except (GLib.Error, SystemExit):
        return {}, {}
    return status, {entry['name']: entry['on'] for entry in rules}


def hint_value(text):
    """`rules --hint NAME=TEXT` as a sender would send it: a whole number, true or false, else text."""
    if re.fullmatch(r'-?\d{1,9}', text):
        return int(text)
    return {'true': True, 'false': False}.get(text, text)


def rules_command(args):
    from notifyd.config import format_duration
    from notifyd.log import printable
    from notifyd.model import TAG_HINTS, URGENCY_NAMES, Notification
    from notifyd.rules import resolve
    config = load_or_exit(args.config)
    entry = history_entry(args.id) if args.id else {}
    sender = dict(entry.get('sender') or {})
    hints = {'urgency': URGENCY_NAMES.index(args.urgency or entry.get('urgency') or 'normal')}
    for hint, value in (('category', args.category or entry.get('category')),
                        ('desktop-entry', args.desktop_entry or sender.get('desktop_entry')),
                        (TAG_HINTS[0], args.stack_tag or entry.get('stack_tag'))):
        if value:
            hints[hint] = value
    for field in ('process', 'parent'):
        if getattr(args, field):
            sender[field] = getattr(args, field)
    for text in args.hint:
        name, _, value = text.partition('=')
        hints[name] = hint_value(value)
    # with -c the question is about that file; else about the daemon, where ctl rule and mode may differ
    status, switched = ({}, {}) if args.config else running_rules()
    n = Notification(app=args.app or entry.get('app', ''), summary=args.summary or entry.get('summary', ''),
                     body=args.body or entry.get('body', ''), app_icon=args.icon or entry.get('app_icon', ''),
                     hints=hints, requested_timeout=args.timeout, sender=sender, fullscreen=args.fullscreen,
                     mode=args.mode or entry.get('mode') or status.get('mode') or 'normal')
    resolve(config, n, enabled=lambda rule: switched.get(rule.name, rule.enabled))
    if entry:
        print(f'arrived: {", ".join(entry.get("rules") or []) or "no rules"} (matched then; its text is as they '
              'rewrote it)')
    print(f'matched: {", ".join(n.rules) or "no rules"}')
    off = [rule.name for rule in config.rules if not switched.get(rule.name, rule.enabled)]
    if off:
        print(f'off: {", ".join(off)}')
    print(f'timeout: {format_duration(n.timeout)}')
    print(printable(f'app: {n.app}  summary: {n.summary}  urgency: {n.urgency_name}'))
    shown = {k: n.settings[k] for k in ('preset', 'width', 'icon', 'image', 'hide', 'class', 'skip', 'markup', 'style')
             if n.settings.get(k) not in (None, [], {})}
    base = config.base()                         # and whatever else the rules or hints set
    shown.update({k: v for k, v in n.settings.items() if k not in shown and v != base.get(k)})
    print(json.dumps(shown, indent=2, ensure_ascii=False))
    return 0


# -- entry ----------------------------------------------------------------------

DESCRIPTION = """Desktop notification daemon for X11: deadd's look, dunst's rules, preset styles,
a notify-send replacement and a colorful event log."""

EPILOG = """examples:
  notifyd daemon --replace              take over from the running notification daemon
  notifyd send 'Hello' '<b>world</b>'   send a notification
  notifyd ctl watch                     follow the daemon's event log
  notifyd ctl center                    open the notification center (? there lists its keys)
  notifyd ctl pause --for 1h            do not disturb for an hour
  notifyd presets --pick                pick a preset with a live preview
  notifyd rules --app Mail              which rules a notification from Mail meets
  notifyd help ctl                      help for a command

config: ~/.config/notifyd/config.yaml (notifyd check validates it); see notifyd(1).
completion: notifyd completion zsh|bash|fish."""

CTL_EPILOG = """examples:
  notifyd ctl history --app Slack --grep deploy --since 7d
  notifyd ctl stats --since 1w          what each app sent, and how it ended
  notifyd ctl hide --app Discord --for 2h
  notifyd ctl snooze 42 1h              show notification 42 again in an hour
  notifyd ctl inhibit -- obs            hold notifications back while obs runs
  notifyd ctl rule songs off            turn the rule named songs off
  notifyd ctl bar --follow              a status line for polybar

Durations: 90s, 30m, 1h, 1d, 2w (also 1500ms; snooze and --for up to 30 days)."""


class Formatter(argparse.RawDescriptionHelpFormatter):
    def __init__(self, prog):
        super().__init__(prog, max_help_position=32)


def add_command(sub, name, help_text, description=None, epilog=None, **kwargs):
    return sub.add_parser(name, help=help_text, description=description or help_text[0].upper() + help_text[1:] + '.',
                          epilog=epilog, formatter_class=Formatter, **kwargs)


def config_option(parser):
    option = parser.add_argument('-c', '--config', metavar='PATH',
                                 help='config file (default: ~/.config/notifyd/config.yaml)')
    option.complete = 'files'


def build_parser():
    from notifyd.completion import DURATIONS
    from notifyd.send import build_parser as send_parser
    parser = argparse.ArgumentParser(prog='notifyd', description=DESCRIPTION, epilog=EPILOG, formatter_class=Formatter)
    parser.add_argument('-V', '--version', action='version', version=f'notifyd {__version__}')
    sub = parser.add_subparsers(dest='cmd', required=True, metavar='COMMAND', title='commands')

    daemon = add_command(sub, 'daemon', 'run the notification daemon',
                         epilog='SIGHUP or a change to the config file reloads it; SIGINT/SIGTERM stop the daemon.')
    config_option(daemon)
    daemon.add_argument('--renderer', choices=('gtk', 'none'), default='gtk',
                        help='gtk draws popups; none only logs (default: gtk)')
    daemon.add_argument('--replace', action='store_true', help='take the bus name from the running daemon')
    daemon.add_argument('--log-format', choices=('pretty', 'json'), help='event log format (default: pretty)')
    daemon.add_argument('--color', choices=('auto', 'always', 'never'), help='color the log (default: auto)')
    daemon.add_argument('-v', '--verbose', action='store_const', const='debug', dest='level', help='log debug events')
    daemon.add_argument('-q', '--quiet', action='store_const', const='warn', dest='level',
                        help='log only warnings and errors')

    send = send_parser()
    sub.add_parser('send', help='send a notification (notify-send flags)', description=send.description,
                   epilog=send.epilog, parents=[send], add_help=False, formatter_class=Formatter)

    control = add_command(sub, 'ctl', 'control the running daemon', epilog=CTL_EPILOG)
    commands = control.add_subparsers(dest='command', required=True, metavar='COMMAND', title='commands')
    add_command(commands, 'status', 'show paused state, counts, preset and config')
    history = add_command(commands, 'history', 'show closed notifications, oldest first')
    history.add_argument('-n', type=COUNT, default=20, metavar='N', help='the last N (0: all; default: 20)')
    history.add_argument('--app', metavar='NAME', help="this app's: its name, or /regex/").complete = 'apps'
    history.add_argument('--grep', metavar='TEXT', help='with TEXT (any case), or /regex/, in the title or body')
    history.add_argument('--since', metavar='DURATION', help='of the last DURATION (2h, 30m, 7d)').complete = DURATIONS
    shown = history.add_mutually_exclusive_group()
    shown.add_argument('--json', action='store_true', help='as JSON')
    shown.add_argument('--pick', action='store_true', help='choose one in fzf and show it again')
    shown.add_argument('--ids', action='store_true', help='id, a tab, app and summary, newest first (for scripts)')
    shown.add_argument('--apps', action='store_true',
                       help='the app names, open ones too, the most frequent first (for completion)')
    stats = add_command(commands, 'stats', 'count the history per app and rule, by how they ended (expired: nobody '
                        'clicked), to see what needs a rule')
    stats.add_argument('--since', metavar='DURATION', help='of the last DURATION (12h, 7d)').complete = DURATIONS
    stats.add_argument('--json', action='store_true', help='as JSON')
    listing = add_command(commands, 'list', 'show open notifications: on screen, waiting, held back')
    listing.add_argument('--hidden', action='store_true', help='only the hidden ones')
    listing.add_argument('--json', action='store_true', help='as JSON')
    listing.add_argument('--ids', action='store_true', help='id, a tab, app and summary (for scripts)')
    forget = add_command(commands, 'forget', 'remove a notification from history, or all of it')
    forget.add_argument('id', type=EXISTING_ID, nargs='?', help='its id in notifyd ctl history').complete = 'history'
    forget.add_argument('--all', action='store_true', help='clear the whole history')
    forget.add_argument('--undo', action='store_true', help='put back what was last forgotten (until notifyd restarts)')
    center = add_command(commands, 'center', 'show or hide the notification center (SIGUSR1 toggles it too)')
    center.add_argument('what', nargs='?', choices=('toggle', 'show', 'hide'), default='toggle',
                        help='default: toggle')
    pop = add_command(commands, 'pop', 'show a closed notification again (the last one, or ID)')
    pop.add_argument('id', type=EXISTING_ID, nargs='?', help='its id in notifyd ctl history').complete = 'history'
    close = add_command(commands, 'close', 'close a notification, or every open one whose fields match')
    close.add_argument('id', type=EXISTING_ID, nargs='?',
                       help='notification id (notifyd ctl list shows them)').complete = 'ids'
    for field in CLOSE_FIELDS:
        option = close.add_argument(f'--{field}', metavar='TEXT', help=f'its {field} is TEXT, or matches /regex/')
        option.complete = {'app': 'apps', 'urgency': ['low', 'normal', 'critical']}.get(field)
    action = add_command(commands, 'action', 'invoke an action of a notification; without an id, the default '
                         'action of the newest one on screen that has one (for a key binding)')
    action.add_argument('id', type=EXISTING_ID, nargs='?',
                        help='notification id (default: the newest on screen with a default or single action)'
                        ).complete = 'ids'
    action.add_argument('key', nargs='?', help='action key (default: "default", else the first action)')
    picking = action.add_mutually_exclusive_group()
    picking.add_argument('--pick', action='store_true',
                         help='choose among the actions of the open notifications (or of ID) in fzf')
    picking.add_argument('--menu', metavar='CMD',
                         help="the same in a dmenu-style picker such as 'rofi -dmenu' (for a key binding)")
    reply = add_command(commands, 'reply', 'answer a notification that takes a reply (inline-reply)')
    reply.add_argument('id', type=EXISTING_ID, help='notification id').complete = 'ids'
    reply.add_argument('text', help='the reply')
    add_command(commands, 'close-all', 'close every notification on screen or waiting')
    pause_parser = add_command(commands, 'pause', 'hold back all but critical notifications (do not disturb)')
    pause_parser.add_argument('--for', dest='for_', metavar='DURATION',
                              help='resume on its own after DURATION (30m, 1h, 1d)').complete = DURATIONS
    add_command(commands, 'resume', 'show what was held back, and new ones again')
    toggle_parser = add_command(commands, 'toggle', 'pause or resume')
    toggle_parser.add_argument('--for', dest='for_', metavar='DURATION',
                               help='when it pauses: resume on its own after DURATION').complete = DURATIONS
    add_command(commands, 'reload', 'reload the config file')
    mode = add_command(commands, 'mode', 'show or set the mode rules can match on (match: {mode: NAME})')
    mode.add_argument('name', nargs='?', help='e.g. dnd, presentation, normal (the default)').complete = 'modes'
    mode.add_argument('--for', dest='for_', metavar='DURATION',
                      help='switch back to the mode before it after DURATION (30m, 1h)').complete = DURATIONS
    mode.add_argument('--names', action='store_true',
                      help='only the modes the rules know, one per line (for scripts)')
    rule = add_command(commands, 'rule', 'list the rules with on/off, or turn one on or off (kept across '
                       'restarts)')
    rule.add_argument('name', nargs='?', help='the rule\'s name (its `name`; else its app or ruleN)').complete = 'rules'
    rule.add_argument('state', nargs='?', choices=('on', 'off', 'toggle'), help='without it: show whether it is on')
    rule.add_argument('--names', action='store_true', help='only the names, one per line (for scripts)')
    snooze = add_command(commands, 'snooze', 'hide an open notification and show it again later, as itself '
                         '(its actions still work)')
    snooze.add_argument('id', type=EXISTING_ID, help='notification id').complete = 'ids'
    snooze.add_argument('duration', nargs='?', help='for how long, e.g. 10m or 1h (default: snooze-default)'
                        ).complete = DURATIONS
    unsnooze = add_command(commands, 'unsnooze', 'show a snoozed notification now (without an id: every one)')
    unsnooze.add_argument('id', type=EXISTING_ID, nargs='?', help='notification id').complete = 'ids'
    hide = add_command(commands, 'hide', 'take a notification off the screen and keep it open: its updates and '
                       'replacements stay hidden too, until it turns critical or unhide')
    hide.add_argument('id', type=EXISTING_ID, nargs='?', help='notification id').complete = 'ids'
    hide.add_argument('--app', metavar='NAME', help="every one of this app's, new ones too (kept across restarts)"
                      ).complete = 'apps'
    hide.add_argument('--for', dest='for_', metavar='DURATION', help='show it again on its own after DURATION (1h)'
                      ).complete = DURATIONS
    unhide = add_command(commands, 'unhide', 'show a hidden notification again (without arguments: everything '
                         'hidden, apps too)')
    unhide.add_argument('id', type=EXISTING_ID, nargs='?', help='notification id').complete = 'ids'
    unhide.add_argument('--app', metavar='NAME', help="this app's notifications, and no longer hide new ones"
                        ).complete = 'apps'
    inhibit_parser = add_command(commands, 'inhibit', 'run a command and hold notifications back (as pause) '
                                 'until it exits; a plain resume ends it early')
    inhibit_parser.add_argument('--reason', help='shown in status and the log (default: the command name)')
    inhibit_parser.add_argument('run', nargs=argparse.REMAINDER, metavar='-- COMMAND ...',
                                help='the command and its arguments')
    preset = add_command(commands, 'preset', 'switch the preset until the next reload')
    preset.add_argument('name', help='preset name (notifyd presets lists them)').complete = 'presets'
    preview = add_command(commands, 'preview', 'show sample notifications in a preset')
    preview.add_argument('preset', nargs='?', help='preset name (default: the current one)').complete = 'presets'
    bar_parser = add_command(commands, 'bar', 'a status line for polybar and the like',
                             epilog='polybar:\n'
                                    '  [module/notifyd]\n'
                                    '  type = custom/script\n'
                                    '  exec = notifyd ctl bar --follow\n'
                                    '  tail = true\n'
                                    '  click-left = notifyd ctl toggle\n'
                                    '  click-right = notifyd ctl center')
    bar_parser.add_argument('--follow', action='store_true', help='print a new line whenever it changes')
    bar_parser.add_argument('--format', default='{paused} {mode} {held}', metavar='FMT',
                            help='with {paused} {mode} {held} {shown} {missed} {snoozed} {inhibit} {hidden} '
                                 '(missed: expired unclicked since the center was last opened; inhibit: the reasons of '
                                 'ctl inhibit; hidden: the hidden apps, else how many are; '
                                 'default: "{paused} {mode} {held}")')
    bar_parser.add_argument('--idle', default='', metavar='TEXT',
                            help='shown when not paused, mode normal and nothing held back (default: empty)')
    bar_parser.add_argument('--offline', default='', metavar='TEXT', help='shown when notifyd is not running')
    watch_parser = add_command(commands, 'watch', 'follow the event log of the running daemon')
    watch_parser.add_argument('--json', action='store_true', help='one JSON object per line')

    presets_parser = add_command(sub, 'presets', 'list presets, or pick one with a live preview')
    presets_parser.add_argument('--pick', action='store_true', help='choose in fzf; moving previews, enter switches')
    presets_parser.add_argument('--names', action='store_true', help='names only, one per line')

    icons_parser = add_command(
        sub, 'icons', "list the icon theme's icons, or pick one with a preview",
        epilog='examples:\n'
               '  notifyd icons volume              names containing "volume", with their context\n'
               "  notifyd icons 'battery-*' --names  a glob, names only\n"
               '  notifyd icons --context Status    one context (--contexts lists them)\n'
               '  notifyd icons --pick              fzf: the icon drawn in the preview (chafa) and shown\n'
               '                                    in a popup as you move; enter prints the name\n'
               '  notifyd icons --theme Papirus-Dark --pick   another installed theme\n\n'
               'An icon name works as -i (app icon) and --image in notifyd-send, and as icon.name in a rule.')
    icons_parser.add_argument('pattern', nargs='?', help='a part of the name, or a glob (*, ?)')
    icons_parser.add_argument('--context', metavar='NAME', help='only this context (Status, Devices, ...)')
    icons_parser.add_argument('--contexts', action='store_true', help='list the contexts with how many icons each')
    icons_parser.add_argument('--theme', metavar='NAME', help='another installed theme (default: the current one)')
    icons_parser.add_argument('--names', action='store_true', help='names only, one per line')
    icons_parser.add_argument('--pick', action='store_true', help='browse in fzf with a preview; enter prints the name')
    icons_parser.add_argument('--preview', metavar='NAME', help="print one icon's file and sizes and draw it (chafa)")
    icons_parser.add_argument('--size', type=int, default=64, metavar='PX', help='the size --preview draws (64)')

    importer = add_command(sub, 'import', "convert another daemon's config",
                           epilog='Prints the config unless -o is given; notes on what has no equivalent go to stderr.')
    importer.add_argument('source', choices=('deadd', 'dunst'), help='the daemon to import from')
    importer.add_argument('--yml', metavar='PATH',
                          help='deadd.yml (default: ~/.config/deadd/deadd.yml)').complete = 'files'
    importer.add_argument('--css', metavar='PATH', help='deadd.css (default: next to the yml)').complete = 'files'
    importer.add_argument('--rc', metavar='PATH', help='dunstrc (default: ~/.config/dunst/dunstrc)').complete = 'files'
    importer.add_argument('-o', '--output', metavar='PATH',
                          help='file to write, or "config" for ~/.config/notifyd/config.yaml').complete = 'files'
    importer.add_argument('--force', action='store_true', help='overwrite an existing file')

    checker = add_command(sub, 'check', 'validate the config', epilog='Exits 1 when there are warnings, 2 on errors.')
    config_option(checker)

    rules = add_command(sub, 'rules', 'show which rules match a notification, and the result')
    config_option(rules)
    rules.add_argument('--app', default='', help='app name').complete = 'apps'
    rules.add_argument('--summary', default='', help='summary (title)')
    rules.add_argument('--body', default='', help='body')
    rules.add_argument('--id', type=EXISTING_ID, help='take one from the running daemon, open or in its history'
                       ).complete = 'history'
    rules.add_argument('--urgency', choices=('low', 'normal', 'critical'), help='urgency (default: normal)')
    rules.add_argument('--mode', help='the mode (default: the running daemon\'s)').complete = 'modes'
    rules.add_argument('--category', help='category')
    rules.add_argument('--icon', help='app icon')
    rules.add_argument('--stack-tag', help='stack tag')
    rules.add_argument('--desktop-entry', help='desktop entry')
    rules.add_argument('--process', help='the sending process\'s name')
    rules.add_argument('--parent', help='its parent\'s name')
    rules.add_argument('--fullscreen', action='store_true', help='as if a window were fullscreen')
    rules.add_argument('--timeout', type=sender_timeout, default=-1, metavar='DURATION',
                       help='the timeout the sender asks for (8s, 1500ms, never; default: none)')
    rules.add_argument('--hint', action='append', default=[], metavar='NAME=VALUE', help='a hint (repeatable)')

    completion = add_command(sub, 'completion', 'print a shell completion script',
                             epilog='install (or `just completions`):\n'
                                    '  zsh:  notifyd completion zsh > ~/.local/share/zsh/site-functions/_notifyd\n'
                                    '        (any directory in $fpath)\n'
                                    '  bash: notifyd completion bash \\\n'
                                    '          > ~/.local/share/bash-completion/completions/notifyd\n'
                                    '  fish: notifyd completion fish > ~/.config/fish/completions/notifyd.fish')
    completion.add_argument('shell', choices=('zsh', 'bash', 'fish'), help='the shell')

    helper = add_command(sub, 'help', 'show help for notifyd or one of its commands')
    helper.add_argument('topic', nargs='*', metavar='COMMAND', help='e.g. ctl, or ctl history').complete = 'commands'
    add_command(sub, 'version', 'print the version')
    return parser


def subparser(parser, path):
    """The parser for command PATH (['ctl', 'history']), or None."""
    for name in path:
        actions = [a for a in parser._actions if isinstance(a, argparse._SubParsersAction)]
        if not actions or name not in actions[0].choices:
            return None
        parser = actions[0].choices[name]
    return parser


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ['send']:
        from notifyd.send import main as send_main
        return send_main(argv[1:])
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.cmd == 'daemon':
        from notifyd.daemon import Daemon
        return Daemon(args.config, args.renderer, args.replace, args.log_format, args.color, args.level).run()
    if args.cmd == 'ctl':
        return ctl(args)
    if args.cmd == 'presets':
        return presets(args)
    if args.cmd == 'icons':
        return icons_command(args)
    if args.cmd == 'import':
        return import_command(args)
    if args.cmd == 'check':
        return check(args)
    if args.cmd == 'rules':
        return rules_command(args)
    if args.cmd == 'completion':
        from notifyd.completion import script
        sys.stdout.write(script(args.shell, parser))
        return 0
    if args.cmd == 'version':
        print(f'notifyd {__version__}')
        return 0
    if args.cmd == 'help':
        target = subparser(parser, args.topic)
        if target is None:
            print(f'notifyd help: no command {" ".join(args.topic)!r}', file=sys.stderr)
            return 2
        target.print_help()
        return 0
    return 2
