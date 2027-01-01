"""A notification as received, plus what the rules made of it."""

import json
import time
from dataclasses import dataclass, field

URGENCY_NAMES = ('low', 'normal', 'critical')

# NotificationClosed reasons (spec 1.3)
EXPIRED, DISMISSED, CLOSED, UNDEFINED = 1, 2, 3, 4
REASON_NAMES = {EXPIRED: 'expired', DISMISSED: 'dismissed', CLOSED: 'closed', UNDEFINED: 'undefined'}

# hints that name a tag: a new notification with the same app and tag replaces the old one
TAG_HINTS = ('x-dunst-stack-tag', 'x-canonical-private-synchronous', 'synchronous')

# markup drawn at the right end of the title line (a rating, a count): cut only past half the popup's width
TITLE_END_HINT = 'x-notifyd-title-end'
# markup drawn at the right end of the body's last line (the time left), cut only past half the width
BODY_END_HINT = 'x-notifyd-body-end'
# markup drawn centered under the picture (its colors, a name), cut to the picture's width
IMAGE_CAPTION_HINT = 'x-notifyd-image-caption'
# the size, place and parts of one notification, and whether a left click hides it (rules.hint_settings)
SIZE_HINTS = {'x-notifyd-width': 'width', 'x-notifyd-height': 'height', 'x-notifyd-max-width': 'max-width',
              'x-notifyd-max-height': 'max-height'}
POSITION_HINT = 'x-notifyd-position'
HIDE_PARTS_HINT = 'x-notifyd-hide-parts'
CLICK_HIDE_HINT = 'x-notifyd-click-hide'
WRAP_HINT = 'x-notifyd-wrap'     # image.wrap for one notification: auto or the first line under the picture
# dunst's colors for one notification (rules.COLOR_HINTS)
COLOR_HINT_NAMES = ('fgcolor', 'bgcolor', 'frcolor', 'hlcolor')
# the hints the history keeps by name, for the look of one shown again: its progress bar, size, parts and colors
KEPT_HINTS = ('value', *SIZE_HINTS, POSITION_HINT, HIDE_PARTS_HINT, CLICK_HIDE_HINT, WRAP_HINT, *COLOR_HINT_NAMES)
MAX_KEPT_HINT = 200   # characters of one, as text: a longer one is no size, place or color
# a replace that sends no actions keeps the ones of the notification it replaces (a progress update
# leaves the sender's buttons alone)
KEEP_ACTIONS_HINT = 'x-notifyd-keep-actions'
# the action key that asks for a typed reply (KDE's inline-reply): answered with NotificationReplied
REPLY_ACTION = 'inline-reply'
# the action notifyd adds when the text holds a one-time code (copy-code): copies it, nothing is sent
COPY_CODE_ACTION = 'notifyd-copy-code'
# the position keys that tell stacks apart
STACK_KEYS = ('anchor', 'x', 'y', 'margin', 'gap', 'follow', 'monitor')


def kept_hints(hints):
    """Those of HINTS (a sender's, or a history entry's) in KEPT_HINTS that are plain values."""
    def plain(value):
        if isinstance(value, (list, tuple)):      # hlcolor's gradient
            return all(isinstance(item, str) for item in value)
        return isinstance(value, (str, int, float))
    return {name: hints[name] for name in KEPT_HINTS
            if name in hints and plain(hints[name]) and len(str(hints[name])) <= MAX_KEPT_HINT}


