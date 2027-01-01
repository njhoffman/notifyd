"""The GTK renderer's cards under Xvfb: each test runs a short script in a child process (GTK needs the
display before it is imported) against a Manager with a FakeScheduler, as the renderer test in
test_daemon.py does."""

import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from conftest import xvfb

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(not shutil.which('Xvfb'), reason='needs Xvfb')

PRELUDE = r"""
import io, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from fakes import FakeScheduler
from notifyd.config import load_config
from notifyd.log import EventLog
from notifyd.manager import Manager
from notifyd.render.gtk import GtkRenderer
from gi.repository import Gdk, Gtk

stream = io.StringIO()
log = EventLog(stream=stream, color='never')

def setup(config='position: {follow: none}'):
    manager = Manager(load_config(text=config), log, FakeScheduler())
    renderer = GtkRenderer(manager, log)
    manager.renderer = renderer
    return manager, renderer

def widgets(widget, kind=Gtk.Widget):
    found = [widget] if isinstance(widget, kind) else []
    for child in (widget.get_children() if isinstance(widget, Gtk.Container) else []):
        found += widgets(child, kind)
    return found
"""


@pytest.fixture(scope='module')
def display():
    with xvfb('1280x1024x24') as name:
        yield name


def run_gtk(display, script, **env):
    code = PRELUDE + textwrap.dedent(script) + "\nprint('ok')\n"
    result = subprocess.run([sys.executable, '-c', code, str(ROOT / 'src'), str(ROOT / 'tests')],
                            env={**os.environ, 'DISPLAY': display, 'GIO_USE_VFS': 'local', 'NO_AT_BRIDGE': '1',
                                 **env},
                            capture_output=True, text=True, timeout=30, check=False)
    assert result.returncode == 0 and result.stdout.strip().endswith('ok'), result.stdout + result.stderr
    return result.stdout


def test_action_icons(display):
    run_gtk(display, """
        manager, renderer = setup()
        actions = ['media-skip-forward', 'Next', 'no-such-icon-x', 'Odd']
        with_icons = manager.notify('a', summary='player', actions=actions, hints={'action-icons': True})
        buttons = widgets(renderer.windows[with_icons], Gtk.Button)
        assert [b.get_label() for b in buttons] == [None, 'Odd'], [b.get_label() for b in buttons]
        assert buttons[0].get_tooltip_text() == 'Next'                   # the label is the tooltip
        assert isinstance(buttons[0].get_image(), Gtk.Image)
        assert buttons[1].get_tooltip_text() is None                     # not an icon: its text, as before
        plain = manager.notify('a', summary='plain', actions=['media-skip-forward', 'Next'])
        assert [b.get_label() for b in widgets(renderer.windows[plain], Gtk.Button)] == ['Next']
    """)


def test_missing_icons_and_pictures_warn_once_per_source(display):
    run_gtk(display, """
        manager, renderer = setup()
        def warnings():
            return [line for line in stream.getvalue().splitlines() if 'warn' in line and ' #' in line]
        manager.notify('a', app_icon='/nonexistent/icon.png', summary='one')
        manager.notify('a', app_icon='/nonexistent/icon.png', summary='two')     # the same source: once
        manager.notify('a', summary='three', hints={'image-path': 'no-such-icon-qq'})
        manager.notify('a', app_icon='dialog-information', summary='fine')        # in every theme: no warning
        found = warnings()
        assert len(found) == 2, found
        assert "app icon '/nonexistent/icon.png': no such file" in found[0], found
        assert "image (image-path hint) 'no-such-icon-qq': not in icon theme" in found[1], found
        assert '`notifyd icons PATTERN`' in found[1]
        renderer.reload()             # a reload redraws the open ones, and what is still missing warns again
        assert len(warnings()) == 4, warnings()
        manager.notify('a', app_icon='/nonexistent/icon.png', summary='four')   # already said since the reload
        assert len(warnings()) == 4, warnings()
    """)


def test_body_line_spacing_puts_a_gap_between_wrapped_lines(display):
    run_gtk(display, """
        from notifyd.render.gtk import SpacedLabel, line_spacing
        assert [line_spacing(v) for v in (None, 2, '3px', 'x', -1)] == [0, 2, 3, 0, 0]
        chips = ' '.join(f'<span background="#1f3347"> tag{i} </span>' for i in range(30))

        def body(config):
            manager, renderer = setup(config)
            nid = manager.notify('a', summary='song', body=chips)
            label = renderer.bodies.get(nid, [None])[0] or next(
                w for w in widgets(renderer.windows[nid], Gtk.Label)
                if w.get_style_context().has_class('body'))
            while Gtk.events_pending():
                Gtk.main_iteration()
            return label

        plain = body('position: {follow: none}\\nbody: {max-lines: 0}')
        spaced = body('position: {follow: none}\\nbody: {max-lines: 0}\\nstyle: {body: {line-spacing: 3}}')
        assert not isinstance(plain, SpacedLabel) and isinstance(spaced, SpacedLabel)
        lines = spaced.get_layout().get_line_count()
        assert lines > 2, lines                                          # the chips wrap
        assert spaced.get_layout().get_spacing() == 3 * 1024             # drawn with the gap
        gap = spaced.get_allocated_height() - plain.get_allocated_height()
        assert gap == (lines - 1) * 3, (gap, lines)                      # and given room for it
    """)


def test_popups_are_announced_to_screen_readers(display):
    run_gtk(display, """
        from gi.repository import Atk
        manager, renderer = setup()
        normal = manager.notify('mail', summary='<b>New</b> mail', body='from <i>Ann</i> &amp; Bo')
        accessible = renderer.windows[normal].get_accessible()
        assert accessible.get_role() == Atk.Role.NOTIFICATION
        assert (accessible.get_name(), accessible.get_description()) == ('New mail', 'from Ann & Bo')
        critical = manager.notify('bat', summary='battery low', hints={'urgency': 2})
        assert renderer.windows[critical].get_accessible().get_role() == Atk.Role.ALERT
        untitled = manager.notify('app', summary='')
        assert renderer.windows[untitled].get_accessible().get_name() == 'app'      # never nameless
        manager.notify('mail', summary='replaced', body='', replaces_id=normal)
        assert renderer.windows[normal].get_accessible().get_name() == 'replaced'   # kept current
    """)


def test_monitor_by_name_and_follow_focus(display):
    run_gtk(display, """
        from gi.repository import Gdk
        display = Gdk.Display.get_default()
        name = display.get_monitor(0).get_model()                  # Xvfb's one output ('screen')
        manager, renderer = setup(f'position: {{follow: none, monitor: {name.upper()}}}')
        assert renderer.monitor_geometry().width == 1280          # by name, any case
        assert 'no such monitor' not in stream.getvalue()
        manager, renderer = setup('position: {follow: none, monitor: HDMI-9}')
        assert renderer.monitor_geometry().width == 1280          # unknown: the primary one, with a warning
        assert renderer.monitor_geometry().width == 1280
        assert stream.getvalue().count("position.monitor 'HDMI-9': no such monitor") == 1   # once
        manager, renderer = setup('position: {follow: focus}')     # no window manager: no focused window
        assert renderer.monitor_geometry().width == 1280          # falls back to position.monitor
        nid = manager.notify('a', summary='placed')
        assert renderer.windows[nid].get_visible()
    """)


def test_opening_the_center_clears_the_missed_count(display):
    run_gtk(display, """
        manager, renderer = setup()
        manager.missed = 3
        renderer.center.toggle('show')
        assert manager.missed == 0
        renderer.center.toggle('hide')
    """)


