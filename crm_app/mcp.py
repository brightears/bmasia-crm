"""
MCP Server tools for BMAsia CRM.

Exposes core CRM ViewSets as MCP tools via django-mcp-server.
Endpoint: /mcp/ with Token authentication.
"""
import base64
import hashlib
import json
import logging
import re
from datetime import date, datetime, timezone

from django.db import IntegrityError, transaction
from django.db.models import Q

from mcp_server import mcp_server
from mcp_server.djangomcp import MCPToolset
from mcp_server.query_tool import ModelQueryToolset

from crm_app.models import (
    Company, Contact, Contract, Invoice, Quote, Opportunity, AuditLog,
    Task, Zone, ContractTemplate, ContractLineItem, InvoiceLineItem, QuoteLineItem,
    ContractServiceLocation, ClientTechDetail, Device, Ticket, KBArticle,
    ContractSendReceiptUse, QuoteSendReceiptUse, ContractDocument,
)
from crm_app.contract_send_receipts import (
    ReceiptVerificationError, verify_signed_contract_send_context,
)
from crm_app.quote_send_receipts import (
    verify_attested_contract_send_context,
    ReceiptVerificationError as QuoteReceiptVerificationError,
    verify_signed_quote_send_context,
)
from crm_app.rene_auth import is_exact_rene_phase2_mcp_request
from crm_app.services import agent_gate as _agent_gate
from crm_app.services import mcp_audit as _mcp_audit
from crm_app.rene_mcp_server import rene_phase2_mcp_server
from crm_app.views import ContractViewSet, QuoteViewSet, InvoiceViewSet  # Only for PDF tools

logger = logging.getLogger(__name__)

# ============================================================
# Server instructions
# ============================================================

mcp_server.append_instructions("""
# BMAsia CRM - MCP Server

You are interacting with the BMAsia CRM system for managing music services clients
across Thailand and Hong Kong.

## Available Operations

### Query Tools (read)
Use `query_data_collections` to search and filter any collection using MongoDB-style
aggregation pipelines. Available collections: company, contact, contract, invoice,
quote, opportunity, task, zone, clienttechdetail, device, ticket, kbarticle,
quotelineitem, contractlineitem, contractservicelocation, invoicelineitem,
contracttemplate.
- `describe_collection(name)` returns one collection's published fields (type,
  choices, related collection), text-search fields and naming hints.
- Besides the operators listed in the query tool, `$match` accepts the
  case-insensitive `$icontains`, `$iexact` and `$istartswith`, e.g.
  `{"name": {"$icontains": "hotel"}}`.

### CRUD Tools (write)
Use these 3 generic tools for all write operations:
- `create_record(collection, data)` — create a new record (data is a JSON string)
- `update_record(collection, id, data)` — partial update (only include changed fields)
- `delete_record(collection, id)` — permanently delete a line item or other minor record; refused for company, contact, contract, quote and invoice (the refusal names the update_record to use instead)

Supported collections: company, contact, contract, invoice, quote, opportunity,
task, zone, clienttechdetail, device, ticket, kbarticle, quotelineitem,
contractlineitem, servicelocation, invoicelineitem, contracttemplate.
Contract templates may be queried, created, and updated through these tools;
generic template deletion is intentionally blocked.

### PDF Tools
Each returns a JSON string with `filename`, `size`, and `content_b64` (base64-
encoded PDF bytes). Parse with `json.loads`, then `base64.b64decode(content_b64)`
to recover the raw PDF. On failure returns `{"error": "..."}`.
- `generate_contract_pdf(id, reserve_renewal_number=false, expected_version="")` — generate
  a contract PDF. Cira may opt in to reserve a linked renewal Draft's final number
  before Nikki reviews it, supplying current updated_at as expected_version.
  This preserves Draft status and does not mark or send the contract as delivered.
- `generate_proforma_pdf(id)` — generate PROFORMA INVOICE PDF from a contract (advance-payment
  request for the renewal pack; marked "not a tax invoice"; creates no Invoice/AR/tax record)
- `generate_quote_pdf(id)` — generate quote PDF
- `generate_invoice_pdf(id)` — generate invoice PDF
- `get_commercial_document_context(collection, id)` — read current issuer,
  currency, document fields and writable field names before tailoring a draft.

## Key Concepts
- **billing_entity**: 'BMAsia (Thailand) Co., Ltd.' or 'BMAsia Limited'. On
  quote/contract/invoice this is an optional document-only issuer override;
  blank uses company.billing_entity. Currency and customer country are independent
  choices: a Hong Kong customer may receive a Thailand-issued USD document.
  Set the document override for a one-off exception; do not change the Company
  just to tailor one document. Read effective_billing_entity with
  get_commercial_document_context before and after an authorized change.
- **Tailoring**: use quote line items, payment_schedule and terms_conditions;
  contract preamble_custom, payment_custom, activation_custom, custom_terms,
  payment_schedule, service items/locations and signatories. custom_terms prints
  as "Additional terms and conditions" after the numbered clauses; a line
  "[under: duration]" (or commencement, payment, activation) puts the wording
  after it inside that clause instead, e.g. clause 4 Duration. Saved templates are
  reusable starting points, not a mandatory catalogue of permitted commercial deals.
  Corporate full-template edits must use that template's explicit editable slots;
  if a slot is missing, follow the PDF error's clarification instead of silently
  dropping a clause or appending a differently styled PDF. Never put customer
  terms in notes (internal only). Preserve approved legal text and request a
  clarification for missing issuer, pricing, tax or contractual authority.
- **Contract status**: Draft → Sent → Active → Renewed/Expired/Cancelled
- **Invoice status**: Draft → Sent → Overdue, Cancelled or Refunded. Paid is set only by a
  person in the CRM (Invoices → Mark as paid), which records the payment date and issues the
  receipt; agents cannot set it. Tell the person which invoice was paid and the payment date.
- **Quote status**: Draft → Sent → Accepted/Rejected/Expired
- **Service locations** on contracts are separate from line items — they control
  what appears in the PDF "Locations for Provision of Services" table.
  A normal contract update is an ID-aware partial upsert and preserves omitted
  rows. To replace the complete list atomically, call `update_record` once for
  the contract with `replace_service_locations: true`, the complete intended
  `service_locations` array (existing rows by `id`), and any matching pricing
  fields such as `value`. A row is deleted only when its id is listed in
  `remove_service_location_ids`; a replacement that would drop an existing row
  not named there is refused and nothing changes. The whole update rolls back if
  pricing validation fails.
- Contract numbers are auto-generated (read-only).
""")


class RenePhase2MCPToolset(MCPToolset):
    """Dedicated Cira adapter for the frozen Rene renewal contract."""

    mcp_server = rene_phase2_mcp_server

    def rene_phase2_request(self, request_json: str) -> str:
        """Execute or look up one exact frozen Rene request.

        ``request_json`` must be one duplicate-free UTF-8 JSON object no larger
        than 15 MiB. This tool never accepts a collection name or CRUD verb.
        """

        from crm_app.services.rene_phase2_transport import (
            CiraJsonParseError,
            parse_cira_json_bytes,
        )
        from crm_app.services.rene_phase2 import (
            LOOKUP_SCHEMA,
            RenePhase2BoundError,
            RenePhase2Error,
            execute_rene_request,
            lookup_rene_receipt,
            materialize_rene_wire_response,
            safe_error,
            unbound_error,
        )
        from crm_app.services.rene_phase2_common import canonical_json

        # Phase 1 Stage A: record every call, including refused ones (observe only).
        # The frozen Rene boundary, its journal and receipts are unchanged; the
        # payload itself is not parsed here.
        _agent_gate.observe(tool='rene_phase2_request', verb='rene_request', collection='contract',
                            user=getattr(self.request, 'user', None))

        if not is_exact_rene_phase2_mcp_request(self.request):
            return canonical_json(
                unbound_error(
                    'FORBIDDEN',
                    'the exact configured Cira MCP principal is required',
                    crm_mcp_invoked=True,
                )
            )
        if not isinstance(request_json, str):
            return canonical_json(
                unbound_error(
                    'INVALID_JSON',
                    'Cira request must be one UTF-8 JSON string',
                    crm_mcp_invoked=True,
                )
            )
        result_ready = False
        try:
            raw = request_json.encode('utf-8')
            request = parse_cira_json_bytes(raw)
            if request.get('schema') == LOOKUP_SCHEMA:
                result = lookup_rene_receipt(request)
            else:
                result = execute_rene_request(request, crm_mcp_invoked=True)
            result_ready = True
            return canonical_json(materialize_rene_wire_response(result))
        except CiraJsonParseError as exc:
            return canonical_json(
                unbound_error(
                    exc.code,
                    str(exc),
                    crm_mcp_invoked=True,
                )
            )
        except UnicodeError:
            return canonical_json(
                unbound_error(
                    'INVALID_JSON',
                    'Cira request must be one UTF-8 JSON string',
                    crm_mcp_invoked=True,
                )
            )
        except RenePhase2BoundError as exc:
            return canonical_json(safe_error(exc))
        except RenePhase2Error:
            if result_ready:
                logger.exception('Rene Phase 2 portable artifact delivery failed')
                return canonical_json(
                    unbound_error(
                        'INTERNAL_ERROR',
                        'durable CRM receipt exists but its portable PDF is unavailable; '
                        'retry receipt lookup',
                        crm_mcp_invoked=True,
                    )
                )
            # Schema/hash/authority failures before durable request admission
            # have no trustworthy binding or effect proof.
            return canonical_json(
                unbound_error(
                    'INVALID_REQUEST',
                    'Cira request was rejected before durable CRM admission',
                    crm_mcp_invoked=True,
                )
            )
        except Exception:
            logger.exception('Rene Phase 2 MCP request became uncertain')
            return canonical_json(
                unbound_error(
                    'INTERNAL_ERROR',
                    'Rene CRM operation outcome is uncertain; use receipt lookup',
                    crm_mcp_invoked=True,
                )
            )

# ============================================================
# Query Toolsets (read — MongoDB-style aggregation pipeline)
# ============================================================
# `fields` is the access boundary: query_data_collections returns, filters,
# sorts and groups only on these fields, and follows a relation only when it is
# listed here and its target is another collection below (crm_app/mcp_query_help.py,
# installed in apps.ready()). Every name must be a concrete model field and must
# not match the never-publish rule (guarded by crm_app/tests/test_mcp_query_*.py).


class _CaseInsensitiveFilters:
    """Extra $match operators for every collection.

    The library turns {"field": {"$<op>": value}} into the Django lookup
    field__<op> for each op listed in extra_filters. This is a plain mixin, not a
    ModelQueryToolset subclass: the library registers every such subclass as a
    collection.
    """
    extra_filters = ['icontains', 'iexact', 'istartswith']


class CompanyQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Company
    fields = [
        'id', 'name', 'legal_entity_name', 'billing_entity', 'industry',
        'phone', 'email', 'website', 'country', 'city', 'address_line1',
        'address_line2', 'state', 'postal_code', 'tax_id', 'branch',
        'is_active', 'is_corporate_parent', 'parent_company',
        'contracted_product', 'contracted_zone_count', 'contracted_synced_at',
        'notes', 'created_at', 'updated_at',
    ]
    search_fields = ['name', 'legal_entity_name', 'email', 'city', 'country', 'notes']
    extra_instructions = ("Hotels, resorts, corporate clients. contracted_product (soundtrack/beatbreeze) + "
                          "contracted_zone_count are funnel-sourced; is_corporate_parent + parent_company give "
                          "the corporate group. NOTE: is_active is unreliable — judge active status by contracts.")


class ContactQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Contact
    fields = [
        'id', 'name', 'email', 'phone', 'company', 'contact_type',
        'is_primary', 'is_active', 'title', 'department', 'last_contacted', 'notes', 'created_at', 'updated_at',
        'unsubscribed', 'receives_notifications', 'receives_renewal_emails', 'receives_seasonal_emails',
        'receives_payment_emails', 'receives_quarterly_emails', 'receives_soundtrack_alerts',
        'receives_quote_emails', 'receives_contract_emails', 'receives_invoice_emails',
    ]
    search_fields = ['name', 'email', 'phone', 'title', 'notes']
    extra_instructions = (
        "Contacts belong to companies. contact_type: Primary, Billing, Technical, Decision Maker, Other. "
        "unsubscribed and the receives_* flags are the contact's email preferences."
    )


class ContractQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Contract
    fields = [
        'id', 'contract_number', 'company', 'contract_type', 'service_type', 'status',
        'lifecycle_type', 'start_date', 'end_date', 'value', 'currency',
        'total_value', 'tax_rate', 'tax_amount', 'discount_percentage',
        'billing_entity', 'billing_frequency', 'payment_terms', 'payment_schedule', 'auto_renew',
        'renewal_period_months', 'renewed_from', 'renewal_notice_sent', 'sent_date', 'signed_date',
        'first_followup_sent', 'second_followup_sent',
        'contract_category', 'is_active', 'master_contract', 'notes',
        'preamble_template', 'preamble_custom', 'payment_template', 'payment_custom',
        'activation_template', 'activation_custom', 'custom_terms', 'custom_service_items',
        'property_name', 'show_zone_pricing_detail', 'price_per_zone',
        'customer_signatory_name', 'customer_signatory_title', 'additional_customer_signatories',
        'bmasia_signatory_name', 'bmasia_signatory_title',
        'bmasia_contact_name', 'bmasia_contact_title', 'bmasia_contact_email',
        'customer_contact_name', 'customer_contact_title', 'customer_contact_email',
        'created_at', 'updated_at',
    ]
    search_fields = ['contract_number', 'notes', 'payment_terms']
    extra_instructions = (
        "Status lifecycle: Draft → Sent → Active → Renewed/Expired. Cancelled is terminal, "
        "reachable from Sent (renewal declined/abandoned before activation — never went live) "
        "or from Active (terminated after going live). "
        "service_type = product (Soundtrack / Beat Breeze). lifecycle_type: new/renewal/addon/churn. "
        "renewed_from links a renewal to the contract it replaced (renewal lineage). "
        "When a renewal becomes Active, its Active or Expired predecessor on the same company is set to "
        "Renewed automatically (audited) and hands its zone links over to the renewal for the zones the "
        "renewal holds; a predecessor in any other status is left alone. "
        "signed_date is the customer's signature date: set it only from evidence, never guess. "
        "For a month's renewals use the renewal_book tool. $lookup with 'company' to join company details. "
        "There is no stored PDF link: generate_contract_pdf(id) returns the PDF as base64, and "
        "get_commercial_document_context('contract', id) returns the full record with no side effects."
    )


class ContractTemplateQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = ContractTemplate
    fields = [
        'id', 'name', 'template_type', 'content', 'pdf_format',
        'is_default', 'is_active', 'version', 'created_at', 'updated_at',
    ]
    search_fields = ['name', 'content', 'version']
    extra_instructions = (
        "Pre-approved contract language and rendering format. pdf_format: standard, "
        "corporate_master, or participation. Read the exact current content and "
        "updated_at before a guarded update; generic deletion is blocked."
    )


class InvoiceQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Invoice
    fields = [
        'id', 'invoice_number', 'company', 'contract', 'status',
        'issue_date', 'due_date', 'paid_date', 'amount', 'tax_amount',
        'discount_amount', 'total_amount', 'currency', 'billing_entity', 'payment_terms', 'payment_terms_text',
        'property_name', 'service_period_start', 'service_period_end', 'notes', 'created_at', 'updated_at',
    ]
    search_fields = ['invoice_number', 'notes']
    extra_instructions = (
        "Status: Draft, Sent, Paid, Overdue, Cancelled, Refunded. issue_date is the invoice date. "
        "There is no stored PDF link: generate_invoice_pdf(id) returns the PDF as base64, and "
        "get_commercial_document_context('invoice', id) returns the full record with no side effects."
    )


class QuoteQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Quote
    fields = [
        'id', 'quote_number', 'company', 'contact', 'opportunity', 'status', 'quote_type',
        'valid_from', 'valid_until', 'sent_date',
        'subtotal', 'tax_amount', 'discount_amount', 'total_value', 'currency',
        'billing_entity', 'billing_frequency', 'contract_duration_months', 'payment_schedule',
        'terms_conditions', 'notes', 'created_at', 'updated_at',
    ]
    search_fields = ['quote_number', 'notes']
    extra_instructions = ("Use convert_quote_to_contract to turn an accepted quote into a Draft contract "
                          "(copies terms + line items, derives service locations). "
                          "There is no stored PDF link: generate_quote_pdf(id) returns the PDF as base64, and "
                          "get_commercial_document_context('quote', id) returns the full record with no "
                          "side effects.")


class OpportunityQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Opportunity
    fields = [
        'id', 'name', 'company', 'stage', 'service_type', 'deal_kind', 'market', 'zone_count',
        'expected_value', 'currency', 'probability', 'is_partner', 'partner_company',
        'expected_close_date', 'actual_close_date', 'lost_reason', 'duplicate_of', 'lead_source', 'contact_method',
        'last_contact_date', 'follow_up_date', 'next_step', 'competitors', 'pain_points',
        'decision_criteria', 'notes', 'is_active', 'created_at', 'updated_at',
    ]
    search_fields = ['name', 'notes']
    extra_instructions = (
        "Stages: Contacted, Quotation Sent, Contract Sent, Won, Lost. Open deals are the first three "
        "with is_active true; Won and Lost deals usually stay is_active. "
        "service_type: soundtrack, beatbreeze, undecided (the customer is looking at both); empty = nobody "
        "recorded it. deal_kind: new, expansion, renewal, prospecting. market: thailand, international; "
        "empty = taken from the company's country. currency: USD, THB, SGD; empty = the billing entity's. "
        "zone_count: leave empty when not known, never 0. is_partner: the company itself is or wants to be a "
        "reseller; partner_company: the reseller who brought this customer. lead_source 'Self sign-up' puts "
        "a deal in its own section of the sales overview. When you set Won or Lost, also send "
        "actual_close_date (the real day) and, for Lost, lost_reason: no_reply, competitor, price, "
        "project_stopped, requirement, declined, duplicate, other. For a second copy of a deal set duplicate_of "
        "to the id of the deal that is kept and close it as Lost with lost_reason duplicate; it then counts in no "
        "figure. Renewals and prospecting leads are reported apart from new business. A closed deal without "
        "actual_close_date is in no month or year of the sales overview.")


class TaskQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Task
    fields = [
        'id', 'title', 'description', 'status', 'priority', 'due_date',
        'company', 'related_contact', 'related_contract', 'related_opportunity',
        'created_at', 'updated_at',
    ]
    search_fields = ['title', 'description']
    extra_instructions = "Status: pending, in_progress, completed, cancelled. Priority: low, medium, high, urgent."


class ZoneQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Zone
    fields = [
        'id', 'name', 'company', 'soundtrack_zone_id', 'platform', 'status',
        'is_orphaned', 'device', 'device_name', 'last_seen_online',
        'notes', 'created_at', 'updated_at',
    ]
    search_fields = ['name', 'soundtrack_zone_id']
    extra_instructions = (
        "Zones represent physical music playback areas in hotel properties. "
        "status: online, offline, no_device, expired, pending, cancelled (cancelled = terminated contract). "
        "platform: soundtrack or beatbreeze. is_orphaned = true when the zone is no longer found in "
        "the Soundtrack account. device links the Device record running the zone; device_name and "
        "last_seen_online are tracked values. Filter live zones by status and is_orphaned."
    )


class ClientTechDetailQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = ClientTechDetail
    fields = [
        'id', 'company', 'zone', 'outlet_name', 'platform_type', 'syb_account_type',
        'anydesk_id', 'teamviewer_id', 'ultraviewer_id', 'other_remote_id',
        'system_type', 'soundcard_channel', 'bms_license', 'additional_hardware',
        'install_date', 'commencement_date', 'activation_date', 'expiry_date',
        'pc_name', 'pc_make', 'pc_model', 'operating_system', 'os_type',
        'ram', 'cpu_type', 'cpu_speed', 'created_at', 'updated_at',
    ]
    search_fields = ['outlet_name', 'anydesk_id', 'teamviewer_id', 'ultraviewer_id', 'pc_name', 'bms_license']
    extra_instructions = (
        "Hardware/software configuration per client outlet. One record per outlet. "
        "Search by AnyDesk ID, outlet name, or PC name to find a client's setup. "
        "platform_type: soundtrack, beatbreeze, bms, dm. system_type: single, multi."
    )


class DeviceQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Device
    fields = ['id', 'company', 'name', 'device_type', 'model_info', 'notes', 'created_at', 'updated_at']
    search_fields = ['name', 'model_info', 'notes']
    extra_instructions = "Devices (PCs, tablets, players) that run music zones. One device can serve multiple zones."


class TicketQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = Ticket
    fields = [
        'id', 'ticket_number', 'subject', 'description', 'status', 'priority',
        'category', 'company', 'contact', 'created_at', 'updated_at',
    ]
    search_fields = ['ticket_number', 'subject', 'description']
    extra_instructions = (
        "Support tickets. Status: new, assigned, in_progress, pending, resolved, closed. "
        "Priority: low, medium, high, urgent. Category: technical, billing, zone_config, account, feature_request, general."
    )


class KBArticleQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = KBArticle
    fields = [
        'id', 'article_number', 'title', 'content', 'excerpt', 'status',
        'visibility', 'created_at', 'updated_at',
    ]
    search_fields = ['title', 'content', 'excerpt', 'article_number']
    extra_instructions = "Knowledge base articles for tech support. Search by keyword to find solutions."


class QuoteLineItemQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = QuoteLineItem
    fields = [
        'id', 'quote', 'product_service', 'description', 'quantity',
        'unit_price', 'unit_value', 'discount_percentage', 'tax_rate', 'line_total',
        'created_at', 'updated_at',
    ]
    search_fields = ['description', 'product_service']
    extra_instructions = ("Line items attached to quotes. Use to verify what's on a quote PDF or audit nested-write results. "
                          "unit_value is the list value printed for complimentary items, normally null otherwise. Updating a "
                          "quote's line_items recreates the rows, so send it back when it is set.")


class ContractLineItemQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = ContractLineItem
    fields = [
        'id', 'contract', 'product_service', 'description', 'quantity',
        'unit_price', 'discount_percentage', 'tax_rate', 'line_total',
        'created_at', 'updated_at',
    ]
    search_fields = ['description', 'product_service']
    extra_instructions = "Line items attached to contracts. Use to verify what's on a contract PDF or audit nested-write results."


class ContractServiceLocationQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = ContractServiceLocation
    fields = [
        'id', 'contract', 'location_name', 'platform', 'custom_service_name',
        'sort_order', 'price', 'created_at', 'updated_at',
    ]
    search_fields = ['location_name', 'custom_service_name']
    extra_instructions = (
        "Service-location rows control the product and zone labels on contract PDFs. "
        "platform: soundtrack, beatbreeze, or custom. Update rows individually by ID; "
        "standalone deletion is blocked because omission must never silently erase contract data."
    )


class InvoiceLineItemQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    model = InvoiceLineItem
    fields = [
        'id', 'invoice', 'product_service', 'description', 'quantity',
        'unit_price', 'tax_rate', 'line_total',
        'service_period_start', 'service_period_end',
        'created_at', 'updated_at',
    ]
    search_fields = ['description', 'product_service']
    extra_instructions = "Line items attached to invoices. Use to verify what's on an invoice PDF or audit nested-write results."


class ContractDocumentQuery(_CaseInsensitiveFilters, ModelQueryToolset):
    """Read-only metadata of the documents attached to contracts.

    Never the file itself: no file field, URL or storage path is published, and
    the write tools do not know this collection (crm_app/mcp.py _COLLECTION_MAP;
    the agent gate denies it too). A retired agent principal reads nothing.
    """
    model = ContractDocument
    fields = [
        'id', 'contract', 'document_type', 'title', 'is_official', 'is_signed', 'signed_date',
        'uploaded_at',
    ]
    search_fields = ['title']
    extra_instructions = (
        "Metadata of documents attached to contracts; filter by contract (the contract's id). "
        "Read-only, and never the file. is_signed and signed_date are set at upload and can be "
        "changed later by any signed-in user through the API (and by staff in the admin); nothing "
        "reads the file. Treat a row with is_signed true or a signed_date as the CRM's record of a "
        "signed copy. is_official marks the version meant for signing; document_type 'generated' "
        "is a PDF the CRM produced, usually unsigned. $sort by id for a stable order when paging."
    )

    def get_queryset(self):
        from crm_app.agent_policy import principal_for_username

        queryset = super().get_queryset()
        user = getattr(self.request, 'user', None)
        principal = principal_for_username(getattr(user, 'username', '') or '')
        if principal is not None and principal.retired:
            return queryset.none()
        return queryset


@mcp_server.tool()
def describe_collection(name: str) -> str:
    """Describe one query_data_collections collection. Read-only.

    Returns JSON: collection, fields (name, type, choices if any, ref = the
    related collection for a relation, description), text_search_fields,
    extra_operators, extra_instructions and alias_hints (names people often try
    and what to use instead). An unknown name is an error that suggests the
    closest collection.
    """
    from crm_app.mcp_query_help import describe_collection as _describe
    return _describe(name)


# ============================================================
# Generic CRUD tools — bypasses ViewSet patching bug
# ============================================================
# django-mcp-server v0.5.7 ViewSet integration is broken (patches
# initialize_request at class level, corrupting all API requests).
# These tools use serializers directly — no ViewSet involvement.

import json as _json

# Configuration collections: written here only by the principal crm_app.agent_policy allows
# (Cira for contract templates), as for the same write through REST.
_CONFIGURATION_COLLECTIONS = frozenset({'contracttemplate'})


def _configuration_write_refusal(collection, method):
    if collection not in _CONFIGURATION_COLLECTIONS:
        return None
    user = _agent_gate._current_user()
    if user is None:  # an in-process call, not an MCP request
        return None
    request = _mcp_audit.current_request()
    from crm_app.request_policy import agent_may_write
    if agent_may_write(request, collection, method):
        return None
    return (f"Error: {collection} records are changed by a person signed in to the CRM website, "
            "or by the agent that maintains them; this account may read them only.")


_COLLECTION_MAP = {
    'company': (Company, 'crm_app.serializers.CompanySerializer'),
    'contact': (Contact, 'crm_app.serializers.ContactSerializer'),
    'contract': (Contract, 'crm_app.serializers.ContractSerializer'),
    'invoice': (Invoice, 'crm_app.serializers.InvoiceSerializer'),
    'quote': (Quote, 'crm_app.serializers.QuoteSerializer'),
    'opportunity': (Opportunity, 'crm_app.serializers.OpportunitySerializer'),
    'task': (Task, 'crm_app.serializers.TaskSerializer'),
    'zone': (Zone, 'crm_app.serializers.ZoneSerializer'),
    'clienttechdetail': (ClientTechDetail, 'crm_app.serializers.ClientTechDetailSerializer'),
    'device': (Device, 'crm_app.serializers.DeviceSerializer'),
    'ticket': (Ticket, 'crm_app.serializers.TicketSerializer'),
    'kbarticle': (KBArticle, 'crm_app.serializers.KBArticleSerializer'),
    'quotelineitem': (QuoteLineItem, 'crm_app.serializers.QuoteLineItemSerializer'),
    'contractlineitem': (ContractLineItem, 'crm_app.serializers.ContractLineItemSerializer'),
    'servicelocation': (ContractServiceLocation, 'crm_app.serializers.ContractServiceLocationSerializer'),
    'contracttemplate': (ContractTemplate, 'crm_app.serializers.ContractTemplateSerializer'),
    'invoicelineitem': (InvoiceLineItem, 'crm_app.serializers.InvoiceLineItemSerializer'),
}


def _get_serializer_class(dotted_path):
    """Import and return a serializer class from its dotted path."""
    from importlib import import_module
    module_path, class_name = dotted_path.rsplit('.', 1)
    module = import_module(module_path)
    return getattr(module, class_name)


def _dropped_keys(serializer, requested_fields):
    """DRF silently ignores request keys that aren't writable serializer fields — the caller
    gets 'success' while the write never happened (e.g. patching `preamble_template_id` when the
    writable field is `preamble_template`). Surface exactly which keys were dropped and why, so
    agent callers can trust a success response.
    Returns (applied, dropped) where dropped maps key -> reason."""
    applied, dropped = [], {}
    for key in requested_fields:
        f = serializer.fields.get(key)
        if f is None:
            hint = ''
            if key.endswith('_id') and key[:-3] in serializer.fields and not serializer.fields[key[:-3]].read_only:
                hint = f" (did you mean '{key[:-3]}'?)"
            dropped[key] = f"not a field on this collection{hint}"
        elif f.read_only:
            dropped[key] = 'read-only field'
        else:
            applied.append(key)
    return applied, dropped


def _persisted_field(collection, instance, serializer, key, fields, keep_json=True):
    """Read one saved field back from the model for the caller to verify."""
    if collection == 'contract' and key == 'service_locations':
        from crm_app.serializers import ContractServiceLocationSerializer
        locations = instance.service_locations.order_by('sort_order', 'id')
        return ContractServiceLocationSerializer(locations, many=True).data
    if collection == 'contract' and key == 'replace_service_locations':
        # This is a write-only operation mode, not a model attribute. Echo the
        # accepted value so the caller can verify which semantics were applied.
        return bool(fields[key])
    if collection == 'contract' and key == 'remove_service_location_ids':
        # Write-only: echo the ids the caller named; they no longer exist.
        return [str(v) for v in (fields[key] or [])]
    src = serializer.fields[key].source or key
    val = getattr(instance, src, None)
    if keep_json and isinstance(val, (list, dict)):
        return val
    return str(val) if val is not None else None


def _add_lifecycle_note(result, serializer):
    """Report what the renewal lifecycle rule did to the predecessor, if it ran."""
    lifecycle = getattr(serializer, 'lifecycle_result', None)
    if lifecycle is not None:
        from dataclasses import asdict
        result['predecessor_lifecycle'] = asdict(lifecycle)
    return result


