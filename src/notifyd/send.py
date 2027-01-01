"""`notifyd-send` (also `notifyd send`): notify-send and notify-send.py in one, for any notification daemon.

notify-send's flags work as they do there (-a -u -t -i -c -h -A -r -p -e -w -v), notify-send.py's
too (--replaces-id, --replaces-process, several values after one --hint or --action, \\n and \\t in
the text, --dontQuitOnAction, --close). On top, flags for hints that otherwise need -h TYPE:NAME:VALUE:
  --replace-name NAME   replace the last notification sent with NAME (ids kept in $XDG_RUNTIME_DIR)
  --tag TAG             x-dunst-stack-tag: the daemon replaces the last one with this app and tag
  --image PATH|ICON     image-path hint (a file:// URI, which deadd needs, or an icon name)
  --progress N          value hint: a progress bar at N percent
  --title-end MARKUP    x-notifyd-title-end: drawn at the right of the title (notifyd only)
  --body-end MARKUP     x-notifyd-body-end: drawn at the right of the body's last line (notifyd only)
  --image-caption MARKUP  x-notifyd-image-caption: drawn centered under the picture (notifyd only)
  --width, --height, --max-width, --max-height PX, --position ANCHOR|X,Y, --hide-parts LIST, --click-hide
                        the popup's size, place, left-out parts, and a left click that hides it (notifyd only)
  --keep-actions        x-notifyd-keep-actions: a replace that sends no actions keeps the old ones (notifyd only)
  --wrap LINE|auto      x-notifyd-wrap: body lines from LINE (the title is 1) use the full width under the
                        picture; auto: the ones that start below it (notifyd only)
  --desktop-entry, --sound-name, --sound-file, --suppress-sound, --resident, --fg, --bg, --frame, --highlight
With actions it waits and prints the key of the action chosen, then exits (as notify-send does);
--no-wait sends them and returns, and --listen ID waits on a notification already sent.
"""

import argparse
import fcntl
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path

from notifyd import __version__
from notifyd.argtypes import EXPIRE_MS, NOTIFICATION_ID, PIXELS


class _Lazy:
    """gi.repository.NAME, imported on first use: --help and completion need no GObject (it takes most of
    the startup time)."""

    def __init__(self, name):
        self._name = name

    def __getattr__(self, attr):
        import importlib
        return getattr(importlib.import_module(f'gi.repository.{self._name}'), attr)


Gio, GLib = _Lazy('Gio'), _Lazy('GLib')

BUS_NAME = 'org.freedesktop.Notifications'
OBJECT_PATH = '/org/freedesktop/Notifications'
IFACE = 'org.freedesktop.Notifications'
CONTROL_NAME = CONTROL_IFACE = 'io.github.njhoffman.Notifyd'      # notifyd's own, as in notifyd.server
URGENCIES = {'low': 0, 'normal': 1, 'critical': 2}
HINT_TYPES = {'int': 'i', 'double': 'd', 'string': 's', 'byte': 'y', 'boolean': 'b', 'bool': 'b', 'variant': 'v'}
# flag dest -> (hint, how): 's' a string, 'path' an absolute path, 'b' true when given
FLAG_HINTS = {
    'title_end': ('x-notifyd-title-end', 's'),
    'body_end': ('x-notifyd-body-end', 's'),
    'image_caption': ('x-notifyd-image-caption', 's'),
    'width': ('x-notifyd-width', 'i'),
    'height': ('x-notifyd-height', 'i'),
    'max_width': ('x-notifyd-max-width', 'i'),
    'max_height': ('x-notifyd-max-height', 'i'),
    'position': ('x-notifyd-position', 's'),
    'hide_parts': ('x-notifyd-hide-parts', 's'),
    'click_hide': ('x-notifyd-click-hide', 'b'),
    'desktop_entry': ('desktop-entry', 's'),
    'sound_name': ('sound-name', 's'),
    'sound_file': ('sound-file', 'path'),
    'suppress_sound': ('suppress-sound', 'b'),
    'resident': ('resident', 'b'),
    'action_icons': ('action-icons', 'b'),
    'keep_actions': ('x-notifyd-keep-actions', 'b'),
    'wrap': ('x-notifyd-wrap', 's'),
    'fg': ('fgcolor', 's'),
    'bg': ('bgcolor', 's'),
    'frame': ('frcolor', 's'),
    'highlight': ('hlcolor', 's'),
}
# notify-send.py's `--hint A B C` and `--action K:A L:B`: the values after the first that look like one
MULTI = {
    '--hint': re.compile(r'(?is)(?:' + '|'.join(HINT_TYPES) + r'):[^:]+:.*'),
    '--action': re.compile(r'(?s)[^\s:=-][^\s:=]*:\S.*'),
}
ESCAPES = re.compile(r'\\([nt\\])')


