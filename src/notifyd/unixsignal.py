"""signal_add(priority, signum, fn): run FN in the GLib main loop when SIGNUM comes."""

import gi
from gi.repository import GLib

try:     # PyGObject 3.56 deprecates GLib.unix_signal_add; older ones have no GLibUnix, or (Ubuntu 24.04) not this in it
    gi.require_version('GLibUnix', '2.0')
    from gi.repository import GLibUnix
    signal_add = GLibUnix.signal_add
except (ImportError, ValueError, AttributeError):
    signal_add = GLib.unix_signal_add