_GUARDED_CONTRACT_CONTACT_FIELDS = frozenset({
    'customer_contact_name',
    'customer_contact_title',
    'customer_contact_email',
})

_GUARDED_CONTRACT_SERVICE_ITEM_FIELDS = frozenset({'custom_service_items'})
_GUARDED_CONTRACT_SEND_FIELDS = frozenset({'status', 'sent_date'})
# Quote Draft->Sent bookkeeping: same shape and safeguards as contracts (signed receipt).
_GUARDED_QUOTE_SEND_FIELDS = frozenset({'status', 'sent_date'})
_GUARDED_CONTRACT_DATE_FIELDS = frozenset({'start_date', 'end_date'})
_GUARDED_COMPANY_CORRECTION_FIELDS = frozenset({
    'name', 'legal_entity_name', 'address_line1', 'address_line2',
    'city', 'state', 'postal_code', 'country', 'tax_id', 'branch',
    'phone', 'email',
})
_GUARDED_CONTACT_IDENTITY_FIELDS = frozenset({'name', 'email', 'phone'})

# One historical, operator-verified recovery only. The root-owned receipt was
# issued and independently checked for this exact already-sent Premier record.
_PREMIER_SEND_BOOKKEEPING = {
    'record_id': '1941a3bc-9d3b-4161-9d9e-7ff07677f34b',
    'expected_version': '2026-09-08T05:03:57.672476Z',
    'before': {'status': 'Draft', 'sent_date': None},
    'patch': {'status': 'Sent', 'sent_date': '2026-09-09'},
    'contract_number': 'HK-CT261015',
    'verified_receipt_sha256': 'a53e45fad45b0fe841fa0749021ce39aa29eb71ff13e163062350eff7fb733b6',
}

# A guarded update is the unguarded update plus optimistic concurrency. It may
# change any writable field the three-argument path accepts; the version and
# before-value checks must never make an update narrower than the path without
# them. The exceptions below keep a dedicated lane or need an explicit user
# instruction bound to the exact record and patch.
_GUARDED_DOCUMENT_NUMBER_FIELDS = frozenset({'contract_number', 'quote_number', 'invoice_number'})
_GUARDED_TERMINAL_STATUSES = {
    'contract': frozenset({'Renewed', 'Expired', 'Cancelled'}),
    'quote': frozenset({'Accepted', 'Rejected', 'Expired'}),
    'invoice': frozenset({'Cancelled', 'Refunded'}),  # Paid: only Mark as paid in the CRM
}
# Price and issuer fields of a contract the customer has already received.
_GUARDED_CONTRACT_PRICING_FIELDS = frozenset({
    'value', 'tax_rate', 'tax_amount', 'total_value', 'currency',
    'billing_entity', 'discount_percentage', 'price_per_zone',
    'billing_frequency', 'line_items', 'service_locations',
    'replace_service_locations', 'remove_service_location_ids',
})
_GUARDED_PRICED_CONTRACT_STATUSES = frozenset({'Sent', 'Active'})
# A Sent-contract date correction may carry ordinary wording edits in the same
# atomic patch (6 Oct 2026: Fountainhead's term dates plus custom_terms), but
# never status, send bookkeeping, identity or price changes.
_GUARDED_CONTRACT_DATE_LANE_EXCLUDED = frozenset({
    'status', 'sent_date', 'contract_number', 'company', 'company_id',
}) | _GUARDED_CONTRACT_PRICING_FIELDS
_GUARDED_INSTRUCTION_REQUESTERS = frozenset({'norbert', 'nikki', 'lyra', 'theo'})
# Every accepted authorization_context kind and the collections it applies to.
_GUARDED_CONTEXT_COLLECTIONS = {
    'explicit_user_instruction': None,
    'explicit_user_commercial': {'opportunity'},
    'explicit_source_company_correction': {'company'},
    'explicit_source_contact_correction': {'contact'},
    'explicit_user_contract_contact': {'contract'},
    'explicit_user_contract_service_items': {'contract'},
    'contract_layout_correction': {'contract'},
    'routine_contract_date_correction': {'contract'},
    'verified_contract_send_bookkeeping': {'contract'},
    'signed_contract_send_bookkeeping': {'contract'},
    'attested_contract_send_bookkeeping': {'contract'},
    'signed_quote_send_bookkeeping': {'quote'},
}
_GUARDED_SEND_CONTEXT_KINDS = frozenset({
    'verified_contract_send_bookkeeping',
    'signed_contract_send_bookkeeping',
    'attested_contract_send_bookkeeping',
    'signed_quote_send_bookkeeping',
})


def _guarded_scalar(value):
    """Return whether an optimistic-lock value is JSON scalar and finite."""
    if value is None or isinstance(value, (str, bool, int)):
        return True
    return isinstance(value, float) and value == value and value not in (float('inf'), float('-inf'))


def _strict_scalar_equal(left, right):
    """Avoid Python's bool/int equality and never coerce expected CRM values."""
    return type(left) is type(right) and left == right


def _guarded_json_value(value):
    """Accept only recursively finite JSON values for optimistic locks."""
    if _guarded_scalar(value):
        return True
    if isinstance(value, list):
        return all(_guarded_json_value(item) for item in value)
    if isinstance(value, dict):
        return all(
            isinstance(key, str) and _guarded_json_value(item)
            for key, item in value.items()
        )
    return False


def _strict_json_equal(left, right):
    """Compare nested JSON without bool/int coercion or list reordering."""
    if type(left) is not type(right):
        return False
    if isinstance(left, list):
        return len(left) == len(right) and all(
            _strict_json_equal(left_item, right_item)
            for left_item, right_item in zip(left, right)
        )
    if isinstance(left, dict):
        return set(left) == set(right) and all(
            _strict_json_equal(left[key], right[key]) for key in left
        )
    return _strict_scalar_equal(left, right)


def _write_only_fields(collection):
    """Serializer fields that accept input but have no stored value to lock."""
    _model, serializer_path = _COLLECTION_MAP[collection]
    fields = _get_serializer_class(serializer_path)().fields
    return {name for name, field in fields.items() if field.write_only}


def _guarded_field_equal(field, current, expected):
    """Compare a stored value with a caller's before-value by the field's type.

    The MCP query tool returns decimals as numbers (260.0) and datetimes in
    UTC, while the serializer returns "260.00" and local offsets. Those are
    the same value; anything else stays a strict JSON comparison.
    """
    from decimal import Decimal, InvalidOperation
    from rest_framework import serializers as drf

    if isinstance(field, drf.ListSerializer):
        if not (isinstance(current, list) and isinstance(expected, list) and len(current) == len(expected)):
            return False
        # Rows with ids are matched by id: the query tool and the serializer
        # may order them differently.
        if all(isinstance(row, dict) and row.get('id') for row in current + expected):
            by_id = {str(row['id']): row for row in current}
            return (len(by_id) == len(current)
                    and {str(row['id']) for row in expected} == set(by_id)
                    and all(_guarded_field_equal(field.child, by_id[str(row['id'])], row) for row in expected))
        return all(_guarded_field_equal(field.child, c, e) for c, e in zip(current, expected))
    if isinstance(field, drf.Serializer):
        if not (isinstance(current, dict) and isinstance(expected, dict)):
            return False
        # The query tool names a foreign key by its column (quote_id), the serializer by
        # its field (quote).
        expected = {
            key[:-3] if (key.endswith('_id') and key not in current and key[:-3] not in expected
                         and isinstance(field.fields.get(key[:-3]), drf.RelatedField)) else key: value
            for key, value in expected.items()
            # It also returns row timestamps that some nested serializers do not have.
            if not (key in ('created_at', 'updated_at') and key not in field.fields)
        }
        # The query tool omits a nested row's link back to its parent and
        # read-only fields. Every writable value must still be present and equal.
        omitted = set(current) - set(expected)
        if set(expected) - set(current) or any(
            not (isinstance(field.fields.get(k), drf.RelatedField) or getattr(field.fields.get(k), 'read_only', False))
            for k in omitted
        ):
            return False
        return all(_guarded_field_equal(field.fields.get(k), current[k], expected[k]) for k in expected)
    if current is None or expected is None:
        return current is None and expected is None
    if isinstance(field, (drf.DecimalField, drf.FloatField, drf.IntegerField)):
        if isinstance(current, bool) or isinstance(expected, bool):
            return False
        if not isinstance(current, (str, int, float)) or not isinstance(expected, (str, int, float)):
            return False
        try:
            return Decimal(str(current)) == Decimal(str(expected))
        except InvalidOperation:
            return False
    if isinstance(field, drf.DateTimeField):
        left, right = _guarded_version(current), _guarded_version(expected)
        return left is not None and left == right
    return _strict_json_equal(current, expected)