def test_a_rule_position_draws_a_second_stack(display):
    run_gtk(display, '''
        manager, renderer = setup('position: {follow: none, anchor: top-right}\\nmax-visible: 1\\n'
                                  'rules:\\n  - match: {app: Volume}\\n'
                                  '    position: {anchor: bottom-center, margin: 40}\\n')
        chat = manager.notify('chat', summary='message', timeout=0)
        waits = manager.notify('chat', summary='another', timeout=0)
        volume = manager.notify('Volume', summary='50%', timeout=0)
        vol_waits = [manager.notify('Volume', summary=f'{v}%', timeout=0) for v in (60, 70)]
        while Gtk.events_pending():
            Gtk.main_iteration()
        assert manager.displayed == [volume, chat] and manager.waiting == [waits, *vol_waits]
        assert len(renderer.areas) == 2
        (cx, cy), (vx, vy) = renderer.windows[chat].get_position(), renderer.windows[volume].get_position()
        width = renderer.windows[volume].get_size()[0]
        assert cy < 100 and vy > 800                                  # top-right and bottom of a 1024 screen
        assert cx > vx and abs(vx + width // 2 - 640) <= 2            # the volume one is centered
        labels = {nid: label for nid, label in renderer.waiting_labels.items() if label.get_visible()}
        assert {nid: label.get_text() for nid, label in labels.items()} == {chat: '+1', volume: '+2'}
        manager.close(volume)
        assert vol_waits[0] in manager.displayed and waits in manager.waiting
        manager.close_all()
        assert renderer.areas == {}
    ''')


def test_inline_reply_in_the_center(display):
    run_gtk(display, """
        import time
        from gi.repository import Gdk, GLib

        def spin(ms=100):
            end = time.monotonic() + ms / 1000
            while time.monotonic() < end:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.005)

        def key(name):
            event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
            event.key.keyval, event.key.state = Gdk.keyval_from_name(name), 0
            return renderer.center.on_key(None, event.key)

        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false}')
        replies = []
        manager.on_reply = lambda nid, text: replies.append((nid, text))
        nid = manager.notify('chat', summary='Ann: lunch?', actions=['inline-reply', 'Answer'],
                             hints={'x-kde-reply-placeholder-text': 'Write to Ann'})
        buttons = widgets(renderer.windows[nid], Gtk.Button)
        assert [b.get_label() for b in buttons] == ['Answer']                 # the popup has a button
        buttons[0].clicked()                                                  # it opens the center
        spin()
        center = renderer.center
        entry = center.reply_entries[nid]
        assert center.visible and center.window.get_focus() is entry
        assert entry.get_placeholder_text() == 'Write to Ann'
        assert key('j') is False                                              # keys are text while typing
        entry.set_text('sure')
        manager.notify('other', summary='arrives meanwhile')                  # the center is built again
        spin(200)
        entry = center.reply_entries[nid]
        assert entry.get_text() == 'sure' and center.window.get_focus() is entry   # draft and focus kept
        assert key('Escape') is True and center.window.get_focus() is None and center.visible
        assert key('j') is True                                               # back to the card keys
        center.select(center.index() or 0)
        entry.set_text('sure, 12:30')
        entry.emit('activate')
        assert replies == [(nid, 'sure, 12:30')] and nid not in manager.active
    """)


def test_copy_a_one_time_code(display):
    run_gtk(display, """
        manager, renderer = setup()
        nid = manager.notify('Google', summary='G-482913 is your Google verification code.')
        buttons = widgets(renderer.windows[nid], Gtk.Button)
        assert [b.get_label() for b in buttons] == ['Copy 482913']
        buttons[0].clicked()
        assert Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text() == '482913'
        assert nid not in manager.active
        import time
        from gi.repository import GLib
        renderer.copy_text('111222', 200)                       # cleared after 200 ms
        renderer.copy_text('333444', 200)
        Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).set_text('mine', -1)   # copied since: kept
        end = time.monotonic() + 1
        while time.monotonic() < end:
            GLib.MainContext.default().iteration(False)
            time.sleep(0.01)
        assert not Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()     # emptied
        assert Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).wait_for_text() == 'mine'
    """)


def test_a_sender_cannot_style_other_popups(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\nrules:\\n  - match: {app: typo}\\n'
                                  '    style: {radius: 5 px}\\n')
        bad = manager.notify('evil', summary='x', hints={'bgcolor': 'red; } * { opacity: 0; } .zz {'})
        assert '* {' not in '\\n'.join(renderer.styles.values())        # no rule of the sender's
        typo = manager.notify('typo', summary='bad style value')
        good = manager.notify('fine', summary='still styled')
        scope = renderer.window_scopes[good]
        assert renderer.styles[scope] and not renderer.styles[renderer.window_scopes[typo]]   # only its own
        assert 'drawn without its style' in stream.getvalue()
        assert all(renderer.windows[nid].get_visible() for nid in (bad, typo, good))
    """)


def test_the_center_stays_when_a_window_opens_under_the_pointer(display):
    run_gtk(display, """
        from gi.repository import Gdk
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false}')
        center = renderer.center
        center.toggle('show')
        while Gtk.events_pending():
            Gtk.main_iteration()
        x, y = center.window.get_position()
        width, height = center.window.get_size()

        def leave(px, py):
            event = Gdk.Event.new(Gdk.EventType.LEAVE_NOTIFY)
            event.crossing.mode, event.crossing.detail = Gdk.CrossingMode.NORMAL, Gdk.NotifyType.NONLINEAR
            event.crossing.x_root, event.crossing.y_root = px, py
            center.on_leave(None, event.crossing)

        leave(x + width - 10, y + 10)          # a popup mapped over its corner, pointer still inside
        assert center.visible
        leave(x - 50, y + 10)                  # the pointer really left
        assert not center.visible
        manager.config.settings['center']['hide-on-leave'] = False
        center.toggle('show')
        while Gtk.events_pending():
            Gtk.main_iteration()
        leave(x - 50, y + 10)
        assert center.visible                  # center.hide-on-leave: false keeps it open
    """)


def test_the_volume_row_appears_when_pactl_answers_while_hidden(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false}')
        center = renderer.center
        center.request_volume = lambda: None       # no pactl here: answers are fed by hand
        center.volume_wanted = lambda: True
        center.toggle('show')
        center.toggle('hide')
        center.on_volume_level({'volume': 55, 'muted': False})   # the answer lands while it is hidden
        center.toggle('show')
        assert center.volume_widgets is not None   # the row is there on the next open
        center.toggle('hide')
        center.on_volume_level(None)               # pactl went away meanwhile
        center.toggle('show')
        assert center.volume_widgets is None
    """)


def test_a_monitor_change_places_the_open_center_again(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false}')
        center = renderer.center
        center.toggle('show')
        placed = []
        center.place = lambda: placed.append(True)
        renderer.screen.emit('monitors-changed')
        assert placed == [True]
        center.toggle('hide')
        renderer.screen.emit('monitors-changed')
        assert placed == [True]                    # a hidden one is placed when it opens
    """)


def test_the_open_centers_card_styles_are_kept_and_loaded_together(display):
    run_gtk(display, """
        rules = ''.join(f'  - match: {{app: app{i}}}\\n    style: {{background: "#{40 + i * 10:02x}0000"}}\\n'
                        for i in range(12))                                 # 12 distinct history styles
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, cards: 20}\\n'
                                  'rules:\\n' + rules)
        for i in range(12):
            manager.close(manager.notify(f'app{i}', summary=f'card {i}'))
        loads = []
        real_load = renderer.load_css
        renderer.load_css = lambda: (loads.append(1), real_load())
        renderer.center.toggle('show')
        assert len(loads) <= 2                                              # one batch, not one per card
        kept = set(renderer.center.card_scopes)
        assert len(kept) >= 12
        popup = manager.notify('b', summary='a popup')
        manager.close(popup)                                                # used to prune the cards' scopes
        assert kept <= set(renderer.styles)
    """)


def test_a_preset_switch_restyles_the_open_center(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false}')
        manager.close(manager.notify('a', summary='in the history'))
        center = renderer.center
        center.toggle('show')
        manager.config.settings['preset'] = 'dracula'              # what ctl preset does
        manager.restyle()
        assert center.built[0] in renderer.styles                    # its panel style is back
        assert center.card_scopes and center.card_scopes <= set(renderer.styles)
    """)


