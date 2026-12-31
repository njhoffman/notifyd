"""The notification center: deadd's sidebar with what is open and what was closed.

A full-height panel on one side of the monitor under the pointer, styled by the current preset.
Its header has the pause (do not disturb) toggle, the mode picker, and clear; then what a media
player plays and the volume of the default output; below are the open notifications, then the
history, newest first. Clicking a closed one shows it again, x forgets it.
It hides when the pointer leaves (center.hide-on-leave), on `notifyd ctl center`, or on SIGUSR1,
which also opens it (the i3 binding deadd used).

Laying out the cards is what costs (GTK measures every wrapped label), so the panel is kept
between openings and rebuilt only after something changed: a notification, the mode, a player, the
preset. What changes silently (the clock, the volume) is updated in place on each opening. The
history shows the newest center.cards entries, with a button for more.

While it is open it grabs the keyboard (it is an override-redirect popup, so it cannot take focus
the usual way): it opens at the top with the newest card selected, j/k move between cards and scroll
them into view, Enter acts like a left click, d removes one; see KEYS. center.keyboard: false leaves the keyboard alone.
"""

import time

from gi.repository import Gdk, Gio, GLib, Gtk, Pango

from notifyd import art, brightness, mpris, volume
from notifyd.clock import ago
from notifyd.config import RELATIVE, ConfigError, load_preset
from notifyd.markup import plain_text
from notifyd.model import DISMISSED
from notifyd.render.css import build_css, resolve_style, style_class
from notifyd.rules import known_modes
from notifyd.sliders import CommandSlider

VOLUME_DELAY = 50   # ms after the slider stops moving before pactl is run

REFRESH_EVENTS = {'shown', 'replaced', 'expired', 'dismissed', 'closed', 'suppressed', 'paused', 'resumed', 'mode',
                  'reload', 'history', 'queued', 'waiting', 'snoozed', 'hidden', 'unhidden'}
# Idle priorities around GTK's own (resize 110, redraw 120): a rebuild runs before them, since a
# scrollbar fading out redraws for a second and would hold back anything at the default 200; the
# scroll to a selected card runs between them, once the card has its place.
REBUILD_PRIORITY = GLib.PRIORITY_HIGH_IDLE
SCROLL_PRIORITY = GLib.PRIORITY_HIGH_IDLE + 15
CARDS = 20          # history cards shown at first, and how many more each "show more" adds
GRAB_TRIES, GRAB_RETRY = 10, 50   # i3 can still hold the keyboard right after its binding ran
VOLUME_STEP = 5
SEEK_DELAY = 200    # ms after the seek bar stops moving before the player is told
TICK = 10           # seconds between updates of the clock, the volume and the brightness while it is open

# key name -> Center method name (and argument)
# the center's keys: (key names, what they read as in the help, method and arguments); the help
# window (? or ctrl+/) is built from the same table, so it cannot drift from what the keys do
BINDINGS = [
    (('j', 'Down'), 'j / down', 'next card', ('move', 1)),
    (('k', 'Up'), 'k / up', 'previous card', ('move', -1)),
    (('g', 'Home'), 'g / home', 'first card', ('move_to', 0)),
    (('G', 'End'), 'G / end', 'last card', ('move_to', -1)),
    (('Return', 'KP_Enter'), 'enter', 'act on the card (shows a closed one again)', ('activate',)),
    (('d', 'Delete'), 'd / delete', 'close it, or forget it from history', ('remove',)),
    (('z',), 'z', 'snooze an open card (snooze-default, 10m), or end its snooze', ('snooze_selected',)),
    (('h',), 'h', 'hide an open card (its updates too), or show a hidden or timed-out one', ('hide_selected',)),
    (('H',), 'H', "hide the card's app (new ones too), or show it again", ('hide_app_selected',)),
    (('slash',), '/', 'search the cards (enter keeps the filter, esc clears it)', ('start_search',)),
    (('e',), 'e', 'whole body of the card, or three lines', ('toggle_expand',)),
    (('i',), 'i', 'details of the card: app, icon, sender, rules, times', ('show_details',)),
    (('a',), 'a', 'history by app, or one list', ('toggle_grouping',)),
    (('C',), 'C', 'clear everything', ('clear',)),
    (('u',), 'u', 'put back what was last cleared or forgotten', ('undo',)),
    (('r',), 'r', 'type a reply (a card that takes one; enter sends, esc leaves it)', ('reply_selected',)),
    (('p',), 'p', 'do not disturb on or off', ('toggle_pause',)),
    (('m',), 'm', 'next mode', ('next_mode',)),
    (('space',), 'space', 'play / pause', ('player', 'PlayPause')),
    (('n',), 'n', 'next track', ('player', 'Next')),
    (('N',), 'N', 'previous track', ('player', 'Previous')),
    (('P',), 'P', 'another player, when several have something to play', ('next_player',)),
    (('plus', 'equal', 'KP_Add'), '+', 'volume up', ('step_volume', VOLUME_STEP)),
    (('minus', 'KP_Subtract'), '-', 'volume down', ('step_volume', -VOLUME_STEP)),
    (('question',), '? / ctrl+/', 'this help', ('toggle_help',)),
    (('Escape', 'q'), 'esc / q / ctrl+[', 'close the center', ('hide',)),
]
KEYS = {name: action for names, _label, _what, action in BINDINGS for name in names}

_MODS = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK | Gdk.ModifierType.MOD1_MASK \
    | Gdk.ModifierType.SUPER_MASK


def clock_time(when, form='%H:%M'):
    """Wall-clock time WHEN as FORM writes it, with the day unless it is today."""
    when = time.localtime(when)
    return time.strftime(form if when[:3] == time.localtime()[:3] else f'%a %d %b {form}', when)


def toggle_key_matches(accelerator, keyval, state):
    """Whether KEYVAL with STATE is ACCELERATOR ("<Super>grave"): the key the window manager binds to
    toggle the center, which never reaches it while the center holds the keyboard."""
    if not accelerator:
        return False
    want, mods = Gtk.accelerator_parse(str(accelerator))
    if not want:
        return False
    if state & Gdk.ModifierType.MOD4_MASK:   # X reports Super as Mod4
        state |= Gdk.ModifierType.SUPER_MASK
    return Gdk.keyval_to_lower(keyval) == Gdk.keyval_to_lower(want) and (state & _MODS) == (mods & _MODS)


# with one of these a key is the window manager's or another's, not the center's
NOT_OURS = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.MOD1_MASK | Gdk.ModifierType.MOD4_MASK \
    | Gdk.ModifierType.SUPER_MASK

DETAIL_CHARS = 400   # longest value `i` shows in full
SEARCH_CACHE_KEPT = 2000   # cards' search texts kept; past that it starts over
# what `i` shows of a card, in this order (empty ones are left out)
DETAIL_FIELDS = ('app', 'summary', 'body', 'app_icon', 'image', 'thumb', 'urgency', 'category', 'stack_tag',
                 'rules', 'timeout', 'markup', 'mode', 'actions', 'duplicates', 'sender', 'hints', 'state',
                 'received', 'closed', 'closed_at', 'id')


def with_icon(button, icon, tooltip=None):
    """BUTTON with the theme icon ICON (symbolic ones take the text color) before its label, if any."""
    if icon and Gtk.IconTheme.get_default().has_icon(icon):
        button.set_image(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.MENU))
        button.set_always_show_image(True)
    elif icon and not button.get_label():
        button.set_label(icon)                      # an unknown icon name on a bare button: show the name
    if tooltip:
        button.set_tooltip_text(tooltip)
    return button


def card_key(entry, opened):
    """What tells cards apart: an open one by id; a history one by id and when it closed, since ids
    repeat when a sender reuses a replaces_id (backdrop sends 500 each time)."""
    return (opened, entry['id'], None if opened else entry.get('closed_at'))


