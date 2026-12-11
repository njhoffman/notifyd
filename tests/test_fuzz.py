"""Random notifications through Server.dispatch to a drawn popup: whatever a sender or a filter sends, nothing
raises, GTK has nothing critical to say and none takes long. The seeds are fixed, so a failure repeats."""

import shutil

import pytest

from test_gtk_features import display, run_gtk  # noqa: F401

pytestmark = pytest.mark.skipif(not shutil.which('Xvfb'), reason='needs Xvfb')

FUZZ = """
    import random, re, time, traceback
    from unittest.mock import MagicMock
    from pathlib import Path
    import cairo
    from gi.repository import GLib
    from notifyd.server import IFACE, Server

    SEED, COUNT, LIMIT = %d, 90, 1.0                  # LIMIT: seconds of CPU time (wall time, on a busy machine, lies)
    rng = random.Random(SEED)
    source = ''.join(f.read_text() for f in Path(sys.argv[1]).rglob('*.py'))
    HINTS = sorted(set(re.findall(r"'(x-[a-z]+-[a-z-]+[a-z])'", source))) + [
        'urgency', 'value', 'category', 'desktop-entry', 'transient', 'resident', 'action-icons', 'image-path',
        'fgcolor', 'bgcolor', 'frcolor', 'hlcolor', 'sound-name', 'made-up']
    PIECES = ['<b>', '</b>', '<i>', '</span>', '<span class="accent">', '<span foreground="red">', '<a href="x:y">',
              '</a>', '<a href="action:yes">', '<br>', '<img src="x" alt="y">', '&amp;', '&', '&nbsp;', '&#0;',
              '&#x110000;', '&#xd800;', '<', '>', '<!--', ']]>', '"', "'", '{', '}', '{0}', '{app}', '%%s', '\\\\n',
              chr(10), chr(13), chr(9), chr(1), chr(27) + '[31m', chr(0x202e) + 'rtl', chr(0x5d0) * 5, chr(0x1f600),
              'e' + chr(0x301) * 40, chr(0xfffd), chr(0xfffe), 'word ', 'your code is 123456 ', 'W' * 300, 'a b ' * 200,
              'code' + ' ' * 4000, 'zip code 90210 ' * 100]
    SCALARS = [0, 1, -1, 2, 99, 100, 2**31 - 1, -2**31, True, False, 0.5, float('nan'), float('inf'), '', ' ', '50',
               'true', '#fff', '#12345', 'nope', 'top-center', '100,200', '-5,x', 'dialog-information',
               '/nonexistent.png', 'file:///%%ff', 'title,body,image,actions', '500', '99999999']

    def text():
        return ''.join(rng.choice(PIECES) for _ in range(rng.choice([0, 1, 3, 8, 25])))

    def scalar():
        value = rng.choice([*SCALARS, None])
        return text() if value is None else value

    def variant(value):
        for kind, code in ((bool, 'b'), (int, 'i'), (float, 'd')):
            if isinstance(value, kind):
                return GLib.Variant(code, value)
        return GLib.Variant('s', value)

    def hints():
        found = {rng.choice(HINTS): variant(scalar()) for _ in range(rng.choice([0, 1, 4, 12]))}
        for name in rng.sample(HINTS, 2):
            found[name] = rng.choice([GLib.Variant('as', ['x', text()]), GLib.Variant('(ii)', (1, 2)),
                                      GLib.Variant('a{sv}', {}), GLib.Variant('ay', b'abc'), GLib.Variant('y', 1)])
        if rng.random() < 0.3:                        # pixels that may not be what they say
            w, h = rng.choice([0, 1, 7, -4, 60000]), rng.choice([0, 1, 7, 2**30])
            pixels = (w, h, rng.choice([0, 3, 28, -1]), rng.random() < 0.5, rng.choice([8, 16, 0]),
                      rng.choice([3, 4, 0]), bytes(rng.choice([0, 1, 196])))
            found[rng.choice(['image-data', 'image_data', 'icon_data'])] = GLib.Variant('(iiibiiay)', pixels)
        return found

    def filter_output():
        odd = lambda: rng.choice([scalar(), None, [], {}, [1, {'a': None}], {'x': [scalar()]}])
        keys = ['summary', 'body', 'icon', 'urgency', 'progress', 'skip', 'nope']
        found = {rng.choice(keys): odd() for _ in range(rng.choice([0, 1, 3]))}
        if rng.random() < 0.5:
            found['hints'] = rng.choice([odd(), {rng.choice(HINTS): odd() for _ in range(3)}])
        return found

    raised = []

    def failed(kind, exc, tb):                        # in a GTK callback (the checks below raise it), or this script's
        raised.append(''.join(traceback.format_exception(kind, exc, tb)))
        print(raised[-1], file=sys.stderr)
    sys.excepthook = failed
    manager, renderer = setup('position: {follow: none}\\ntimeout: never\\nfilter: any')
    manager.filter_runner = lambda command, n, timeout_ms, done: done(filter_output(), None)
    server = Server(MagicMock(), manager, MagicMock(), log)
    drawn = 0
    for i in range(COUNT):
        actions = [text() for _ in range(rng.choice([0, 0, 1, 2, 7]))]
        # (an icon is a name or a file here: a URL would be fetched)
        replaces, icon = rng.choice([0, 0, i, 2**32 - 1]), rng.choice(['', 'x', '/', 'a/b'])
        call = GLib.Variant('(susssasa{sv}i)', (text(), replaces, icon, text(), text(), actions, hints(),
                                                rng.choice([-1, 0, 1, 2**31 - 1])))
        start = time.process_time()
        try:
            nid = server.dispatch(IFACE, 'Notify', call, None).unpack()[0]
            window = renderer.windows.get(nid)
            if window is not None:
                drawn += 1
                window.check_resize()                 # GTK lays it out later, and does not draw before
                window.draw(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 800, 1000)))
        except Exception:
            raised.append(traceback.format_exc())
        took = time.process_time() - start
        for _ in range(20):                           # what GTK does later: sizes, animations, idle work
            if not Gtk.events_pending():
                break
            Gtk.main_iteration_do(False)
        assert not raised, f'{i} of seed {SEED}: {call.print_(False)[:3000]}' + chr(10) + raised[0]
        assert took < LIMIT, f'{i} of seed {SEED} took {took:.2f}s: {call.print_(False)[:3000]}'
        if i %% 3 == 0:
            manager.close_all()
    assert drawn > COUNT / 4, drawn
"""


@pytest.mark.parametrize('seed', range(4))
def test_random_notifications(display, seed):  # noqa: F811
    run_gtk(display, FUZZ % seed, G_DEBUG='fatal-criticals')
