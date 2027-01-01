"""Client requests that the client-care agent hands to the CRM as cases.

``/api/v1/cara/cases/``, for the dedicated Cara bearer only and only while
``cara_api.care_cases_enabled()``:

* POST opens a case with the topic ``client_request``, or adds the request to the
  open case its email thread already has.
* GET says how the cases stand to which the agent added something. Never a text.

Who holds the case is decided by the routing rule for the topic. Everything is
recorded under the account named in ``settings.CARA_CASE_USERNAME``. Audit rows
never contain the quote, the summary or an address.
"""

from __future__ import annotations

import hashlib
import logging
import re

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import OperationalError, transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from agent_inbox.message_ids import canonical_message_id, gmail_ref_problem
from agent_inbox.redaction import is_redacted_source, lock_source
from case_routing.models import CaseEvidence, RoutedCase
from case_routing.policy import CLIENT_REQUEST, TOPICS, is_agent_account
from case_routing.purge import second_ref
from case_routing.serializers import person_name
from case_routing.services import (
    CaseError,
    CaseSource,
    get_case,
    is_open,
    lock_company,
    open_or_update_case,
    source_hash,
)
from crm_app.cara_api import CaraPrincipal, care_cases_enabled
from crm_app.cara_care_writes import (
    BadRequest,
    CaraWriteView,
    _audit,
    _company_and_contact,
    _idempotency_key,
    _mailbox,
    _past_datetime,
    _payload_sha256,
    _required_str,
    _token_field,
)
from mail_capture.models import MailMessage
from mail_to_crm.handover import mail_link, matters_of_thread, thread_matter

logger = logging.getLogger(__name__)

DISABLED_DETAIL = "Cara cases are disabled"
QUOTE_MAX = 500
SUMMARY_MAX = 2000
MESSAGE_ID_HEADER_MAX = 4096
CASES_MAX = 50
CASE_RE = re.compile(r"T-[0-9-]{1,48}\Z")

# Category -> the subject, which every CRM account can read, so never the client's words.
SUBJECTS = {
    "technical": "Client request: technical problem",
    "music_design": "Client request: music design",
    "renewal": "Client request: contract or renewal",
    "billing": "Client request: invoice or payment",
    "complaint": "Client request: complaint",
    "unclear": "Client request: not clear what it is about",
    "other": "Client request: something else",
}
REQUIRED_KEYS = frozenset(
    {
        "idempotency_key",
        "company_id",
        "mailbox",
        "gmail_thread_id",
        "gmail_message_id",
        "rfc_message_id",
        "received_at",
        "category",
        "quote",
        "summary",
    }
)
CASE_KEYS = REQUIRED_KEYS | {"contact_id"}

# CaseError code -> HTTP status; any other code is a request that cannot be stored as it is.
ERROR_STATUS = {
    "no_owner": status.HTTP_503_SERVICE_UNAVAILABLE,
    "busy": status.HTTP_503_SERVICE_UNAVAILABLE,
    "account_not_ready": status.HTTP_503_SERVICE_UNAVAILABLE,
    "idempotency_conflict": status.HTTP_409_CONFLICT,
    "source_redacted": status.HTTP_409_CONFLICT,
}


class IsEnabledCaraCaseWriter(BasePermission):
    def has_permission(self, request, view):
        if not isinstance(request.user, CaraPrincipal):
            return False
        if not care_cases_enabled():
            raise PermissionDenied(DISABLED_DETAIL)
        return True


def _actor():
    """The agent account the cases are recorded under. Not the mail reader's: GET goes by who recorded."""
    name, reader = (
        str(getattr(settings, key, "") or "").strip()
        for key in ("CARA_CASE_USERNAME", "MAIL_TO_CRM_USERNAME")
    )
    user = get_user_model().objects.filter(username__iexact=name).first() if name else None
    if (
        user is None
        or not user.is_active
        or not is_agent_account(user)
        or name.casefold() == reader.casefold()
    ):
        raise CaseError(
            "account_not_ready",
            "CARA_CASE_USERNAME does not name an active agent account of its own on this server.",
        )
    return user


def _text_field(body, key, limit):
    value = _required_str(body, key)
    if not value.strip():
        raise BadRequest(f"{key} is required")
    if len(value) > limit:
        raise BadRequest(f"{key} must be at most {limit} characters")
    return value


def _validated(body):
    company_id, contact_id = _company_and_contact(body)
    for key in ("gmail_thread_id", "gmail_message_id"):
        _required_str(body, key)
    _token_field(body, "gmail_message_id", 255)
    ref = canonical_message_id(_text_field(body, "rfc_message_id", MESSAGE_ID_HEADER_MAX))
    problem = gmail_ref_problem(ref)
    if problem:
        raise BadRequest(f"rfc_message_id {problem}")
    category = body["category"]
    if not isinstance(category, str) or category not in SUBJECTS:
        raise BadRequest("category must be one of: " + ", ".join(sorted(SUBJECTS)))
    return {
        "company_id": company_id,
        "contact_id": contact_id,
        "mailbox": _mailbox(body),
        "thread_id": _token_field(body, "gmail_thread_id", 64),
        "ref": ref,
        "received_at": _past_datetime(body, "received_at"),
        "category": category,
        "quote": _text_field(body, "quote", QUOTE_MAX),
        "summary": _text_field(body, "summary", SUMMARY_MAX),
    }


def _state(case):
    ticket = case.ticket
    return {
        "case": ticket.ticket_number,
        "status": ticket.status,
        "open": is_open(case),
        "holder": person_name(case.agent or case.person),
    }