class SendError(Exception):
    pass


def parse_hint(text):
    """'TYPE:NAME:VALUE' -> (name, GLib.Variant); a variant VALUE is GVariant text (`<int32 5>`, `[1, 2]`)."""
    parts = text.split(':', 2)
    if len(parts) != 3:
        raise SendError(f'hint {text!r}: expected TYPE:NAME:VALUE')
    kind, name, value = parts
    signature = HINT_TYPES.get(kind.lower())
    if not signature:
        raise SendError(f'hint {text!r}: type must be one of {", ".join(sorted(set(HINT_TYPES)))}')
    if signature == 'v':
        try:
            return name, GLib.Variant.parse(None, value, None, None)
        except GLib.Error as exc:
            raise SendError(f'hint {text!r}: {value!r} is not GVariant text ({exc.message})') from exc
    try:
        if signature in ('i', 'y'):
            parsed = int(value)
        elif signature == 'd':
            parsed = float(value)
        elif signature == 'b':
            if value.lower() not in ('true', 'false', '1', '0'):
                raise ValueError(value)
            parsed = value.lower() in ('true', '1')
        else:
            parsed = value
        low, high = {'i': (-2 ** 31, 2 ** 31 - 1), 'y': (0, 255)}.get(signature, (None, None))
        if low is not None and not low <= parsed <= high:
            raise ValueError(value)
    except ValueError as exc:
        raise SendError(f'hint {text!r}: {value!r} is not a valid {kind}') from exc
    return name, GLib.Variant(signature, parsed)


def parse_actions(values):
    """notify-send's [NAME=]Text and notify-send.py's NAME:Text -> flat [key, label, ...]. One without a name has
    its place in the list, from 1, as notify-send has since 0.8.9 (before: from 0)."""
    flat = []
    for index, value in enumerate(values or [], 1):
        for separator in ('=', ':'):
            if separator in value:
                key, label = value.split(separator, 1)
                break
        else:
            key, label = str(index), value
        flat += [key, label]
    return flat


def expand_multi(argv):
    """notify-send.py takes several values after one --hint or --action; argparse takes one, so repeat the
    flag before each further value shaped like one. A summary like 'Build: done' is not one (space after
    the colon); put the summary before such a list, as notify-send.py needs anyway."""
    out, i = [], 0
    while i < len(argv):
        token = argv[i]
        out.append(token)
        i += 1
        if token == '--position' and i < len(argv) and re.fullmatch(r'-\d+\s*,.*', argv[i]):
            out[-1] = f'--position={argv[i]}'     # -20,-20 is a value, which argparse takes for a flag
            i += 1
        if token == '--':
            out += argv[i:]
            break
        if token in MULTI and i < len(argv):
            out.append(argv[i])
            i += 1
            while i < len(argv) and MULTI[token].fullmatch(argv[i]):
                out += [token, argv[i]]
                i += 1
    return out


def unescape(text):
    """notify-send.py's \\n and \\t (and \\\\ for a backslash) in the summary and body."""
    return ESCAPES.sub(lambda m: {'n': '\n', 't': '\t', '\\': '\\'}[m[1]], text)


