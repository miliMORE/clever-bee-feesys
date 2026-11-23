from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied

from core.models import AuditLog


def user_role(user):
    """Return the profile role, or None when there is no profile or no role.

    A missing profile raises if you touch user.profile. That must not
    become a 500 on a deputy page.
    """
    if not getattr(user, 'is_authenticated', False):
        return None
    try:
        profile = user.profile
    except ObjectDoesNotExist:
        return None
    if profile is None:
        return None
    return profile.role or None


def role_required(*roles, audit_denied=None):
    """Allow only these UserProfile roles.

    Anonymous users go to the login page. A signed-in user with no
    profile, an empty role, or a different role gets 403.

    audit_denied, when set, is the AuditLog entity written once for that
    403. Anonymous users are not logged: AuditLog.actor is required.
    """
    allowed = set(roles)

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if user_role(request.user) not in allowed:
                if audit_denied:
                    _record_access_denied(request, audit_denied)
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return _wrapped

    return decorator


def deputy_required(view_func):
    """Deputy and director only. One ACCESS_DENIED row on a signed-in refusal."""
    return role_required('DEPUTY', 'DIRECTOR', audit_denied='deputy')(view_func)


def _record_access_denied(request, entity):
    """Write the refusal. entity_id is the URL name, not the query string."""
    match = getattr(request, 'resolver_match', None)
    path_name = ''
    if match is not None and match.url_name:
        path_name = match.url_name
    if not path_name:
        path_name = request.path
    AuditLog.objects.create(
        actor=request.user,
        action='ACCESS_DENIED',
        entity=str(entity)[:64],
        entity_id=str(path_name)[:64],
        meta={
            'role': user_role(request.user),
            'path': request.path[:200],
        },
    )
