"""Read-only CRM pages for the music designers' assistants (Leia and Aria).

Each assistant has its own key. A key is not a CRM user: it opens the GET views
in this module and nothing else, and no other login opens them. Only the SHA-256
digest of a key is configured here, one pair of settings per assistant, so each
key can be switched off alone.

The views return the fields listed in COLLECTIONS and nothing else. Prices,
contracts, invoices, tax details and free-text notes are left out on purpose.
A zone's status does tell that its contract was cancelled or has expired.
Adding a field here gives it to both assistants, so review it as an access change.

Setup and switching off: .claude/rules/music-assistant-read.md
"""

from __future__ import annotations

import hashlib
import hmac
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed, ValidationError
from rest_framework.permissions import BasePermission
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from crm_app.models import Company, Contact, Zone

ASSISTANTS = ("leia", "aria")
SCHEMA = "bmasia.crm.music-assistant.v1"
BASE_PATH = "/api/v1/music-assistant/"
MAX_ROWS = 100
MAX_TEXT = 100
MAX_WORDS = 8
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{43,128}\Z")
DIGEST_RE = re.compile(r"[0-9a-f]{64}\Z")


@dataclass(frozen=True)
class Collection:
    model: type
    fields: dict  # name in the answer -> column
    search: tuple  # columns the ``search`` parameter looks in; all of them are in ``fields``
    exact: dict  # further query parameter -> column


COLLECTIONS = {
    "companies": Collection(
        model=Company,
        fields={
            "id": "id",
            "name": "name",
            "legal_entity_name": "legal_entity_name",
            "industry": "industry",
            "is_active": "is_active",
            "parent_company_id": "parent_company_id",
            "parent_company_name": "parent_company__name",
            "address_line1": "address_line1",
            "address_line2": "address_line2",
            "city": "city",
            "state": "state",
            "postal_code": "postal_code",
            "country": "country",
            "phone": "phone",
            "email": "email",
            "website": "website",
            "soundtrack_account_id": "soundtrack_account_id",
            "updated_at": "updated_at",
        },
        search=("name", "legal_entity_name", "email", "city", "country"),
        exact={"soundtrack_account_id": "soundtrack_account_id"},
    ),
    "contacts": Collection(
        model=Contact,
        fields={
            "id": "id",
            "company_id": "company_id",
            "company_name": "company__name",
            "name": "name",
            "title": "title",
            "email": "email",
            "phone": "phone",
            "contact_type": "contact_type",
            "is_primary": "is_primary",
            "is_active": "is_active",
            "unsubscribed": "unsubscribed",
            "preferred_language": "preferred_language",
            "updated_at": "updated_at",
        },
        search=("name", "email", "phone", "title", "company__name"),
        exact={"company_id": "company_id"},
    ),
    "zones": Collection(
        model=Zone,
        fields={
            "id": "id",
            "company_id": "company_id",
            "company_name": "company__name",
            "name": "name",
            "platform": "platform",
            "status": "status",
            "soundtrack_zone_id": "soundtrack_zone_id",
            "soundtrack_account_id": "company__soundtrack_account_id",
            "updated_at": "updated_at",
        },
        search=("name", "soundtrack_zone_id", "company__name"),
        exact={"company_id": "company_id", "soundtrack_zone_id": "soundtrack_zone_id"},
    ),
}


def _is_key_of(name, observed):
    digest = getattr(settings, f"MUSIC_ASSISTANT_{name.upper()}_TOKEN_SHA256", "")
    return isinstance(digest, str) and bool(DIGEST_RE.fullmatch(digest)) and hmac.compare_digest(digest, observed)


def _open_until(name):
    """The expiry of one assistant's key, or None while it is blank, malformed or past."""
    expiry = getattr(settings, f"MUSIC_ASSISTANT_{name.upper()}_TOKEN_EXPIRES_AT", "")
    if expiry == "never":  # an explicit choice; a missing expiry never opens anything
        return expiry
    try:
        expires = datetime.fromisoformat(expiry)
    except (TypeError, ValueError):
        return None
    if expires.tzinfo is None or expires <= datetime.now(UTC):
        return None
    return expires.isoformat()


@dataclass(frozen=True)
class MusicAssistantPrincipal:
    """The caller behind a valid key. Not a CRM user and without any CRM permission."""

    username: str
    expires_at: str
    is_authenticated: bool = True
    is_active: bool = True
    is_staff: bool = False
    is_superuser: bool = False

    @property
    def pk(self):
        return f"music-assistant-{self.username}"