def test_styled_progress_bars(display):
    run_gtk(display, """
        import time
        from gi.repository import GLib
        from notifyd.render.gtk import StyledProgressBar

        def spin(ms=100):
            end = time.monotonic() + ms / 1000
            while time.monotonic() < end:
                GLib.MainContext.default().iteration(False)
                time.sleep(0.005)

        manager, renderer = setup('position: {follow: none}\\nrules:\\n'
            '- match: {app: grad}\\n  style: {progress: {fill: gradient, colors: [red, blue], animation: shimmer}}\\n'
            '- match: {app: bad}\\n  style: {progress: {fill: dotted, animation: spin}}\\n')
        plain = manager.notify('a', summary='plain', hints={'value': 40})
        assert len(widgets(renderer.windows[plain], Gtk.ProgressBar)) == 1          # solid and still: GTK's
        assert not widgets(renderer.windows[plain], StyledProgressBar)
        nid = manager.notify('grad', summary='moving', hints={'value': 40})
        bar, = widgets(renderer.windows[nid], StyledProgressBar)
        assert bar.animating and bar.get_fraction() == 0.4
        assert {'fill-gradient', 'animation-shimmer'} <= set(bar.get_style_context().list_classes())
        drawn = []
        bar.connect_after('draw', lambda *a: drawn.append(1))
        spin(1000)
        assert 5 <= len(drawn) <= 40, len(drawn)          # it redraws on its own while it moves, ~30 a second
        renderer.windows[nid].hide()
        assert bar.timer is None                          # not while it is off the screen
        renderer.windows[nid].show()
        assert bar.timer is not None
        manager.notify('grad', replaces_id=nid, summary='done', hints={'value': 100})
        bar, = widgets(renderer.windows[nid], StyledProgressBar)
        assert not bar.animating                          # full: it stops
        manager.notify('grad', replaces_id=nid, summary='queued', hints={'value': 0})
        bar, = widgets(renderer.windows[nid], StyledProgressBar)
        assert not bar.animating                          # empty: nothing drawn moves, so no redraws
        manager.notify('grad', replaces_id=nid, summary='again', hints={'value': 60})
        renderer.center.toggle('show')
        spin(100)
        cards = widgets(renderer.center.window, StyledProgressBar)
        assert cards and not any(c.animating for c in cards)   # the center's cards stay still
        renderer.center.hide()
        for _ in range(2):
            manager.notify('bad', summary='bad style', hints={'value': 10})
        assert widgets(renderer.windows[manager.listing()[0]['id']], Gtk.ProgressBar)   # drawn as if unset
        warned = [line for line in stream.getvalue().splitlines() if 'progress.fill' in line]
        assert len(warned) == 1, warned                   # once
    """)


def test_a_popup_left_from_its_button_is_released(display):
    # real pointer moves: a button's input window is a sibling of the popup's event box, so leaving
    # the popup straight from a button reaches only the toplevel
    run_gtk(display, """
        from gi.repository import GLib
        manager, renderer = setup('position: {follow: none}\\nbody: {max-lines: 2}')
        pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        screen = Gdk.Screen.get_default()

        def spin(ms):
            end = GLib.get_monotonic_time() + ms * 1000
            while GLib.get_monotonic_time() < end:
                Gtk.main_iteration_do(False)

        def move(x, y):
            pointer.warp(screen, int(x), int(y))
            spin(150)

        move(5, 5)
        nid = manager.notify('KDE Connect', summary='Gmail', body='\\n'.join(f'line {i}' for i in range(12)),
                             actions=['archive', 'Archive'])
        spin(300)
        window = renderer.windows[nid]
        x, y = window.get_position()
        move(x + 40, y + 15)
        move(x + 44, y + 18)                                 # moving on the popup holds and expands it
        assert nid in manager.hovered and nid in renderer.expanded
        x, y = window.get_position()                         # expanding may restack it
        button = widgets(window, Gtk.Button)[0].get_allocation()
        move(x + button.x + button.width // 2, y + button.y + button.height // 2)
        assert nid in manager.hovered and nid in renderer.expanded    # onto the button: still held
        move(x - 200, y + button.y + button.height // 2)            # off the popup from the button
        assert nid not in manager.hovered and nid in manager.timers
        assert nid not in renderer.expanded
    """)


def test_a_hovered_popup_replaced_stays_expanded(display):
    run_gtk(display, """
        from gi.repository import GLib
        manager, renderer = setup('position: {follow: none}\\nbody: {max-lines: 2}')

        def spin(ms):
            end = GLib.get_monotonic_time() + ms * 1000
            while GLib.get_monotonic_time() < end:
                Gtk.main_iteration_do(False)
        body = '\\n'.join(f'line {i}' for i in range(12))
        nid = manager.notify('chat', summary='one', body=body)
        spin(200)
        manager.hold(nid)                                      # the pointer moved on it
        renderer.expand(nid, True)
        assert nid in renderer.expanded
        manager.notify('chat', summary='two', body=body + '\\nmore', replaces_id=nid)
        spin(200)
        assert nid in manager.hovered and nid in renderer.expanded
        label = renderer.bodies[nid][0]
        assert 'more' in label.get_text() and label.get_lines() == -1
        manager.release(nid)
        renderer.expand(nid, False)
        manager.notify('chat', summary='three', body=body, replaces_id=nid)
        spin(200)
        assert nid not in renderer.expanded                    # not hovered: capped as usual
    """)


def test_a_popup_opened_under_a_resting_pointer_keeps_its_clock(display):
    run_gtk(display, """
        from gi.repository import Gdk
        manager, renderer = setup()
        nid = manager.notify('KDE Connect', summary='Gmail', body='a long mail', actions=['1', 'Archive'])

        def crossing(kind, x, y):
            event = Gdk.Event.new(kind)
            event.crossing.mode, event.crossing.detail = Gdk.CrossingMode.NORMAL, Gdk.NotifyType.NONLINEAR
            event.crossing.x_root, event.crossing.y_root = x, y
            return event.crossing

        def motion(x, y):
            event = Gdk.Event.new(Gdk.EventType.MOTION_NOTIFY)
            event.motion.x_root, event.motion.y_root = x, y
            return event.motion

        renderer.on_enter(None, crossing(Gdk.EventType.ENTER_NOTIFY, 100, 100), nid)   # mapped under the pointer
        assert nid not in manager.hovered and nid in manager.timers
        renderer.on_popup_motion(None, motion(100, 100), nid)                     # no movement yet
        assert nid not in manager.hovered
        renderer.on_popup_motion(None, motion(104, 101), nid)                     # the pointer moves on it
        assert nid in manager.hovered and nid not in manager.timers
        x, y = renderer.windows[nid].get_position()
        width, height = renderer.windows[nid].get_size()
        renderer.on_leave(None, crossing(Gdk.EventType.LEAVE_NOTIFY, x + 10, y + height - 5), nid)   # onto a button
        assert nid in manager.hovered                                              # still over the popup: held
        outside = x - 50 if x >= 50 else x + width + 50
        renderer.on_leave(None, crossing(Gdk.EventType.LEAVE_NOTIFY, outside, y + 5), nid)
        assert nid not in manager.hovered and nid in manager.timers
        renderer.on_popup_motion(None, motion(outside + 10, y + 5), nid)          # after leaving: no hold
        assert nid not in manager.hovered
        manager.close(nid)
        assert nid not in renderer.entered
    """)


