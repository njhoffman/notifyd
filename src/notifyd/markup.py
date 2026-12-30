"""Notification text: Pango markup, preset-named styles, and safe fallbacks.

Senders write Pango markup (the spec's <b> <i> <u> <a> <img>, plus <span> as dunst renders it).
A span can name a style of the preset instead of spelling out its attributes:

    <span class="accent">text</span>   ->  <span foreground="#7aa2f7" weight="bold">text</span>

with `style.classes.accent: {foreground: '#7aa2f7', weight: bold}` in the preset or config.
Markup that does not parse is shown as typed rather than dropped, and `markup_error` says why, so
the popup and the center can flag it instead of silently showing tags.
"""

import html
import html.entities
import re

import gi

gi.require_version('Pango', '1.0')
from gi.repository import GLib, Pango  # noqa: E402

_CLASS_ATTR = re.compile(r'''\sclass\s*=\s*(["'])([^"']*)\1''')
_SPAN_OPEN = re.compile(r'<span\b[^>]*>', re.I)
_BR = re.compile(r'<br\s*/?>', re.I)
# HTML block tags web apps send: a closing one ends a line, an opening one goes (other unknown tags
# still make the text show as typed, flagged)
_BLOCK_OPEN = re.compile(r'<(?:p|div)(?:\s[^<>]*)?>', re.I)
_BLOCK_CLOSE = re.compile(r'</(?:p|div)\s*>', re.I)
_IMG = re.compile(r'<img\b[^>]*>', re.I)
_ALT = re.compile(r'''\balt\s*=\s*(["'])(.*?)\1''', re.I | re.S)
_BARE_AMP = re.compile(r'&(?!(?:[a-zA-Z][a-zA-Z0-9]*|#[0-9]+|#x[0-9a-fA-F]+);)')
_NAMED_ENTITY = re.compile(r'&([a-zA-Z][a-zA-Z0-9]*);')
_XML_ENTITIES = {'amp', 'lt', 'gt', 'quot', 'apos'}
_BARE_LT = re.compile(r'<(?![A-Za-z/!?])')   # "a < b", "<3": cannot start a tag
# Pango span attributes (and the short forms) a class may set
SPAN_ATTRS = {
    'font', 'font_desc', 'font_family', 'face', 'size', 'font_size', 'style', 'weight', 'variant', 'stretch',
    'foreground', 'fgcolor', 'color', 'background', 'bgcolor', 'alpha', 'fgalpha', 'bgalpha',
    'underline', 'underline_color', 'overline', 'strikethrough', 'strikethrough_color', 'rise',
    'letter_spacing', 'font_features', 'allow_breaks', 'insert_hyphens', 'baseline_shift', 'font_scale',
    'text_transform', 'line_height',      # line_height (Pango 1.50): a factor or points, for the lines it is on
}


def escape(text):
    return GLib.markup_escape_text(text or '')


# <a href="..." [title="..."]>: GtkLabel takes it, Pango does not know it
_A_TAG = re.compile(r'''<(?:a((?:\s+(?:href|title)\s*=\s*(?:"[^"]*"|'[^']*'))+)\s*|(/a)\s*)>''')
_HREF = re.compile(r'''\shref\s*=\s*(["'])(.*?)\1''', re.S)
LINK_SCHEMES = ('http', 'https', 'mailto')

# one-time codes: 4-8 digits (or 3+3 / 4+4 with a space or dash) said to be a code by a whole word
_CODE_WORDS = (r'\b(?:code|otp|passcode|pass\s+code|pin|2fa|verification|token|'
               r'one[-\s]?time\s+(?:code|password|passcode|pin))\b')
