"""signal_add(priority, signum, fn): run FN in the GLib main loop when SIGNUM comes."""

from gi.repository import GLib

try:                                     # PyGObject 3.56 deprecates GLib.unix_signal_add; 24.04 has no GLibUnix
    from gi.repository import GLibUnix
    signal_add = GLibUnix.signal_add
except ImportError:
    signal_add = GLib.unix_signal_add