@pytest.mark.skipif(not shutil.which('xdotool'), reason='needs xdotool')
def test_buttons_reached_from_below_stay_where_they_are(display):
    run_gtk(display, """
        import subprocess
        from gi.repository import GLib
        manager, renderer = setup('position: {follow: none}\\nbody: {max-lines: 2}\\ntimeout: never')
        clicked = []
        manager.on_action = lambda nid, key: clicked.append(key)

        def spin(ms=150):
            end = GLib.get_monotonic_time() + ms * 1000
            while GLib.get_monotonic_time() < end:
                Gtk.main_iteration_do(False)

        def pointer(x, y, *more):
            subprocess.run(['xdotool', 'mousemove', str(x), str(y), *more], check=True)
            spin()

        pointer(5, 1000)
        body = '\\n'.join(f'line {i}' for i in range(12))
        nid = manager.notify('KDE Connect', summary='Gmail', body=body, actions=['1', 'Archive', '2', 'Reply'])
        spin(300)
        window = renderer.windows[nid]
        (left, top), (width, height) = window.get_position(), window.get_size()
        x = left + width // 4
        for y in range(top + height + 10, top + height - 22, -2):    # up from below, to the button's middle
            pointer(x, y)
            assert nid not in renderer.expanded, y
        assert nid in manager.hovered                                # but its clock has stopped
        for y in range(top + height + 10, top + height - 22, -4):    # and again, after leaving it
            pointer(x, y)
        assert nid not in renderer.expanded and window.get_size()[1] == height
        pointer(x, top + 25)                                         # on the text
        pointer(x, top + 27)
        assert nid in renderer.expanded and window.get_size()[1] > height + 50
        tall = window.get_size()[1]
        for y in range(top + 25, top + tall - 22, 8):                # down to the button from the top
            pointer(x, y)
        assert nid in renderer.expanded and window.get_size()[1] == tall
        pointer(x, top + height + tall)                              # off it: capped again
        assert nid not in renderer.expanded and nid not in manager.hovered
        pointer(x, top + height - 24)                                # straight onto the button
        pointer(x + 2, top + height - 24)
        assert nid in manager.hovered and nid not in renderer.expanded
        pointer(x, top + height - 24, 'click', '1')
        assert clicked == ['1'], clicked
        pointer(5, 1000)
    """)


def test_black_glyph_is_drawn_in_the_text_color(display):
    """A black icon from a phone (KDE Connect) shows on a dark popup, and on its closed card in the center."""
    run_gtk(display, r"""
        import tempfile
        from pathlib import Path
        manager, renderer = setup('position: {follow: none}\n'
                                  'style: {background: "rgba(0, 0, 0, 0.85)", foreground: "#aaccff",\n'
                                  '        critical: {background: "rgba(255, 255, 255, 0.9)", foreground: "#222222"},\n'
                                  '        low: {background: transparent}}')
        black = (4, 2, 16, True, 8, 4, bytes(4) + bytes((0, 0, 0, 255)) * 7)

        def first_visible(hints):
            nid = manager.notify('KDE Connect', summary='Weather', hints={'image-data': black, **hints})
            return drawn(renderer.windows[nid])

        def drawn(widget):
            pixbuf = next(w.get_pixbuf() for w in widgets(widget, Gtk.Image)
                          if w.get_style_context().has_class('image'))
            return tuple(pixbuf.get_pixels()[-4:])      # the last pixel: visible at any scale

        assert first_visible({}) == (0xaa, 0xcc, 0xff, 255)
        assert first_visible({'urgency': 2}) == (0, 0, 0, 255), 'easy to see on the white critical card'
        assert first_visible({'urgency': 0}) == (0, 0, 0, 255), 'no telling what is behind a clear card'

        with tempfile.TemporaryDirectory() as tmp:      # the center's closed cards load a saved thumbnail
            from notifyd.images import save_thumbnail
            thumb = save_thumbnail({'image-data': black}, Path(tmp) / 'thumbs', 'x')
            nid = manager.notify('KDE Connect', summary='Weather', hints={'image-path': str(thumb)})
            assert drawn(renderer.windows[nid]) == (0xaa, 0xcc, 0xff, 255)
    """)


def test_sizes_follow_hints_and_rules(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\nrules:\\n- match: {app: ruled}\\n  width: 420\\n')
        def size(nid):
            return renderer.windows[nid].get_preferred_size()[0]
        long = 'some words that go on ' * 30
        assert size(manager.notify('a', summary='x', body=long)).width == 350
        assert size(manager.notify('a', summary='y', hints={'x-notifyd-width': 500})).width == 500
        # fits the content, up to the maximum
        short = manager.notify('b', summary='hi', hints={'x-notifyd-max-width': 600})
        assert 40 < size(short).width < 300, size(short).width
        wide = manager.notify('b', summary='hi', body=long, hints={'x-notifyd-max-width': 600})
        assert size(wide).width == 600
        # an update that says less is narrower again, and still at the right edge of the monitor
        manager.notify('b', replaces_id=wide, summary='hi', hints={'x-notifyd-max-width': 600})
        assert size(wide).width < 300
        x, _y = renderer.windows[wide].get_position()
        assert x + size(wide).width == 1280 - 5, (x, size(wide).width)
        # a rule's width wins over the sender's maximum
        assert size(manager.notify('ruled', summary='z', hints={'x-notifyd-max-width': 600})).width == 420
    """)


def test_labels_have_a_smallest_width_only_where_there_is_room(display):
    run_gtk(display, """
        from notifyd.render.gtk import LABEL_CHARS
        manager, renderer = setup('position: {follow: none}')
        def look(nid):
            window = renderer.windows[nid]
            chars = {w.get_width_chars() for w in widgets(window, Gtk.Label) if w.get_line_wrap()}
            return window.get_preferred_size()[1].width, chars
        picture = {'image-path': sys.argv[1] + '/../docs/presets/deadd.png'}
        assert look(manager.notify('a', summary='x', body='some words here', hints=picture)) == (350, {LABEL_CHARS})
        # beside a picture in a narrow popup it would push the popup wider than it was asked to be
        narrow = {**picture, 'x-notifyd-width': 150}
        assert look(manager.notify('b', summary='x', body='some words here', hints=narrow)) == (150, {-1})
    """)


def test_a_slow_timeout_bar_ticks_slowly(display):
    run_gtk(display, """
        from gi.repository import GLib
        manager, renderer = setup('position: {follow: none}\\ntimeout-bar: true')
        asked, real = [], GLib.timeout_add
        GLib.timeout_add = lambda ms, fn, *args: asked.append(ms) or real(ms, fn, *args)
        for timeout in (8000, 350_000, 3_600_000):
            manager.notify('a', summary=str(timeout), timeout=timeout)
        assert asked == [100, 1000, 5000], asked
    """)


def test_heights_cut_the_body(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\nbody: {max-lines: 0}\\n')
        def tall(nid):
            return renderer.windows[nid].get_preferred_size()[1].height
        long = 'some words that go on ' * 60
        free = tall(manager.notify('a', summary='x', body=long))
        assert free > 300
        manager.close_all()
        capped = manager.notify('a', summary='y', body=long, hints={'x-notifyd-max-height': 150})
        assert 90 < tall(capped) <= 150, tall(capped)
        renderer.expand(capped, True)                        # hovering shows the rest
        assert tall(capped) > 300
        renderer.expand(capped, False)
        assert tall(capped) <= 150
        many = manager.notify('a', summary='l', body='\\n'.join('line %d' % i for i in range(40)),
                              hints={'x-notifyd-max-height': 150})
        assert 90 < tall(many) <= 150, tall(many)
        manager.close_all()
        little = manager.notify('a', summary='z', body='short', hints={'x-notifyd-max-height': 400})
        assert tall(little) < 120
        fixed = manager.notify('a', summary='f', body='short', hints={'x-notifyd-height': 260})
        assert tall(fixed) == 260
        # nothing to cut: as tall as it has to be
        assert tall(manager.notify('a', summary='t', hints={'x-notifyd-max-height': 5})) > 5
    """)


