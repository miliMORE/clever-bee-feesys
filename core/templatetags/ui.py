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
