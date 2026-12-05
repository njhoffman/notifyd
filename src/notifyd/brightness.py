"""The screen backlight's brightness, through brightnessctl.

For the notification center's brightness row (center.brightness). brightnessctl goes through logind,
so it needs no root; without it, or without a backlight (a desktop's monitors have none it can reach),
the row is left out. As with the volume, reads never block the center and changes are not waited on.
"""

import shutil

from gi.repository import Gio, GLib

COMMAND = ['brightnessctl', '--class=backlight']
LOWEST = 1      # percent: the slider never turns the backlight fully off (a black screen with no way back)


def available():
    return shutil.which('brightnessctl') is not None


def parse(text):
    """{'brightness': percent} from `brightnessctl -m info` (device,class,value,percent,max), or None."""
    for line in (text or '').splitlines():
        fields = line.split(',')
        if len(fields) >= 5 and fields[1] == 'backlight' and fields[3].endswith('%'):
            try:
                return {'brightness': int(fields[3][:-1])}
            except ValueError:
                return None
    return None


def get_async(callback):
    """Read the brightness without blocking: CALLBACK(level or None) runs from the main loop."""
    def done(proc, result, _data):
        try:
            _ok, stdout, _stderr = proc.communicate_utf8_finish(result)
            callback(parse(stdout) if proc.get_successful() else None)
        except GLib.Error:
            callback(None)
    try:
        proc = Gio.Subprocess.new([*COMMAND, '-m', 'info'],
                                  Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE)
    except GLib.Error:
        callback(None)
        return
    proc.communicate_utf8_async(None, None, done, None)


def set_brightness(percent):
    """Set the backlight to PERCENT (LOWEST to 100) without waiting; the Gio.Subprocess, or None."""
    value = max(LOWEST, min(100, round(percent)))
    try:
        flags = Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE
        return Gio.Subprocess.new([*COMMAND, '-q', 'set', f'{value}%'], flags)
    except GLib.Error:   # brightnessctl gone since available() was checked
        return None