def test_positions_in_pixels_and_the_middle(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none, margin: [30, 5]}')
        def at(where, **hints):
            nid = manager.notify('a', summary=where, hints={'x-notifyd-position': where, **hints})
            window = renderer.windows[nid]
            size = window.get_preferred_size()
            return (*window.get_position(), size[0].width, size[1].height)
        assert at('100,200')[:2] == (100, 200)
        x, y, w, h = at('-20,-40')
        assert (x + w, y + h) == (1280 - 20, 1024 - 40)
        x, y, w, h = at('top-center')
        assert x == (1280 - w) // 2 and y == 30
        x, y, w, h = at('center')
        assert x == (1280 - w) // 2 and abs(y - (1024 - h) // 2) <= 1
        x, y, w, h = at('center-left')
        assert x == 5 and abs(y - (1024 - h) // 2) <= 1
        x, y, w, h = at('5000,5000')                          # kept on the monitor
        assert x + w == 1280 and y + h == 1024
        # two at one place: the newest is there, the older below it
        first = manager.notify('b', summary='1', hints={'x-notifyd-position': '300,300'})
        second = manager.notify('b', summary='2', hints={'x-notifyd-position': '300,300'})
        assert renderer.windows[second].get_position()[1] == 300
        assert renderer.windows[first].get_position()[1] > 300
    """)


def test_body_end_is_on_the_last_line(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}')
        hints = {'x-notifyd-body-end': '<b>-1:15</b>'}
        def labels(nid):
            return [(w.get_text(), w) for w in widgets(renderer.windows[nid], Gtk.Label)
                    if set(w.get_style_context().list_classes()) & {'body', 'body-end'}]
        nid = manager.notify('a', summary='t', body='a <i>test</i>\\n' + 'long/path/' * 20 + 'x.py', hints=hints)
        found = labels(nid)
        assert [text[:10] for text, _w in found] == ['a test', 'long/path/', '-1:15']
        assert found[1][1].get_parent() is found[2][1].get_parent()
        assert renderer.windows[nid].get_preferred_size()[0].width == 350
        one = labels(manager.notify('a', summary='one', body='only', hints=hints))
        assert [t for t, _w in one] == ['only', '-1:15']
        none = labels(manager.notify('a', summary='none', hints=hints))
        assert none[-1][0] == '-1:15'
        # a tag over the line break is not torn apart
        over = labels(manager.notify('a', summary='over', body='<b>x\\ny</b>', hints=hints))
        assert over[0][0] == 'x\\ny' and over[-1][0] == '-1:15'
        assert 'markup' not in stream.getvalue(), stream.getvalue()
    """)


def test_the_image_caption_is_centered_under_the_picture(display):
    run_wrap(display, """
        import time
        manager, renderer = setup('position: {follow: none}\\nimage: {size: 60}')
        image = picture(60)
        def captions(nid):
            return [w for w in widgets(renderer.windows[nid], Gtk.Label)
                    if w.get_style_context().has_class('image-caption')]
        def pictures(nid):
            return [w for w in widgets(renderer.windows[nid], Gtk.Image) if w.get_style_context().has_class('image')]
        def settle(widget):          # until GTK has laid it out, at most 5 s
            end = time.monotonic() + 5
            while widget.get_allocation().width <= 1 and time.monotonic() < end:
                Gtk.main_iteration_do(False)
                time.sleep(0.005)
        for text, cut in (('<b>ab</b>', False), ('word ' * 40, True)):
            nid = manager.notify('a', summary='s', body='b', hints={'image-path': image,
                                                                    'x-notifyd-image-caption': text})
            (label,), (shown,) = captions(nid), pictures(nid)
            settle(label)
            assert (label.get_ellipsize() != 0) is cut
            a, b = label.get_allocation(), shown.get_allocation()
            assert b.width == 60 and a.width <= 60 and a.y >= b.y + b.height, (a.y, a.width, b.y, b.height, b.width)
            assert abs((a.x + a.width / 2) - (b.x + b.width / 2)) <= 1, (a.x, a.width, b.x, b.width)
            assert renderer.windows[nid].get_preferred_size()[0].width == 350
        # nothing to be under, or nothing in it
        caption, with_picture = {'x-notifyd-image-caption': 'x'}, {'image-path': image}
        assert not captions(manager.notify('a', summary='no picture', hints=caption))
        assert not captions(manager.notify('a', summary='hidden', hints={
            **with_picture, 'x-notifyd-hide-parts': 'image', **caption}))
        assert not captions(manager.notify('a', summary='blank', hints={
            **with_picture, 'x-notifyd-image-caption': ' '}))
        assert 'markup' not in stream.getvalue(), stream.getvalue()
        broken = manager.notify('a', summary='broken', hints={**with_picture, 'x-notifyd-image-caption': '<b>x'})
        assert captions(broken)[0].get_text() == '<b>x' and 'markup' in stream.getvalue()
    """)


def test_hidden_ones_in_the_center(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, mpris: false}\\n')
        center = renderer.center
        nid = manager.notify('a', summary='x', timeout=0)
        manager.hide(nid)
        assert nid not in renderer.windows
        manager.hide_app('build')
        center.toggle('show')
        def unhide_buttons():
            center.refresh()
            return [b for b in widgets(center.window, Gtk.Button) if b.get_label() == 'Unhide']
        found = unhide_buttons()
        assert len(found) == 2, found                         # the app's row, and the card
        found[0].clicked()
        assert manager.hidden_apps == [] and manager.hidden == [nid]
        center.dirty = True
        found = unhide_buttons()
        assert len(found) == 1
        found[0].clicked()
        assert manager.hidden == [] and nid in renderer.windows
        center.dirty = True
        center.refresh()
        center.move_to(0)
        center.hide_selected()                                # h
        assert manager.hidden == [nid]
    """)


def test_the_users_gtk_css_does_not_take_over(display, tmp_path, monkeypatch):
    # a gtk.css that imports a theme restyles every bar and button, at a higher priority than an application's
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    (tmp_path / 'gtk-3.0').mkdir()
    (tmp_path / 'gtk-3.0' / 'gtk.css').write_text('progressbar progress { background-color: #29a4bd; }')
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}')
        nid = manager.notify('a', summary='x', hints={'value': 40, 'hlcolor': '#ff0000'})
        bar = widgets(renderer.windows[nid], Gtk.ProgressBar)[0]
        for _ in range(50):
            Gtk.main_iteration_do(False)
        path = bar.get_path().copy()
        for name in ('trough', 'progress'):
            path.append_type(Gtk.ProgressBar)
            path.iter_set_object_name(-1, name)
        context = Gtk.StyleContext()
        context.set_path(path)
        context.set_parent(bar.get_style_context())
        context.set_screen(renderer.screen)
        context.add_provider(renderer.provider, 0)
        color = context.get_property('background-color', Gtk.StateFlags.NORMAL)
        assert (color.red, color.green) == (1, 0), color.to_string()
    """)


def test_links_past_the_cap_go_through_notifyd(display):
    run_gtk(display, """
        for config, hints in (('body: {max-lines: 1}', {}), ('body: {max-lines: 0}', {'x-notifyd-max-height': 60})):
            manager, renderer = setup('position: {follow: none}\\n' + config)
            body = 'one\\n<a href="file:///x">two</a>\\n<a href="action:go">three</a>\\nfour\\nfive\\nsix\\nseven'
            nid = manager.notify('a', summary='s', body=body, actions=['go', 'Go'], hints=hints)
            label = renderer.bodies[nid][0]
            assert 'three' not in label.get_text(), label.get_text()
            renderer.expand(nid, True)
            assert 'three' in label.get_text()
            assert 'action:' not in label.get_label()                   # its look is the sender's, not a link's
            assert [key for key, _start, _end in renderer.action_labels[label][1]] == ['go']
            stream.truncate(0)
            assert label.emit('activate-link', 'file:///x') is True     # handled: GTK does not open it
            assert 'link not opened' in stream.getvalue()
            renderer.expand(nid, False)
            assert label not in renderer.action_labels
            manager.close_all()
    """)


