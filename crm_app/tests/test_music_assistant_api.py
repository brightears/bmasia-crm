"""The music designers' assistants (Leia, Aria) can read three collections and nothing else.

Synthetic data only. Runs in the standard CRM suite (SQLite and PostgreSQL).
"""
import hashlib
import logging
from datetime import date, timedelta
from urllib.parse import urlencode

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import URLPattern, URLResolver, get_resolver
from django.utils import timezone
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient, APIRequestFactory
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken

from crm_app import music_assistant_api as api
from crm_app.models import AgentRequest, AuditLog, Company, Contact, Contract, Zone

LEIA_KEY = "synthetic_leia_" + "x" * 40
ARIA_KEY = "synthetic_aria_" + "y" * 40
BASE = "/api/v1/music-assistant/"
PAGES = [BASE] + [f"{BASE}{name}/" for name in api.COLLECTIONS]
SECRETS = ("private note", "remote access code", "care remark", "TAX-4711", "98765")


def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()


def keys(**overrides):
    values = {
        "MUSIC_ASSISTANT_LEIA_TOKEN_SHA256": digest(LEIA_KEY),
        "MUSIC_ASSISTANT_LEIA_TOKEN_EXPIRES_AT": "never",
        "MUSIC_ASSISTANT_ARIA_TOKEN_SHA256": digest(ARIA_KEY),
        "MUSIC_ASSISTANT_ARIA_TOKEN_EXPIRES_AT": (timezone.now() + timedelta(days=7)).isoformat(),
    }
    values.update({f"MUSIC_ASSISTANT_{name}": value for name, value in overrides.items()})
    return override_settings(**values)


@pytest.fixture(autouse=True)
def both_keys_on(db):
    with keys():
        yield


def client(key=LEIA_KEY, scheme="Bearer"):
    result = APIClient()
    if key is not None:
        result.credentials(HTTP_AUTHORIZATION=f"{scheme} {key}")
    return result


def get(page, key=LEIA_KEY, **query):
    return client(key).get(f"{BASE}{page}/" if page else BASE, query)


def names(response):
    assert response.status_code == 200, response.content
    return sorted(record["name"] for record in response.json()["records"])


@pytest.fixture
def hotel():
    company = Company.objects.create(
        name="Example Hotel", legal_entity_name="Example Hotel Co., Ltd.", city="Pattaya", country="Thailand",
        email="hello@example.test", tax_id="TAX-4711",
        notes="private note", it_notes="remote access code", care_summary="care remark",
    )
    Company.objects.filter(pk=company.pk).update(soundtrack_account_id="account-1")  # save() would ask Soundtrack
    Contact.objects.create(company=company, name="Example Contact", email="contact@example.test",
                           phone="+66 2 123 4567", title="Manager", is_primary=True, notes="private note")
    Zone.objects.create(company=company, name="Lobby", platform="soundtrack", status="online",
                        soundtrack_zone_id="zone-1", notes="private note", api_raw_data={"x": "private note"})
    Contract.objects.create(company=company, contract_number="SYNTHETIC-1", status="Active", value=98765,
                            start_date=date(2026, 1, 1), end_date=date(2027, 12, 31), contract_type="Annual")
    return company


@pytest.fixture
def other():
    company = Company.objects.create(name="Second Bar", city="Phuket", is_active=False)
    Contact.objects.create(company=company, name="Former Contact", email="former@example.test", is_active=False)
    Zone.objects.create(company=company, name="Terrace", platform="beatbreeze", status="cancelled")
    return company


# ------------------------------------------------------------- what an assistant sees

def test_each_collection_returns_its_listed_fields_and_nothing_private(hotel):
    for name, spec in api.COLLECTIONS.items():
        response = get(name)
        body = response.json()
        assert response.status_code == 200
        assert (body["collection"], body["subject"], body["complete"], body["next_after"]) == (name, "leia", True, None)
        assert [set(record) for record in body["records"]] == [set(spec.fields)]
        assert not [secret for secret in SECRETS if secret in response.content.decode()]
    zone = get("zones").json()["records"][0]
    assert (zone["company_name"], zone["soundtrack_account_id"], zone["status"]) == ("Example Hotel", "account-1", "online")
    assert zone["company_id"] == str(hotel.pk)