def _guarded_json_object(raw):
    """Parse a guarded payload without accepting duplicate keys or non-finite values."""
    def reject_constant(value):
        raise ValueError(f'non-finite JSON value: {value}')

    def reject_duplicates(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError('duplicate JSON key')
            result[key] = value
        return result

    value = _json.loads(raw, parse_constant=reject_constant, object_pairs_hook=reject_duplicates)
    if not isinstance(value, dict):
        raise ValueError('JSON object required')
    return value


def _guarded_version(value):
    """Normalize an RFC3339 timestamp, rejecting naive or malformed values."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + '+00:00' if value.endswith('Z') else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def takes_deal_out_of_new_business(fields):
    """Whether a patch closes a deal, marks it as a second copy, or moves it to renewals or prospecting.

    Each of these changes the open, won and lost figures, so an agent needs a person's word for
    all of them, not only for Won and Lost.
    """
    return (fields.get('stage') in Opportunity.CLOSED_STAGES
            or 'duplicate_of' in fields
            or fields.get('lost_reason') == Opportunity.DUPLICATE
            or fields.get('deal_kind') in Opportunity.SEPARATE_KINDS)


def _guarded_commercial_authorization(collection, record_id, fields, raw):
    """Require an exact user-authorization binding for commercial closures."""
    sensitive = collection == 'opportunity' and (
        bool({'expected_value', 'currency', 'probability'} & set(fields))
        or takes_deal_out_of_new_business(fields)
    )
    if not sensitive:
        return None

    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Commercial opportunity update requires explicit authorization context.'
    if not context:
        return 'Commercial opportunity update requires explicit authorization context.'
    if context.get('kind') == 'explicit_user_instruction':
        return _guarded_instruction_authorization(record_id, fields, context)

    required = {'kind', 'source_thread_id', 'record_id', 'authorized_changes'}
    if set(context) != required:
        return 'Commercial authorization context must contain exactly the required fields.'
    if context.get('kind') != 'explicit_user_commercial':
        return 'Commercial authorization kind is invalid.'
    if not isinstance(context.get('source_thread_id'), str) or not context['source_thread_id'].strip():
        return 'Commercial authorization requires a source thread ID.'
    if context.get('record_id') != str(record_id):
        return 'Commercial authorization is bound to a different record.'
    authorized_changes = context.get('authorized_changes')
    if not isinstance(authorized_changes, dict) or authorized_changes != fields:
        return 'Commercial authorization does not exactly match the requested patch.'
    if any(not _guarded_scalar(value) for value in authorized_changes.values()):
        return 'Commercial authorization values must be finite JSON scalars or null.'
    return None


def _guarded_instruction_authorization(record_id, fields, context):
    """Bind a final-status or issued-price change to a named person's instruction."""
    if set(context) != {'kind', 'requested_by', 'source_reference', 'record_id', 'authorized_changes'}:
        return 'Instruction context must contain exactly kind, requested_by, source_reference, record_id and authorized_changes.'
    if context.get('requested_by') not in _GUARDED_INSTRUCTION_REQUESTERS:
        return 'Instruction requested_by must be norbert, nikki, lyra or theo.'
    source = context.get('source_reference')
    if (not isinstance(source, str) or not 1 <= len(source) <= 512
            or source.strip() != source or not source.isprintable()):
        return 'Instruction requires a valid source_reference.'
    if context.get('record_id') != str(record_id):
        return 'Instruction is bound to a different record.'
    if not _strict_json_equal(context.get('authorized_changes'), fields):
        return 'Instruction authorized_changes does not exactly match the requested patch.'
    return None


def _guarded_identity_correction_authorization(collection, record_id, fields, raw):
    """Bind a company or contact identity correction to Cira and its source."""
    user = _agent_gate._current_user()
    if user is None or str(getattr(user, 'username', '')).casefold() != 'cira':
        return 'Company/contact correction requires an authenticated Cira writer.', None
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Company/contact correction requires explicit source context.', None
    if not context:
        return 'Company/contact correction requires explicit source context.', None
    required = {'kind', 'requested_by', 'source_reference', 'record_id', 'authorized_changes'}
    expected_kind = {
        'company': 'explicit_source_company_correction',
        'contact': 'explicit_source_contact_correction',
    }[collection]
    if collection == 'contact':
        required.add('company_id')
    if set(context) != required or context.get('kind') != expected_kind:
        return 'Company/contact correction source context is invalid.', None
    if context.get('requested_by') not in _GUARDED_INSTRUCTION_REQUESTERS:
        return 'Company/contact correction requester is invalid.', None
    source = context.get('source_reference')
    if (not isinstance(source, str) or not 1 <= len(source) <= 512
            or source.strip() != source or not source.isprintable()):
        return 'Company/contact correction requires a valid source reference.', None
    if context.get('record_id') != str(record_id):
        return 'Company/contact correction is bound to a different record.', None
    if not _strict_json_equal(context.get('authorized_changes'), fields):
        return 'Company/contact correction does not exactly match the requested patch.', None
    if collection == 'contact' and (
            not isinstance(context.get('company_id'), str)
            or not context['company_id'].strip()):
        return 'Contact correction requires a company binding.', None
    return None, context


def _guarded_contract_contact_authorization(record_id, fields, raw):
    """Bind a complete Draft-contract contact correction to its user source."""
    if set(fields) != _GUARDED_CONTRACT_CONTACT_FIELDS:
        return 'Contract contact correction must include name, title, and email only.'
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Contract contact correction requires explicit authorization context.'
    required = {'kind', 'source_reference', 'record_id', 'authorized_changes'}
    if set(context) != required or context.get('kind') != 'explicit_user_contract_contact':
        return 'Contract contact authorization context is invalid.'
    if not isinstance(context.get('source_reference'), str) or not context['source_reference'].strip():
        return 'Contract contact authorization requires a source reference.'
    if context.get('record_id') != str(record_id):
        return 'Contract contact authorization is bound to a different record.'
    if not _strict_json_equal(context.get('authorized_changes'), fields):
        return 'Contract contact authorization does not exactly match the requested patch.'
    return None


def _guarded_contract_service_item_authorization(record_id, fields, raw):
    """Require one source-bound, well-shaped Draft service-item replacement."""
    if set(fields) != _GUARDED_CONTRACT_SERVICE_ITEM_FIELDS:
        return 'Contract service-item correction must contain custom_service_items only.'
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Contract service-item correction requires explicit authorization context.'
    required = {'kind', 'source_reference', 'record_id', 'authorized_changes'}
    if set(context) != required or context.get('kind') != 'explicit_user_contract_service_items':
        return 'Contract service-item authorization context is invalid.'
    if not isinstance(context.get('source_reference'), str) or not context['source_reference'].strip():
        return 'Contract service-item authorization requires a source reference.'
    if context.get('record_id') != str(record_id):
        return 'Contract service-item authorization is bound to a different record.'
    if not _strict_json_equal(context.get('authorized_changes'), fields):
        return 'Contract service-item authorization does not exactly match the requested patch.'
    items = fields['custom_service_items']
    if not isinstance(items, list) or any(
        not isinstance(item, dict)
        or set(item) != {'name', 'description'}
        or not all(isinstance(item[key], str) for key in ('name', 'description'))
        or not (item['name'].strip() or item['description'].strip())
        for item in items
    ):
        return 'Contract service items must be an array of non-empty name/description objects.'
    return None


def _guarded_contract_send_authorization(record_id, fields, before, expected_version, raw):
    """Authorize exact Sent/date bookkeeping with a signed or Premier receipt.

    The signed route independently verifies Theo's protected attestation at
    the CRM boundary. It does not itself query Gmail, Chat, or frozen PDFs.
    Return (error, verified_signed_receipt_or_none).
    """
    if set(fields) != _GUARDED_CONTRACT_SEND_FIELDS:
        return 'Contract send bookkeeping must contain status and sent_date only.', None
    if fields.get('status') != 'Sent':
        return 'Contract send bookkeeping can only record Sent status.', None
    sent_date = fields.get('sent_date')
    if not isinstance(sent_date, str):
        return 'Contract send bookkeeping requires an ISO calendar sent_date.', None
    try:
        if date.fromisoformat(sent_date).isoformat() != sent_date:
            raise ValueError('non-canonical date')
    except ValueError:
        return 'Contract send bookkeeping requires an ISO calendar sent_date.', None
    if not _strict_json_equal(before, {'status': 'Draft', 'sent_date': None}):
        return 'Contract send bookkeeping requires exact Draft/null before values.', None
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Contract send bookkeeping requires verified authorization context.', None
    if context.get('kind') == 'signed_contract_send_bookkeeping':
        try:
            verified = verify_signed_contract_send_context(
                context, record_id=record_id, fields=fields, before=before,
                expected_version=expected_version,
            )
        except ReceiptVerificationError as exc:
            return str(exc), None
        return None, verified
    if context.get('kind') == 'attested_contract_send_bookkeeping':
        # Contracts Lyra sends from norbert@, attested by the quote attestor.
        try:
            verified = verify_attested_contract_send_context(
                context, record_id=record_id, fields=fields, before=before,
                expected_version=expected_version,
            )
        except QuoteReceiptVerificationError as exc:
            return str(exc), None
        return None, verified

    # Historical one-record recovery remains pinned and cannot authorize a new
    # contract. Its root receipt was independently checked by Cira at the time.
    pinned = _PREMIER_SEND_BOOKKEEPING
    if (str(record_id) != pinned['record_id']
            or _guarded_version(expected_version) != _guarded_version(pinned['expected_version'])
            or not _strict_json_equal(before, pinned['before'])
            or not _strict_json_equal(fields, pinned['patch'])):
        return 'Contract send bookkeeping is not the approved Premier recovery.', None
    if not isinstance(pinned['verified_receipt_sha256'], str) or not re.fullmatch(
        r'[0-9a-f]{64}', pinned['verified_receipt_sha256']
    ):
        return 'Contract send bookkeeping operator receipt is not configured.', None
    required = {
        'kind', 'source_reference', 'record_id', 'authorized_changes',
        'verified_receipt_sha256', 'contract_number',
    }
    if set(context) != required or context.get('kind') != 'verified_contract_send_bookkeeping':
        return 'Contract send bookkeeping authorization context is invalid.', None
    if not isinstance(context.get('source_reference'), str) or not context['source_reference'].strip():
        return 'Contract send bookkeeping requires a source reference.', None
    if context.get('record_id') != str(record_id):
        return 'Contract send bookkeeping is bound to a different record.', None
    if not _strict_json_equal(context.get('authorized_changes'), fields):
        return 'Contract send bookkeeping authorization does not match the patch.', None
    if not isinstance(context.get('verified_receipt_sha256'), str) or not re.fullmatch(
        r'[0-9a-f]{64}', context['verified_receipt_sha256']
    ) or context['verified_receipt_sha256'] != pinned['verified_receipt_sha256']:
        return 'Contract send bookkeeping requires a verified receipt digest.', None
    if not isinstance(context.get('contract_number'), str) or not re.fullmatch(
        r'(?:HK|TH)-CT[0-9]{5,}', context['contract_number']
    ) or context['contract_number'] != pinned['contract_number']:
        return 'Contract send bookkeeping requires an existing final contract number.', None
    return None, None


def _guarded_quote_send_authorization(record_id, fields, before, expected_version, raw):
    """Authorize exact quote Sent/date bookkeeping with a quote-attestor signed receipt.

    Return (error, verified_signed_receipt_or_none). There is no unsigned or
    pinned-recovery route for quotes.
    """
    if set(fields) != _GUARDED_QUOTE_SEND_FIELDS:
        return 'Quote send bookkeeping must contain status and sent_date only.', None
    if fields.get('status') != 'Sent':
        return 'Quote send bookkeeping can only record Sent status.', None
    if not _strict_json_equal(before, {'status': 'Draft', 'sent_date': None}):
        return 'Quote send bookkeeping requires exact Draft/null before values.', None
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Quote send bookkeeping requires a signed send receipt.', None
    try:
        verified = verify_signed_quote_send_context(
            context, record_id=record_id, fields=fields, before=before,
            expected_version=expected_version,
        )
    except QuoteReceiptVerificationError as exc:
        return str(exc), None
    return None, verified

# Exact one-record recovery manifest. This is not a general preamble correction lane.
_CONTRACT_LAYOUT_CORRECTION_MANIFEST = {
    'record_id': '274ed1cd-68c5-4704-b19a-4f5b447e414f',
    'contract_number': 'DRAFT-0181',
    'company_id': '4de3d344-b9c3-44be-a09a-246d4ed2b2c8',
    'template_id': 11,
    'template_sha256': 'b3cbe50d9cdec601c07cf28223abf4464495dc75941700fa5701a2ceac02799d',
    'prior_pdf_sha256': '4d6ac2db54809301b4c584a3eb9d11aa5d8f678a3a59bb642dddda2668fc5315',
    'source_reference': 'codex:01a03892-f87f-7020-bd03-8126cfa6df4b:01a0d798-3c6d-7fd1-b6a4-89b779bea0fa',
}
_CONTRACT_LAYOUT_CORRECTION_TRANSFORMS = (
    ('{{signature_blocks}}', '{{signature_blocks_hotel_2_witness_4}}'),
    ('{{client_signatory_title}}', '{{contact_title}}'),
    ("[Enter Workman's Comp #]", 'Not applicable (remote service)'),
)
def _contract_layout_correction_body(template_content):
    """Return the only permitted body for the pinned one-record recovery."""
    if not isinstance(template_content, str):
        return None
    manifest = _CONTRACT_LAYOUT_CORRECTION_MANIFEST
    if hashlib.sha256(template_content.encode('utf-8')).hexdigest() != manifest['template_sha256']:
        return None
    corrected = template_content
    for source, replacement in _CONTRACT_LAYOUT_CORRECTION_TRANSFORMS:
        if corrected.count(source) != 1:
            return None
        corrected = corrected.replace(source, replacement, 1)
    return corrected
def _guarded_contract_layout_correction_authorization(record_id, fields, before, raw):
    """Authorize only the pinned, Cira-originated layout recovery envelope."""
    manifest = _CONTRACT_LAYOUT_CORRECTION_MANIFEST
    if str(record_id) != manifest['record_id']:
        return 'Contract layout correction is not the approved recovery.'
    if not _strict_json_equal(before, {'preamble_custom': ''}):
        return 'Contract layout correction requires an empty preamble before value.'
    if set(fields) != {'preamble_custom'} or not isinstance(fields.get('preamble_custom'), str):
        return 'Contract layout correction may replace preamble_custom only.'
    user = _agent_gate._current_user()
    if user is None or str(getattr(user, 'username', '')).casefold() != 'cira':
        return 'Contract layout correction requires an authenticated Cira writer.'
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Contract layout correction requires explicit authorization context.'
    required = {'kind', 'source_reference', 'record_id', 'authorized_changes'}
    if set(context) != required or context.get('kind') != 'contract_layout_correction':
        return 'Contract layout correction authorization context is invalid.'
    if context.get('source_reference') != manifest['source_reference']:
        return 'Contract layout correction source reference is not the approved recovery.'
    if context.get('record_id') != manifest['record_id']:
        return 'Contract layout correction authorization is bound to a different record.'
    if not _strict_json_equal(context.get('authorized_changes'), fields):
        return 'Contract layout correction authorization does not exactly match the requested patch.'
    return None


def _guarded_contract_date_authorization(fields, raw):
    """Accept provenance for a bounded Sent-but-unsigned date correction.

    Cira authenticates the writer and verifies the sender before forwarding;
    this context records that source, not a new owner-approval requirement.
    """
    date_fields = set(fields) & _GUARDED_CONTRACT_DATE_FIELDS
    if not date_fields:
        return 'Contract date correction must change start_date or end_date.', None
    if set(fields) & _GUARDED_CONTRACT_DATE_LANE_EXCLUDED:
        return ('Contract date correction cannot change status, send bookkeeping, '
                'contract number, company or price fields.'), None
    try:
        context = _guarded_json_object(raw)
    except (TypeError, ValueError, _json.JSONDecodeError):
        return 'Contract date correction requires structured source context.', None
    if set(context) != {'kind', 'requested_by', 'source_reference', 'reason'}:
        return 'Contract date correction source context has unexpected fields.', None
    if context.get('kind') != 'routine_contract_date_correction':
        return 'Contract date correction source kind is invalid.', None
    if (not isinstance(context.get('requested_by'), str)
            or context['requested_by'] not in {'norbert', 'lyra', 'theo'}):
        return 'Contract date correction requester is invalid.', None
    for name, limit in (('source_reference', 512), ('reason', 1000)):
        value = context.get(name)
        if (not isinstance(value, str) or not 1 <= len(value) <= limit
                or value.strip() != value or not value.isprintable()):
            return f'Contract date correction {name} is invalid.', None
    for value in (fields[key] for key in date_fields):
        if not isinstance(value, str):
            return 'Contract date correction requires ISO calendar dates.', None
        try:
            if date.fromisoformat(value).isoformat() != value:
                raise ValueError('non-canonical date')
        except ValueError:
            return 'Contract date correction requires ISO calendar dates.', None
    return None, context


@mcp_server.tool()
def create_record(collection: str, data: str) -> str:
    """Create a new record in a CRM collection.

    Args:
        collection: Collection name (company, contact, contract, invoice, quote,
                    opportunity, task, zone, clienttechdetail, device, ticket, kbarticle,
                    quotelineitem, contractlineitem, servicelocation, invoicelineitem,
                    contracttemplate)
        data: JSON string with field values. Use query_data_collections to check
              field names and valid choices first.

    Returns: JSON with the created record's id and key fields, or validation errors.
    """
    if collection not in _COLLECTION_MAP:
        return f"Error: Unknown collection '{collection}'. Valid: {', '.join(sorted(_COLLECTION_MAP))}"
    _agent_gate.observe(tool='create_record', verb='create', collection=collection, data=data)
    refusal = _configuration_write_refusal(collection, 'POST')
    if refusal:
        return refusal

    try:
        fields = _json.loads(data)
    except _json.JSONDecodeError as e:
        return f"Error: Invalid JSON — {e}"

    if collection == 'quote' and isinstance(fields, dict) and (
        fields.get('status') == 'Sent' or 'sent_date' in fields
    ):
        return _json.dumps({
            'created': False,
            'error': 'Quotes are created as Draft; record Sent through the signed quote-send receipt path.',
        })

    model, serializer_path = _COLLECTION_MAP[collection]
    SerializerClass = _get_serializer_class(serializer_path)

    # Give the serializer the caller's request, as the REST views do, so
    # creator fields (created_by) are set from the authenticated caller.
    caller = _mcp_audit.caller()
    serializer = SerializerClass(
        data=fields, context={'request': _mcp_audit.current_request()} if caller else {},
    )
    _, dropped = _dropped_keys(serializer, fields)
    if collection == 'contract' and dropped:
        return _json.dumps({
            'created': False,
            'error': 'Contract fields were not writable; nothing was saved.',
            'ignored_keys': dropped,
        })
    if not serializer.is_valid():
        return f"Validation errors: {_json.dumps(serializer.errors)}"

    save_kwargs = {}
    if (caller and 'created_by' not in serializer.validated_data
            and any(f.name == 'created_by' for f in model._meta.concrete_fields)):
        save_kwargs['created_by'] = caller
    with transaction.atomic():
        instance = serializer.save(**save_kwargs)
        applied, _ = _dropped_keys(serializer, fields)
        _mcp_audit.record(
            'CREATE', model.__name__, instance.pk, tool='create_record',
            changes=_mcp_audit.created_fields(
                _mcp_audit.snapshot(SerializerClass, instance), applied, fields,
            ),
            extra={'collection': collection},
        )
    # Return a concise summary
    result = {'id': str(instance.id)}
    _add_lifecycle_note(result, serializer)
    for attr in ['name', 'contract_number', 'invoice_number', 'quote_number',
                 'ticket_number', 'article_number', 'title', 'email', 'subject']:
        if hasattr(instance, attr) and getattr(instance, attr):
            result[attr] = str(getattr(instance, attr))
    if collection in {'quote', 'contract', 'invoice'}:
        result['billing_entity'] = instance.billing_entity
        result['effective_billing_entity'] = instance.effective_billing_entity
    _, dropped = _dropped_keys(serializer, fields)
    if dropped:
        result['warning_ignored_keys'] = dropped
        result['warning'] = ('These keys were NOT saved (DRF drops non-writable keys silently). '
                             'Fix the key names and re-send if you intended to set them.')
    return _json.dumps(result)


@mcp_server.tool()
def update_record(
    collection: str,
    id: str,
    data: str,
    expected_version: str = '',
    expected_values: str = '{}',
    authorization_context: str = '{}',
) -> str:
    """Update an existing record in a CRM collection.

    Args:
        collection: Collection name (same options as create_record)
        id: UUID of the record to update
        data: JSON string with fields to update (partial update — only include
              fields you want to change). For an atomic full replacement of a
              contract's service locations, include replace_service_locations=true,
              the complete intended service_locations array, the ids of rows to
              delete in remove_service_location_ids, and matching pricing fields in
              this one update. A replacement that would drop a row not listed in
              remove_service_location_ids is refused. Without the replace flag,
              omitted locations are preserved.
        expected_version: Exact current serializer `updated_at` for an
              optimistic-concurrency (guarded) update. Supplying it requires
              expected_values. A guarded update may change any writable field
              the plain update accepts; a stale version or changed before-value
              saves nothing. Guarded updates never move a record to another
              company or patch a document number.
        expected_values: JSON object with the currently observed values for
              exactly the fields in data (finite JSON; nested arrays/objects
              compared exactly; null for a write-only switch such as
              replace_service_locations).
        authorization_context: JSON object, '{}' for an ordinary update. Needed
              only for these cases, each bound to record_id and an
              authorized_changes object exactly equal to data:
              - kind=explicit_user_instruction (requested_by norbert, nikki,
                lyra or theo; source_reference) for a final status (contract
                Renewed/Expired/Cancelled, quote Accepted/Rejected/Expired,
                invoice Cancelled/Refunded; Paid cannot be set) and for price or issuer fields
                on a Sent or Active contract. It also satisfies opportunity
                value/currency/probability, Won/Lost, duplicate_of, lost_reason
                duplicate and deal_kind renewal or prospecting, which otherwise
                use kind=explicit_user_commercial with source_thread_id.
                (Mark a duplicate with stage Lost, lost_reason duplicate and
                duplicate_of in one update.)
              - Recording Sent (status=Sent plus sent_date only, Draft/null
                before): kind=signed_contract_send_bookkeeping or
                signed_quote_send_bookkeeping with the root-signed receipt, or
                the pinned Premier kind=verified_contract_send_bookkeeping.
              - start_date/end_date on a Sent unsigned contract:
                kind=routine_contract_date_correction with requested_by,
                source_reference and reason. The same patch may also change
                ordinary wording fields such as custom_terms, but not status,
                sent_date, number, company or price fields.
              Optional named lanes that add their own checks and audit:
              explicit_source_company_correction / explicit_source_contact_correction,
              explicit_user_contract_contact, explicit_user_contract_service_items,
              and the pinned contract_layout_correction.
              This tool never sends email.

    Returns: JSON with updated fields, or validation errors.
    """
    if collection not in _COLLECTION_MAP:
        return f"Error: Unknown collection '{collection}'. Valid: {', '.join(sorted(_COLLECTION_MAP))}"
    _agent_gate.observe(tool='update_record', verb='update', collection=collection, record_id=id,
                        data=data, expected_version=expected_version, expected_values=expected_values,
                        authorization_context=authorization_context)
    refusal = _configuration_write_refusal(collection, 'PATCH') or _case_refusal(collection, id, data)
    if refusal:
        return refusal

    # The original three-argument API remains deliberately unchanged. The
    # optimistic path is opt-in: the same writes plus a version and
    # before-value check, with the exceptions described in the docstring.
    guarded = bool(expected_version) or expected_values != '{}'
    # The generic three-argument MCP path must not bypass the signed receipt
    # boundary for Sent/date bookkeeping. Other contract operations retain
    # their existing behavior.
    if collection == 'contract' and not guarded:
        try:
            unguarded_fields = _guarded_json_object(data)
        except (TypeError, ValueError, _json.JSONDecodeError):
            unguarded_fields = {}
        if unguarded_fields.get('status') == 'Sent' or 'sent_date' in unguarded_fields:
            return _json.dumps({
                'updated': False, 'id': str(id),
                'error': 'Contract status/date MCP changes require guarded send authorization.',
            })
    if collection == 'quote' and not guarded:
        try:
            unguarded_fields = _guarded_json_object(data)
        except (TypeError, ValueError, _json.JSONDecodeError):
            unguarded_fields = {}
        if unguarded_fields.get('status') == 'Sent' or 'sent_date' in unguarded_fields:
            return _json.dumps({
                'updated': False, 'id': str(id),
                'error': 'Quote status/date MCP changes require guarded send authorization.',
            })
    signed_send_receipt = None
    signed_quote_receipt = None
    contract_date_context = None
    contract_layout_correction = False
    identity_correction_context = None
    if guarded:
        try:
            fields = _guarded_json_object(data)
        except (TypeError, ValueError, _json.JSONDecodeError):
            return _json.dumps({'updated': False, 'id': str(id), 'error': 'Guarded patch must be a non-empty JSON object.'})
        if not fields:
            return _json.dumps({'updated': False, 'id': str(id), 'error': 'Guarded patch must be a non-empty JSON object.'})
        if not isinstance(expected_version, str) or not expected_version:
            return _json.dumps({'updated': False, 'id': str(id), 'error': 'Guarded update requires a non-empty expected_version.'})
        try:
            before = _guarded_json_object(expected_values)
        except (TypeError, ValueError, _json.JSONDecodeError):
            return _json.dumps({'updated': False, 'id': str(id), 'error': 'Guarded expected_values must be a JSON object.'})
        # A write-only switch (replace_service_locations) has no stored value
        # to lock, so it may be absent from expected_values or carry anything.
        write_only_keys = _write_only_fields(collection)
        if set(before) - write_only_keys != set(fields) - write_only_keys:
            return _json.dumps({'updated': False, 'id': str(id), 'error': 'Guarded expected_values keys must exactly match patch keys.'})
        if any(not _guarded_json_value(value) for value in fields.values()) or any(
            not _guarded_json_value(value) for value in before.values()
        ):
            return _json.dumps({'updated': False, 'id': str(id), 'error': 'Guarded values must be finite JSON values.'})
        def refuse(message):
            return _json.dumps({'updated': False, 'id': str(id), 'error': message})

        try:
            context = _guarded_json_object(authorization_context)
        except (TypeError, ValueError, _json.JSONDecodeError):
            return refuse('Guarded authorization_context must be a JSON object; nothing was saved.')
        context_kind = context.get('kind') if context else None
        if context:
            if context_kind not in _GUARDED_CONTEXT_COLLECTIONS:
                return refuse('Unknown authorization_context kind; nothing was saved.')
            allowed_collections = _GUARDED_CONTEXT_COLLECTIONS[context_kind]
            if allowed_collections is not None and collection not in allowed_collections:
                return refuse(f'authorization_context kind {context_kind} does not apply to {collection}; nothing was saved.')

        if collection != 'company' and 'company' in fields:
            return refuse('A guarded update cannot move a record to another company; nothing was saved.')
        if set(fields) & _GUARDED_DOCUMENT_NUMBER_FIELDS:
            return refuse('Document numbers are issued by the CRM and cannot be patched; nothing was saved.')

        # Recording Sent keeps its receipt-verified bookkeeping lanes.
        send_bookkeeping = collection in ('contract', 'quote') and (
            fields.get('status') == 'Sent' or 'sent_date' in fields
        )
        if context_kind in _GUARDED_SEND_CONTEXT_KINDS and not send_bookkeeping:
            return refuse('Send bookkeeping context requires a status Sent and sent_date patch; nothing was saved.')
        if collection == 'contract' and send_bookkeeping:
            authorization_error, signed_send_receipt = _guarded_contract_send_authorization(
                id, fields, before, expected_version, authorization_context,
            )
            if authorization_error:
                return refuse(authorization_error)
        if collection == 'quote' and send_bookkeeping:
            authorization_error, signed_quote_receipt = _guarded_quote_send_authorization(
                id, fields, before, expected_version, authorization_context,
            )
            if authorization_error:
                return refuse(authorization_error)

        # Dedicated correction lanes apply only when the caller names them.
        contract_layout_correction = context_kind == 'contract_layout_correction'
        if contract_layout_correction:
            authorization_error = _guarded_contract_layout_correction_authorization(
                id, fields, before, authorization_context,
            )
            if authorization_error:
                return refuse(authorization_error)
        if context_kind in ('explicit_source_company_correction', 'explicit_source_contact_correction'):
            if collection == 'company' and not set(fields).issubset(_GUARDED_COMPANY_CORRECTION_FIELDS):
                return refuse('Company identity correction may change name, legal, tax, address, phone and email fields only; nothing was saved.')
            if collection == 'contact' and not set(fields).issubset(_GUARDED_CONTACT_IDENTITY_FIELDS):
                return refuse('Contact identity correction cannot include other fields.')
            authorization_error, identity_correction_context = (
                _guarded_identity_correction_authorization(
                    collection, id, fields, authorization_context,
                )
            )
            if authorization_error:
                return refuse(authorization_error)
        contract_contact_correction = context_kind == 'explicit_user_contract_contact'
        if contract_contact_correction:
            authorization_error = _guarded_contract_contact_authorization(
                id, fields, authorization_context,
            )
            if authorization_error:
                return refuse(authorization_error)
        service_item_correction = context_kind == 'explicit_user_contract_service_items'
        if service_item_correction:
            authorization_error = _guarded_contract_service_item_authorization(
                id, fields, authorization_context,
            )
            if authorization_error:
                return refuse(authorization_error)
        if context_kind == 'routine_contract_date_correction':
            authorization_error, contract_date_context = _guarded_contract_date_authorization(
                fields, authorization_context,
            )
            if authorization_error:
                return refuse(authorization_error)

        # Won/Lost and opportunity value keep their commercial binding.
        authorization_error = _guarded_commercial_authorization(
            collection, id, fields, authorization_context,
        )
        if authorization_error:
            return refuse(authorization_error)

        # A final status needs a named person's instruction for this exact patch.
        instruction_context = context if context_kind == 'explicit_user_instruction' else None
        if instruction_context:
            authorization_error = _guarded_instruction_authorization(id, fields, instruction_context)
            if authorization_error:
                return refuse(authorization_error)
        if (fields.get('status') in _GUARDED_TERMINAL_STATUSES.get(collection, ())
                and not instruction_context):
            return refuse(
                f"Changing a {collection} to {fields['status']} requires an explicit_user_instruction "
                'authorization_context; nothing was saved.'
            )
    else:
        try:
            fields = _json.loads(data)
        except _json.JSONDecodeError as e:
            return f"Error: Invalid JSON — {e}"

    model, serializer_path = _COLLECTION_MAP[collection]

    if guarded:
        SerializerClass = _get_serializer_class(serializer_path)
        with transaction.atomic():
            try:
                instance = model.objects.select_for_update().get(id=id)
            except model.DoesNotExist:
                return f"Error: {collection} with ID '{id}' not found."

            if (identity_correction_context and collection == 'contact'
                    and identity_correction_context['company_id'] != str(instance.company_id)):
                return _json.dumps({
                    'updated': False, 'id': str(id),
                    'error': 'Contact correction is bound to a different company; nothing was saved.',
                })
            protected_before = None
            if identity_correction_context:
                # Keep every non-patch column fixed, including notification
                # preferences, company binding, commercial flags, and status.
                protected_before = {
                    field.attname: getattr(instance, field.attname)
                    for field in model._meta.concrete_fields
                    if field.name not in fields and field.name != 'updated_at'
                }

            contract_layout_identity = None
            if contract_layout_correction:
                manifest = _CONTRACT_LAYOUT_CORRECTION_MANIFEST
                if (str(instance.company_id) != manifest['company_id']
                        or instance.contract_number != manifest['contract_number']
                        or instance.status != 'Draft'
                        or instance.sent_date is not None
                        or instance.preamble_custom != ''
                        or instance.preamble_template_id != manifest['template_id']
                        or (instance.customer_signatory_name or '').strip()
                        or (instance.customer_signatory_title or '').strip()
                        or bool(instance.additional_customer_signatories)):
                    return _json.dumps({'updated': False, 'id': str(id), 'error': 'Contract layout correction preconditions no longer match; nothing was saved.'})
                if instance.contract_documents.filter(Q(is_signed=True) | Q(signed_date__isnull=False)).exists():
                    return _json.dumps({'updated': False, 'id': str(id), 'error': 'Signed contract document blocks layout correction; nothing was saved.'})
                try:
                    template = ContractTemplate.objects.select_for_update().get(
                        pk=manifest['template_id'], template_type='preamble',
                    )
                except ContractTemplate.DoesNotExist:
                    return _json.dumps({'updated': False, 'id': str(id), 'error': 'Pinned contract template is unavailable; nothing was saved.'})
                expected_layout_body = _contract_layout_correction_body(template.content)
                if expected_layout_body is None or fields['preamble_custom'] != expected_layout_body:
                    return _json.dumps({'updated': False, 'id': str(id), 'error': 'Contract layout correction body does not match the pinned source transform; nothing was saved.'})
                contract_layout_identity = None

            if contract_date_context:
                if instance.status != 'Sent':
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract date correction requires Sent status; nothing was saved.',
                    })
                if instance.contract_documents.filter(
                    Q(is_signed=True) | Q(signed_date__isnull=False)
                ).exists():
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Signed contract document blocks routine date correction; nothing was saved.',
                    })
                start_date = date.fromisoformat(fields['start_date']) if 'start_date' in fields else instance.start_date
                end_date = date.fromisoformat(fields['end_date']) if 'end_date' in fields else instance.end_date
                if start_date is None or end_date is None or start_date > end_date:
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract date correction requires a complete ordered interval; nothing was saved.',
                    })
                original_identity = (instance.company_id, instance.contract_number, instance.status, instance.sent_date)

            if (collection == 'contract' and not contract_date_context
                    and set(fields) & _GUARDED_CONTRACT_DATE_FIELDS and instance.status == 'Sent'):
                return _json.dumps({
                    'updated': False, 'id': str(id),
                    'error': 'Sent-contract dates require routine_contract_date_correction authorization; nothing was saved.',
                })

            if (collection == 'contract' and set(fields) & _GUARDED_CONTRACT_PRICING_FIELDS
                    and instance.status in _GUARDED_PRICED_CONTRACT_STATUSES
                    and not instruction_context):
                return _json.dumps({
                    'updated': False, 'id': str(id),
                    'error': (f'Changing price or issuer fields on a {instance.status} contract requires an '
                              'explicit_user_instruction authorization_context; nothing was saved.'),
                })

            if contract_contact_correction:
                if instance.status != 'Draft':
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract contact correction requires Draft status; nothing was saved.',
                    })

            if service_item_correction:
                if instance.status != 'Draft':
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract service-item correction requires Draft status; nothing was saved.',
                    })

            if collection == 'contract' and send_bookkeeping:
                bound_number = (
                    signed_send_receipt['payload']['contract_number']
                    if signed_send_receipt else
                    _guarded_json_object(authorization_context)['contract_number']
                )
                if signed_send_receipt:
                    payload = signed_send_receipt['payload']
                    receipt_sha = signed_send_receipt['receipt_sha256']
                    uses = list(ContractSendReceiptUse.objects.select_for_update().filter(
                        Q(request_key=payload['request_key'])
                        | Q(nonce=payload['nonce'])
                        | Q(receipt_sha256=receipt_sha)
                    )[:3])
                    if uses:
                        same_use = len(uses) == 1 and all((
                            uses[0].contract_id == instance.pk,
                            uses[0].request_key == payload['request_key'],
                            str(uses[0].nonce) == payload['nonce'],
                            uses[0].receipt_sha256 == receipt_sha,
                            uses[0].key_id == payload['key_id'],
                            uses[0].contract_number == bound_number,
                            uses[0].sent_date.isoformat() == fields['sent_date'],
                            uses[0].before_version == expected_version,
                        ))
                        current = SerializerClass(instance).data
                        if same_use and all((
                            instance.status == 'Sent',
                            instance.sent_date is not None,
                            instance.sent_date is not None
                            and instance.sent_date.isoformat() == fields['sent_date'],
                            instance.contract_number == bound_number,
                            current.get('updated_at') == uses[0].after_version,
                        )):
                            return _json.dumps({
                                'updated': False, 'already_applied': True,
                                'id': str(id), 'applied': fields,
                                'contract_number': bound_number,
                                'receipt_sha256': receipt_sha,
                                'request_key': payload['request_key'],
                                'post_version': uses[0].after_version,
                            })
                        return _json.dumps({
                            'updated': False, 'id': str(id),
                            'error': 'Contract send receipt request, nonce, or state conflicts; nothing was saved.',
                        })
                if (instance.status != 'Draft' or instance.sent_date is not None
                        or instance.contract_number != bound_number):
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract send bookkeeping requires the same Draft/null record and final number; nothing was saved.',
                    })

            if signed_quote_receipt:
                quote_payload = signed_quote_receipt['payload']
                quote_receipt_sha = signed_quote_receipt['receipt_sha256']
                quote_number = quote_payload['quote_number']
                uses = list(QuoteSendReceiptUse.objects.select_for_update().filter(
                    Q(request_key=quote_payload['request_key'])
                    | Q(nonce=quote_payload['nonce'])
                    | Q(receipt_sha256=quote_receipt_sha)
                )[:3])
                if uses:
                    same_use = len(uses) == 1 and all((
                        uses[0].quote_id == instance.pk,
                        uses[0].request_key == quote_payload['request_key'],
                        str(uses[0].nonce) == quote_payload['nonce'],
                        uses[0].receipt_sha256 == quote_receipt_sha,
                        uses[0].key_id == quote_payload['key_id'],
                        uses[0].quote_number == quote_number,
                        uses[0].mailbox == quote_payload['mailbox'],
                        uses[0].sent_date.isoformat() == fields['sent_date'],
                        uses[0].before_version == expected_version,
                    ))
                    current = SerializerClass(instance).data
                    if same_use and all((
                        instance.status == 'Sent',
                        instance.sent_date is not None
                        and instance.sent_date.isoformat() == fields['sent_date'],
                        instance.quote_number == quote_number,
                        current.get('updated_at') == uses[0].after_version,
                    )):
                        return _json.dumps({
                            'updated': False, 'already_applied': True,
                            'id': str(id), 'applied': fields,
                            'quote_number': quote_number,
                            'receipt_sha256': quote_receipt_sha,
                            'request_key': quote_payload['request_key'],
                            'post_version': uses[0].after_version,
                        })
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Quote send receipt request, nonce, or state conflicts; nothing was saved.',
                    })
                if (instance.status != 'Draft' or instance.sent_date is not None
                        or instance.quote_number != quote_number):
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Quote send bookkeeping requires the same Draft/null record and number; nothing was saved.',
                    })

            current = SerializerClass(instance).data
            expected_instant = _guarded_version(expected_version)
            current_instant = _guarded_version(current.get('updated_at'))
            if expected_instant is None or current_instant is None or current_instant != expected_instant:
                return _json.dumps({
                    'updated': False, 'id': str(id), 'error': 'Stale expected_version; nothing was saved.',
                })
            # Compare plain JSON: nested serializers return list/dict subclasses
            # and UUID objects. Write-only switches are not part of the lock.
            current_fields = SerializerClass(instance).fields
            observed = _json.loads(_json.dumps(
                {key: current[key] for key in before if key in current}, default=str,
            ))
            if any(
                key not in observed
                or not _guarded_field_equal(current_fields.get(key), observed[key], before[key])
                for key in before if key not in write_only_keys
            ):
                return _json.dumps({
                    'updated': False, 'id': str(id), 'error': 'Expected values no longer match; nothing was saved.',
                })

            if contract_layout_correction:
                contract_layout_identity = {
                    key: value for key, value in current.items()
                    if key not in {'preamble_custom', 'updated_at'}
                }

            serializer = SerializerClass(instance, data=fields, partial=True)
            if contract_layout_correction:
                # The pinned body is an exact legal-source transform; do not let
                # the generic DRF CharField strip a deliberate terminal newline.
                serializer.fields['preamble_custom'].trim_whitespace = False
            applied, dropped = _dropped_keys(serializer, fields)
            # An allowlist is not a substitute for checking the actual current
            # serializer: a renamed/read-only field must fail closed, never drop.
            if dropped or set(applied) != set(fields):
                return _json.dumps({
                    'updated': False, 'id': str(id),
                    'error': 'Guarded patch contains non-writable fields; nothing was saved.',
                    'ignored_keys': dropped,
                })
            if not serializer.is_valid():
                return f"Validation errors: {_json.dumps(serializer.errors)}"
            if (contract_layout_correction
                    and serializer.validated_data.get('preamble_custom') != fields['preamble_custom']):
                return _json.dumps({
                    'updated': False, 'id': str(id),
                    'error': 'Contract layout correction body normalization is not permitted; nothing was saved.',
                })

            instance = serializer.save()
            identity_correction_audit = None
            identity_correction_readback = None
            if identity_correction_context:
                # A fresh DB row, not serializer.save()'s in-memory instance,
                # decides whether the exact patch and protected state persisted.
                instance = model.objects.get(id=id)
                identity_correction_readback = SerializerClass(instance).data
                if (not identity_correction_readback.get('updated_at')
                        or any(
                            key not in identity_correction_readback
                            or not _strict_json_equal(identity_correction_readback[key], value)
                            for key, value in fields.items()
                        )
                        or any(
                            getattr(instance, key) != value
                            for key, value in protected_before.items()
                        )):
                    transaction.set_rollback(True)
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Company/contact correction readback changed protected state; nothing was saved.',
                    })
                identity_correction_audit = AuditLog.objects.create(
                    action='UPDATE', model_name=model.__name__,
                    record_id=str(id), user=_agent_gate._current_user(),
                    changes={
                        key: {'before': before[key], 'after': identity_correction_readback[key]}
                        for key in fields
                    },
                    additional_data={
                        'kind': identity_correction_context['kind'],
                        'requested_by': identity_correction_context['requested_by'],
                        'source_reference': identity_correction_context['source_reference'],
                        'expected_version': expected_version,
                        'post_version': identity_correction_readback['updated_at'],
                    },
                )
            contract_layout_audit = None
            contract_layout_readback = None
            if contract_layout_correction:
                instance = model.objects.get(id=id)
                contract_layout_readback = SerializerClass(instance).data
                if (any(
                        key not in contract_layout_readback
                        or not _strict_json_equal(contract_layout_readback[key], value)
                        for key, value in contract_layout_identity.items()
                    ) or instance.preamble_custom != fields['preamble_custom']
                    or not contract_layout_readback.get('updated_at')
                    or instance.contract_documents.filter(
                        Q(is_signed=True) | Q(signed_date__isnull=False)
                    ).exists()):
                    transaction.set_rollback(True)
                    return _json.dumps({'updated': False, 'id': str(id), 'error': 'Contract layout correction readback changed protected state; nothing was saved.'})
                contract_layout_audit = AuditLog.objects.create(
                    action='UPDATE', model_name='Contract', record_id=str(id),
                    user=_agent_gate._current_user(),
                    changes={'preamble_custom': {
                        'before_sha256': hashlib.sha256(b'').hexdigest(),
                        'after_sha256': hashlib.sha256(fields['preamble_custom'].encode('utf-8')).hexdigest(),
                    }},
                    additional_data={
                        'kind': 'contract_layout_correction',
                        'source_reference': _CONTRACT_LAYOUT_CORRECTION_MANIFEST['source_reference'],
                        'template_id': _CONTRACT_LAYOUT_CORRECTION_MANIFEST['template_id'],
                        'template_sha256': _CONTRACT_LAYOUT_CORRECTION_MANIFEST['template_sha256'],
                        'prior_pdf_sha256': _CONTRACT_LAYOUT_CORRECTION_MANIFEST['prior_pdf_sha256'],
                        'expected_version': expected_version,
                        'post_version': contract_layout_readback['updated_at'],
                    },
                )
            if contract_date_context:
                # Read the persisted row independently before committing the
                # date change and its audit entry. No number, status, company,
                # or send bookkeeping may change as a side effect.
                instance = model.objects.get(id=id)
                readback = SerializerClass(instance).data
                if (original_identity != (
                    instance.company_id, instance.contract_number,
                    instance.status, instance.sent_date,
                ) or not readback.get('updated_at') or any(
                    readback.get(key) != value for key, value in fields.items()
                ) or instance.contract_documents.filter(
                    Q(is_signed=True) | Q(signed_date__isnull=False)
                ).exists()):
                    transaction.set_rollback(True)
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract date correction readback or signed state changed; nothing was saved.',
                    })
                audit = AuditLog.objects.create(
                    action='UPDATE', model_name='Contract', record_id=str(id),
                    user=_agent_gate._current_user(),
                    changes={
                        key: {'before': before[key], 'after': fields[key]}
                        for key in fields
                    },
                    additional_data={
                        'kind': contract_date_context['kind'],
                        'requested_by': contract_date_context['requested_by'],
                        'source_reference': contract_date_context['source_reference'],
                        'reason': contract_date_context['reason'],
                        'company_id': str(instance.company_id),
                        'contract_number': instance.contract_number,
                        'expected_version': expected_version,
                        'post_version': readback['updated_at'],
                    },
                )
            if collection == 'contract' and send_bookkeeping:
                if instance.contract_number != bound_number:
                    transaction.set_rollback(True)
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Contract number changed during send bookkeeping; nothing was saved.',
                    })
                if signed_send_receipt:
                    # Read the row back independently from the serializer before
                    # committing either the contract update or its unique ledger.
                    instance = model.objects.get(id=id)
                    readback = SerializerClass(instance).data
                    if not all((
                        instance.status == 'Sent',
                        instance.sent_date is not None,
                        instance.sent_date is not None
                        and instance.sent_date.isoformat() == fields['sent_date'],
                        instance.contract_number == bound_number,
                        readback.get('updated_at'),
                    )):
                        transaction.set_rollback(True)
                        return _json.dumps({
                            'updated': False, 'id': str(id),
                            'error': 'Contract send readback did not match; nothing was saved.',
                        })
                    payload = signed_send_receipt['payload']
                    try:
                        ContractSendReceiptUse.objects.create(
                            contract=instance,
                            request_key=payload['request_key'],
                            nonce=payload['nonce'],
                            receipt_sha256=signed_send_receipt['receipt_sha256'],
                            key_id=payload['key_id'],
                            contract_number=bound_number,
                            sent_date=instance.sent_date,
                            before_version=expected_version,
                            after_version=readback['updated_at'],
                        )
                    except IntegrityError:
                        transaction.set_rollback(True)
                        return _json.dumps({
                            'updated': False, 'id': str(id),
                            'error': 'Contract send receipt was used concurrently; nothing was saved.',
                        })
            if signed_quote_receipt:
                # Independent readback before committing the quote update and its
                # unique receipt ledger row (same transaction).
                instance = model.objects.get(id=id)
                readback = SerializerClass(instance).data
                if not all((
                    instance.status == 'Sent',
                    instance.sent_date is not None
                    and instance.sent_date.isoformat() == fields['sent_date'],
                    instance.quote_number == signed_quote_receipt['payload']['quote_number'],
                    readback.get('updated_at'),
                )):
                    transaction.set_rollback(True)
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Quote send readback did not match; nothing was saved.',
                    })
                quote_payload = signed_quote_receipt['payload']
                try:
                    QuoteSendReceiptUse.objects.create(
                        quote=instance,
                        request_key=quote_payload['request_key'],
                        nonce=quote_payload['nonce'],
                        receipt_sha256=signed_quote_receipt['receipt_sha256'],
                        key_id=quote_payload['key_id'],
                        quote_number=quote_payload['quote_number'],
                        mailbox=quote_payload['mailbox'],
                        sent_date=instance.sent_date,
                        before_version=expected_version,
                        after_version=readback['updated_at'],
                    )
                except IntegrityError:
                    transaction.set_rollback(True)
                    return _json.dumps({
                        'updated': False, 'id': str(id),
                        'error': 'Quote send receipt was used concurrently; nothing was saved.',
                    })
            if not (identity_correction_context or contract_layout_correction or contract_date_context):
                # Every other guarded write records who changed what and on
                # whose instruction, so a broad writer stays traceable.
                instance = model.objects.get(id=id)
                post_version = SerializerClass(instance).data.get('updated_at')
                additional = {
                    'kind': context_kind or 'guarded_update',
                    'expected_version': expected_version,
                    'post_version': post_version,
                }
                if instruction_context:
                    additional.update({
                        'requested_by': instruction_context['requested_by'],
                        'source_reference': instruction_context['source_reference'],
                    })
                AuditLog.objects.create(
                    action='UPDATE', model_name=model.__name__, record_id=str(id),
                    user=_agent_gate._current_user(),
                    changes={key: {'before': before.get(key), 'after': fields[key]} for key in fields},
                    additional_data=additional,
                )
            persisted = {
                key: _persisted_field(collection, instance, serializer, key, fields)
                for key in applied
            }
            result = {'updated': True, 'id': str(id), 'applied': persisted}
            _add_lifecycle_note(result, serializer)
            if collection == 'contract' and send_bookkeeping:
                result['contract_number'] = instance.contract_number
                if signed_send_receipt:
                    result.update({
                        'receipt_sha256': signed_send_receipt['receipt_sha256'],
                        'request_key': signed_send_receipt['payload']['request_key'],
                        'post_version': readback['updated_at'],
                    })
            if contract_date_context:
                result.update({
                    'company_id': str(instance.company_id),
                    'contract_number': instance.contract_number,
                    'post_version': readback['updated_at'],
                    'audit_log_id': str(audit.pk),
                })
            if contract_layout_correction:
                result.update({
                    'contract_number': instance.contract_number,
                    'post_version': contract_layout_readback['updated_at'],
                    'audit_log_id': str(contract_layout_audit.pk),
                })
            if identity_correction_context:
                result.update({
                    'post_version': identity_correction_readback['updated_at'],
                    'audit_log_id': str(identity_correction_audit.pk),
                })
            return _json.dumps(result, default=str)

    try:
        instance = model.objects.get(id=id)
    except model.DoesNotExist:
        return f"Error: {collection} with ID '{id}' not found."

    if (collection == 'contract' and instance.status == 'Sent'
            and {'start_date', 'end_date'} & set(fields)):
        return _json.dumps({
            'updated': False, 'id': str(id),
            'error': 'Sent-contract dates require guarded correction authorization; nothing was saved.',
        })

    SerializerClass = _get_serializer_class(serializer_path)
    serializer = SerializerClass(instance, data=fields, partial=True)
    _, dropped = _dropped_keys(serializer, fields)
    if collection == 'contract' and dropped:
        return _json.dumps({
            'updated': False, 'id': str(id),
            'error': 'Contract fields were not writable; nothing was saved.',
            'ignored_keys': dropped,
        })
    if not serializer.is_valid():
        return f"Validation errors: {_json.dumps(serializer.errors)}"

    applied, dropped = _dropped_keys(serializer, fields)
    if not applied:
        # Nothing in the patch is writable -> refuse rather than fake success.
        return _json.dumps({
            'updated': False, 'id': str(id),
            'error': 'No writable fields in patch — nothing was saved.',
            'ignored_keys': dropped,
        })

    before_snapshot = _mcp_audit.snapshot(SerializerClass, instance)
    with transaction.atomic():
        instance = serializer.save()
        _mcp_audit.record(
            'UPDATE', model.__name__, instance.pk, tool='update_record',
            changes=_mcp_audit.diff(
                before_snapshot, _mcp_audit.snapshot(SerializerClass, instance),
            ),
            extra={'collection': collection, 'kind': 'unguarded_update'},
        )
    # Read-back so the caller can verify what was actually persisted.
    persisted = {
        key: _persisted_field(collection, instance, serializer, key, fields, keep_json=False)
        for key in applied
    }
    result = {'updated': True, 'id': str(id), 'applied': persisted}
    _add_lifecycle_note(result, serializer)
    if dropped:
        result['warning_ignored_keys'] = dropped
        result['warning'] = ('These keys were NOT saved (DRF drops non-writable keys silently). '
                             'Fix the key names and re-send if you intended to set them.')
    return _json.dumps(result, default=str)


