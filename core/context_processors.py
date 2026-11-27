from django.urls import Resolver404, resolve, reverse

from core.decorators import user_role

ROLE_WORDS = {
    'DIRECTOR': 'Director',
    'HEAD': 'Head',
    'DEPUTY': 'Deputy',
    'CASHIER': 'Cashier',
}


def _nav_for_role(role):
    """Sidebar items from UserProfile.role only. is_staff is ignored."""
    if role == 'DEPUTY':
        return [
            ('Console', 'deputy:landing'),
            ('Register', 'deputy:register'),
            ('Class lists', 'deputy:class_lists'),
            ('Boarders', 'deputy:boarders'),
        ]
    if role == 'DIRECTOR':
        return [
            ('Home', 'home'),
            ('Deputy console', 'deputy:landing'),
            ('Register', 'deputy:register'),
            ('Class lists', 'deputy:class_lists'),
            ('Boarders', 'deputy:boarders'),
            ('Django admin', 'admin:index'),
        ]
    return [
        ('Home', 'home'),
    ]


def _current_url_name(request):
    match = getattr(request, 'resolver_match', None)
    if match is None:
        try:
            match = resolve(request.path_info)
        except Resolver404:
            return None
    if match.namespace:
        return f'{match.namespace}:{match.url_name}'
    return match.url_name


def nav_items(request):
    user = getattr(request, 'user', None)
    authenticated = bool(user and getattr(user, 'is_authenticated', False))
    role = user_role(user) if authenticated else None
    items = []
    if authenticated:
        current = _current_url_name(request)
        for label, url_name in _nav_for_role(role):
            items.append({
                'label': label,
                'url_name': url_name,
                'href': reverse(url_name),
                'current': current == url_name,
            })
    return {
        'nav_items': items,
        'nav_role': role,
        'nav_role_label': ROLE_WORDS.get(role, ''),
    }