def test_locking_closes_the_center(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, mpris: false}')
        nid = manager.notify('a', summary='s')
        renderer.center.show()
        manager.set_locked(True)
        assert not renderer.center.visible and not renderer.windows
        manager.set_locked(False)
        assert nid in renderer.windows
    """)


def test_a_long_end_does_not_widen_the_popup(display):
    run_gtk(display, """
        manager, renderer = setup()
        for hint in ('x-notifyd-title-end', 'x-notifyd-body-end'):
            for text, cut in (('12 of 30', False), ('word ' * 40, True)):
                nid = manager.notify('a', summary='s ' + text + hint, body='b', hints={hint: text})
                window = renderer.windows[nid]
                assert window.get_preferred_size()[0].width == 350, window.get_preferred_size()[0].width
                end = [w for w in widgets(window, Gtk.Label) if w.get_text() == text][0]
                assert (end.get_ellipsize() != 0) is cut
                manager.close(nid)
    """)


def test_height_stays_under_max_height(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\nheight: 300\\nmax-height: 120')
        nid = manager.notify('a', summary='s')
        assert renderer.windows[nid].get_preferred_size()[1].height == 120
    """)


def test_a_bad_style_in_the_center_leaves_the_popups_alone(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\nrules:\\n- match: {app: good}\\n'
                                  '  style: {background: "#112233"}\\n'
                                  'style: {background: nonsense}\\ncenter: {keyboard: false, mpris: false}')
        nid = manager.notify('good', summary='s')
        stream.truncate(0)
        renderer.center.show()
        assert 'center: style CSS' in stream.getvalue(), stream.getvalue()
        assert '#112233' in renderer.provider.to_string() or 'rgb(17,34,51)' in renderer.provider.to_string()
    """)


def test_enter_in_the_center_unhides(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, mpris: false}')
        nid = manager.notify('a', summary='s', hints={'x-notifyd-click-hide': True})
        manager.hide(nid)
        renderer.center.show()
        renderer.center.move(0)
        renderer.center.activate()
        assert manager.hidden == [] and manager.displayed == [nid]
    """)


def test_the_center_stays_while_a_reply_is_typed(display):
    run_gtk(display, """
        from types import SimpleNamespace
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, mpris: false}')
        nid = manager.notify('a', summary='s', actions=['inline-reply', 'Reply'])
        center = renderer.center
        center.reply_to(nid)
        left = SimpleNamespace(mode=Gdk.CrossingMode.NORMAL, detail=Gdk.NotifyType.NONLINEAR, x_root=-9, y_root=-9)
        center.on_leave(None, left)
        assert center.visible
        center.window.set_focus(None)
        center.on_leave(None, left)
        assert not center.visible
    """)


def test_capital_h_in_the_center_hides_the_app(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, mpris: false}')
        nid = manager.notify('a', summary='s')
        center = renderer.center
        center.show()
        center.move(0)
        center.hide_app_selected()
        assert manager.hidden_apps == ['a'] and manager.hidden == [nid]
        manager.hide_app('a', 60)
        center.rebuild()
        assert any('a is hidden until' in w.get_text() for w in widgets(center.window, Gtk.Label))
        center.move(0)
        center.hide_app_selected()
        assert manager.hidden_apps == [] and manager.displayed == [nid]
    """)


def test_long_button_labels_do_not_widen_the_popup_off_the_screen(display):
    run_gtk(display, """
        manager, renderer = setup()
        def wide(*labels, hints=None):
            actions = [part for i, label in enumerate(labels) for part in (f'k{i}', label)]
            window = renderer.windows[manager.notify('a', summary='s', actions=actions, hints=hints or {})]
            return window, window.get_preferred_size()[0].width
        window, width = wide('W' * 8000, 'ok')
        assert 350 <= width <= 800, width
        button = widgets(window, Gtk.Button)[0]
        assert button.get_tooltip_text() == 'W' * 8000
        window, width = wide(*['W' * 300] * 400)
        assert width <= 1200 and len(widgets(window, Gtk.Button)) == 12, width
        window, _width = wide('Change layout', 'Keep')              # short ones are left whole
        assert all(b.get_tooltip_text() is None for b in widgets(window, Gtk.Button))
        assert all(b.get_child().get_ellipsize() == 0 for b in widgets(window, Gtk.Button))
    """)


def test_a_huge_picture_file_is_not_decoded(display, tmp_path):
    run_gtk(display, """
    import os, struct, zlib
    def chunk(kind, data):
        return struct.pack('>I', len(data)) + kind + data + struct.pack('>I', zlib.crc32(kind + data))
    path = os.environ['PICTURE']
    with open(path, 'wb') as out:          # the header says 20000x20000; the rest is never read
        out.write(b'\\x89PNG\\r\\n\\x1a\\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 20000, 20000, 8, 2, 0, 0, 0))
                  + chunk(b'IDAT', zlib.compress(bytes(1000))) + chunk(b'IEND', b''))
    manager, renderer = setup()
    nid = manager.notify('a', summary='s', hints={'image-path': path})
    assert nid in renderer.windows
    assert 'too large (20000x20000 pixels)' in stream.getvalue(), stream.getvalue()
    """, PICTURE=str(tmp_path / 'huge.png'))


def test_the_center_keeps_its_place_and_its_keys(display):
    run_gtk(display, """
    import time
    manager, renderer = setup('history: {persist: false}\\nposition: {follow: none}')
    center = renderer.center
    for i in range(30):
        manager.close(manager.notify('a', summary=f's{i}', body='one\\ntwo'), 2)
    def pump(seconds=0.4):
        end = time.time() + seconds
        while time.time() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)
    def top_card():                                # (summary, px scrolled past it) of the first in view
        value = center.scroll.get_vadjustment().get_value()
        return next((entry['summary'], value - center.card_top(box)) for box, entry, _o in center.cards
                    if center.card_top(box) + box.get_allocated_height() > value)
    center.toggle('show')
    pump()
    center.scroll.get_vadjustment().set_value(400)
    pump()
    before = top_card()
    manager.notify('a', summary='new')             # above what is in view
    pump()
    assert top_card() == before, (before, top_card())
    center.scroll.get_vadjustment().set_value(0)
    pump()
    manager.notify('a', summary='newer')
    pump()
    assert center.scroll.get_vadjustment().get_value() == 0     # at the top it stays there: the new one shows

    # a key with Super is the window manager's
    count, shown = len(manager.history), list(manager.displayed)
    center.select(len(center.cards) - 1)
    event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    event.keyval, event.state = Gdk.KEY_d, Gdk.ModifierType.MOD4_MASK
    assert center.on_key(None, event) is False and len(manager.history) == count
    event.state = Gdk.ModifierType(0)
    assert center.on_key(None, event) is True and len(manager.history) == count - 1

    # clicks on a closed card: middle forgets it, right shows its details, a click closes those, left shows it
    class Click:
        def __init__(self, button):
            self.button, self.time = button, -1
    closed = [entry for _b, entry, opened in center.cards if not opened]
    center.on_history_click(closed[0], Click(2))
    assert closed[0] not in list(manager.history)
    center.on_history_click(closed[1], Click(3))
    assert center.help_window is not None
    center.on_history_click(closed[1], Click(1))
    assert center.help_window is None and list(manager.displayed) == shown
    center.on_history_click(closed[1], Click(1))
    assert len(manager.displayed) == len(shown) + 1

    # hidden in the middle of a drag: it is built again all the same
    center.dragging = True
    center.hide()
    assert center.dragging is False
    asked = []
    center.request_volume = lambda: asked.append(1)
    center.tick()
    assert center.ticker is None and not asked     # closed: the clock's timer ends
    center.show()
    center.clock.set_text('old')
    asked.clear()
    assert center.tick() is True and asked == [1] and center.clock.get_text() != 'old'
    """)


WRAP_PRELUDE = """
from gi.repository import GdkPixbuf
import tempfile, os
def picture(size):
    path = os.path.join(tempfile.mkdtemp(), f'p{size}.png')
    pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, size, size)
    pixbuf.fill(0xff8800ff)
    pixbuf.savev(path, 'png', [], [])
    return path
