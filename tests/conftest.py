import atexit
import io
import os
import shutil
import tempfile
import time

import pytest

os.environ.setdefault('GIO_USE_VFS', 'local')   # no gvfs daemon for file monitors in tests

from notifyd.config import load_config
from notifyd.log import EventLog
from notifyd.manager import Manager

# every test, and every process one starts, caches here: a daemon prunes the thumbnails its history does not
# name, so one on the real cache would delete the user's
os.environ['XDG_CACHE_HOME'] = tempfile.mkdtemp(prefix='notifyd-tests-cache.')
atexit.register(shutil.rmtree, os.environ['XDG_CACHE_HOME'], ignore_errors=True)


class FakeScheduler:
    """Timers on a clock the test moves with advance(ms)."""

    def __init__(self):
        self.time = 0
        self.timers = {}
        self.next = 1

    def now(self):
        return self.time

    def call_later(self, ms, fn):
        handle = self.next
        self.next += 1
        self.timers[handle] = (self.time + ms, fn)
        return handle

    def cancel(self, handle):
        self.timers.pop(handle, None)

    def advance(self, ms):
        end = self.time + ms
        while True:
            due = [(when, handle) for handle, (when, _fn) in self.timers.items() if when <= end]
            if not due:
                break
            when, handle = min(due)
            self.time = when
            _when, fn = self.timers.pop(handle)
            fn()
        self.time = end


class RecordingRenderer:
    def __init__(self):
        self.calls = []

    def show(self, n):
        self.calls.append(('show', n.id))

    def update(self, n):
        self.calls.append(('update', n.id))

    def close(self, nid):
        self.calls.append(('close', nid))


def wait_for_xvfb(display, timeout=10):
    """Wait until the Xvfb on DISPLAY (':71') listens on its socket: a fixed sleep is too short when the
    machine is busy, and GTK then cannot open the display."""
    socket = f'/tmp/.X11-unix/X{display.lstrip(":")}'
    end = time.monotonic() + timeout
    while not os.path.exists(socket) and time.monotonic() < end:
        time.sleep(0.05)
    time.sleep(0.1)                               # listening a moment after the socket appears
    assert os.path.exists(socket), f'Xvfb {display} did not start'


@pytest.fixture
def make_manager(tmp_path):
    """make_manager(config_text) -> (manager, scheduler, renderer, events, closed, actions)."""
    def make(text='', state_path=None, thumbs_path=None, filter_runner=None):
        config = load_config(text=text)
        log = EventLog(stream=io.StringIO(), color='never')
        events = []
        log.listeners.append(events.append)
        scheduler = FakeScheduler()
        renderer = RecordingRenderer()
        closed, actions = [], []
        ran, ran_env, sounds, idle = [], [], [], [0]
        manager = Manager(config, log, scheduler, renderer,
                          on_closed=lambda nid, reason: closed.append((nid, reason)),
                          on_action=lambda nid, key: actions.append((nid, key)),
                          runner=lambda command, n, what='run', env=None: (
                              ran.append((what, command, n.id)), ran_env.append(dict(env or {}))),
                          sound=sounds.append, idle=lambda: idle[0], state_path=state_path,
                          thumbs_path=thumbs_path, filter_runner=filter_runner)
        manager.ran, manager.sounds, manager.idle_ms = ran, sounds, idle   # for tests to look at and set
        manager.ran_env = ran_env                                          # the extra env of each run
        manager.start()
        return manager, scheduler, renderer, events, closed, actions
    return make
