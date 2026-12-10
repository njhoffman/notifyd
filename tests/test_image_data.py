"""image-data hints: checked before GdkPixbuf reads them (a bad rowstride crashed the daemon)."""
import pytest

from notifyd.render.gtk import MAX_IMAGE_SIDE, image_data_problem, pixbuf_from_data, visible_glyph


def rgb(width, height, rowstride=None, alpha=False, extra=0):
    channels = 4 if alpha else 3
    rowstride = rowstride or width * channels
    return (width, height, rowstride, alpha, 8, channels, bytes(rowstride * (height - 1) + width * channels + extra))


@pytest.mark.parametrize('data', [
    rgb(10, 10), rgb(10, 10, alpha=True), rgb(10, 10, rowstride=32), rgb(1, 1), rgb(7, 3, rowstride=24),
])
def test_well_formed_image_data_draws(data):
    assert image_data_problem(data) == ''
    pixbuf = pixbuf_from_data(data, 64)
    assert (pixbuf.get_width(), pixbuf.get_height()) == (data[0], data[1])


@pytest.mark.parametrize('data, problem', [
    ((10, 10, 4000000, False, 8, 3, bytes(400)), 'bytes of pixels'),     # the crash: rowstride past the buffer
    ((*rgb(10, 10)[:6], bytes(299)), 'bytes of pixels'),               # one byte short
    ((10, 10, 20, False, 8, 3, bytes(1000)), 'rowstride 20 < 30'),
    ((10, 10, 30, False, 16, 3, bytes(1000)), 'bits'),
    ((10, 10, 40, True, 8, 3, bytes(1000)), 'channels'),
    ((10, 10, 30, False, 8, 4, bytes(1000)), 'channels'),
    ((0, 10, 30, False, 8, 3, bytes(1000)), 'size'),
    ((10, -1, 30, False, 8, 3, bytes(1000)), 'size'),
    ((MAX_IMAGE_SIDE + 1, 1, (MAX_IMAGE_SIDE + 1) * 3, False, 8, 3, bytes(1)), 'size'),
    ((10, 10, 30, False, 8, 3), 'not (iiibiiay)'),
    (('10', 10, 30, False, 8, 3, bytes(1000)), 'not (iiibiiay)'),
    ((10, 10, 30, False, 8, 3, None), 'no bytes'),
])
def test_malformed_image_data_is_refused_before_gdkpixbuf(data, problem):
    assert problem in image_data_problem(data)
    with pytest.raises(ValueError, match='image-data'):
        pixbuf_from_data(data, 0)


DESKTOP_SCRIPT = r"""
import sys
sys.path.insert(0, sys.argv[1])
from notifyd.images import desktop_icon
print(repr(desktop_icon('chatapp')), repr(desktop_icon('ChatApp')), repr(desktop_icon('pathapp.desktop')),
      repr(desktop_icon('missing')), repr(desktop_icon('')))
"""


def test_desktop_entry_icons(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path
    apps = tmp_path / 'data' / 'applications'
    apps.mkdir(parents=True)
    (apps / 'chatapp.desktop').write_text('[Desktop Entry]\nType=Application\nName=Chat\nExec=true\nIcon=chat-icon\n')
    (apps / 'pathapp.desktop').write_text(
        f'[Desktop Entry]\nType=Application\nName=P\nExec=true\nIcon={tmp_path}/p.png\n')
    env = {**os.environ, 'XDG_DATA_HOME': str(tmp_path / 'data'), 'XDG_DATA_DIRS': str(tmp_path / 'none')}
    src = Path(__file__).resolve().parent.parent / 'src'
    out = subprocess.run([sys.executable, '-c', DESKTOP_SCRIPT, str(src)], env=env, capture_output=True, text=True,
                         check=True).stdout.split()
    assert out == ["'chat-icon'", "'chat-icon'", f"'{tmp_path}/p.png'", "''", "''"]


BLACK, WHITE, CARD = (0, 0, 0), (255, 255, 255), (46, 52, 64)
TEXT = (170, 204, 255)


def glyph(*colors, alpha=255, clear=True, pad=0):
    """A 4x2 picture: COLORS repeated over its pixels, the first one see-through when CLEAR."""
    pixels = [(*colors[i % len(colors)], alpha) for i in range(8)]
    if clear:
        pixels[0] = (200, 10, 10, 0)
    rows = [b''.join(bytes(p) for p in pixels[y * 4:y * 4 + 4]) + bytes(pad) for y in (0, 1)]
    return pixbuf_from_data((4, 2, 16 + pad, True, 8, 4, b''.join(rows)), 64)


def pixels_of(pixbuf):
    data, stride = pixbuf.get_pixels(), pixbuf.get_rowstride()
    return [tuple(data[y * stride + x * 4:y * stride + x * 4 + 4])
            for y in range(pixbuf.get_height()) for x in range(pixbuf.get_width())]


@pytest.mark.parametrize('color, background', [
    (BLACK, BLACK), (BLACK, CARD), ((60, 60, 60), CARD), (WHITE, (249, 237, 190))])
@pytest.mark.parametrize('pad', [0, 8])
def test_hidden_glyph_takes_the_text_color(color, background, pad):
    text = TEXT if background != (249, 237, 190) else (85, 85, 85)
    out = pixels_of(visible_glyph(glyph(color, pad=pad), background, text))
    assert out[0][3] == 0 and out[1:] == [(*text, 255)] * 7


def test_recolored_glyph_keeps_its_soft_edges():
    out = pixels_of(visible_glyph(glyph(BLACK, alpha=140), BLACK, TEXT))
    assert out[1:] == [(*TEXT, 140)] * 7


@pytest.mark.parametrize('picture, background, text', [
    (glyph(WHITE), BLACK, TEXT),                       # already easy to see
    (glyph(BLACK), WHITE, TEXT),
    (glyph(BLACK, clear=False), BLACK, TEXT),          # opaque: a picture, not a glyph
    (glyph((90, 0, 0)), BLACK, TEXT),                  # a color
    (glyph(BLACK, WHITE), BLACK, TEXT),                # two grays
    (glyph(BLACK, alpha=100), BLACK, TEXT),            # nothing clearly visible to judge
    (glyph(BLACK), BLACK, BLACK),                      # the text would be as hidden
    (pixbuf_from_data((1, 1, 3, False, 8, 3, bytes(3)), 64), BLACK, TEXT),
])
def test_other_pictures_stay_as_they_are(picture, background, text):
    assert visible_glyph(picture, background, text) is picture