@mcp_server.tool()
def get_commercial_document_context(collection: str, id: str) -> str:
    """Read a quote/contract/invoice and its precise writable tailoring fields.

    Side-effect-free: does not save, reserve a number, change status, or render.
    The returned record includes billing_entity (override) and
    effective_billing_entity (resolved issuer). A blank override follows the
    Company default; currency and customer country never choose the issuer.
    Use field names from writable_fields for an explicitly authorized change.
    Internal notes are CRM-only and are not customer-facing clauses.
    """
    if collection not in {'quote', 'contract', 'invoice'}:
        return _json.dumps({'error': 'collection must be quote, contract or invoice.'})
    model, serializer_path = _COLLECTION_MAP[collection]
    from django.core.exceptions import ValidationError
    try:
        instance = model.objects.select_related('company').get(id=id)
        serializer = _get_serializer_class(serializer_path)(instance)
        result = {
            'collection': collection,
            'record': serializer.data,
            'company_default_billing_entity': instance.company.billing_entity,
            'customer_country': instance.company.country,
            'writable_fields': sorted(
                name for name, field in serializer.fields.items() if not field.read_only
            ),
        }
        if collection == 'contract':
            from crm_app.services.document_context import contract_tailoring_context
            result['tailoring'] = contract_tailoring_context(instance)
        return _json.dumps(result, default=str)
    except model.DoesNotExist:
        return _json.dumps({'error': f"{collection} '{id}' not found."})
    except (TypeError, ValueError, ValidationError) as exc:
        return _json.dumps({'error': 'clarification_required', 'detail': str(exc)})