def test_the_field_lists_hold_no_money_contract_tax_or_note_field():
    """A new field is an access change: this list has to be changed with it, on purpose."""
    assert {name: list(spec.fields.values()) for name, spec in api.COLLECTIONS.items()} == {
        "companies": ["id", "name", "legal_entity_name", "industry", "is_active", "parent_company_id",
                      "parent_company__name", "address_line1", "address_line2", "city", "state", "postal_code",
                      "country", "phone", "email", "website", "soundtrack_account_id", "updated_at"],
        "contacts": ["id", "company_id", "company__name", "name", "title", "email", "phone", "contact_type",
                     "is_primary", "is_active", "unsubscribed", "preferred_language", "updated_at"],
        "zones": ["id", "company_id", "company__name", "name", "platform", "status", "soundtrack_zone_id",
                  "company__soundtrack_account_id", "updated_at"],
    }
    for spec in api.COLLECTIONS.values():  # a search or filter on a hidden field would give its value away
        assert {*spec.search, *spec.exact.values()} <= set(spec.fields.values())


def test_former_contacts_and_inactive_companies_are_marked(hotel, other):
    contacts = {record["name"]: record["is_active"] for record in get("contacts").json()["records"]}
    companies = {record["name"]: record["is_active"] for record in get("companies").json()["records"]}
    assert contacts == {"Example Contact": True, "Former Contact": False}
    assert companies == {"Example Hotel": True, "Second Bar": False}


def test_search_needs_every_word_and_exact_filters_narrow(hotel, other):
    assert names(get("companies", search="hotel PATTAYA")) == ["Example Hotel"]
    assert names(get("companies", search="hotel phuket")) == []
    assert names(get("contacts", search="second")) == ["Former Contact"]
    assert names(get("zones", search="example")) == ["Lobby"]
    assert names(get("companies", id=str(other.pk))) == ["Second Bar"]
    assert names(get("companies", soundtrack_account_id="account-1")) == ["Example Hotel"]
    assert names(get("contacts", company_id=str(hotel.pk))) == ["Example Contact"]
    assert names(get("zones", company_id=str(other.pk))) == ["Terrace"]
    assert names(get("zones", soundtrack_zone_id="zone-1")) == ["Lobby"]
    assert names(get("zones", company_id=str(hotel.pk), search="terrace")) == []


def test_hidden_values_cannot_be_found_by_searching(hotel):
    for secret in SECRETS:
        for name in api.COLLECTIONS:
            assert get(name, search=secret).json()["records"] == []


def test_paging_reaches_every_record_once():
    Company.objects.bulk_create([Company(name=f"Example {number:02}") for number in range(7)])
    seen, after = [], {}
    for _ in range(4):
        body = get("companies", limit="3", **after).json()
        seen += [record["name"] for record in body["records"]]
        if body["complete"]:
            break
        after = {"after": body["next_after"]}
    assert body["complete"] is True and body["next_after"] is None
    assert sorted(seen) == [f"Example {number:02}" for number in range(7)]


def test_a_full_last_page_is_complete():
    Company.objects.bulk_create([Company(name=f"Example {number}") for number in range(3)])
    body = get("companies", limit="3").json()
    assert (len(body["records"]), body["complete"], body["next_after"]) == (3, True, None)


def test_a_page_is_capped_and_needs_one_query():
    company = Company.objects.create(name="Example Hotel")
    Zone.objects.bulk_create([Zone(company=company, name=f"Zone {number}") for number in range(api.MAX_ROWS + 1)])
    with CaptureQueriesContext(connection) as queries:
        body = get("zones").json()
    assert (len(body["records"]), body["complete"], len(queries)) == (api.MAX_ROWS, False, 1)


@pytest.mark.parametrize("query", [
    {"notes": "x"}, {"token": LEIA_KEY}, {"company__contracts__value": "1"}, {"limit": "0"},
    {"limit": "101"}, {"limit": "-1"}, {"limit": "x"}, {"limit": "٣"}, {"id": "x"}, {"after": "x"}, {"company_id": "x"},
    {"search": " "}, {"search": "x" * 101}, {"search": "a\x00b"}, {"search": "a b c d e f g h i"},
    {"search": ["a", "b"]},
])
def test_malformed_queries_are_refused(hotel, query):
    response = get("zones", **query)
    assert response.status_code == 400
    assert "records" not in response.json() and LEIA_KEY not in response.content.decode()


