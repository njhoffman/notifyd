"""argparse types shared by notifyd and notifyd-send (no GLib here: notifyd's completion stays quick)."""

import argparse


def bounded_int(low, high, what):
    """An argparse type: a whole number from LOW to HIGH (D-Bus sends ids as uint32, timeouts as int32)."""
    def parse(text):
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f'{text!r} is not a whole number') from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(f'{what} must be {low} to {high}, got {value}')
        return value
    return parse


UINT32_MAX = 2 ** 32 - 1
# notifyd-send -r 0 means a new notification, as notify-send has it
NOTIFICATION_ID = bounded_int(0, UINT32_MAX, 'an id')
# an existing notification's id (0 is never one; Forget(0) clears all history)
EXISTING_ID = bounded_int(1, UINT32_MAX, 'an id')
COUNT = bounded_int(0, UINT32_MAX, 'a number')
PIXELS = bounded_int(1, 10_000, 'a size in pixels')
EXPIRE_MS = bounded_int(-1, 2 ** 31 - 1, 'the time in ms (-1: the server decides)')
