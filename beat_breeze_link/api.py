"""The address Beat Breeze reports to, and the pages where people see and link its accounts.

Beat Breeze's key opens ``SyncView`` and nothing else, and no CRM login opens ``SyncView``. Every
signed-in member of the team reads the rest; only a person on the website links an account or creates a
client, never an agent.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from django.conf import settings
from django.core.exceptions import ValidationError as ModelError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed
from rest_framework.pagination import PageNumberPagination
from rest_framework.parsers import JSONParser
from rest_framework.permissions import BasePermission, IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from beat_breeze_link import cases, compare, conf, payload, sync
from beat_breeze_link.models import (
    SELF_SIGNUP_ORIGINS, BeatBreezeAccount, BeatBreezeEvent, BeatBreezeLink, BeatBreezeSyncState)
from case_routing.policy import acts_as_agent
from crm_app.data_quality import company_name_keys, product_of
from crm_app.models import AuditLog, Company, Contact, Contract
from crm_app.permissions import PersonSignedInToWebsite

logger = logging.getLogger(__name__)
TOKEN_RE = re.compile(r'[A-Za-z0-9_-]{43,128}\Z')
DIGEST_RE = re.compile(r'[0-9a-f]{64}\Z')
SUGGESTIONS = 3

# ------------------------------------------------------------------ Beat Breeze's own key


@dataclass(frozen=True)
class BeatBreezePrincipal:
    """Beat Breeze itself. Not a CRM user and without any CRM permission."""
    username: str = 'beat-breeze'
    is_authenticated: bool = True
    is_active: bool = True
    is_staff: bool = False
    is_superuser: bool = False
    pk: str = 'beat-breeze'


def _key_is_open() -> bool:
    expiry = settings.BEAT_BREEZE_TOKEN_EXPIRES_AT
    if expiry == 'never':  # an explicit choice; a missing expiry never opens anything
        return True
    try:
        expires = datetime.fromisoformat(expiry)
    except (TypeError, ValueError):
        return False
    return expires.tzinfo is not None and expires > datetime.now(UTC)


class BeatBreezeAuthentication(BaseAuthentication):
    def authenticate(self, request):
        scheme, _, token = request.headers.get('Authorization', '').partition(' ')
        digest = settings.BEAT_BREEZE_TOKEN_SHA256
        if not (conf.enabled() and scheme == 'Bearer' and TOKEN_RE.fullmatch(token)
                and isinstance(digest, str) and DIGEST_RE.fullmatch(digest)
                and hmac.compare_digest(digest, hashlib.sha256(token.encode('ascii')).hexdigest())
                and _key_is_open()):
            raise AuthenticationFailed('This address is for Beat Breeze and needs its key')
        return BeatBreezePrincipal(), None

    def authenticate_header(self, request):
        return 'Bearer'


class IsBeatBreeze(BasePermission):
    def has_permission(self, request, view):
        return isinstance(request.user, BeatBreezePrincipal)


class SyncView(APIView):
    authentication_classes = (BeatBreezeAuthentication,)
    permission_classes = (IsBeatBreeze,)
    parser_classes = (JSONParser,)
    renderer_classes = (JSONRenderer,)
    http_method_names = ('post',)

    def post(self, request):
        try:
            size = int(request.META.get('CONTENT_LENGTH') or 0)
        except ValueError:
            size = 0
        if not 0 < size <= conf.MAX_BYTES:
            return Response({'code': 'too_large', 'detail': f'Send 1 to {conf.MAX_BYTES} bytes'}, status=413)
        try:
            run, rows = payload.read(request.data)
        except payload.PayloadError as error:
            return Response({'code': 'invalid', 'detail': str(error)}, status=400)
        try:
            accounts, complete = sync.receive(run, rows)
        except sync.OutOfOrder:
            return Response({'code': 'out_of_order', 'detail': 'Start a new run with part 1'}, status=409)
        if complete:
            _update_cases()
        response = Response({'schema': conf.SCHEMA, 'complete': complete, 'page_url': cases.page_link(),
                             'accounts': accounts})
        response['Cache-Control'] = 'no-store, private'
        return response


def _update_cases():
    try:
        cases.update()
    except Exception:  # the report is stored; the next run tries the cases again
        logger.exception('beat_breeze_link: the cases could not be updated')


# ------------------------------------------------------------------ pages for the team


class APersonDecides(PersonSignedInToWebsite):
    message = 'A person signed in to the website links accounts to clients.'

    def has_permission(self, request, view):
        return super().has_permission(request, view) and not acts_as_agent(request)


class TeamView(APIView):
    permission_classes = (IsAuthenticated,)

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not conf.enabled():
            raise Http404


class DecisionView(TeamView):
    permission_classes = (IsAuthenticated, APersonDecides)


class Pages(PageNumberPagination):
    page_size = 25
    page_size_query_param = 'page_size'
    max_page_size = 100


def _present():
    return BeatBreezeAccount.objects.filter(gone_at=None)


def _with_differences():
    """(account, side, differences), the most urgent first."""
    rows = list(_present().filter(links__isnull=False).distinct())
    sides = compare.crm_sides(rows)
    found = [(row, sides[row.pk], diffs) for row in rows if (diffs := compare.differences(row, sides[row.pk]))]
    return sorted(found, key=lambda item: (compare.LEVELS.index(item[2][0].level), item[0].ends_on is None,
                                           item[0].ends_on, item[0].name))


def _only_in_crm():
    """Clients with an active Beat Breeze contract that no Beat Breeze account is linked to."""
    rows = {}
    linked = BeatBreezeLink.objects.filter(account__gone_at=None).values('company')
    for row in (Contract.objects.filter(status='Active').exclude(company__in=linked)
                .select_related('company').order_by('company__name', 'end_date')):
        if product_of(row.service_type, row.company.contracted_product) == 'Beat Breeze':
            rows[row.company_id] = {'id': str(row.company_id), 'name': row.company.name,
                                    'contract_number': row.contract_number,
                                    'ends_on': row.end_date and row.end_date.isoformat()}
    return list(rows.values())


class StatusView(APIView):
    """Whether the link is on; the menu asks this. Answers also while it is off."""
    permission_classes = (IsAuthenticated,)

    def get(self, request):
        if not conf.enabled():
            return Response({'enabled': False})
        state = BeatBreezeSyncState.objects.filter(pk=BeatBreezeSyncState.ROW).first()
        completed = state.completed_at if state else None
        unlinked = _present().filter(links__isnull=True)
        return Response({
            'enabled': True, 'completed_at': completed,
            'stale': completed is None or timezone.now() - completed > timedelta(hours=conf.STALE_AFTER_HOURS),
            'can_decide': APersonDecides().has_permission(request, self),
            'counts': {
                'signups': unlinked.filter(origin__in=SELF_SIGNUP_ORIGINS).count(),
                'unlinked': unlinked.count(), 'differences': len(_with_differences()),
                'linked': _present().filter(links__isnull=False).distinct().count(),
                'only_in_crm': len(_only_in_crm())},
        })


def _suggestions(accounts) -> dict:
    """Clients with the same name or a contact with the owner's address. Only offered, never linked by itself."""
    if not accounts:
        return {}
    by_key = {}
    for pk, name in Company.objects.order_by('name').values_list('pk', 'name'):
        for key in company_name_keys(name):
            by_key.setdefault(key, {})[pk] = name
    emails = {row.owner_email.lower() for row in accounts if row.owner_email}
    wanted = Q(pk__in=[])
    for email in emails:
        wanted |= Q(email__iexact=email)
    by_email = {}
    for email, pk, name in Contact.objects.filter(wanted).values_list('email', 'company_id', 'company__name'):
        by_email.setdefault(email.lower(), {})[pk] = name
    found = {}
    for row in accounts:
        named = {}
        for key in company_name_keys(row.name):
            named.update(by_key.get(key, {}))
        mailed = by_email.get(row.owner_email.lower(), {})
        found[row.pk] = [
            {'id': str(pk), 'name': name,
             'why': ' and '.join(word for word, hit in (('same name', pk in named), ('same email', pk in mailed)) if hit)}
            for pk, name in {**named, **mailed}.items()][:SUGGESTIONS]
    return found