def image_uri(path):
    """A file:// URI for a picture, kept as given when it is a URI already or an icon name (no slash, no
    such file)."""
    if '://' in path:
        return path
    file = Path(path).expanduser()
    if '/' not in path and not file.exists():
        return path
    return file.resolve().as_uri()


ICON_SUFFIXES = ('.png', '.svg', '.svgz', '.xpm', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.bmp')


def icon_source(icon):
    """ICON as the daemon can find it: a relative path made absolute (the daemon runs elsewhere), and a URI, an
    absolute path or an icon name as given. A name with no slash is a file only with a picture's ending."""
    if not icon or '://' in icon or icon.startswith('/'):
        return icon
    file = Path(icon).expanduser()
    if '/' in icon or (file.suffix.lower() in ICON_SUFFIXES and file.is_file()):
        return str(file.resolve())
    return icon


def app_icon_of(args):
    """The app_icon sent: -i only beside --image. Alone, -i is sent as the image-path hint and app_icon is
    empty, as notify-send 0.8 does, so a script moved from notify-send looks the same. -n is the app icon."""
    if args.app_icon:
        return icon_source(args.app_icon)
    return icon_source(args.icon) if args.image else ''


def ids_file():
    runtime = os.environ.get('XDG_RUNTIME_DIR') or f'/tmp/notifyd-{os.getuid()}'
    return Path(runtime) / 'notifyd' / 'send-ids.json'


def _own_dir(path):
    """Make directory PATH (and its parent, the /tmp fallback) for this user only; False when either is not
    a real directory of this user's, so another user cannot point the ids file somewhere else."""
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        for part in (path.parent, path):
            info = os.lstat(part)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
                return False
            if part == path and stat.S_IMODE(info.st_mode) & 0o077:
                os.chmod(part, 0o700)
    except OSError:
        return False
    return True


def load_ids():
    """{name: id} from the ids file; {} when it is missing, unsafe or not such a mapping."""
    path = ids_file()
    if not _own_dir(path.parent):
        return {}
    try:
        ids = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    if not isinstance(ids, dict):
        return {}
    return {name: nid for name, nid in ids.items()
            if isinstance(name, str) and isinstance(nid, int) and not isinstance(nid, bool) and 0 < nid < 2 ** 32}


def save_id(name, nid):
    """Record NID under NAME: locked against another notifyd-send doing the same, written to a fresh
    temporary file (never through a link) and moved into place."""
    path = ids_file()
    if not _own_dir(path.parent):
        return
    try:
        lock = os.open(path.with_suffix('.lock'), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError:
        return
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ids = load_ids()
        ids[name] = nid
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix='send-ids.', suffix='.tmp')
        try:
            with os.fdopen(fd, 'w') as out:
                out.write(json.dumps(ids))
            os.replace(tmp, path)
        except OSError:
            os.unlink(tmp)
    except OSError:
        pass
    finally:
        os.close(lock)


# for completion; config.ANCHORS and config.HIDE_PARTS, which notifyd-send does not import to start fast
ANCHORS = ['top-left', 'top-center', 'top-right', 'center-left', 'center', 'center-right', 'bottom-left',
           'bottom-center', 'bottom-right']
HIDE_PARTS = ['app-icon', 'app-name', 'time', 'title', 'body', 'image', 'actions', 'progress']


def position(text):
    """--position's argparse type."""
    from notifyd.config import ConfigError, parse_position
    try:
        parse_position(text)
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc)) from None
    return text


def hide_parts(text):
    """--hide-parts' argparse type."""
    from notifyd.config import HIDE_PARTS
    unknown = [part for part in re.split(r'[,\s]+', text) if part and part not in HIDE_PARTS]
    if unknown:
        raise argparse.ArgumentTypeError(f'unknown part {unknown[0]!r} (parts: {", ".join(sorted(HIDE_PARTS))})')
    return text


def wrap_line(text):
    """--wrap's argparse type: auto, or the first line under the picture (from 1; the title is line 1)."""
    from notifyd.config import ConfigError, parse_wrap
    try:
        value = parse_wrap(text, '--wrap')
    except ConfigError as exc:
        raise argparse.ArgumentTypeError(str(exc).removeprefix('--wrap: ')) from None
    if value is False:
        raise argparse.ArgumentTypeError('expected auto or a line number from 1 (the title is line 1)')
    return str(value)


