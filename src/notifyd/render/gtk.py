"""GTK3 popups on X11.

Each notification is an override-redirect window with an RGBA visual (translucency needs a
compositor), WM class notifyd/Notifyd and the title "notifyd": picom's shadow-exclude here skips
windows without a name (`! name~=''`) and those of class Dunst, so both matter for deadd's shadow.

Layout (deadd's):  [app icon] app name ........ time
                   [image]  title
                            body
                            progress bar
                            [action] [action]
"""

import contextlib
import math
import os
import sys
import time
import warnings
from urllib.parse import unquote, urlparse

import gi

gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkPixbuf', '2.0')
gi.require_version('Atk', '1.0')
import cairo  # noqa: E402
from gi.repository import Atk, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango  # noqa: E402

from notifyd.config import ConfigError, load_preset  # noqa: E402
from notifyd.icons import current_theme_name, why_missing  # noqa: E402
from notifyd.images import (  # noqa: E402, F401
    MAX_IMAGE_SIDE,
    SeenOnce,
    desktop_icon,
    file_too_large,
    image_data_problem,
    pixbuf_from_image_data,
    visible_glyph,
)
from notifyd.markup import (  # noqa: E402
    action_link,
    cap_lines,
    markup_error,
    plain_text,
    prepare,
    safe_link,
    split_action_links,
    split_at_line,
)
from notifyd.model import BODY_END_HINT, IMAGE_CAPTION_HINT, REPLY_ACTION, TITLE_END_HINT  # noqa: E402
from notifyd.render.center import Center  # noqa: E402
from notifyd.render.css import (  # noqa: E402
    animation_phase,
    build_css,
    plain_progress,
    progress_look,
    resolve_style,
    style_class,
)

BUTTONS = {1: 'left', 2: 'middle', 3: 'right'}
MAX_BUTTONS = 12         # actions drawn as buttons (`notifyd ctl action` has them all)
REPLY_BUTTON_CHARS = 20
TIMEOUT_BAR_TICK, TIMEOUT_BAR_SLOWEST = 100, 5000   # ms between timeout-bar updates: one per pixel, within these
ALL_MONITORS = 'all'     # position.monitor: a popup on each
LABEL_CHARS = 10         # a wrapped label's smallest width: GTK lays the text out that narrow to measure it
TIMEOUT_BAR_DEFAULTS = {'color': '#00d7d7', 'background': 'transparent', 'height': 2}   # thin and cyan
IMAGE_HINTS = ('image-data', 'image_data')
IMAGE_PATH_HINTS = ('image-path', 'image_path')


def file_path(value):
    """A local path from a path or file:// URI, else None."""
    if not value:
        return None
    if value.startswith('file://'):
        value = unquote(urlparse(value).path)
    value = os.path.expanduser(value)
    return value if os.path.isabs(value) and os.path.isfile(value) else None


def scale_to(pixbuf, size):
    width, height = pixbuf.get_width(), pixbuf.get_height()
    if max(width, height) <= size:
        return pixbuf
    factor = size / max(width, height)
    return pixbuf.scale_simple(max(int(width * factor), 1), max(int(height * factor), 1),
                               GdkPixbuf.InterpType.BILINEAR)


def pixbuf_from_data(data, size):
    return scale_to(pixbuf_from_image_data(data), size)


def rgba(color):
    """A Gdk.RGBA from a CSS color string, or None."""
    value = Gdk.RGBA()
    return value if isinstance(color, str) and value.parse(color) else None


def load_pixbuf(source, size, color=None, enlarge=None):
    """A pixbuf at most SIZE px from a file path/URI or an icon name; None when neither works. A
    `*-symbolic` icon is drawn in COLOR (a Gdk.RGBA: the card's text color), so a dark glyph does
    not vanish on a dark card; a name the theme lacks falls back to a shorter one
    (audio-volume-high-foo -> audio-volume-high). With ENLARGE a picture file is at most that many times
    its own size (a vector one any)."""
    if not source or size <= 0:
        return None
    path = file_path(source)
    try:
        if path:
            kind, width, height = GdkPixbuf.Pixbuf.get_file_info(path)
            if file_too_large(kind, width, height):
                return None
            if enlarge is not None and kind is not None and not kind.is_scalable():
                size = min(size, max(width, height, 1) * enlarge)
            return GdkPixbuf.Pixbuf.new_from_file_at_scale(path, size, size, True)
        info = Gtk.IconTheme.get_default().lookup_icon(
            source, size, Gtk.IconLookupFlags.FORCE_SIZE | Gtk.IconLookupFlags.GENERIC_FALLBACK)
        if info is None:
            return None
        if color is not None and info.is_symbolic():
            return scale_to(info.load_symbolic(color, None, None, None)[0], size)
        return scale_to(info.load_icon(), size)
    except GLib.Error:
        return None


class TimeoutBar(Gtk.DrawingArea):
    """A bar of exactly HEIGHT px, FRACTION of it in COLOR over BACKGROUND, drawn with cairo: a
    GtkProgressBar keeps the theme's minimum height (6 px here) whatever the CSS says."""

    def __init__(self, color, background, height):
        super().__init__()
        self.fraction = 1.0
        self.color = rgba(color) or rgba(TIMEOUT_BAR_DEFAULTS['color'])
        self.background = rgba(background)
        try:
            height = max(int(str(height).removesuffix('px')), 1)
        except ValueError:
            height = TIMEOUT_BAR_DEFAULTS['height']
        self.set_size_request(-1, height)
        self.set_hexpand(True)
        self.get_style_context().add_class('timeout-bar')
        self.connect('draw', self.on_draw)

    def set_fraction(self, fraction):
        fraction = min(max(fraction, 0.0), 1.0)
        pixels = self.get_allocated_width() * self.get_scale_factor()
        moved = round(fraction * pixels) != round(self.fraction * pixels)
        self.fraction = fraction
        if moved:
            self.queue_draw()

    def get_fraction(self):
        return self.fraction

    def on_draw(self, _widget, cr):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        if self.background is not None and self.background.alpha > 0:
            Gdk.cairo_set_source_rgba(cr, self.background)
            cr.rectangle(0, 0, width, height)
            cr.fill()
        Gdk.cairo_set_source_rgba(cr, self.color)
        cr.rectangle(0, 0, width * self.fraction, height)
        cr.fill()
        return False


