"""Generate shared design tokens from the application's single configuration."""
import re

FONTS = {
    'system': '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    'humanist': '"Avenir Next", "Segoe UI", -apple-system, sans-serif',
    'serif': 'Georgia, "Times New Roman", serif',
}
COLOR_KEYS = ('primary', 'background', 'surface', 'ink', 'muted', 'border', 'success', 'danger')
NUMBER_RANGES = {
    'font_size': (14, 20),
    'control_height': (44, 60),
    'radius': (0, 24),
    'space': (3, 6),
    'max_width': (960, 1600),
}


def validate_theme(theme):
    if not isinstance(theme, dict):
        raise ValueError('Проверьте раздел ui.theme в конфигурации.')
    colors = theme.get('colors', {})
    if not isinstance(colors, dict):
        raise ValueError('Цвета интерфейса должны быть объектом с именованными цветами.')
    for key in COLOR_KEYS:
        if not isinstance(colors.get(key), str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', colors[key]):
            raise ValueError(f'Цвет {key} должен быть записан как #RRGGBB.')
    if theme.get('font') not in FONTS:
        raise ValueError('Выберите шрифт интерфейса: system, humanist или serif.')
    if not isinstance(theme.get('font_labels'),dict) or set(theme['font_labels'])!=set(FONTS) or any(not isinstance(v,str) or not v.strip() for v in theme['font_labels'].values()):raise ValueError('Проверьте подписи доступных шрифтов интерфейса.')
    for key, (minimum, maximum) in NUMBER_RANGES.items():
        value = theme.get(key)
        if type(value) not in (int, float) or not minimum <= value <= maximum:
            raise ValueError(f'Параметр оформления {key}: от {minimum} до {maximum}.')


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def mix(first, second, amount):
    return '#' + ''.join(f'{round(a * (1 - amount) + b * amount):02x}'
                         for a, b in zip(rgb(first), rgb(second)))


def luminance(color):
    channels = [v / 255 for v in rgb(color)]
    channels = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in channels]
    return sum(v * w for v, w in zip(channels, (.2126, .7152, .0722)))


def contrast(first, second):
    a, b = sorted((luminance(first), luminance(second)))
    return (b + .05) / (a + .05)


def readable_foreground(background, candidates):
    best = max(candidates, key=lambda color: contrast(background, color))
    if contrast(background, best) >= 4.5:
        return best
    return max(('#000000', '#ffffff'), key=lambda color: contrast(background, color))


def readable_accent(primary, ink, backgrounds):
    candidates = [mix(primary, ink, n / 50) for n in range(51)]
    candidates += ['#000000', '#ffffff']
    score = lambda color: min(contrast(color, background) for background in backgrounds)
    for color in candidates:
        if score(color) >= 4.5:
            return color
    return max(candidates, key=score)


def tokens(c):
    theme = c['ui']['theme']
    validate_theme(theme)
    colors = theme['colors']
    primary, surface, ink = (colors[key] for key in ('primary', 'surface', 'ink'))
    primary_hover = mix(primary, ink, .18)
    primary_soft = mix(primary, surface, .94)
    workspace = mix(primary, colors['background'], .95)
    on_primary = readable_foreground(primary, (surface, ink))
    values = {'color-' + key: color.lower() for key, color in colors.items()}
    values.update({
        'color-on-primary': on_primary,
        'color-on-primary-hover': readable_foreground(primary_hover, (surface, ink)),
        'color-primary-text': readable_accent(primary, ink, (surface, colors['background'], primary_soft, workspace, mix(ink, surface, .975))),
        'color-primary-hover': primary_hover,
        'color-primary-soft': primary_soft,
        'color-surface-subtle': mix(ink, surface, .975),
        'color-workspace': workspace,
        'color-danger-soft': mix(colors['danger'], surface, .93),
        'color-danger-border': mix(colors['danger'], surface, .72),
        'font-family': FONTS[theme['font']],
        'font-family-book': FONTS['serif'],
        'font-size-base': f"{theme['font_size']:g}px",
        'font-size-small': f"{theme['font_size'] * .875:g}px",
        'font-size-caption': f"{theme['font_size'] * .75:g}px",
        'font-size-section': f"{theme['font_size'] * 1.25:g}px",
        'font-size-heading': f"{theme['font_size'] * 1.5:g}px",
        'font-size-title': f"{theme['font_size'] * 2:g}px",
        'control-height': f"{theme['control_height']:g}px",
        'radius-sm': f"{max(0, theme['radius'] - 4):g}px",
        'radius-md': f"{theme['radius']:g}px",
        'radius-lg': f"{theme['radius'] + 4:g}px",
        'radius-pill': '999px',
        'layout-max-width': f"{theme['max_width']:g}px",
    })
    for number in range(1, 13):
        values[f'space-{number}'] = f"{theme['space'] * number:g}px"
    r, g, b = rgb(ink)
    values.update({
        'shadow-paper': f'0 8px 24px rgba({r},{g},{b},.10)',
        'shadow-sheet': f'0 1px 2px rgba({r},{g},{b},.18),0 10px 30px rgba({r},{g},{b},.16)',
        'shadow-dialog': f'0 24px 72px rgba({r},{g},{b},.24)',
        'color-backdrop': f'rgba({r},{g},{b},.35)',
    })
    return values


def stylesheet(c):
    return ':root {\n' + ''.join(f'  --{key}: {value};\n' for key, value in tokens(c).items()) + '}\n'


def icon(c):
    values = tokens(c)
    primary, foreground = values['color-primary'], values['color-on-primary']
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40">'
            f'<rect width="40" height="40" rx="10" fill="{primary}"/>'
            f'<path d="M8 11c4-1 8 0 12 3 4-3 8-4 12-3v19c-4-1-8 0-12 2-4-2-8-3-12-2z" fill="{foreground}"/>'
            f'<path d="M20 14v18M12 16l4 1m-4 4 4 1m8-5 4-1m-4 6 4-1" stroke="{primary}" stroke-width="1.7" fill="none"/></svg>')