_CODE = r'(?<![\w.,/:+-])(?:[A-Za-z]{1,2}-)?(\d{3,4}[ -]\d{3,4}|\d{4,8})(?![\w/:%-]|[.,]\d)'
_PLAIN_CODE = r'(?<![\w.,/:+-])(\d{4,8})(?![\w/:%-]|[.,]\d)'
# "code" that names something else: a zip code, an error or status code, ...
_NOT_A_CODE = re.compile(r'\b(?:zip|postal|post|area|country|error|status|exit|return|response|http|source|'
                         r'promo|discount|dress|qr|bar)\s+$', re.I)
# right after the word: "login code: 734 912", "PIN 5521", "verification code is 123456"
_CODE_NEXT = re.compile(_CODE_WORDS + r'(?:\s+(?:number|code|no\.?))?\s*(?:\bis\b\s*)?[:=#-]?\s*' + _CODE, re.I)
# further on, after "is" in the same sentence: "Your OTP for txn of Rs 5000 is 482913"
_CODE_IS = re.compile(_CODE_WORDS + r'(?:[^.!?\n]|\.(?=\d)){0,80}?\bis\b\s*:?\s*' + _CODE, re.I)   # 2,500.00 is no end
# digits first: "482913 is your Google verification code", "Use 5521 as your PIN"
_CODE_BEFORE = re.compile(_CODE + r'\s+(?:is|as)\s+(?:(?:your|the|a)\s+)?(?:[\w-]+\s+){0,3}?' + _CODE_WORDS, re.I)
# "Enter 482913 to verify your account" (unsplit digits: "Call 555-1234 to verify" is a phone number)
_CODE_TO = re.compile(_PLAIN_CODE + r'\s+to\s+(?:verify|confirm|sign\s*in|log\s*in|continue)\b', re.I)


def pango_view(text):
    """TEXT with its links as spans, as Pango sees what GtkLabel shows. A link without an href, a
    nested one or a stray </a> is left as it is, so the text does not parse (GtkLabel refuses those)."""
    depth = 0

    def swap(found):
        nonlocal depth
        if found.group(2):          # </a>
            if depth != 1:
                return found.group(0)
            depth = 0
            return '</span>'
        # attribute values are markup too: a bare & in one fails here, and _normalize escapes it
        if depth or not _HREF.search(found.group(1)) or _BARE_AMP.search(found.group(1)) or '<' in found.group(1):
            return found.group(0)
        depth = 1
        return '<span>'
    return _A_TAG.sub(swap, text) if '<a' in text.lower() else text


_NON_ASCII = re.compile('[^\\x00-\\x7f]')


def _parse(text):
    """Pango.parse_markup of TEXT; GLib.Error when it is not valid. GLib can cut a tag's name in the middle of a
    character in the error's text, which PyGObject then fails to read and raises as something else. Tags and
    entities are ASCII, so whether TEXT is valid shows with its other characters replaced."""
    if not text.isascii():
        Pango.parse_markup(_NON_ASCII.sub('_', text), -1, '\0')
    return Pango.parse_markup(text, -1, '\0')


def parses(text):
    try:
        _parse(pango_view(text))
        return True
    except GLib.Error:
        return False


_TAG = re.compile(r'<[^<>]*>')


def plain_text(markup):
    """The text of MARKUP without tags (also when it is not valid markup)."""
    try:
        return _parse(pango_view(markup))[2]
    except GLib.Error:
        return html.unescape(_TAG.sub('', markup))


def one_time_code(text):
    """The one-time code in TEXT (plain text), digits only, or None: 4-8 digits (or 3+3 / 4+4 with a
    space or dash) right after a word such as code, OTP, PIN, passcode or verification, after "is"
    later in that sentence, or before "is/as your ... code" or "to verify". A zip, error or status code
    is not one."""
    # each run of whitespace as one character: the patterns' \s* take quadratic time in a long one
    text = re.sub(r'\s+', lambda run: '\n' if '\n' in run.group() else ' ', text or '')
    for pattern in (_CODE_NEXT, _CODE_IS, _CODE_BEFORE, _CODE_TO):
        for found in pattern.finditer(text):
            starts_at_word = pattern in (_CODE_NEXT, _CODE_IS)
            before = text[max(found.start() - 40, 0):found.start()]
            if starts_at_word and _NOT_A_CODE.search(before):   # "Zip code 90210"
                continue
            digits = re.sub(r'\D', '', found.group(1))
            if 4 <= len(digits) <= 8:
                return digits
    return None