def _account(row, side, suggestions=()):
    return {
        'id': str(row.pk), 'name': row.name, 'origin': row.origin, 'origin_label': row.get_origin_display(),
        'is_self_signup': row.is_self_signup, 'country': row.country, 'owner_name': row.owner_name,
        'owner_email': row.owner_email, 'signed_up_at': row.signed_up_at, 'state': row.state, 'plan': row.plan,
        'ends_on': row.ends_on, 'music_stops_on': row.music_stops_on, 'zones_allowed': row.zones_allowed,
        'zones_set_up': len(row.zones), 'crm': compare.answer(row, side), 'suggestions': list(suggestions),
    }


class AccountsView(TeamView):
    def get(self, request):
        view = request.query_params.get('view', 'unlinked')
        search = request.query_params.get('search', '').strip().lower()
        pages = Pages()
        if view == 'differences':
            found = [row for row in _with_differences() if search in row[0].name.lower()]
            page = pages.paginate_queryset(found, request)
            return pages.get_paginated_response([_account(row, side) for row, side, _ in page])
        rows = _present()
        if view in ('unlinked', 'signups'):
            rows = rows.filter(links__isnull=True)
        elif view == 'linked':
            rows = rows.filter(links__isnull=False).distinct()
        if view == 'signups':
            rows = rows.filter(origin__in=SELF_SIGNUP_ORIGINS)
        if search:
            rows = rows.filter(Q(name__icontains=search) | Q(owner_email__icontains=search))
        page = pages.paginate_queryset(rows, request)
        sides = compare.crm_sides(page)
        offered = _suggestions([row for row in page if row.pk not in sides])
        return pages.get_paginated_response([_account(row, sides.get(row.pk), offered.get(row.pk, ())) for row in page])