class MusicAssistantAuthentication(BaseAuthentication):
    def authenticate(self, request):
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme != "Bearer" or not TOKEN_RE.fullmatch(token):
            raise AuthenticationFailed("A music assistant key is required")
        observed = hashlib.sha256(token.encode("ascii")).hexdigest()
        matches = [name for name in ASSISTANTS if _is_key_of(name, observed)]
        # Two assistants with the same key are a setup mistake: it opens for neither, expired or not.
        expiry = _open_until(matches[0]) if len(matches) == 1 else None
        if expiry is None:
            raise AuthenticationFailed("This music assistant key is not valid")
        return MusicAssistantPrincipal(matches[0], expiry), None

    def authenticate_header(self, request):
        return "Bearer"


class IsMusicAssistantReading(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.user, MusicAssistantPrincipal) and request.method == "GET"


class MusicAssistantView(APIView):
    authentication_classes = (MusicAssistantAuthentication,)
    permission_classes = (IsMusicAssistantReading,)
    renderer_classes = (JSONRenderer,)
    http_method_names = ("get",)

    def finalize_response(self, request, response, *args, **kwargs):
        response = super().finalize_response(request, response, *args, **kwargs)
        response["Cache-Control"] = "no-store, private"
        response["X-Content-Type-Options"] = "nosniff"
        return response


class MusicAssistantCapabilitiesView(MusicAssistantView):
    """What this key can read. Also the check that a new key works."""

    def get(self, request):
        if request.query_params:
            raise ValidationError("This page takes no parameters")
        return Response(
            {
                "schema": SCHEMA,
                "subject": request.user.username,
                "expires_at": request.user.expires_at,
                "allowed_methods": ["GET"],
                "maximum_page_size": MAX_ROWS,
                "collections": {
                    name: {
                        "path": f"{BASE_PATH}{name}/",
                        "fields": list(collection.fields),
                        "parameters": sorted(_parameters(collection)),
                    }
                    for name, collection in COLLECTIONS.items()
                },
            }
        )


def _parameters(collection):
    return {"id", "search", "limit", "after", *collection.exact}


def _uuid(value, name):
    try:
        return UUID(value)
    except ValueError:
        raise ValidationError(f"{name} must be a record id") from None


def _is_usable(value):
    """Short text that the database can take: no NUL and nothing that isn't valid Unicode."""
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return bool(value.strip()) and len(value) <= MAX_TEXT and "\x00" not in value


def _limit(value):
    if not re.fullmatch(r"[1-9][0-9]{0,2}", value) or int(value) > MAX_ROWS:
        raise ValidationError(f"limit must be a number from 1 to {MAX_ROWS}")
    return int(value)


class MusicAssistantCollectionView(MusicAssistantView):
    """One page of a collection, in id order. ``next_after`` leads to the following page."""

    def get(self, request, collection):
        spec = COLLECTIONS[collection]
        query = request.query_params
        unknown = sorted(set(query) - _parameters(spec))
        if unknown:
            raise ValidationError("Unknown parameter. Available: " + ", ".join(sorted(_parameters(spec))))
        if any(len(query.getlist(key)) != 1 for key in query):
            raise ValidationError("Each parameter can be given once")
        if not all(_is_usable(value) for value in query.values()):
            raise ValidationError(f"Each parameter needs a text of at most {MAX_TEXT} characters")

        limit = _limit(query.get("limit", str(MAX_ROWS)))
        rows = spec.model.objects.order_by("pk")
        if "id" in query:
            rows = rows.filter(pk=_uuid(query["id"], "id"))
        if "after" in query:
            rows = rows.filter(pk__gt=_uuid(query["after"], "after"))
        for name, column in spec.exact.items():
            if name in query:
                rows = rows.filter(**{column: _uuid(query[name], name) if name == "company_id" else query[name]})
        words = query.get("search", "").split()
        if len(words) > MAX_WORDS:
            raise ValidationError(f"search takes at most {MAX_WORDS} words")
        for word in words:  # every word has to appear in one of the searched columns
            match = Q()
            for column in spec.search:
                match |= Q(**{f"{column}__icontains": word})
            rows = rows.filter(match)

        page = list(rows.values_list(*spec.fields.values())[: limit + 1])
        records = [dict(zip(spec.fields, row, strict=True)) for row in page[:limit]]
        complete = len(page) <= limit
        return Response(
            {
                "schema": SCHEMA,
                "subject": request.user.username,
                "collection": collection,
                "observed_at": timezone.now(),
                "records": records,
                "complete": complete,
                "next_after": None if complete else records[-1]["id"],
            }
        )
