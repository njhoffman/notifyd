"""The daemon end to end on a private session bus: notifyd daemon (log only, and GTK under Xvfb),
notifyd send, notifyd ctl and gdbus as the clients."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest
from gi.repository import Gio

from conftest import xvfb
from notifyd import __version__
from notifyd.config import load_config

ROOT = Path(__file__).resolve().parent.parent
NOTIFYD = [sys.executable, str(ROOT / 'bin' / 'notifyd')]

pytestmark = pytest.mark.skipif(not shutil.which('dbus-daemon'), reason='needs dbus-daemon')


@pytest.fixture
def bus(tmp_path):
    proc = subprocess.Popen(['dbus-daemon', '--session', '--nofork', '--print-address=1', '--nosyslog'],
                            stdout=subprocess.PIPE, text=True)
    address = proc.stdout.readline().strip()
    env = {**os.environ, 'DBUS_SESSION_BUS_ADDRESS': address, 'GIO_USE_VFS': 'local',
           'XDG_RUNTIME_DIR': str(tmp_path), 'XDG_CONFIG_HOME': str(tmp_path / 'config'), 'NO_COLOR': '1',
           'XDG_STATE_HOME': str(tmp_path / 'state'), 'XDG_CACHE_HOME': str(tmp_path / 'cache')}
    env.pop('DISPLAY', None)
    yield env
    proc.terminate()
    proc.wait(5)


def run(env, *args, check=True):
    result = subprocess.run([*NOTIFYD, *args], env=env, capture_output=True, text=True, timeout=20)
    if check:
        assert result.returncode == 0, result.stderr
    return result


def wait_until(predicate, timeout=10):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.05)
    return False


_connections = {}


def status(env):
    """The daemon's status on ENV's bus, or None when none answers: asked from here, since each `notifyd ctl`
    is a whole Python to start."""
    from gi.repository import Gio, GLib

    from notifyd.server import CONTROL_IFACE, CONTROL_NAME, OBJECT_PATH
    address = env['DBUS_SESSION_BUS_ADDRESS']
    try:
        if address not in _connections:
            flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            _connections[address] = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
        reply = _connections[address].call_sync(CONTROL_NAME, OBJECT_PATH, CONTROL_IFACE, 'Status', None,
                                                GLib.VariantType('(s)'), Gio.DBusCallFlags.NO_AUTO_START, 5000, None)
    except GLib.Error:
        return None
    return json.loads(reply.unpack()[0])


@pytest.fixture
def daemon(bus, tmp_path):
    def start(config='', *extra, env=None):
        env = env or bus
        path = tmp_path / 'notifyd.yaml'
        path.write_text(config)
        log = open(tmp_path / 'daemon.log', 'w')  # noqa: SIM115 (the daemon writes to it)
        proc = subprocess.Popen([*NOTIFYD, 'daemon', '-c', str(path), '--log-format', 'json', *extra],
                                env=env, stdout=log, stderr=log)
        started.append(proc)
        ready = wait_until(lambda: proc.poll() is not None or status(env) is not None)
        assert ready and proc.poll() is None, (tmp_path / 'daemon.log').read_text()
        return proc
    started = []
    yield start
    for proc in started:
        proc.terminate()
        proc.wait(5)


def events(tmp_path):
    lines = (tmp_path / 'daemon.log').read_text().splitlines()
    return [json.loads(line) for line in lines if line.startswith('{')]


def gdbus(env, method, *args):
    return subprocess.run(['gdbus', 'call', '--session', '--dest', 'org.freedesktop.Notifications',
                           '--object-path', '/org/freedesktop/Notifications', '--method',
                           f'org.freedesktop.Notifications.{method}', *args],
                          env=env, capture_output=True, text=True, timeout=10)


PICTURES = '''
import sys
from gi.repository import Gio, GLib
connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
pixels = GLib.Variant.new_from_bytes(GLib.VariantType('ay'), GLib.Bytes.new(bytes(256 * 256 * 4)), True)
picture = GLib.VariantBuilder(GLib.VariantType('(iiibiiay)'))
for kind, value in (('i', 256), ('i', 256), ('i', 1024), ('b', True), ('i', 8), ('i', 4)):
    picture.add_value(GLib.Variant(kind, value))
picture.add_value(pixels)
hints = {'image-data': picture.end()}
for _ in range(int(sys.argv[1])):
    connection.call_sync('org.freedesktop.Notifications', '/org/freedesktop/Notifications',
                         'org.freedesktop.Notifications', 'Notify',
                         GLib.Variant('(susssasa{sv}i)', ('a', 0, '', 'x', '', [], hints, 0)), None,
                         Gio.DBusCallFlags.NONE, 5000, None)
'''


@pytest.mark.skipif(not hasattr(Gio.DBusConnection, 'register_object_with_closures2'), reason='needs GLib 2.84')
def test_a_message_is_freed_once_it_is_answered(bus, daemon):
    """Each picture is 256 KB: kept, 200 of them would add 50 MB."""
    proc = daemon('rules: [{match: {}, skip: true}]\nhistory: {size: 0}\n', '--renderer', 'none')

    def send(count):
        subprocess.run([sys.executable, '-c', PICTURES, str(count)], env=bus, check=True, timeout=60)
        rss, = (line for line in Path(f'/proc/{proc.pid}/status').read_text().splitlines() if line.startswith('VmRSS'))
        return int(rss.split()[1]) // 1024
    before = send(30)
    after = send(200)
    assert after - before < 20, f'{before} MB, then {after} MB'


def test_daemons_under_test_leave_the_users_thumbnails_alone(bus, daemon, tmp_path):
    """A daemon prunes the thumbnails its history does not name: none here may be on the user's cache."""
    thumb = tmp_path / 'home' / '.cache' / 'notifyd' / 'thumbs' / '1-2-3.png'
    thumb.parent.mkdir(parents=True)
    thumb.write_bytes(b'kept')
    assert Path(bus['XDG_CACHE_HOME']).is_relative_to(tmp_path)
    env = {**bus, 'HOME': str(tmp_path / 'home')}
    daemon('', '--renderer', 'none', env=env)
    nid = run(env, 'send', '-p', 'hi').stdout.strip()
    run(env, 'ctl', 'close', nid)                 # into the history, which prunes
    assert thumb.exists()


def test_the_suites_own_environment_has_a_private_cache():
    assert not Path(os.environ['XDG_CACHE_HOME']).is_relative_to(Path.home())


@pytest.mark.parametrize('script', sorted(p.name for p in (ROOT / 'tools').glob('*.sh')))
def test_tools_with_a_private_state_have_a_private_cache(script):
    for line in (ROOT / 'tools' / script).read_text().splitlines():
        if 'XDG_STATE_HOME=' in line:
            assert 'XDG_CACHE_HOME=' in line


def test_server_information_and_capabilities(bus, daemon):
    daemon('', '--renderer', 'none')
    assert gdbus(bus, 'GetServerInformation').stdout.strip() == f"('notifyd', 'njhoffman', '{__version__}', '1.3')"
    caps = gdbus(bus, 'GetCapabilities').stdout
    for cap in ('body-markup', 'actions', 'x-dunst-stack-tag', 'persistence', 'inline-reply'):
        assert cap in caps


def test_send_replace_tag_and_name(bus, daemon, tmp_path):
    daemon('rules:\n  - match: {app: backdrop}\n    timeout: 12s\n', '--renderer', 'none')
    first = run(bus, 'send', '-p', '-a', 'backdrop', '-u', 'low', 'one').stdout.strip()
    assert run(bus, 'send', '-p', '-r', first, '-a', 'backdrop', 'two').stdout.strip() == first
    tagged = run(bus, 'send', '-p', '--tag', 'vol', '-a', 'Volume', '10%').stdout.strip()
    assert run(bus, 'send', '-p', '--tag', 'vol', '-a', 'Volume', '20%').stdout.strip() == tagged
    named = run(bus, 'send', '-p', '--replace-name', 'job', 'start').stdout.strip()
    assert run(bus, 'send', '-p', '--replaces-process', 'job', 'done').stdout.strip() == named
    status = dict(line.split(None, 1) for line in run(bus, 'ctl', 'status').stdout.splitlines())
    assert status['displayed'] == '3'
    shown = [e for e in events(tmp_path) if e['event'] in ('shown', 'replaced')]
    assert [e['event'] for e in shown] == ['shown', 'replaced', 'shown', 'replaced', 'shown', 'replaced']
    assert shown[0]['n']['timeout'] == 12000 and shown[0]['n']['rules'] == ['backdrop']


def test_close_history_pause_and_reload(bus, daemon, tmp_path):
    daemon('timeout: 30s\n', '--renderer', 'none')
    nid = run(bus, 'send', '-p', '-a', 'app', 'hello', '<b>world</b>').stdout.strip()
    run(bus, 'ctl', 'close', nid)
    history = json.loads(run(bus, 'ctl', 'history', '--json').stdout)
    assert history[-1]['summary'] == 'hello' and history[-1]['closed'] == 'closed'
    # who sent it: the sending process (python3 here, running bin/notifyd) and its parent (this test)
    sender = history[-1]['sender']
    assert sender['pid'] > 0 and sender['process'] == os.path.basename(sys.executable)[:15]
    assert sender['parent']
    run(bus, 'send', '-a', 'app', '-h', 'string:desktop-entry:musicman', 'from an app')
    shown = [e for e in events(tmp_path) if e['event'] == 'shown'][-1]
    assert shown['n']['sender']['desktop_entry'] == 'musicman'
    assert 'hello' in run(bus, 'ctl', 'history').stdout
    assert run(bus, 'ctl', 'pause').stdout.strip() == 'paused'
    run(bus, 'send', '-a', 'app', 'held')
    assert run(bus, 'ctl', 'resume').stdout.strip() == 'resumed'
    assert [e['event'] for e in events(tmp_path)][-2:] == ['resumed', 'shown']
    (tmp_path / 'notifyd.yaml').write_text('timeout: [broken\n')
    result = run(bus, 'ctl', 'reload', check=False)
    assert result.returncode == 1 and result.stdout.startswith('error')
    notices = [n for n in json.loads(run(bus, 'ctl', 'list', '--json').stdout) if n['stack_tag'] == 'notifyd-config']
    assert [n['summary'] for n in notices] == ['config error, kept the last good one']   # one, replaced
    (tmp_path / 'notifyd.yaml').write_text('preset: card\n')
    assert run(bus, 'ctl', 'reload').stdout.startswith('reloaded')
    assert 'card' in run(bus, 'ctl', 'status').stdout
    # it shows for 3 s (and the file watcher may have reloaded first), so look in the log, not on screen
    said = [e['n']['summary'] for e in events(tmp_path)
            if e['event'] in ('shown', 'replaced') and e.get('n', {}).get('stack_tag') == 'notifyd-config']
    assert said[-1] == 'config reloaded' and 'config error, kept the last good one' in said