SUMMARY = "Send a notification, with notify-send's and notify-send.py's flags"


HELP_TOPICS = """

        notifyd-send help TOPIC shows the page of a value the completion offers: an urgency, an anchor of
        --position, a part of --hide-parts or a shell; notifyd-send help alone is --help. A notification titled
        help is sent with notifyd-send -- help."""


def send_meta(prog, standalone):
    """The help of `notifyd send` (STANDALONE false) and `notifyd-send`: all but the switches."""
    forms = ['[switches] SUMMARY [BODY]', '--listen=ID [--dont-quit-on-action]', '--close=ID']
    if standalone:
        forms += ['--completion=SHELL', 'help [TOPIC]']
    return dict(
        summary=SUMMARY, usage_forms=forms, global_help=None if standalone else 'notifyd',
        details=f"""{prog} sends a notification through whichever daemon owns the notification name. It takes
        notify-send's flags and notify-send.py's (--replaces-id, --replaces-process, several values after one
        --hint or --action, --dontQuitOnAction, --close), plus flags for the hints notifyd and dunst
        understand; those marked notifyd only are left to the rules, which win over them. With actions it
        waits, prints the key of the action chosen and exits; --no-wait sends them and returns, and --listen
        waits on a notification already sent.

        -h is --hint, as in notify-send: help is --help. In SUMMARY and BODY, \\n, \\t and \\\\ become a
        line break, a tab and a backslash. Exits 1 when the daemon cannot be reached, 2 for a wrong command
        line.{HELP_TOPICS if standalone else ''}""",
        environment=[('XDG_RUNTIME_DIR', 'Where --replace-name keeps the ids it sent')],
        files=[('$XDG_RUNTIME_DIR/notifyd/send-ids.json', 'The ids --replace-name replaces')],
        examples=[(f"{prog} 'Build done' 'all 118 tests passed'", 'A plain notification'),
                  (f"{prog} -u critical -a battery 'Battery low' '<b>4%</b> left'", 'Critical, with markup'),
                  (f"{prog} --tag volume --progress 60 -a Volume 'Volume 60%'",
                   'A progress bar that replaces the last one with the same tag'),
                  (f"{prog} -A 'change=Change layout' -A keep=Keep 'Monitors changed'",
                   'Two buttons; prints the key of the one clicked'),
                  (f"{prog} --replace-name backup 'Backup' 'done'", 'Replace the last one sent as backup')],
        see_also=['notifyd ctl', 'notifyd rules', 'notify-send(1)'])


