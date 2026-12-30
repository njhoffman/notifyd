"""Images that come inside a notification (image-data hints), without GTK: checked, decoded, and
kept as small thumbnails for the history (the center and `ctl pop` show them after the sender's
data is gone)."""

import gi

gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf, Gio, GLib  # noqa: E402

try:                                     # PyGObject 3.56 deprecates Gio.DesktopAppInfo; older GLib lacks GioUnix
    gi.require_version('GioUnix', '2.0')
    from gi.repository import GioUnix
    DesktopAppInfo = GioUnix.DesktopAppInfo
except (ImportError, ValueError, AttributeError):
    DesktopAppInfo = Gio.DesktopAppInfo

from notifyd.files import private_dir  # noqa: E402

IMAGE_HINTS = ('image-data', 'image_data', 'icon_data')
THUMB_SIZE, MAX_THUMB_SIZE = 64, 512

MAX_IMAGE_SIDE = 4096
MAX_FILE_PIXELS = 64 * 1024 * 1024   # of a picture file: GdkPixbuf decodes all of it before scaling it down


def file_too_large(kind, width, height):
    """Whether a picture file (what Pixbuf.get_file_info says of it) has too many pixels to decode."""
    return kind is not None and not kind.is_scalable() and width * height > MAX_FILE_PIXELS


def image_data_problem(data):
    """Why an image-data hint (width, height, rowstride, has_alpha, bits, channels, pixels) cannot be
    drawn safely, or ''. GdkPixbuf only checks the buffer against width*height*channels, so a large
    rowstride would make it read past the buffer in C (a crash, not an exception)."""
    try:
        width, height, rowstride, has_alpha, bits, channels, pixels = data
    except (TypeError, ValueError):
        return 'not (iiibiiay)'
    if not all(isinstance(v, int) for v in (width, height, rowstride, bits, channels)):
        return 'not (iiibiiay)'
    if bits != 8:
        return f'{bits} bits per sample (only 8)'
    if channels != (4 if has_alpha else 3):
        return f'{channels} channels with has_alpha={bool(has_alpha)}'
    if not (0 < width <= MAX_IMAGE_SIDE and 0 < height <= MAX_IMAGE_SIDE):
        return f'size {width}x{height} (1..{MAX_IMAGE_SIDE})'
    if rowstride < width * channels:
        return f'rowstride {rowstride} < {width * channels}'
    need = rowstride * (height - 1) + width * channels
    if not isinstance(pixels, (bytes, bytearray)) or len(pixels) < need:
        return f'{len(pixels) if isinstance(pixels, (bytes, bytearray)) else "no"} bytes of pixels, {need} needed'
    return ''


def pixbuf_from_image_data(data):
    """The pixbuf of an image-data hint; ValueError when it is malformed."""
    problem = image_data_problem(data)
    if problem:
        raise ValueError(f'image-data: {problem}')
    width, height, rowstride, has_alpha, bits, _channels, pixels = data
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(pixels), GdkPixbuf.Colorspace.RGB, has_alpha,
                                           bits, width, height, rowstride)


GLYPH_SPREAD = 24          # how far apart a one-gray picture's channels may be (0..255)
GLYPH_MIN_CONTRAST = 2.0   # against the card; below this (WCAG ratio, 1..21) a glyph is hard to make out


def _luminance(color):
    """The WCAG relative luminance (0..1) of an (r, g, b) of 0..255."""
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in (v / 255 for v in color)]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(one, other):
    """The WCAG contrast ratio (1..21) of two (r, g, b) colors."""
    low, high = sorted((_luminance(one), _luminance(other)))
    return (high + 0.05) / (low + 0.05)


