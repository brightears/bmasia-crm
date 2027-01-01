"""Client requests as cases: switches, auth, validation, repeats, state and audit. Synthetic data only."""
import hashlib
import json
import threading
from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import OperationalError, connection, connections
from django.test import override_settings
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from bmasia_crm import settings as project
from case_routing import services
from case_routing.models import CaseEvidence, CaseRoutingRule, RoutedCase
from case_routing.routing import setup_problems
from case_routing.services import CaseError, CaseSource, hand_over_case, open_or_update_case, resolve_case
from crm_app import cara_cases
from crm_app.models import AuditLog, Company, Contact, Ticket

TOKEN = "synthetic_cara_case_test_" + "x" * 32
CASES = "/api/v1/cara/cases/"
CAPABILITIES = "/api/v1/cara/capabilities/"
MAILBOX = "care@example.test"
REF = "request-1@mail.example.test"
QUOTE = "Could somebody change the lobby zebra playlist?"
SUMMARY = "The client would like another zebra playlist in the lobby."
ON = {
    "CARA_CUSTOMER_CARE_TOKEN_SHA256": hashlib.sha256(TOKEN.encode()).hexdigest(),
    "CARA_CUSTOMER_CARE_TOKEN_EXPIRES_AT": "never",
    "CARA_CARE_WRITES_ENABLED": True,
    "CARA_CASES_ENABLED": True,
    "CASE_ROUTING_ENABLED": True,
    "CARA_CASE_USERNAME": "care-agent",
    "AGENT_INBOX_AGENT_USERNAMES": ["care-agent", "intake-agent"],
}


@pytest.fixture(autouse=True)
def everything_on(db):
    with override_settings(**ON):
        yield


def user(username, **extra):
    return get_user_model().objects.create_user(
        username=username, email=f"{username}@example.test", password="x", role="Admin",
        first_name=username.title(), **extra)


@pytest.fixture
def accounts():
    made = {name: user(name) for name in ("care-agent", "intake-agent", "intake-person", "tech-person")}
    CaseRoutingRule.objects.create(
        name="Client requests", topic="client_request", agent=made["intake-agent"], person=made["intake-person"])
    CaseRoutingRule.objects.create(name="Technical", topic="technical", person=made["tech-person"])
    return made


@pytest.fixture
def company():
    return Company.objects.create(name="Example Hotel")


def client(authorization="Bearer " + TOKEN):
    made = APIClient()
    if authorization:
        made.credentials(HTTP_AUTHORIZATION=authorization)
    return made


def body(company, number=1, **overrides):
    data = {
        "idempotency_key": f"request:{number:04d}",
        "company_id": str(company.pk),
        "mailbox": MAILBOX,
        "gmail_thread_id": "thread0001",
        "gmail_message_id": f"message{number:04d}",
        "rfc_message_id": f"<request-{number}@mail.example.test>",
        "received_at": (timezone.now() - timedelta(hours=1)).isoformat(),
        "category": "music_design",
        "quote": QUOTE,
        "summary": SUMMARY,
        **overrides,
    }
    return {key: value for key, value in data.items() if value is not ...}


def post(payload, by=None, path=CASES):
    return (by or client()).post(path, payload, format="json")


def state(*numbers):
    return client().get(CASES, {"case": list(numbers)})


def nothing_stored():
    return not (Ticket.objects.exists() or CaseEvidence.objects.exists() or AuditLog.objects.filter(model_name="Ticket").exists())


# ------------------------------------------------------------------ switches


def test_the_project_has_it_switched_off():
    assert (project.CARA_CASES_ENABLED, project.CARA_CASE_USERNAME) == (False, "")


@pytest.mark.parametrize("off", [
    {"CARA_CASES_ENABLED": False}, {"CARA_CASES_ENABLED": "true"}, {"CARA_CASES_ENABLED": 1},
    {"CARA_CARE_WRITES_ENABLED": False}, {"CASE_ROUTING_ENABLED": False},
])
def test_any_switch_off_refuses_and_changes_nothing(accounts, company, off):
    with override_settings(**off):
        capabilities = client().get(CAPABILITIES)
        for answer in (post(body(company)), state("T-20270101-0001")):
            assert (answer.status_code, str(answer.data["detail"])) == (403, "Cara cases are disabled")
        with override_settings(CARA_CASES_ENABLED=False, CASE_ROUTING_ENABLED=False):
            assert client().get(CAPABILITIES).content == capabilities.content
    assert nothing_stored()