@dataclass
class Notification:
    app: str = ''
    summary: str = ''
    body: str = ''
    app_icon: str = ''
    actions: list = field(default_factory=list)      # [(key, label)]
    hints: dict = field(default_factory=dict)
    requested_timeout: int = -1                      # as sent: -1 server default, 0 never, else ms
    replaces_id: int = 0
    id: int = 0
    mode: str = 'normal'                             # the daemon's mode when it arrived
    duplicates: int = 1                              # how many identical (or grouped) ones this stands for
    grouped: bool = False                            # replaced another of its group (group-by)
    group: str = ''                                  # what the center groups it by instead of its app (a rule's group)
    flood: bool = False                              # came past its app's rate-limit: the card that counts them
    commands: dict = field(default_factory=dict)     # action key -> command, for buttons added by rules
    received: float = field(default_factory=time.time)
    sender: dict = field(default_factory=dict)       # {pid, process, parent, desktop_entry}: who sent it
    bus_name: str = ''                               # its sender's connection, for its reply; in no JSON or file
    fullscreen: bool = False                         # a fullscreen window had the focus when it arrived
    filtered: bool = False                           # its filter command answered with changes
    again: bool = False                              # one from the history, shown again when asked to
    restored: bool = False                           # critical, shown again after a crash
    hidden_at: float = 0                             # when it was taken off the screen with hide(), else 0
    expired_at: float = 0                            # when its popup timed out and it stayed open, else 0
    sent: dict = field(default_factory=dict)         # app, summary, body, hints and extra as they came,
                                                     # so a reload applies the rules to them again
    # filled in by the rules
    settings: dict = field(default_factory=dict)
    ruled: tuple = ({}, None, None)                  # what the rules set: settings, timeout, extra (rules.resolve)
    rules: list = field(default_factory=list)        # names of the rules that matched
    timeout: int = 0                                 # the one in effect, ms (0 never)
    code: str = ''                                   # a one-time code found in its text (copy-code)

    @property
    def urgency(self):
        value = self.hints.get('urgency', 1)
        try:
            value = int(value)
        except (TypeError, ValueError, OverflowError):      # infinity too
            return 1
        return min(max(value, 0), 2)

    @property
    def urgency_name(self):
        return URGENCY_NAMES[self.urgency]

    @property
    def category(self):
        return str(self.hints.get('category', ''))

    @property
    def desktop_entry(self):
        return str(self.hints.get('desktop-entry', ''))

    @property
    def stack_tag(self):
        for hint in TAG_HINTS:
            value = self.hints.get(hint)
            if value not in (None, ''):
                return str(value)
        return ''

    @property
    def progress(self):
        value = self.hints.get('value')
        if value is None:
            return None
        try:
            return min(max(int(value), 0), 100)
        except (TypeError, ValueError, OverflowError):
            return None

    @property
    def title_end(self):
        """The x-notifyd-title-end hint's markup, or '' when it is not set or blank."""
        value = self.hints.get(TITLE_END_HINT)
        return value if isinstance(value, str) and value.strip() else ''

    @property
    def body_end(self):
        """The x-notifyd-body-end hint's markup, or '' when it is not set or blank."""
        value = self.hints.get(BODY_END_HINT)
        return value if isinstance(value, str) and value.strip() else ''

    @property
    def image_caption(self):
        """The x-notifyd-image-caption hint's markup, or '' when it is not set or blank."""
        value = self.hints.get(IMAGE_CAPTION_HINT)
        return value if isinstance(value, str) and value.strip() else ''

    @property
    def stack(self):
        """Which stack of popups it goes in: the same position (anchor, x, y, margin, gap, follow, monitor) is the
        same stack; a rule's `position` starts another one."""
        position = self.settings.get('position') or {}
        return json.dumps({key: position.get(key) for key in STACK_KEYS}, sort_keys=True, default=str)

    @property
    def action_icons(self):
        """The action-icons hint: each action's key is an icon name to draw instead of its label."""
        return bool(self.hints.get('action-icons', False))

    @property
    def resident(self):
        return bool(self.hints.get('resident', False))

    @property
    def transient(self):
        return bool(self.hints.get('transient', False))

    @property
    def can_reply(self):
        return any(key == REPLY_ACTION for key, _label in self.actions)

    def action_label(self, key):
        return next((label for k, label in self.actions if k == key), None)

    def summary_dict(self):
        """What logs, history and the watch stream show (no image data)."""
        hints = kept_hints(self.hints)
        return {
            'id': self.id,
            'app': self.app,
            'summary': self.summary,
            **({'title_end': self.title_end} if self.title_end else {}),
            **({'body_end': self.body_end} if self.body_end else {}),
            **({'image_caption': self.image_caption} if self.image_caption else {}),
            'body': self.body,
            'urgency': self.urgency_name,
            'category': self.category,
            'stack_tag': self.stack_tag,
            'actions': [key for key, _ in self.actions],
            'rules': list(self.rules),
            'timeout': self.timeout,
            'received': self.received,
            'mode': self.mode,
            'duplicates': self.duplicates,
            **({'group': self.group} if self.group else {}),
            **({'expired_at': self.expired_at} if self.expired_at else {}),
            **({'sender': dict(self.sender)} if self.sender else {}),
            **({'app_icon': self.app_icon} if self.app_icon else {}),
            **({'image': self.image_path} if self.image_path else {}),
            **({'hints': hints} if hints else {}),
        }

    @property
    def image_path(self):
        """The image-path hint (a file path, file:// URI or icon name), or ''."""
        for hint in ('image-path', 'image_path'):
            value = self.hints.get(hint)
            if isinstance(value, str) and value:
                return value
        return ''


def actions_from_list(flat):
    """[key1, label1, key2, label2, ...] as sent over D-Bus -> [(key, label)]."""
    flat = list(flat or [])
    return [(flat[i], flat[i + 1]) for i in range(0, len(flat) - 1, 2)]