class Center:
    def __init__(self, renderer):
        self.renderer = renderer
        self.manager = renderer.manager
        self.window = None
        self.pending = False
        self.volume_timer = None
        self.dragging = False      # a slider held down: rebuilding would pull it from under the pointer
        self.dirty = True          # something changed since the panel was built
        self.built = None          # (style scope, now playing) the panel was built for
        self.limit = None          # history cards shown; None: center.cards
        self.clock = None
        self.volume_widgets = None # (mute button, scale) to update in place
        self.marked = False        # a card on the panel is marked as missed (.unread)
        self.cards = []            # [(event box, entry, opened)] top to bottom, for the keyboard
        self.auto_wraps = []       # cards with image.wrap: auto, measured once they are in the window
        self.ages = []             # [(label, when)] that say how long ago (center.time-format: relative)
        self.selected = None       # card_key() of the selected card
        self.selected_index = None # its place among the open or the closed cards, for its neighbor once gone
        self.more = None           # the next limit when "show more" is there
        self.scroll = None
        self.keep_place = True     # the next rebuild keeps the list where it is scrolled to
        self.ticker = None         # the timer that keeps the clock and the levels current while it is open
        self.grabbed = False
        renderer.log.listeners.append(self.on_event)
        self.bus = None
        self.players = None
        self.player_choice = None  # the player picked with P, while it has something to play
        self.position = None       # (player, us, monotonic time it was there) of what the row shows
        self.seek_scale = None     # its bar: (scale, value-changed handler, what plays)
        self.seek_ticker = None    # the timer that moves the bar while it plays and the center is open
        self.expanded = set()      # (opened, id) of cards whose whole body shows (`e`)
        self.button_widgets = []   # (button, spec) of center.buttons
        self.expanded_groups = set()   # apps whose history group shows every card (center.group)
        self.help_window = None        # the key help (? or ctrl+/) while it is open
        self.group_override = None     # By app / `a` until the next reload; None: center.group
        self.volume_level = None   # the last level read (reads are async, so the center never waits on pactl)
        self.search_text = None    # the cards' filter while searching (`/`), else None
        self.search_cache = {}     # (summary, body, app, markup) -> the folded text the search looks in
        self.search_entry = None   # its field: one widget, moved into each rebuilt panel
        self.search_focus = False  # the field has the keyboard (typing); False: j/k move through the matches
        self.brightness_level = None   # the same for the backlight (brightnessctl); None: no row
        self.brightness_scale = None
        self.brightness_timer = None
        self.sliders = []          # center.sliders: CommandSliders
        self.slider_scales = {}    # of those with a row: slider -> (scale, its value-changed handler)
        self.reply_entries = {}    # id -> the text field of an open card that takes a reply
        self.card_scopes = set()   # style scopes of the cards on the panel (kept while it is open)
        self.reply_drafts = {}     # id -> what was typed there, kept over rebuilds
        self.reply_focus = None    # the id whose field has the keyboard, kept over rebuilds
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            # players kept from their signals: the now-playing row follows them without a blocking call
            self.players = mpris.Players(self.bus, on_change=self.on_player, on_seek=self.on_position)
        except GLib.Error:
            self.bus = None

    @property
    def visible(self):
        return self.window is not None and self.window.get_visible()

    def settings(self):
        return self.manager.config.settings.get('center') or {}

    def toggle(self, what='toggle'):
        show = not self.visible if what == 'toggle' else what == 'show'
        if show:
            self.show()
        else:
            self.hide()
        return self.visible

    # -- window ---------------------------------------------------------------
    def show(self):
        opening = not self.visible
        if self.window is None:
            self.window = Gtk.Window(type=Gtk.WindowType.POPUP)
            self.window.set_title('notifyd center')
            self.window.set_type_hint(Gdk.WindowTypeHint.DOCK)
            self.window.set_app_paintable(True)
            if self.renderer.visual is not None:
                self.window.set_visual(self.renderer.visual)
            self.window.get_style_context().add_class('notifyd')
            self.window.add_events(Gdk.EventMask.LEAVE_NOTIFY_MASK | Gdk.EventMask.KEY_PRESS_MASK)
            self.window.connect('leave-notify-event', self.on_leave)
            self.window.connect('key-press-event', self.on_key)
        self.request_volume()                     # the row updates (or appears) when pactl answers
        self.request_brightness()                 # and when brightnessctl does
        if opening:                               # not with each tick: these commands may be slow
            for slider in self.own_sliders():
                slider.read()
        if opening:
            self.dirty = self.dirty or self.marked    # the marks of the last opening go
            self.manager.seen()                   # what expired unclicked has been seen now
        self.refresh_button_states()
        playing = self.now_playing()
        if self.dirty or self.built != (self.scope()[0], playing):
            self.rebuild(playing)
        else:
            self.update_live()
        if opening:
            self.select_first()
        self.place()
        self.window.show_all()
        if self.ticker is None:
            self.ticker = GLib.timeout_add_seconds(TICK, self.tick)
        self.request_position()
        self.follow_position()
        self.grab_keyboard()
        self.renderer.log.emit('info', message='center shown')

    def hide(self):
        self.dragging = False                      # a slider held down now never says it was let go
        self.hide_help()
        self.ungrab_keyboard()
        if self.window is not None:
            self.window.hide()
        if self.limit is not None:   # "show more" lasts while it is open
            self.limit = None
            self.dirty = True
        if self.search_text is not None:   # so does a search
            self.end_search(refresh=False)
            self.dirty = True

    def tick(self):
        """While it is open: the clock, and what other programs did to the volume and the brightness."""
        if not self.visible:
            self.ticker = None
            return False
        self.update_times()
        if not self.dragging and self.volume_timer is None and self.brightness_timer is None:
            self.request_volume()
            self.request_brightness()
        return True

    def grab_keyboard(self, tries=GRAB_TRIES):
        if not self.visible or self.grabbed or not self.settings().get('keyboard', True):
            return False
        seat = Gdk.Display.get_default().get_default_seat()
        status = seat.grab(self.window.get_window(), Gdk.SeatCapabilities.KEYBOARD, False, None, None, None, None)
        if status == Gdk.GrabStatus.SUCCESS:
            self.grabbed = True
        elif tries > 1:
            GLib.timeout_add(GRAB_RETRY, self.grab_keyboard, tries - 1)
        else:
            self.renderer.log.warn(f'center: no keyboard grab ({status.value_nick}); mouse only')
        return False

    def ungrab_keyboard(self):
        if self.grabbed:
            Gdk.Display.get_default().get_default_seat().ungrab()
            self.grabbed = False

    def place(self):
        area = self.renderer.monitor_geometry()
        width = int(self.settings().get('width') or 400)
        self.window.set_size_request(width, area.height)
        self.window.resize(width, area.height)
        x = area.x if self.settings().get('side') == 'left' else area.x + area.width - width
        self.window.move(x, area.y)

    def on_leave(self, _widget, event):
        # A grab (the mode picker's menu opening) also sends a leave: only a real one hides it.
        if event.mode != Gdk.CrossingMode.NORMAL:
            return
        if event.detail == Gdk.NotifyType.INFERIOR or not self.settings().get('hide-on-leave', True):
            return
        if self.window.get_focus() is not None and isinstance(self.window.get_focus(), Gtk.Entry):
            return                                 # a reply or a search is being typed
        # a popup or the help mapping under the pointer sends a leave too: the pointer is still over us
        x, y = self.window.get_position()
        width, height = self.window.get_size()
        if x <= event.x_root < x + width and y <= event.y_root < y + height:
            return
        self.hide()

    def on_event(self, event):
        if event['event'] not in REFRESH_EVENTS:
            return
        if event['event'] == 'reload':
            self.group_override = None             # the config's center.group again
        self.queue_refresh()

    def reload(self):
        """The styles are gone: load the panel's again. In a new style it is built again at once, or it would be
        drawn without one; in the same (a mode picked in it, a rule turned on) when idle."""
        self.dirty = True
        if self.visible:
            if self.built and self.built[0] == self.scope()[0]:
                self.queue_refresh()
            else:
                self.refresh()

    def queue_refresh(self):
        """Build it again when idle (now if it is open): never inside a handler of one of its own widgets."""
        self.dirty = True
        if self.visible and not self.pending:
            self.pending = True
            GLib.idle_add(self.refresh, priority=REBUILD_PRIORITY)

    def on_player(self, *_args):
        self.on_event({'event': 'shown'})
        if self.visible:
            self.request_position()

    def request_position(self):
        """Ask the player on the row how far it is: it does not say when that changes, except for jumps."""
        playing = self.now_playing()
        if playing and playing['length']:
            name = playing['name']
            mpris.get_position(self.bus, name, lambda position: self.on_position(name, position))

    def on_position(self, name, position):
        if self.seek_scale is not None and name == self.seek_scale[2]['name']:
            self.position = (name, position, time.monotonic())
            self.move_seek_bar()

    def current_position(self, playing):
        """How far PLAYING is by now, in us."""
        if self.position is None or self.position[0] != playing['name']:
            return 0
        _name, position, at = self.position
        if playing['status'] == 'Playing':
            position += (time.monotonic() - at) * 1_000_000 * playing['rate']
        return min(max(position, 0), playing['length'])

    def move_seek_bar(self):
        if self.seek_scale is None or self.dragging:
            return
        scale, changed, playing = self.seek_scale
        scale.handler_block_by_func(changed)
        scale.set_value(self.current_position(playing) / 1_000_000)
        scale.handler_unblock_by_func(changed)

    def follow_position(self):
        """Move the bar each second while the center is open and something plays."""
        if self.seek_ticker is None and self.visible and self.seek_scale is not None \
                and self.seek_scale[2]['status'] == 'Playing':
            self.seek_ticker = GLib.timeout_add_seconds(1, self.seek_tick)

    def seek_tick(self):
        if not self.visible or self.seek_scale is None or self.seek_scale[2]['status'] != 'Playing':
            self.seek_ticker = None
            return False
        self.move_seek_bar()
        return True

    def refresh(self):
        self.pending = False
        if self.dragging:
            self.pending = True    # once the slider is let go
            return False
        if self.visible:
            self.rebuild()
            self.window.show_all()
            self.follow_position()
        return False

    # -- content --------------------------------------------------------------
    def scope(self):
        try:
            preset = load_preset(self.manager.config.settings['preset'])['style']
        except ConfigError:
            preset = load_preset('deadd')['style']
        style = resolve_style(preset, self.manager.config.settings.get('style'))
        scope = style_class(style)
        if scope not in self.renderer.styles:
            self.renderer.styles[scope] = self.renderer.checked_css(build_css(style, scope))
            self.renderer.load_css()
        return scope, style

    def now_playing(self):
        if self.players is None or not self.settings().get('mpris', True):
            return None
        found = self.players.candidates(self.settings().get('mpris-ignore') or ())
        if not found:
            return None
        chosen = next((state for state in found if state['name'] == self.player_choice), found[0])
        return {**chosen, 'players': len(found)}

    def next_player(self):
        """`P`: the row (and its keys) for the next of the players that have something to play."""
        found = self.players.candidates(self.settings().get('mpris-ignore') or ()) if self.players else []
        names = sorted(state['name'] for state in found)
        playing = self.now_playing()
        if len(names) > 1 and self.settings().get('mpris', True):
            self.player_choice = names[(names.index(playing['name']) + 1) % len(names)]
            self.on_player()

    def volume_wanted(self):
        return self.settings().get('volume', True) and volume.available()

    def request_volume(self):
        if self.volume_wanted():
            volume.get_async(self.on_volume_level)

    def on_volume_level(self, level):
        appeared = (level is None) != (self.volume_level is None)
        self.volume_level = level
        if not self.visible:
            if appeared:                           # the row comes or goes: build it again when shown
                self.dirty = True
            return
        if appeared:
            self.on_event({'event': 'shown'})      # the row comes or goes: rebuild
        elif not self.dragging:
            self.update_live()

    def brightness_wanted(self):
        return self.settings().get('brightness', True) and brightness.available()

    def request_brightness(self):
        if self.brightness_wanted():
            brightness.get_async(self.on_brightness_level)

    def on_brightness_level(self, level):
        appeared = (level is None) != (self.brightness_level is None)
        self.brightness_level = level
        if not self.visible:
            if appeared:
                self.dirty = True
            return
        if appeared:
            self.on_event({'event': 'shown'})      # the row comes or goes: rebuild
        elif not self.dragging:
            self.update_live()

    def update_live(self):
        """What changes without an event, in place: the clock, the volume, the brightness and other sliders."""
        self.update_times()
        for slider, (scale, changed) in self.slider_scales.items():
            if slider.level is not None:
                scale.handler_block_by_func(changed)
                scale.set_value(slider.level)
                scale.handler_unblock_by_func(changed)
        if self.brightness_scale is not None and self.brightness_level is not None:
            scale = self.brightness_scale
            scale.handler_block_by_func(self.on_brightness)
            scale.set_value(self.brightness_level['brightness'])
            scale.handler_unblock_by_func(self.on_brightness)
        if self.volume_widgets:
            level = self.volume_level
            if level is not None:
                mute, scale = self.volume_widgets
                for widget, handler, set_value in ((mute, self.on_mute, lambda: mute.set_active(level['muted'])),
                                                   (scale, self.on_volume,
                                                    lambda: scale.set_value(min(100, level['volume'])))):
                    widget.handler_block_by_func(handler)
                    set_value()
                    widget.handler_unblock_by_func(handler)
                self.set_mute_icon(mute)

    def time_format(self):
        return self.manager.config.settings.get('time-format') or '%H:%M'

    def update_times(self):
        self.clock.set_text(time.strftime(self.time_format()))
        for label, when in self.ages:
            label.set_text(ago(time.time() - when))

    def rebuild(self, playing=False):
        """Build the panel again; the cards' new styles go in with one CSS load."""
        self.card_scopes = set()
        with self.renderer.batch_styles():
            self._rebuild(playing)

    def _rebuild(self, playing=False):
        if playing is False:
            playing = self.now_playing()
        scope, style = self.scope()
        self.dirty = False
        self.built = (scope, playing)
        place = self.scroll_place()
        context = self.window.get_style_context()
        for name in [c for c in context.list_classes() if c.startswith('nd-')]:
            context.remove_class(name)
        context.add_class(scope)
        child = self.window.get_child()
        if self.search_entry is not None and self.search_entry.get_parent() is not None:
            self.search_entry.get_parent().remove(self.search_entry)   # kept: it moves to the new panel
        if child:
            self.window.remove(child)
            child.destroy()
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        panel.get_style_context().add_class('notification')
        panel.get_style_context().add_class('center')

        # the top part keeps the panel's padding; the cards below run edge to edge, each with its own
        top = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        top.get_style_context().add_class('center-top')
        panel.pack_start(top, False, False, 0)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.clock = self.renderer.label('', 'center-time', wrap=False)
        self.clock.set_text(time.strftime(self.time_format()))
        header.pack_start(self.clock, True, True, 0)
        pause = with_icon(Gtk.ToggleButton(label='Do not disturb'), 'notifications-disabled-symbolic',
                          'hold back all but critical notifications (p)')
        pause.set_active(self.manager.paused)
        pause.connect('toggled', lambda b: self.manager.pause(b.get_active()))
        header.pack_end(pause, False, False, 0)
        top.pack_start(header, False, False, 0)

        status = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        if self.settings().get('modes', True):
            status.pack_start(self.mode_picker(), False, False, 0)
            text = f'{len(self.manager.held_back)} held back' if self.manager.held_back else ''
        else:
            text = f'mode {self.manager.mode}' + (f'  ·  {len(self.manager.held_back)} held back'
                                                 if self.manager.held_back else '')
        status.pack_start(self.renderer.label(GLib.markup_escape_text(text), 'appname', wrap=False), True, True, 0)
        clear = with_icon(Gtk.Button(label='Clear'), 'edit-clear-all-symbolic',
                          'close every notification and forget the history; in a search, the matches (C)')
        clear.connect('clicked', lambda _b: self.clear())
        status.pack_end(clear, False, False, 0)
        by_app = with_icon(Gtk.ToggleButton(label='By app'), 'view-app-grid-symbolic',
                           'history grouped by app, or one list (a)')
        by_app.get_style_context().add_class('center-group-toggle')
        by_app.set_active(self.grouped())
        by_app.connect('toggled', lambda b: b.get_active() != self.grouped() and self.toggle_grouping())
        status.pack_end(by_app, False, False, 0)
        top.pack_start(status, False, False, 0)

        self.seek_scale = None
        if playing:
            top.pack_start(self.player_row(playing), False, False, 0)
        level = self.volume_level if self.volume_wanted() else None
        self.volume_widgets = None
        if level is not None:
            top.pack_start(self.volume_row(level), False, False, 0)
        lit = self.brightness_level if self.brightness_wanted() else None
        self.brightness_scale = None
        if lit is not None:
            top.pack_start(self.brightness_row(lit), False, False, 0)
        self.slider_scales = {}
        for slider in self.own_sliders():
            if slider.level is not None:
                top.pack_start(self.slider_row(slider), False, False, 0)
        buttons = self.buttons_row()
        if buttons is not None:
            top.pack_start(buttons, False, False, 0)

        for app in self.manager.hidden_apps:
            top.pack_start(self.hidden_app_row(app), False, False, 0)

        rows = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.cards = []
        self.marked = False
        self.ages = []
        self.auto_wraps = []       # cards with image.wrap: auto, measured once they are in the window
        self.reply_entries = {}
        self.reply_drafts = {nid: text for nid, text in self.reply_drafts.items() if nid in self.manager.active}
        self.more = None
        open_entries = [e for e in self.manager.listing() if self.matches(e)]
        closed = [e for e in reversed(list(self.manager.history)) if self.matches(e)]
        if self.search_text is not None:
            top.pack_start(self.search_entry, False, False, 0)
        limit = self.limit or int(self.settings().get('cards') or CARDS)
        for entry in open_entries:
            rows.pack_start(self.card(entry, style, opened=True), False, False, 0)
        if open_entries and closed:
            rows.pack_start(Gtk.Separator(), False, False, 4)
        if self.grouped():
            self.grouped_history(rows, closed, limit, style)
        else:
            for entry in closed[:limit]:
                rows.pack_start(self.card(entry, style, opened=False), False, False, 0)
        if len(closed) > limit:
            step = int(self.settings().get('cards') or CARDS)
            more = Gtk.Button(label=f'Show {min(step, len(closed) - limit)} more of {len(closed) - limit}')
            more.set_relief(Gtk.ReliefStyle.NONE)
            more.get_style_context().add_class('center-more')
            more.connect('clicked', lambda _b: self.show_more(limit + step))
            rows.pack_start(more, False, False, 4)
            self.more = limit + step
        if not open_entries and not closed:
            empty = '<i>No matches</i>' if self.search_text else '<i>No notifications</i>'
            rows.pack_start(self.renderer.label(empty, 'body'), False, False, 12)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(rows)
        self.scroll = scroll
        if place is not None:
            # once the cards have their places: before, the list cannot be scrolled
            handler = rows.connect_after('size-allocate', lambda *_a: (rows.disconnect(handler),
                                                                       self.scroll_back(scroll, place)))
        self.restore_selection(stay=place is not None)
        panel.pack_start(scroll, True, True, 0)
        self.window.add(panel)
        if self.auto_wraps:
            panel.show_all()                      # measured as shown (the window shows all of it anyway)
            width = int(self.settings().get('width') or 400)
            for parts in self.auto_wraps:
                self.renderer.wrap_auto(parts, width)
        if self.search_focus and self.search_entry is not None:
            self.search_entry.grab_focus_without_selecting()
        if self.reply_focus in self.reply_entries:   # typing a reply: the new field takes the keyboard
            self.focus_reply(self.reply_focus)
        elif self.reply_focus is not None:         # its card went (replied elsewhere, closed)
            self.reply_focus = None

    def scroll_place(self):
        """Where the open list is scrolled to, for scroll_back() after a rebuild: (px, the topmost card in view,
        how far it is scrolled past), or None to go to the selected card."""
        keep, self.keep_place = self.keep_place, True
        if not keep or not self.visible or self.scroll is None:
            return None
        value = self.scroll.get_vadjustment().get_value()
        if value > 0:
            for box, entry, opened in self.cards:
                top = self.card_top(box)
                if top is not None and top + box.get_allocated_height() > value:
                    return value, card_key(entry, opened), value - top
        return value, None, 0

    def card_top(self, box):
        rows = self.scroll.get_child()
        rows = rows.get_child() if isinstance(rows, Gtk.Viewport) else rows
        position = box.translate_coordinates(rows, 0, 0)
        return position[1] if position else None

    def scroll_back(self, scroll, place):
        if scroll is not self.scroll:
            return
        value, key, past = place
        for box, entry, opened in self.cards if key else ():
            if card_key(entry, opened) == key and (top := self.card_top(box)) is not None:
                value = top + past
        scroll.get_vadjustment().set_value(value)

    def grouped_history(self, rows, entries, limit, style):
        """center.group: history in one group per app (or what a rule's `group` says), newest first; a group
        shows its newest card until its header is clicked, and its × forgets the whole group. Cards come from
        the first LIMIT of ENTRIES; a group's count and its × cover all of it."""
        groups = {}
        for entry in entries:                          # newest first already
            groups.setdefault(entry.get('group') or entry.get('app') or '', []).append(entry)
        loaded = {}
        for entry in entries[:limit]:
            loaded.setdefault(entry.get('group') or entry.get('app') or '', []).append(entry)
        for app, members in loaded.items():
            rows.pack_start(self.group_header(app, groups[app]), False, False, 0)
            shown = members if app in self.expanded_groups else members[:1]
            for entry in shown:
                rows.pack_start(self.card(entry, style, opened=False), False, False, 0)

    def group_header(self, app, members):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.get_style_context().add_class('center-group')
        expanded = app in self.expanded_groups
        arrow = '▾' if expanded or len(members) == 1 else '▸'
        title = GLib.markup_escape_text(app or 'no app')
        box.pack_start(self.renderer.label(f'{arrow} <b>{title}</b>', 'appname', wrap=False), True, True, 0)
        box.pack_start(self.renderer.label(str(len(members)), 'count', wrap=False), False, False, 0)
        clear = Gtk.Button(label='×')
        clear.set_relief(Gtk.ReliefStyle.NONE)
        clear.set_tooltip_text(f'forget these {len(members)}')
        clear.connect('clicked', lambda _b: self.forget_group(members))
        box.pack_end(clear, False, False, 0)
        events = Gtk.EventBox()
        events.set_visible_window(False)
        events.add(box)
        events.connect('button-release-event', lambda _w, _e: self.toggle_group(app) or False)
        return events

    def grouped(self):
        """History by app: the By app button / `a` while set, else center.group."""
        if self.group_override is not None:
            return self.group_override
        return bool(self.settings().get('group'))

    def toggle_grouping(self):
        self.keep_place = False
        self.group_override = not self.grouped()
        self.dirty = True
        self.refresh()

    def toggle_group(self, app):
        self.expanded_groups ^= {app}
        self.dirty = True
        self.refresh()

    def forget_group(self, members):
        self.manager.forget(entry=members)
        self.dirty = True
        self.refresh()

    def mode_picker(self):
        picker = Gtk.ComboBoxText()
        picker.get_style_context().add_class('center-mode')
        modes = known_modes(self.manager.config.rules, self.manager.mode)
        for name in modes:
            picker.append(name, name)
        picker.set_active_id(self.manager.mode)
        picker.set_tooltip_text('mode (rules match it with match: {mode: NAME})')
        picker.connect('changed', lambda p: p.get_active_id() and self.manager.set_mode(p.get_active_id()))
        return picker

    def slider(self, low, high, value, on_change, text=lambda value: f'{int(value)}%'):
        """A slider from LOW to HIGH at VALUE, TEXT(value) beside it; the panel is not rebuilt while it is held."""
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, low, high, 1)
        scale.set_value(max(low, min(high, value)))
        scale.set_digits(0)
        scale.set_value_pos(Gtk.PositionType.RIGHT)
        scale.connect('format-value', lambda _s, value: text(value))
        scale.connect('value-changed', on_change)
        scale.connect('button-press-event', self.on_drag, True)
        scale.connect('button-release-event', self.on_drag, False)
        return scale

    # -- sliders of the config (center.sliders) ---------------------------------
    def own_sliders(self):
        """The config's sliders; new ones when a reload changed them."""
        specs = self.settings().get('sliders') or []
        if [slider.spec for slider in self.sliders] != specs:
            self.sliders = [CommandSlider(spec, self.on_slider_level, self.renderer.log.warn) for spec in specs]
        return self.sliders

    def on_slider_level(self, slider):
        if slider not in self.sliders:             # gone with a reload
            return
        if (slider.level is None) == (slider in self.slider_scales):   # its row comes or goes
            self.dirty = True
            if self.visible:
                self.on_event({'event': 'shown'})
        elif self.visible and not self.dragging:
            self.update_live()

    def slider_row(self, slider):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.get_style_context().add_class('center-card')
        row.get_style_context().add_class('center-slider')
        label, icon = slider.spec['label'], slider.spec.get('icon')
        if icon:
            name = Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            name.set_tooltip_text(label)
        else:
            name = self.renderer.label(GLib.markup_escape_text(label), 'appname', wrap=False)
        name.set_margin_start(6)
        name.set_margin_end(6)
        row.pack_start(name, False, False, 0)
        timer = None

        def apply(value):
            nonlocal timer
            timer = None
            slider.set(value)
            return False

        def changed(scale):
            nonlocal timer
            if timer is not None:
                GLib.source_remove(timer)
            timer = GLib.timeout_add(VOLUME_DELAY, apply, scale.get_value())
        scale = self.slider(slider.low, slider.high, slider.level, changed, text=lambda value: f'{value:.0f}')
        row.pack_start(scale, True, True, 0)
        self.slider_scales[slider] = (scale, changed)
        return row

    def volume_row(self, level):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.get_style_context().add_class('center-card')
        row.get_style_context().add_class('center-volume')
        mute = Gtk.ToggleButton()
        mute.set_relief(Gtk.ReliefStyle.NONE)
        mute.set_active(level['muted'])
        self.set_mute_icon(mute)
        mute.set_tooltip_text('mute')
        mute.connect('toggled', self.on_mute)
        row.pack_start(mute, False, False, 0)
        scale = self.slider(0, 100, min(100, level['volume']), self.on_volume)
        row.pack_start(scale, True, True, 0)
        self.volume_widgets = (mute, scale)
        return row

    def brightness_row(self, level):
        """The backlight slider (center.brightness, when brightnessctl finds a backlight)."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.get_style_context().add_class('center-card')
        row.get_style_context().add_class('center-brightness')
        icon = Gtk.Image.new_from_icon_name('display-brightness-symbolic', Gtk.IconSize.BUTTON)
        icon.set_tooltip_text('brightness')
        icon.set_margin_start(6)
        icon.set_margin_end(6)
        row.pack_start(icon, False, False, 0)
        scale = self.slider(brightness.LOWEST, 100, level['brightness'], self.on_brightness)
        row.pack_start(scale, True, True, 0)
        self.brightness_scale = scale
        return row

    def on_brightness(self, scale):
        # debounced like the volume: brightnessctl runs once the drag pauses
        if self.brightness_timer is not None:
            GLib.source_remove(self.brightness_timer)
        self.brightness_timer = GLib.timeout_add(VOLUME_DELAY, self.apply_brightness, scale.get_value())

    def apply_brightness(self, value):
        self.brightness_timer = None
        brightness.set_brightness(value)
        if self.brightness_level is not None:
            self.brightness_level = {'brightness': round(value)}
        return False

    def set_mute_icon(self, mute):
        mute.set_image(Gtk.Image.new_from_icon_name(
            'audio-volume-muted-symbolic' if mute.get_active() else 'audio-volume-high-symbolic', Gtk.IconSize.BUTTON))

    def show_more(self, limit):
        self.limit = limit
        self.rebuild()
        self.window.show_all()

    def hidden_app_row(self, app):
        """An app hidden with ctl hide --app, and the button that ends it."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.get_style_context().add_class('center-hidden')
        text = f'{app} is hidden'
        until = self.manager.hidden_until().get(app.casefold())
        if until:
            text += f' until {clock_time(until, self.time_format())}'
        text = GLib.markup_escape_text(text)
        row.pack_start(self.renderer.label(text, 'appname', wrap=False), True, True, 0)
        button = Gtk.Button(label='Unhide')
        button.set_tooltip_text(f'show notifications of {app} again')
        button.connect('clicked', lambda _b: self.manager.unhide_app(app))
        row.pack_end(button, False, False, 0)
        return row

    # -- buttons (center.buttons) ----------------------------------------------
    BUTTON_STATE_DELAY = 600   # ms after a click before its state command runs again

    def buttons_row(self):
        """A row of center.buttons: each runs its `run`; one with `state` shows as on while that exits 0."""
        config = self.settings().get('buttons') or []
        if not config:
            self.button_widgets = []
            return None
        row = Gtk.FlowBox()
        row.set_selection_mode(Gtk.SelectionMode.NONE)
        row.set_max_children_per_line(4)
        row.set_homogeneous(True)
        row.get_style_context().add_class('center-buttons')
        self.button_widgets = []
        for spec in config:
            button = with_icon(Gtk.Button(label=spec['label']), spec.get('icon'), spec.get('run'))
            button.get_style_context().add_class('center-button')
            button.connect('clicked', self.on_center_button, spec)
            row.add(button)
            self.button_widgets.append((button, spec))
        self.refresh_button_states()
        return row

    def on_center_button(self, button, spec):
        self.spawn(['sh', '-c', spec['run']])
        if spec.get('state'):
            GLib.timeout_add(self.BUTTON_STATE_DELAY, lambda: self.check_button_state(button, spec) and False)

    def refresh_button_states(self):
        for button, spec in self.button_widgets:
            if spec.get('state'):
                self.check_button_state(button, spec)

    def check_button_state(self, button, spec):
        """Run SPEC's state command without waiting; BUTTON gets the `on` class while it exits 0."""
        proc = self.spawn(['sh', '-c', spec['state']])
        if proc is None:
            return

        def done(proc, result):
            try:
                proc.wait_finish(result)
            except GLib.Error:
                return
            context = button.get_style_context()
            (context.add_class if proc.get_successful() else context.remove_class)('on')
        proc.wait_async(None, done)

    def spawn(self, argv):
        try:
            return Gio.Subprocess.new(argv, Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error as exc:
            self.renderer.log.warn(f'center button: {exc.message}')
            return None

    def on_drag(self, _scale, _event, held):
        self.dragging = held
        if not held and self.pending:
            GLib.idle_add(self.refresh, priority=REBUILD_PRIORITY)
        return False

    def on_mute(self, button):
        volume.toggle_mute()
        if self.volume_level is not None:
            self.volume_level = {**self.volume_level, 'muted': button.get_active()}
        self.set_mute_icon(button)

    def on_volume(self, scale):
        # debounced: a drag runs pactl once it pauses, not for every pixel
        if self.volume_timer is not None:
            GLib.source_remove(self.volume_timer)
        self.volume_timer = GLib.timeout_add(VOLUME_DELAY, self.apply_volume, scale.get_value())

    def apply_volume(self, value):
        self.volume_timer = None
        volume.set_volume(value)
        if self.volume_level is not None:
            self.volume_level = {**self.volume_level, 'volume': round(value)}
        return False

    def player_row(self, playing):
        """What plays, with its buttons, and a bar of how far it is when the player tells the length."""
        row = self.player_buttons_row(playing)
        outer = row
        if playing.get('length'):
            outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            outer.pack_start(row, False, False, 0)
            outer.pack_start(self.seek_bar(playing), False, False, 0)
        outer.get_style_context().add_class('center-card')
        outer.get_style_context().add_class('center-player')
        return outer

    def seek_bar(self, playing):
        """How far PLAYING is; dragging it seeks where the player allows that."""
        length, timer = playing['length'] / 1_000_000, None

        def seek(value):
            nonlocal timer
            timer = None
            self.position = (playing['name'], value * 1_000_000, time.monotonic())
            mpris.seek(self.bus, playing['name'], playing['track'], value * 1_000_000)
            return False

        def changed(scale):
            nonlocal timer
            if timer is not None:                  # a drag: once it pauses
                GLib.source_remove(timer)
            timer = GLib.timeout_add(SEEK_DELAY, seek, scale.get_value())
        total = mpris.track_time(playing['length'])
        scale = self.slider(0, length, self.current_position(playing) / 1_000_000, changed,
                            text=lambda value: f'{mpris.track_time(value * 1_000_000)} / {total}')
        scale.set_sensitive(bool(playing['can_seek'] and playing['track']))
        scale.get_style_context().add_class('center-seek')
        self.seek_scale = (scale, changed, playing)
        return scale

    def player_buttons_row(self, playing):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        slot = Gtk.Box()                          # the art, now or once it is downloaded
        row.pack_start(slot, False, False, 0)
        self.fill_art(slot, playing['art'])
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text.set_valign(Gtk.Align.CENTER)
        detail = ' · '.join(p for p in (playing['artist'], playing['album']) if p)
        state = f"{playing['player']} · {playing['status'].lower()}"
        for value, part in ((playing['title'], 'title'), (detail, 'body'), (state, 'appname')):
            if value:
                # one line each, cut with ... (wrapping a narrow column broke words mid-way)
                label = self.renderer.label(GLib.markup_escape_text(value), part, wrap=False)
                label.set_ellipsize(Pango.EllipsizeMode.END)
                label.set_tooltip_text(value)
                text.pack_start(label, False, False, 0)
        row.pack_start(text, True, True, 0)
        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        playing_now = playing['status'] == 'Playing'
        for icon, method, tip in (('media-skip-backward-symbolic', 'Previous', 'previous track (N)'),
                                  ('media-playback-pause-symbolic' if playing_now else 'media-playback-start-symbolic',
                                   'PlayPause', 'pause (space)' if playing_now else 'play (space)'),
                                  ('media-skip-forward-symbolic', 'Next', 'next track (n)')):
            button = with_icon(Gtk.Button(), icon, tip)
            button.set_relief(Gtk.ReliefStyle.NONE)
            button.connect('clicked', lambda _b, m=method: mpris.command(self.bus, playing['name'], m))
            buttons.pack_start(button, False, False, 0)
        if playing.get('players', 1) > 1:
            other = Gtk.Button(label='⇄')
            other.set_relief(Gtk.ReliefStyle.NONE)
            other.set_tooltip_text(f'another of the {playing["players"]} players (P)')
            other.connect('clicked', lambda _b: self.next_player())
            buttons.pack_start(other, False, False, 0)
        buttons.set_valign(Gtk.Align.CENTER)
        row.pack_end(buttons, False, False, 0)
        return row

    ART_SIZE = 56

    def fill_art(self, slot, url):
        """Put the cover in SLOT: a local file or icon now, an http(s) one from the cache, else once
        it is fetched (center.remote-art) - in place, so the panel is not rebuilt for it."""
        if not url:
            return
        source = url
        if art.remote(url):
            if not self.settings().get('remote-art', True):
                return
            source = art.fetch(url, lambda path: path and self.place_art(slot, str(path)))
            if source is None:
                return
        self.place_art(slot, str(source))

    def place_art(self, slot, source):
        scale = self.renderer.scale()
        pixbuf = self.renderer.load_image(source, self.ART_SIZE * scale)
        if pixbuf is None or slot.get_parent() is None:   # unreadable, or the row was rebuilt meanwhile
            return
        for child in slot.get_children():
            slot.remove(child)
        slot.pack_start(self.renderer.picture_widget(pixbuf, scale), False, False, 0)
        slot.show_all()

    CARD_LINES = 3      # body lines on a card until `e` shows it all

    def card(self, entry, style, opened):
        """ENTRY's card, built as its popup is (its own style, preset, hidden parts and picture sizes),
        with a close button, the body capped at CARD_LINES until `e`, and a click that shows it again."""
        n = self.manager.active.get(entry['id']) if opened else None
        if n is None:
            n = self.manager.entry_notification(entry)
        scope, card_style = self.renderer.style_for(n)
        self.card_scopes.add(scope)
        # a clickable close mark, as tall as the header's text (a GtkButton adds the theme's button height)
        close = Gtk.EventBox()
        close.set_visible_window(False)
        close.add(self.renderer.label('×', 'center-close', wrap=False))
        close.set_tooltip_text('close' if opened else 'forget')
        nid = entry['id']
        action = (lambda: self.manager.close(nid, DISMISSED)) if opened else (lambda: self.forget(entry))
        close.connect('button-release-event', lambda _w, e: e.button == 1 and (action() or True))
        lines = 0 if card_key(entry, opened) in self.expanded else self.CARD_LINES
        form = self.settings().get('time-format')
        times = ago(time.time() - n.received) if form == RELATIVE else \
            time.strftime(form, time.localtime(n.received)) if form else None
        card, parts = self.renderer.build_card(n, card_style, body_lines=lines, header_end=close, actions=opened,
                                               reply=self.send_reply if opened else None, animate=False,
                                               time_text=times)
        if form == RELATIVE and parts.get('time') is not None:
            self.ages.append((parts['time'], n.received))
        if parts.get('reply') is not None:
            self.keep_reply(nid, parts['reply'])
        if parts.get('wrap') is not None and not parts['wrap']['done']:
            self.auto_wraps.append(parts)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)       # carries the card's own style scope
        context = box.get_style_context()
        context.add_class(scope)
        context.add_class('center-card')
        context.add_class(n.urgency_name)
        if self.manager.is_unread(entry):
            context.add_class('unread')
            self.marked = True
        box.pack_start(card, False, False, 0)
        if entry.get('snoozed_until'):
            until = GLib.markup_escape_text(clock_time(entry['snoozed_until'], self.time_format()))
            box.pack_start(self.renderer.label(f'snoozed until {until}', 'center-snoozed', wrap=False),
                           False, False, 0)
        if entry.get('state') == 'hidden':
            button = Gtk.Button(label='Unhide')
            button.set_tooltip_text('show it as a popup again (h)')
            button.connect('clicked', lambda _b: self.manager.unhide(nid))
            card.pack_end(button, False, False, 0)    # in the card: its style has the button's look
        events = Gtk.EventBox()
        events.set_visible_window(False)
        events.add(box)
        # a click on an action link of an open card invokes it (a closed card's links act on nothing)
        events.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
        events.connect('motion-notify-event', self.renderer.on_motion)
        if opened:
            events.connect('button-release-event', self.renderer.action_link_hit)
        else:
            events.connect('button-release-event',
                           lambda _w, e: self.on_history_click(entry, e) and False)
        self.cards.append((events, entry, opened))
        return events

    def on_history_click(self, entry, event):
        """A click on a closed card: left shows it again, middle forgets it, right shows its details."""
        if event.time == self.renderer.link_clicked:
            return
        if self.help_window is not None:           # a click closes them, as a key does
            self.hide_help()
        elif event.button == 1:
            self.manager.pop(entry=entry)
        elif event.button == 2:
            self.forget(entry)
        elif event.button == 3:
            keys = [card_key(card, opened) for _box, card, opened in self.cards]
            if card_key(entry, False) in keys:
                self.select(keys.index(card_key(entry, False)))
                self.show_details()

    # -- inline reply ---------------------------------------------------------
    def keep_reply(self, nid, entry):
        """Track NID's reply field: its draft and focus survive the center being built again."""
        self.reply_entries[nid] = entry
        entry.set_text(self.reply_drafts.get(nid, ''))
        entry.connect('changed', lambda e: self.reply_drafts.__setitem__(nid, e.get_text()))
        entry.connect('focus-in-event', lambda *_a: setattr(self, 'reply_focus', nid) and False)

    def focus_reply(self, nid):
        entry = self.reply_entries.get(nid)
        if entry is None or self.window is None:
            return False
        self.reply_focus = nid
        self.window.set_focus(entry)
        entry.set_position(-1)
        keys = [card_key(e, opened) for _box, e, opened in self.cards]
        if (True, nid, None) in keys:
            self.select(keys.index((True, nid, None)))
        return True

    def reply_to(self, nid):
        """Open the center on NID's card with its reply field focused (a popup's Reply button)."""
        if self.manager.active.get(nid) is None:
            return False
        self.reply_focus = nid
        self.dirty = True
        if self.visible:
            self.refresh()
        else:
            self.toggle('show')
        return self.focus_reply(nid)

    def send_reply(self, nid, text):
        self.reply_drafts.pop(nid, None)
        if self.reply_focus == nid:
            self.reply_focus = None
            if self.window is not None:
                self.window.set_focus(None)
        self.manager.reply(nid, text)

    def reply_selected(self):
        """`r`: type a reply to the selected card, when it is open and takes one."""
        index = self.index()
        if index is None:
            return
        _box, entry, opened = self.cards[index]
        if opened:
            self.focus_reply(entry['id'])

    # -- keyboard -------------------------------------------------------------
    def on_key(self, _widget, event):
        if toggle_key_matches(self.settings().get('toggle-key'), event.keyval, event.state):
            self.hide()
            return True
        name = Gdk.keyval_name(event.keyval)
        focus = self.window.get_focus() if self.window is not None else None
        escape = name == 'Escape' or (name == 'bracketleft' and event.state & Gdk.ModifierType.CONTROL_MASK)
        if focus is not None and focus is self.search_entry:   # typing a search
            if escape:
                self.end_search()
                return True
            if name in ('Return', 'KP_Enter', 'Down'):        # keep the filter; j/k move through the matches
                self.search_focus = False
                self.window.set_focus(None)
                if self.cards:
                    self.move(1)
                return True
            return False
        if escape and self.search_text is not None and self.help_window is None:
            self.end_search()                      # esc clears a search first; the next one closes the center
            return True
        if isinstance(focus, Gtk.Entry):           # typing a reply: keys are text, Esc leaves the field
            if name == 'Escape' or (name == 'bracketleft' and event.state & Gdk.ModifierType.CONTROL_MASK):
                self.reply_focus = None
                self.window.set_focus(None)
                return True
            return False
        help_key = name == 'question' or (name == 'slash' and event.state & Gdk.ModifierType.CONTROL_MASK)
        if self.help_window is not None:           # any key closes the help (and does nothing else)
            self.hide_help()
            return True
        if help_key:
            self.toggle_help()
            return True
        if name == 'bracketleft' and event.state & Gdk.ModifierType.CONTROL_MASK:
            name = 'Escape'                        # ctrl+[ is escape, as in a terminal
        found = KEYS.get(name)
        if name == 'Escape':
            self.hide()
            return True
        if found is None or event.state & NOT_OURS:
            return False
        getattr(self, found[0])(*found[1:])
        return True

    def index(self):
        keys = [card_key(entry, opened) for _box, entry, opened in self.cards]
        return keys.index(self.selected) if self.selected in keys else None

    def select(self, index, scroll=True):
        for number, (box, _entry, _opened) in enumerate(self.cards):
            context = box.get_child().get_style_context()
            (context.add_class if number == index else context.remove_class)('selected')
        if index is None:
            self.selected = self.selected_index = None
            return
        box, entry, opened = self.cards[index]
        group = [number for number, card in enumerate(self.cards) if card[2] == opened]
        self.selected, self.selected_index = card_key(entry, opened), group.index(index)
        if scroll:
            GLib.idle_add(self.scroll_to, box, priority=SCROLL_PRIORITY)

    def scroll_to(self, box):
        if self.scroll is None or box.get_parent() is None:
            return False
        top = self.card_top(box)
        if top is not None:
            self.scroll.get_vadjustment().clamp_page(top, top + box.get_allocated_height())
        return False

    def select_first(self):
        """The newest card selected and the list at its top, as each opening starts: the panel is kept between
        openings, and would come back where it was left, with what came since out of sight above."""
        self.select(0 if self.cards else None)
        self.scroll.get_vadjustment().set_value(0)

    def restore_selection(self, stay=False):
        """The selected card after a rebuild: the same one (scrolled to, unless STAY), else the one now in its
        place."""
        if self.selected is None or not self.cards:
            self.select(None)
            return
        index = self.index()
        stay = stay and index is not None
        if index is None:
            # gone (closed, forgotten, shown again): the card now in its place in the same group
            group = [number for number, card in enumerate(self.cards) if card[2] == self.selected[0]]
            group = group or list(range(len(self.cards)))
            index = group[min(self.selected_index or 0, len(group) - 1)]
        self.select(index, scroll=not stay)

    def move(self, delta):
        if not self.cards:
            return
        index = self.index()
        if index is None:
            index = 0 if delta > 0 else len(self.cards) - 1
        elif index + delta >= len(self.cards) and self.more:
            self.show_more(self.more)              # j at the last card loads more
            index = min(index + delta, len(self.cards) - 1)
        else:
            index = max(0, min(len(self.cards) - 1, index + delta))
        self.select(index)

    def move_to(self, index):
        if self.cards:
            self.select(index % len(self.cards))

    def activate(self):
        index = self.index()
        if index is None:
            return
        _box, entry, opened = self.cards[index]
        if entry['id'] in self.manager.hidden and opened:
            self.manager.unhide(entry['id'])
        elif opened:
            self.manager.click(entry['id'], 'left')
        else:
            self.manager.pop(entry=entry)

    # -- search (/) -------------------------------------------------------------
    def matches(self, entry):
        """Whether ENTRY's card shows under the search: its summary, body or app as read, without markup
        tags or entities (as `ctl history --grep`), any case."""
        if not self.search_text:
            return True
        return self.search_text.casefold() in self.search_haystack(entry)

    def search_haystack(self, entry):
        """ENTRY's searched text, folded: kept per (summary, body, app, markup), so typing stays fast."""
        mode = entry.get('markup')
        if mode is None:                          # an open one: its markup setting is on the notification
            n = self.manager.active.get(entry.get('id'))
            mode = n.settings.get('markup', 'full') if n is not None else 'full'
        key = (entry.get('summary') or '', entry.get('body') or '', entry.get('app') or '', mode)
        cache = self.search_cache
        text = cache.get(key)
        if text is None:
            summary, body, app = (str(part) for part in key[:3])
            if mode != 'plain':
                summary, body = plain_text(summary), plain_text(body)
            text = ' '.join((summary, body, app)).casefold()
            if len(cache) >= SEARCH_CACHE_KEPT:
                cache.clear()
            cache[key] = text
        return text

    def start_search(self):
        if self.search_entry is None:
            self.search_entry = Gtk.Entry()
            self.search_entry.set_placeholder_text('search: enter keeps it, esc clears it')
            self.search_entry.get_style_context().add_class('center-search')
            self.search_entry.connect('changed', self.on_search_changed)
        if self.search_text is None:
            self.search_text = ''
        self.search_focus = True
        self.on_event({'event': 'shown'})          # rebuild with the field, which then takes the keyboard

    def on_search_changed(self, entry):
        self.keep_place = False
        self.search_text = entry.get_text()
        self.limit = None                          # the first page of the matches
        self.on_event({'event': 'shown'})

    def end_search(self, refresh=True):
        self.keep_place = False
        self.search_text = None
        self.search_focus = False
        if self.search_entry is not None:
            self.search_entry.handler_block_by_func(self.on_search_changed)
            self.search_entry.set_text('')
            self.search_entry.handler_unblock_by_func(self.on_search_changed)
        if self.window is not None:
            self.window.set_focus(None)
        if refresh:
            self.on_event({'event': 'shown'})

    def snooze_selected(self):
        index = self.index()
        if index is None:
            return
        _box, entry, opened = self.cards[index]
        if opened and not self.manager.unsnooze(entry['id']):
            self.manager.snooze(entry['id'])

    def hide_selected(self):
        index = self.index()
        if index is None:
            return
        _box, entry, opened = self.cards[index]
        if opened and not self.manager.unhide(entry['id']):
            self.manager.hide(entry['id'])

    def hide_app_selected(self):
        index = self.index()
        if index is None:
            return
        app = self.cards[index][1].get('app', '')
        if app.strip() and self.manager.unhide_app(app) is None:
            self.manager.hide_app(app)

    def remove(self):
        index = self.index()
        if index is None:
            return
        _box, entry, opened = self.cards[index]
        if opened:
            self.manager.close(entry['id'], DISMISSED)
        else:
            self.forget(entry)

    # -- help (? or ctrl+/) -----------------------------------------------------
    def toggle_help(self):
        if self.help_window is not None:
            self.hide_help()
        else:
            self.show_help()

    def show_help(self):
        """A small window over the center listing every key, like which-key; any key closes it."""
        rows = [(f'<b>{GLib.markup_escape_text(label)}</b>', GLib.markup_escape_text(what))
                for _names, label, what, _action in BINDINGS]
        self.show_overlay('keys', rows, 'help-key')

    def show_details(self):
        """`i`: every field of the selected card, in the same kind of window as the help."""
        index = self.index()
        if index is None:
            return
        _box, entry, opened = self.cards[index]
        n = self.manager.active.get(entry['id']) if opened else None
        fields = dict(entry)
        if n is not None:
            fields.update({'app_icon': n.app_icon, 'state': entry.get('state', 'open')})
            fields.setdefault('image', n.image_path)
            fields['hints'] = ', '.join(sorted(k for k, v in n.hints.items() if not isinstance(v, tuple))) or None
        rows = []
        for key in DETAIL_FIELDS:
            value = fields.get(key)
            if value in (None, '', [], {}):
                continue
            if key in ('received', 'closed_at'):
                value = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(value))
            elif key == 'hints' and isinstance(value, dict):
                value = ', '.join(sorted(value))
            elif key == 'sender':
                value = '  '.join(f'{k} {v}' for k, v in value.items())
            elif isinstance(value, list):
                value = ', '.join(map(str, value))
            elif key == 'timeout':
                value = f'{value} ms' if value else 'never'
            value = str(value)
            if len(value) > DETAIL_CHARS:                  # a long body would make the window taller than the screen
                value = value[:DETAIL_CHARS].rstrip() + '…'
            rows.append((f'<b>{GLib.markup_escape_text(key)}</b>', GLib.markup_escape_text(value)))
        self.show_overlay(f'#{entry["id"]}', rows, 'detail-key', wrap=True)

    def show_overlay(self, title, rows, key_class, wrap=False):
        """A small window over the center: TITLE, then ROWS of (key markup, value markup); any key
        closes it (the help and the details use it)."""
        if self.window is None:
            return
        self.hide_help()
        window = Gtk.Window(type=Gtk.WindowType.POPUP)
        window.set_title('notifyd keys')
        window.set_type_hint(Gdk.WindowTypeHint.TOOLTIP)
        if self.renderer.visual is not None:
            window.set_visual(self.renderer.visual)
        window.set_app_paintable(True)
        context = window.get_style_context()
        context.add_class('notifyd')
        context.add_class(self.scope()[0])
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        frame.get_style_context().add_class('notification')
        frame.get_style_context().add_class('center-help')
        frame.pack_start(self.renderer.label(f'<b>{GLib.markup_escape_text(title)}</b>', 'title', wrap=False),
                         False, False, 0)
        grid = Gtk.Grid(column_spacing=14, row_spacing=2)
        for row, (key_markup, value_markup) in enumerate(rows):
            key = self.renderer.label(key_markup, key_class, wrap=False)
            key.set_valign(Gtk.Align.START)
            grid.attach(key, 0, row, 1, 1)
            value = self.renderer.label(value_markup, 'body', wrap=wrap)
            if wrap:
                value.set_max_width_chars(48)
                value.set_selectable(False)
            grid.attach(value, 1, row, 1, 1)
        frame.pack_start(grid, False, False, 0)
        frame.pack_start(self.renderer.label('<i>any key closes this</i>', 'time', wrap=False), False, False, 0)
        window.add(frame)
        window.show_all()
        x, y = self.window.get_position()
        width, height = self.window.get_size()
        help_width, help_height = window.get_size()
        window.move(x + max((width - help_width) // 2, 0), y + max((height - help_height) // 3, 0))
        self.help_window = window

    def hide_help(self):
        if self.help_window is not None:
            self.help_window.destroy()
            self.help_window = None

    def toggle_expand(self):
        """`e`: the selected card's whole body, or back to three lines."""
        if self.selected is None:
            return
        self.expanded ^= {self.selected}
        self.dirty = True
        self.refresh()

    def toggle_pause(self):
        self.manager.pause(not self.manager.paused)

    def next_mode(self):
        modes = known_modes(self.manager.config.rules, self.manager.mode)
        self.manager.set_mode(modes[(modes.index(self.manager.mode) + 1) % len(modes)])

    def player(self, method):
        playing = self.built[1] if self.built else None
        if playing and self.bus:
            mpris.command(self.bus, playing['name'], method)

    def step_volume(self, delta):
        if not self.volume_widgets:
            return
        _mute, scale = self.volume_widgets
        scale.set_value(max(0, min(100, scale.get_value() + delta)))   # the slider runs pactl (debounced)

    def forget(self, entry):
        self.manager.forget(entry=entry)

    def undo(self):
        self.manager.unforget()

    def clear(self):
        """Close what is open and forget the history; while searching, only what matches."""
        if not self.search_text:
            self.manager.close_all()
            for nid in list(self.manager.expired):
                self.manager.close(nid, DISMISSED)
            self.manager.forget()
            return
        for entry in self.manager.listing():
            if entry['state'] not in ('held', 'snoozed', 'hidden') and self.matches(entry):   # as close_all, not those
                self.manager.close(entry['id'], DISMISSED, pending_too=True)
        self.manager.forget(entry=[e for e in self.manager.history if self.matches(e)])
