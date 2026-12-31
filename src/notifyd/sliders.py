"""The notification center's own sliders (center.sliders): a command that prints the value, one that sets it.

For what has no built-in row, such as an external monitor's brightness through ddcutil. Those commands can take
a second, so nothing waits for them: a slider runs one at a time, and of the values a drag asks for meanwhile
only the last is sent.
"""

import math

from gi.repository import Gio, GLib

TIMEOUT = 10   # s: a command that takes longer is stopped


def parse(text):
    """The number TEXT is (a % after it is fine), or None."""
    try:
        value = float((text or '').strip().removesuffix('%'))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _run(command, done, env=None):
    """COMMAND through sh; DONE(its output, or None when it failed) from the main loop."""
    launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
    for name, value in (env or {}).items():
        launcher.setenv(name, value, True)
    try:
        proc = launcher.spawnv(['sh', '-c', command])
    except GLib.Error:
        done(None)
        return
    cancel = Gio.Cancellable()        # what the shell started may hold the pipe open: do not wait for that

    def stop():
        proc.force_exit()
        cancel.cancel()
        return False
    timer = GLib.timeout_add_seconds(TIMEOUT, stop)

    def finished(proc, result):
        try:
            _ok, out, _err = proc.communicate_utf8_finish(result)
        except GLib.Error:
            out = None
        if not cancel.is_cancelled():
            GLib.source_remove(timer)
        done(out if proc.get_if_exited() and proc.get_successful() else None)
    proc.communicate_utf8_async(None, cancel, finished)


class CommandSlider:
    """SPEC is one of center.sliders. ON_LEVEL(slider) runs when `level` was read; WARN(text) when a set failed."""

    def __init__(self, spec, on_level, warn=lambda text: None):
        self.spec, self.on_level, self.warn = spec, on_level, warn
        self.low, self.high = spec.get('min', 0), spec.get('max', 100)
        self.level = None        # the value, None until it was read (or when it could not be)
        self.wanted = None       # the value to send once the running command is done
        self.reading = self.setting = False

    def read(self):
        if self.reading or self.setting:
            return
        self.reading = True
        _run(self.spec['get'], self._read)

    def _read(self, out):
        self.reading = False
        if self.wanted is not None:   # moved meanwhile: what was read is out of date
            self._send()
            return
        value = parse(out)
        self.level = None if value is None else min(max(value, self.low), self.high)
        self.on_level(self)

    def set(self, value):
        self.level = self.wanted = round(min(max(value, self.low), self.high))
        if not self.reading and not self.setting:
            self._send()

    def _send(self):
        value, self.wanted, self.setting = self.wanted, None, True
        _run(self.spec['set'], self._sent, {'NOTIFYD_VALUE': str(value)})

    def _sent(self, out):
        self.setting = False
        if out is None:
            self.warn(f'center.sliders: {self.spec["label"]}: the set command failed')
        if self.wanted is not None:
            self._send()