@mcp_server.tool()
def delete_record(collection: str, id: str) -> str:
    """Delete a record from a CRM collection. The delete is permanent.

    Refused for company, contact, contract, quote and invoice: deleting them erases
    customer history (a company takes its contacts, contracts, quotes and invoices with
    it). Instead use update_record:
      company  -> {"is_active": false}
      contact  -> {"is_active": false}
      contract -> {"status": "Cancelled"}
      quote    -> {"status": "Rejected"} (declined) or {"status": "Expired"}
      invoice  -> {"status": "Cancelled"}
    Contract templates and service locations have their own workflows (see the error).
    Line items (quotelineitem, contractlineitem, invoicelineitem) and the other
    collections can still be deleted.

    Args:
        collection: Collection name (same options as create_record)
        id: UUID of the record to delete

    Returns: Confirmation message or error.
    """
    from crm_app.services.delete_guards import mcp_delete_refusal

    if collection not in _COLLECTION_MAP:
        return f"Error: Unknown collection '{collection}'. Valid: {', '.join(sorted(_COLLECTION_MAP))}"
    _agent_gate.observe(tool='delete_record', verb='delete', collection=collection, record_id=id)
    refusal = mcp_delete_refusal(collection) or _case_refusal(collection, id)
    if refusal:
        return refusal
    if collection == 'contracttemplate':
        return (
            "Error: Generic contract-template deletion is blocked. "
            "Use the authenticated CRM template-management workflow for any approved retirement."
        )
    if collection == 'servicelocation':
        return (
            "Error: Standalone service-location deletion is blocked. "
            "Use a contract update with remove_service_location_ids (and, for a full "
            "replacement, replace_service_locations=true with the complete intended row list) "
            "so removal is explicit and pricing is revalidated atomically."
        )

    model, _ = _COLLECTION_MAP[collection]

    try:
        instance = model.objects.get(id=id)
    except model.DoesNotExist:
        return f"Error: {collection} with ID '{id}' not found."

    from crm_app.services.delete_guards import mcp_record_refusal
    refusal = mcp_record_refusal(instance, collection)  # the same rules as REST deletes
    if refusal:
        return refusal

    name = getattr(instance, 'name', None) or getattr(instance, 'contract_number', None) or str(id)
    deleted = _mcp_audit.summary(instance)
    with transaction.atomic():
        _total, cascade = instance.delete()
        _mcp_audit.record(
            'DELETE', model.__name__, deleted['id'], tool='delete_record',
            extra={'collection': collection, 'deleted': deleted, 'cascade': cascade},
        )
    return f"Deleted {collection} '{name}' ({id})."


