"""D-Bus: org.freedesktop.Notifications (spec 1.3) and notifyd's own control interface.

Both live at /org/freedesktop/Notifications. notifyd also owns io.github.njhoffman.Notifyd, so
`notifyd ctl` reaches notifyd itself and not whichever daemon owns the notification name.
"""

import json
import os
import socket

from gi.repository import Gio, GLib

from notifyd import __version__
from notifyd.model import CLOSED, EXPIRED

BUS_NAME = 'org.freedesktop.Notifications'
CONTROL_NAME = 'io.github.njhoffman.Notifyd'
OBJECT_PATH = '/org/freedesktop/Notifications'
IFACE = 'org.freedesktop.Notifications'
CONTROL_IFACE = 'io.github.njhoffman.Notifyd'

CAPABILITIES = ['actions', 'action-icons', 'inline-reply', 'body', 'body-hyperlinks', 'body-markup', 'icon-static',
                'persistence', 'x-canonical-private-synchronous', 'x-dunst-stack-tag', 'synchronous', 'x-notifyd']

INTROSPECTION = f'''
<node>
  <interface name="{IFACE}">
    <method name="Notify">
      <arg direction="in" type="s" name="app_name"/>
      <arg direction="in" type="u" name="replaces_id"/>
      <arg direction="in" type="s" name="app_icon"/>
      <arg direction="in" type="s" name="summary"/>
      <arg direction="in" type="s" name="body"/>
      <arg direction="in" type="as" name="actions"/>
      <arg direction="in" type="a{{sv}}" name="hints"/>
      <arg direction="in" type="i" name="expire_timeout"/>
      <arg direction="out" type="u" name="id"/>
    </method>
    <method name="CloseNotification"><arg direction="in" type="u" name="id"/></method>
    <method name="GetCapabilities"><arg direction="out" type="as" name="capabilities"/></method>
    <method name="GetServerInformation">
      <arg direction="out" type="s" name="name"/>
      <arg direction="out" type="s" name="vendor"/>
      <arg direction="out" type="s" name="version"/>
      <arg direction="out" type="s" name="spec_version"/>
    </method>
    <signal name="NotificationClosed"><arg type="u" name="id"/><arg type="u" name="reason"/></signal>
    <signal name="ActionInvoked"><arg type="u" name="id"/><arg type="s" name="action_key"/></signal>
    <signal name="ActivationToken"><arg type="u" name="id"/><arg type="s" name="activation_token"/></signal>
    <signal name="NotificationReplied"><arg type="u" name="id"/><arg type="s" name="text"/></signal>
  </interface>
  <interface name="{CONTROL_IFACE}">
    <method name="Status"><arg direction="out" type="s" name="json"/></method>
    <method name="History">
      <arg direction="in" type="u" name="limit"/>
      <arg direction="out" type="s" name="json"/>
    </method>
    <method name="Close">
      <arg direction="in" type="u" name="id"/>
      <arg direction="out" type="b" name="closed"/>
    </method>
    <method name="Invoke">
      <arg direction="in" type="u" name="id"/>
      <arg direction="in" type="s" name="action_key"/>
      <arg direction="out" type="b" name="invoked"/>
    </method>
    <method name="InvokeDefault"><arg direction="out" type="u" name="id"/></method>
    <method name="Reply">
      <arg direction="in" type="u" name="id"/>
      <arg direction="in" type="s" name="text"/>
      <arg direction="out" type="b" name="replied"/>
    </method>
    <method name="Center">
      <arg direction="in" type="s" name="what"/>
      <arg direction="out" type="b" name="visible"/>
    </method>
    <method name="Forget">
      <arg direction="in" type="u" name="id"/>
      <arg direction="out" type="u" name="removed"/>
    </method>
    <method name="Unforget"><arg direction="out" type="u" name="restored"/></method>
    <method name="Pop">
      <arg direction="in" type="u" name="id"/>
      <arg direction="out" type="u" name="new_id"/>
    </method>
    <method name="PopPersistent"><arg direction="out" type="u" name="id"/></method>
    <method name="Dismiss">
      <arg direction="in" type="u" name="id"/>
      <arg direction="out" type="b" name="dismissed"/>
    </method>
    <method name="List"><arg direction="out" type="s" name="json"/></method>
    <method name="SetMode">
      <arg direction="in" type="s" name="mode"/>
      <arg direction="out" type="s" name="current"/>
    </method>
    <method name="CloseAll"><arg direction="out" type="u" name="count"/></method>
    <method name="CloseMatching">
      <arg direction="in" type="s" name="criteria_json"/>
      <arg direction="out" type="u" name="count"/>
    </method>
    <method name="PauseFor">
      <arg direction="in" type="u" name="seconds"/>
      <arg direction="out" type="b" name="paused"/>
    </method>
    <method name="Rules"><arg direction="out" type="s" name="json"/></method>
    <method name="Snooze">
      <arg direction="in" type="u" name="id"/>
      <arg direction="in" type="u" name="seconds"/>
      <arg direction="out" type="b" name="snoozed"/>
    </method>
    <method name="Unsnooze">
      <arg direction="in" type="u" name="id"/>
      <arg direction="out" type="u" name="count"/>
    </method>
    <method name="Hide">
      <arg direction="in" type="u" name="id"/>
      <arg direction="in" type="s" name="app"/>
      <arg direction="out" type="i" name="count"/>
    </method>
    <method name="HideFor">
      <arg direction="in" type="u" name="id"/>
      <arg direction="in" type="s" name="app"/>
      <arg direction="in" type="u" name="seconds"/>
      <arg direction="out" type="i" name="count"/>
    </method>
    <method name="Unhide">
      <arg direction="in" type="u" name="id"/>
      <arg direction="in" type="s" name="app"/>
      <arg direction="out" type="i" name="count"/>
    </method>
    <method name="Inhibit">
      <arg direction="in" type="s" name="reason"/>
      <arg direction="out" type="u" name="cookie"/>
    </method>
    <method name="Uninhibit">
      <arg direction="in" type="u" name="cookie"/>
      <arg direction="out" type="b" name="ended"/>
    </method>
    <method name="SetRule">
      <arg direction="in" type="s" name="name"/>
      <arg direction="in" type="s" name="what"/>
      <arg direction="out" type="s" name="state"/>
    </method>
    <method name="SetModeFor">
      <arg direction="in" type="s" name="mode"/>
      <arg direction="in" type="u" name="seconds"/>
      <arg direction="out" type="s" name="current"/>
    </method>
    <method name="Pause">
      <arg direction="in" type="b" name="on"/>
      <arg direction="out" type="b" name="paused"/>
    </method>
    <method name="Reload"><arg direction="out" type="s" name="result"/></method>
    <method name="SetPreset">
      <arg direction="in" type="s" name="name"/>
      <arg direction="out" type="s" name="result"/>
    </method>
    <method name="Preview">
      <arg direction="in" type="s" name="preset"/>
      <arg direction="out" type="u" name="count"/>
    </method>
    <signal name="Event"><arg type="s" name="json"/></signal>
  </interface>
</node>
'''