def texts(box):
    return [w.get_text() for w in widgets(box, Gtk.Label)
            if set(w.get_style_context().list_classes()) & {'title', 'body', 'body-end'}]
def split(nid):
    window = renderer.windows[nid]
    below = [w for w in widgets(window, Gtk.Box) if w.get_style_context().has_class('below-image')]
    content = [w for w in widgets(window, Gtk.Box) if w.get_style_context().has_class('content')][0]
    return texts(content), texts(below[0]) if below else []
BODY = 'bar\\nlegend\\nmemory\\nprograms wait\\nzsh 13 GB'
"""


def run_wrap(display, script):
    return run_gtk(display, WRAP_PRELUDE + textwrap.dedent(script))


def test_wrap_puts_body_lines_from_a_line_number_under_the_picture(display):
    run_wrap(display, """
        manager, renderer = setup('position: {follow: none}\\nimage: {size: 60}\\n'
                                  'rules: [{match: {app: powerd}, image: {wrap: 4}}]')
        image = picture(60)
        nid = manager.notify('powerd', summary='Memory almost full', body=BODY, hints={'image-path': image})
        beside, below = split(nid)
        assert beside == ['Memory almost full', 'bar\\nlegend'], beside          # lines 1-3: title, bar, legend
        assert below == ['memory\\nprograms wait\\nzsh 13 GB'], below            # line 4 on: the full width
        window = renderer.windows[nid]
        under = [w for w in widgets(window, Gtk.Box) if w.get_style_context().has_class('below-image')][0]
        card = under.get_parent()
        names = [c.get_style_context().list_classes() for c in card.get_children()]
        place = [i for i, c in enumerate(names) if 'below-image' in c]
        assert place == [[i for i, c in enumerate(names) if 'content' in c][0] + 1], names
        # the sender's hint asks the same; a rule's wrap wins over it
        sent = manager.notify('mail', summary='t', body=BODY, hints={'image-path': image, 'x-notifyd-wrap': '3'})
        assert split(sent) == (['t', 'bar'], ['legend\\nmemory\\nprograms wait\\nzsh 13 GB'])
        ruled = manager.notify('powerd', summary='t', body=BODY, hints={'image-path': image, 'x-notifyd-wrap': '2'})
        assert split(ruled)[0] == ['t', 'bar\\nlegend']
        # past the last line, or no picture: as before
        assert split(manager.notify('mail', summary='t', body='a\\nb', hints={'image-path': image,
                                                                            'x-notifyd-wrap': '9'}))[1] == []
        plain = manager.notify('mail', summary='t', body=BODY, hints={'x-notifyd-wrap': '2'})
        assert split(plain)[1] == []
        # the title hidden: the body's first line is line 1
        hidden = manager.notify('mail', summary='t', body=BODY, hints={'image-path': image, 'x-notifyd-wrap': '2',
                                                                    'x-notifyd-hide-parts': 'title'})
        assert split(hidden) == (['bar'], ['legend\\nmemory\\nprograms wait\\nzsh 13 GB'])
        assert 'markup' not in stream.getvalue(), stream.getvalue()
    """)


def test_wrap_keeps_tags_the_last_line_progress_and_max_lines_under_the_picture(display):
    run_wrap(display, """
        manager, renderer = setup('position: {follow: none}\\nimage: {size: 60, wrap: 3}\\nbody: {max-lines: 4}')
        image = picture(60)
        # a tag over the break is closed and opened again; the last-line row and the bar follow the lines
        nid = manager.notify('a', summary='t', body='<b>one\\ntwo</b>\\nthree\\nfour\\nfive\\nsix',
                             hints={'image-path': image, 'x-notifyd-body-end': 'END', 'value': 40})
        beside, below = split(nid)
        assert beside == ['t', 'one'], beside
        assert below[0].startswith('two\\nthree') and below[-1] == 'END', below
        window = renderer.windows[nid]
        under = [w for w in widgets(window, Gtk.Box) if w.get_style_context().has_class('below-image')][0]
        assert widgets(under, Gtk.ProgressBar) or [w for w in widgets(under) if 'Progress' in type(w).__name__]
        bold = [w for w in widgets(under, Gtk.Label) if w.get_text().startswith('two')][0]
        assert bold.get_attributes() is not None or '<b>' in bold.get_label()
        # max-lines counts the whole body; hovering shows the rest of the part under the picture
        label, lines, full, capped = renderer.bodies[nid]
        assert label is bold and lines == 3 and capped is not None and 'five' in full  # 4 - the one beside
        assert 'five' not in label.get_text()          # ('six' is the last-line row's)
        renderer.expand(nid, True)
        assert 'five' in label.get_text()
        renderer.expand(nid, False)
        assert 'five' not in label.get_text()
    """)


def test_wrap_auto_moves_the_lines_that_start_below_the_picture(display):
    run_wrap(display, """
        manager, renderer = setup('position: {follow: none}\\nimage: {wrap: auto}\\nbody: {max-lines: 0}')
        body = '\\n'.join(f'line {i}' for i in range(1, 13))
        kept = {}
        for size in (20, 60, 120):
            manager.config.settings['image']['size'] = size
            nid = manager.notify('a', summary='t', body=body, hints={'image-path': picture(size)})
            beside, below = split(nid)
            n = beside[1].count('\\n') + 1 if len(beside) > 1 else 0
            kept[size] = n
            assert below and below[0].startswith(f'line {n + 1}\\n'), (size, beside, below)
            # each line kept beside starts above the picture's bottom, the first one under it does not
            window = renderer.windows[nid]
            image = [w for w in widgets(window, Gtk.Image)][-1]
            assert n == 0 or image.get_preferred_height()[1] > 0
        assert kept[20] <= kept[60] <= kept[120] and kept[20] < kept[120], kept
        # a short body that fits beside the picture stays there
        manager.config.settings['image']['size'] = 120
        short = manager.notify('a', summary='t', body='one\\ntwo', hints={'image-path': picture(120)})
        assert split(short)[1] == []
    """)


def test_the_center_marks_what_was_missed_until_the_next_opening(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ntimeout: 1s\\ncenter: {keyboard: false, mpris: false}')
        center = renderer.center
        def marked():
            return [e['summary'] for box, e, _o in center.cards
                    if 'unread' in box.get_child().get_style_context().list_classes()]
        manager.notify('a', summary='missed')
        manager.scheduler.advance(1000)
        manager.close(manager.notify('a', summary='dismissed'), 2)
        center.show()
        assert marked() == ['missed'], marked()
        center.show()                                          # already open: it stays marked
        assert marked() == ['missed']
        center.hide()
        center.show()
        assert marked() == [] and len(center.cards) == 2
    """)