def build_parser(prog='notifyd send', standalone=False):
    """The send flags. STANDALONE (notifyd-send) adds --completion; `notifyd send` gets it from `notifyd
    completion`."""
    from notifyd.helptext import HelpParser, arg
    parser = HelpParser(prog=prog, add_help=False, **send_meta(prog, standalone))
    arg(parser, 'summary', nargs='?', default=None, metavar='SUMMARY', help='The title')
    arg(parser, 'body', nargs='?', default='', metavar='BODY', help='The text, in Pango markup')

    arg(parser, '-a', '--app-name', default=None, metavar='NAME', complete='apps',
        help='The sending application; rules match on it', show_default='notifyd-send')
    arg(parser, '-u', '--urgency', choices=sorted(URGENCIES, key=URGENCIES.get), default=None, help='The urgency')
    arg(parser, '-t', '--expire-time', type=EXPIRE_MS, default=-1, metavar='MS',
        help='How long to show it, in ms; 0 until closed; a rule\'s timeout wins over it')
    arg(parser, '-i', '--icon', default='', metavar='ICON',
        help="An icon name or a path: the picture, as notify-send sends it; with --image, the app icon")
    arg(parser, '-n', '--app-icon', default='', metavar='ICON', help='The app icon alone: an icon name or a path')
    arg(parser, '-c', '--category', default=None, metavar='TYPE', help='The category hint, e.g. email.arrived')
    arg(parser, '-e', '--transient', action='store_true', help='Keep it out of the history')
    arg(parser, '-h', '--hint', action='append', default=[], metavar='TYPE:NAME:VALUE',
        help='An extra hint; TYPE is int, double, string, byte, boolean or variant (GVariant text); '
             'repeatable, and --hint takes several')
    arg(parser, '--tag', default=None, metavar='TAG', help='Stack tag: replaces the last one with this app and tag')
    arg(parser, '--image', default=None, metavar='PATH', complete='files',
        help='A picture shown in the notification: a file, URI or icon name')
    arg(parser, '--progress', type=int, default=None, metavar='N', help='A progress bar at N percent')
    arg(parser, '--title-end', default=None, metavar='MARKUP',
        help='Shown at the right end of the title: a rating, a count; notifyd only')
    arg(parser, '--body-end', default=None, metavar='MARKUP',
        help='Shown at the right end of the last line of the body: the time left; notifyd only')
    arg(parser, '--image-caption', default=None, metavar='MARKUP',
        help='Shown centered under the picture: its colors, a name; notifyd only')
    arg(parser, '--desktop-entry', default=None, metavar='NAME',
        help="The sender's .desktop file name, without .desktop: gives the icon, and rules match it")
    arg(parser, '--sound-name', default=None, metavar='NAME', help='A freedesktop sound name to play')
    arg(parser, '--sound-file', default=None, metavar='PATH', complete='files', help='A sound file to play')
    arg(parser, '--suppress-sound', action='store_true', help='Ask the daemon not to play a sound')
    arg(parser, '--resident', action='store_true', help='It stays open after an action is chosen')
    arg(parser, '--action-icons', action='store_true',
        help='Each action NAME is an icon name, drawn instead of its text, which becomes its tooltip')
    arg(parser, '--keep-actions', action='store_true',
        help="Replacing (-r) without actions keeps the old notification's buttons; notifyd only")
    arg(parser, '--fg', default=None, metavar='COLOR', help='The text color of this notification: the fgcolor hint')
    arg(parser, '--bg', default=None, metavar='COLOR', help='The background of this notification: the bgcolor hint')
    arg(parser, '--frame', default=None, metavar='COLOR',
        help='The border color of this notification: the frcolor hint')
    arg(parser, '--highlight', default=None, metavar='COLOR', help='The progress bar color: the hlcolor hint')

    arg(parser, '--width', type=PIXELS, default=None, metavar='PX', help='This wide; notifyd only')
    arg(parser, '--height', type=PIXELS, default=None, metavar='PX',
        help='This tall: text past it is cut, hovering shows it; notifyd only')
    arg(parser, '--max-width', type=PIXELS, default=None, metavar='PX',
        help='As wide as its content, up to this; notifyd only')
    arg(parser, '--max-height', type=PIXELS, default=None, metavar='PX',
        help='As tall as its content, up to this; text past it is cut; notifyd only')
    arg(parser, '--position', type=position, default=None, metavar='WHERE', complete=ANCHORS,
        help='Where it shows: an anchor, or X,Y in pixels on the monitor, negative from its right or bottom'
             '; notifyd only')
    arg(parser, '--hide-parts', type=hide_parts, default=None, metavar='LIST', complete=HIDE_PARTS,
        help='Leave out these parts, comma-separated; notifyd only')
    arg(parser, '--click-hide', action='store_true',
        help='A left click hides it, and its updates; ctl unhide or the center bring it back; notifyd only')
    arg(parser, '--wrap', type=wrap_line, default=None, metavar='LINE',
        help='Body lines from LINE on (the title is line 1) use the full width under the picture; auto: '
             'the ones that start below it; notifyd only')

    arg(parser, '-A', '--action', action='append', default=[], metavar='[NAME=]TEXT',
        help='A button (also NAME:TEXT); waits and prints the NAME chosen, or without one its place in the list, '
             'from 1; repeatable, and --action takes several')
    arg(parser, '--dont-quit-on-action', '--dontQuitOnAction', dest='dont_quit', action='store_true',
        help='After an action, keep waiting (and printing) until it closes')
    arg(parser, '-w', '--wait', action='store_true', help='Wait until it is closed')
    arg(parser, '--no-wait', action='store_true',
        help='Send the actions and return; -p prints the id, --listen ID waits on them')
    arg(parser, '--listen', type=NOTIFICATION_ID, default=None, metavar='ID', complete='ids',
        help='Send nothing: print the key of the action chosen on notification ID, each one until it closes '
             'with --dont-quit-on-action; exits 1 when ID is not open')
    arg(parser, '-r', '--replace-id', '--replaces-id', dest='replace_id', type=NOTIFICATION_ID, default=0,
        metavar='ID', complete='ids', help='Replace notification ID')
    arg(parser, '--replace-name', '--replaces-process', dest='replace_name', default=None, metavar='NAME',
        help='Replace the last notification sent with this NAME')
    arg(parser, '-p', '--print-id', action='store_true', help='Print the notification id')
    arg(parser, '--id-fd', type=int, default=0, metavar='FD',
        help='Write the notification id to this open file descriptor (above 0), whatever else is printed')
    arg(parser, '--selected-action-fd', type=int, default=0, metavar='FD',
        help='Write the NAME of each action chosen to this file descriptor too')
    arg(parser, '--activation-token-fd', type=int, default=0, metavar='FD',
        help="Write the token that lets a program raise its window after the action to this file descriptor, "
             "an empty line when the daemon sent none")
    arg(parser, '--close', type=NOTIFICATION_ID, default=None, metavar='ID', complete='ids',
        help='Close notification ID and exit')

    arg(parser, '-v', '--version', action='version', version=f'{prog} {__version__}', help='Print the version')
    if standalone:
        arg(parser, '--completion', choices=('zsh', 'bash', 'fish'), default=None, metavar='SHELL',
            help='Print the completion script for SHELL')
    arg(parser, '--help', action='help', help='Show this help; -h is --hint')
    return parser