def test_capabilities_name_cases_only_while_on(accounts):
    on = client().get(CAPABILITIES).json()
    with override_settings(CARA_CASES_ENABLED=False):
        off = client().get(CAPABILITIES).json()
    assert list(off) == [
        "schema", "subject", "token_fingerprint_sha256", "expires_at", "permissions", "allowed_methods",
        "allowed_paths", "care_writes_enabled", "maximum_page_size", "projection_schema", "quarterly_owner",
        "quarterly_owner_scope"]
    assert on.pop("care_cases_enabled") is True
    assert on.pop("permissions") == [*off.pop("permissions"), "customer_care.case.write"]
    assert on.pop("allowed_paths") == [*off.pop("allowed_paths"), CASES]
    assert on == off


# ------------------------------------------------------------------ who may call


def test_only_the_cara_bearer_is_accepted(accounts, company):
    person = accounts["intake-person"]
    session = APIClient()
    session.force_login(person)
    callers = [
        client(None), client("Bearer " + "y" * 64), session,
        client("Token " + Token.objects.create(user=person).key),
        client("Bearer " + str(RefreshToken.for_user(person).access_token)),
    ]
    for caller in callers:
        assert post(body(company), by=caller).status_code == 401
        assert caller.get(CASES, {"case": "T-20270101-0001"}).status_code == 401
    assert client().put(CASES, {}, format="json").status_code == 405
    assert nothing_stored()


@pytest.mark.parametrize("name", ["", "nobody", "intake-person", "closed-agent"])
def test_without_an_active_agent_account_it_is_not_available(accounts, company, name):
    user("closed-agent", is_active=False)
    with override_settings(CARA_CASE_USERNAME=name, AGENT_INBOX_AGENT_USERNAMES=["care-agent", "closed-agent"]):
        for answer in (post(body(company)), state("T-20270101-0001")):
            assert (answer.status_code, answer.data["code"]) == (503, "account_not_ready")
    assert nothing_stored()


# ------------------------------------------------------------------ what is accepted


@pytest.mark.parametrize("overrides", [
    {"extra": "x"}, {"idempotency_key": "short"}, {"idempotency_key": "has a space"}, {"idempotency_key": ...},
    {"company_id": "00000000-0000-0000-0000-000000000001"}, {"company_id": "no-uuid"}, {"contact_id": "no-uuid"},
    {"mailbox": "no-address"}, {"gmail_thread_id": ""}, {"gmail_thread_id": "t" * 65}, {"gmail_thread_id": "a b"},
    {"gmail_message_id": ""}, {"gmail_message_id": "m" * 256}, {"rfc_message_id": ""}, {"rfc_message_id": " "},
    {"rfc_message_id": "0123456789abcdef"}, {"rfc_message_id": "synthetic:1"}, {"received_at": "2026-12-31T10:00:00"},
    {"received_at": "0001-01-01T00:00:00+14:00"}, {"received_at": "0001-01-01T00:00:00-12:00"},
    {"received_at": "9999-12-31T23:59:59-12:00"}, {"received_at": "yesterday"}, {"received_at": None}, {"category": "sales"}, {"category": ["technical"]},
    {"category": None}, {"quote": ""}, {"quote": "x" * 501}, {"quote": 5}, {"summary": "  "}, {"summary": "x" * 2001},
    {"summary": ...},
])
def test_invalid_requests_are_400(accounts, company, overrides):
    assert post(body(company, **overrides)).status_code == 400
    assert nothing_stored()


