import io
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from conftest import xvfb
from notifyd.effects import Runner, Running, SoundPlayer, XIdle, notification_env, sound_for
from notifyd.log import EventLog
from notifyd.model import Notification


def sample():
    n = Notification(app='MPD', summary='Song', body='<b>Artist</b>', id=7, hints={'urgency': 0, 'category': 'x'})
    n.rules = ['songs']
    return n


def test_environment_names():
    env = notification_env(sample())
    assert env['NOTIFYD_ID'] == '7' and env['NOTIFYD_APP'] == 'MPD' and env['NOTIFYD_URGENCY'] == 'low'
    assert env['NOTIFYD_BODY'] == '<b>Artist</b>' and env['NOTIFYD_RULES'] == 'songs'


def wait_for(path, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if path.exists() and path.read_text().endswith('\n'):
            return path.read_text()
        time.sleep(0.02)
    raise AssertionError(f'{path} never written')


def test_runner_passes_env_and_json(tmp_path):
    out = tmp_path / 'out'
    Runner()(f'printf "%s %s\\n" "$NOTIFYD_APP" "$NOTIFYD_SUMMARY" > {out}.env; cat > {out}', sample())
    data = json.loads(wait_for(out))
    assert data['app'] == 'MPD' and data['id'] == 7
    assert (tmp_path / 'out.env').read_text() == 'MPD Song\n'


def test_runner_logs_failures():
    stream = io.StringIO()
    proc = Runner(EventLog(stream=stream, color='never'))('echo broken >&2; exit 3', sample(), 'button')
    proc.wait(5)
    end = time.monotonic() + 5
    while 'exited 3' not in stream.getvalue() and time.monotonic() < end:
        time.sleep(0.02)
    assert "button 'echo broken >&2; exit 3' exited 3: broken" in stream.getvalue()


def test_sound_player_commands(monkeypatch):
    monkeypatch.setattr(shutil, 'which', lambda name: f'/usr/bin/{name}' if name in ('paplay', 'canberra-gtk-play')
                        else None)
    player = SoundPlayer()
    assert player.command('/a/b.oga') == ['paplay', '/a/b.oga']
    assert player.command('file:///a/b.oga')[1] == '/a/b.oga'
    assert player.command('bell') == ['/usr/bin/canberra-gtk-play', '-i', 'bell']


def test_sound_player_without_players(monkeypatch):
    monkeypatch.setattr(shutil, 'which', lambda name: None)
    stream = io.StringIO()
    SoundPlayer(EventLog(stream=stream, color='never'))('bell')
    assert 'no player for sound' in stream.getvalue()


@pytest.mark.parametrize('settings, hints, expected', [
    ({}, {'sound-name': 'bell'}, 'bell'),
    ({}, {'sound-file': '/a.oga', 'sound-name': 'bell'}, '/a.oga'),
    ({}, {'sound-name': 'bell', 'suppress-sound': True}, None),
    ({'sound': 'ding'}, {'suppress-sound': True}, 'ding'),
    ({'sound': False}, {'sound-name': 'bell'}, None),
    ({}, {}, None),
])
def test_sound_for(settings, hints, expected):
    n = Notification(hints=hints)
    n.settings = settings
    assert sound_for(n) == expected


def test_xidle_without_display(monkeypatch):
    monkeypatch.delenv('DISPLAY', raising=False)
    assert XIdle()() == 0


@pytest.mark.skipif(not shutil.which('Xvfb'), reason='needs Xvfb')
def test_xidle_under_xvfb():
    with xvfb() as display:
        code = 'from notifyd.effects import XIdle; import time; i = XIdle(); a = i(); time.sleep(0.3); print(a, i())'
        result = subprocess.run([sys.executable, '-c', code], env={**os.environ, 'DISPLAY': display,
                                'PYTHONPATH': os.path.join(os.path.dirname(__file__), '..', 'src')},
                                capture_output=True, text=True, timeout=10, check=False)
        first, second = map(int, result.stdout.split())
        assert second >= first + 200


def fake_proc(tmp_path, comms):
    proc = tmp_path / 'proc'
    for pid, comm in enumerate(comms, start=100):
        (proc / str(pid)).mkdir(parents=True)
        (proc / str(pid) / 'comm').write_text(comm + '\n')
    (proc / 'self').mkdir(parents=True, exist_ok=True)
    return proc


def test_lock_state_finds_a_locker_process(tmp_path):
    from notifyd.effects import LockState
    proc = fake_proc(tmp_path, ['zsh', 'i3', 'i3lock'])
    assert LockState(proc=proc)() is True
    assert LockState(['xsecurelock'], proc=proc)() is False
    assert LockState([], proc=proc)() is False
    long_name = fake_proc(tmp_path / 'b', ['betterlockscree'])         # comm is cut to 15 characters
    assert LockState(proc=long_name)() is True
    assert LockState(proc=tmp_path / 'missing')() is False
    cut = fake_proc(tmp_path / 'c', ['x', 'i3lock'])                   # a name cut in the middle of a character
    (cut / '100' / 'comm').write_bytes(b'caf\xc3\n')
    assert LockState(proc=cut)() is True


def test_process_names_that_are_not_utf8():
    from notifyd.server import owner_description, parent_pid, process_name
    code = ('import ctypes, sys; ctypes.CDLL(None).prctl(15, b"caf\\xc3", 0, 0, 0); print(flush=True); '
            'sys.stdin.read()')
    with subprocess.Popen([sys.executable, '-c', code], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
        proc.stdout.readline()
        assert process_name(proc.pid) == 'caf\ufffd' and parent_pid(proc.pid) == os.getpid()

        class Connection:
            def call_sync(self, *_args):
                class Reply:
                    def unpack(self):
                        return (proc.pid,)
                return Reply()
        assert owner_description(Connection(), 'x') == f'caf\ufffd (pid {proc.pid})'
        proc.stdin.close()


def test_lock_state_reads_logind_without_waiting(tmp_path):
    from gi.repository import GLib

    from notifyd.effects import LockState

    class Connection:
        """Answers later, as the main loop would: the reply is delivered by deliver()."""

        def __init__(self, locked):
            self.locked, self.pending, self.asked = locked, [], 0

        def call(self, *args):
            self.asked += 1
            self.pending.append(args[-2])

        def deliver(self):
            while self.pending:
                self.pending.pop()(self, self.locked, None)

        def call_finish(self, result):
            return GLib.Variant('(v)', (GLib.Variant('b', result),))
    proc = fake_proc(tmp_path, ['zsh'])
    connection = Connection(True)
    state = LockState(proc=proc, connection=connection)
    assert state() is False                       # asked, not answered yet: the main loop goes on
    assert state() is False and connection.asked == 1   # one question at a time
    connection.deliver()
    assert state() is True                        # the answer counts from the next poll
    connection.locked = False
    connection.deliver(), state(), connection.deliver()
    assert state() is False
    # a new one (a reload changed lock.processes) starts from the state known so far, not unlocked
    again = LockState(proc=proc, connection=Connection(True), hint=True)
    assert again() is True


def test_runner_adds_the_event_environment(tmp_path):
    out = tmp_path / 'event'
    proc = Runner()(f'printf "%s %s" "$NOTIFYD_EVENT" "$NOTIFYD_ACTION" > {out}', sample(),
                    env={'NOTIFYD_EVENT': 'action', 'NOTIFYD_ACTION': 'reply'})
    proc.wait(5)
    assert out.read_text() == 'action reply'


def test_runner_leaves_a_command_running_and_logs_the_end_of_its_stderr(monkeypatch):
    def no_limit(*_args, timeout=None, **_kwargs):
        raise AssertionError('a command must not be given a time limit')
    monkeypatch.setattr(subprocess.Popen, 'communicate', no_limit)
    stream = io.StringIO()
    run = Runner(EventLog(stream=stream, color='never'))
    proc = run('cat >/dev/null; i=0; while [ $i -lt 3000 ]; do echo "line number $i of a long complaint" >&2; '
               'i=$((i+1)); done; exit 3', sample())     # more than a pipe holds
    proc.wait(10)
    end = time.monotonic() + 5
    while 'exited' not in stream.getvalue() and time.monotonic() < end:
        time.sleep(0.02)
    assert 'exited 3: line number 2999 of a long complaint' in stream.getvalue()
    unread = run('exec <&-; exit 0', sample())            # one that closes its stdin
    unread.wait(5)
    left = run('sleep 30 & exit 4', sample())             # one that leaves a child holding its stderr
    left.wait(5)
    end = time.monotonic() + 5
    while 'exited 4' not in stream.getvalue() and time.monotonic() < end:
        time.sleep(0.02)
    os.killpg(left.pid, 9)
    assert 'exited 4' in stream.getvalue()


def run_filter(command, timeout_ms=2000, running=None):
    from gi.repository import GLib

    from notifyd.effects import Filter
    answers = []
    Filter(running)(command, sample(), timeout_ms, lambda result, error: answers.append((result, error)))
    end = time.monotonic() + 5
    context = GLib.MainContext.default()
    while not answers and time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.01)
    return answers[0]


def test_filter_reads_the_object_it_prints():
    result, error = run_filter('read -r line; printf \'{"summary": "%s!", "event": "%s"}\' '
                               '"$NOTIFYD_SUMMARY" "$NOTIFYD_EVENT"')
    assert error is None and result == {'summary': 'Song!', 'event': 'filter'}
    assert run_filter('true') == ({}, None)                                  # no output: unchanged


def test_filter_failures_come_back_as_errors():
    assert run_filter('echo nope >&2; exit 2') == (None, 'exited 2: nope')
    assert run_filter('echo "[1]"')[1] == 'printed JSON that is not an object'
    assert run_filter('echo "{oops"')[1].startswith('printed no JSON object')
    started = time.monotonic()
    assert run_filter('sleep 5; echo "{}"', timeout_ms=200) == (None, 'no answer in 200 ms')
    assert time.monotonic() - started < 2                                    # killed, not waited for


def test_a_filter_answers_on_time_even_when_its_child_keeps_the_pipe():
    started = time.monotonic()
    result = run_filter('setsid sh -c "sleep 30" & sleep 30', timeout_ms=300)
    assert result == (None, 'no answer in 300 ms') and time.monotonic() - started < 3


def test_sound_hints_are_never_player_options():
    player = SoundPlayer()
    player.file_player, player.name_player = 'paplay', 'canberra-gtk-play'
    assert player.command('file:///home/me/my%20bell.oga') == ['paplay', '/home/me/my bell.oga']
    assert player.command('--server=x/y') == ['paplay', './--server=x/y']
    assert player.command('--device=x') is None
    assert player.command('message-new-instant') == ['canberra-gtk-play', '-i', 'message-new-instant']


def test_rule_commands_past_the_cap_are_skipped_with_one_warning_and_buttons_still_run():
    stream, running = io.StringIO(), Running(limit=2)
    run = Runner(EventLog(stream=stream, color='never'), running)
    slow = [run('sleep 30', sample()) for _ in range(2)]
    assert running.count == 2
    assert run('true', sample()) is None and run('true', sample()) is None     # full: skipped
    assert stream.getvalue().count('are running already') == 1                 # warned once for the run
    button = run('true', sample(), 'button')                                   # the user's own: never capped
    assert button is not None and button.wait(5) == 0
    for proc in slow:
        os.killpg(proc.pid, 9)
    end = time.monotonic() + 5
    while running.count and time.monotonic() < end:
        time.sleep(0.02)
    assert running.count == 0                                                  # each gave its place back
    again = run('true', sample())
    assert again is not None and again.wait(5) == 0


def test_a_filter_past_the_cap_answers_as_a_failed_one():
    running = Running(limit=0)
    result, error = run_filter('echo "{}"', running=running)
    assert result is None and error.startswith('not run: 0 rule commands and filters')
    running = Running(limit=1)
    assert run_filter('echo \'{"summary": "x"}\'', running=running) == ({'summary': 'x'}, None)
    assert running.count == 0
