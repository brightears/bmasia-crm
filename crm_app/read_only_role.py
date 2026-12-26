"""What an account with the Owner role may open: a short list, and nothing else.

An owner of the company sees totals only: sums, win rate and trends of the sales overview, no
single deals, names, notes or activities. ``OWNER_MAY`` names every route the role may use and
how. Everything else is refused, for reading too, so a new endpoint is closed to the role until
somebody lists it. ``crm_app/tests/test_owner_role.py`` walks every route the server has.

The rule sits where a request is signed in, not in each view: in the authentication classes the
API and the MCP endpoint use, and in ``ReadOnlyOwnerMiddleware`` for a browser session (the Django
admin site and plain pages do not use those classes). API tokens are not accepted for the role
at all, and none are handed out (``login_throttle.ThrottledObtainAuthToken``).

What the totals contain is decided in ``services/sales_overview.py`` (``build_owner_totals``).
``User.save`` takes staff and superuser rights away when a role becomes Owner.

No other role is affected.
"""
from django.conf import settings
from django.http import HttpResponseForbidden
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.exceptions import PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication

from crm_app.permissions import OWNER_ROLE

# Route name: methods. Signing in and out, own profile, own password, and the totals.
OWNER_MAY = {
    'auth_login': ('POST',),
    'auth_refresh': ('POST',),
    'auth_logout': ('POST',),
    'jwt_token_obtain_pair': ('POST',),
    'jwt_token_refresh': ('POST',),
    'jwt_token_verify': ('POST',),
    'user-me': ('GET', 'PATCH'),
    'user-change-password': ('POST',),
    'user-upload-avatar': ('POST',),
    'sales-overview': ('GET',),
}
# The sign-in and sign-out pages of a browser session. They show no records.
SIGN_IN_PAGES = ('admin:login', 'admin:logout', 'rest_framework:login', 'rest_framework:logout')
REFUSAL = 'This account can open the sales totals and its own profile, and nothing else.'


def is_owner(user):
    return getattr(user, 'role', None) == OWNER_ROLE


def owner_may(request):
    match = getattr(request, 'resolver_match', None)
    return request.method in OWNER_MAY.get(getattr(match, 'view_name', None), ())


class ReadOnlyOwnerMixin:
    def authenticate(self, request):
        result = super().authenticate(request)
        if result is not None and is_owner(result[0]) and not self.lets_owner_in(request):
            raise PermissionDenied(REFUSAL)
        return result

    def lets_owner_in(self, request):
        return owner_may(request)


class CrmJWTAuthentication(ReadOnlyOwnerMixin, JWTAuthentication):
    pass


class CrmSessionAuthentication(ReadOnlyOwnerMixin, SessionAuthentication):
    pass


class CrmTokenAuthentication(ReadOnlyOwnerMixin, TokenAuthentication):
    def lets_owner_in(self, request):
        return False


class ReadOnlyOwnerMiddleware:
    """The same list for a browser session, on every page of the server."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if settings.SESSION_COOKIE_NAME not in request.COOKIES:
            return None  # no browser session: the authentication classes decide
        if (is_owner(request.user) and not owner_may(request)
                and request.resolver_match.view_name not in SIGN_IN_PAGES):
            return HttpResponseForbidden(REFUSAL)
        return None