def test_actions_print_the_chosen_key(bus, daemon, tmp_path):
    daemon('', '--renderer', 'none')
    sender = subprocess.Popen([*NOTIFYD, 'send', '-p', '-a', 'displayd', '-A', 'change=Change layout', 'Monitors'],
                              env=bus, stdout=subprocess.PIPE, text=True)
    nid = sender.stdout.readline().strip()
    typo = subprocess.run([*NOTIFYD, 'ctl', 'action', nid, 'chnage'], env=bus, capture_output=True, text=True)
    assert typo.returncode == 1 and 'with that action' in typo.stderr   # nothing signalled, still open
    run(bus, 'ctl', 'action', nid, 'change')
    assert sender.wait(10) == 0
    assert sender.stdout.read().strip() == 'change'
    assert [e['event'] for e in events(tmp_path)][-2:] == ['action', 'dismissed']


def test_wait_returns_when_closed(bus, daemon):
    daemon('', '--renderer', 'none')
    sender = subprocess.Popen([*NOTIFYD, 'send', '-p', '-w', 'waiting'], env=bus, stdout=subprocess.PIPE, text=True)
    nid = sender.stdout.readline().strip()
    run(bus, 'ctl', 'close', nid)
    assert sender.wait(10) == 0


def test_wait_ends_when_the_daemon_dies(bus, daemon):
    proc = daemon('', '--renderer', 'none')
    sender = subprocess.Popen([*NOTIFYD, 'send', '-p', '-w', 'waiting'], env=bus, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True)
    assert sender.stdout.readline().strip()
    proc.kill()                                   # no NotificationClosed: before, send waited forever
    proc.wait(5)
    assert sender.wait(10) == 1
    assert 'the notification daemon went away' in sender.stderr.read()


NOTIFYD_SEND = [sys.executable, str(ROOT / 'bin' / 'notifyd-send')]


def test_notifyd_send_takes_notify_send_py_forms(bus, daemon, tmp_path):
    daemon("rules:\n  - name: hinted\n    match: {hint: {x-b: '2', x-c: 'true'}}\n", '--renderer', 'none')
    nid = subprocess.run([*NOTIFYD_SEND, '-p', '-a', 'py', '--title-end', '★ 4', '--fg', '#fff', 'Two\\nlines',
                          'a\\tb', '--hint', 'string:x-a:1', 'int:x-b:2', 'boolean:x-c:true'],
                         env=bus, capture_output=True, text=True, check=True).stdout.strip()
    shown = [e['n'] for e in events(tmp_path) if e['event'] == 'shown']
    assert shown[-1]['id'] == int(nid) and shown[-1]['rules'] == ['hinted']     # all three hints arrived
    assert shown[-1]['summary'] == 'Two\nlines' and shown[-1]['body'] == 'a\tb' and shown[-1]['title_end'] == '★ 4'
    # --replaces-id, and --action with several KEY:NAME values: the first chosen ends the wait
    sender = subprocess.Popen([*NOTIFYD_SEND, '-p', '--replaces-id', nid, 'Pick', '--action', 'yes:Yes', 'no:No'],
                              env=bus, stdout=subprocess.PIPE, text=True)
    assert sender.stdout.readline().strip() == nid
    listed = json.loads(run(bus, 'ctl', 'list', '--json').stdout)
    assert [n['actions'] for n in listed if n['id'] == int(nid)] == [['yes', 'no']]
    run(bus, 'ctl', 'action', nid, 'no')
    assert sender.wait(10) == 0 and sender.stdout.read().strip() == 'no'


def test_notifyd_send_dont_quit_on_action(bus, daemon):
    daemon('', '--renderer', 'none')
    sender = subprocess.Popen([*NOTIFYD_SEND, '-p', '--resident', '--dont-quit-on-action', '-A', 'a=A', '-A', 'b=B',
                               'Resident'], env=bus, stdout=subprocess.PIPE, text=True)
    nid = sender.stdout.readline().strip()
    run(bus, 'ctl', 'action', nid, 'a')
    assert sender.stdout.readline().strip() == 'a'
    assert sender.poll() is None                    # resident: still open, still waiting
    run(bus, 'ctl', 'action', nid, 'b')
    assert sender.stdout.readline().strip() == 'b'
    run(bus, 'ctl', 'close', nid)
    assert sender.wait(10) == 0


def test_notifyd_send_quits_on_the_first_action_of_a_resident_one(bus, daemon):
    daemon('', '--renderer', 'none')
    sender = subprocess.Popen([*NOTIFYD_SEND, '-p', '--resident', '-A', 'a=A', 'Resident'], env=bus,
                              stdout=subprocess.PIPE, text=True)
    nid = sender.stdout.readline().strip()
    run(bus, 'ctl', 'action', nid, 'a')
    assert sender.wait(10) == 0 and sender.stdout.read().strip() == 'a'
    assert [n['id'] for n in json.loads(run(bus, 'ctl', 'list', '--json').stdout)] == [int(nid)]   # still open