def safe_link(uri):
    """Whether a clicked link may be opened: only http(s) and mailto, never file: and the like."""
    scheme, colon, _rest = (uri or '').partition(':')
    return bool(colon) and scheme.lower() in LINK_SCHEMES


def action_link(uri):
    """The action key of an `action:KEY` link, or None for any other link."""
    scheme, colon, key = (uri or '').partition(':')
    return key if colon and scheme.lower() == 'action' and key else None


_OPEN_MARK, _CLOSE_MARK = '\ue000', '\ue001'      # private-use: never in a sender's text that matters


def split_action_links(markup):
    """MARKUP with its `<a href="action:KEY">` links unwrapped, and [(key, start, end)]: the byte range
    of each one's text in the label's text (as Pango lays it out). GtkLabel draws every link in the
    theme's link color, underlined, over the sender's own styling; an action link is notifyd's, so its
    text keeps the sender's look and notifyd finds the click itself. Other links stay for GtkLabel. On
    markup that does not parse, MARKUP is returned as it is, with no ranges."""
    if 'action:' not in markup.lower():
        return markup, []
    keys, depth = [], 0

    def swap(found):
        nonlocal depth
        if found.group(2):                       # </a>
            if depth == 2:
                depth = 0
                return _CLOSE_MARK
            depth = 0
            return found.group(0)
        href = _HREF.search(found.group(1))
        key = action_link(html.unescape(href.group(2))) if href else None
        if key is None or depth:
            depth = 1
            return found.group(0)
        keys.append(key)
        depth = 2
        return _OPEN_MARK
    marked = _A_TAG.sub(swap, markup)
    if not keys:
        return markup, []
    try:
        text = _parse(pango_view(marked))[2]
    except GLib.Error:
        return markup, []
    ranges, offset, index, start = [], 0, 0, None
    for char in text:
        if char == _OPEN_MARK:
            start = offset
        elif char == _CLOSE_MARK:
            if start is not None and index < len(keys):
                ranges.append((keys[index], start, offset))
            index += 1
            start = None
        else:
            offset += len(char.encode())
    return marked.replace(_OPEN_MARK, '').replace(_CLOSE_MARK, ''), ranges


def expand_classes(text, classes):
    """Replace class="a b" on spans with the attributes CLASSES gives those names."""
    if 'class' not in text:
        return text

    def span(found):
        tag = found.group(0)
        attr = _CLASS_ATTR.search(tag)
        if not attr:
            return tag
        attrs = {}
        for name in attr.group(2).split():
            for key, value in (classes or {}).get(name, {}).items():
                key = str(key).replace('-', '_')
                if key in SPAN_ATTRS:
                    attrs[key] = value
        rendered = ''.join(f' {key}="{escape(str(value))}"' for key, value in attrs.items())
        return tag[:attr.start()] + rendered + tag[attr.end():]
    return _SPAN_OPEN.sub(span, text)


def _alt_text(found):
    alt = _ALT.search(found.group(0))
    return alt.group(2) if alt else ''


def _entity(found):
    """An HTML entity Pango does not know (&nbsp; &hellip;) as a number; an unknown one as text."""
    name = found.group(1)
    if name in _XML_ENTITIES:
        return found.group(0)
    code = html.entities.name2codepoint.get(name)
    return f'&#{code};' if code else f'&amp;{name};'


