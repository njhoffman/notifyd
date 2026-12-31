"""MPRIS media players on the session bus: what plays, and previous/play-pause/next.

For the notification center's now-playing row (swaync has one; deadd does not).
"""

from gi.repository import Gio, GLib

PREFIX = 'org.mpris.MediaPlayer2.'
PATH = '/org/mpris/MediaPlayer2'
PLAYER = 'org.mpris.MediaPlayer2.Player'
NO_TRACK = '/org/mpris/MediaPlayer2/TrackList/NoTrack'
MAX_LENGTH = 100 * 3600 * 1_000_000   # us: longer than that is no length
STATUS_ORDER = {'Playing': 0, 'Paused': 1, 'Stopped': 2}


def players(connection):
    try:
        names = connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                     'ListNames', None, GLib.VariantType('(as)'), Gio.DBusCallFlags.NONE, 1000,
                                     None).unpack()[0]
    except GLib.Error:
        return []
    return sorted(n for n in names if n.startswith(PREFIX))


def player_state(connection, name):
    """{'name', 'status', 'title', 'artist', 'album', 'art'} for player NAME, or None (blocks: for the CLI
    and tests; the center uses Players)."""
    try:
        props = connection.call_sync(name, PATH, 'org.freedesktop.DBus.Properties', 'GetAll',
                                     GLib.Variant('(s)', (PLAYER,)), GLib.VariantType('(a{sv})'),
                                     Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
    except GLib.Error:
        return None
    return _state(name, props)


def now_playing(connection):
    """The playing player (else a paused one) with a title, or None."""
    return pick(player_state(connection, n) for n in players(connection))


def command(connection, name, method):
    """Previous, PlayPause or Next, without waiting for the reply."""
    connection.call(name, PATH, PLAYER, method, None, None, Gio.DBusCallFlags.NONE, 1000, None, None, None)


def seek(connection, name, track, position):
    """Player NAME to POSITION (us) in TRACK (its mpris:trackid; a player ignores it for another track)."""
    connection.call(name, PATH, PLAYER, 'SetPosition', GLib.Variant('(ox)', (track, int(position))), None,
                    Gio.DBusCallFlags.NONE, 1000, None, None, None)


def get_position(connection, name, callback):
    """CALLBACK(us) once player NAME says how far it is; not at all when it does not."""
    def done(connection, result):
        try:
            value = connection.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        if _whole(value):
            callback(value)
    connection.call(name, PATH, 'org.freedesktop.DBus.Properties', 'Get', GLib.Variant('(ss)', (PLAYER, 'Position')),
                    GLib.VariantType('(v)'), Gio.DBusCallFlags.NONE, 2000, None, done)


def track_time(us):
    """US as 3:07 or 1:02:03."""
    minutes, seconds = divmod(max(int(us), 0) // 1_000_000, 60)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}:{minutes:02}:{seconds:02}' if hours else f'{minutes}:{seconds:02}'


def _whole(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _text(value):
    return value if isinstance(value, str) else ''


def _state(name, props):
    """A player's state from its properties; metadata of the wrong type (any player can publish any) is
    left out rather than breaking the center."""
    meta = props.get('Metadata')
    meta = meta if isinstance(meta, dict) else {}
    artist = meta.get('xesam:artist') or []
    artists = [a for a in artist if isinstance(a, str)] if isinstance(artist, list) else [_text(artist)]
    status, length, rate = props.get('PlaybackStatus'), meta.get('mpris:length'), props.get('Rate')
    track = _text(meta.get('mpris:trackid'))
    return {
        'name': name,
        'player': name[len(PREFIX):].split('.')[0],
        'status': status if isinstance(status, str) else 'Stopped',
        'title': _text(meta.get('xesam:title')),
        'artist': ', '.join(a for a in artists if a),
        'album': _text(meta.get('xesam:album')),
        'art': _text(meta.get('mpris:artUrl')),
        'length': length if _whole(length) and 0 < length < MAX_LENGTH else 0,      # us; 0: not known
        'track': track if track and GLib.Variant.is_object_path(track) and track != NO_TRACK else '',
        'can_seek': props.get('CanSeek') is True,
        'rate': rate if isinstance(rate, float) and 0 < rate < 100 else 1.0,
    }


def candidates(states, ignore=()):
    """The players of STATES with a title: playing ones, then paused ones, each in the order given. Those named in
    IGNORE (the part after org.mpris.MediaPlayer2., such as firefox or chromium; any case) are passed over."""
    ignored = {str(name).lower() for name in ignore}
    states = [s for s in states if s and s['title'] and s['status'] in ('Playing', 'Paused')
              and s['player'].lower() not in ignored]
    return sorted(states, key=lambda s: STATUS_ORDER.get(s['status'], 3))


def pick(states, ignore=()):
    """The first of candidates(), or None."""
    return next(iter(candidates(states, ignore)), None)


class Players:
    """What every MPRIS player plays, kept from the bus without blocking the main loop: players are
    found and read with async calls, then followed through their PropertiesChanged and
    NameOwnerChanged signals. ON_CHANGE() runs after each change, ON_SEEK(name, us) when one jumps."""

    def __init__(self, connection, on_change=lambda: None, on_seek=lambda name, position: None):
        self.on_seek = on_seek
        self.changes = {}    # well-known name -> the number of its last new track or play / pause, the last highest
        self.connection = connection
        self.on_change = on_change
        self.props = {}      # well-known name -> {'PlaybackStatus': ..., 'Metadata': {...}}
        self.owners = {}     # unique name -> well-known name
        connection.signal_subscribe(None, 'org.freedesktop.DBus.Properties', 'PropertiesChanged', PATH, PLAYER,
                                    Gio.DBusSignalFlags.NONE, self._on_properties)
        connection.signal_subscribe(None, PLAYER, 'Seeked', PATH, None, Gio.DBusSignalFlags.NONE, self._on_seeked)
        connection.signal_subscribe('org.freedesktop.DBus', 'org.freedesktop.DBus', 'NameOwnerChanged',
                                    '/org/freedesktop/DBus', None, Gio.DBusSignalFlags.NONE, self._on_owner)
        connection.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'ListNames', None,
                        GLib.VariantType('(as)'), Gio.DBusCallFlags.NONE, 2000, None, self._on_names)

    def candidates(self, ignore=()):
        """candidates(), the player that last changed its track, played or paused first."""
        names = sorted(self.props, key=lambda name: (-self.changes.get(name, 0), name))
        return candidates((_state(name, self.props[name]) for name in names), ignore)

    def now_playing(self, ignore=()):
        return next(iter(self.candidates(ignore)), None)

    def _on_seeked(self, _conn, sender, _path, _iface, _member, params):
        name = self.owners.get(sender)
        if name is not None and params.get_type_string() == '(x)':
            self.on_seek(name, params.unpack()[0])

    def _on_names(self, connection, result):
        try:
            names = connection.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        for name in names:
            if name.startswith(PREFIX):
                self._add(name)

    def _add(self, name):
        self.connection.call('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                             'GetNameOwner', GLib.Variant('(s)', (name,)), GLib.VariantType('(s)'),
                             Gio.DBusCallFlags.NONE, 2000, None, self._on_owner_of, name)

    def _on_owner_of(self, connection, result, name):
        try:
            owner = connection.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        self.owners[owner] = name
        connection.call(name, PATH, 'org.freedesktop.DBus.Properties', 'GetAll', GLib.Variant('(s)', (PLAYER,)),
                        GLib.VariantType('(a{sv})'), Gio.DBusCallFlags.NONE, 2000, None, self._on_all, name)

    def _on_all(self, connection, result, name):
        try:
            props = connection.call_finish(result).unpack()[0]
        except GLib.Error:
            return
        if name in self.owners.values():
            self.props[name] = props
            self.on_change()

    def _on_properties(self, _conn, sender, _path, _iface, _member, params):
        _iface_name, changed, _invalidated = params.unpack()
        name = self.owners.get(sender)
        if name is None:
            return                     # not known yet; its GetAll brings the state
        if {'PlaybackStatus', 'Metadata'} & set(changed):
            self.changes[name] = max(self.changes.values(), default=0) + 1
        self.props.setdefault(name, {}).update(changed)
        self.on_change()

    def _on_owner(self, _conn, _sender, _path, _iface, _member, params):
        name, old, new = params.unpack()
        if not name.startswith(PREFIX):
            return
        if old:
            self.owners.pop(old, None)
            self.changes.pop(name, None)
            if self.props.pop(name, None) is not None:
                self.on_change()
        if new:
            self._add(name)