def test_future_query_parameters_and_broken_text_are_400(accounts, company):
    late = (timezone.now() + timedelta(minutes=11)).isoformat()
    assert post(body(company, received_at=late)).status_code == 400
    assert post(body(company), path=CASES + "?x=1").status_code == 400
    broken = json.dumps(body(company)).replace("zebra", "\\ud800")
    assert client().post(CASES, broken, content_type="application/json").status_code == 400
    assert nothing_stored()


def test_the_limits_themselves_are_accepted(accounts, company):
    soon = (timezone.now() + timedelta(minutes=5)).isoformat()
    answer = post(body(company, quote="q" * 500, summary="s" * 2000, received_at=soon, gmail_thread_id="t" * 64))
    assert answer.status_code == 201
    row = CaseEvidence.objects.get()
    assert row.quote == "q" * 500 and row.summary.endswith("\n\n" + "s" * 2000)


def test_a_contact_of_another_company_is_400(accounts, company):
    other = Company.objects.create(name="Other Example Hotel")
    foreign = Contact.objects.create(company=other, name="Other", email="other@example.test")
    assert post(body(company, contact_id=str(foreign.pk))).status_code == 400
    assert nothing_stored()


# ------------------------------------------------------------------ the case


def test_a_request_becomes_a_case_held_by_the_agent_of_the_rule(accounts, company):
    contact = Contact.objects.create(company=company, name="Example Contact", email="contact@example.test")
    payload = body(company, contact_id=str(contact.pk))
    answer = post(payload)
    case = RoutedCase.objects.get()
    assert answer.status_code == 201 and answer["Cache-Control"] == "no-store, private"
    assert answer.json() == {
        "outcome": "opened", "case": case.ticket.ticket_number, "ticket_id": str(case.ticket_id),
        "status": "assigned", "open": True, "holder": "Intake-Agent"}
    assert (case.topic, case.agent, case.person) == ("client_request", accounts["intake-agent"], accounts["intake-person"])
    assert (case.ticket.contact, case.ticket.created_by, case.ticket.priority) == (contact, accounts["care-agent"], "medium")
    row = case.evidence.get()
    assert (row.source_system, row.source_ref, row.quote) == ("gmail", REF, QUOTE)
    assert row.source_url.endswith("rfc822msgid%3Arequest-1%40mail.example.test")
    assert row.occurred_at.isoformat() == payload["received_at"]
    assert "music design" in row.summary and row.summary.endswith(SUMMARY)


@pytest.mark.parametrize("category", sorted(cara_cases.SUBJECTS))
def test_the_ticket_and_the_audit_never_hold_the_clients_words(accounts, company, category):
    assert post(body(company, category=category)).status_code == 201
    ticket = Ticket.objects.get()
    assert ticket.subject == cara_cases.SUBJECTS[category]
    assert ticket.priority == ("high" if category == "complaint" else "medium")
    rows = list(AuditLog.objects.values("model_name", "changes", "additional_data", "record_id"))
    assert any(row["additional_data"].get("auth_method") == "cara_bearer" for row in rows if row["additional_data"])
    for text in (ticket.subject + ticket.description, json.dumps(rows, default=str)):
        assert not any(word in text for word in ("zebra", MAILBOX, REF, "thread0001"))


def test_another_email_of_the_thread_is_added_and_can_raise_the_priority(accounts, company):
    first = post(body(company)).json()
    second = post(body(company, 2, category="complaint"))
    assert (second.status_code, second.json()["outcome"], second.json()["case"]) == (201, "updated", first["case"])
    other_thread = post(body(company, 3, gmail_thread_id="thread0002"))
    other_mailbox = post(body(company, 4, mailbox="second@example.test"))
    assert len({first["case"], other_thread.json()["case"], other_mailbox.json()["case"]}) == 3
    assert Ticket.objects.get(ticket_number=first["case"]).priority == "high"


def test_after_the_case_is_closed_a_new_email_opens_a_new_one(accounts, company):
    first = post(body(company)).json()
    resolve_case(first["case"], actor=accounts["intake-agent"], note="Done")
    second = post(body(company, 2)).json()
    assert second["outcome"] == "opened" and second["case"] != first["case"]
    assert services.get_case(second["case"]).previous_case.ticket.ticket_number == first["case"]