def test_one_left_open_after_its_time_in_the_center(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ntimeout: 1s\\non-expire: hide\\n'
                                  'center: {keyboard: false, mpris: false}')
        invoked = []
        manager.on_action = lambda nid, key: invoked.append((nid, key))
        nid = manager.notify('a', summary='s', actions=['open', 'Open'])
        other = manager.notify('a', summary='other')
        manager.scheduler.advance(1000)
        assert nid not in renderer.windows
        center = renderer.center
        center.show()
        button, = [b for b in widgets(center.window, Gtk.Button) if b.get_label() == 'Open']
        button.clicked()
        assert invoked == [(nid, 'open')] and list(manager.expired) == [other]
        center.refresh()
        center.move_to(0)
        center.hide_selected()                                 # h: it shows again
        assert manager.displayed == [other]
        manager.scheduler.advance(1000)
        center.clear()
        assert manager.active == {}
    """)


def test_how_times_are_written(display):
    run_gtk(display, """
        import time
        manager, renderer = setup('position: {follow: none}\\ntime-format: "%Y at %H"\\n'
                                  'rules: [{match: {app: ruled}, time-format: "<%d>"}]\\n'
                                  'center: {keyboard: false, mpris: false}')
        def times(root):
            return [w.get_text() for w in widgets(root, Gtk.Label)
                    if {'time', 'center-time'} & set(w.get_style_context().list_classes())]
        now = time.localtime()
        nid = manager.notify('a', summary='s')
        plain, day = time.strftime('%Y at %H', now), time.strftime('<%d>', now)
        assert times(renderer.windows[nid]) == [plain]
        assert times(renderer.windows[manager.notify('ruled', summary='s')]) == [day]
        center = renderer.center
        center.show()
        assert times(center.window) == [plain, day, plain], times(center.window)
        center.hide()
        manager.config.settings['center']['time-format'] = 'relative'
        manager.active[nid].received -= 300
        center.dirty = True
        center.show()
        assert times(center.window) == [plain, 'now', '5 min ago'], times(center.window)
        center.ages = [(label, when - 60) for label, when in center.ages]
        center.tick()                                          # they go on while it is open
        assert times(center.window) == [plain, '1 min ago', '6 min ago']
    """)


def test_the_center_groups_by_a_rules_group(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\ncenter: {keyboard: false, mpris: false, group: true}\\n'
                                  "rules: [{match: {app: web}, group: '{summary}'}]")
        for app, summary in (('web', 'x.org'), ('web', 'y.org'), ('mail', 'Ann'), ('web', 'x.org')):
            manager.close(manager.notify(app, summary=summary, body='b'))
        center = renderer.center
        center.show()
        heads = [w for w in widgets(center.window) if 'center-group' in w.get_style_context().list_classes()]
        assert [widgets(h, Gtk.Label)[0].get_text()[2:] for h in heads] == ['x.org', 'mail', 'y.org']
        assert [widgets(h, Gtk.Label)[1].get_text() for h in heads] == ['2', '1', '1']
        clear = [b for b in widgets(heads[0], Gtk.Button)][0]
        clear.clicked()                                        # its x forgets that site only
        assert [e['summary'] for e in manager.history] == ['y.org', 'Ann']
    """)


TWO_MONITORS = """
        def area(x, y, width, height):
            found = Gdk.Rectangle()
            found.x, found.y, found.width, found.height = x, y, width, height
            return found
        areas = [area(0, 0, 640, 1024), area(640, 0, 640, 700)]
        GtkRenderer.monitors = lambda self: areas
        def at(key):
            window = renderer.windows[key]
            x, y = window.get_position()
            return x, y, window.get_preferred_size()[1].height
"""


def test_a_popup_on_every_monitor(display):
    run_gtk(display, TWO_MONITORS + """
        from types import SimpleNamespace
        manager, renderer = setup('position: {monitor: all, anchor: top-right, margin: [30, 5]}\\n'
                                  'max-visible: 2\\nbody: {max-lines: 1}\\ntimeout-bar: true')
        first = manager.notify('a', summary='one', body='l1\\nl2\\nl3', actions=['open', 'Open'])
        assert at(first)[:2] == (640 - 5 - 350, 30) and at((first, 1))[:2] == (1280 - 5 - 350, 30)
        second = manager.notify('a', summary='two')                # newest on top, on each
        for key in (first, second), ((first, 1), (second, 1)):
            assert at(key[0])[1] == 30 + at(key[1])[2] + 10
        third = manager.notify('a', summary='waits')
        assert third not in renderer.windows and (third, 1) not in renderer.windows
        assert [renderer.waiting_labels[k].get_text() for k in (first, (first, 1))] == ['+1', '+1']

        # the pointer on one: it alone expands, the clock stops for both
        def event(x, y):
            return SimpleNamespace(x_root=x, y_root=y, detail=Gdk.NotifyType.NONLINEAR)
        x, y, _h = at((first, 1))
        renderer.on_enter(None, event(x + 5, y + 5), (first, 1))
        renderer.on_popup_motion(None, event(x + 6, y + 6), (first, 1))
        assert first in manager.hovered and renderer.expanded == {(first, 1)}
        manager.notify('a', replaces_id=first, summary='new', body='l1\\nl2\\nl3', actions=['open', 'Open'])
        assert renderer.expanded == {(first, 1)}                  # an update of the one under the pointer too
        for key in (first, (first, 1)):
            assert 'new' in [w.get_text() for w in widgets(renderer.windows[key], Gtk.Label)]
        renderer.on_leave(None, event(0, 0), (first, 1))
        assert manager.hovered == {} and renderer.expanded == set()

        # one monitor less, then back
        gone = areas.pop()
        renderer.screen.emit('monitors-changed')
        assert set(renderer.windows) == {first, second}
        areas.append(gone)
        renderer.screen.emit('monitors-changed')
        assert set(renderer.windows) == {first, second, (first, 1), (second, 1)}
        assert at((second, 1))[:2] == (1280 - 5 - 350, 30)

        # its button on the other monitor answers for both, and all that belonged to it goes
        [b for b in widgets(renderer.windows[(first, 1)], Gtk.Button)][0].clicked()
        assert first not in manager.active and (first, 1) not in renderer.windows
        assert third in renderer.windows and (third, 1) in renderer.windows      # the one that waited
        manager.close_all()
        for kept in (renderer.windows, renderer.bodies, renderer.timeout_bars, renderer.waiting_labels,
                     renderer.window_scopes, renderer.fade_out, renderer.entered, renderer.areas):
            assert not kept, kept
    """)


def test_a_rule_for_every_monitor_goes_below_the_main_stack(display):
    run_gtk(display, TWO_MONITORS + """
        manager, renderer = setup('position: {follow: none}\\nrules:\\n'
                                  '- match: {urgency: critical}\\n  position: {monitor: all}\\n')
        renderer.monitor_geometry = lambda position=None: areas[0]
        loud = manager.notify('a', summary='disk', hints={'urgency': 2})
        assert at(loud)[1] == at((loud, 1))[1] == 30
        plain = manager.notify('a', summary='hi')
        assert (plain, 1) not in renderer.windows and at(plain)[1] == 30
        assert at(loud)[1] == 30 + at(plain)[2] + 10 and at((loud, 1))[1] == 30   # below it, where there is one
        manager.close(plain)
        assert at(loud)[1] == 30
        # a reload that takes the rule away leaves one
        manager.reload(load_config(text='position: {follow: none}'))
        assert set(renderer.windows) == {loud}
    """)


def test_the_center_is_on_one_monitor(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none, monitor: all}\\ncenter: {keyboard: false, mpris: false}')
        renderer.center.show()
        assert renderer.center.window.get_position()[0] == 1280 - 400
        assert len(renderer.monitors()) == 1 and 'no such monitor' not in stream.getvalue()
        nid = manager.notify('a', summary='s')
        assert list(renderer.windows) == [nid]
    """)


def test_the_activation_time_is_the_clicks(display):
    run_gtk(display, """
        manager, renderer = setup('position: {follow: none}\\nclick: {left: default-action}')
        times = []
        manager.on_action = lambda nid, key: times.append((key, renderer.event_time()))
        nid = manager.notify('a', summary='s', actions=['default', 'Open'])
        window = renderer.windows[nid]
        while Gtk.events_pending():
            Gtk.main_iteration()
        for kind in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            event = Gdk.Event.new(kind)
            event.button.window = window.get_window().get_children()[0]   # the event box's
            event.button.button, event.button.time, event.button.x, event.button.y = 1, 4242, 5, 5
            event.button.x_root, event.button.y_root = 5, 5
            event.set_device(Gdk.Display.get_default().get_default_seat().get_pointer())
            Gtk.main_do_event(event)
        assert times == [('default', 4242)], times
        nid = manager.notify('a', summary='s', actions=['default', 'Open'])
        manager.invoke(nid, 'default')                         # ctl: no event
        assert times[1] == ('default', 0)
    """)
