"""GTK CSS from a preset's style mapping (no toolkit import, so it is testable anywhere).

Style keys, all optional:

    font-family, font-size, background, foreground, radius, border-width, border-color,
    padding: [vertical, horizontal] or one number, spacing (between rows),
    title / title-end / body / appname / time / count / image-caption: { size, weight, style, color, family, opacity },
        (title-end: the x-notifyd-title-end hint at the right of the title; quieter than it by default;
        image-caption: the x-notifyd-image-caption hint under the picture)
    low / normal / critical: { background, foreground, border-color },
    progress: { color, background, height, radius, fill, colors, animation },
        (fill: solid, gradient (over colors, laid out across the whole trough) or striped;
         animation: none, shimmer, flow or pulse; any but a plain solid bar is drawn by the renderer)
    timeout-bar: { color, background, height }   (drawn by the renderer, not CSS)
    button: { background, foreground, hover, radius, on, padding, size },   (on: a center button whose
        state is on; padding as above, default [1, 6]; size: the label's font size, default 90%)
    accent: the on-color of center buttons when button.on is not set,
    markup-error: color of the "markup error" mark,
    center-selected: outline of the card selected with the keyboard there,
    center-unread: color of the edge on the cards missed since the center was last opened (transparent: none),
    classes: { name: { Pango span attributes } }   (used by markup, not CSS)
    css: extra raw CSS, appended; `&` in it stands for the style's scope class

Every rule is scoped to the style's own class, so notifications with different styles (a rule
picking another preset, a preview) can be on screen together.
"""

import hashlib
import json
import math
import re

from notifyd.config import deep_merge

PART_PROPS = {'size': 'font-size', 'weight': 'font-weight', 'style': 'font-style', 'color': 'color',
              'family': 'font-family', 'opacity': 'opacity'}

# the title-end hint's look before the style's title-end key: plainer and dimmer than the title
TITLE_END_DEFAULTS = {'font-weight': 'normal', 'font-style': 'normal', 'font-size': '85%', 'opacity': '0.65'}

# buttons (actions, the center's) before the style's button key: compact, under the body's size
BUTTON_DEFAULTS = {'padding': [1, 6], 'size': '90%'}