# ------------------------------------------------------------------ repeats


def test_the_same_request_again_gets_the_current_state(accounts, company):
    payload = body(company)
    first = post(payload).json()
    audits = AuditLog.objects.count()
    again = post(payload)
    assert (again.status_code, again.json()) == (200, {**first, "outcome": "replayed"})
    assert (CaseEvidence.objects.count(), AuditLog.objects.count()) == (1, audits)
    resolve_case(first["case"], actor=accounts["intake-agent"], note="Done")
    closed = post(payload)
    assert (closed.status_code, closed.json()["status"], closed.json()["open"]) == (200, "resolved", False)
    assert closed.json()["outcome"] == "already_resolved" and Ticket.objects.count() == 1


def test_the_same_key_for_something_else_is_409(accounts, company):
    post(body(company))
    other = Company.objects.create(name="Other Example Hotel")
    for payload in (body(company, summary="Something else"), body(other), body(company, 2, idempotency_key="request:0001")):
        answer = post(payload)
        assert (answer.status_code, answer.data["code"]) == (409, "idempotency_conflict")
    assert CaseEvidence.objects.count() == 1


def test_the_same_email_under_another_key_is_known(accounts, company):
    first = post(body(company)).json()
    again = post(body(company, idempotency_key="request:other", rfc_message_id=REF))
    assert (again.status_code, again.json()["case"], CaseEvidence.objects.count()) == (200, first["case"], 1)


def someone_else_records(accounts, company, topic="technical"):
    return open_or_update_case(actor=accounts["tech-person"], company=company, topic=topic, subject="Silent",
                               summary="No music", source=CaseSource("gmail", f"<{REF}>")).case


@pytest.mark.parametrize("topic", ["technical", "unclear"])
def test_an_email_on_somebody_elses_open_case_is_added_there(accounts, company, topic):
    CaseRoutingRule.objects.create(name="Unclear", topic="unclear", person=accounts["intake-person"])
    case = someone_else_records(accounts, company, topic)
    payload = body(company)
    answer = post(payload)
    assert (answer.status_code, answer.json()["case"]) == (201, case.ticket.ticket_number)
    assert set(case.evidence.values_list("source_ref", flat=True)) == {f"<{REF}>", f"{REF}#client_request"}
    assert post(payload).status_code == 200 and Ticket.objects.count() == 1
    assert state(case.ticket.ticket_number).json()["missing"] == []


def test_a_case_with_a_long_matter_key_takes_the_request(accounts, company):
    CaseRoutingRule.objects.create(name="Finance", topic="finance", person=accounts["intake-person"])
    for number, topic in ((8, "technical"), (1, "finance")):
        case = open_or_update_case(
            actor=accounts["tech-person"], company=company, topic=topic, subject="x", summary="x", matter_key="m" * 195,
            source=CaseSource("gmail", f"request-{number}@mail.example.test"), different_topic="new_case").case
    assert len(case.matter_key) > 200
    answer = post(body(company))
    assert (answer.status_code, answer.json()["case"]) == (201, case.ticket.ticket_number)


def test_the_accounts_own_evidence_on_another_topic_is_no_request(accounts, company):
    case = someone_else_records(accounts, company)
    CaseEvidence.objects.update(recorded_by_username="care-agent")
    assert post(body(company)).status_code == 201 and case.evidence.filter(topic="client_request").exists()


def test_an_email_on_somebody_elses_closed_case_is_known(accounts, company):
    case = someone_else_records(accounts, company)
    resolve_case(case, actor=accounts["tech-person"], note="Done")
    answer = post(body(company))
    assert (answer.status_code, answer.json()["open"]) == (200, False)
    assert (Ticket.objects.count(), CaseEvidence.objects.count()) == (1, 1)


# ------------------------------------------------------------------ errors of the case service


def test_no_owner_is_503(accounts, company):
    CaseRoutingRule.objects.all().delete()
    answer = post(body(company))
    assert (answer.status_code, answer.data["code"]) == (503, "no_owner")
    assert nothing_stored()