def _answer(outcome, case):
    case = get_case(case.pk)
    created = outcome in ("opened", "updated")
    return Response(
        {"outcome": outcome, "ticket_id": str(case.ticket_id), **_state(case)},
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


def _known(case):
    return _answer("replayed" if is_open(case) else "already_resolved", case)


def _evidence():
    return CaseEvidence.objects.select_related("case__ticket")


def _stored_before(key_prefix, digest):
    """The answer for a key that was used before, or None."""
    row = _evidence().filter(idempotency_key__startswith=key_prefix).first()
    if row is None:
        return None
    if row.idempotency_key != key_prefix + digest:
        raise CaseError(
            "idempotency_conflict", "idempotency_key reused with a different payload"
        )
    return _known(row.case)


def _record(request, actor, values, idempotency_key):
    """Store the request. Runs while no other finding for the company can be stored."""
    ref, company_id = values["ref"], values["company_id"]
    names = [ref, *(second_ref(ref, topic) for topic in sorted(TOPICS))]
    rows = list(
        _evidence().filter(source_key__in=[source_hash(company_id, "gmail", name) for name in names])
    )
    for row in rows:
        if row.recorded_by_username == actor.username and row.topic == CLIENT_REQUEST:
            return _known(row.case)
    matters = matters_of_thread(company_id, values["mailbox"], values["thread_id"], ref)
    # Somebody else, for example the mail reader, recorded this very email, perhaps on several cases.
    if rows:
        case = next((row.case for row in rows if is_open(row.case)), None)
        if case is None:
            return _known(rows[0].case)
        ref = second_ref(ref, CLIENT_REQUEST)
        matters.insert(0, case.matter_key)

    day = timezone.localtime(values["received_at"])
    subject = SUBJECTS[values["category"]]
    result = open_or_update_case(
        actor=actor,
        company=company_id,
        contact=values["contact_id"],
        topic=CLIENT_REQUEST,
        subject=subject,
        summary=f"{subject}. Found by the client-care agent in an email of {day.day} {day:%b %Y}. "
        f"Check the email before you act on it.\n\n{values['summary']}",
        source=CaseSource(
            "gmail", ref, mail_link(values["ref"]), values["quote"], values["received_at"]
        ),
        matter_key=thread_matter(values["mailbox"], values["thread_id"]),
        also_known_as=matters,
        idempotency_key=idempotency_key,
        priority="high" if values["category"] == "complaint" else "medium",
        different_topic="same_matter",
    )
    if result.case is None:  # switched off since the request came in
        raise PermissionDenied(DISABLED_DETAIL)
    if result.outcome in ("opened", "updated"):
        _audit(
            request,
            "CREATE",
            "CaseEvidence",
            result.case.ticket_id,
            {"case": result.case.ticket.ticket_number, "outcome": result.outcome, "category": values["category"]},
        )
    return _answer(result.outcome, result.case)


class CaraCasesView(CaraWriteView):
    http_method_names = ("get", "post")
    permission_classes = (IsEnabledCaraCaseWriter,)

    def handle_exception(self, exc):
        if isinstance(exc, OperationalError):  # a deadlock, for example; the transaction is undone
            # The class and the database's code only: its message can quote a row.
            code = getattr(exc.__cause__, "pgcode", None) or "-"
            logger.error("cara cases: %s (%s) answered as busy", type(exc).__name__, code)
            exc = CaseError("busy", "The CRM is busy. Nothing was stored; try again.")
        if isinstance(exc, CaseError):
            return Response(
                {"detail": exc.detail, "code": exc.code},
                status=ERROR_STATUS.get(exc.code, status.HTTP_400_BAD_REQUEST),
            )
        return super().handle_exception(exc)

    def post(self, request):
        body = self.strict_body(request, CASE_KEYS, required=REQUIRED_KEYS)
        # Key and payload stand in the evidence as hashes, so a reused key is recognised.
        key = hashlib.sha256(_idempotency_key(body).encode()).hexdigest()
        prefix, digest = f"cara-case:{key}:", _payload_sha256(body)
        actor = _actor()
        replay = _stored_before(prefix, digest)
        if replay is not None:
            return replay
        values = _validated(body)
        with transaction.atomic():
            # The same order as the mail reader: message, source, company. A deletion of the message
            # waits until the request is stored and then blanks it, or is seen here.
            list(MailMessage.objects.select_for_update().filter(rfc_message_id=values["ref"]).values_list("pk"))
            lock_source(values["ref"])
            if is_redacted_source(values["ref"]):
                raise CaseError(
                    "source_redacted", "This email was deleted from the CRM and is not stored again."
                )
            lock_company(values["company_id"])
            return _stored_before(prefix, digest) or _record(request, actor, values, prefix + digest)

    def get(self, request):
        numbers = list(dict.fromkeys(request.query_params.getlist("case")))
        if set(request.query_params) != {"case"} or len(numbers) > CASES_MAX:
            raise BadRequest(f"Give 1 to {CASES_MAX} times case=<ticket number> and nothing else")
        if not all(CASE_RE.fullmatch(number) for number in numbers):
            raise BadRequest("case must be a ticket number")
        mine = CaseEvidence.objects.filter(recorded_by_username=_actor().username)
        found = {
            case.ticket.ticket_number: case
            for case in RoutedCase.objects.select_related("ticket", "agent", "person").filter(
                ticket__ticket_number__in=numbers, pk__in=mine.values("case")
            )
        }
        return Response(
            {
                "cases": [
                    {**_state(found[number]), "resolved_at": _resolved_at(found[number])}
                    for number in numbers
                    if number in found
                ],
                "missing": [number for number in numbers if number not in found],
            }
        )


def _resolved_at(case):
    moment = None if is_open(case) else case.ticket.resolved_at or case.ticket.closed_at
    return moment.isoformat() if moment else None