class StyledProgressBar(Gtk.DrawingArea):
    """A progress bar with a gradient or striped fill, or a moving one (progress_look's LOOK), drawn with
    cairo. A gradient is laid out across the whole trough, so the fill shows as much of it as it covers.
    An animation takes its phase from the clock, so a card rebuilt by an update carries on smoothly; it
    runs only when ANIMATE (a popup) and the bar is neither empty nor full, and while the bar is on screen."""

    FRAME_MS = 33          # ~30 redraws a second while it moves (a tick callback wakes at the screen's rate)
    STRIPE_ALPHA = 0.18    # the lighter stripes of a striped fill
    FLOW_ALPHA = 0.12      # the faint stripes `flow` lays over a solid or gradient fill
    SHIMMER_ALPHA = 0.35
    SHIMMER_WIDTH = 0.3    # of the trough
    PULSE_LOW = 0.55       # the fill's opacity at the bottom of a pulse

    def __init__(self, look, fraction, animate=True, clock=time.monotonic):
        super().__init__()
        self.look = look
        self.fraction = min(max(fraction, 0.0), 1.0)
        self.colors = [rgba(c) or rgba('#ffffff') for c in look['colors']]
        self.background = rgba(look['background'])
        self.clock = clock
        self.set_size_request(-1, round(look['height']))
        self.set_hexpand(True)
        context = self.get_style_context()
        context.add_class('styled-progress')
        context.add_class(f"fill-{look['fill']}")
        self.timer = None
        self.animating = animate and look['animation'] != 'none' and 0 < self.fraction < 1   # empty, full: still
        if self.animating:
            context.add_class(f"animation-{look['animation']}")
            self.connect('map', self.start)
            self.connect('unmap', self.stop)
            self.connect('destroy', self.stop)
        self.connect('draw', self.on_draw)

    def get_fraction(self):
        return self.fraction

    def start(self, _widget):
        if self.timer is None:
            self.timer = GLib.timeout_add(self.FRAME_MS, self.on_frame)

    def on_frame(self):
        self.queue_draw()
        return GLib.SOURCE_CONTINUE

    def stop(self, _widget):
        if self.timer is not None:
            GLib.source_remove(self.timer)
            self.timer = None

    def rounded(self, cr, width, height):
        radius = min(self.look['radius'], height / 2, width / 2)
        if radius <= 0:
            cr.rectangle(0, 0, width, height)
            return
        cr.new_sub_path()
        cr.arc(width - radius, radius, radius, -math.pi / 2, 0)
        cr.arc(width - radius, height - radius, radius, 0, math.pi / 2)
        cr.arc(radius, height - radius, radius, math.pi / 2, math.pi)
        cr.arc(radius, radius, radius, math.pi, 3 * math.pi / 2)
        cr.close_path()

    def fill_source(self, width):
        if self.look['fill'] == 'gradient':
            gradient = cairo.LinearGradient(0, 0, width, 0)
            last = len(self.colors) - 1
            for index, color in enumerate(self.colors):
                gradient.add_color_stop_rgba(index / last, color.red, color.green, color.blue, color.alpha)
            return gradient
        color = self.colors[0]
        return cairo.SolidPattern(color.red, color.green, color.blue, color.alpha)

    def stripes(self, cr, width, height, alpha, offset):
        """Diagonal light stripes over the clip, shifted OFFSET px (one period: twice the height)."""
        period = max(height, 3) * 2
        cr.set_source_rgba(1, 1, 1, alpha)
        x = -period * 2 + (offset % period)
        while x < width + period:
            cr.move_to(x, height)
            cr.line_to(x + period / 2, height)
            cr.line_to(x + period / 2 + height, 0)
            cr.line_to(x + height, 0)
            cr.close_path()
            x += period
        cr.fill()

    def on_draw(self, _widget, cr):
        width, height = self.get_allocated_width(), self.get_allocated_height()
        animation = self.look['animation'] if self.animating else 'none'
        phase = animation_phase(self.clock()) if animation != 'none' else 0.0
        self.rounded(cr, width, height)
        cr.clip()
        if self.background is not None and self.background.alpha > 0:
            Gdk.cairo_set_source_rgba(cr, self.background)
            cr.paint()
        filled = width * self.fraction
        if filled <= 0:
            return False
        self.rounded(cr, filled, height)         # its end rounded as the trough's are
        cr.clip()
        cr.set_source(self.fill_source(width))
        if animation == 'pulse':     # from full to PULSE_LOW and back, smoothly
            cr.paint_with_alpha(1 - (1 - self.PULSE_LOW) * (1 - math.cos(2 * math.pi * phase)) / 2)
        else:
            cr.paint()
        period = max(height, 3) * 2
        if self.look['fill'] == 'striped':
            self.stripes(cr, filled, height, self.STRIPE_ALPHA, period * phase if animation == 'flow' else 0)
        elif animation == 'flow':
            self.stripes(cr, filled, height, self.FLOW_ALPHA, period * phase)
        if animation == 'shimmer':   # a light band sweeping across the trough, seen where it is filled
            band = width * self.SHIMMER_WIDTH
            left = -band + (width + band) * phase
            shine = cairo.LinearGradient(left, 0, left + band, 0)
            shine.add_color_stop_rgba(0, 1, 1, 1, 0)
            shine.add_color_stop_rgba(0.5, 1, 1, 1, self.SHIMMER_ALPHA)
            shine.add_color_stop_rgba(1, 1, 1, 1, 0)
            cr.set_source(shine)
            cr.paint()
        return False


def line_spacing(value):
    """Px between the lines of a label from a style's `line-spacing` (2, '2px'); 0 when unset or invalid."""
    try:
        return max(int(float(str(value or 0).removesuffix('px'))), 0)
    except (ValueError, OverflowError):
        return 0


def all_widgets(widget):
    yield widget
    for child in widget.get_children() if isinstance(widget, Gtk.Container) else ():
        yield from all_widgets(child)


def content_width(widget, width):
    """The width WIDGET's children get when its toplevel is WIDTH px wide: less each ancestor's padding and
    border, and each one's margins below the toplevel (a box adds nothing across its orientation)."""
    chain = []
    while widget is not None:
        chain.append(widget)
        widget = widget.get_parent()
    for depth, ancestor in enumerate(reversed(chain)):
        context = ancestor.get_style_context()
        state = context.get_state()
        if depth:
            margin = context.get_margin(state)
            width -= margin.left + margin.right + ancestor.get_margin_start() + ancestor.get_margin_end()
        padding, border = context.get_padding(state), context.get_border(state)
        width -= padding.left + padding.right + border.left + border.right
    return width


def split_last_line(body, mode):
    """(BODY without its last line, that line); ('', BODY) for one line, (BODY, '') when a tag spans the break."""
    head, _newline, last = body.rpartition('\n')
    if head and mode != 'plain' and (markup_error(head, mode) or markup_error(last, mode)) \
            and not markup_error(body, mode):
        return body, ''
    return head, last


class SpacedLabel(Gtk.Label):
    """A label with SPACING px between its lines (wrapped or not), drawn as a gap: Pango's line_height
    attribute grows each span's background along with the line, so wrapped chips still touch. The spacing
    is the layout's, but GTK3 rebuilds a wrapped label's layout on each height request, so it is set again
    before drawing, and the requested height adds it once per line break."""

    def __init__(self, spacing):
        super().__init__()
        self.spacing = spacing

    def extra_height(self, width):
        """The spacing the lines of this label at WIDTH (px, with padding and border; -1: unwrapped) add."""
        layout = self.get_layout().copy()
        if width >= 0:
            context = self.get_style_context()
            state = context.get_state()
            pad, border = context.get_padding(state), context.get_border(state)
            inner = width - pad.left - pad.right - border.left - border.right
            layout.set_width(max(inner, 1) * Pango.SCALE)
        layout.set_spacing(0)
        return (layout.get_line_count() - 1) * self.spacing

    def do_get_preferred_height_and_baseline_for_width(self, width):
        size = Gtk.Label.do_get_preferred_height_and_baseline_for_width(self, width)
        extra = self.extra_height(width)
        return (size.minimum_height + extra, size.natural_height + extra,
                size.minimum_baseline, size.natural_baseline)

    def do_get_preferred_height(self):
        minimum, natural = Gtk.Label.do_get_preferred_height(self)
        extra = self.extra_height(-1)
        return minimum + extra, natural + extra

    def do_draw(self, cr):
        self.get_layout().set_spacing(self.spacing * Pango.SCALE)
        return Gtk.Label.do_draw(self, cr)


def nid_of(key):
    """The notification a window belongs to: its KEY is the id, or (id, n) for the one on its nth other monitor
    (position.monitor: all)."""
    return key[0] if isinstance(key, tuple) else key


def on_all_monitors(position):
    return str(position.get('monitor')).strip().lower() == ALL_MONITORS