@pytest.mark.parametrize("charset, search", [("utf-7", "x+2AA-"), ("unicode_escape", "x\\ud800")])
def test_text_that_is_not_valid_unicode_is_refused(charset, search):
    response = client().generic("GET", f"{BASE}zones/", QUERY_STRING=urlencode({"search": search}),
                                content_type=f"text/plain; charset={charset}")
    assert response.status_code == 400


def test_the_start_page_takes_no_parameters():
    assert get("", search="hotel").status_code == 400


def test_the_answer_is_always_json(hotel):
    assert get("zones", format="api").status_code == 404
    page = client().get(f"{BASE}zones/", HTTP_ACCEPT="text/html,*/*;q=0.1")
    assert (page.status_code, page["Content-Type"]) == (200, "application/json")


# ------------------------------------------------------------- who gets in

def test_each_key_is_its_own_assistant():
    for key, name, expiry in ((LEIA_KEY, "leia", "never"), (ARIA_KEY, "aria", None)):
        response = get("", key)
        body = response.json()
        assert body["subject"] == name
        assert expiry is None or body["expires_at"] == expiry
        assert body["allowed_methods"] == ["GET"]
        assert {page["path"] for page in body["collections"].values()} == set(PAGES[1:])
        assert response["Cache-Control"] == "no-store, private"
        assert key not in response.content.decode() and digest(key) not in response.content.decode()


def test_switching_one_key_off_leaves_the_other_on():
    with keys(LEIA_TOKEN_SHA256=""):
        assert (get("companies", LEIA_KEY).status_code, get("companies", ARIA_KEY).status_code) == (401, 200)
    with keys(ARIA_TOKEN_EXPIRES_AT="2020-01-01T00:00:00Z"):
        assert (get("companies", LEIA_KEY).status_code, get("companies", ARIA_KEY).status_code) == (200, 401)


@pytest.mark.parametrize("expiry", [None, "", " ", "NEVER", "never ", False, 0, "soon", "2099-01-01", "2020-01-01T00:00:00Z"])
def test_only_never_or_a_future_time_with_a_zone_opens(expiry):
    with keys(LEIA_TOKEN_EXPIRES_AT=expiry):
        assert [client().get(page).status_code for page in PAGES] == [401] * len(PAGES)


@pytest.mark.parametrize("configured", [None, "", "x", LEIA_KEY, digest(LEIA_KEY).upper(), digest(LEIA_KEY) + "\n", b"x" * 64])
def test_only_a_digest_opens(configured):
    with keys(LEIA_TOKEN_SHA256=configured):
        assert get("").status_code == 401


@pytest.mark.parametrize("expiry", ["never", "", "2020-01-01T00:00:00Z"])
def test_the_same_key_for_both_opens_for_neither(expiry):
    """Not even when one of the two has expired: Leia's old key must not come back as Aria's."""
    with keys(ARIA_TOKEN_SHA256=digest(LEIA_KEY), LEIA_TOKEN_EXPIRES_AT=expiry):
        assert get("").status_code == 401


@pytest.mark.parametrize("key", [None, "", "bad", "z" * 55, LEIA_KEY + "x", LEIA_KEY + " ", LEIA_KEY[:42], "ü" * 50, "x" * 200])
def test_wrong_keys_are_refused(key):
    for page in PAGES:
        response = client(key).get(page)
        assert response.status_code == 401
        assert response["WWW-Authenticate"] == "Bearer"
    assert client(scheme="Token").get(BASE).status_code == 401


def test_the_caller_has_no_rights_in_the_crm():
    caller = api.MusicAssistantPrincipal("leia", "never")
    assert (caller.is_staff, caller.is_superuser, caller.pk) == (False, False, "music-assistant-leia")
    assert not isinstance(caller, get_user_model())


@override_settings(CARA_CUSTOMER_CARE_TOKEN_SHA256=digest("c" * 50), CARA_CUSTOMER_CARE_TOKEN_EXPIRES_AT="never",
                   RENE_RENEWAL_BOOK_TOKEN_SHA256=digest("r" * 50), RENE_RENEWAL_BOOK_TOKEN_EXPIRES_AT="2099-01-01T00:00:00Z")
def test_keys_of_other_agents_do_not_open_these_pages():
    assert client("c" * 50).get("/api/v1/cara/capabilities/").status_code == 200
    assert client("r" * 50).get("/api/v1/auth/token-capabilities/").status_code == 200
    for key in ("c" * 50, "r" * 50):
        assert [client(key).get(page).status_code for page in PAGES] == [401] * len(PAGES)