def build_hints(args):
    hints = {}
    for text in args.hint:
        name, variant = parse_hint(text)
        hints[name] = variant
    if args.urgency:
        hints['urgency'] = GLib.Variant('y', URGENCIES[args.urgency])
    if args.category:
        hints['category'] = GLib.Variant('s', args.category)
    if args.transient:
        hints['transient'] = GLib.Variant('b', True)
    if args.tag:
        hints['x-dunst-stack-tag'] = GLib.Variant('s', args.tag)
    if args.image:
        hints['image-path'] = GLib.Variant('s', image_uri(args.image))
    elif args.icon:                               # notify-send 0.8: -i alone is the picture (app_icon_of)
        hints['image-path'] = GLib.Variant('s', image_uri(icon_source(args.icon)))
    if args.progress is not None:
        hints['value'] = GLib.Variant('i', min(max(args.progress, 0), 100))
    for dest, (hint, how) in FLAG_HINTS.items():
        value = getattr(args, dest, None)
        if how == 'b':
            if value:
                hints[hint] = GLib.Variant('b', True)
        elif value is not None:
            if how == 'path':
                value = str(Path(value).expanduser().resolve())
            hints[hint] = GLib.Variant('i' if how == 'i' else 's', value)
    return hints


def call(connection, method, params, reply):
    return connection.call_sync(BUS_NAME, OBJECT_PATH, IFACE, method, params,
                                GLib.VariantType(reply) if reply else None, Gio.DBusCallFlags.NONE, 5000, None)


def write_fd(fd, text):
    """TEXT and a newline to descriptor FD; 0 and below: nowhere, as in notify-send. A reader that left is no
    reason to stop."""
    if fd > 0:
        try:
            os.write(fd, f'{text}\n'.encode())
        except OSError:
            pass


def check_fds(args, parser):
    """Refuse a descriptor that is not open before anything is sent."""
    for name in ('id_fd', 'selected_action_fd', 'activation_token_fd'):
        fd = getattr(args, name)
        if fd > 0:
            try:
                os.fstat(fd)
            except (OSError, OverflowError):
                parser.error(f'--{name.replace("_", "-")} {fd}: not an open file descriptor')