@pytest.mark.parametrize("code, expected", [("busy", 503), ("invalid", 400), ("not_found", 400), ("unheard_of", 400)])
def test_no_case_error_becomes_a_500(accounts, company, monkeypatch, code, expected):
    def refuse(**kwargs):
        raise CaseError(code, "Refused.")
    monkeypatch.setattr(cara_cases, "open_or_update_case", refuse)
    answer = post(body(company))
    assert (answer.status_code, answer.data["code"]) == (expected, code)


def test_a_deadlock_is_busy_logged_and_tells_nothing(accounts, company, monkeypatch, caplog):
    def deadlock(**kwargs):
        raise OperationalError("deadlock detected: zebra")
    monkeypatch.setattr(cara_cases, "open_or_update_case", deadlock)
    answer = post(body(company))
    assert (answer.status_code, answer.data["code"]) == (503, "busy")
    assert "OperationalError" in caplog.text and "zebra" not in caplog.text + answer.content.decode()
    assert nothing_stored()


# ------------------------------------------------------------------ reading the state


def test_the_state_follows_a_handover_and_the_evidence_stays(accounts, company):
    number = post(body(company)).json()["case"]
    hand_over_case(number, actor=accounts["intake-agent"], reason="A player is offline", topic="technical")
    case = services.get_case(number)
    assert (case.topic, case.ticket.category, case.evidence.get().quote) == ("technical", "technical", QUOTE)
    shown, = state(number).json()["cases"]
    assert shown == {"case": number, "status": "assigned", "open": True, "holder": "Tech-Person", "resolved_at": None}
    assert post(body(company, 2)).json()["case"] == number
    resolve_case(number, actor=accounts["tech-person"], note="Secret zebra note")
    answer = state(number)
    shown, = answer.json()["cases"]
    assert (shown["status"], shown["open"]) == ("resolved", False) and shown["resolved_at"]
    assert "zebra" not in answer.content.decode() and answer["Cache-Control"] == "no-store, private"


def test_it_can_be_handed_back_as_a_client_request(accounts, company):
    number = post(body(company)).json()["case"]
    hand_over_case(number, actor=accounts["intake-agent"], reason="A player is offline", topic="technical")
    hand_over_case(number, actor=accounts["tech-person"], reason="It is not", topic="client_request")
    assert services.get_case(number).agent == accounts["intake-agent"]


def test_cases_of_others_are_missing(accounts, company):
    others = someone_else_records(accounts, company).ticket.ticket_number
    mine = post(body(company, 2)).json()["case"]
    answer = state(others, mine, "T-20000101-0001", mine).json()
    assert [row["case"] for row in answer["cases"]] == [mine]
    assert answer["missing"] == [others, "T-20000101-0001"]


@pytest.mark.parametrize("query", ["", "?case=", "?case=abc", "?case=T-1&x=1", "?case=T-1%00",
                                   "?" + "&".join(f"case=T-{n}" for n in range(51))])
def test_a_wrong_question_is_400(accounts, query):
    assert client().get(CASES + query).status_code == 400


def test_an_administrator_is_told_that_the_rule_is_missing(accounts):
    def missing():
        return next(problem for problem in setup_problems() if problem.startswith("No rule yet for"))
    assert "Client request" not in missing()
    CaseRoutingRule.objects.filter(topic="client_request").delete()
    assert "Client request" in missing()


# ------------------------------------------------------------------ at the same moment


@pytest.mark.django_db(transaction=True)
@pytest.mark.skipif(connection.vendor != "postgresql", reason="row locking needs PostgreSQL")
def test_the_same_request_four_times_at_once_is_one_case(accounts, company):
    payload, barrier, codes = body(company), threading.Barrier(4), []

    def send():
        try:
            barrier.wait(10)
            codes.append(post(payload).status_code)
        finally:
            connections.close_all()
    threads = [threading.Thread(target=send) for _ in range(4)]
    [thread.start() for thread in threads]
    [thread.join(30) for thread in threads]
    assert sorted(codes) == [200, 200, 200, 201]
    assert (Ticket.objects.count(), CaseEvidence.objects.count()) == (1, 1)
