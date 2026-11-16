"""Display rules for birth certificate numbers and UPI.

Full values are for a director looking at one student. A deputy sees the
last three characters. Lists never include these values.
"""


def mask_identifier(value):
    """Leave the last 3 characters visible and hide the rest.

    A value of three characters or fewer is already the visible part.
    """
    if value is None:
        return ''
    text = str(value).strip()
    if len(text) <= 3:
        return text
    return ('*' * (len(text) - 3)) + text[-3:]


def identifier_for_role(value, role, *, on_list=False):
    """Return the identifier as this role may see it."""
    if on_list:
        return ''
    if role == 'DIRECTOR':
        return '' if value is None else str(value)
    return mask_identifier(value)
