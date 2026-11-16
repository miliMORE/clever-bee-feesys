from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.utils.http import url_has_allowed_host_and_scheme

from core.decorators import user_role


def _director_admin_target(request):
    """A same-site /admin/ path the director asked to open, if any."""
    raw = request.POST.get('next') or request.GET.get('next') or ''
    if not raw.startswith('/admin'):
        return None
    if not url_has_allowed_host_and_scheme(
        raw,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return None
    return raw


@login_required
def post_login_redirect(request):
    """Send people by role. is_staff is not the gate.

    Deputies land on the deputy console. A director lands there too,
    unless they were already going to /admin/.
    """
    role = user_role(request.user)
    if role == 'DIRECTOR':
        admin_target = _director_admin_target(request)
        if admin_target:
            return redirect(admin_target)
        return redirect('/deputy/')
    if role == 'DEPUTY':
        return redirect('/deputy/')
    return redirect('/')