class GtkRenderer:
    def __init__(self, manager, log):
        ok, _argv = Gtk.init_check(sys.argv)
        if not ok:
            raise RuntimeError('no X display (is DISPLAY set?)')
        self.manager = manager
        self.log = log
        self.link_clicked = None   # the event time of the last link click, which must not dismiss
        self.action_labels = {}    # label -> (notification id, [(action key, start, end)]): its action links
        self.hand = None           # the pointer cursor shown over an action link
        self.missing_seen = SeenOnce()  # icons, pictures and monitors that were not there: warned once
        self.measured = None       # (notification, window) built by fits() for show()
        self.fades = {}            # window -> its running fade's GLib source
        self.bodies = {}           # notification id -> (body label, max-lines) when its body is capped
        self.timeout_bars = {}     # notification id -> (TimeoutBar, timeout ms, tick source)
        self.waiting_labels = {}   # notification id -> its header's +N label
        self.expanded = set()      # ids whose capped body is shown in full while hovered
        self.entered = {}          # id -> (x, y) where the pointer entered its popup; held once it moves
        self.fade_out = {}         # notification id -> its fade.out (ms), from its own settings
        self.screen = Gdk.Screen.get_default()
        self.visual = self.screen.get_rgba_visual()
        if self.visual is None or not self.screen.is_composited():
            log.warn('no compositor: notifications are opaque and have no shadow')
        self.provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(self.screen, self.provider,
                                                 Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        self.styles = {}     # scope class -> css
        self.batching = 0    # inside batch_styles(): new scopes wait for one load at its end
        self.styles_pending = False
        self.window_scopes = {}   # notification id -> the scope class its window uses
        # by id; what is per window (these, bodies, timeout_bars, expanded...) has (id, n) for the copies on other
        # monitors (nid_of())
        self.windows = {}    # id -> Gtk.Window
        self.areas = {}      # stack -> the work areas it is on (one, but for all monitors); chosen when it opens
        # displayd (xrandr) changing the layout: lay out again on the new geometry
        self.screen.connect('monitors-changed', self.on_monitors_changed)
        self.center = Center(self)
        self.progress_warned = set()   # bad progress style values, each logged once

    # -- styles ---------------------------------------------------------
    def style_for(self, n):
        try:
            preset = load_preset(n.settings.get('preset') or 'deadd')['style']
        except ConfigError as exc:                # the config's own preset, else deadd
            self.log.warn(str(exc))
            try:
                preset = load_preset(self.manager.config.settings.get('preset') or 'deadd')['style']
            except ConfigError:
                preset = load_preset('deadd')['style']
        style = resolve_style(preset, n.settings.get('style'))
        scope = style_class(style)
        if scope not in self.styles:
            self.styles[scope] = self.checked_css(build_css(style, scope), n)
            if self.batching:
                self.styles_pending = True
            else:
                self.load_css()
        return scope, style

    @contextlib.contextmanager
    def batch_styles(self):
        """Scopes added inside (the center's cards, built together) are loaded with one provider load at the
        end instead of one each."""
        self.batching += 1
        try:
            yield
        finally:
            self.batching -= 1
            if not self.batching and self.styles_pending:
                self.styles_pending = False
                self.load_css()

    def checked_css(self, css, n=None):
        """CSS when GTK parses it on its own, else '' (N keeps the theme's look) with the error logged: all
        scopes share one provider, so one bad value (a style typo such as `radius: 5 px`) would otherwise
        drop every popup's style."""
        try:
            Gtk.CssProvider().load_from_data(css.encode())
        except GLib.Error as exc:
            self.log.error(f'{f"#{n.id} " if n else "center: "}style CSS: {exc.message}; drawn without its style')
            return ''
        return css

    STYLE_SLACK = 8   # unused scopes kept before pruning, so a close does not reload the CSS each time

    def prune_styles(self):
        """Drop the CSS of styles no open window (or the center) uses. Distinct styles pile up when
        senders vary them per notification (dunst color hints); each one made the whole provider
        larger. Pruning reloads it once, so it waits until STYLE_SLACK unused ones gathered."""
        used = set(self.window_scopes.values())
        built = getattr(self.center, 'built', None)
        if built:
            used.add(built[0])
        if getattr(self.center, 'visible', False):
            used |= self.center.card_scopes          # the open center's history cards
        unused = [scope for scope in self.styles if scope not in used]
        if len(unused) > self.STYLE_SLACK:
            for scope in unused:
                del self.styles[scope]
            self.load_css()

    def screen_locked(self, _arg=None):
        """The screen locked (lock.pause): the center goes, as the popups did."""
        if self.center.visible:
            self.center.hide()

    def load_css(self):
        try:
            self.provider.load_from_data('\n'.join(self.styles.values()).encode())
        except GLib.Error as exc:
            self.log.error(f'style CSS: {exc.message}')

    def reload(self):
        self.styles = {}
        self.missing_seen.clear()      # a reload is when a fix to the config or the theme shows: warn again
        for nid in list(self.windows):
            n = self.manager.active.get(nid)
            if n:
                self.update(n)
        self.center.reload()           # its styles went with the rest

    # -- windows --------------------------------------------------------
    def fits(self, n):
        """Whether N's window fits in the work area below (or above) the ones on screen. It is built
        now, unshown, to measure it, and show() uses it. The first one always fits, so a very tall
        notification still shows."""
        self.discard_measured()
        active = self.manager.active
        shown = [w for nid, w in self.windows.items() if nid in self.manager.displayed and nid != n.id
                 and nid in active and active[nid].stack == n.stack]
        if not shown:
            return True
        window = self.new_window(n)
        self.measured = (n, window)
        position = n.settings.get('position') or self.manager.config.settings['position']
        margin = position.get('margin', [30, 5])
        margin_v = margin if isinstance(margin, (int, float)) else margin[0]
        gap = int(position.get('gap', 10))
        height = min(area.height for area in self.areas.get(n.stack) or self.stack_areas(position))
        edge, at_y = margin_v, position.get('y')
        if at_y is not None:
            margin_v, edge = abs(at_y), 0
        used = margin_v + sum(self.window_height(w) + gap for w in shown)
        if used + self.window_height(window) + edge <= height:
            return True
        self.discard_measured()                # it waits; it is built again when there is room
        return False

    @staticmethod
    def window_height(window):
        return window.get_preferred_size()[1].height

    def discard_measured(self):
        if self.measured is not None:
            n, window = self.measured
            if n.id not in self.windows:
                self.window_scopes.pop(n.id, None)
                self.waiting_labels.pop(n.id, None)
                self.bodies.pop(n.id, None)
                self.stop_timeout_bar(n.id)
            window.destroy()
            self.measured = None

    def new_window(self, n, key=None):
        """N's popup, not shown yet; KEY: (id, n) for a copy on another monitor."""
        key = n.id if key is None else key
        window = Gtk.Window(type=Gtk.WindowType.POPUP)
        window.set_title('notifyd')
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            window.set_wmclass('notifyd', 'Notifyd')
        window.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        window.set_accept_focus(False)
        window.set_app_paintable(True)
        if self.visual is not None:
            window.set_visual(self.visual)
        window.get_style_context().add_class('notifyd')
        # leaving straight from a button (its own input window, a sibling of the event box) sends the
        # event box nothing: only the toplevel sees that leave
        window.add_events(Gdk.EventMask.LEAVE_NOTIFY_MASK)
        window.connect('leave-notify-event', self.on_leave, key)
        self.fill(window, n, key)
        window.get_child().show_all()          # measurable before the window itself is shown
        return window

    def show(self, n):
        if self.measured is not None and self.measured[0] is n:
            window, self.measured = self.measured[1], None
        else:
            self.discard_measured()
            window = self.new_window(n)
        self.open_window(n, n.id, window)
        self.follow_monitors(n)
        self.layout()

    def open_window(self, n, key, window):
        self.windows[key] = window
        self.fade_out[key] = (n.settings.get('fade') or {}).get('out') or 0   # a rule's fade.out counts
        fade_in = (n.settings.get('fade') or {}).get('in') or 0
        if fade_in:
            window.set_opacity(0)
        window.show_all()
        if fade_in:
            self.fade(window, 0.0, 1.0, fade_in)

    def copies(self, nid):
        """The keys of NID's windows on monitors but its first."""
        return [key for key in self.windows if isinstance(key, tuple) and key[0] == nid]

    def follow_monitors(self, n):
        """position.monitor: all: N has a window on each monitor there is now."""
        position = n.settings.get('position') or self.manager.config.settings['position']
        count = len(self.stack_areas(position)) if on_all_monitors(position) else 1
        wanted = [(n.id, number) for number in range(1, count)]
        for key in self.copies(n.id):
            if key not in wanted:
                self.close_window(key)
        for key in wanted:
            if key not in self.windows:
                self.open_window(n, key, self.new_window(n, key))

    def update(self, n):
        if n.id not in self.windows:
            self.show(n)
            return
        expanded = [key for key in (n.id, *self.copies(n.id)) if key in self.expanded]   # fill() forgets it
        for key in (n.id, *self.copies(n.id)):
            window = self.windows[key]
            child = window.get_child()
            if child:
                window.remove(child)
                child.destroy()
            self.fill(window, n, key)
            self.fade_out[key] = (n.settings.get('fade') or {}).get('out') or 0
            window.show_all()
            window.resize(1, 1)   # shrink to the new content
        self.follow_monitors(n)
        self.layout()
        for key in expanded if n.id in self.manager.hovered else ():
            self.expand(key, True)                # under the pointer: the new body shows in full too

    def close(self, nid):
        for key in (*self.copies(nid), nid):
            self.close_window(key)
        self.prune_styles()
        self.layout()

    def close_window(self, key):
        window = self.windows.pop(key, None)
        fade_out = self.fade_out.pop(key, 0)
        self.window_scopes.pop(key, None)
        self.waiting_labels.pop(key, None)
        self.stop_timeout_bar(key)
        self.bodies.pop(key, None)
        self.expanded.discard(key)
        self.entered.pop(key, None)
        if window is not None:
            if fade_out and window.get_visible():
                self.fade(window, window.get_opacity(), 0.0, fade_out, then=window.destroy)
            else:
                self.stop_fade(window)         # a fade-in must not touch it once it is destroyed
                window.destroy()

    def fade(self, window, start, end, ms, then=None):
        """Opacity from START to END over MS (about 60 steps a second), then THEN(). A new fade of the
        same window replaces the running one (a close during the fade-in fades out from where it is)."""
        self.stop_fade(window)
        steps = max(int(ms / 16), 1)
        state = {'step': 0}

        def tick():
            state['step'] += 1
            window.set_opacity(start + (end - start) * state['step'] / steps)
            if state['step'] >= steps:
                self.fades.pop(window, None)
                if then:
                    then()
                return False
            return True
        self.fades[window] = GLib.timeout_add(16, tick)

    def stop_fade(self, window):
        source = self.fades.pop(window, None)
        if source is not None:
            GLib.source_remove(source)

    @staticmethod
    def event_time():
        """The X time of the click or key being handled; 0 when it is none."""
        return Gtk.get_current_event_time()

    def on_monitors_changed(self, _screen):
        self.areas.clear()
        self.log.info('monitors changed; placing notifications again')
        for nid in list(self.manager.displayed):
            if nid in self.windows and nid in self.manager.active:
                self.follow_monitors(self.manager.active[nid])
        self.layout()
        if self.center.visible:                   # the open center too, on the monitor it belongs on now
            self.center.place()

    def fill(self, window, n, key):
        self.bodies.pop(key, None)
        self.expanded.discard(key)
        settings = n.settings
        scope, style = self.style_for(n)
        context = window.get_style_context()
        for name in [c for c in context.list_classes() if c.startswith('nd-')]:
            context.remove_class(name)
        context.add_class(scope)
        self.window_scopes[key] = scope
        if key == n.id:                            # a screen reader says it once
            self.announce(window, n)

        events = Gtk.EventBox()
        events.set_visible_window(False)
        events.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
                          | Gdk.EventMask.BUTTON_RELEASE_MASK | Gdk.EventMask.POINTER_MOTION_MASK)
        events.connect('motion-notify-event', self.on_motion)
        events.connect('motion-notify-event', self.on_popup_motion, key)
        events.connect('enter-notify-event', self.on_enter, key)
        events.connect('leave-notify-event', self.on_leave, key)
        events.connect('button-release-event', self.on_click, n.id)
        card, parts = self.build_card(n, style)
        events.add(card)
        waiting = self.label('', 'waiting', wrap=False)    # +N on the last popup while some wait
        waiting.set_no_show_all(True)
        parts['header'].pack_end(waiting, False, False, 0)
        if parts['header'].get_parent() is None:
            card.pack_start(parts['header'], False, False, 0)
            card.reorder_child(parts['header'], 0)
        self.waiting_labels[key] = waiting
        if parts['body'] is not None and parts['body'][1]:
            self.bodies[key] = parts['body']             # hovering shows the rest (expand)
        for button in parts['buttons'].get_children() if parts['buttons'] is not None else ():
            # GTK tells only the button of a pointer that comes straight onto it; the popup is held then too
            button.add_events(Gdk.EventMask.POINTER_MOTION_MASK)
            button.connect('enter-notify-event', self.on_enter, key)
        self.stop_timeout_bar(key)
        if settings.get('timeout-bar') and n.timeout > 0:
            look = {**TIMEOUT_BAR_DEFAULTS, **(style.get('timeout-bar') or {})}
            bar = TimeoutBar(look['color'], look['background'], look['height'])
            bar.set_margin_top(6)
            card.pack_end(bar, False, False, 0)
            pixels = max(int(settings.get('width') or 350) * self.scale(), 1)
            every = min(max(n.timeout // pixels, TIMEOUT_BAR_TICK), TIMEOUT_BAR_SLOWEST)
            self.timeout_bars[key] = (bar, n.timeout, GLib.timeout_add(every, self.tick_timeout_bar, key))
            self.tick_timeout_bar(key)
        window.add(events)
        if parts['wrap'] is not None and not parts['wrap']['done']:
            window.get_child().show_all()          # measured as shown
            self.wrap_auto(parts, int(n.settings.get('width') or 350))
        self.size(window, n, parts, key)

    def size(self, window, n, parts, key):
        """WINDOW's size from N's width or max-width and height or max-height."""
        settings = n.settings
        most, height = (int(settings.get(key) or 0) for key in ('max-width', 'height'))
        limit = int(settings.get('max-height') or 0)
        height = min(height, limit) if height and limit else height
        limit = height or limit
        window.get_child().show_all()              # hidden widgets have no size
        width = int(settings.get('width') or 350)
        window.set_size_request(-1, -1)            # an update: not at least as wide as before
        if most:
            # labels that wrap ask for next to no width: measured with all they would like to have
            labels = [w for w in all_widgets(window) if isinstance(w, Gtk.Label) and w.get_max_width_chars() == 1]
            smallest = [label.get_width_chars() for label in labels]
            for label in labels:
                label.set_max_width_chars(-1)
                label.set_width_chars(-1)
            width = min(most, window.get_preferred_width()[1])
            for label, chars in zip(labels, smallest, strict=True):
                label.set_max_width_chars(1)
                label.set_width_chars(chars)
        if window.get_child().get_preferred_width()[0] > width:     # too narrow for LABEL_CHARS beside a picture
            for label in all_widgets(window):
                if isinstance(label, Gtk.Label) and label.get_width_chars() == LABEL_CHARS:
                    label.set_width_chars(-1)
        window.set_size_request(width, height or -1)
        window.set_default_size(width, height or -1)
        if limit:
            self.limit_height(window, key, parts, width, limit)

    def limit_height(self, window, key, parts, width, limit):
        """Cut the body of KEY's window, a line at a time, until WINDOW is at most LIMIT px tall; hovering shows
        all of it. A popup whose title, picture and buttons alone need more is as tall as they are."""
        def tall():
            return window.get_child().get_preferred_height_for_width(width)[1] > limit
        if parts['body'] is None or not tall():
            return
        body, _lines, full, _capped = parts['body']
        # no more lines than fit in LIMIT, whatever the font
        line = max(body.create_pango_layout('X').get_pixel_size()[1], 1)
        body.set_ellipsize(Pango.EllipsizeMode.END)
        for lines in range(max(limit // line, 1), 0, -1):
            capped = cap_lines(full, lines)
            self.set_markup(body, capped or full)
            body.set_lines(lines)
            self.bodies[key] = (body, lines, full, capped)
            if not tall():
                break

    def progress_bar(self, n, style, animate):
        """N's progress bar: the toolkit's own when it is plain (CSS draws it), else a StyledProgressBar,
        moving only when ANIMATE (popups; the center's cards stay still)."""
        look = progress_look(style)
        for problem in look['problems']:
            if problem not in self.progress_warned:
                self.progress_warned.add(problem)
                self.log.warn(f'#{n.id} style {problem}; drawn as if unset')
        if plain_progress(look):
            bar = Gtk.ProgressBar()
            bar.set_fraction(n.progress / 100)
        else:
            bar = StyledProgressBar(look, n.progress / 100, animate=animate)
        bar.set_margin_top(4)
        return bar

    def build_card(self, n, style, body_lines=None, header_end=None, actions=True, reply=None, animate=True,
                   time_text=None):
        """N's card, the same in a popup and in the center: header (icon, app, count, time, markup
        flag, HEADER_END such as the center's close button), picture, title, body capped at
        BODY_LINES (default: its max-lines; 0 for all of it), progress and action buttons. TIME_TEXT: what it
        says in place of when it came as time-format writes it.
        Returns (card, {'header': box, 'body': (label, lines, full, capped) or None, 'buttons': box or None, ...})."""
        settings = n.settings
        hide = set(settings.get('hide') or [])
        classes = style.get('classes') or {}
        mode = settings.get('markup', 'full')
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card_context = card.get_style_context()
        card_context.add_class('notification')
        card_context.add_class(n.urgency_name)
        if settings.get('class'):
            card_context.add_class(str(settings['class']))
        # image: image-data, image-path, a rule's image.path, else an app icon that is a file
        image_settings = settings.get('image') or {}
        scale = self.scale()
        image_size = int(image_settings.get('size') or 0) * scale      # device pixels, drawn at SCALE
        icon_settings = settings.get('icon') or {}
        icon_source = icon_settings.get('name') or n.app_icon or desktop_icon(n.desktop_entry)
        icon_what = ('icon (icon.name setting)' if icon_settings.get('name') else 'app icon' if n.app_icon
                     else f'icon of {n.desktop_entry}.desktop')
        picture = None
        if 'image' not in hide:
            if image_settings.get('path'):
                picture = self.picture(n, image_settings['path'], image_size, 'image (image.path setting)',
                                       enlarge=scale)
            for hint in IMAGE_HINTS:
                if picture is None and isinstance(n.hints.get(hint), tuple):
                    picture = self.image_from_data(n, hint, image_size)
            for hint in IMAGE_PATH_HINTS:
                if picture is None and n.hints.get(hint):
                    picture = self.picture(n, str(n.hints[hint]), image_size, f'image ({hint} hint)',
                                           enlarge=scale)
            if picture is None and file_path(icon_source):
                picture = load_pixbuf(icon_source, image_size, rgba(self.text_color(n, style)), enlarge=scale)
                icon_source = None
            if picture is None and isinstance(n.hints.get('icon_data'), tuple):
                picture = self.image_from_data(n, 'icon_data', image_size)
            if picture is not None:
                picture = self.visible_picture(n, picture, style)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.get_style_context().add_class('header')
        if 'app-icon' not in hide:
            icon = self.picture(n, icon_source, int(icon_settings.get('size') or 0) * scale, icon_what,
                                rgba(self.text_color(n, style))) if icon_source else None
            if icon is not None:
                widget = self.picture_widget(icon, scale)
                widget.get_style_context().add_class('appicon')
                header.pack_start(widget, False, False, 0)
        if 'app-name' not in hide and n.app:
            header.pack_start(self.label(GLib.markup_escape_text(n.app), 'appname', wrap=False), True, True, 0)
        if n.duplicates > 1:
            header.pack_start(self.label(f'×{n.duplicates}', 'count', wrap=False), False, False, 0)
        when = None
        if 'time' not in hide:
            if time_text is None:
                time_text = time.strftime(settings.get('time-format') or '%H:%M', time.localtime(n.received))
            when = self.label(GLib.markup_escape_text(time_text), 'time', wrap=False)
            header.pack_end(when, False, False, 0)
        title_end = (n.title_end or None) if 'title' not in hide else None
        body_end = (n.body_end or None) if 'body' not in hide else None
        caption = (n.image_caption or None) if picture is not None else None
        flag = self.markup_flag(n.summary, n.body, mode, classes, title_end, body_end, caption)
        if flag is not None:
            header.pack_end(flag, False, False, 0)
        if header_end is not None:
            header.pack_end(header_end, False, False, 0)
        if header.get_children():
            card.pack_start(header, False, False, 0)

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        content.get_style_context().add_class('content')
        image = None
        link_nid = n.id if actions else None     # a closed card in the center has no actions to invoke
        if picture is not None:
            image = self.picture_widget(picture, scale)
            image.get_style_context().add_class('image')
            if caption is not None:
                image = self.captioned(image, caption, mode, classes, link_nid)
            image.set_valign(Gtk.Align.START)
            image.set_margin_end(int(image_settings.get('margin-right', 0)) + 12)
            content.pack_start(image, False, False, 0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titled = 'title' not in hide and bool(n.summary)
        if titled:
            title = self.label(prepare(n.summary, mode, classes), 'title', nid=link_nid)
            title_lines = int((settings.get('title') or {}).get('max-lines') or 0)
            if title_lines:
                title.set_lines(title_lines)
                title.set_ellipsize(Pango.EllipsizeMode.END)
            if title_end is None:
                text.pack_start(title, False, False, 0)
            else:
                row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
                row.get_style_context().add_class('title-row')
                end = self.label(prepare(title_end, mode, classes), 'title-end', wrap=False, nid=link_nid)
                self.cap_end(end, settings)
                for part in (title, end):
                    part.set_valign(Gtk.Align.BASELINE)
                row.pack_start(title, True, True, 0)
                row.pack_end(end, False, False, 0)
                text.pack_start(row, False, False, 0)
        body_part = None
        body_text, last = split_last_line(n.body, mode) if body_end is not None else (n.body, '')
        if 'body' not in hide and n.body:
            full = prepare(body_text, mode, classes) if body_text else ''
            lines = int((settings.get('body') or {}).get('max-lines') or 0) if body_lines is None else body_lines
            capped = cap_lines(full, lines)
            spacing = line_spacing((style.get('body') or {}).get('line-spacing'))
            if full:
                body = self.label(capped or full, 'body', nid=link_nid, spacing=spacing)
                if lines:
                    body.set_lines(lines)         # a long paragraph: Pango caps it (per paragraph)
                    body.set_ellipsize(Pango.EllipsizeMode.END)
                body_part = (body, lines, full, capped)
                text.pack_start(body, False, False, 0)
        last_row = None
        if body_end is not None:
            last_row = self.last_line(last, body_end, mode, classes, link_nid, settings)
            text.pack_start(last_row, False, False, 0)
        if 'progress' not in hide and n.progress is not None:
            text.pack_start(self.progress_bar(n, style, animate), False, False, 0)
        content.pack_start(text, True, True, 0)
        card.pack_start(content, False, False, 0)
        wrap = image_settings.get('wrap') if image is not None else False
        wrapping = None
        if wrap and (body_part is not None or last_row is not None):
            wrapping = {'wrap': wrap, 'card': card, 'content': content, 'text': text, 'image': image,
                        'titled': titled, 'last_row': last_row, 'done': False}

        buttons = [(key, label) for key, label in n.actions if key != 'default'] if actions else []
        row = None
        reply_entry = None
        if reply is not None and n.can_reply and 'actions' not in hide:
            # in the center: a text field takes the reply in place of its button
            buttons = [(key, label) for key, label in buttons if key != REPLY_ACTION]
            reply_entry, row = self.reply_row(n, reply)
            card.pack_end(row, False, False, 0)
        if buttons and 'actions' not in hide:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6, homogeneous=True)
            row.set_margin_top(8)
            theme = Gtk.IconTheme.get_default()
            for key, label in buttons[:MAX_BUTTONS]:
                if n.action_icons and theme is not None and theme.has_icon(key):
                    # spec: with action-icons the key names an icon; the label is its tooltip (and name)
                    button = Gtk.Button.new_from_icon_name(key, Gtk.IconSize.BUTTON)
                    button.set_tooltip_text(label)
                    button.get_style_context().add_class('action-icon')
                else:
                    button = Gtk.Button(label=label or ('Reply' if key == REPLY_ACTION else key))
                button.connect('clicked', lambda _b, k=key, nid=n.id: self.manager.invoke(nid, k))
                row.pack_start(button, True, True, 0)
            self.cap_buttons(row, settings)
            card.pack_start(row, False, False, 0)
        parts = {'header': header, 'body': body_part, 'reply': reply_entry, 'buttons': row, 'wrap': wrapping,
                 'time': when}
        if wrapping is not None and wrap != 'auto':     # line WRAP on, under the picture (the title is line 1)
            self.wrap_under(parts, wrap - 1 - int(titled))
        return card, parts

    @staticmethod
    def body_line_count(parts):
        """How many lines the card's body shows: its label's paragraphs, and the last-line row."""
        body, wrapping = parts['body'], parts['wrap']
        shown = 0
        if body is not None:
            _label, _lines, full, capped = body
            shown = (capped or full).count('\n') + 1
        return shown + (wrapping['last_row'] is not None)

    def wrap_under(self, parts, beside):
        """Keep the first BESIDE body lines next to the picture and put the rest, with the last-line row and
        the progress bar after them, in a full-width box under it. Whole lines move: one that starts beside
        the picture stays there. parts['body'] becomes the part under it (max-lines and hovering act there)."""
        wrapping = parts['wrap']
        if wrapping is None or wrapping['done']:
            return
        wrapping['done'] = True
        beside = max(beside, 0)
        if beside >= self.body_line_count(parts):
            return
        text, card = wrapping['text'], wrapping['card']
        below = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=text.get_spacing())
        below.get_style_context().add_class('below-image')
        moving = []
        body = parts['body']
        if body is not None:
            label, lines, full, capped = body
            shown = capped or full
            head, tail = split_at_line(shown, beside)
            moving = text.get_children()[text.get_children().index(label) + 1:]
            if tail:
                under = self.label(tail, 'body', nid=label.link_nid, spacing=getattr(label, 'spacing', 0))
                rest_lines = max(lines - beside, 1) if lines else 0
                full_tail = split_at_line(full, beside)[1] if capped is not None else tail
                if rest_lines:
                    under.set_lines(rest_lines)
                    under.set_ellipsize(Pango.EllipsizeMode.END)
                parts['body'] = (under, rest_lines, full_tail, tail if capped is not None else None)
                below.pack_start(under, False, False, 0)
                if head:
                    self.set_markup(label, head)
                    label.set_lines(-1)
                    label.set_ellipsize(Pango.EllipsizeMode.NONE)
                else:
                    text.remove(label)
            # else every line of the label stays: only the last-line row (and the bar) go under it
        else:
            moving = text.get_children()[text.get_children().index(wrapping['last_row']):]
        for widget in moving:
            text.remove(widget)
            below.pack_start(widget, False, False, 0)
        card.pack_start(below, False, False, 0)
        card.reorder_child(below, card.get_children().index(wrapping['content']) + 1)
        if text.get_visible():                    # split after it was shown (auto): show what moved too
            below.show_all()
        wrapping['below'] = below

    def wrap_auto(self, parts, width):
        """image.wrap: auto: the body lines that start below the picture's bottom go under it, measured in
        the card as it is placed, WIDTH px wide at its toplevel. Its widgets must be shown."""
        wrapping = parts.get('wrap')
        if wrapping is None or wrapping['done'] or wrapping['wrap'] != 'auto':
            return
        text, image = wrapping['text'], wrapping['image']
        image_height = image.get_preferred_height()[1] + image.get_margin_top() + image.get_margin_bottom()
        column = content_width(wrapping['content'], width) - image.get_preferred_width()[1] \
            - image.get_margin_start() - image.get_margin_end()
        column = max(column, 1)
        total = self.body_line_count(parts)
        body = parts['body']
        label = body[0] if body is not None else None
        shown = (body[3] or body[2]) if body is not None else ''
        after = text.get_children()[text.get_children().index(label) + 1:] if label is not None else \
            text.get_children()[text.get_children().index(wrapping['last_row']):]
        visible = [(w, w.get_visible()) for w in after]
        spacing = text.get_spacing()
        beside = total
        try:
            for w, _was in visible:
                w.hide()
            for line in range(total):
                # where LINE starts: the column with the lines before it, and the gap to the next child
                if label is not None and 0 < line <= shown.count('\n') + 1:
                    self.set_markup(label, split_at_line(shown, line)[0])
                    label.show()
                    top = text.get_preferred_height_for_width(column)[1]
                    if line == shown.count('\n') + 1:      # the last-line row follows the label
                        top += spacing
                elif line == 0:
                    if label is not None:
                        label.hide()
                    top = text.get_preferred_height_for_width(column)[1]
                    top += spacing if top else 0
                else:
                    top = text.get_preferred_height_for_width(column)[1] + spacing
                if top >= image_height:
                    beside = line
                    break
        finally:
            if label is not None:
                self.set_markup(label, shown)
                label.show()
            for w, was in visible:
                w.set_visible(was)
        self.wrap_under(parts, beside)

    def cap_buttons(self, row, settings):
        """ROW of action buttons, at most twice as wide as the popup: cut labels have a tooltip."""
        most = 2 * int(settings.get('max-width') or settings.get('width') or 350)
        row.show_all()                             # hidden widgets have no size
        if row.get_preferred_width()[1] <= most:
            return
        for button in row.get_children():
            label = button.get_child()
            if isinstance(label, Gtk.Label):
                label.set_ellipsize(Pango.EllipsizeMode.END)
                button.set_tooltip_text(label.get_text())
        row.set_size_request(most, -1)

    def cap_end(self, label, settings):
        """LABEL, at the right end of the title or the body: whole, or cut to half the popup when it is longer."""
        label.set_xalign(1)
        label.set_ellipsize(Pango.EllipsizeMode.NONE)
        most = int(settings.get('max-width') or settings.get('width') or 350) // 2
        label.show()                               # a hidden widget has no size
        wide = label.get_preferred_width()[1]
        if wide > most:
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(max(len(label.get_text()) * most // wide, 1))

    def captioned(self, image, caption, mode, classes, nid):
        """IMAGE with CAPTION centered under it, cut to the picture's width so the text beside keeps its room."""
        column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        label = self.label(prepare(caption, mode, classes), 'image-caption', wrap=False, nid=nid)
        label.set_ellipsize(Pango.EllipsizeMode.NONE)
        label.set_justify(Gtk.Justification.CENTER)
        label.set_halign(Gtk.Align.CENTER)
        for widget in (image, label):
            widget.show()                          # a hidden widget has no size
            column.pack_start(widget, False, False, 0)
        most = image.get_preferred_width()[1]
        if label.get_preferred_width()[1] > most:
            label.set_halign(Gtk.Align.FILL)
            label.set_xalign(0.5)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(1)           # it asks for next to nothing, and gets the picture's width
        return column

    def last_line(self, text, end, mode, classes, nid, settings):
        """The body's last line TEXT (cut in the middle, as a path reads best) with END at its right end."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.get_style_context().add_class('body-row')
        line = self.label(prepare(text, mode, classes), 'body', wrap=False, nid=nid)
        line.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        line.set_max_width_chars(1)
        row.pack_start(line, True, True, 0)
        right = self.label(prepare(end, mode, classes), 'body-end', wrap=False, nid=nid)
        self.cap_end(right, settings)
        row.pack_end(right, False, False, 0)
        return row

    def reply_row(self, n, submit):
        """A text field and a send button for N's inline reply; SUBMIT(nid, text) sends it (Enter too).
        The sender may name both: x-kde-reply-placeholder-text, x-kde-reply-submit-button-text."""
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        row.set_margin_top(8)
        row.get_style_context().add_class('reply')
        entry = Gtk.Entry()
        entry.set_placeholder_text(str(n.hints.get('x-kde-reply-placeholder-text') or n.action_label(REPLY_ACTION)
                                       or 'Reply'))
        entry.set_hexpand(True)
        send = Gtk.Button(label=str(n.hints.get('x-kde-reply-submit-button-text') or 'Send'))
        name = send.get_child()
        if len(name.get_text()) > REPLY_BUTTON_CHARS:
            name.set_ellipsize(Pango.EllipsizeMode.END)
            name.set_width_chars(REPLY_BUTTON_CHARS)
            name.set_max_width_chars(REPLY_BUTTON_CHARS)

        def go(*_args):
            text = entry.get_text()
            if text.strip():
                submit(n.id, text)
        entry.connect('activate', go)
        send.connect('clicked', go)
        row.pack_start(entry, True, True, 0)
        row.pack_start(send, False, False, 0)
        return entry, row

    @staticmethod
    def copy_text(text, clear_ms=0):
        """TEXT on the clipboard (and the primary selection, for a middle click). After CLEAR_MS (0: never)
        both are cleared if they still hold it, so a one-time code does not linger for a later paste;
        without clearing it is offered to a clipboard manager, so it outlives notifyd."""
        clipboards = [Gtk.Clipboard.get(selection) for selection in (Gdk.SELECTION_CLIPBOARD, Gdk.SELECTION_PRIMARY)]
        for clipboard in clipboards:
            clipboard.set_text(text, -1)
            if not clear_ms:
                clipboard.store()
        if clear_ms:
            def empty_if_still(clipboard, current):
                if current == text:                # what was copied since stays
                    clipboard.set_text('', -1)     # (not clear(): a clipboard manager may own it by now)

            def clear():
                for clipboard in clipboards:       # asked asynchronously: no nested main loop in a timer
                    clipboard.request_text(empty_if_still)
                return False
            GLib.timeout_add(clear_ms, clear)
        return True

    def start_reply(self, nid):
        """A popup's Reply: the center opens on that card with its text field focused (popups cannot
        take the keyboard)."""
        return self.center.reply_to(nid)


    def picture(self, n, source, size, what, color=None, enlarge=None):
        """load_pixbuf(SOURCE), with a warning (once per source per run) when SOURCE was given and does not
        load. WHAT says where it came from: 'image (image-path hint)', 'app icon', ..."""
        pixbuf = load_pixbuf(source, size, color, enlarge)
        if pixbuf is None and source and size > 0 and self.missing_seen.first(source):
            reason = why_missing(source, Gtk.IconTheme.get_default(), current_theme_name()) or 'could not be drawn'
            if 'icon theme' in reason:
                reason += '; `notifyd icons PATTERN` lists the theme\'s icons'
            self.log.warn(f'#{n.id} {what} {source!r}: {reason}')
        return pixbuf

    @staticmethod
    def announce(window, n):
        """Give N's popup WINDOW an accessible role, name and description, so a screen reader (Orca)
        announces it: a notification (an alert when critical), its summary and its body as text."""
        def text(value):
            return value if n.settings.get('markup', 'full') == 'plain' else plain_text(value or '')
        accessible = window.get_accessible()
        accessible.set_role(Atk.Role.ALERT if n.urgency_name == 'critical' else Atk.Role.NOTIFICATION)
        accessible.set_name(text(n.summary) or n.app or 'notification')
        accessible.set_description(text(n.body))

    def markup_flag(self, summary, body, mode, classes, title_end=None, body_end=None, caption=None):
        """A "markup error" label when SUMMARY, BODY, TITLE_END, BODY_END (the end hints) or the picture's
        CAPTION is invalid markup (shown as typed), else None."""
        parts = (('summary', summary), ('body', body), (TITLE_END_HINT, title_end), (BODY_END_HINT, body_end),
                 (IMAGE_CAPTION_HINT, caption))
        errors = [f'{part}: {error}' for part, text in parts
                  if (error := markup_error(text, mode, classes))]
        if not errors:
            return None
        flag = self.label('markup error', 'markup-error', wrap=False)
        flag.set_ellipsize(Pango.EllipsizeMode.NONE)
        flag.set_tooltip_text('\n'.join(errors) + '\nshown as typed')
        return flag

    def image_from_data(self, n, hint, size):
        """The pixbuf of N's image-data HINT, or None (with a warning) when it is malformed."""
        try:
            return pixbuf_from_data(n.hints[hint], size)
        except (GLib.Error, TypeError, ValueError) as exc:
            self.log.warn(f'#{n.id} {hint} not drawn: {getattr(exc, "message", None) or exc}')
            return None

    def on_link(self, _label, uri, nid=None):
        """A link in a label was clicked: `action:KEY` invokes the notification's own action KEY (on
        a card that can still act: NID is set), http(s) and mailto open, the rest is refused."""
        self.link_clicked = Gtk.get_current_event_time()
        key = action_link(uri)
        if key is not None:
            if nid is None or not self.manager.invoke(nid, key):
                self.log.warn(f'link {uri}: no such action on this notification')
            return True
        if not safe_link(uri):
            self.log.warn(f'link not opened (only http, https and mailto): {uri}')
            return True
        try:
            Gio.AppInfo.launch_default_for_uri(uri, None)
            self.log.info(f'opened {uri}')
        except GLib.Error as exc:
            self.log.warn(f'link {uri}: {exc.message}')
        return True

    def set_markup(self, label, markup):
        """MARKUP in LABEL (one of label()'s), its action links taken out and remembered."""
        markup, actions = split_action_links(markup)
        label.set_markup(markup)
        if actions and label.link_nid is not None:
            self.action_labels[label] = (label.link_nid, actions)
        else:
            self.action_labels.pop(label, None)

    def label(self, markup, css_class, wrap=True, nid=None, spacing=0):
        """A label of MARKUP; NID is the notification whose actions its `action:` links invoke. Those links
        are not GtkLabel links (drawn in the theme's link color and underlined, over the sender's styling):
        their text keeps the sender's look, and action_link_hit() finds a click on it. SPACING is px
        between its lines (SpacedLabel)."""
        label = SpacedLabel(spacing) if spacing else Gtk.Label()
        label.link_nid = nid
        # always: a body cut short may get its links only when it is expanded, and without this GTK opens any URI
        label.connect('activate-link', self.on_link, nid)
        label.connect('destroy', lambda widget: self.action_labels.pop(widget, None))
        self.set_markup(label, markup)
        label.set_xalign(0)
        if wrap:
            label.set_line_wrap(True)
            label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_max_width_chars(1)    # take the width the window gives, wrap within it
            label.set_width_chars(LABEL_CHARS)
            label.set_hexpand(True)
        else:
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_single_line_mode(True)
        label.get_style_context().add_class(css_class)
        return label

    def load_image(self, source, size, color=None):
        """A pixbuf from a path, file:// URI or icon name (no network), or None; COLOR is a CSS color
        for symbolic icons."""
        return load_pixbuf(source, size, rgba(color))

    def scale(self):
        """The scale factor of the monitor the stack is on (2 under GDK_SCALE=2 or a HiDPI screen)."""
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        return max(int(monitor.get_scale_factor()), 1) if monitor is not None else 1

    @staticmethod
    def picture_widget(pixbuf, scale=1):
        """An image of PIXBUF, loaded at SCALE times its logical size, drawn at that scale so it stays
        sharp on a HiDPI screen (a plain pixbuf image would be drawn at its pixel size)."""
        if scale <= 1:
            return Gtk.Image.new_from_pixbuf(pixbuf)
        return Gtk.Image.new_from_surface(Gdk.cairo_surface_create_from_pixbuf(pixbuf, scale, None))

    @staticmethod
    def text_color(n, style):
        """The card's text color for N: its urgency's foreground, else the style's."""
        return (style.get(n.urgency_name) or {}).get('foreground') or style.get('foreground')

    @classmethod
    def visible_picture(cls, n, pixbuf, style):
        """PIXBUF for N's card; a black (or white) one-color glyph that the card's background would hide is
        redrawn in its text color. As it is when the style does not say both colors."""
        background = rgba((style.get(n.urgency_name) or {}).get('background') or style.get('background'))
        foreground = rgba(cls.text_color(n, style))
        if background is None or foreground is None or background.alpha < 0.5:
            return pixbuf                        # mostly what is behind the card: no telling what shows
        colors = (tuple(round(c * 255) for c in (color.red, color.green, color.blue))
                  for color in (background, foreground))
        return visible_glyph(pixbuf, *colors)

    # -- placement ------------------------------------------------------
    def monitor_geometry(self, position=None):
        """The work area of the monitor POSITION (default: the config's) puts a stack on."""
        display = Gdk.Display.get_default()
        position = position or self.manager.config.settings['position']
        monitor = None
        follow = position.get('follow')
        if follow == 'mouse':
            seat = display.get_default_seat()
            if seat and seat.get_pointer():
                _screen, x, y = seat.get_pointer().get_position()
                monitor = display.get_monitor_at_point(x, y)
        elif follow == 'focus':
            with warnings.catch_warnings():
                warnings.simplefilter('ignore', DeprecationWarning)
                active = self.screen.get_active_window()
            monitor = display.get_monitor_at_window(active) if active is not None else None
        if monitor is None:
            monitor = self.configured_monitor(display, position.get('monitor'))
        if monitor is None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        return monitor.get_workarea()

    def monitors(self):
        """The work area of every monitor, the primary one's first; monitors that show the same count once."""
        display = Gdk.Display.get_default()
        found = [display.get_monitor(i) for i in range(display.get_n_monitors())]
        found.sort(key=lambda monitor: not monitor.is_primary())
        areas = {}
        for monitor in found:
            at = monitor.get_geometry()
            areas.setdefault((at.x, at.y, at.width, at.height), monitor.get_workarea())
        return list(areas.values())

    def stack_areas(self, position):
        """The work areas a stack at POSITION is on: one, or every monitor's (position.monitor: all)."""
        return (self.monitors() if on_all_monitors(position) else []) or [self.monitor_geometry(position)]

    def configured_monitor(self, display, value):
        """position.monitor: an index, or an output name (DP-1, as xrandr lists it; any case). None when
        there is no such monitor, with a warning (once per name) for a name."""
        if isinstance(value, str) and value.lower() == ALL_MONITORS:   # for what is on one only: the center
            return None
        if isinstance(value, str) and not value.lstrip('-').isdigit():
            monitors = [display.get_monitor(i) for i in range(display.get_n_monitors())]
            found = next((m for m in monitors if (m.get_model() or '').lower() == value.lower()), None)
            if found is None and self.missing_seen.first(value):
                names = ', '.join(m.get_model() or '?' for m in monitors)
                self.log.warn(f'position.monitor {value!r}: no such monitor (there are: {names}); '
                              'using the primary one')
            return found
        return display.get_monitor(int(value or 0))

    def fullscreen(self):
        """Whether the focused window (_NET_ACTIVE_WINDOW) covers the whole monitor the stack is on: a
        fullscreen video or game. Under i3 a tiled or floating window never covers the bar's strip."""
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', DeprecationWarning)
            active = self.screen.get_active_window()
        if active is None:
            return False
        display = Gdk.Display.get_default()
        monitor = display.get_monitor_at_window(active)
        if monitor is None:
            return False
        geometry, frame = monitor.get_geometry(), active.get_frame_extents()
        if not (frame.x <= geometry.x and frame.y <= geometry.y
                and frame.x + frame.width >= geometry.x + geometry.width
                and frame.y + frame.height >= geometry.y + geometry.height):
            return False
        if on_all_monitors(self.manager.config.settings['position']):
            return True                            # the stack is on whichever it covers
        area = (self.areas.get(self.main_stack()) or [self.monitor_geometry()])[0]
        return display.get_monitor_at_point(area.x + area.width // 2, area.y + area.height // 2) == monitor

    def main_stack(self):
        """The stack of a notification no rule moves: the config's own position."""
        from notifyd.model import Notification
        return Notification(settings={'position': self.manager.config.settings['position']}).stack

    def stacks(self):
        """{stack: [ids on screen, newest first]} for the windows there are."""
        out = {}
        for nid in self.manager.displayed:
            n = self.manager.active.get(nid)
            if n is not None and nid in self.windows:
                out.setdefault(n.stack, []).append(nid)
        return out

    def layout(self):
        stacks = self.stacks()
        for stack in [s for s in self.areas if s not in stacks]:
            del self.areas[stack]                # an emptied stack picks its monitor again next time
        def position(ids):
            return self.manager.active[ids[0]].settings.get('position') or self.manager.config.settings['position']
        ends = {}                                # (x, y, anchor) of a work area's corner -> where its stack ends
        # those on every monitor last: they go after a stack that is in the same corner of one
        for stack, ids in sorted(stacks.items(), key=lambda item: on_all_monitors(position(item[1]))):
            at = position(ids)
            if stack not in self.areas or (on_all_monitors(at)
                                           and len(self.areas[stack]) != 1 + len(self.copies(ids[0]))):
                self.areas[stack] = self.stack_areas(at)
            for number, area in enumerate(self.areas[stack]):
                windows = [self.windows.get((nid, number) if number else nid) for nid in ids]
                self.layout_stack([w for w in windows if w is not None], at, area, ends)
        self.waiting_changed()

    def layout_stack(self, windows, position, area, ends):
        """Place one stack's WINDOWS (newest first) from the anchor of its POSITION, on the monitor with AREA. ENDS
        has where the stacks placed before it end."""
        if not windows:
            return
        anchor = position.get('anchor', 'top-right')
        margin = position.get('margin', [30, 5])
        margin_v, margin_h = (margin, margin) if isinstance(margin, (int, float)) else (margin[0], margin[-1])
        gap = int(position.get('gap', 10))
        offset = margin_v
        at_x, at_y = position.get('x'), position.get('y')
        vertical = anchor.split('-')[0] if at_y is None else 'bottom' if at_y < 0 else 'top'
        if at_y is not None:
            offset = abs(at_y)
        elif vertical == 'center':
            tall = sum(self.window_height(window) + gap for window in windows) - gap
            offset = max((area.height - tall) // 2, 0)
        corner = (area.x, area.y, anchor)
        cornered = at_x is None and at_y is None
        if cornered and on_all_monitors(position):
            offset = max(offset, ends.get(corner, 0))
        for window in windows:
            _minimum, natural = window.get_preferred_size()
            # its size request; get_size() still has the old one right after an update made it narrower
            width, height = _minimum.width, natural.height
            if at_x is not None:                 # kept on the monitor
                x = area.x + max(min(at_x if at_x >= 0 else area.width + at_x - width, area.width - width), 0)
            elif anchor.endswith('left'):
                x = area.x + margin_h
            elif anchor.endswith('center'):
                x = area.x + (area.width - width) // 2
            else:
                x = area.x + area.width - margin_h - width
            if vertical == 'bottom':
                y = area.y + area.height - offset - height
            else:
                y = area.y + offset
            if at_y is not None and window is windows[0]:
                y = max(min(y, area.y + area.height - height), area.y)
            window.move(int(x), int(y))
            offset += height + gap
        if cornered:
            ends[corner] = max(offset, ends.get(corner, 0))

    # -- input ----------------------------------------------------------
    def on_enter(self, _widget, event, key):
        """The pointer is over KEY's popup. Its clock stops only once the pointer moves there
        (on_popup_motion): a popup that opens, or is moved by the stack, under a resting pointer
        sends an enter too, and holding it then would keep it up until the pointer moved away."""
        if event.detail != Gdk.NotifyType.INFERIOR:
            self.entered[key] = (event.x_root, event.y_root)

    def on_popup_motion(self, _widget, event, key):
        start = self.entered.get(key)
        if start is not None and (event.x_root, event.y_root) != start:
            del self.entered[key]
            self.manager.hold(nid_of(key))
        if nid_of(key) in self.manager.hovered and not self.below_text(key, event):
            self.expand(key, True)
        return False

    def below_text(self, key, event):
        """Whether EVENT's pointer is under the body of a popup with buttons, on them or around them. The body
        does not expand there: that pushes the buttons down, away from a pointer that came for one from below."""
        window, n = self.windows.get(key), self.manager.active.get(nid_of(key))
        if window is None or n is None or key not in self.bodies \
                or all(key == 'default' for key, _label in n.actions) \
                or 'actions' in (n.settings.get('hide') or []):
            return False
        label = self.bodies[key][0]
        _x, bottom = label.translate_coordinates(window, 0, label.get_allocated_height()) or (0, 0)
        return event.y_root >= window.get_position()[1] + bottom

    def on_leave(self, _widget, event, key):
        if event.detail == Gdk.NotifyType.INFERIOR or self.pointer_inside(key, event):
            return
        self.entered.pop(key, None)
        self.manager.release(nid_of(key))
        self.expand(key, False)

    def pointer_inside(self, key, event):
        """Whether EVENT's pointer is still over KEY's popup. A button has its own input window, a
        sibling of the popup's event box, so moving onto one sends the box a leave that is not
        INFERIOR: collapsing then would move the button out from under the pointer."""
        window = self.windows.get(key)
        if window is None:
            return False
        x, y = window.get_position()
        width, height = window.get_size()
        return x <= event.x_root < x + width and y <= event.y_root < y + height

    def waiting_changed(self):
        """Show +N on the last popup of the stack while N wait for room (indicate-waiting)."""
        active = self.manager.active
        waiting = {}
        for nid in self.manager.waiting:
            if nid in active:
                waiting[active[nid].stack] = waiting.get(active[nid].stack, 0) + 1
        counts = {}                               # the last popup of each stack -> how many wait for it
        if self.manager.config.settings.get('indicate-waiting', True):
            for stack, ids in self.stacks().items():
                if waiting.get(stack):
                    counts[ids[-1]] = waiting[stack]
        for key, label in self.waiting_labels.items():
            nid = nid_of(key)
            if nid in counts:
                label.set_text(f'+{counts[nid]}')
                label.set_tooltip_text(f'{counts[nid]} more waiting for room')
                label.show()
            else:
                label.hide()

    def tick_timeout_bar(self, key):
        found = self.timeout_bars.get(key)
        if found is None:
            return False
        bar, timeout, _source = found
        remaining = self.manager.remaining(nid_of(key))
        bar.set_fraction((remaining or 0) / timeout if remaining is not None else 1.0)
        return True

    def stop_timeout_bar(self, key):
        found = self.timeout_bars.pop(key, None)
        if found is not None:
            GLib.source_remove(found[2])

    def expand(self, key, on):
        """Show all of the body in KEY's window while it is hovered, when max-lines cut it; back to max-lines after."""
        found = self.bodies.get(key)
        window = self.windows.get(key)
        if found is None or window is None:
            return
        label, lines, full, capped = found
        if on and key not in self.expanded and (capped is not None or label.get_layout().is_ellipsized()):
            self.expanded.add(key)
            if capped is not None:
                self.set_markup(label, full)
            label.set_lines(-1)
            label.set_ellipsize(Pango.EllipsizeMode.NONE)
        elif not on and key in self.expanded:
            self.expanded.discard(key)
            if capped is not None:
                self.set_markup(label, capped)
            label.set_lines(lines)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            window.resize(1, 1)                    # shrink back to the capped body
        else:
            return
        self.layout()

    def action_link_at(self, widget, event):
        """(nid, key) of the action link under EVENT's pointer in WIDGET's window, or None."""
        toplevel = widget.get_toplevel()
        for label, (nid, ranges) in list(self.action_labels.items()):
            if not label.get_mapped() or label.get_toplevel() is not toplevel:
                continue
            window = label.get_window()
            _ok, origin_x, origin_y = window.get_origin()
            offset_x, offset_y = label.get_layout_offsets()      # in the label's window, as GTK 3 gives them
            inside, index, _trailing = label.get_layout().xy_to_index(
                int((event.x_root - origin_x - offset_x) * Pango.SCALE),
                int((event.y_root - origin_y - offset_y) * Pango.SCALE))
            if inside:
                for key, start, end in ranges:
                    if start <= index < end:
                        return nid, key
        return None

    def action_link_hit(self, widget, event):
        """A click on an action link invokes that action, as its button would; True when it did, so the
        click does not also dismiss or pop the card."""
        if event.button != 1:
            return False
        found = self.action_link_at(widget, event)
        if found is None:
            return False
        self.link_clicked = event.time
        nid, key = found
        if not self.manager.invoke(nid, key):
            self.log.warn(f'link action:{key}: no such action on this notification')
        return True

    def on_motion(self, widget, event):
        """The pointer turns into a hand over an action link, as over a link."""
        window = widget.get_toplevel().get_window()
        if window is None:
            return False
        if self.action_link_at(widget, event) is not None:
            if self.hand is None:
                self.hand = Gdk.Cursor.new_from_name(window.get_display(), 'pointer')
            window.set_cursor(self.hand)
        else:
            window.set_cursor(None)
        return False

    def on_click(self, widget, event, nid):
        if self.link_clicked == event.time:     # the label opened a link with this click
            return True
        if self.action_link_hit(widget, event):
            return True
        button = BUTTONS.get(event.button)
        if button:
            self.manager.click(nid, button)
        return True