class Waiter:
    """Subscribed before Notify is sent, so a close that comes at once is not missed."""

    def __init__(self, connection, out, quit_on_action=False, action_fd=0, token_fd=0):
        self.action_fd, self.token_fd = action_fd, token_fd
        self.token = ''        # the activation token that came last: the one of the action after it
        self.connection = connection
        self.out = out
        self.quit_on_action = quit_on_action
        self.nid = None
        self.closed = set()
        self.owner = None      # the daemon's unique name: only its signals count, and its exit ends the wait
        self.gone = False
        self.loop = GLib.MainLoop()
        self.subscriptions = [connection.signal_subscribe(None, IFACE, member, OBJECT_PATH, None,
                                                          Gio.DBusSignalFlags.NONE, self.on_signal)
                              for member in ('ActionInvoked', 'NotificationClosed', 'ActivationToken')]

    def on_signal(self, _conn, sender, _path, _iface, member, params):
        if self.owner and sender != self.owner:
            return              # another client emitting look-alike signals
        values = params.unpack()
        if member == 'NotificationClosed':
            self.closed.add(values[0])
            if values[0] == self.nid:
                self.loop.quit()
        elif member == 'ActivationToken' and values[0] == self.nid:
            self.token = values[1]
        elif member == 'ActionInvoked' and values[0] == self.nid:
            print(values[1], file=self.out, flush=True)
            write_fd(self.action_fd, values[1])
            write_fd(self.token_fd, self.token)
            self.token = ''
            if self.quit_on_action:
                self.loop.quit()

    def on_owner_changed(self, _conn, _sender, _path, _iface, _member, params):
        name, old, new = params.unpack()
        if name == BUS_NAME and old == self.owner and new != self.owner:
            self.gone = True
            self.loop.quit()

    def name_owner(self, name=BUS_NAME):
        try:
            return self.connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                             'GetNameOwner', GLib.Variant('(s)', (name,)),
                                             GLib.VariantType('(s)'), Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
        except GLib.Error:
            return None

    def is_open(self, nid):
        """Whether NID is open, asked of notifyd's own interface when notifyd is the daemon; None when some
        other daemon is (the spec has no way to ask)."""
        if self.owner is None or self.owner != self.name_owner(CONTROL_NAME):
            return None
        try:
            listed = self.connection.call_sync(CONTROL_NAME, OBJECT_PATH, CONTROL_IFACE, 'List', None,
                                               GLib.VariantType('(s)'), Gio.DBusCallFlags.NONE, 5000,
                                               None).unpack()[0]
        except GLib.Error:
            return None
        return any(entry.get('id') == nid for entry in json.loads(listed))

    def wait(self, nid, listening=False):
        """Until NID closes (or, with quit_on_action, an action is chosen), printing the key of each action
        chosen meanwhile; self.gone when the daemon went away first (it exited or restarted: NID will never
        close). LISTENING (NID was sent before): False when notifyd says NID is not open, at once."""
        self.nid = nid
        self.owner = self.name_owner()
        if listening and self.is_open(nid) is False:
            self.close_subscriptions()
            return False
        self.subscriptions.append(self.connection.signal_subscribe(
            'org.freedesktop.DBus', 'org.freedesktop.DBus', 'NameOwnerChanged', '/org/freedesktop/DBus', BUS_NAME,
            Gio.DBusSignalFlags.NONE, self.on_owner_changed))
        try:
            if self.owner is None or self.name_owner() != self.owner:
                self.gone = nid not in self.closed      # it went between Notify and here
            elif nid not in self.closed:
                self.loop.run()
        finally:
            self.close_subscriptions()
        return True

    def close_subscriptions(self):
        for sub in self.subscriptions:
            self.connection.signal_unsubscribe(sub)
        self.subscriptions = []