def test_send_no_wait_then_listen_and_keep_actions(bus, daemon):
    daemon('', '--renderer', 'none')
    # --no-wait: the actions go out and it returns at once, with the id
    nid = subprocess.run([*NOTIFYD_SEND, '-p', '--no-wait', '-A', 'stop=Stop', 'Tests', 'starting'],
                         env=bus, capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    listener = subprocess.Popen([*NOTIFYD_SEND, '--listen', nid, '--dont-quit-on-action'], env=bus,
                                stdout=subprocess.PIPE, text=True)

    def actions():
        return [n['actions'] for n in json.loads(run(bus, 'ctl', 'list', '--json').stdout) if n['id'] == int(nid)]
    # updates in place keep the button without sending it, and never block
    for done in (40, 80):
        subprocess.run([*NOTIFYD_SEND, '-r', nid, '--keep-actions', '--progress', str(done), 'Tests', f'{done}%'],
                       env=bus, check=True, timeout=10)
        assert actions() == [['stop']]
    assert listener.poll() is None                         # replaced, not closed: still listening
    run(bus, 'ctl', 'action', nid, 'stop')                 # not resident: the action also dismisses it
    assert listener.wait(10) == 0 and listener.stdout.read().strip() == 'stop'


def test_send_listen_quits_on_the_first_action_and_knows_unknown_ids(bus, daemon):
    daemon('', '--renderer', 'none')
    nid = subprocess.run([*NOTIFYD_SEND, '-p', '--no-wait', '--resident', '-A', 'a=A', 'R'], env=bus,
                         capture_output=True, text=True, check=True, timeout=10).stdout.strip()
    listener = subprocess.Popen([*NOTIFYD_SEND, '--listen', nid], env=bus, stdout=subprocess.PIPE, text=True)
    # resident, so the action can be chosen again until the listener (subscribing meanwhile) has seen it
    assert wait_until(lambda: run(bus, 'ctl', 'action', nid, 'a') and listener.poll() is not None, timeout=15)
    assert listener.returncode == 0 and listener.stdout.read().strip() == 'a'
    missing = subprocess.run([*NOTIFYD_SEND, '--listen', '4242'], env=bus, capture_output=True, text=True,
                             timeout=10)
    assert missing.returncode == 1 and 'no open notification 4242' in missing.stderr
    for bad in (['--listen', nid, 'text'], ['--listen', nid, '--close', nid], ['-w', '--no-wait', 'x'],
                ['--listen', nid, '-A', 'b=B'], ['--listen', nid, '-r', nid], ['--listen', nid, '-u', 'critical'],
                ['--listen', nid, '--no-wait'], ['--listen', nid, '-w'], ['--listen', nid, '--keep-actions']):
        result = subprocess.run([*NOTIFYD_SEND, *bad], env=bus, capture_output=True, text=True, timeout=10)
        assert result.returncode == 2, (bad, result.stderr)
    result = subprocess.run([*NOTIFYD_SEND, '--listen', nid, '-u', 'low', '-w'], env=bus, capture_output=True,
                            text=True, timeout=10)
    assert '--listen sends nothing: not with -u, -w' in result.stderr, result.stderr


def test_deadd_control_messages(bus, daemon, tmp_path):
    daemon('', '--renderer', 'none')

    def control(kind, form='boolean:deadd-notification-center:true'):
        return subprocess.run([*NOTIFYD_SEND, '-w', '-a', 'notify-daemon', '-h', form, '-h', f'string:type:{kind}',
                               'a'], env=bus, capture_output=True, text=True, timeout=20)

    def status():
        return dict(line.split(None, 1) for line in run(bus, 'ctl', 'status').stdout.splitlines())

    run(bus, 'send', 'one')
    run(bus, 'send', 'two')
    assert control('clearPopups').returncode == 0                       # -w returned: the id was closed
    assert status()['displayed'] == '0'
    assert control('pausePopups', 'int:deadd-notification-center:1').returncode == 0
    assert status()['paused'] == 'True'
    assert control('unpausePopups').returncode == 0
    assert status()['paused'] == 'False'
    assert len(json.loads(run(bus, 'ctl', 'history', '--json').stdout)) == 2
    assert control('clearInCenter').returncode == 0
    assert json.loads(run(bus, 'ctl', 'history', '--json').stdout) == []
    assert control('reloadStyle').returncode == 0
    assert control('bogus').returncode == 0
    log = events(tmp_path)
    assert not [e for e in log if e.get('n') and e['n']['app'] == 'notify-daemon']   # never shown or kept
    said = [e['message'] for e in log if e['event'] in ('info', 'warn') and 'deadd control' in e.get('message', '')]
    assert [m.rsplit(': ', 1)[-1] for m in said[:5]] == ['clearPopups', 'pausePopups', 'unpausePopups',
                                                        'clearInCenter', 'reloadStyle']
    assert "unknown type 'bogus'" in said[5]
    assert 'reload' in [e['event'] for e in log]
    # false (or 0) is not a control message
    run(bus, 'send', '-h', 'boolean:deadd-notification-center:false', '-h', 'string:type:clearPopups', 'shown')
    assert [e['n']['summary'] for e in events(tmp_path) if e['event'] == 'shown'][-1] == 'shown'


def test_second_daemon_names_the_owner(bus, daemon, tmp_path):
    daemon('', '--renderer', 'none')
    other = subprocess.run([*NOTIFYD, 'daemon', '--renderer', 'none', '--log-format', 'pretty'], env=bus,
                           capture_output=True, text=True, timeout=20)
    assert other.returncode == 1
    # it asks for two names; whichever refusal comes back first is the one it reports
    assert re.search(r'cannot own (org\.freedesktop\.Notifications|io\.github\.njhoffman\.Notifyd): '
                     r'owned by notifyd', other.stderr), other.stderr


def test_list_mode_log_file_and_persistent_history(bus, daemon, tmp_path):
    log_file = tmp_path / 'logs' / 'notifyd.log'
    # timeout never: on a loaded machine the steps below can outlast the 8 s default, and it would expire first
    config = (f'timeout: never\nlog: {{file: {log_file}}}\n'
              'rules:\n  - match: {mode: dnd, urgency: [low, normal]}\n    skip: true\n')
    proc = daemon(config, '--renderer', 'none')
    shown = run(bus, 'send', '-p', '-a', 'mail', 'New mail').stdout.strip()
    listing = run(bus, 'ctl', 'list', '--ids').stdout
    assert listing == f'{shown}\tmail: New mail\n'
    assert json.loads(run(bus, 'ctl', 'list', '--json').stdout)[0]['state'] == 'shown'
    assert run(bus, 'ctl', 'mode').stdout.strip() == 'normal'
    assert run(bus, 'ctl', 'mode', 'dnd').stdout.strip() == 'dnd'
    run(bus, 'send', '-a', 'chat', 'hidden while dnd')
    assert [e['event'] for e in events(tmp_path)][-1] == 'suppressed'
    run(bus, 'ctl', 'close', shown)
    proc.terminate()
    proc.wait(5)
    text = log_file.read_text()
    assert 'suppressed' in text and 'hidden while dnd' in text and '\033[' not in text
    daemon('', '--renderer', 'none')
    summaries = [e['summary'] for e in json.loads(run(bus, 'ctl', 'history', '--json').stdout)]
    assert summaries[:2] == ['hidden while dnd', 'New mail']


def test_protocol_compliance(bus, daemon):
    daemon('', '--renderer', 'none')
    result = subprocess.run([sys.executable, str(ROOT / 'tools' / 'compliance.py'), '--json'], env=bus,
                            capture_output=True, text=True, timeout=30, check=False)
    checks = json.loads(result.stdout)
    failed = [key for key, value in checks.items() if value is False]
    assert failed == []


def test_ctl_forget_and_center_without_display(bus, daemon):
    daemon('', '--renderer', 'none')
    for name in ('a', 'b'):
        run(bus, 'ctl', 'close', run(bus, 'send', '-p', name).stdout.strip())
    assert run(bus, 'ctl', 'forget', '1').stdout.strip() == 'forgot 1'
    assert [e['summary'] for e in json.loads(run(bus, 'ctl', 'history', '--json').stdout)] == ['b']
    assert run(bus, 'ctl', 'forget', '--all').stdout.strip() == 'forgot 1'
    assert run(bus, 'ctl', 'forget', check=False).returncode == 2                 # a usage error
    assert run(bus, 'ctl', 'center').stdout.strip() == 'hidden'     # no renderer, no center


def test_bar_follows_pause_and_mode(bus, daemon):
    daemon('', '--renderer', 'none')
    bar = subprocess.Popen([*NOTIFYD, 'ctl', 'bar', '--follow', '--idle', 'ok'], env=bus, stdout=subprocess.PIPE,
                           text=True)
    try:
        assert bar.stdout.readline().strip() == 'ok'
        run(bus, 'ctl', 'pause')
        assert bar.stdout.readline().strip() == 'dnd'
        run(bus, 'send', 'held back')
        assert bar.stdout.readline().strip() == 'dnd 1'
        run(bus, 'ctl', 'resume')
        assert bar.stdout.readline().strip() == 'ok'
        run(bus, 'ctl', 'mode', 'presentation')
        assert bar.stdout.readline().strip() == 'presentation'
    finally:
        bar.terminate()
        bar.wait(5)


def test_ctl_without_notifyd(bus):
    result = run(bus, 'ctl', 'status', check=False)
    assert result.returncode == 1 and 'notifyd is not running' in result.stderr


@pytest.mark.skipif(not shutil.which('Xvfb'), reason='needs Xvfb')
def test_gtk_renderer_under_xvfb(bus, daemon, tmp_path):
    # tall enough for all the previews at once: what does not fit waits (and `send -A` would wait on it)
    with xvfb('1280x4000x24') as display:
        env = {**bus, 'DISPLAY': display}
        daemon('', env=env)
        run(env, 'ctl', 'preview', 'deadd')
        run(env, 'ctl', 'preview', 'card')
        run(env, 'send', '-a', 'test', '-A', 'a=One', '--progress', '40', '--image', '/nonexistent.png',
            'Title & more', '<span class="accent">x</span> <b>unclosed')
        time.sleep(0.5)
        log = events(tmp_path)
        assert not [e for e in log if e['event'] == 'error'], log
        assert sum(e['event'] in ('shown', 'replaced') for e in log) >= 11
        if shutil.which('xwininfo'):
            tree = subprocess.run(['xwininfo', '-root', '-tree', '-display', display], capture_output=True,
                                  text=True).stdout
            assert '"notifyd": ("notifyd" "Notifyd")' in tree


RENDERER_SCRIPT = r"""
import io, sys
sys.path.insert(0, sys.argv[1])
from notifyd.config import load_config
from notifyd.log import EventLog
from notifyd.manager import Manager
from notifyd.render.gtk import GtkRenderer
sys.path.insert(0, sys.argv[2])
from fakes import FakeScheduler

stream = io.StringIO()
log = EventLog(stream=stream, color='never')
manager = Manager(load_config(text='position: {follow: none}'), log, FakeScheduler())
renderer = GtkRenderer(manager, log)
manager.renderer = renderer
first = manager.notify('a', summary='one')
manager.notify('a', summary='same')
manager.notify('a', summary='same')                      # a duplicate: one window, counted
assert len(renderer.windows) == 2, renderer.windows
newest = manager.displayed[0]
assert manager.active[newest].duplicates == 2
x1, y1 = renderer.windows[newest].get_position()
assert renderer.windows[first].get_position()[1] > y1   # older ones go below
assert renderer.areas
renderer.screen.emit('monitors-changed')
renderer.center.toggle('show')
assert renderer.center.visible
manager.close(first)
assert len(manager.history) == 1
manager.forget()
assert len(manager.history) == 0
renderer.center.refresh()
assert renderer.center.toggle() is False
assert 'monitors changed' in stream.getvalue()
assert renderer.areas                                   # laid out again on the new geometry

# links: GtkLabel renders them, only http(s)/mailto open, a link click never dismisses
from gi.repository import Gio, Gtk, Pango
import notifyd.render.gtk as gtk_module
opened = []
gtk_module.Gio.AppInfo.launch_default_for_uri = lambda uri, ctx: opened.append(uri)
def labels(widget):
    found = [widget] if isinstance(widget, Gtk.Label) else []
    for child in (widget.get_children() if isinstance(widget, Gtk.Container) else []):
        found += labels(child)
    return found
linked = manager.notify('a', summary='s', body='see <a href="https://x.org/?a=1&b=2">the site</a> & <b>more</b>')
body = [l for l in labels(renderer.windows[linked]) if 'the site' in l.get_text()]
assert body and body[0].get_text() == 'see the site & more', [l.get_text() for l in labels(renderer.windows[linked])]
assert not [l for l in labels(renderer.windows[linked]) if l.get_text() == 'markup error']
assert body[0].emit('activate-link', 'file:///etc/passwd') is True
assert body[0].emit('activate-link', 'https://x.org/?a=1&b=2') is True
assert opened == ['https://x.org/?a=1&b=2'], opened
assert 'link not opened' in stream.getvalue()
class Click: button, time = 1, 4242
renderer.link_clicked = 4242
renderer.on_click(None, Click, linked)
assert linked in manager.displayed                       # the click that opened a link did not dismiss it
# an action: link invokes that notification's own action (here in the title end), never opens anything
acting = manager.notify('a', summary='s', actions=['default', 'Open', 'go', 'Go'],
                        hints={'x-notifyd-title-end': '<a href="action:default">proj</a>'})
end = [l for l in labels(renderer.windows[acting]) if l.get_text() == 'proj']
assert end, [l.get_text() for l in labels(renderer.windows[acting])]
# not a GtkLabel link (the theme's link color and an underline would cover the sender's styling): the text
# is drawn as sent, and a click on it is found by its position
assert '<a' not in end[0].get_label() and renderer.action_labels[end[0]] == (acting, [('default', 0, 4)])
while Gtk.events_pending():
    Gtk.main_iteration()
def at(label, index, button=1, time=9001):
    _ok, ox, oy = label.get_window().get_origin()
    lx, ly = label.get_layout_offsets()
    rect = label.get_layout().index_to_pos(index)
    class Event: pass
    event = Event()
    event.x_root = ox + lx + rect.x / Pango.SCALE + 1
    event.y_root = oy + ly + rect.y / Pango.SCALE + 1
    event.button, event.time = button, time
    return event
events_box = renderer.windows[acting].get_child()
assert renderer.action_link_at(events_box, at(end[0], 1)) == (acting, 'default')
far = at(end[0], 1); far.x_root += 500
assert renderer.action_link_at(events_box, far) is None                   # off the link: an ordinary click
invoked = []
real_invoke = manager.invoke
manager.invoke = lambda nid, key: invoked.append((nid, key)) or real_invoke(nid, key)
assert renderer.action_link_hit(events_box, at(end[0], 1, button=3)) is False   # only the left button
renderer.on_click(events_box, at(end[0], 1), acting)
manager.invoke = real_invoke
assert invoked == [(acting, 'default')], invoked
assert acting not in manager.active                       # invoking closed it, as a button does
missing = manager.notify('a', summary='s', hints={'x-notifyd-title-end': '<a href="action:nope">x</a>'})
while Gtk.events_pending():
    Gtk.main_iteration()
link = [l for l in labels(renderer.windows[missing]) if l.get_text() == 'x'][0]
renderer.on_click(renderer.windows[missing].get_child(), at(link, 0, time=9002), missing)
assert 'link action:nope: no such action' in stream.getvalue()
assert missing in manager.active                         # nothing invoked, and the click did not dismiss
assert len(opened) == 1
broken = manager.notify('a', summary='s', body='<agent-message>x</agent-message>')
assert [l for l in labels(renderer.windows[broken]) if l.get_text() == 'markup error']

# a malformed image-data hint is refused with a warning instead of crashing GdkPixbuf
bad = manager.notify('a', summary='bad image', hints={'image-data': (10, 10, 4000000, False, 8, 3, bytes(400))})
assert bad in renderer.windows
assert f'#{bad} image-data not drawn: image-data: 400 bytes of pixels' in stream.getvalue()

# what does not fit in the work area (720 px here) waits, oldest first, and shows when room frees up
manager.close_all()
long = 'line\n' * 12
first_tall = manager.notify('a', summary='tall 1', body=long)
assert renderer.fits(manager.active[first_tall]) is True        # the first always fits
tall = [first_tall] + [manager.notify('a', summary=f'tall {i}', body=long) for i in range(2, 9)]
shown, waiting = list(manager.displayed), list(manager.waiting)
assert shown and waiting and len(shown) + len(waiting) == len(tall), (shown, waiting)
assert waiting == tall[len(shown):]                              # in arrival order
bottom = max(w.get_position()[1] + w.get_preferred_size()[1].height for w in renderer.windows.values())
area, = next(iter(renderer.areas.values()))
assert bottom <= area.y + area.height, bottom
assert renderer.measured is None                                # the measuring window went to show() or away
manager.close(shown[-1])
assert manager.displayed[0] == waiting[0] and manager.waiting == waiting[1:]
manager.close_all()
manager.config.settings['title'] = {'max-lines': 2}
capped = manager.notify('b', summary=' '.join(['word'] * 400), body='x')
title = [l for l in labels(renderer.windows[capped]) if l.get_text().startswith('word word')]
assert title and title[0].get_lines() == 2 and title[0].get_ellipsize() == Pango.EllipsizeMode.END
manager.close_all()

# the title-end hint: right of the title on its line, never cut, quieter by style; hiding the title hides it
ended = manager.notify('b', summary=' '.join(['word'] * 400), body='x',
                       hints={'x-notifyd-title-end': '<span foreground="#ff8fc7">h</span> 4.5'})
found = labels(renderer.windows[ended])
end = [l for l in found if l.get_text() == 'h 4.5']
title = [l for l in found if l.get_text().startswith('word word')]
assert end and title, [l.get_text() for l in found]
assert end[0].get_ellipsize() == Pango.EllipsizeMode.NONE and end[0].get_style_context().has_class('title-end')
assert end[0].get_parent() is title[0].get_parent()                       # the same line
assert end[0].get_parent().get_style_context().has_class('title-row')
assert not [l for l in found if l.get_text() == 'markup error']
broken = manager.notify('b', summary='t', hints={'x-notifyd-title-end': '<b>open'})
assert [l for l in labels(renderer.windows[broken]) if l.get_text() == 'markup error']
hidden = manager.notify('b', summary='t', hints={'x-notifyd-title-end': '4.5'}, extra={'hide': ['title']})
assert not [l for l in labels(renderer.windows[hidden]) if l.get_text() == '4.5']
manager.close_all()

# fades: per window, a close during the fade-in replaces it, and a rule's fade.out counts
import time as _time
from gi.repository import GLib
def spin(ms):
    end = _time.monotonic() + ms / 1000
    while _time.monotonic() < end:
        GLib.MainContext.default().iteration(False)
        _time.sleep(0.005)
manager.close_all()
spin(50)
renderer.fades.clear()
quick = manager.notify('a', summary='fade in only', extra={'fade': {'in': 300, 'out': 0}})
window = renderer.windows[quick]
assert window in renderer.fades
manager.close(quick)                               # no fade-out: the fade-in stops with the window
assert window not in renderer.fades and renderer.fades == {}
slow = manager.notify('a', summary='rule fade out', extra={'fade': {'in': 300, 'out': 120}})
window = renderer.windows[slow]
spin(40)
manager.close(slow)                                # mid fade-in: one fade, now going out
assert list(renderer.fades) == [window]
spin(400)
assert renderer.fades == {} and renderer.fade_out == {}

# fullscreen: the focused window covering the stack's monitor (no window manager here, so it is faked)
import types
manager.close_all()
spin(50)
real_screen = renderer.screen
cover = Gtk.Window(type=Gtk.WindowType.POPUP)
cover.move(0, 0)
cover.set_size_request(1280, 720)
cover.show_all()
spin(100)
renderer.screen = types.SimpleNamespace(get_active_window=lambda: cover.get_window())
assert renderer.fullscreen() is True
cover.resize(1, 1)
cover.set_size_request(640, 400)
spin(100)
assert renderer.fullscreen() is False
renderer.screen = types.SimpleNamespace(get_active_window=lambda: None)
assert renderer.fullscreen() is False
renderer.screen = real_screen
cover.destroy()

# CSS of styles no window uses is pruned once enough of them gathered
manager.close_all()
spin(50)
for i in range(renderer.STYLE_SLACK + 3):
    manager.close(manager.notify('a', summary=f'c{i}', hints={'fgcolor': f'#0000{i:02x}'}))
assert len(renderer.styles) <= renderer.STYLE_SLACK + 2, len(renderer.styles)
kept = manager.notify('a', summary='kept', hints={'fgcolor': '#123456'})
for i in range(renderer.STYLE_SLACK + 3):
    manager.close(manager.notify('a', summary=f'd{i}', hints={'fgcolor': f'#00ff{i:02x}'}))
assert renderer.window_scopes[kept] in renderer.styles        # an open window keeps its style
manager.close_all()
assert renderer.window_scopes == {}

# symbolic icons take the given color; a name the theme lacks falls back to a shorter one
from notifyd.render.gtk import load_pixbuf, rgba
theme = Gtk.IconTheme.get_default()
symbolic = sorted(n for n in theme.list_icons(None) if n.endswith('-symbolic'))
if symbolic:
    pixbuf = load_pixbuf(symbolic[0], 24, rgba('#ff0000'))
    data, channels = pixbuf.get_pixels(), pixbuf.get_n_channels()
    drawn = [data[i:i + channels] for i in range(0, len(data), channels) if channels == 4 and data[i + 3] > 200]
    assert drawn and all(px[0] > 200 and px[1] < 60 and px[2] < 60 for px in drawn), drawn[:3]
plain = sorted(n for n in theme.list_icons(None) if '-' in n and not n.endswith('-symbolic'))
if plain:
    assert load_pixbuf(plain[0] + '-nosuchvariant', 24) is not None
assert load_pixbuf('zzz-no-such-icon', 24) is None
import tempfile
from gi.repository import GdkPixbuf
small = tempfile.mkdtemp() + '/small.png'
GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 20, 10).savev(small, 'png', [], [])
assert load_pixbuf(small, 75).get_width() == 75                # an icon fills its place
assert load_pixbuf(small, 75, enlarge=1).get_width() == 20     # a picture is not blown up
assert load_pixbuf(small, 150, enlarge=2).get_width() == 40    # but as large as it is at scale 2
assert load_pixbuf(small, 10, enlarge=1).get_width() == 10
vector = small[:-3] + 'svg'
open(vector, 'w').write('<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10">'
                        '<rect width="9" height="9"/></svg>')
assert load_pixbuf(vector, 75, enlarge=1).get_width() == 75

# hovering a popup whose body max-lines cut shows all of it, and it shrinks back on leave
manager.close_all()
spin(50)
manager.config.settings['body'] = {'max-lines': 2}
long_one = manager.notify('a', summary='long', body='\n'.join(f'line {i}' for i in range(10)))
short_one = manager.notify('a', summary='short', body='one line')
spin(150)
label, lines, _full, _capped = renderer.bodies[long_one]
assert label.get_text() == 'line 0\nline 1…'                    # many short lines are capped too
before = renderer.windows[long_one].get_preferred_size()[1].height
renderer.expand(long_one, True)
spin(100)
assert label.get_lines() == -1 and long_one in renderer.expanded and 'line 9' in label.get_text()
assert renderer.windows[long_one].get_preferred_size()[1].height > before
renderer.expand(long_one, False)
spin(100)
assert label.get_lines() == 2 and long_one not in renderer.expanded and label.get_text().endswith('…')
renderer.expand(short_one, True)                   # nothing cut: nothing to expand
assert short_one not in renderer.expanded
manager.close(long_one)
assert long_one not in renderer.bodies
manager.config.settings['body'] = {'max-lines': 6}

# the timeout bar drains with the timer (off by default)
manager.close_all()
plain = manager.notify('a', summary='no bar')
assert plain not in renderer.timeout_bars
manager.config.settings['timeout-bar'] = True
timed = manager.notify('a', summary='bar', extra={'timeout': 4000})
bar, timeout, _source = renderer.timeout_bars[timed]
assert timeout == 4000 and 'timeout-bar' in bar.get_style_context().list_classes()
manager.scheduler.advance(1000)
renderer.tick_timeout_bar(timed)
assert abs(bar.get_fraction() - 0.75) < 0.01, bar.get_fraction()
spin(100)
assert bar.get_allocated_height() == 2 and bar.color.to_string() == 'rgb(0,215,215)'   # thin and cyan
styled = manager.notify('a', summary='styled', extra={
    'timeout': 4000, 'style': {'timeout-bar': {'color': '#ff8800', 'height': 5}}})
spin(100)
styled_bar = renderer.timeout_bars[styled][0]
assert styled_bar.get_allocated_height() == 5 and styled_bar.color.to_string() == 'rgb(255,136,0)'
untimed = manager.notify('a', summary='never', extra={'timeout': 0})
assert untimed not in renderer.timeout_bars                 # nothing to count down
manager.close(timed)
assert timed not in renderer.timeout_bars
manager.config.settings['timeout-bar'] = False

# +N on the last popup while some wait for room (max-visible here)
manager.close_all()
manager.config.settings['max-visible'] = 2
ids = [manager.notify('a', summary=f'w{i}') for i in range(5)]
oldest_shown = manager.displayed[-1]
labels_now = {nid: (label.get_visible(), label.get_text()) for nid, label in renderer.waiting_labels.items()}
assert labels_now[oldest_shown] == (True, '+3'), labels_now
assert not labels_now[manager.displayed[0]][0]
manager.close(oldest_shown)                                  # one moves up: two wait now
assert renderer.waiting_labels[manager.displayed[-1]].get_text() == '+2'
manager.config.settings['indicate-waiting'] = False
renderer.waiting_changed()
assert not any(label.get_visible() for label in renderer.waiting_labels.values())
manager.config.settings['indicate-waiting'] = True
while manager.waiting:
    manager.close(manager.displayed[-1])
assert not any(label.get_visible() for label in renderer.waiting_labels.values())
manager.config.settings['max-visible'] = 6

manager.close_all()
assert renderer.areas == {} and renderer.windows == {}
print('ok', x1, y1)
"""


@pytest.mark.skipif(not shutil.which('Xvfb'), reason='needs Xvfb')
def test_renderer_relayout_on_monitor_change_and_duplicate_badge():
    with xvfb() as display:
        result = subprocess.run([sys.executable, '-c', RENDERER_SCRIPT, str(ROOT / 'src'), str(ROOT / 'tests')],
                                env={**os.environ, 'DISPLAY': display, 'GIO_USE_VFS': 'local'},
                                capture_output=True, text=True, timeout=30, check=False)
        assert result.returncode == 0, result.stderr
        _ok, x, y = result.stdout.split()
        assert (int(x), int(y)) == (1280 - 5 - 350, 30)    # newest at top-right: margin [30, 5], width 350


def test_mpris_now_playing_and_commands(bus):
    from gi.repository import Gio

    from notifyd import mpris
    players = []
    try:
        for status, title, name in (('Paused', 'Old', 'paused'), ('Playing', 'New', 'playing')):
            proc = subprocess.Popen([sys.executable, str(ROOT / 'tests' / 'fake_mpris.py'), status, title, name],
                                    env=bus, stdout=subprocess.PIPE, text=True)
            players.append(proc)
            assert proc.stdout.readline().strip() == 'ready'
        connection = Gio.DBusConnection.new_for_address_sync(
            bus['DBUS_SESSION_BUS_ADDRESS'],
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        assert mpris.players(connection) == ['org.mpris.MediaPlayer2.paused', 'org.mpris.MediaPlayer2.playing']
        playing = mpris.now_playing(connection)
        assert playing['title'] == 'New' and playing['artist'] == 'Artist' and playing['player'] == 'playing'
        mpris.command(connection, playing['name'], 'Next')
        connection.flush_sync(None)
        assert players[1].stdout.readline().strip() == 'Next'
    finally:
        for proc in players:
            proc.terminate()
            proc.wait(5)


def test_check_lock_follows_the_setting():
    from notifyd.daemon import Daemon
    calls = []

    class Manager:
        locked = False
        config = load_config(text='lock: {pause: true, processes: [mylocker]}')

        def set_locked(self, on):
            calls.append(on)
            Manager.locked = on
    daemon = Daemon()
    daemon.manager = Manager()
    state = [True]
    daemon.lock_state = (('mylocker',), lambda: state[0])
    assert daemon.check_lock() is True and calls == [True]
    state[0] = False
    daemon.check_lock()
    assert calls == [True, False]
    state[0] = True
    daemon.check_lock()
    daemon.manager.config = load_config(text='')                      # lock.pause off: unlock, stop checking
    daemon.check_lock()
    assert calls == [True, False, True, False]


def bare_server(sound):
    from notifyd.server import Server
    server = Server.__new__(Server)
    server.manager = type('M', (), {'sound': sound, 'renderer': None})()
    server.sent = []
    server._signal = lambda iface, name, value: server.sent.append((name, value.unpack()))
    return server


def test_sound_capability_only_with_a_player():
    from notifyd.effects import SoundPlayer
    player = SoundPlayer()
    player.file_player, player.name_player = None, '/usr/bin/canberra-gtk-play'
    assert 'sound' in bare_server(player).capabilities()
    player.name_player = None
    assert 'sound' not in bare_server(player).capabilities()
    assert 'sound' not in bare_server(lambda _name: None).capabilities()   # tests' plain callables


def test_activation_token_comes_before_action_invoked():
    server = bare_server(None)
    server.emit_action(7, 'open')
    (first, (nid, token)), second = server.sent
    assert first == 'ActivationToken' and nid == 7 and token.startswith('notifyd-') and token.endswith('_TIME0')
    assert second == ('ActionInvoked', (7, 'open'))
    server.manager.renderer = type('R', (), {'event_time': lambda self: 123456})()     # the click's
    server.emit_action(7, 'open')
    assert server.sent[2][1][1].endswith('-7_TIME123456')


HIDPI_SCRIPT = r"""
import io, sys
sys.path.insert(0, sys.argv[1])
from notifyd.config import load_config
from notifyd.log import EventLog
from notifyd.manager import Manager
from notifyd.render.gtk import GtkRenderer
from gi.repository import Gtk
sys.path.insert(0, sys.argv[2])
from fakes import FakeScheduler

log = EventLog(stream=io.StringIO(), color='never')
manager = Manager(load_config(text='position: {follow: none}\nimage: {size: 60}'), log, FakeScheduler())
renderer = GtkRenderer(manager, log)
manager.renderer = renderer
assert renderer.scale() == 2, renderer.scale()
picture = (120, 120, 360, False, 8, 3, bytes(120 * 120 * 3))
nid = manager.notify('a', summary='s', body='b', hints={'image-data': picture})

def images(widget):
    found = [widget] if isinstance(widget, Gtk.Image) else []
    for child in (widget.get_children() if isinstance(widget, Gtk.Container) else []):
        found += images(child)
    return found
image, = images(renderer.windows[nid])
assert image.get_storage_type() == Gtk.ImageType.SURFACE, image.get_storage_type()
width = image.get_preferred_width()[1] - image.get_margin_start() - image.get_margin_end()
assert 58 <= width <= 62, width                 # 60 logical px, from 120 device px
print('ok')
"""


@pytest.mark.skipif(not shutil.which('Xvfb'), reason='needs Xvfb')
def test_pictures_are_sharp_at_scale_2():
    with xvfb() as display:
        result = subprocess.run([sys.executable, '-c', HIDPI_SCRIPT, str(ROOT / 'src'), str(ROOT / 'tests')],
                                env={**os.environ, 'DISPLAY': display, 'GDK_SCALE': '2', 'GIO_USE_VFS': 'local'},
                                capture_output=True, text=True, timeout=30, check=False)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == 'ok'


def test_players_follow_the_bus_without_blocking(bus):
    from gi.repository import Gio, GLib

    from notifyd import mpris
    players = []
    try:
        for status, title, name in (('Playing', 'Tab audio', 'firefox'), ('Paused', 'Song', 'spotify')):
            proc = subprocess.Popen([sys.executable, str(ROOT / 'tests' / 'fake_mpris.py'), status, title, name],
                                    env=bus, stdout=subprocess.PIPE, text=True)
            players.append(proc)
            assert proc.stdout.readline().strip() == 'ready'
        connection = Gio.DBusConnection.new_for_address_sync(
            bus['DBUS_SESSION_BUS_ADDRESS'],
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        changes = []
        cache = mpris.Players(connection, on_change=lambda: changes.append(1))
        assert cache.now_playing() is None                       # nothing is waited for
        context = GLib.MainContext.default()
        end = time.monotonic() + 5
        while len(cache.props) < 2 and time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.01)
        assert cache.now_playing()['player'] == 'firefox'          # playing beats paused
        assert cache.now_playing(ignore=['Firefox'])['title'] == 'Song'
        assert cache.now_playing(ignore=['firefox', 'spotify']) is None
        players[0].terminate()
        players[0].wait(5)
        end = time.monotonic() + 5
        while 'org.mpris.MediaPlayer2.firefox' in cache.props and time.monotonic() < end:
            context.iteration(False)
            time.sleep(0.01)
        assert cache.now_playing()['player'] == 'spotify' and changes
    finally:
        for proc in players:
            proc.terminate()
            proc.wait(5)


def test_notifyd_send_writes_to_descriptors(bus, daemon):
    daemon('', '--renderer', 'none')
    pipes = {name: os.pipe() for name in ('id', 'selected-action', 'activation-token')}
    ends = {name: os.fdopen(read) for name, (read, _write) in pipes.items()}
    sender = subprocess.Popen([*NOTIFYD_SEND, *(f'--{name}-fd={write}' for name, (_r, write) in pipes.items()),
                               '-n', 'mail-unread', '-A', 'Yes', '-A', 'No', 'Question'], env=bus,
                              pass_fds=[write for _r, write in pipes.values()], stdout=subprocess.PIPE, text=True)
    for _read, write in pipes.values():
        os.close(write)
    nid = ends['id'].readline().strip()
    entry, = json.loads(run(bus, 'ctl', 'list', '--json').stdout)
    assert str(entry['id']) == nid and entry['app_icon'] == 'mail-unread' and entry['actions'] == ['1', '2']
    run(bus, 'ctl', 'action', nid, '2')
    assert sender.wait(10) == 0 and sender.stdout.read() == '2\n'
    assert ends['selected-action'].read() == '2\n'
    assert ends['activation-token'].read().startswith('notifyd-')
    for end in ends.values():
        end.close()
    bad = subprocess.run([*NOTIFYD_SEND, '--id-fd', '77', 'x'], env=bus, capture_output=True, text=True, timeout=10)
    assert bad.returncode == 2 and '--id-fd 77: not an open file descriptor' in bad.stderr
    assert json.loads(run(bus, 'ctl', 'list', '--json').stdout) == []      # nothing was sent


def test_editing_the_config_or_a_preset_reloads(bus, daemon, tmp_path):
    presets = Path(bus['XDG_CONFIG_HOME']) / 'notifyd' / 'presets'
    presets.mkdir(parents=True)
    (presets / 'mine.yaml').write_text('description: mine\nstyle: {background: "#000"}\n')
    daemon('preset: mine\n', '--renderer', 'none')

    def reloads():
        return sum(e['event'] == 'reload' for e in events(tmp_path))
    before = reloads()
    (presets / 'mine.yaml').write_text('description: mine\nstyle: {background: "#123"}\n')
    assert wait_until(lambda: reloads() > before), 'a preset edit reloads'
    before = reloads()
    (tmp_path / 'notifyd.yaml').write_text('preset: mine\ntimeout: 3s\n')
    assert wait_until(lambda: reloads() > before), 'a config edit reloads'


def test_editing_an_included_file_reloads(bus, daemon, tmp_path):
    daemon('include: [part.yaml]\n', '--renderer', 'none')
    part = tmp_path / 'part.yaml'

    def reloads(event='reload'):
        return sum(e['event'] == event for e in events(tmp_path))
    before = reloads()
    part.write_text('timeout: 3s\n')
    assert wait_until(lambda: reloads() > before), 'a missing file that appears'
    errors = reloads('error')
    part.write_text('include: [next.yaml]\n')
    before = reloads()
    (tmp_path / 'next.yaml').write_text('width: wide\n')
    assert wait_until(lambda: reloads('error') > errors), 'a broken file one include further'
    before = reloads()
    (tmp_path / 'next.yaml').write_text('width: 200\n')
    assert wait_until(lambda: reloads() > before), 'and its repair'


def test_a_presets_directory_made_later_is_watched(bus, daemon, tmp_path):
    presets = Path(bus['XDG_CONFIG_HOME']) / 'notifyd' / 'presets'
    daemon('', '--renderer', 'none')

    def reloads():
        return sum(e['event'] == 'reload' for e in events(tmp_path))
    before = reloads()
    presets.mkdir(parents=True)
    style = presets / 'mine.yaml'

    def edited():
        style.write_text(f'style: {{background: "#000"}}   # {time.monotonic()}\\n')
        time.sleep(0.5)
        return reloads() > before
    assert wait_until(edited, timeout=15), 'a preset edit reloads'


def test_ctl_bar_offline_without_a_daemon(bus):
    result = run(bus, 'ctl', 'bar', '--offline', 'off')       # a session bus, no notifyd on it
    assert result.stdout.strip() == 'off'
    status = run(bus, 'ctl', 'status', check=False)
    assert status.returncode == 1 and 'notifyd is not running' in status.stderr


def test_editing_a_symlinked_configs_target_reloads(bus, daemon, tmp_path):
    # dotfiles managers link the config: an edit of the target (the link itself unchanged) reloads too
    target = tmp_path / 'dotfiles' / 'notifyd.yaml'
    target.parent.mkdir()
    target.write_text('timeout: 5s\n')
    link = tmp_path / 'linked.yaml'
    link.symlink_to(target)
    daemon('', '--renderer', 'none', '-c', str(link))

    def reloads():
        return sum(e['event'] == 'reload' for e in events(tmp_path))
    before = reloads()
    target.write_text('timeout: 6s\n')
    assert wait_until(lambda: reloads() > before), 'an edit of the target reloads'
    time.sleep(1)
    assert reloads() == before + 1                      # once, though both the link and its target are watched


def test_a_preset_edit_reloads_a_daemon_without_a_config_file(bus, daemon, tmp_path):
    presets = Path(bus['XDG_CONFIG_HOME']) / 'notifyd' / 'presets'
    presets.mkdir(parents=True)
    (presets / 'mine.yaml').write_text('description: mine\nstyle: {background: "#000"}\n')
    daemon('', '--renderer', 'none', '-c', str(tmp_path / 'none.yaml'))    # the last -c wins: no file

    def reloads():
        return sum(e['event'] == 'reload' for e in events(tmp_path))
    before = reloads()
    (presets / 'mine.yaml').write_text('description: mine\nstyle: {background: "#123"}\n')
    assert wait_until(lambda: reloads() > before), 'a preset edit reloads'


def test_ctl_timed_pause_mode_close_by_fields_and_missed(bus, daemon):
    daemon('timeout: 300ms', '--renderer', 'none')
    # long enough to read back on a busy machine (each ctl call starts python)
    assert run(bus, 'ctl', 'pause', '--for', '30s').stdout.strip() == 'paused'
    assert run(bus, 'ctl', 'mode', 'focus', '--for', '30s').stdout.strip() == 'focus'

    def status():
        return dict([*line.split(None, 1), ''][:2] for line in run(bus, 'ctl', 'status').stdout.splitlines())
    now = status()
    assert now['paused'] == 'True' and now['paused_until'] != 'None' and now['mode_until'] != 'None'
    run(bus, 'ctl', 'pause', '--for', '1s')                                            # timed again, short
    run(bus, 'ctl', 'mode', 'focus', '--for', '1s')
    assert wait_until(lambda: run(bus, 'ctl', 'mode').stdout.strip() == 'normal', 8)   # back on their own
    assert wait_until(lambda: status()['paused'] == 'False', 5)
    assert run(bus, 'ctl', 'pause', '--for', '30', check=False).returncode != 0        # a unit is needed
    run(bus, 'send', '-a', 'Slack', '-t', '0', 'one')
    run(bus, 'send', '-a', 'Slack', '-t', '0', 'two')
    run(bus, 'send', '-a', 'Signal', '-t', '0', 'three')
    assert run(bus, 'ctl', 'close', '--app', 'Slack').stdout.strip() == '2'
    assert run(bus, 'ctl', 'close', '--app', 'x', '--summary', '/[/', check=False).returncode != 0
    run(bus, 'send', 'expires')
    assert wait_until(lambda: run(bus, 'ctl', 'bar', '--format', '{missed}', '--idle', '-').stdout.strip() == '1', 5)


def test_an_inline_reply_goes_to_the_sender_only(bus, daemon):
    from gi.repository import GLib
    daemon('', '--renderer', 'none')
    heard = []

    def client(name):
        connection = Gio.DBusConnection.new_for_address_sync(
            bus['DBUS_SESSION_BUS_ADDRESS'], Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        connection.signal_subscribe(None, 'org.freedesktop.Notifications', None, '/org/freedesktop/Notifications', None,
                                    Gio.DBusSignalFlags.NONE,
                                    lambda _c, _s, _p, _i, member, args: heard.append((name, member, *args.unpack())))
        return connection

    def send(connection):
        return connection.call_sync('org.freedesktop.Notifications', '/org/freedesktop/Notifications',
                                    'org.freedesktop.Notifications', 'Notify',
                                    GLib.Variant('(susssasa{sv}i)', ('chat', 0, '', 'Hi', '', ['inline-reply', 'Reply'],
                                                                     {}, 0)),
                                    GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]

    def replied(nid, clients):
        run(bus, 'ctl', 'reply', str(nid), 'on my way')
        context = GLib.MainContext.default()

        def closed():
            while context.iteration(False):
                pass
            told = {name for name, member, *args in heard if member == 'NotificationClosed' and args[0] == nid}
            return told >= clients
        assert wait_until(closed)
        return {name for name, member, *args in heard if member == 'NotificationReplied' and args == [nid, 'on my way']}
    app, _other = client('app'), client('other')
    assert replied(send(app), {'app', 'other'}) == {'app'}
    nid = send(app)
    listed = run(bus, 'ctl', 'list', '--json').stdout
    assert app.get_unique_name() not in listed and '"pid"' in listed
    app.close_sync(None)
    assert replied(nid, {'other'}) == {'other'}                         # its sender left: whoever waits for it


def test_ctl_rule_lists_and_turns_rules_on_and_off(bus, daemon):
    daemon('rules:\n  - name: quiet\n    match: {app: chat}\n    timeout: 1s\n'
           '  - name: loud\n    enabled: false\n    match: {app: chat}\n', '--renderer', 'none')
    assert run(bus, 'ctl', 'rule').stdout.splitlines() == ['on   quiet', 'off  loud']
    assert run(bus, 'ctl', 'rule', '--names').stdout.split() == ['quiet', 'loud']
    assert run(bus, 'ctl', 'rule', 'quiet', 'off').stdout.strip() == 'quiet off'
    assert run(bus, 'ctl', 'rule', 'quiet').stdout.strip() == 'off'
    assert run(bus, 'ctl', 'rule', 'loud', 'toggle').stdout.strip() == 'loud on'
    assert run(bus, 'ctl', 'rule').stdout.splitlines() == ['off  quiet  (set with ctl rule)',
                                                          'on   loud  (set with ctl rule)']
    status = dict([*line.split(None, 1), ''][:2] for line in run(bus, 'ctl', 'status').stdout.splitlines())
    assert status['rules_off'] == "['quiet']"
    missing = run(bus, 'ctl', 'rule', 'nope', 'on', check=False)
    assert missing.returncode == 1 and "no rule 'nope'" in missing.stderr
    assert run(bus, 'ctl', 'rule', 'quiet', 'maybe', check=False).returncode == 2


def test_ctl_snooze_hides_and_brings_back_the_same_id(bus, daemon):
    daemon('', '--renderer', 'none')
    reply = gdbus(bus, 'Notify', 'mail', '0', '', 'Ann', 'lunch?', "['open', 'Open']", '{}', '0')
    nid = int(re.search(r'uint32 (\d+)', reply.stdout).group(1))
    run(bus, 'ctl', 'snooze', str(nid), '3s')
    listed = json.loads(run(bus, 'ctl', 'list', '--json').stdout)
    assert [(e['id'], e['state']) for e in listed] == [(nid, 'snoozed')] and listed[0]['snoozed_until']
    assert wait_until(lambda: json.loads(run(bus, 'ctl', 'list', '--json').stdout)[0]['state'] == 'shown')
    run(bus, 'ctl', 'action', str(nid), 'open')                         # its sender's action still works
    assert run(bus, 'ctl', 'snooze', '999', check=False).returncode == 1
    assert run(bus, 'ctl', 'snooze', str(nid), 'soon', check=False).returncode == 2
    assert run(bus, 'ctl', 'snooze', str(nid), '45d', check=False).returncode == 2


def test_ctl_inhibit_pauses_while_its_command_runs(bus, daemon, tmp_path):
    daemon('', '--renderer', 'none')

    def status():
        from gi.repository import Gio, GLib
        connection = Gio.DBusConnection.new_for_address_sync(
            bus['DBUS_SESSION_BUS_ADDRESS'], Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
        reply = connection.call_sync('io.github.njhoffman.Notifyd', '/org/freedesktop/Notifications',
                                     'io.github.njhoffman.Notifyd', 'Status', None, GLib.VariantType('(s)'),
                                     Gio.DBusCallFlags.NONE, 5000, None)
        connection.close_sync(None)
        return json.loads(reply.unpack()[0])

    started = tmp_path / 'started'
    inhibitor = subprocess.Popen([*NOTIFYD, 'ctl', 'inhibit', '--reason', 'recording', '--',
                                  'sh', '-c', f'touch {started}; sleep 1; exit 3'], env=bus)
    assert wait_until(started.exists)
    assert status()['paused'] and status()['inhibited_by'] == ['recording']
    assert inhibitor.wait(10) == 3                                    # its command's exit status
    assert not status()['paused'] and status()['inhibited_by'] == []

    killed = subprocess.Popen([*NOTIFYD, 'ctl', 'inhibit', '--', 'sleep', '30'], env=bus)
    assert wait_until(lambda: status()['inhibited_by'] == ['sleep'])
    daemon('', '--renderer', 'none', '--replace')                     # a new daemon: the client holds on
    assert wait_until(lambda: status()['inhibited_by'] == ['sleep']) and status()['paused']
    killed.kill()                                                     # gone without a word: its hold ends
    killed.wait(5)
    assert wait_until(lambda: not status()['paused'])
    subprocess.run(['pkill', '-f', 'sleep 30'], check=False)
    assert run(bus, 'ctl', 'inhibit', check=False).returncode == 2   # no command
    missing = run(bus, 'ctl', 'inhibit', '--', 'no-such-command-x', check=False)
    assert missing.returncode == 1 and 'no-such-command-x' in missing.stderr
    assert not status()['paused']


def test_ctl_action_menu_picks_any_open_notifications_action(bus, daemon):
    daemon('', '--renderer', 'none')
    build = gdbus(bus, 'Notify', 'ci', '0', '', 'Build', 'running', "['stop', 'Stop', 'logs', 'Logs']", '{}', '0')
    nid = int(re.search(r'uint32 (\d+)', build.stdout).group(1))
    gdbus(bus, 'Notify', 'chat', '0', '', 'Ann', 'lunch?', "['default', 'Open']", '{}', '0')
    listed = {n['id']: n for n in json.loads(run(bus, 'ctl', 'list', '--json').stdout)}
    assert listed[nid]['action_labels'] == {'stop': 'Stop', 'logs': 'Logs'}
    watcher = subprocess.Popen(['gdbus', 'monitor', '--session', '--dest', 'org.freedesktop.Notifications'],
                               env=bus, stdout=subprocess.PIPE, text=True)
    time.sleep(0.3)
    run(bus, 'ctl', 'action', '--menu', 'grep Logs')               # the menu prints the line it picks
    watcher.terminate()
    assert f'ActionInvoked (uint32 {nid}, \'logs\')' in watcher.communicate(timeout=5)[0]
    nothing = run(bus, 'ctl', 'action', '--menu', 'grep nomatch', check=False)
    assert nothing.returncode == 1                                    # nothing chosen
    assert run(bus, 'ctl', 'action', str(nid), 'stop', '--pick', check=False).returncode == 2
    missing = run(bus, 'ctl', 'action', '999', '--menu', 'cat', check=False)
    assert missing.returncode == 1 and 'no notification 999 with actions' in missing.stderr


def test_ctl_reply(bus, daemon):
    daemon('', '--renderer', 'none')
    reply = gdbus(bus, 'Notify', 'chat', '0', '', 'Ann', 'lunch?', "['inline-reply', 'Reply']", '{}', '0').stdout
    nid = int(re.search(r'uint32 (\d+)', reply).group(1))
    assert run(bus, 'ctl', 'reply', str(nid), 'sure').returncode == 0
    assert run(bus, 'ctl', 'list', '--ids').stdout.strip() == ''              # replied: dismissed
    assert run(bus, 'ctl', 'reply', '999', 'x', check=False).returncode != 0


def test_ctl_action_without_an_id(bus, daemon):
    daemon('', '--renderer', 'none')
    result = run(bus, 'ctl', 'action', check=False)
    assert result.returncode == 1 and 'no notification on screen with a default action' in result.stderr
    gdbus(bus, 'Notify', 'Claude Code', '0', '', 'waiting', '', "['default', 'Open']", '{}', '0')
    assert run(bus, 'ctl', 'action').returncode == 0
    assert run(bus, 'ctl', 'list', '--ids').stdout.strip() == ''          # invoked, so it closed


def test_ctl_action_or_close_closes_the_newest_that_stays(bus, daemon):
    daemon('', '--renderer', 'none')
    result = run(bus, 'ctl', 'action', '--or-close', check=False)
    assert result.returncode == 1 and 'nor one that stays' in result.stderr
    assert run(bus, 'ctl', 'action', '--or-close', '1', check=False).returncode == 2
    ids = {}
    for summary, timeout in (('old', '0'), ('new', '0'), ('brief', '60000')):
        reply = gdbus(bus, 'Notify', 'powerd', '0', '', summary, '', '[]', '{}', timeout).stdout
        ids[summary] = re.search(r'uint32 (\d+)', reply).group(1)
    assert run(bus, 'ctl', 'action', '--or-close').returncode == 0      # no action: the newest that stays
    listed = [line.split('\t')[0] for line in run(bus, 'ctl', 'list', '--ids').stdout.split('\n') if line]
    assert sorted(listed) == sorted([ids['old'], ids['brief']])
    gdbus(bus, 'Notify', 'Claude Code', '0', '', 'waiting', '', "['default', 'Open']", '{}', '0')
    assert run(bus, 'ctl', 'action', '--or-close').returncode == 0      # an action wins: invoked, not closed
    listed = [line.split('\t')[0] for line in run(bus, 'ctl', 'list', '--ids').stdout.split('\n') if line]
    assert sorted(listed) == sorted([ids['old'], ids['brief']])


def test_ctl_action_or_close_never_presses_a_lone_button(bus, daemon, tmp_path):
    daemon('', '--renderer', 'none')
    gdbus(bus, 'Notify', 'Claude Code', '0', '', 'tests running', '', "['stop', 'Stop']", '{}', '0')
    run(bus, 'ctl', 'action', '--or-close')
    assert run(bus, 'ctl', 'list', '--ids').stdout.strip() == ''
    kinds = [e['event'] for e in events(tmp_path)]
    assert 'action' not in kinds and kinds[-1] == 'dismissed'
    assert run(bus, 'ctl', 'pop', '--persistent').returncode == 0


def test_ctl_pop_persistent_reverses_action_or_close(bus, daemon):
    daemon('', '--renderer', 'none')
    assert run(bus, 'ctl', 'pop', '--persistent', '1', check=False).returncode == 2
    gdbus(bus, 'Notify', 'powerd', '0', '', 'disk full', '', '[]', '{}', '0')
    result = run(bus, 'ctl', 'pop', '--persistent', check=False)
    assert result.returncode == 1 and 'no dismissed or hidden' in result.stderr
    run(bus, 'ctl', 'action', '--or-close')
    nid = run(bus, 'ctl', 'pop', '--persistent').stdout.strip()
    assert [line.split('\t')[0] for line in run(bus, 'ctl', 'list', '--ids').stdout.splitlines()] == [nid]
    run(bus, 'ctl', 'action', '--or-close')                             # and away again
    assert run(bus, 'ctl', 'list', '--ids').stdout.strip() == ''


def test_a_save_through_a_missing_file_reloads_once_and_never_the_defaults(bus, daemon, tmp_path):
    config = tmp_path / 'notifyd.yaml'
    daemon('history: {size: 300}\n', '--renderer', 'none')
    for i in range(3):
        run(bus, 'ctl', 'close', run(bus, 'send', '-p', f'n{i}').stdout.strip())
    def reloads():
        return [e for e in events(tmp_path) if e['event'] == 'reload']
    before = len(reloads())
    backup = tmp_path / 'notifyd.yaml~'
    config.rename(backup)                               # vim: the old file renamed away...
    time.sleep(0.05)
    config.write_text('history: {size: 300}\ntimeout: 3s\n')   # ...then the new one written
    backup.unlink()
    assert wait_until(lambda: len(reloads()) > before, 5)
    time.sleep(1)
    assert len(reloads()) == before + 1                 # one reload for the save
    status = dict([*line.split(None, 1), ''][:2] for line in run(bus, 'ctl', 'status').stdout.splitlines())
    assert status['config'].endswith('notifyd.yaml')
    config.unlink()                                     # removed for good: the last config stays
    time.sleep(1)
    assert len(reloads()) == before + 1


def test_replace_keeps_the_old_daemons_last_history(bus, daemon):
    old = daemon('', '--renderer', 'none')
    first = run(bus, 'send', '-p', 'closed before').stdout.strip()
    run(bus, 'ctl', 'close', first)
    for name in ('open one', 'open two'):
        run(bus, 'send', '-t', '0', name)                    # still open when it is replaced
    daemon('', '--renderer', 'none', '--replace')
    assert old.wait(10) == 0                                 # replaced: a clean exit (no systemd restart)
    summaries = [e['summary'] for e in json.loads(run(bus, 'ctl', 'history', '--json').stdout)]
    assert sorted(summaries) == ['closed before', 'open one', 'open two']   # its shutdown's entries too


def test_replace_waits_for_the_old_daemon_to_save_everything(bus, daemon):
    # many open notifications make the old daemon's shutdown write long enough that a new daemon reading
    # history as soon as it owns the name (before the old one is gone) misses some of them
    from gi.repository import Gio, GLib
    count = 300
    old = daemon(f'history: {{size: {count + 10}}}', '--renderer', 'none')
    connection = Gio.DBusConnection.new_for_address_sync(
        bus['DBUS_SESSION_BUS_ADDRESS'],
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)
    for i in range(count):
        connection.call_sync('org.freedesktop.Notifications', '/org/freedesktop/Notifications',
                             'org.freedesktop.Notifications', 'Notify',
                             GLib.Variant('(susssasa{sv}i)', ('t', 0, '', f'open {i}', 'x' * 400, [], {}, 0)),
                             GLib.VariantType('(u)'), Gio.DBusCallFlags.NONE, 5000, None)
    connection.close_sync(None)
    daemon(f'history: {{size: {count + 10}}}', '--renderer', 'none', '--replace')
    assert old.wait(10) == 0
    entries = json.loads(run(bus, 'ctl', 'history', '-n', '0', '--json').stdout)
    assert len(entries) == count, len(entries)
    assert run(bus, 'send', '-p', 'after').stdout.strip() == str(count + 1)   # ids go on from all of them


def test_ctl_usage_errors_exit_2_and_unknown_ids_1(bus, daemon):
    daemon('', '--renderer', 'none')
    for argv in (['close'], ['close', '5', '--app', 'x'], ['mode', '--for', '1h'], ['pause', '--for', '10'],
                 ['pause', '--for', 'never'], ['pause', '--for', 'bogus']):
        result = run(bus, 'ctl', *argv, check=False)
        assert result.returncode == 2, (argv, result.stderr)
    assert 'leave --for out' in run(bus, 'ctl', 'pause', '--for', 'never', check=False).stderr
    result = run(bus, 'ctl', 'forget', '9999', check=False)
    assert result.returncode == 1 and 'no notification 9999' in result.stderr


def test_a_crash_keeps_what_was_open(bus, daemon, tmp_path):
    proc = daemon('timeout: never', '--renderer', 'none')
    run(bus, 'send', 'plain')
    run(bus, 'send', '-u', 'critical', 'disk failing')
    saved = tmp_path / 'state' / 'notifyd' / 'open.json'
    assert wait_until(lambda: saved.exists() and len(json.loads(saved.read_text())) == 2)
    proc.kill()
    proc.wait(5)
    proc = daemon('timeout: never', '--renderer', 'none')
    assert [n['summary'] for n in json.loads(run(bus, 'ctl', 'list', '--json').stdout)] == ['disk failing']
    history = [json.loads(line) for line in
               (tmp_path / 'state' / 'notifyd' / 'history.jsonl').read_text().splitlines()]
    assert [(e['summary'], e['closed']) for e in history] == [('plain', 'crash')]
    proc.terminate()                              # a clean stop
    proc.wait(5)
    assert not saved.exists()


def test_ctl_unsnooze_forget_undo_and_an_older_daemon(bus, daemon):
    daemon('timeout: never', '--renderer', 'none')
    nid = run(bus, 'send', '-p', 'one').stdout.strip()
    run(bus, 'ctl', 'snooze', nid, '1h')
    assert run(bus, 'ctl', 'unsnooze', nid).stdout == '1\n'
    assert run(bus, 'ctl', 'unsnooze', nid, check=False).returncode == 1
    assert run(bus, 'ctl', 'unsnooze').stdout == '0\n'
    run(bus, 'ctl', 'close', nid)
    run(bus, 'ctl', 'forget', nid)
    assert run(bus, 'ctl', 'forget', '--undo').stdout == '1 back\n'
    assert [e['id'] for e in json.loads(run(bus, 'ctl', 'history', '--json').stdout)] == [int(nid)]
    assert run(bus, 'ctl', 'forget', '--undo', '--all', check=False).returncode == 2
    status = run(bus, 'ctl', 'status')
    assert status.stderr == ''                                        # the same version: nothing to say
    code = ('import sys; sys.path.insert(0, sys.argv[1]); from notifyd.cli import control_call; '
            'control_call("NotYetThere")')
    older = subprocess.run([sys.executable, '-c', code, str(ROOT / 'src')], env=bus, capture_output=True, text=True,
                           timeout=10, check=False)
    assert older.returncode == 1 and 'has no NotYetThere: it is older' in older.stderr


def test_rules_explains_one_that_came(bus, daemon, tmp_path):
    config = tmp_path / 'config' / 'notifyd' / 'config.yaml'
    config.parent.mkdir(parents=True)
    text = ('rules:\n- {name: mails, match: {app: mail}, timeout: 3s}\n'
            '- {name: busy, match: {mode: focus}, width: 500}\n- {name: ims, match: {category: im}, width: 400}\n')
    config.write_text(text)
    daemon(text, '--renderer', 'none')
    nid = run(bus, 'send', '-p', '-a', 'mail', '-c', 'im', 'hi').stdout.strip()
    out = run(bus, 'rules', '--id', nid).stdout
    assert 'arrived: mails, ims' in out and 'matched: mails, ims' in out and 'timeout: 3s' in out
    run(bus, 'ctl', 'rule', 'mails', 'off')
    run(bus, 'ctl', 'close', nid)
    out = run(bus, 'rules', '--id', nid).stdout                        # from the history; the rule is off now
    assert 'matched: ims' in out and 'off: mails' in out
    run(bus, 'ctl', 'mode', 'focus')
    assert 'matched: busy' in run(bus, 'rules', '--app', 'x').stdout   # the daemon's mode
    assert 'matched: mails' in run(bus, 'rules', '-c', str(config), '--app', 'mail').stdout   # only the file
    assert 'matched: busy' in run(bus, 'rules', '-c', str(config), '--mode', 'focus').stdout
    assert run(bus, 'rules', '--id', '99999', check=False).returncode == 1


def test_waiting_for_the_display_at_login(monkeypatch):
    from notifyd.daemon import wait_for_display
    monkeypatch.delenv('DISPLAY', raising=False)
    monkeypatch.setenv('XAUTHORITY', 'old')
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds
    assert wait_for_display(lambda: {}, sleep, lambda: now[0]) is False and 20 <= now[0] < 21
    now[0] = 0.0
    found = {'DISPLAY': ':5', 'XAUTHORITY': '/x', 'OTHER': '1'}
    assert wait_for_display(lambda: found if now[0] >= 3 else {}, sleep, lambda: now[0]) is True
    assert now[0] == 3 and (os.environ['DISPLAY'], os.environ['XAUTHORITY']) == (':5', '/x')
    assert 'OTHER' not in os.environ
    monkeypatch.setenv('DISPLAY', ':0')
    assert wait_for_display(lambda: pytest.fail('asked')) is True


def test_ctl_hide_and_unhide(bus, daemon):
    daemon('', '--renderer', 'none')
    nid = run(bus, 'send', '-p', '-a', 'build', '-t', '0', 'running').stdout.strip()
    states = lambda: {str(e['id']): e['state']  # noqa: E731
                      for e in json.loads(run(bus, 'ctl', 'list', '--json').stdout)}
    assert run(bus, 'ctl', 'hide', nid).stdout == '1\n'
    run(bus, 'send', '-r', nid, '-a', 'build', '-t', '0', '--progress', '40', 'still running')
    assert states() == {nid: 'hidden'}
    assert run(bus, 'ctl', 'unhide', nid).stdout == '1\n' and states() == {nid: 'shown'}
    assert run(bus, 'ctl', 'hide', '--app', 'build').stdout == '1\n'
    new = run(bus, 'send', '-p', '-a', 'build', '-t', '0', 'another').stdout.strip()
    assert states() == {nid: 'hidden', new: 'hidden'}
    assert len(run(bus, 'ctl', 'list', '--hidden').stdout.splitlines()) == 2
    assert run(bus, 'ctl', 'bar', '--format', '{hidden}').stdout == 'build\n'
    assert run(bus, 'ctl', 'hide', '--app', 'build', '--for', '1h').stdout == '0\n'
    assert "hidden_until" in run(bus, 'ctl', 'status').stdout
    assert re.search(r"hidden_apps +\['build'\]", run(bus, 'ctl', 'status').stdout)
    assert run(bus, 'ctl', 'unhide', '--app', 'build').stdout == '2\n'
    assert set(states().values()) == {'shown'}
    for bad, code in ((['hide', '999'], 1), (['unhide', nid], 1), (['unhide', '--app', 'x'], 1), (['hide'], 2),
                      (['hide', nid, '--app', 'x'], 2), (['hide', '--app', ' '], 2)):
        assert run(bus, 'ctl', *bad, check=False).returncode == code, bad
    run(bus, 'ctl', 'close', new)
    assert 'another' in run(bus, 'ctl', 'history', '--app', 'build', '--grep', 'ANOTHER', '--since', '1h').stdout
    assert run(bus, 'ctl', 'history', '--app', 'x').stdout == ''
    assert 'build' in run(bus, 'ctl', 'stats').stdout
    assert json.loads(run(bus, 'ctl', 'stats', '--json', '--since', '1h').stdout)['apps']['build']['total'] >= 1
    assert run(bus, 'ctl', 'hide', nid, '--for', '1', check=False).returncode == 2
    run(bus, 'ctl', 'hide', nid)
    assert run(bus, 'ctl', 'unhide').stdout == '1\n' and run(bus, 'ctl', 'unhide').stdout == '0\n'


def test_notifyd_send_takes_bytes_that_are_not_utf8(bus, daemon, tmp_path):
    daemon('', '--renderer', 'none')
    subprocess.run([*NOTIFYD_SEND, b'a\xffb'], env=bus, check=True, timeout=20)
    assert [e['n']['summary'] for e in events(tmp_path) if e['event'] == 'shown'][-1] == 'a\ufffdb'


def test_completion_lists_apps_modes_and_history_ids(bus, daemon, tmp_path):
    daemon('rules:\n- {match: {mode: dnd}, skip: true}\n- {match: {mode: [focus]}}\n', '--renderer', 'none')
    first = run(bus, 'send', '-p', '-a', 'mail app', 'one').stdout.strip()
    run(bus, 'send', '-p', '-a', 'chat', 'two')
    run(bus, 'send', '-p', '-a', 'chat', '-t', '0', 'still open')
    run(bus, 'ctl', 'close', first)
    assert run(bus, 'ctl', 'mode', '--names').stdout.split() == ['normal', 'dnd', 'focus']
    assert run(bus, 'ctl', 'mode', 'dnd', '--names', check=False).returncode == 2
    assert run(bus, 'ctl', 'history', '--ids').stdout == f'{first}\tmail app: one\n'
    assert run(bus, 'ctl', 'history', '--apps').stdout.splitlines()[0] == 'chat'
    assert 'mail app' in run(bus, 'ctl', 'history', '--apps').stdout.splitlines()
    assert run(bus, 'ctl', 'history', '--ids', '--json', check=False).returncode == 2
