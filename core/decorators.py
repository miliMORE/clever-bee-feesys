from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import ObjectDoesNotExist, PermissionDenied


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


def role_required(*roles):
    """Allow only these UserProfile roles.

    Anonymous users go to the login page. A signed-in user with no
    profile, an empty role, or a different role gets 403.
    """
    allowed = set(roles)

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            if user_role(request.user) not in allowed:
                raise PermissionDenied
            return view_func(request, *args, **kwargs)
        return _wrapped

    return decorator