IMAGE_HINTS = ('image-data', 'image_data', 'icon_data')
# deadd-notification-center's control messages: a notification with this hint (true, or 1) and a `type`
# hint is a command, not something to show (notify-send -h int:deadd-notification-center:1
# -h string:type:pausePopups), so scripts written for deadd keep working
DEADD_CONTROL = 'deadd-notification-center'
DEADD_TYPES = ('pausePopups', 'unpausePopups', 'clearPopups', 'clearInCenter', 'reloadStyle')


def unpack_hints(variant):
    """a{sv} -> dict; image data keeps its pixels as bytes instead of a list of ints."""
    hints = {}
    for i in range(variant.n_children()):
        entry = variant.get_child_value(i)
        key = entry.get_child_value(0).get_string()
        value = entry.get_child_value(1).get_variant()
        if key in IMAGE_HINTS and value.get_type_string() == '(iiibiiay)':
            fields = [value.get_child_value(j).unpack() for j in range(6)]
            fields.append(value.get_child_value(6).get_data_as_bytes().get_data())
            hints[key] = tuple(fields)
        else:
            hints[key] = value.unpack()
    return hints


class Server:
    """Serves MANAGER on CONNECTION. CONTROL is the daemon (reload, presets, previews)."""

    def __init__(self, connection, manager, control, log):
        self.connection = connection
        self.manager = manager
        self.control = control
        self.log = log
        self.registrations = []
        self.pending = []      # calls that came before the manager read its saved history and state
        self.watches = {}      # bus name of an inhibitor -> its name watch: gone, its inhibitors end
        manager.on_closed = self.emit_closed
        manager.on_action = self.emit_action
        manager.on_reply = self.emit_reply
        log.listeners.append(self.emit_event)
        node = Gio.DBusNodeInfo.new_for_xml(INTROSPECTION)
        # GLib 2.84+: with the older call every message a client sends (its pictures too) is never freed
        register = getattr(connection, 'register_object_with_closures2', None) or connection.register_object
        for iface in node.interfaces:
            self.registrations.append(register(OBJECT_PATH, iface, self.on_call, None, None))

    def watch_inhibitor(self, sender):
        """End SENDER's inhibitors when it leaves the bus (ctl inhibit killed before it could say so)."""
        if not sender or sender in self.watches or self.connection is None:
            return

        def vanished(_connection, name):
            watch = self.watches.pop(name, None)
            if watch is not None:
                Gio.bus_unwatch_name(watch)
            self.manager.uninhibit_owner(name)
        self.watches[sender] = Gio.bus_watch_name_on_connection(
            self.connection, sender, Gio.BusNameWatcherFlags.NONE, None, vanished)

    def unregister(self):
        for watch in self.watches.values():
            Gio.bus_unwatch_name(watch)
        self.watches = {}
        for reg in self.registrations:
            self.connection.unregister_object(reg)
        self.registrations = []
        if self.emit_event in self.log.listeners:
            self.log.listeners.remove(self.emit_event)

    # -- signals --------------------------------------------------------
    def _signal(self, iface, name, value, to=None):
        """Emit it, for the client TO alone or for everyone."""
        try:
            self.connection.emit_signal(to, OBJECT_PATH, iface, name, value)
        except GLib.Error as exc:
            self.log.error(f'emitting {name}: {exc.message}') if name != 'Event' else None

    def emit_closed(self, nid, reason):
        self._signal(IFACE, 'NotificationClosed', GLib.Variant('(uu)', (nid, reason)))

    def deadd_control(self, kind, app, sender):
        """Carry out deadd's control message KIND; nothing is shown or kept. The sender gets an id, closed
        right after the reply, so `notify-send -w` returns."""
        m = self.manager
        who = self.sender_info(sender).get('process') or app or sender
        if kind == 'pausePopups':
            m.pause(True)
        elif kind == 'unpausePopups':
            m.pause(False)
        elif kind == 'clearPopups':
            m.close_all()
        elif kind == 'clearInCenter':
            m.forget()
        elif kind == 'reloadStyle':
            if self.control is not None:
                self.control.reload()
        else:
            self.log.warn(f'deadd control message from {who}: unknown type {kind!r} '
                          f'(known: {", ".join(DEADD_TYPES)}); ignored')
            kind = None
        if kind:
            self.log.info(f'deadd control message from {who}: {kind}')
        nid = m.reserve_id()
        GLib.idle_add(lambda: self.emit_closed(nid, EXPIRED) and False)
        return nid

    def sender_info(self, name):
        """{pid, process, parent} of the client behind bus name NAME, or {} (no bus, gone, not Linux).
        Read while it waits for the reply to Notify, so it is still there."""
        if not name or self.connection is None:
            return {}
        try:
            pid = self.connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                            'GetConnectionUnixProcessID', GLib.Variant('(s)', (name,)),
                                            GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 500, None).unpack()[0]
        except GLib.Error:
            return {}
        info = {'pid': pid}
        process, parent = process_name(pid), parent_pid(pid)
        if process:
            info['process'] = process
        if parent and process_name(parent):
            info['parent'] = process_name(parent)
        return info

    def capabilities(self):
        """CAPABILITIES, plus `sound` when sounds can be played (sound-file, sound-name, suppress-sound
        are handled, so a client that sees it does not play its own as well)."""
        player = self.manager.sound
        playable = getattr(player, 'file_player', None) or getattr(player, 'name_player', None)
        return [*CAPABILITIES, 'sound'] if playable else list(CAPABILITIES)

    def emit_reply(self, nid, text):
        # KDE's inline-reply: the app gets the text and closes or updates the notification itself. What was typed is
        # for that app: everyone hears it only when the one that sent the notification left the bus (a script that
        # sends and leaves the waiting to another process)
        n = self.manager.active.get(nid)
        to = n.bus_name if n is not None and self.on_bus(n.bus_name) else None
        self._signal(IFACE, 'NotificationReplied', GLib.Variant('(us)', (nid, text)), to)

    def on_bus(self, name):
        """Whether the client NAME is still connected; asked of the bus itself, like sender_info."""
        if not name or self.connection is None:
            return False
        try:
            return self.connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                             'NameHasOwner', GLib.Variant('(s)', (name,)), GLib.VariantType('(b)'),
                                             Gio.DBusCallFlags.NONE, 500, None).unpack()[0]
        except GLib.Error:
            return False

    def emit_action(self, nid, key):
        # the token comes first, so the app can raise its window with it: an X11 startup-notification id, whose time
        # is that of the click or key. A window manager compares it with the last input to tell an answer to the user
        # from a window that steals the focus. 0: none is known (ctl)
        clock = getattr(self.manager.renderer, 'event_time', None)
        token = f'notifyd-{os.getpid()}-{socket.gethostname()}-{nid}_TIME{clock() if clock else 0}'
        self._signal(IFACE, 'ActivationToken', GLib.Variant('(us)', (nid, token)))
        self._signal(IFACE, 'ActionInvoked', GLib.Variant('(us)', (nid, key)))

    def emit_event(self, event):
        self._signal(CONTROL_IFACE, 'Event', GLib.Variant('(s)', (json.dumps(event, ensure_ascii=False),)))

    # -- calls ----------------------------------------------------------
    def on_call(self, connection, sender, path, iface, method, params, invocation):
        if not self.manager.loaded:
            # the daemon owns the names but waits for one it replaced to save and go (--replace): ids and
            # history must come from what that one left, so these are answered once it has loaded
            self.pending.append((connection, sender, path, iface, method, params, invocation))
            return
        try:
            result = self.dispatch(iface, method, params, sender)
        except Exception as exc:  # a bad call must not take the daemon down
            self.log.error(f'{method} from {sender}: {exc}')
            invocation.return_dbus_error(f'{CONTROL_IFACE}.Error', str(exc))
            return
        invocation.return_value(result)

    def flush(self):
        """Answer the calls that waited for the saved history and state."""
        pending, self.pending = self.pending, []
        for call in pending:
            self.on_call(*call)

    def dispatch(self, iface, method, params, sender=None):
        m = self.manager
        if iface == IFACE:
            if method == 'Notify':
                app, replaces, icon, summary, body = (params.get_child_value(i).unpack() for i in range(5))
                actions = params.get_child_value(5).unpack()
                hints = unpack_hints(params.get_child_value(6))
                timeout = params.get_child_value(7).unpack()
                if hints.get(DEADD_CONTROL):
                    return GLib.Variant('(u)', (self.deadd_control(hints.get('type'), app, sender),))
                nid = m.notify(app, replaces, icon, summary, body, actions, hints, timeout,
                               sender=self.sender_info(sender), bus_name=sender)
                return GLib.Variant('(u)', (nid,))
            if method == 'CloseNotification':
                m.sender_close(params.unpack()[0])
                return None
            if method == 'GetCapabilities':
                return GLib.Variant('(as)', (self.capabilities(),))
            if method == 'GetServerInformation':
                return GLib.Variant('(ssss)', ('notifyd', 'njhoffman', __version__, '1.3'))
        elif iface == CONTROL_IFACE:
            if method == 'Status':
                return GLib.Variant('(s)', (json.dumps({'version': __version__, **m.status()}),))
            if method == 'History':
                limit = params.unpack()[0]
                entries = list(m.history)[-limit:] if limit else list(m.history)
                return GLib.Variant('(s)', (json.dumps(entries, ensure_ascii=False),))
            if method == 'Close':
                return GLib.Variant('(b)', (m.close(params.unpack()[0], CLOSED, pending_too=True),))
            if method == 'Invoke':
                nid, key = params.unpack()
                n = m.active.get(nid)
                if n is None:
                    return GLib.Variant('(b)', (False,))
                key = key or m.main_action(n)
                return GLib.Variant('(b)', (bool(key) and m.invoke(nid, key),))
            if method == 'InvokeDefault':
                return GLib.Variant('(u)', (m.invoke_default(),))
            if method == 'Reply':
                nid, text = params.unpack()
                return GLib.Variant('(b)', (m.reply(nid, text),))
            if method == 'Center':
                return GLib.Variant('(b)', (bool(self.control.center(params.unpack()[0])),))
            if method == 'Forget':
                nid = params.unpack()[0]
                return GLib.Variant('(u)', (m.forget(nid or None),))
            if method == 'Unforget':
                return GLib.Variant('(u)', (m.unforget(),))
            if method == 'Pop':
                return GLib.Variant('(u)', (m.pop(params.unpack()[0]),))
            if method == 'PopPersistent':
                return GLib.Variant('(u)', (m.pop_persistent(),))
            if method == 'Dismiss':               # Close, but as the user does it
                return GLib.Variant('(b)', (m.put_away(params.unpack()[0]),))
            if method == 'Rules':
                return GLib.Variant('(s)', (json.dumps(m.rule_listing(), ensure_ascii=False),))
            if method == 'Snooze':
                nid, seconds = params.unpack()
                return GLib.Variant('(b)', (m.snooze(nid, seconds),))
            if method == 'Unsnooze':
                return GLib.Variant('(u)', (m.unsnooze(params.unpack()[0] or None),))
            if method == 'Hide':                  # -1: nothing to hide
                nid, app = params.unpack()
                return GLib.Variant('(i)', (m.hide_app(app) if app else 1 if m.hide(nid) else -1,))
            if method == 'HideFor':
                nid, app, seconds = params.unpack()
                return GLib.Variant('(i)', (m.hide_app(app, seconds) if app else 1 if m.hide(nid, seconds) else -1,))
            if method == 'Unhide':                # -1: not hidden
                nid, app = params.unpack()
                count = m.unhide_app(app) if app else m.unhide(nid or None)
                return GLib.Variant('(i)', (-1 if count is None or (nid and not count) else count,))
            if method == 'Inhibit':
                cookie = m.inhibit(params.unpack()[0], owner=sender)
                self.watch_inhibitor(sender)
                return GLib.Variant('(u)', (cookie,))
            if method == 'Uninhibit':
                return GLib.Variant('(b)', (m.uninhibit(params.unpack()[0]),))
            if method == 'SetRule':
                name, what = params.unpack()
                if what not in ('on', 'off', 'toggle'):
                    raise ValueError(f'SetRule: {what!r} is not on, off or toggle')
                on = m.set_rule(name, what)
                return GLib.Variant('(s)', ('' if on is None else 'on' if on else 'off',))
            if method == 'List':
                return GLib.Variant('(s)', (json.dumps(m.listing(), ensure_ascii=False),))
            if method == 'SetMode':
                mode = params.unpack()[0].strip()
                return GLib.Variant('(s)', (m.set_mode(mode) if mode else m.mode,))
            if method == 'CloseAll':
                return GLib.Variant('(u)', (m.close_all(),))
            if method == 'CloseMatching':
                return GLib.Variant('(u)', (m.close_matching(json.loads(params.unpack()[0])),))
            if method == 'PauseFor':
                return GLib.Variant('(b)', (m.pause(True, params.unpack()[0] or None),))
            if method == 'SetModeFor':
                mode, seconds = params.unpack()
                mode = mode.strip()
                return GLib.Variant('(s)', (m.set_mode(mode, seconds or None) if mode else m.mode,))
            if method == 'Pause':
                return GLib.Variant('(b)', (m.pause(params.unpack()[0]),))
            if method == 'Reload':
                return GLib.Variant('(s)', (self.control.reload(),))
            if method == 'SetPreset':
                return GLib.Variant('(s)', (self.control.set_preset(params.unpack()[0]),))
            if method == 'Preview':
                return GLib.Variant('(u)', (self.control.preview(params.unpack()[0]),))
        raise ValueError(f'unknown method {iface}.{method}')


def process_name(pid):
    try:
        with open(f'/proc/{pid}/comm', errors='replace') as comm:   # cut to 15 bytes, perhaps mid-character
            return comm.read().strip()
    except OSError:
        return ''


def parent_pid(pid):
    try:
        with open(f'/proc/{pid}/status', errors='replace') as status:
            for line in status:
                if line.startswith('PPid:'):
                    return int(line.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def name_owner(connection, name):
    """The unique bus name that owns NAME now, or None."""
    try:
        return connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                    'GetNameOwner', GLib.Variant('(s)', (name,)), GLib.VariantType('(s)'),
                                    Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
    except GLib.Error:
        return None


def owner_description(connection, name):
    """'deadd-notification-center (pid 123)' for the current owner of NAME, else None."""
    try:
        pid = connection.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus',
                                   'GetConnectionUnixProcessID', GLib.Variant('(s)', (name,)),
                                   GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 1000, None).unpack()[0]
    except GLib.Error:
        return None
    try:
        with open(f'/proc/{pid}/comm', errors='replace') as comm:
            return f'{comm.read().strip()} (pid {pid})'
    except OSError:
        return f'pid {pid}'