def main(argv=None, out=None, err=None, prog='notifyd send', standalone=False):
    out, err = out or sys.stdout, err or sys.stderr      # looked up now, so a redirected stdout counts
    parser = build_parser(prog, standalone)
    argv = sys.argv[1:] if argv is None else list(argv)
    # D-Bus takes UTF-8 only: bytes that are not (a file name in a script) become U+FFFD
    argv = [arg.encode('utf-8', 'surrogateescape').decode('utf-8', 'replace') for arg in argv]
    if standalone and argv[:1] == ['help']:          # notifyd-send help [TOPIC]; -- help sends one titled help
        if len(argv) == 1:
            out.write(parser.format_help())
            return 0
        if len(argv) > 2:
            print(f'{prog} help: one topic at a time', file=err)
            return 2
        from notifyd.topics import show
        return show(parser, argv[1], out, err)
    args = parser.parse_args(expand_multi(argv))
    if getattr(args, 'completion', None):
        from notifyd.completion import script
        out.write(script(args.completion, parser, name=prog))
        return 0
    check_fds(args, parser)
    try:
        connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        if args.close is not None and args.listen is not None:
            parser.error('--close and --listen do not go together')
        if args.close is not None:
            call(connection, 'CloseNotification', GLib.Variant('(u)', (args.close,)), None)
            return 0
        if args.listen is not None:
            return listen(connection, args, parser, out, err, prog)
        if args.summary is None:
            parser.error('a summary is required (or --close ID, --listen ID)')
        if args.no_wait and args.wait:
            parser.error('--wait and --no-wait do not go together')
        hints = build_hints(args)
        actions = parse_actions(args.action)
        replace_id = args.replace_id
        if args.replace_name and not replace_id:
            replace_id = int(load_ids().get(args.replace_name, 0))
        waiter = None
        if (args.wait or actions) and not args.no_wait:
            waiter = Waiter(connection, out, quit_on_action=bool(actions) and not args.dont_quit,
                            action_fd=args.selected_action_fd, token_fd=args.activation_token_fd)
        params = GLib.Variant('(susssasa{sv}i)', (args.app_name or 'notifyd-send', replace_id, app_icon_of(args),
                                                  unescape(args.summary), unescape(args.body), actions, hints,
                                                  args.expire_time))
        nid = call(connection, 'Notify', params, '(u)').unpack()[0]
        if args.replace_name:
            save_id(args.replace_name, nid)
        if args.print_id:
            print(nid, file=out, flush=True)
        write_fd(args.id_fd, nid)
        if waiter:
            waiter.wait(nid)
            if waiter.gone:
                print(f'{prog}: the notification daemon went away', file=err)
                return 1
    except SendError as exc:
        print(f'{prog}: {exc}', file=err)
        return 2
    except GLib.Error as exc:
        print(f'{prog}: {exc.message}', file=err)
        return 1
    return 0


# what --listen goes with: the rest shape a notification it does not send
LISTEN_OPTIONS = {'listen', 'dont_quit', 'selected_action_fd', 'activation_token_fd', 'help', 'version', 'completion'}


def listen(connection, args, parser, out, err, prog):
    """--listen ID: wait on notification ID's actions, sending nothing."""
    if args.summary is not None:
        parser.error('--listen sends nothing: no summary or body')
    sending = [action.option_strings[0] for action in parser._actions
               if action.option_strings and action.dest not in LISTEN_OPTIONS
               and getattr(args, action.dest, action.default) != action.default]
    if sending:
        parser.error(f'--listen sends nothing: not with {", ".join(sending)}')
    waiter = Waiter(connection, out, quit_on_action=not args.dont_quit, action_fd=args.selected_action_fd,
                    token_fd=args.activation_token_fd)
    if not waiter.wait(args.listen, listening=True):
        print(f'{prog}: no open notification {args.listen}', file=err)
        return 1
    if waiter.gone:
        print(f'{prog}: the notification daemon went away', file=err)
        return 1
    return 0


def standalone_main(argv=None):
    """The `notifyd-send` command."""
    return main(argv, prog='notifyd-send', standalone=True)