def _normalize(text, classes):
    """TEXT with <br>, <img>, HTML entities and span classes turned into Pango, and a bare & or <
    fixed when that helps."""
    text = _BR.sub('\n', text or '')
    if _BLOCK_CLOSE.search(text) or _BLOCK_OPEN.search(text):
        text = _BLOCK_OPEN.sub('', _BLOCK_CLOSE.sub('\n', text)).strip('\n')
    if '&' in text:
        text = _NAMED_ENTITY.sub(_entity, text)
    text = _IMG.sub(_alt_text, text)
    text = expand_classes(text, classes)
    if not parses(text):
        fixed = _BARE_LT.sub('&lt;', _BARE_AMP.sub('&amp;', text))   # "Tom & Jerry", "a < b"
        if parses(fixed):
            return fixed
    return text


def markup_error(text, mode='full', classes=None):
    """Why TEXT is not valid markup after the usual fixes ('' when it is, or in plain mode)."""
    if mode == 'plain' or not text or ('<' not in text and '&' not in text):
        return ''
    try:
        _parse(pango_view(_normalize(text, classes)))
        return ''
    except GLib.Error as exc:
        return exc.message or 'invalid markup'


def prepare(text, mode='full', classes=None):
    """TEXT as Pango markup ready for a label, in MODE: full, strip (text only) or plain (as typed)."""
    text = text or ''
    if mode == 'plain':
        return escape(text)
    text = _normalize(text, classes)
    if not parses(text):
        text = escape(text)
    if mode == 'strip':
        return escape(plain_text(text))
    return text


# what a cut in the middle of a tag or entity leaves
_HALF_TAG = re.compile(r'(?:</?[a-zA-Z][^<>]{0,500}|&#?\w{0,10})$')
_OPEN_OR_CLOSE = re.compile(r'<(/?)([a-zA-Z]+)\b[^>]*?(/?)>')


def cap_lines(markup, lines):
    """MARKUP cut to its first LINES lines (paragraphs) with an ellipsis, open tags closed, or None
    when it has no more than that. Pango's line limit counts per paragraph, so a body of many short
    lines would otherwise show them all."""
    if lines <= 0 or markup.count('\n') < lines:
        return None
    kept = '\n'.join(markup.split('\n')[:lines])
    capped = _closed(kept)
    return capped if parses(capped) else escape(plain_text(kept)) + '…'


def split_at_line(markup, lines):
    """(MARKUP's first LINES lines, the rest), each markup on its own: tags open at the break are closed at
    the end of the first part and opened again at the start of the rest. (MARKUP, '') when it has no
    more lines than that."""
    if lines <= 0:
        return '', markup
    stack, count = [], 0
    for found in _OPEN_OR_CLOSE_OR_BREAK.finditer(markup):
        if found.group(0) == '\n':
            count += 1
            if count == lines:
                head = markup[:found.start()] + ''.join(f'</{name}>' for name, _tag in reversed(stack))
                return head, ''.join(tag for _name, tag in stack) + markup[found.end():]
            continue
        closing, name, empty = found.groups()
        if empty:
            continue
        if closing:
            if stack and stack[-1][0] == name:
                stack.pop()
        else:
            stack.append((name, found.group(0)))
    return markup, ''


_OPEN_OR_CLOSE_OR_BREAK = re.compile(_OPEN_OR_CLOSE.pattern + r'|\n')


def _closed(kept):
    """KEPT, the start of some markup, with an ellipsis and its open tags closed."""
    stack = []
    for found in _OPEN_OR_CLOSE.finditer(kept):
        closing, name, empty = found.groups()
        if empty:
            continue
        if closing:
            if stack and stack[-1] == name:
                stack.pop()
        else:
            stack.append(name)
    return kept + '…' + ''.join(f'</{name}>' for name in reversed(stack))


def cut(text, characters, lines=0):
    """TEXT, as a sender wrote it (markup or not), when it has at most CHARACTERS and LINES (0: any), else
    its start, with open tags closed."""
    kept = text[:characters]
    if lines:
        kept = '\n'.join(kept.split('\n')[:lines])
    if kept == text:
        return text
    kept = _HALF_TAG.sub('', kept)
    closed = _closed(kept)
    return closed if parses(closed) else kept + '…'

