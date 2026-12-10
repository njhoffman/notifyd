import atexit
import contextlib
import io
import os
import select
import shutil
import subprocess
import tempfile

import pytest

os.environ.setdefault('GIO_USE_VFS', 'local')   # no gvfs daemon for file monitors in tests

from fakes import FakeScheduler, RecordingRenderer
from notifyd.config import load_config
from notifyd.log import EventLog
from notifyd.manager import Manager

# every test, and every process one starts, caches here: a daemon prunes the thumbnails its history does not
# name, so one on the real cache would delete the user's
os.environ['XDG_CACHE_HOME'] = tempfile.mkdtemp(prefix='notifyd-tests-cache.')
atexit.register(shutil.rmtree, os.environ['XDG_CACHE_HOME'], ignore_errors=True)
# and has no fonts, icons or themes of the user's: with thousands of fonts, the first popup of each process
# takes seconds to draw
os.environ['XDG_DATA_HOME'] = os.path.join(os.environ['XDG_CACHE_HOME'], 'data')


# the files whose tests take seconds: they start first, so a parallel run (just test) does not end on them
SLOW_FILES = ('test_demo', 'test_daemon', 'test_preview', 'test_center', 'test_gtk_features')


def pytest_collection_modifyitems(items):
    items.sort(key=lambda item: item.path.stem not in SLOW_FILES)


_counted = []


@pytest.hookimpl(optionalhook=True)
def pytest_xdist_node_collection_finished(node, ids):
    """Under pytest-xdist: say how many tests there are the way a plain run does (test-progress reads it)."""
    if not _counted:
        _counted.append(True)
        terminal = node.config.pluginmanager.get_plugin('terminalreporter')
        terminal.write_line(f'collected {len(ids)} items')


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_logreport(report):
    """And print each result as a plain run does: not `[gw3] [ 5%] PASSED name`, but `name PASSED`."""
    if hasattr(report, 'node'):
        del report.node


@contextlib.contextmanager
def xvfb(screen='1280x720x24'):
    """An Xvfb of its own with one SCREEN; its display (':5'). It picks a free one itself and says so once
    it listens: a number of our choosing could be another run's, or one a crashed run left behind."""
    read, write = os.pipe()
    proc = subprocess.Popen(['Xvfb', '-displayfd', str(write), '-screen', '0', screen], pass_fds=(write,),
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write)
    try:
        with os.fdopen(read) as answer:
            ready = select.select([answer], [], [], 20)[0]
            number = answer.readline().strip() if ready else ''
        assert number, 'Xvfb did not start'
        yield f':{number}'
    finally:
        proc.terminate()
        proc.wait(5)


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