@mcp_server.tool()
def renewal_book(year: int, month: int, currency: str = "") -> str:
    """The Renewal Book — every contract whose term ends in a given month (the CRM equivalent of a
    renewal-funnel month tab). Use this to see what is up for renewal, its status, and whether it
    has been renewed/paid — instead of the Google Sheets.

    Each row: corporate_group, company, country, end_date, zones, value, currency, product
    (Soundtrack/Beat Breeze), lifecycle_type, status, cancelled flag, auto_renew, billing_frequency,
    successor_contract + successor_status (via the renewed-from link), invoices_paid, outstanding_amount.
    Plus footer totals_by_product (contracts/zones/value) and totals_by_status.

    Args:
        year: e.g. 2026
        month: 1-12
        currency: optional 'USD' or 'THB' to match one funnel sheet; omit to see both.

    Returns: JSON {year, month, month_label, currency, count, totals_by_product, totals_by_status, rows}.
    """
    from crm_app.services.renewal_book_service import build_renewal_book
    try:
        data = build_renewal_book(year, month, currency or None)
    except (TypeError, ValueError) as e:
        return f"Error: {e}. Provide year and month (1-12), e.g. year=2026, month=9."
    return _json.dumps(data)


@mcp_server.tool()
def convert_quote_to_contract(quote_id: str, overrides_json: str = "") -> str:
    """Turn an accepted quote into a Draft contract: copies the terms + line items, derives the
    service locations, and links the quote. Idempotent — if the quote already has a (non-cancelled)
    contract, that one is returned and nothing new is created.

    Args:
        quote_id: the quote's UUID.
        overrides_json: optional JSON object with any of start_date, end_date,
            contract_duration_months, billing_frequency, property_name, notes, price_per_zone,
            customer_contact_name, customer_contact_title, customer_contact_email,
            billing_entity, payment_schedule, payment_custom, preamble_custom,
            activation_custom, custom_terms. Quote terms_conditions copy verbatim to
            payment_custom; explicit payment_schedule and issuer are preserved.
            Unsupported fields return a clarification error, never silent success.

    Returns: JSON with contract_id, contract_number, status, and a message. NOTE: the derived
    service-location product/zone mapping is best-effort — read them back and correct if needed.
    """
    from crm_app.models import Quote
    from crm_app.services.quote_conversion import convert_quote_to_contract as _convert
    _agent_gate.observe(tool='convert_quote_to_contract', verb='convert_quote', collection='quote',
                        record_id=quote_id, data=overrides_json)
    try:
        quote = Quote.objects.get(id=quote_id)
    except Quote.DoesNotExist:
        return f"Error: quote '{quote_id}' not found."
    overrides = {}
    if overrides_json:
        try:
            overrides = _json.loads(overrides_json)
        except _json.JSONDecodeError as e:
            return f"Error: invalid overrides_json — {e}"
    try:
        with transaction.atomic():
            contract, info = _convert(quote, overrides)
            if not info.get('already_existed'):
                created = {'company': contract.company_id, 'quote': quote.pk,
                           'contract_number': contract.contract_number, 'status': contract.status}
                if isinstance(overrides, dict):
                    created.update({key: getattr(contract, key, None) for key in overrides
                                    if key != 'contract_duration_months'})
                _mcp_audit.record(
                    'CREATE', 'Contract', contract.pk, tool='convert_quote_to_contract',
                    changes={key: {'old': None, 'new': value} for key, value in created.items()},
                    extra={'source_quote_id': str(quote.pk), 'source_quote_number': quote.quote_number,
                           'service_locations_derived': info.get('service_locations_derived')},
                )
    except (TypeError, ValueError) as exc:
        return _json.dumps({'error': 'clarification_required', 'detail': str(exc)})
    return _json.dumps({'contract_id': str(contract.id), 'contract_number': contract.contract_number,
                        'status': contract.status, **info})

# ============================================================
# Custom tools — PDF generation
# ============================================================


def _pdf_request_user():
    """Run the PDF viewsets as the MCP caller so their rows name who asked.

    Falls back to the old system user only when no caller can be resolved.
    """
    return _agent_gate._current_user() or _get_system_user()


def _pdf_response_payload(response, default_filename: str) -> str:
    """Shape a ViewSet PDF response into a JSON string with base64 content.

    Returns JSON with keys: filename, size, content_b64. Callers parse with
    json.loads and base64.b64decode(content_b64) to recover raw PDF bytes.
    """
    if response.status_code != 200:
        detail = getattr(response, 'data', None)
        if not isinstance(detail, dict):
            try:
                detail = json.loads(response.content)
            except (TypeError, ValueError, AttributeError):
                detail = None
        payload = dict(detail) if isinstance(detail, dict) else {}
        payload.setdefault('error', f'HTTP {response.status_code}')
        payload['status_code'] = response.status_code
        return json.dumps(payload, default=str)

    content_disp = response.get('Content-Disposition', '')
    filename = (
        content_disp.split('filename=')[-1].strip('"')
        if 'filename=' in content_disp
        else default_filename
    )
    return json.dumps({
        "filename": filename,
        "size": len(response.content),
        "content_b64": base64.b64encode(response.content).decode('ascii'),
    })


@mcp_server.tool()
def generate_contract_pdf(
    id: str, reserve_renewal_number: bool = False, expected_version: str = "",
    reserve_final_number: bool = False,
) -> str:
    """Generate a contract PDF by contract ID.

    Returns JSON string: {"filename": str, "size": int, "content_b64": str}.
    Parse with json.loads, then base64.b64decode(content_b64) for raw bytes.
    On failure returns {"error": "..."}.

    Cira's renewal review option: reserve_renewal_number=True requires the exact
    current contract updated_at in expected_version and an existing linked Draft
    renewal. Reserve its final number before rendering without changing status,
    sent_date, activation, or its predecessor. Retrying a numbered Draft reuses
    its number. Inspect the returned PDF and obtain Nikki's approval before any
    delivery; never change the approved PDF after approval.

    reserve_final_number=True does the same for any Draft contract, new or
    renewal: use it for the customer-ready PDF so the customer receives the
    permanent HK-CT/TH-CT number that the later Sent record keeps.

    A Sent contract that already has its HK-CT/TH-CT number (for example after
    a revision) renders through the same reserve_final_number=True call with
    the current expected_version: nothing is reserved and no field changes.
    A Sent contract without a final number, and Active, Renewed, Expired or
    Cancelled contracts, are refused. reserve_renewal_number stays Draft-only.
    """
    from django.test import RequestFactory
    from crm_app.models import Contract

    def render(contract):
        factory = RequestFactory()
        request = factory.get(f'/api/v1/contracts/{contract.id}/pdf/')
        request.user = _pdf_request_user()
        request._bmasia_suppress_pdf_activity = True
        viewset = ContractViewSet.as_view({'get': 'pdf'})
        return viewset(request, pk=contract.id)

    from django.core.exceptions import ValidationError
    from crm_app.services.contract_review import (
        ContractReviewError,
        generate_numbered_contract_review,
        generate_numbered_renewal_review,
    )

    if type(reserve_renewal_number) is not bool or type(reserve_final_number) is not bool:
        return json.dumps({"error": "reserve_renewal_number and reserve_final_number must be booleans."})
    if reserve_renewal_number or reserve_final_number:
        _agent_gate.observe(tool='generate_contract_pdf', verb='reserve_number', collection='contract',
                            record_id=id, expected_version=expected_version)
    try:
        if reserve_renewal_number:
            response, metadata = generate_numbered_renewal_review(id, expected_version, render)
            return json.dumps({**json.loads(_pdf_response_payload(response, f'contract_{id}.pdf')), **metadata})
        if reserve_final_number:
            response, metadata = generate_numbered_contract_review(id, expected_version, render)
            return json.dumps({**json.loads(_pdf_response_payload(response, f'contract_{id}.pdf')), **metadata})
        contract = Contract.objects.get(id=id)
        return _pdf_response_payload(render(contract), f'contract_{id}.pdf')
    except Contract.DoesNotExist:
        return json.dumps({"error": f"Contract with ID '{id}' not found."})
    except ContractReviewError as exc:
        return json.dumps({"error": str(exc)})
    except (ValidationError, ValueError):
        return json.dumps({"error": "Invalid contract ID or review version."})


@mcp_server.tool()
def generate_proforma_pdf(id: str) -> str:
    """Generate a PROFORMA INVOICE PDF for a contract by contract ID.

    Standalone advance-payment document for the renewal pack — clearly marked
    "not a tax invoice", creates NO Invoice record and touches no AR/tax data.
    The official tax invoice still issues on payment via the Invoice flow.

    Returns JSON string: {"filename": str, "size": int, "content_b64": str}.
    Parse with json.loads, then base64.b64decode(content_b64) for raw bytes.
    On failure returns {"error": "..."}.
    """
    from django.test import RequestFactory
    from crm_app.models import Contract

    try:
        Contract.objects.get(id=id)
    except Contract.DoesNotExist:
        return json.dumps({"error": f"Contract with ID '{id}' not found."})

    factory = RequestFactory()
    request = factory.get(f'/api/v1/contracts/{id}/proforma-pdf/')
    request.user = _pdf_request_user()

    viewset = ContractViewSet.as_view({'get': 'proforma_pdf'})
    response = viewset(request, pk=id)
    return _pdf_response_payload(response, f'proforma_{id}.pdf')