def px(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'{value}px'
    return str(value)


def padding(value):
    if isinstance(value, (list, tuple)):
        return ' '.join(px(v) for v in value)
    return px(value)


def font_family(value):
    value = str(value)
    return value if value.startswith(('"', "'")) or ',' in value else f'"{value}"'


# what could end a declaration or a rule: a value holding one could add CSS of its own
_UNSAFE = re.compile(r'[{};]|/\*|\*/|\n')


def safe_value(value):
    return value is not None and not _UNSAFE.search(str(value))


def declarations(props):
    """KEY: VALUE; for each set value, leaving out any that could end its rule (a value is never more
    than one value)."""
    return ' '.join(f'{key}: {value};' for key, value in props.items() if safe_value(value))


def block(selector, props):
    body = declarations(props)
    return f'{selector} {{ {body} }}\n' if body else ''


def part_props(part):
    props = {}
    for key, value in (part or {}).items():
        prop = PART_PROPS.get(key)
        if prop == 'font-size':
            value = px(value)
        elif prop == 'font-family':
            value = font_family(value)
        if prop:
            props[prop] = value
    return props


PROGRESS_FILLS = ('solid', 'gradient', 'striped')
PROGRESS_ANIMATIONS = ('none', 'shimmer', 'flow', 'pulse')
PROGRESS_DEFAULTS = {'background': 'rgba(255, 255, 255, 0.15)', 'height': 6, 'radius': 3}
ANIMATION_PERIOD = 1.6      # seconds for one shimmer sweep, one pulse, or the stripes to move one period


def progress_look(style):
    """STYLE's progress bar as {fill, colors, background, height, radius, animation, problems}: values
    checked and defaulted (an unknown fill or animation is named in problems and taken as solid / none).
    A gradient with fewer than two colors is solid in its one color."""
    progress = style.get('progress') or {}
    problems = []
    fill = progress.get('fill', 'solid')
    if fill not in PROGRESS_FILLS:
        problems.append(f'progress.fill {fill!r}: expected one of {", ".join(PROGRESS_FILLS)}')
        fill = 'solid'
    animation = progress.get('animation', 'none')
    if animation is None or animation is False:
        animation = 'none'
    if animation not in PROGRESS_ANIMATIONS:
        problems.append(f'progress.animation {animation!r}: expected one of {", ".join(PROGRESS_ANIMATIONS)}')
        animation = 'none'
    colors = progress.get('colors')
    colors = [str(c) for c in colors] if isinstance(colors, (list, tuple)) else []
    # a solid or striped bar is in color; without one, the gradient's first color, else the text color
    color = str(progress.get('color') or (colors[0] if colors else None) or style.get('foreground') or '#ffffff')
    if fill == 'gradient' and len(colors) < 2:
        fill = 'solid'
    if fill != 'gradient':
        colors = [color]
    return {'fill': fill, 'colors': colors, 'animation': animation, 'problems': problems,
            'background': progress.get('background', PROGRESS_DEFAULTS['background']),
            'height': _number(progress.get('height'), PROGRESS_DEFAULTS['height'], low=1),
            'radius': _number(progress.get('radius'), PROGRESS_DEFAULTS['radius'], low=0)}


def plain_progress(look):
    """Whether the bar is the toolkit's own (solid, still): CSS draws it, and raw css reaches it."""
    return look['fill'] == 'solid' and look['animation'] == 'none'


def _number(value, default, low):
    try:
        number = float(str(value).removesuffix('px')) if value is not None else default
        return max(number, low) if math.isfinite(number) else default
    except ValueError:
        return default


def animation_phase(now, period=ANIMATION_PERIOD):
    """0..1 through the current period, from the clock: a bar rebuilt by an update carries on where it was."""
    return (now % period) / period


def style_class(style):
    digest = hashlib.sha1(json.dumps(style, sort_keys=True, default=str).encode()).hexdigest()
    return f'nd-{digest[:10]}'


def resolve_style(preset_style, overrides):
    return deep_merge(preset_style or {}, overrides or {})


def card_rules(style, card):
    """The rules of a notification card (CARD is its selector), the same for popups and center cards."""
    base = {
        'background-color': style.get('background'),
        'color': style.get('foreground'),
        'border-radius': px(style['radius']) if 'radius' in style else None,
        'border-style': 'solid' if style.get('border-width') else None,
        'border-width': px(style['border-width']) if 'border-width' in style else None,
        'border-color': style.get('border-color'),
        'padding': padding(style['padding']) if 'padding' in style else None,
        'font-family': font_family(style['font-family']) if 'font-family' in style else None,
        'font-size': px(style['font-size']) if 'font-size' in style else None,
    }
    css = block(card, base)
    if style.get('foreground'):
        css += block(f'{card} label', {'color': style['foreground']})
    if 'spacing' in style:
        css += block(f'{card} .content, {card} .header', {'margin-bottom': px(style['spacing'])})
    for urgency in ('low', 'normal', 'critical'):
        part = style.get(urgency) or {}
        css += block(f'{card}.{urgency}', {
            'background-color': part.get('background'),
            'border-color': part.get('border-color'),
            'color': part.get('foreground'),
        })
        if part.get('foreground'):
            css += block(f'{card}.{urgency} label', {'color': part['foreground']})
    css += block(f'{card} .count', {'font-weight': 'bold', 'opacity': '0.8'})
    css += block(f'{card} .waiting', {'font-weight': 'bold', 'opacity': '0.7'})
    css += block(f'{card} label.markup-error', {
        'color': style.get('markup-error', '#e0af68'), 'font-size': '80%', 'font-weight': 'bold'})
    css += block(f'{card} .title-end', TITLE_END_DEFAULTS)
    css += block(f'{card} .body-end', part_props(style.get('body')))
    for name in ('title', 'title-end', 'body', 'body-end', 'appname', 'time', 'count', 'image-caption'):
        css += block(f'{card} .{name}', part_props(style.get(name)))
    progress = style.get('progress') or {}
    height = px(progress.get('height', PROGRESS_DEFAULTS['height']))
    radius = px(progress['radius']) if 'radius' in progress else None
    css += block(f'{card} progressbar trough', {
        'background-color': progress.get('background', PROGRESS_DEFAULTS['background']),
        'min-height': height, 'border': 'none', 'background-image': 'none', 'border-radius': radius})
    css += block(f'{card} progressbar progress', {
        'background-color': progress.get('color', style.get('foreground')),
        'min-height': height, 'border': 'none', 'background-image': 'none', 'border-radius': radius})
    button = style.get('button') or {}
    css += block(f'{card} button', {
        'background-color': button.get('background', 'rgba(255, 255, 255, 0.08)'),
        'color': button.get('foreground', style.get('foreground')),
        'background-image': 'none', 'border': 'none', 'box-shadow': 'none', 'text-shadow': 'none',
        'border-radius': px(button.get('radius', 3)),
        'padding': padding(button.get('padding', BUTTON_DEFAULTS['padding'])),
        'min-height': '0', 'min-width': '0'})            # the GTK theme's minimum makes them tall
    css += block(f'{card} button label', {'color': button.get('foreground', style.get('foreground')),
                                          'font-size': px(button.get('size', BUTTON_DEFAULTS['size']))})
    css += block(f'{card} button:hover', {'background-color': button.get('hover', 'rgba(255, 255, 255, 0.18)')})
    css += block(f'{card} button.center-button.on', {
        'background-color': button.get('on', style.get('accent', 'rgba(122, 162, 247, 0.45)'))})
    return css


def build_css(style, scope):
    """The CSS for STYLE under class SCOPE."""
    s = f'.{scope}'
    card = f'{s} .notification'
    css = block(f'window{s}', {'background-color': 'transparent'})
    css += card_rules(style, card)
    # a card in the notification center carries its own scope inside the center's: the same rules,
    # one class more specific, so its style wins over the center's
    css += card_rules(style, f'.center {s} .notification')
    css += block(f'.center {s}.center-card', {'border-radius': px(style.get('radius', 4) or 4), 'margin': '2px'})
    css += block(f'.center {s}.center-card.unread .notification', {     # inset: the text stays where it is
        'box-shadow': f"inset 3px 0 0 0 {style.get('center-unread', '#00d7d7')}"})
    css += block(f'.center {s}.center-card.selected', {
        'box-shadow': f"0 0 0 2px {style.get('center-selected', 'rgba(255, 255, 255, 0.45)')}"})
    # the center: only its top part keeps the padding, so cards line up with the popups' text
    css += block(f'{card}.center', {'padding': '0'})
    css += block(f'{card}.center .center-top', {
        'padding': padding(style['padding']) if 'padding' in style else '10px 15px', 'padding-bottom': '0'})
    css += block(f'.center {s} .notification .center-close', {'padding': '0 4px', 'opacity': '0.7'})
    css += block(f'{card}.center .center-time', {'font-size': '28px', 'font-weight': 'bold'})
    css += block(f'{card}.center .center-group', {'margin-top': '6px', 'opacity': '0.85'})
    css += block(f'{card}.center-help', {'padding': '12px 16px', 'border-radius': px(style.get('radius', 4) or 4)})
    css += block(f'{card}.center-help .help-key', {'font-family': 'monospace'})
    css += block(f'{card}.center-help .detail-key', {'opacity': '0.7'})
    if style.get('css'):
        css += str(style['css']).replace('&', s) + '\n'
    return css
