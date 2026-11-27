"""Rendering helpers for the shell. They do not change validation."""

from django import template
from django.utils.safestring import mark_safe

register = template.Library()

# Word + icon shape. debug is shown as info. Colour is never the only cue.
_FLASH = {
    'error': ('Error', 'x-circle', 'message-error'),
    'success': ('Saved', 'check', 'message-success'),
    'warning': ('Warning', 'triangle', 'message-warning'),
    'info': ('Info', 'info', 'message-info'),
    'debug': ('Info', 'info', 'message-info'),
}

_ICONS = {
    'x-circle': (
        '<svg class="icon icon-x-circle" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/>'
        '<path d="M9 9l6 6M15 9l-6 6" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round"/>'
        '</svg>'
    ),
    'check': (
        '<svg class="icon icon-check" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<path d="M5 12.5 9.2 17 19 7" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    'triangle': (
        '<svg class="icon icon-triangle" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<path d="M12 4 21 20H3L12 4z" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linejoin="round"/>'
        '<path d="M12 10v4" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round"/>'
        '<circle cx="12" cy="17" r="0.8" fill="currentColor" stroke="none"/>'
        '</svg>'
    ),
    'info': (
        '<svg class="icon icon-info" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/>'
        '<path d="M12 11v6" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round"/>'
        '<circle cx="12" cy="8" r="0.8" fill="currentColor" stroke="none"/>'
        '</svg>'
    ),
    'house': (
        '<svg class="icon icon-house" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<path d="M4 11 12 4l8 7v9H4v-9z" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linejoin="round"/>'
        '</svg>'
    ),
    'sun': (
        '<svg class="icon icon-sun" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<circle cx="12" cy="12" r="4" fill="none" stroke="currentColor" stroke-width="2"/>'
        '<path d="M12 2.5v2.5M12 19v2.5M2.5 12H5M19 12h2.5M5.1 5.1l1.8 1.8'
        'M17.1 17.1l1.8 1.8M18.9 5.1l-1.8 1.8M6.9 17.1l-1.8 1.8" '
        'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/>'
        '</svg>'
    ),
    'arrow': (
        '<svg class="icon icon-arrow" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<path d="M4 12h14M13 6l6 6-6 6" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/>'
        '</svg>'
    ),
    'mortarboard': (
        '<svg class="icon icon-mortarboard" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<path d="M2 10 12 5l10 5-10 5L2 10z" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linejoin="round"/>'
        '<path d="M6 12.5V16c0 1.6 2.6 3 6 3s6-1.4 6-3v-3.5" fill="none" '
        'stroke="currentColor" stroke-width="2" stroke-linejoin="round"/>'
        '<path d="M22 10v6" fill="none" stroke="currentColor" stroke-width="2" '
        'stroke-linecap="round"/>'
        '</svg>'
    ),
    'users': (
        '<svg class="icon icon-users" aria-hidden="true" focusable="false" '
        'viewBox="0 0 24 24" width="16" height="16">'
        '<circle cx="9" cy="8" r="3" fill="none" stroke="currentColor" stroke-width="2"/>'
        '<path d="M3.5 19a5.5 5.5 0 0 1 11 0" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round"/>'
        '<circle cx="17" cy="9" r="2.2" fill="none" stroke="currentColor" stroke-width="2"/>'
        '<path d="M16.2 14.2A4.2 4.2 0 0 1 21 18.5" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round"/>'
        '</svg>'
    ),
}


def _flash_key(message):
    tags = set(str(getattr(message, 'tags', '') or '').split())
    for name in ('error', 'success', 'warning', 'debug', 'info'):
        if name in tags:
            return name
    return 'info'


@register.simple_tag
def icon(name):
    svg = _ICONS.get(name)
    if svg is None:
        raise ValueError(f'Unknown icon: {name}')
    return mark_safe(svg)


@register.inclusion_tag('includes/flash_item.html')
def flash_item(message):
    word, icon_name, level_class = _FLASH[_flash_key(message)]
    text = str(message)
    return {
        'text': text,
        'word': word,
        'show_word': not text.startswith(word),
        'icon_name': icon_name,
        'level_class': level_class,
    }


@register.simple_tag
def field_widget(field):
    """Add aria for the error and help text. Does not change the value."""
    field_id = field.id_for_label or field.auto_id or field.html_name
    described = []
    if field.help_text:
        described.append(f'{field_id}-help')
    if field.errors:
        described.append(f'{field_id}-error')
    attrs = {}
    if field.errors:
        attrs['aria-invalid'] = 'true'
    if described:
        attrs['aria-describedby'] = ' '.join(described)
    return field.as_widget(attrs=attrs)