def glyph_color(pixbuf):
    """The (r, g, b) of a one-gray glyph, as Android's notification icons are: a picture with see-through
    parts whose visible pixels (at least half opaque) are all about one gray. None for anything else."""
    if not pixbuf.get_has_alpha():
        return None
    width, stride, pixels = pixbuf.get_width(), pixbuf.get_rowstride(), pixbuf.get_pixels()
    low, high, see_through = 255, 0, False
    for y in range(pixbuf.get_height()):
        row = pixels[y * stride:y * stride + width * 4]
        for r, g, b, alpha in zip(row[0::4], row[1::4], row[2::4], row[3::4], strict=True):
            if alpha < 128:
                see_through = True
                continue
            low, high = min(low, r, g, b), max(high, r, g, b)
            if high - low > GLYPH_SPREAD:
                return None
    if not see_through or low > high:            # opaque all over, or nothing visible
        return None
    return ((low + high) // 2,) * 3


def visible_glyph(pixbuf, background, foreground):
    """PIXBUF, or, when it is a one-gray glyph that would vanish on BACKGROUND, the same shape in
    FOREGROUND (both (r, g, b)). Left alone when FOREGROUND would be no easier to see."""
    color = glyph_color(pixbuf)
    if color is None:
        return pixbuf
    ratio = contrast(color, background)
    if ratio >= GLYPH_MIN_CONTRAST or contrast(foreground, background) <= ratio:
        return pixbuf
    width, height, stride = pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_rowstride()
    pixels = pixbuf.get_pixels()
    out = bytearray(bytes((*foreground, 0)) * (width * height))
    for y in range(height):
        out[y * width * 4 + 3:(y + 1) * width * 4:4] = pixels[y * stride + 3:y * stride + width * 4:4]
    return GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(out)), GdkPixbuf.Colorspace.RGB, True, 8,
                                           width, height, width * 4)


def save_thumbnail(hints, directory, name, size=THUMB_SIZE):
    """Save the first image-data among HINTS as DIRECTORY/NAME.png (at most SIZE px, 0600); its path,
    or None when there is none or it is malformed."""
    for hint in IMAGE_HINTS:
        data = hints.get(hint)
        if not isinstance(data, tuple):
            continue
        try:
            pixbuf = pixbuf_from_image_data(data)
            width, height = pixbuf.get_width(), pixbuf.get_height()
            if max(width, height) > size:
                factor = size / max(width, height)
                pixbuf = pixbuf.scale_simple(max(int(width * factor), 1), max(int(height * factor), 1),
                                             GdkPixbuf.InterpType.BILINEAR)
            private_dir(directory)
            path = directory / f'{name}.png'
            tmp = directory / f'{name}.tmp'
            pixbuf.savev(str(tmp), 'png', [], [])
            tmp.chmod(0o600)
            tmp.replace(path)
            return path
        except (ValueError, GLib.Error, OSError):
            return None
    return None


def prune_thumbnails(directory, keep_names):
    """Remove the thumbnails in DIRECTORY no history entry names (KEEP_NAMES: file names)."""
    try:
        files = list(directory.glob('*.png'))
    except OSError:
        return
    for path in files:
        if path.name not in keep_names:
            try:
                path.unlink()
            except OSError:
                pass


class SeenOnce:
    """The last KEPT keys seen, for a warning given once per key: first(key) is True the first time (and
    again once KEPT newer keys pushed it out), so a sender making up a new path each time cannot grow it."""

    def __init__(self, kept=256):
        self.kept, self.keys = kept, {}

    def first(self, key):
        if key in self.keys:
            return False
        if len(self.keys) >= self.kept:
            self.keys.pop(next(iter(self.keys)))       # the oldest
        self.keys[key] = True
        return True

    def clear(self):
        self.keys.clear()

    def __len__(self):
        return len(self.keys)


_desktop_icons = {}
DESKTOP_ICONS_KEPT = 256   # entries looked up; a sender can send any desktop-entry, so the cache is capped


def desktop_icon(entry):
    """The icon (a theme name or a file path) of desktop entry ENTRY ('firefox', 'org.gnome.Nautilus'),
    or ''. Electron and browser apps often send no app_icon but this hint."""
    if not entry:
        return ''
    if entry not in _desktop_icons:
        if len(_desktop_icons) >= DESKTOP_ICONS_KEPT:
            _desktop_icons.pop(next(iter(_desktop_icons)))   # the oldest lookup
        icon = ''
        for name in dict.fromkeys((entry, entry.lower())):
            name = name.removesuffix('.desktop')
            try:
                info = DesktopAppInfo.new(f'{name}.desktop')
            except TypeError:
                info = None
            gicon = info.get_icon() if info is not None else None
            if isinstance(gicon, Gio.FileIcon) and gicon.get_file().get_path():
                icon = gicon.get_file().get_path()
            elif isinstance(gicon, Gio.ThemedIcon) and gicon.get_names():
                icon = gicon.get_names()[0]
            if icon:
                break
        _desktop_icons[entry] = icon
    return _desktop_icons[entry]