class ChangesView(TeamView):
    def get(self, request):
        pages = Pages()
        rows = BeatBreezeEvent.objects.select_related('account').prefetch_related('account__companies')
        return pages.get_paginated_response([{
            'id': str(row.pk), 'kind': row.kind, 'kind_label': row.get_kind_display(), 'summary': row.summary,
            'occurred_at': row.occurred_at, 'account': {'id': str(row.account_id), 'name': row.account.name},
            'companies': [{'id': str(company.pk), 'name': company.name} for company in row.account.companies.all()],
        } for row in pages.paginate_queryset(rows, request)])


class OnlyInCrmView(TeamView):
    def get(self, request):
        pages = Pages()
        return pages.get_paginated_response(pages.paginate_queryset(_only_in_crm(), request))


def _audit(request, company, account, before, after):
    AuditLog.objects.create(
        user=request.user, action='UPDATE', model_name='Company', record_id=str(company.pk),
        changes={'beat_breeze_account': {'old': before, 'new': after}},
        additional_data={'via': 'beat_breeze_link', 'account_id': str(account.pk)})


def _link(request, account, company):
    _, new = BeatBreezeLink.objects.get_or_create(
        account=account, company=company, defaults={'linked_by': request.user})
    if new:
        _audit(request, company, account, None, account.name)


def _answer(account, status=200):
    sides = compare.crm_sides([account])
    return Response(_account(account, sides.get(account.pk)), status=status)


def _company_id(request):
    from uuid import UUID
    try:
        return UUID(str(request.data.get('company')))
    except (ValueError, AttributeError):
        return None


class LinkView(DecisionView):
    def post(self, request, pk):
        account = get_object_or_404(BeatBreezeAccount, pk=pk)
        company = Company.objects.filter(pk=_company_id(request)).first()
        if company is None:
            return Response({'detail': 'Choose a client.'}, status=400)
        with transaction.atomic():
            _link(request, account, company)
        _update_cases()
        return _answer(account)

    def delete(self, request, pk):
        account = get_object_or_404(BeatBreezeAccount, pk=pk)
        with transaction.atomic():
            link = BeatBreezeLink.objects.select_related('company').filter(
                account=account, company=_company_id(request)).first()
            if link:
                link.delete()
                _audit(request, link.company, account, account.name, None)
        _update_cases()
        return _answer(account)


class CreateClientView(DecisionView):
    """A new client from an account. It and its contact get no automatic emails until somebody switches them on."""

    def post(self, request, pk):
        account = get_object_or_404(BeatBreezeAccount, pk=pk)
        name = payload.line(str(request.data.get('name') or account.name), 255)
        taken = Company.objects.filter(name__iexact=name).first()
        if taken:
            return Response({'detail': f'There is already a client called {taken.name}. Link the account to it, or '
                                       'choose another name.'}, status=409)
        try:
            with transaction.atomic():
                # Two people may press the button at the same moment; the second one finds the link.
                account = BeatBreezeAccount.objects.select_for_update().get(pk=pk)
                if account.links.exists():
                    return Response({'detail': 'This account is already linked to a client.'}, status=409)
                company = Company.objects.create(
                    name=name, country=account.country, contracted_product='beatbreeze', seasonal_emails_enabled=False)
                AuditLog.objects.create(user=request.user, action='CREATE', model_name='Company',
                                        record_id=str(company.pk), additional_data={'via': 'beat_breeze_link'})
                self._contact(company, account)
                _link(request, account, company)
        except IntegrityError:
            return Response({'detail': 'There is already a client with this name.'}, status=409)
        _update_cases()
        return _answer(account, status=201)

    @staticmethod
    def _contact(company, account):
        try:
            validate_email(account.owner_email)
        except ModelError:
            return
        Contact.objects.create(
            company=company, name=account.owner_name or account.owner_email[:100], email=account.owner_email,
            contact_type='Primary', is_primary=True, receives_seasonal_emails=False, receives_quarterly_emails=False,
            receives_renewal_emails=False, receives_payment_emails=False)