@mcp_server.tool()
def generate_quote_pdf(id: str) -> str:
    """Generate a quote PDF by quote ID.

    Returns JSON string: {"filename": str, "size": int, "content_b64": str}.
    Parse with json.loads, then base64.b64decode(content_b64) for raw bytes.
    On failure returns {"error": "..."}.
    """
    from django.test import RequestFactory
    from crm_app.models import Quote

    try:
        Quote.objects.get(id=id)
    except Quote.DoesNotExist:
        return json.dumps({"error": f"Quote with ID '{id}' not found."})

    factory = RequestFactory()
    request = factory.get(f'/api/v1/quotes/{id}/pdf/')
    request.user = _pdf_request_user()
    request._bmasia_suppress_pdf_activity = True

    viewset = QuoteViewSet.as_view({'get': 'pdf'})
    response = viewset(request, pk=id)
    return _pdf_response_payload(response, f'quote_{id}.pdf')


@mcp_server.tool()
def generate_invoice_pdf(id: str) -> str:
    """Generate an invoice PDF by invoice ID.

    Returns JSON string: {"filename": str, "size": int, "content_b64": str}.
    Parse with json.loads, then base64.b64decode(content_b64) for raw bytes.
    On failure returns {"error": "..."}.
    """
    from django.test import RequestFactory
    from crm_app.models import Invoice

    try:
        Invoice.objects.get(id=id)
    except Invoice.DoesNotExist:
        return json.dumps({"error": f"Invoice with ID '{id}' not found."})

    factory = RequestFactory()
    request = factory.get(f'/api/v1/invoices/{id}/pdf/')
    request.user = _pdf_request_user()
    request._bmasia_suppress_pdf_activity = True

    viewset = InvoiceViewSet.as_view({'get': 'pdf'})
    response = viewset(request, pk=id)
    return _pdf_response_payload(response, f'invoice_{id}.pdf')


def _get_system_user():
    """Get or create a system user for MCP tool operations."""
    from django.contrib.auth import get_user_model
    from types import SimpleNamespace

    User = get_user_model()
    try:
        return User.objects.filter(role='Admin').first() or User.objects.first()
    except Exception:
        # Return anonymous-like user for PDF generation
        return SimpleNamespace(is_authenticated=False, pk=None)


# ============================================================
# Activity log and review queue (agent_inbox app)
# ============================================================
# The tool bodies live in agent_inbox/mcp_tools.py; validation, switches and
# the proposal allowlist in agent_inbox/policy.py. These tools, their query
# collections and their instructions are registered only while their switch
# (AGENT_ACTIVITY_WRITES_ENABLED, CHANGE_PROPOSALS_ENABLED) is on, so with both
# off the server offers exactly what it offered before this app existed.

from agent_inbox import mcp_tools as _inbox_tools
from agent_inbox import policy as _inbox_policy

_INBOX_ACTIVITY_INSTRUCTIONS = """
- `log_activity(...)` records one interaction with a customer (email, call, meeting,
  chat, note, document) on the company's timeline. Idempotent per idempotency_key.
- Query collection `activity` (published fields only; bodies are not published)."""

_INBOX_PROPOSAL_INSTRUCTIONS = """
- `propose_change(...)` submits a change to a company, contact or deal, or a new
  contact or task, with its evidence. The reply's outcome says whether it was applied,
  waits for a person on the CRM website, or was refused, and why. The evidence_quote
  must be copied verbatim from the source.
- `list_proposals(...)` shows your own proposals and what became of them.
- Query collection `changeproposal` (published fields only; proposed values are not published)."""


def _inbox_instructions():
    parts = []
    if _inbox_policy.activity_writes_enabled():
        parts.append(_INBOX_ACTIVITY_INSTRUCTIONS)
    if _inbox_policy.proposals_enabled():
        parts.append(_INBOX_PROPOSAL_INSTRUCTIONS)
    return '### Activity log and change proposals' + ''.join(parts) if parts else ''


def _activity_query_toolset():
    from agent_inbox.models import Activity

    class ActivityQuery(_CaseInsensitiveFilters, ModelQueryToolset):
        model = Activity
        # Not published: body and participants (free text and third-party addresses),
        # source_url, recorded_by (user model), idempotency_key and payload hash.
        fields = [
            'id', 'company', 'contact', 'contract', 'quote', 'opportunity',
            'kind', 'direction', 'occurred_at', 'summary', 'source_system', 'source_ref',
            'recorded_by_username', 'recorded_via', 'is_void', 'created_at', 'updated_at',
        ]
        search_fields = ['summary']
        extra_instructions = (
            "Customer interactions logged by agents and people (log_activity). kind: email, call, meeting, "
            "chat, note, document, other. direction: inbound, outbound, internal. Leave out is_void=true rows. "
            "summary is one line; the full body is not published here."
        )

    return ActivityQuery


def _changeproposal_query_toolset():
    from agent_inbox.models import ChangeProposal

    class ChangeProposalQuery(_CaseInsensitiveFilters, ModelQueryToolset):
        model = ChangeProposal
        # Not published: patch, applied_patch and current_values (unreviewed values),
        # evidence_quote, rationale and decision_note (free text), user relations.
        fields = [
            'id', 'company', 'target_collection', 'target_id', 'kind', 'status', 'proposer_username',
            'proposer_kind', 'evidence_verified', 'confidence', 'batch_key',
            'reviewed_at', 'expires_at', 'created_at', 'updated_at',
            # The link to the evidence activity is published with the activity collection.
            *(['activity'] if _inbox_policy.activity_writes_enabled() else []),
        ]
        search_fields = []
        extra_instructions = (
            "Proposed record changes: waiting for a person, decided by one, or applied automatically. status: "
            "proposed, accepted, edited, rejected, expired, superseded, failed, auto_applied, undone. Use list_proposals for the values and outcome of your own."
        )

    return ChangeProposalQuery


def log_activity(
    company_id: str,
    kind: str,
    direction: str,
    occurred_at: str,
    summary: str,
    idempotency_key: str,
    source_system: str = 'agent',
    body: str = '',
    contact_id: str = '',
    contract_id: str = '',
    quote_id: str = '',
    opportunity_id: str = '',
    participants_json: str = '',
    source_ref: str = '',
    source_url: str = '',
    restricted: bool = False,
) -> str:
    """Record one interaction with a customer on the company's timeline.

    Use it whenever you sent, received or took part in an email, call, meeting,
    chat or document exchange with a customer, or need to leave a dated note on
    the customer record. It records what happened; it changes no other record.
    To suggest a change to a company, contact or task, use propose_change.

    Args:
        company_id: UUID of the customer's company (required; query company first).
        kind: email, call, meeting, chat, note, document or other.
        direction: inbound (from the customer), outbound (to the customer) or internal.
        occurred_at: ISO 8601 time with timezone, e.g. 2026-11-18T09:30:00+07:00.
        summary: One plain-text line, at most 500 characters.
        idempotency_key: 8-200 characters of [A-Za-z0-9:._-], unique for this activity.
            Retrying with the same key and the same arguments returns the stored row;
            the same key with different arguments is refused.
        source_system: gmail, google_chat, calendar, phone, sheet, drive, agent or other
            (manual and crm are for text a person entered on the website).
        body: Optional plain text (at most 20,000 characters). Not shown to other agents.
        contact_id, contract_id, quote_id, opportunity_id: Optional UUIDs of the same company.
        participants_json: Optional JSON list of {"name", "address", "role"}; role is from,
            to, cc, bcc, attendee, organizer, caller, callee or other.
        source_ref: Optional id in the source system. For gmail it must be the message's
            RFC 822 Message-ID header (e.g. <CAB12345@mail.example.com>), not a Gmail API
            id. One live activity per company and source_ref.
        source_url: Optional http(s) link to the source.
        restricted: true when other agents must not read the body (default false).

    Returns: JSON {"ok": true, "id", "replayed", ...} or {"ok": false, "status", "code", "detail"}.
    Sends nothing.
    """
    return _inbox_tools.log_activity(
        company_id=company_id, kind=kind, direction=direction, occurred_at=occurred_at,
        summary=summary, idempotency_key=idempotency_key, source_system=source_system, body=body,
        contact_id=contact_id, contract_id=contract_id, quote_id=quote_id,
        opportunity_id=opportunity_id, participants_json=participants_json,
        source_ref=source_ref, source_url=source_url, restricted=restricted,
    )


def propose_change(
    kind: str,
    patch_json: str,
    evidence_quote: str = '',
    target_collection: str = '',
    target_id: str = '',
    company_id: str = '',
    activity_id: str = '',
    rationale: str = '',
    evidence_source_system: str = '',
    evidence_source_ref: str = '',
    evidence_source_url: str = '',
    evidence_occurred_at: str = '',
    proposer_kind: str = '',
    model: str = '',
    prompt_version: str = '',
    confidence: float = -1.0,
    batch_key: str = '',
) -> str:
    """Submit a change to a CRM record with the evidence for it.

    Use it when a source (an email, chat, call, sheet row or conversation) shows
    that a company's, contact's or deal's details are out of date, that a new contact
    should be added, that notes should be added, or that a follow-up task is needed,
    and no person has checked it yet. Read "outcome" in the reply:
    - applied: the record has the change now. A person can still undo it.
    - waiting: stored, nothing changed; a person accepts, edits or rejects it on the
      CRM website. "code" and "note" say why it waits.
    - refused: nothing changed.
    Most changes wait. One is applied at once only when the server allows that for you
    and the quote stands in a message the CRM's own mail reader stored (activity_id).
    A contact detail or website must also stand in the quote word for word, and the
    message must be inbound.
    Keep using update_record for changes you are already allowed to make directly, for
    example a correction a person has asked you to make. Proposing nothing is fine when
    the source is unclear: never guess a value.

    Allowed (anything else is refused); fields the record already has are left out:
        kind=field_update, target_collection=contact: name, email, phone, mobile, title,
            department, preferred_contact_method, linkedin_url. Replacing a name, email or
            number the contact already has waits; filling an empty one waits when the
            contact receives documents or payment emails or is the primary, billing or
            deciding contact, and for the email also when an email sequence is running.
        kind=field_update, target_collection=company: website; and, always waiting: phone,
            email, address_line1, address_line2, city, state, postal_code, country,
            legal_entity_name, tax_id, billing_entity.
        kind=field_update, target_collection=opportunity: stage, follow_up_date; and,
            always waiting: expected_value, currency, actual_close_date, lost_reason, and
            closing, reopening or moving back a deal. Won and Lost need actual_close_date
            every time; an open deal has none, and reopening clears it.
        Emptying a field that is filled in always waits. One field that waits makes the
        whole change wait, so send it separately.
        kind=note, target_collection=company or contact: {"notes": "<text to append>"}.
        kind=new_contact (company_id required): name and email required; phone, mobile,
            title, department, preferred_contact_method, linkedin_url, notes. The new
            contact receives no automated or document emails until a person sets that.
        kind=task (company_id required): title required; description, priority (Low,
            Medium, High, Urgent), task_type, due_date, related_contact, related_contract,
            related_opportunity.
        Never: contract, quote or invoice fields, dates of a term, a company's name,
        cancellations, deletes or merges.

    Args:
        kind: field_update, note, new_contact or task.
        patch_json: JSON object of field -> proposed value (strings or null).
        evidence_quote: Required for agents and AI. Copy the exact words from the source
            that support the change, verbatim: no paraphrase, no translation. When
            activity_id points to a logged activity with a body, the quote must occur
            in it word for word (whitespace may differ) or the proposal is refused.
        target_collection, target_id: The record to change (company, contact or opportunity UUID)
            for field_update and note. Leave target_id empty for new_contact and task.
        company_id: The company for new_contact and task (optional check otherwise).
        activity_id: The logged activity the evidence comes from: one you logged, or one a
            capture job or a person recorded that is not restricted. Its source becomes
            the evidence source.
        rationale: One or two sentences on why.
        evidence_source_system / evidence_source_ref / evidence_source_url /
            evidence_occurred_at: Where and when the source said it, when it is not a
            logged activity (for gmail the ref is the RFC 822 Message-ID).
        proposer_kind: agent (default for agent accounts) or ai (an automated model step).
        model, prompt_version: For AI steps, the model and prompt version used.
        confidence: 0 to 1; leave at -1 when you have none.
        batch_key: Groups proposals from one source so a reviewer sees them together.

    Returns: JSON {"ok": true, "outcome": "applied" or "waiting", "code", "note", "id",
    "status", "replayed", and "record_id" when applied}, or {"ok": false, "outcome":
    "refused"} with a code such as field_not_allowed, quote_not_verbatim,
    activity_not_usable, duplicate_open, previously_rejected, previously_undone,
    close_date_required, no_change or daily_cap. Refused attempts count towards your
    daily cap. Do not raise a rejected or undone change again.
    """
    return _inbox_tools.propose_change(
        kind=kind, patch_json=patch_json, evidence_quote=evidence_quote,
        target_collection=target_collection, target_id=target_id, company_id=company_id,
        activity_id=activity_id, rationale=rationale, evidence_source_system=evidence_source_system,
        evidence_source_ref=evidence_source_ref, evidence_source_url=evidence_source_url,
        evidence_occurred_at=evidence_occurred_at, proposer_kind=proposer_kind, model=model,
        prompt_version=prompt_version, confidence=confidence, batch_key=batch_key,
    )


def list_proposals(status: str = '', batch_key: str = '', since: str = '', limit: int = 50) -> str:
    """List your own change proposals and what became of them. Read-only.

    Use it to see whether your proposals were applied automatically, undone, accepted,
    edited or rejected (with the reviewer's note), so you do not raise a rejected or
    undone change again and can learn which evidence reviewers accept. Each item also carries target_state (present,
    inactive, moved, missing; for a new contact duplicate or no_duplicate) and
    target_state_reason, as last checked by a reviewer; reading here changes nothing.

    Args:
        status: Optional comma list: proposed, accepted, edited, rejected, expired,
            superseded, failed, auto_applied, undone.
        batch_key: Optional batch to show.
        since: Optional ISO 8601 time; default the last 90 days (by last change).
        limit: 1-100, newest first (default 50).
    """
    return _inbox_tools.list_proposals(status=status, batch_key=batch_key, since=since, limit=limit)


_inbox_tools.configure(
    mcp_server,
    tools={
        'log_activity': (log_activity, _inbox_policy.activity_writes_enabled),
        'propose_change': (propose_change, _inbox_policy.proposals_enabled),
        'list_proposals': (list_proposals, _inbox_policy.proposals_enabled),
    },
    toolsets={
        'ActivityQuery': (_activity_query_toolset, _inbox_policy.activity_writes_enabled),
        'ChangeProposalQuery': (_changeproposal_query_toolset, _inbox_policy.proposals_enabled),
    },
    instructions=_inbox_instructions,
)


# Cases (case_routing app): the tools exist only while CASE_ROUTING_ENABLED is on.
from case_routing.mcp_tools import sync as _sync_case_tools
from case_routing.permissions import mcp_case_refusal as _case_refusal

_sync_case_tools(mcp_server)


# Renewals: the work list is a read and always there; noting follow-ups exists only while
# RENEWAL_TRACKING_AGENT_WRITES_ENABLED is on.
from crm_app.renewal_mcp_tools import sync as _sync_renewal_tools

_sync_renewal_tools(mcp_server)


logger.info("BMAsia CRM MCP tools registered successfully.")
