"""Kenyan contact numbers for student registration.

Stored form is +2547XXXXXXXX or +2541XXXXXXXX.
mask_phone shows the local prefix and the last three digits only,
for example 07xx xxx 123.
"""

import re

_SEPARATORS = re.compile(r'[\s\-]+')
_LOCAL = re.compile(r'0([17]\d{8})')
_INTL = re.compile(r'\+254([17]\d{8})')
_BARE = re.compile(r'254([17]\d{8})')

_INVALID = 'Enter a Kenyan number starting with 07, 01, +2547 or +2541.'


class PhoneError(ValueError):
    """The number is not one of the accepted Kenyan shapes."""


def normalize_phone(value):
    """Return +2547XXXXXXXX or +2541XXXXXXXX.

    Accepts 07xxxxxxxx, 01xxxxxxxx, +2547/+2541, and 2547/2541.
    Spaces and dashes are ignored. The error text does not include the
    value that was entered.
    """
    if value is None:
        raise PhoneError(_INVALID)
    text = _SEPARATORS.sub('', str(value).strip())
    if not text:
        raise PhoneError(_INVALID)
    match = _LOCAL.fullmatch(text) or _INTL.fullmatch(text) or _BARE.fullmatch(text)
    if match is None:
        raise PhoneError(_INVALID)
    return '+254' + match.group(1)


def mask_phone(value):
    """Show 07xx xxx 123. The last three digits only.

    Anything that is not a stored or accepted number becomes an empty string,
    so a bad value is not shown back.
    """
    try:
        normalized = normalize_phone(value)
    except PhoneError:
        return ''
    local = '0' + normalized[4:]
    if len(local) != 10:
        return ''
    return f'{local[:2]}xx xxx {local[-3:]}'