def test_crm_logins_do_not_open_these_pages():
    user = get_user_model().objects.create_user(username="website-user", email="user@example.test", password="x", role="Admin")
    session = APIClient()
    session.force_login(user)
    by_token = client(Token.objects.create(user=user).key, "Token")
    by_jwt = client(str(RefreshToken.for_user(user).access_token))
    for caller in (session, by_token, by_jwt):
        assert [caller.get(page).status_code for page in PAGES] == [401] * len(PAGES)


def test_the_permission_alone_also_refuses_a_crm_user():
    """A second lock: it holds even if another login class were added to these views."""
    request = APIRequestFactory().get(BASE)
    request.user = get_user_model()(username="website-user", role="Admin", is_superuser=True)
    assert api.IsMusicAssistantReading().has_permission(request, None) is False
    request.user = api.MusicAssistantPrincipal("leia", "never")
    assert api.IsMusicAssistantReading().has_permission(request, None) is True


# ------------------------------------------------------------- nothing but reading

@pytest.mark.parametrize("method", ["post", "put", "patch", "delete", "head", "options"])
def test_no_other_method_is_answered(hotel, method):
    before = list(Company.objects.values())
    for page in PAGES:
        response = getattr(client(), method)(page, {"name": "changed"}, format="json") if method != "head" else client().head(page)
        assert response.status_code == 403
    assert list(Company.objects.values()) == before
    assert not AgentRequest.objects.exists()


def test_reading_leaves_no_trace_in_the_records(hotel):
    before = AuditLog.objects.count()
    with CaptureQueriesContext(connection) as queries:
        for page in PAGES:
            assert client().get(page).status_code == 200
    assert [query["sql"][:6] for query in queries] == ["SELECT"] * len(api.COLLECTIONS)
    assert AuditLog.objects.count() == before


def _api_routes(patterns, prefix=""):
    for pattern in patterns:
        if isinstance(pattern, URLResolver):
            yield from _api_routes(pattern.url_patterns, prefix + str(pattern.pattern))
        elif isinstance(pattern, URLPattern):
            view = getattr(pattern.callback, "cls", None)
            if view is not None and issubclass(view, APIView):
                yield prefix + str(pattern.pattern), view


def test_the_key_is_known_to_these_pages_only():
    """Every other API page in the CRM uses its own logins, which do not know this key."""
    routes = dict(_api_routes(get_resolver().url_patterns))
    assert len(routes) > 100
    accepting = {route for route, view in routes.items() if api.MusicAssistantAuthentication in view.authentication_classes}
    assert accepting == {page.lstrip("/") for page in PAGES}


@pytest.mark.parametrize("path", [
    "/api/v1/", "/api/v1/companies/", "/api/v1/contacts/", "/api/v1/contracts/", "/api/v1/invoices/", "/api/v1/quotes/",
    "/api/v1/users/", "/api/v1/auth/me/", "/api/v1/auth/token-capabilities/", "/api/v1/contracts/renewal-book/",
    "/api/v1/cara/capabilities/", "/api/v1/cara/customer-care/", "/mcp/",
])
def test_the_key_opens_nothing_else(hotel, path):
    for caller in (client(), client(scheme="Token")):
        for response in (caller.get(path), caller.post(path, {"name": "changed"}, format="json")):
            assert response.status_code in (401, 403, 405), path
            assert "Example Hotel" not in response.content.decode()
    assert client(None).get(path, {"token": LEIA_KEY}).status_code in (401, 403)


def test_each_read_is_logged_with_the_assistant_and_without_the_key():
    lines = []
    handler = logging.Handler()
    handler.emit = lambda record: lines.append(record.getMessage())
    logger = logging.getLogger("crm_app.auth")  # does not pass its lines on, so caplog misses them
    logger.addHandler(handler)
    try:
        get("companies", search="hotel")
        get("companies", "z" * 55)
    finally:
        logger.removeHandler(handler)
    assert len(lines) == 2
    assert "method=music_assistant_bearer" in lines[0] and "user=leia" in lines[0] and "status=200" in lines[0]
    assert "method=anonymous" in lines[1] and "status=401" in lines[1]
    assert LEIA_KEY not in str(lines) and "hotel" not in str(lines)
